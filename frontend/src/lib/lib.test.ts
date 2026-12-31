import { describe, expect, it, vi } from "vitest";
import type {
  AuditRecord,
  ChannelMessage,
  EvidenceCaption,
  Retrospective,
  ScheduledRun,
  SpanRecord,
  SprintMetrics,
  SprintReport,
  TeamMember,
  Ticket,
} from "@/contracts";
import { messageExamples } from "./examples";
import { countOf, countdown, dateOf, groupByAction, isMine, outcomeOf, show } from "./format";
import { duration, gates, label, money, passageLines, percent, spanTree } from "./quality";
import {
  auditIds,
  blocks,
  boldParts,
  citedText,
  draftMessage,
  mergeMessages,
  reloadMessages,
} from "./messages";
import { howWritten, points, reportHeadline } from "./report";
import { captionText, confidence, counts } from "./evidence";
import { dateAfter, feedbackState, messagesOf, submitFeedback } from "./retro";
import { describeRun, fromInput, toInput, toggleDay } from "./schedule";
import { parseEvents } from "./stream";

const ali = { member_id: "ali", team_id: "phoenix" } as TeamMember;
const message = (id: string, text = id) =>
  ({ ...draftMessage(ali, "standup", text), message_id: id, delivery: undefined }) as ChannelMessage;

describe("messages", () => {
  it("replaces known messages in place and appends new ones", () => {
    const merged = mergeMessages(
      [message("a"), message("b")],
      [message("a", "edited"), message("c")],
    );
    expect(merged.map((item) => item.text)).toEqual(["edited", "b", "c"]);
  });

  it("keeps messages that were never delivered when reloading", () => {
    const unsent = { ...draftMessage(ali, "standup", "hello"), delivery: "failed" as const };
    const reloaded = reloadMessages([message("old"), unsent], [message("a")]);
    expect(reloaded.map((item) => item.text)).toEqual(["a", "hello"]);
  });

  it("makes IDs that the API accepts", () => {
    expect(draftMessage(ali, "standup", "x").message_id).toMatch(/^[A-Za-z0-9-]{8,64}$/);
  });

  it("finds each audited action once", () => {
    const results = [{ action_id: "1" }, { action_id: null }, { action_id: "2" }];
    const reply = { ...message("a"), audit_ids: ["2"], outcomes: [{ results }] };
    expect(auditIds(reply as unknown as ChannelMessage)).toEqual(["2", "1"]);
  });
});

describe("citations", () => {
  const citations = [
    { source_id: "jira-policy#8", title: "Jira transition policy | Transitions" },
    { source_id: "DFR-97", title: "DFR-97: Show order history" },
  ];

  it("numbers each source in the order it is listed", () => {
    const parts = citedText("Add the link [jira-policy#8]. It is done [DFR-97][jira-policy#8].", citations);
    expect(parts).toEqual([
      { text: "Add the link" },
      { source: 1 },
      { text: ". It is done" },
      { source: 2 },
      { source: 1 },
      { text: "." },
    ]);
  });

  it("leaves other brackets and plain answers alone", () => {
    expect(citedText("A [draft] note [x#1]", citations)).toEqual([{ text: "A [draft] note [x#1]" }]);
    expect(citedText("No sources [jira-policy#8]", [])).toEqual([{ text: "No sources [jira-policy#8]" }]);
  });
});

describe("formatted answers", () => {
  it("turns bullets and numbered lines into lists", () => {
    const text = "These moved:\n\n*   DFR-95 [a#1]\n- DFR-101\n\n1. First\n2) Second\nDone.";
    expect(blocks(text)).toEqual([
      { kind: "text", text: "These moved:" },
      { kind: "list", items: ["DFR-95 [a#1]", "DFR-101"] },
      { kind: "list", items: ["First", "Second"] },
      { kind: "text", text: "Done." },
    ]);
  });

  it("keeps plain text and line breaks", () => {
    expect(blocks("One\nTwo\n\nThree")).toEqual([
      { kind: "text", text: "One\nTwo" },
      { kind: "text", text: "Three" },
    ]);
  });

  it("finds bold words", () => {
    expect(boldParts("Needs a **build version** now")).toEqual(["Needs a ", "build version", " now"]);
    expect(boldParts("5 * 3 = 15")).toEqual(["5 * 3 = 15"]);
  });
});

