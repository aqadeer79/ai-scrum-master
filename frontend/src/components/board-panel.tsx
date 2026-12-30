"use client";

import { useState } from "react";
import type { TeamMember } from "@/contracts";
import { STATUSES, isBlocked } from "@/lib/format";
import type { WorkspaceState } from "@/lib/use-workspace";
import { TicketDetails } from "./ticket-details";
import { Problem, Tag } from "./ui";
import type { AuditFilter } from "./workspace";

interface Props {
  me: TeamMember;
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
  onShowAudit: (filter: AuditFilter) => void;
}

export function BoardPanel({ me, workspace, nameOf, onShowAudit }: Props) {
  const { board, boardProblem } = workspace;
  const [selected, setSelected] = useState<string | null>(null);
  const ticket = board?.tickets.find((item) => item.issue_key === selected);

  if (ticket) {
    return (
      <TicketDetails
        key={ticket.issue_key}
        ticket={ticket}
        me={me}
        workspace={workspace}
        nameOf={nameOf}
        onBack={() => setSelected(null)}
        onShowAudit={onShowAudit}
      />
    );
  }
  return (
    <div className="space-y-4">
      {boardProblem && <Problem>{boardProblem}</Problem>}
      {!board && !boardProblem && <p className="text-sm text-muted">Loading…</p>}
      {board && <h2 className="font-semibold">{board.sprint.name}</h2>}
      {STATUSES.map((status) => {
        const tickets = board?.tickets.filter((item) => item.status === status) ?? [];
        if (tickets.length === 0) return null;
        return (
          <section key={status} aria-label={status}>
            <h3 className="mb-1 text-sm font-medium text-muted">
              {status} ({tickets.length})
            </h3>
            <ul className="divide-y divide-line rounded-md border border-line">
              {tickets.map((item) => (
                <li key={item.issue_key}>
                  <button
                    type="button"
                    onClick={() => setSelected(item.issue_key)}
                    className="w-full px-3 py-2 text-left text-sm hover:bg-sunken"
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="font-medium whitespace-nowrap">{item.issue_key}</span>
                      <span className="flex min-w-0 items-center gap-1.5">
                        {isBlocked(item) && <Tag tone="bad">Blocked</Tag>}
                        <span className="truncate text-muted">{nameOf(item.assignee_id) || "Nobody"}</span>
                      </span>
                    </span>
                    <span className="block text-muted">{item.summary}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
