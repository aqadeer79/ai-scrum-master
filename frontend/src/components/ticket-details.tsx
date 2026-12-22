"use client";

import { useEffect, useRef, useState } from "react";
import type {
  EvidenceCaption,
  JiraWriteResult,
  TeamMember,
  Ticket,
  TicketStatus,
} from "@/contracts";
import { ADVISORY_NOTE, captionText, confidence, counts } from "@/lib/evidence";
import {
  type AuditedAction,
  STATUSES,
  groupByAction,
  isBlocked,
  sentence,
  show,
  timeOf,
} from "@/lib/format";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Button, Problem, Tag } from "./ui";
import type { AuditFilter } from "./workspace";

interface Props {
  ticket: Ticket;
  me: TeamMember;
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
  onBack: () => void;
  onShowAudit: (filter: AuditFilter) => void;
}

export function TicketDetails({ ticket, me, workspace, nameOf, onBack, onShowAudit }: Props) {
  const key = ticket.issue_key;
  const facts = Object.entries(ticket.evidence).filter(([, value]) =>
    Array.isArray(value) ? value.length > 0 : value !== null,
  );
  return (
    <div className="space-y-5 text-sm">
      <Button look="quiet" className="-ml-3" onClick={onBack}>
        ← All tickets
      </Button>
      <div>
        <h2 className="text-base font-semibold">
          {key}: {ticket.summary}
        </h2>
        <p className="mt-1 flex flex-wrap items-center gap-1.5">
          <Tag tone="good">{ticket.status}</Tag>
          {isBlocked(ticket) && <Tag tone="bad">Blocked</Tag>}
          <span className="text-muted">{nameOf(ticket.assignee_id) || "Nobody assigned"}</span>
        </p>
        {ticket.description && (
          <p className="mt-2 break-words text-muted">{ticket.description}</p>
        )}
      </div>

      {isBlocked(ticket) && (
        <Facts title="Blocker" items={Object.entries(ticket.blocker!)} nameOf={nameOf} />
      )}
      <Facts title="Evidence" items={facts} nameOf={nameOf} empty="None recorded yet." />
      <Captions issueKey={key} workspace={workspace} />

      {me.role === "qa" && <ScreenshotForm issueKey={key} workspace={workspace} />}
      {me.role === "scrum_master" && <CorrectionForm ticket={ticket} workspace={workspace} />}

      <Button onClick={() => onShowAudit({ label: key, target: key })}>Audit for {key}</Button>
    </div>
  );
}

interface FactsProps {
  title: string;
  items: [string, string | string[] | null][];
  nameOf: Props["nameOf"];
  empty?: string;
}

