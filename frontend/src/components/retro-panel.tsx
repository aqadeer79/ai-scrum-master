"use client";

import { useState } from "react";
import type {
  FeedbackCategory,
  MemberSummary,
  RetroActionItem,
  Retrospective,
  TeamMember,
} from "@/contracts";
import { sendFeedback } from "@/lib/api";
import { countOf, dayAndTime } from "@/lib/format";
import {
  CATEGORY_NAMES,
  DURATIONS,
  MAX_CHARACTERS,
  MAX_ITEMS,
  dateAfter,
  feedbackState,
  retroHeadline,
} from "@/lib/retro";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Button, Problem, Tag, type Tone } from "./ui";

interface Props {
  me: TeamMember;
  members: MemberSummary[];
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
}

export function RetroPanel({ me, members, workspace, nameOf }: Props) {
  const { api, retro, loaded, refresh } = workspace;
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
    <section aria-label="Retrospective" className="space-y-4">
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
      {retro && retro.themes.length > 0 && <Themes retro={retro} />}
      {retro && retro.action_items.length > 0 && (
        <Actions
          retro={retro}
          isLead={isLead}
          members={members}
          nameOf={nameOf}
          workspace={workspace}
        />
      )}
    </section>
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

interface FormProps {
  retro: Retrospective;
  me: TeamMember;
  workspace: WorkspaceState;
}

function FeedbackForm({ retro, me, workspace }: FormProps) {
  const [drafts, setDrafts] = useState<Draft[]>([{ key: 0, category: "", text: "" }]);
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [sent, setSent] = useState(() => feedbackState.sent(retro.retro_id, me.member_id));
  const written = drafts.filter((draft) => draft.text.trim());
  const unsorted = written.some((draft) => !draft.category);
  const items = written.flatMap(({ category, text }) =>
    category ? [{ category, text: text.trim() }] : [],
  );

  if (sent) {
    return (
      <p role="status" className="rounded-md bg-brand-soft px-3 py-2 text-sm text-brand">
        Thank you. Your feedback was saved without your name, and nobody can see who wrote it.
      </p>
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
      let token = feedbackState.token(retro.retro_id, me.member_id);
      if (!token) {
        token = (await workspace.api.retroToken(retro.retro_id)).token;
        feedbackState.keepToken(retro.retro_id, me.member_id, token);
      }
      await sendFeedback(retro.retro_id, { token, items });
      feedbackState.markSent(retro.retro_id, me.member_id);
      setSent(true);
      await workspace.refresh();
    } catch (error) {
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
        Your name is never stored with what you write. You can send feedback once, with up to{" "}
        {MAX_ITEMS} points. Leave out names and anything that would show who wrote it.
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

function Themes({ retro }: { retro: Retrospective }) {
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold">Themes</h3>
      {retro.template_themes && (
        <p className="mb-2 text-sm text-muted">
          These themes come from counts, because the model&apos;s wording did not pass the checks.
        </p>
      )}
      <ul className="space-y-2">
        {retro.themes.map((theme) => (
          <li key={theme.title} className="rounded-md border border-line p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{theme.title}</span>
              <Tag tone={CATEGORY_TONES[theme.category]}>{CATEGORY_NAMES[theme.category]}</Tag>
              <span className="text-muted">{theme.comment_count} comments</span>
            </div>
            <p className="mt-1">{theme.summary}</p>
          </li>
        ))}
      </ul>
      {retro.unthemed_count > 0 && (
        <p className="mt-2 text-sm text-muted">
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
