"use client";

import { type KeyboardEvent, useRef, useState } from "react";
import type {
  FeedbackCategory,
  MemberSummary,
  RetroActionItem,
  Retrospective,
  TeamMember,
} from "@/contracts";
import { ApiError, sendFeedback } from "@/lib/api";
import { countOf, dayAndTime, dayOf, timeOf } from "@/lib/format";
import { type LocalMessage, auditIds } from "@/lib/messages";
import {
  CATEGORY_NAMES,
  DURATIONS,
  MAX_CHARACTERS,
  MAX_ITEMS,
  dateAfter,
  feedbackState,
  messagesOf,
  retroHeadline,
  submitFeedback,
} from "@/lib/retro";
import type { WorkspaceState } from "@/lib/use-workspace";
import { MessageText } from "./message-item";
import { Button, Problem, Tag, type Tone } from "./ui";
import type { AuditFilter } from "./workspace";

interface Props {
  me: TeamMember;
  members: MemberSummary[];
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
  onShowAudit: (filter: AuditFilter) => void;
}

export function RetroPanel({ me, members, workspace, nameOf, onShowAudit }: Props) {
  const { api, retros, loaded, refresh } = workspace;
  const retro = retros[0] ?? null; // The current one, or the last.
  // An earlier one that someone is looking at, until another retrospective opens.
  const [chosen, setChosen] = useState<{ id: string; latest: string } | null>(null);
  const shown =
    retros.find(({ retro_id }) => chosen?.latest === retro?.retro_id && retro_id === chosen?.id) ??
    retro;
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [minutes, setMinutes] = useState(1440);
  const isLead = me.role === "scrum_master";

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setProblem(null);
    try {
      await action();
      await refresh();
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const collecting = retro?.status === "collecting";
  const finished = !retro || retro.status === "done";

  return (
    <section aria-label="Retrospective" className="space-y-5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="mr-auto">
          <h2 className="font-semibold">{loaded ? retroHeadline(retro) : "Loading…"}</h2>
          <p className="text-sm text-muted">
            {!retro
              ? "The Scrum Master opens it. Everyone can then add feedback without their name."
              : collecting
                ? `Open until ${dayAndTime(retro.closes_at)}. ${joined(retro.participants)}`
                : `${countOf(retro.comment_count, "comment")} from ${retro.participants === 1 ? "1 person" : `${retro.participants} people`}.`}
          </p>
        </div>
        {loaded && isLead && collecting && (
          <Button disabled={busy} onClick={() => void run(() => api.closeRetro(retro.retro_id))}>
            Close now
          </Button>
        )}
        {loaded && isLead && finished && (
          <div className="flex items-center gap-2">
            <label className="text-sm">
              <span className="sr-only">Collect feedback for</span>
              <select
                value={minutes}
                onChange={(event) => setMinutes(Number(event.target.value))}
                className="rounded-md border border-line bg-surface px-2 py-1.5"
              >
                {DURATIONS.map((duration) => (
                  <option key={duration.minutes} value={duration.minutes}>
                    {duration.label}
                  </option>
                ))}
              </select>
            </label>
            <Button
              look="primary"
              disabled={busy}
              onClick={() => void run(() => api.openRetro(me.team_id, minutes))}
            >
              Open retrospective
            </Button>
          </div>
        )}
      </div>
      {problem && <Problem>{problem}</Problem>}

      {collecting && (
        <FeedbackForm
          key={`${retro.retro_id}:${me.member_id}`}
          retro={retro}
          me={me}
          workspace={workspace}
        />
      )}
      {retro?.status === "analysing" && (
        <p role="status" className="text-sm text-muted">
          The local model is grouping the comments. The themes appear here and in the channel.
        </p>
      )}
      {retro && shown && (
        <>
          <Themes retro={shown} />
          <RetroTabs
            retros={retros}
            shown={shown}
            onChoose={(id) => setChosen({ id, latest: retro.retro_id })}
          />
          <div
            id="retro-details"
            role="tabpanel"
            aria-labelledby={`retro-tab-${shown.retro_id}`}
            className="space-y-5"
          >
            {shown.action_items.length > 0 && (
              <Actions
                key={shown.retro_id}
                retro={shown}
                isLead={isLead}
                members={members}
                nameOf={nameOf}
                workspace={workspace}
              />
            )}
            <RetroLog
              messages={messagesOf(shown, retros, workspace.messages.retrospective)}
              onShowAudit={onShowAudit}
            />
          </div>
        </>
      )}
    </section>
  );
}

interface TabsProps {
  retros: Retrospective[];
  shown: Retrospective;
  onChoose: (retroId: string) => void;
}

/** One tab for each retrospective, newest on the left. Older ones are reached by scrolling. */
function RetroTabs({ retros, shown, onChoose }: TabsProps) {
  const list = useRef<HTMLDivElement>(null);

  function move(event: KeyboardEvent) {
    const at = retros.findIndex(({ retro_id }) => retro_id === shown.retro_id);
    const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: retros.length - 1 }[event.key];
    const next = to === undefined ? undefined : retros[to];
    if (!next) return;
    event.preventDefault();
    onChoose(next.retro_id);
    list.current?.querySelector<HTMLElement>(`#retro-tab-${CSS.escape(next.retro_id)}`)?.focus();
  }

  return (
    <div
      ref={list}
      role="tablist"
      aria-label="Retrospectives, newest first"
      onKeyDown={move}
      className="slider flex gap-1 overflow-x-auto border-b border-line"
    >
      {retros.map((retro) => {
        const selected = retro.retro_id === shown.retro_id;
        return (
          <button
            key={retro.retro_id}
            type="button"
            role="tab"
            id={`retro-tab-${retro.retro_id}`}
            aria-selected={selected}
            aria-controls="retro-details"
            tabIndex={selected ? 0 : -1}
            onClick={() => onChoose(retro.retro_id)}
            className="shrink-0 rounded-t-md border-b-2 border-transparent px-4 py-2 text-left text-sm whitespace-nowrap text-muted -outline-offset-2 hover:bg-sunken hover:text-ink aria-selected:border-brand aria-selected:bg-brand-soft aria-selected:text-ink"
          >
            <span className="block font-medium">{dayOf(retro.opened_at)}</span>
            <span className="block text-xs text-muted">
              {timeOf(retro.opened_at)}
              {retro.status === "collecting" && ", open"}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** What the assistant announced. A record to look things up in, so it stays quiet. */
function RetroLog({
  messages,
  onShowAudit,
}: {
  messages: LocalMessage[];
  onShowAudit: (filter: AuditFilter) => void;
}) {
  return (
    <div className="text-xs text-muted">
      <h3 className="mb-2 font-medium">Log</h3>
      {messages.length === 0 && <p>No messages are kept for this retrospective.</p>}
      <ol aria-label="Log" aria-live="polite" className="space-y-2.5">
        {messages.map((message) => {
          const audited = auditIds(message);
          return (
            <li key={message.message_id} className="flex gap-3">
              <time dateTime={message.sent_at} className="w-16 shrink-0">
                {timeOf(message.sent_at)}
              </time>
              <div className="min-w-0 max-w-prose space-y-1 break-words">
                <MessageText message={message} />
                {audited.length > 0 && (
                  <button
                    type="button"
                    className="underline underline-offset-2 hover:text-ink"
                    onClick={() => onShowAudit({ label: "this message", actionIds: audited })}
                  >
                    View audit
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function joined(people: number): string {
  if (people === 0) return "Nobody has joined yet.";
  return people === 1 ? "1 person has joined." : `${people} people have joined.`;
}

interface Draft {
  key: number;
  category: FeedbackCategory | ""; // Chosen by the person, so nothing is mislabelled by default.
  text: string;
}

const EMPTY_DRAFTS: Draft[] = [{ key: 0, category: "", text: "" }];

interface FormProps {
  retro: Retrospective;
  me: TeamMember;
  workspace: WorkspaceState;
}

function FeedbackForm({ retro, me, workspace }: FormProps) {
  const [drafts, setDrafts] = useState<Draft[]>(EMPTY_DRAFTS);
  const [sending, setSending] = useState(false);
  const unsure = useRef(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [sent, setSent] = useState(() => feedbackState.sent(retro.retro_id, me.member_id));
  const written = drafts.filter((draft) => draft.text.trim());
  const unsorted = written.some((draft) => !draft.category);
  const items = written.flatMap(({ category, text }) =>
    category ? [{ category, text: text.trim() }] : [],
  );

  if (sent) {
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-md bg-brand-soft px-3 py-2">
        <p role="status" className="mr-auto text-sm text-brand">
          Thank you. Your feedback was saved without your name, and nobody can see who wrote it.
        </p>
        <Button onClick={() => setSent(false)}>Add another comment</Button>
      </div>
    );
  }

  function change(key: number, update: Partial<Draft>) {
    setDrafts((all) => all.map((draft) => (draft.key === key ? { ...draft, ...update } : draft)));
  }

  async function submit() {
    setSending(true);
    setProblem(null);
    try {
      // The token is asked for while signed in; the feedback is sent without signing in.
      await submitFeedback({
        retroId: retro.retro_id,
        memberId: me.member_id,
        unsure: unsure.current,
        newToken: async () => (await workspace.api.retroToken(retro.retro_id)).token,
        send: (token) => sendFeedback(retro.retro_id, { token, items }),
      });
      unsure.current = false;
      setDrafts(EMPTY_DRAFTS);
      setSent(true);
      await workspace.refresh();
    } catch (error) {
      const status = error instanceof ApiError ? error.status : 0;
      unsure.current = status === 0 || status >= 500;
      setProblem((error as Error).message);
    } finally {
      setSending(false);
    }
  }

  return (
    <form
      aria-label="Your feedback"
      className="space-y-3 rounded-md border border-line p-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <p className="text-sm text-muted">
        Your name is never stored with what you write. Send up to {MAX_ITEMS} points at a time. You
        can add more until the retrospective closes. Leave out names and anything that would show who wrote it.
      </p>
      {drafts.map((draft, index) => (
        <div key={draft.key} className="flex flex-wrap items-start gap-2">
          <label className="text-sm">
            <span className="sr-only">Kind of point {index + 1}</span>
            <select
              value={draft.category}
              onChange={(event) =>
                change(draft.key, { category: event.target.value as FeedbackCategory })
              }
              className="rounded-md border border-line bg-surface px-2 py-1.5"
            >
              <option value="" disabled>
                Choose a kind…
              </option>
              {Object.entries(CATEGORY_NAMES).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="min-w-48 flex-1">
            <span className="sr-only">Point {index + 1}</span>
            <textarea
              rows={2}
              maxLength={MAX_CHARACTERS}
              value={draft.text}
              onChange={(event) => change(draft.key, { text: event.target.value })}
              className="w-full resize-y rounded-md border border-line bg-canvas px-3 py-2"
            />
          </label>
          {drafts.length > 1 && (
            <Button
              look="quiet"
              aria-label={`Remove point ${index + 1}`}
              onClick={() => setDrafts((all) => all.filter((other) => other.key !== draft.key))}
            >
              Remove
            </Button>
          )}
        </div>
      ))}
      {problem && <Problem>{problem}</Problem>}
      <div className="flex flex-wrap gap-2">
        {drafts.length < MAX_ITEMS && (
          <Button
            onClick={() =>
              setDrafts((all) => [
                ...all,
                { key: Math.max(...all.map((draft) => draft.key)) + 1, category: "", text: "" },
              ])
            }
          >
            Add a point
          </Button>
        )}
        <Button type="submit" look="primary" disabled={sending || unsorted || items.length === 0}>
          {sending ? "Sending…" : "Send anonymously"}
        </Button>
        {unsorted && (
          <span className="self-center text-sm text-muted">
            Choose whether each point went well, is to improve, or is an idea.
          </span>
        )}
      </div>
    </form>
  );
}

const CATEGORY_TONES: Record<FeedbackCategory, Tone> = {
  went_well: "good",
  to_improve: "warn",
  idea: "plain",
};

const THEME_CARD = "rounded-lg border border-l-4 border-line bg-surface p-5";

/** Stands in for the theme cards when a finished retrospective has none. */
function NoThemes({ comments }: { comments: number }) {
  const nothingSent = comments === 0;
  return (
    <li className={`${THEME_CARD} ${nothingSent ? "border-l-muted" : "border-l-bad"}`}>
      <p className="text-lg leading-snug font-semibold">
        {nothingSent ? "No feedback received" : "No common themes identified"}
      </p>
      <p className="mt-1.5 flex flex-wrap items-center gap-2 text-sm">
        <Tag tone={nothingSent ? "plain" : "bad"}>
          {nothingSent ? "No input" : "No overlap"}
        </Tag>
        <span className="text-muted">{countOf(comments, "comment")}</span>
      </p>
      <p className="mt-3 text-base">
        {nothingSent
          ? "Nobody sent feedback in this retrospective."
          : "A theme needs at least two comments on the same topic. To protect anonymity, single comments are not shown."}
      </p>
    </li>
  );
}

function Themes({ retro }: { retro: Retrospective }) {
  const waiting = retro.status === "collecting" || retro.status === "analysing";
  return (
    <div>
      <h3 className="mb-3 text-xl font-semibold">
        Themes{" "}
        <span className="text-base font-normal text-muted">
          {dayOf(retro.opened_at)}, {timeOf(retro.opened_at)}
        </span>
      </h3>
      {retro.template_themes && (
        <p className="mb-2 text-sm text-muted">
          These themes come from counts, because the model&apos;s wording did not pass the checks.
        </p>
      )}
      {waiting && (
        <p className="text-muted">The themes appear here once the retrospective is closed.</p>
      )}
      <ul className="grid gap-3 xl:grid-cols-2">
        {!waiting && retro.themes.length === 0 && <NoThemes comments={retro.comment_count} />}
        {retro.themes.map((theme) => (
          <li key={theme.title} className={`${THEME_CARD} border-l-brand`}>
            <p className="text-lg leading-snug font-semibold">{theme.title}</p>
            <p className="mt-1.5 flex flex-wrap items-center gap-2 text-sm">
              <Tag tone={CATEGORY_TONES[theme.category]}>{CATEGORY_NAMES[theme.category]}</Tag>
              <span className="text-muted">{countOf(theme.comment_count, "comment")}</span>
            </p>
            <p className="mt-3 text-base">{theme.summary}</p>
          </li>
        ))}
      </ul>
      {retro.themes.length > 0 && retro.unthemed_count > 0 && (
        <p className="mt-3 text-sm text-muted">
          Not shown, because no other comment shared the theme:{" "}
          {countOf(retro.unthemed_count, "comment")}.
        </p>
      )}
    </div>
  );
}

const ACTION_TAGS: Record<RetroActionItem["status"], { label: string; tone: Tone }> = {
  proposed: { label: "proposed", tone: "plain" },
  created: { label: "created", tone: "good" },
  dropped: { label: "dropped", tone: "plain" },
  failed: { label: "not created", tone: "bad" },
};

interface ActionsProps {
  retro: Retrospective;
  isLead: boolean;
  members: MemberSummary[];
  nameOf: (id: string | null) => string;
  workspace: WorkspaceState;
}

function Actions({ retro, isLead, members, nameOf, workspace }: ActionsProps) {
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold">Actions</h3>
      {isLead && retro.status === "reviewing" && (
        <p className="mb-2 text-sm text-muted">
          Agree an owner and a target date with the team, then confirm. Nothing is created in Jira
          before that.
        </p>
      )}
      <ul className="space-y-2">
        {retro.action_items.map((action) => (
          <ActionCard
            key={action.action_id}
            retro={retro}
            action={action}
            canDecide={
              isLead &&
              retro.status === "reviewing" &&
              (action.status === "proposed" || action.status === "failed")
            }
            members={members}
            nameOf={nameOf}
            workspace={workspace}
          />
        ))}
      </ul>
    </div>
  );
}

function ActionCard({
  retro,
  action,
  canDecide,
  members,
  nameOf,
  workspace,
}: Omit<ActionsProps, "isLead"> & { action: RetroActionItem; canDecide: boolean }) {
  const [summary, setSummary] = useState(action.summary);
  const [owner, setOwner] = useState("");
  const [target, setTarget] = useState(() => dateAfter(new Date(), 7));
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const tag = ACTION_TAGS[action.status];

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    setProblem(null);
    try {
      await work();
      await workspace.refresh();
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 rounded-md border border-line p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Tag tone={tag.tone}>{tag.label}</Tag>
        <span className="text-muted">{action.theme}</span>
        {action.issue_key && <span className="font-medium">{action.issue_key}</span>}
      </div>
      {canDecide ? (
        <label className="block">
          <span className="sr-only">Action</span>
          <textarea
            rows={2}
            maxLength={250}
            value={summary}
            onChange={(event) => setSummary(event.target.value)}
            className="w-full resize-y rounded-md border border-line bg-canvas px-3 py-2"
          />
        </label>
      ) : (
        <p>{action.summary}</p>
      )}
      {action.status === "created" && (
        <p className="text-muted">
          Owner: {nameOf(action.owner_id)}. Target date: {action.target_date}.
        </p>
      )}
      {action.problem && <Problem>{action.problem}</Problem>}
      {canDecide && (
        <div className="flex flex-wrap items-end gap-2">
          <label>
            <span className="block text-muted">Owner</span>
            <select
              value={owner}
              onChange={(event) => setOwner(event.target.value)}
              className="rounded-md border border-line bg-surface px-2 py-1.5"
            >
              <option value="">Choose…</option>
              {members.map((member) => (
                <option key={member.member_id} value={member.member_id}>
                  {member.display_name}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="block text-muted">Target date</span>
            <input
              type="date"
              value={target}
              min={dateAfter(new Date(), 0)}
              onChange={(event) => setTarget(event.target.value)}
              className="rounded-md border border-line bg-surface px-2 py-1"
            />
          </label>
          <Button
            look="primary"
            disabled={busy || !owner || !target || !summary.trim()}
            onClick={() =>
              void run(() =>
                workspace.api.confirmAction(retro.retro_id, action.action_id, {
                  owner_id: owner,
                  target_date: target,
                  summary: summary.trim(),
                }),
              )
            }
          >
            Confirm and create in Jira
          </Button>
          <Button
            look="quiet"
            disabled={busy}
            onClick={() => void run(() => workspace.api.dropAction(retro.retro_id, action.action_id))}
          >
            Drop
          </Button>
        </div>
      )}
      {problem && <Problem>{problem}</Problem>}
    </li>
  );
}