function Facts({ title, items, nameOf, empty }: FactsProps) {
  return (
    <section>
      <h3 className="font-medium">{title}</h3>
      {items.length === 0 && <p className="text-muted">{empty}</p>}
      <dl className="mt-1 space-y-1 break-words">
        {items.map(([name, value]) => (
          <div key={name}>
            <dt className="text-xs text-muted">{sentence(name)}</dt>
            <dd>{name === "qa_owner" ? nameOf(value as string) : show(value)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/** What the vision model said about each screenshot. It informs people and decides nothing. */
function Captions({ issueKey, workspace }: { issueKey: string; workspace: WorkspaceState }) {
  const { api, version } = workspace;
  const [captions, setCaptions] = useState<EvidenceCaption[]>([]);

  useEffect(() => {
    let current = true;
    api.captions(issueKey).then(
      (found) => current && setCaptions(found),
      () => current && setCaptions([]),
    );
    return () => {
      current = false;
    };
  }, [api, issueKey, version]);

  if (captions.length === 0) return null;
  return (
    <section aria-label="Screenshot captions" className="space-y-2">
      <h3 className="flex items-center gap-2 font-medium">
        Screenshot captions <Tag>Advisory</Tag>
      </h3>
      <ul className="space-y-2">
        {captions.map((caption) => (
          <li key={caption.attachment_id} className="rounded-md border border-line p-2">
            <p className="text-xs text-muted">{caption.filename}</p>
            <p className={caption.caption ? "" : "text-muted"}>{captionText(caption)}</p>
            {caption.caption && (
              <p className="text-xs text-muted">
                {[counts(caption), confidence(caption)].filter(Boolean).join(" · ")}
              </p>
            )}
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted">{ADVISORY_NOTE}</p>
    </section>
  );
}

/** Run something that the Jira server may refuse, and keep what it said. */
function useTicketAction(workspace: WorkspaceState) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function run(action: () => Promise<JiraWriteResult>): Promise<boolean> {
    setBusy(true);
    setProblem(null);
    setDone(false);
    try {
      const result = await action();
      const succeeded = result.outcome === "succeeded";
      setDone(succeeded);
      if (!succeeded) {
        setProblem(result.error ?? `${result.policy?.reason} ${result.policy?.clause_text}`);
      }
      await workspace.refresh();
      return succeeded;
    } catch (error) {
      setProblem((error as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { busy, problem, done, run };
}

function ScreenshotForm({ issueKey, workspace }: { issueKey: string; workspace: WorkspaceState }) {
  const { busy, problem, done, run } = useTicketAction(workspace);
  const [file, setFile] = useState<File | null>(null);
  const input = useRef<HTMLInputElement>(null);

  async function attach() {
    if (!file) return;
    const id = crypto.randomUUID();
    if (await run(() => workspace.api.attachScreenshot(issueKey, id, file))) {
      setFile(null);
      if (input.current) input.current.value = "";
    }
  }

  return (
    <section className="space-y-2">
      <h3 className="font-medium">Attach a test screenshot</h3>
      <input
        ref={input}
        type="file"
        aria-label="Screenshot"
        accept="image/png,image/jpeg,image/webp"
        onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        className="block w-full text-sm file:mr-3 file:rounded-md file:border file:border-line file:bg-surface file:px-3 file:py-1.5"
      />
      <Button disabled={!file || busy} onClick={() => void attach()}>
        {busy ? "Attaching…" : "Attach"}
      </Button>
      {done && <p role="status">The screenshot is attached.</p>}
      {problem && <Problem>{problem}</Problem>}
    </section>
  );
}

/** The Scrum Master's correction screen (F5). Both actions stay in the audit trail. */
function CorrectionForm({ ticket, workspace }: { ticket: Ticket; workspace: WorkspaceState }) {
  const { api, version } = workspace;
  const { busy, problem, done, run } = useTicketAction(workspace);
  const [target, setTarget] = useState<TicketStatus | "">("");
  const [reason, setReason] = useState("");
  const [corrects, setCorrects] = useState("");
  const [moves, setMoves] = useState<AuditedAction[]>([]);

  useEffect(() => {
    let current = true;
    api
      .audit({ target: ticket.issue_key })
      .then((records) => {
        if (!current) return;
        const changed = groupByAction(records).filter(
          ({ last }) => last.outcome === "succeeded" && last.before?.status !== last.after?.status,
        );
        setMoves(changed);
      })
      .catch(() => undefined); // The list is optional, so the form works without it.
    return () => {
      current = false;
    };
  }, [api, ticket.issue_key, version]);

  async function correct() {
    if (!target) return;
    const body = {
      request_id: crypto.randomUUID(),
      target_status: target,
      reason: reason.trim(),
      corrects_action_id: corrects || null,
    };
    if (await run(() => api.override(ticket.issue_key, body))) {
      setTarget("");
      setReason("");
      setCorrects("");
    }
  }

  const field = "mt-1 w-full rounded-md border border-line bg-canvas px-2 py-1.5";
  return (
    <form
      className="space-y-3 rounded-md border border-line p-3"
      onSubmit={(event) => {
        event.preventDefault();
        void correct();
      }}
    >
      <h3 className="font-medium">Correct the status</h3>
      <label className="block">
        New status
        <select
          required
          value={target}
          onChange={(event) => setTarget(event.target.value as TicketStatus)}
          className={field}
        >
          <option value="" disabled>
            Choose a status
          </option>
          {STATUSES.filter((status) => status !== ticket.status).map((status) => (
            <option key={status}>{status}</option>
          ))}
        </select>
      </label>
      {moves.length > 0 && (
        <label className="block">
          Which action does this correct?
          <select
            value={corrects}
            onChange={(event) => setCorrects(event.target.value)}
            className={field}
          >
            <option value="">None in particular</option>
            {moves.map(({ actionId, last }) => (
              <option key={actionId} value={actionId}>
                {show(last.before?.status)} → {show(last.after?.status)} at {timeOf(last.occurred_at)}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="block">
        Reason
        <textarea
          required
          rows={2}
          maxLength={2000}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          className={field}
        />
      </label>
      <Button type="submit" look="primary" disabled={busy || !target || !reason.trim()}>
        {busy ? "Correcting…" : "Correct status"}
      </Button>
      {done && <p role="status">The status is corrected.</p>}
      {problem && <Problem>{problem}</Problem>}
    </form>
  );
}