describe("the event stream", () => {
  it("joins events split between chunks and skips heartbeats", async () => {
    const chunks = [": connected\n\nda", 'ta: {"n": 1}\n', '\n: still here\n\ndata: {"n": 2}\n\n'];
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
        controller.close();
      },
    });
    const seen = [];
    for await (const event of parseEvents<{ n: number }>(body)) seen.push(event.n);
    expect(seen).toEqual([1, 2]);
  });
});

describe("formatting", () => {
  it("counts one thing without an s", () => {
    expect([0, 1, 2].map((n) => countOf(n, "comment"))).toEqual(["0 comments", "1 comment", "2 comments"]);
  });

  it("shows a guardrail's block as blocked, not as a failure", () => {
    const entry = { action: "guardrail_block", outcome: "failed" } as AuditRecord;
    expect(outcomeOf(entry)).toBe("blocked");
    expect(outcomeOf({ ...entry, action: "create_meeting" })).toBe("failed");
  });

  it("counts down and stops at zero", () => {
    const now = Date.parse("2026-12-17T09:00:00Z");
    expect(countdown("2026-12-17T09:04:09Z", now)).toBe("4:09");
    expect(countdown("2026-12-17T08:00:00Z", now)).toBe("0:00");
  });

  it("groups audit entries by action, newest first", () => {
    const entry = (action_id: string, occurred_at: string) =>
      ({ action_id, occurred_at }) as AuditRecord;
    const groups = groupByAction([entry("a", "1"), entry("b", "2"), entry("a", "3")]);
    expect(groups.map((group) => [group.actionId, group.entries.length])).toEqual([
      ["a", 2],
      ["b", 1],
    ]);
  });

  it("shows nested values as text", () => {
    expect(show({ build_version: "1.4.2", files: [] })).toBe("Build version: 1.4.2; Files: –");
  });
});

describe("retrospective", () => {
  it("files each message under its own retrospective", () => {
    const retro = (retro_id: string, opened_at: string) => ({ retro_id, opened_at }) as Retrospective;
    const said = (run_id: string, sent_at: string) => ({ run_id, sent_at }) as ChannelMessage;
    const retros = [retro("new", "2026-12-29T10:00:00Z"), retro("old", "2026-12-29T08:00:00Z")];
    const messages = [
      said("retro-old-opened", "2026-12-29T08:00:01Z"),
      said("other", "2026-12-29T09:00:00Z"),
      said("retro-new-opened", "2026-12-29T10:00:01Z"),
      said("retro-old-action", "2026-12-29T11:00:00Z"), // Decided after the next one opened.
      said("retro-gone-closed", "2026-12-29T11:00:00Z"), // Too old to have a tab.
    ];
    const runs = (which: number) =>
      messagesOf(retros[which]!, retros, messages).map((message) => message.run_id);
    expect(runs(0)).toEqual(["retro-new-opened"]);
    expect(runs(1)).toEqual(["retro-old-opened", "other", "retro-old-action"]);
  });

  it("gives dates in the browser's time zone", () => {
    expect(dateAfter(new Date(2026, 11, 28, 23, 30), 7)).toBe("2027-01-04");
    expect(dateAfter(new Date(2026, 1, 3), 0)).toBe("2026-02-03");
  });

  it("forgets the token once feedback is sent", () => {
    const kept = new Map<string, string>();
    vi.stubGlobal("window", {
      sessionStorage: {
        getItem: (key: string) => kept.get(key) ?? null,
        setItem: (key: string, value: string) => kept.set(key, value),
        removeItem: (key: string) => kept.delete(key),
      },
    });
    feedbackState.keepToken("r1", "ali", "secret-token");
    expect(feedbackState.token("r1", "ali")).toBe("secret-token");
    expect(feedbackState.token("r1", "sara")).toBeNull();
    feedbackState.markSent("r1", "ali", "next-token");
    expect(feedbackState.token("r1", "ali")).toBe("next-token");
    expect(feedbackState.sent("r1", "ali")).toBe(true);
    expect(feedbackState.sent("r1", "sara")).toBe(false);
    vi.unstubAllGlobals();
  });

  describe("sending feedback", () => {
    const refused = new Error("This token cannot be used: it was used already.");
    /** Accepts only `valid`. Returns the tokens that were tried. */
    async function run(kept: string | null, valid: string, unsure = false) {
      const values = new Map<string, string>();
      vi.stubGlobal("window", {
        sessionStorage: {
          getItem: (key: string) => values.get(key) ?? null,
          setItem: (key: string, value: string) => values.set(key, value),
          removeItem: (key: string) => values.delete(key),
        },
      });
      if (kept) feedbackState.keepToken("r1", "ali", kept);
      const tried: string[] = [];
      try {
        await submitFeedback({
          retroId: "r1",
          memberId: "ali",
          unsure,
          newToken: async () => "new",
          send: async (token) => {
            tried.push(token);
            if (token !== valid) throw refused;
            return { accepted: 1, next_token: "next" };
          },
        });
        return { tried, kept: feedbackState.token("r1", "ali") };
      } finally {
        vi.unstubAllGlobals();
      }
    }

    it("uses the kept token, and asks for one without it", async () => {
      expect(await run("kept", "kept")).toEqual({ tried: ["kept"], kept: "next" });
      expect(await run(null, "new")).toEqual({ tried: ["new"], kept: "next" });
    });

    it("replaces a token that no longer works, once", async () => {
      expect(await run("undefined", "new")).toEqual({ tried: ["undefined", "new"], kept: "next" });
      await expect(run("old", "none")).rejects.toThrow("cannot be used");
    });

    it("never saves twice when the first answer was lost", async () => {
      expect(await run("kept", "new", true)).toEqual({ tried: ["kept"], kept: null });
    });
  });
});

