"use client";

import { useEffect, useState } from "react";
import type { AuditRecord } from "@/contracts";
import { type AuditedAction, groupByAction, sentence, show, timeOf } from "@/lib/format";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Button, Problem, Tag, type Tone } from "./ui";
import type { AuditFilter } from "./workspace";

const TONES: Record<AuditRecord["outcome"], Tone> = {
  started: "plain",
  succeeded: "good",
  denied: "warn",
  failed: "bad",
};

interface Props {
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
  filter: AuditFilter | null;
  onClear: () => void;
}

export function AuditPanel({ workspace, nameOf, filter, onClear }: Props) {
  const { api, version } = workspace;
  const [actions, setActions] = useState<AuditedAction[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    async function load() {
      try {
        const records = filter?.actionIds
          ? (await Promise.all(filter.actionIds.map((id) => api.audit({ action_id: id })))).flat()
          : await api.audit(filter?.target ? { target: filter.target } : {});
        if (!current) return;
        setActions(groupByAction(records));
        setProblem(null);
      } catch (error) {
        if (current) setProblem((error as Error).message);
      }
    }
    void load();
    return () => {
      current = false;
    };
  }, [api, filter, version]);

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm text-muted">
          {filter ? `Entries for ${filter.label}` : "Every action, newest first"}
        </p>
        {filter && (
          <Button look="quiet" onClick={onClear}>
            Show all
          </Button>
        )}
      </div>
      {problem && <Problem>{problem}</Problem>}
      {!actions && !problem && <p className="text-sm text-muted">Loading…</p>}
      {actions?.length === 0 && <p className="text-sm text-muted">No entries.</p>}
      <ol className="space-y-3">
        {actions?.map((action) => (
          <AuditCard key={action.actionId} action={action} nameOf={nameOf} />
        ))}
      </ol>
    </div>
  );
}

function AuditCard({ action, nameOf }: { action: AuditedAction; nameOf: Props["nameOf"] }) {
  const { last, entries } = action;
  const before = last.before?.status;
  const after = last.after?.status;
  return (
    <li className="rounded-md border border-line p-3 text-sm">
      <div className="flex items-start justify-between gap-2">
        <p className="font-medium">
          {sentence(last.action)}{" "}
          <span className="font-normal break-all text-muted">{last.target}</span>
        </p>
        <Tag tone={TONES[last.outcome]}>{last.outcome}</Tag>
      </div>
      <p className="text-muted">
        {nameOf(last.requested_by)} at {timeOf(last.occurred_at)}
      </p>
      {before !== undefined && after !== undefined && before !== after && (
        <p className="mt-1">
          {show(before)} → {show(after)}
        </p>
      )}
      {last.policy && (
        <p className="mt-1">
          <span className="font-medium">{last.policy.clause_id}</span> {last.policy.clause_text}
          {last.policy.missing_evidence.length > 0 && (
            <span className="block text-warn">
              Missing: {last.policy.missing_evidence.map(sentence).join(", ")}
            </span>
          )}
          {last.outcome === "denied" && last.policy.reason && (
            <span className="block text-warn">{last.policy.reason}</span>
          )}
        </p>
      )}
      {last.error && <p className="mt-1 text-bad">{last.error}</p>}
      <details className="mt-2">
        <summary className="cursor-pointer text-muted">Details</summary>
        <dl className="mt-1 space-y-1 break-words">
          {Object.entries(last.inputs).map(([name, value]) => (
            <div key={name}>
              <dt className="inline text-muted">{sentence(name)}: </dt>
              <dd className="inline">{show(value)}</dd>
            </div>
          ))}
          {last.corrects_action_id && (
            <div>
              <dt className="inline text-muted">Corrects action: </dt>
              <dd className="inline break-all">{last.corrects_action_id}</dd>
            </div>
          )}
          <div>
            <dt className="inline text-muted">Steps: </dt>
            <dd className="inline">{entries.map((entry) => entry.outcome).join(", ")}</dd>
          </div>
          <div>
            <dt className="inline text-muted">Audit reference: </dt>
            <dd className="inline break-all">{action.actionId}</dd>
          </div>
        </dl>
      </details>
    </li>
  );
}
