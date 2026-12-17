"use client";

import { useEffect, useState } from "react";
import type { Attendance, TeamMember } from "@/contracts";
import { countdown, timeOf } from "@/lib/format";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Button, Problem, Tag, type Tone } from "./ui";

const ATTENDANCE: Record<Attendance, { label: string; tone: Tone }> = {
  responded: { label: "responded", tone: "good" },
  excused: { label: "excused", tone: "plain" },
  missing: { label: "no response", tone: "warn" },
};

interface Props {
  me: TeamMember;
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
}

export function StandupBar({ me, workspace, nameOf }: Props) {
  const { api, loaded, standup, refresh } = workspace;
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const open = standup !== null && standup.closed_at === null;

  useEffect(() => {
    if (!open) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [open]);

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

  return (
    <section aria-label="Stand-up" className="border-b border-line bg-surface px-4 py-3 lg:px-6">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="mr-auto">
          <h2 className="font-semibold">{open ? "Stand-up is open" : "Stand-up"}</h2>
          <p className="text-sm text-muted">
            {open ? (
              <>
                <span className="font-medium text-ink tabular-nums">
                  {countdown(standup.closes_at, now)}
                </span>{" "}
                left, closes at {timeOf(standup.closes_at)}
              </>
            ) : standup?.closed_at ? (
              `Closed at ${timeOf(standup.closed_at)}`
            ) : loaded ? (
              "No stand-up yet"
            ) : (
              "Loading…"
            )}
          </p>
        </div>
        {!open && standup && standup.attendees.length > 0 && (
          <ul aria-label="Attendance" className="flex flex-wrap gap-1.5">
            {standup.attendees.map((attendee) => (
              <li key={attendee.member_id} title={attendee.note || undefined}>
                <Tag tone={ATTENDANCE[attendee.attendance].tone}>
                  {nameOf(attendee.member_id)}: {ATTENDANCE[attendee.attendance].label}
                </Tag>
              </li>
            ))}
          </ul>
        )}
        {loaded &&
          me.role === "scrum_master" &&
          (open ? (
            <Button disabled={busy} onClick={() => void run(() => api.closeStandup(standup.standup_id))}>
              Close now
            </Button>
          ) : (
            <Button
              look="primary"
              disabled={busy}
              onClick={() => void run(() => api.openStandup(me.team_id))}
            >
              Open stand-up
            </Button>
          ))}
      </div>
      {problem && (
        <div className="mt-2">
          <Problem>{problem}</Problem>
        </div>
      )}
    </section>
  );
}