describe("sprint report", () => {
  const sprint = { sprint_id: "sprint-13", name: "Sprint 13", end_date: "2026-12-13" };

  it("says how far a sprint is", () => {
    const running = { sprint: { ...sprint, name: "Sprint 14" }, day: 4, length_days: 14 };
    expect(reportHeadline(running as SprintMetrics)).toBe("Sprint 14, day 4 of 14");
    const closed = { sprint, day: null, length_days: 14 } as unknown as SprintMetrics;
    expect(reportHeadline(closed)).toMatch(/^Sprint 13, closed on (13 Dec|Dec 13)$/);
  });

  it("never shows a missing total as zero", () => {
    expect(points(null)).toBe("unavailable");
    expect(points(0)).toBe("0 points");
    expect(points(1)).toBe("1 point");
  });

  it("explains which text repeats the figures", () => {
    const report = {
      summary_by: "template",
      drafts: 3,
      sections: [
        { group: "velocity", written_by: "model" },
        { group: "workload", written_by: "template" },
      ],
    } as unknown as SprintReport;
    expect(howWritten(report)).toBe(
      "Every figure was computed from Jira by code, and code checked every sentence. No summary " +
        "passed the checks in 3 drafts, so it repeats the figures. The workload at sprint start " +
        "text repeats the figures, because the explanation did not pass.",
    );
  });
});

describe("schedule", () => {
  it("keeps working days in the order of the week", () => {
    expect(toggleDay(["wed", "mon"], "tue")).toEqual(["mon", "tue", "wed"]);
    expect(toggleDay(["mon", "tue"], "mon")).toEqual(["tue"]);
  });

  it("converts times for time inputs", () => {
    expect(toInput("19:30:00")).toBe("19:30");
    expect(fromInput("08:05")).toBe("08:05:00");
  });

  it("says how the last run went", () => {
    const run = { status: "skipped", scheduled: false, detail: "A stand-up was already open." };
    expect(describeRun(run as ScheduledRun)).toBe("Skipped by hand: A stand-up was already open.");
    const quiet = { ...run, status: "succeeded", scheduled: true, detail: "" } as ScheduledRun;
    expect(describeRun(quiet)).toBe("Succeeded.");
  });
});

describe("screenshot captions", () => {
  const written = {
    status: "written",
    note: "",
    caption: {
      summary: "A test run.",
      detected_pass_count: 42,
      detected_fail_count: 0,
      confidence: 0.86,
    },
  } as EvidenceCaption;

  it("shows the counts the model found, and its confidence", () => {
    expect(counts(written)).toBe("42 passed, 0 failed");
    expect(confidence(written)).toBe("Confidence 86%");
    const noTotals = { ...written.caption!, detected_pass_count: null, detected_fail_count: null };
    expect(counts({ ...written, caption: noTotals })).toBe("");
  });

  it("says why there is no caption", () => {
    const withheld = { status: "withheld", note: "Withheld.", caption: null } as EvidenceCaption;
    expect(captionText(withheld)).toBe("Withheld.");
    expect(counts(withheld)).toBe("");
    expect(confidence(withheld)).toBe("");
  });
});

describe("quality", () => {
  const span = (span_id: string, parent_id: string | null, started_at: string): SpanRecord => ({
    trace_id: "t",
    span_id,
    parent_id,
    name: span_id,
    run_id: "r",
    team_id: "phoenix",
    started_at,
    duration_ms: 1,
    error: false,
    attributes: {},
  });

  it("formats money, shares, and durations", () => {
    expect([money(0), money(0.0042), money(1.254)]).toEqual(["Free", "$0.0042", "$1.25"]);
    expect([percent(0.857), percent(null)]).toEqual(["86%", "–"]);
    expect([duration(850), duration(1250), duration(125_000)]).toEqual(["850 ms", "1.3 s", "2 min"]);
    expect(label("knowledge_answer")).toBe("Knowledge answer");
  });

  it("nests spans under their parents, in the order they started", () => {
    const rows = spanTree([
      span("b", "a", "2026-12-17T04:00:02Z"),
      span("a", null, "2026-12-17T04:00:00Z"),
      span("c", "a", "2026-12-17T04:00:01Z"),
      span("d", "missing", "2026-12-17T04:00:03Z"),
    ]);
    expect(rows.map((row) => [row.span.span_id, row.depth])).toEqual([
      ["a", 0],
      ["c", 1],
      ["b", 1],
      ["d", 0],
    ]);
  });

  it("reads the gates of an evaluation and the passages typed", () => {
    expect(gates({ gates: { routing: true, red_team: false } })).toEqual([
      ["routing", true],
      ["red_team", false],
    ]);
    expect(gates(undefined)).toEqual([]);
    expect(passageLines(" a \n\n b ")).toEqual(["a", "b"]);
  });
});

describe("messageExamples", () => {
  const ticket = (issue_key: string, status: string, assignee_id: string | null) =>
    ({ issue_key, status, assignee_id }) as Ticket;
  const board = [
    ticket("ABC-1", "In Development", "someone"),
    ticket("ABC-2", "In Development", "ali"),
    ticket("ABC-3", "In Test", "someone"),
  ];
  const texts = (role: string, tickets: Ticket[]) =>
    messageExamples({ member_id: "ali", role } as TeamMember, [], tickets).map((e) => e.text);

  it("uses the person's own tickets on the board", () => {
    const found = texts("dev", board);
    expect(found).toHaveLength(2);
    expect(found.every((text) => text.startsWith("ABC-2 "))).toBe(true);
    expect(texts("qa", board)).toEqual(["ABC-3 passed QA, ready to showcase"]);
  });

  it("suggests nothing when no ticket fits", () => {
    expect(texts("dev", [])).toEqual([]);
    expect(texts("pdm", board)).toEqual([]);
  });
});

describe("a person's tickets", () => {
  const ticket = (assignee_id: string | null, qa_owner: string | null) =>
    ({ assignee_id, evidence: { qa_owner } }) as Ticket;

  it("are the ones assigned to them or tested by them", () => {
    expect(isMine(ticket("ali", null), "ali")).toBe(true);
    expect(isMine(ticket("ali", "sara"), "sara")).toBe(true);
    expect(isMine(ticket("ali", "sara"), "omar")).toBe(false);
    expect(isMine(ticket(null, null), "ali")).toBe(false);
  });

  it("keeps a due date on its own day", () => {
    expect(dateOf("2026-12-29")).toMatch(/29/);
  });
});
