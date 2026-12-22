"use client";

import { useEffect, useState } from "react";
import type { ReportSection, Sprint, SprintMetrics, SprintReport, TeamMember } from "@/contracts";
import { dayAndTime } from "@/lib/format";
import {
  GROUP_TITLES,
  WORKLOAD_NOTE,
  factsFor,
  howWritten,
  keys,
  points,
  reportHeadline,
} from "@/lib/report";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Button, Problem, Tag } from "./ui";

interface Props {
  me: TeamMember;
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
}

/** The latest sprint report, and a way for anyone in the team to ask for a new one. */
export function SprintReportPanel({ me, workspace, nameOf }: Props) {
  const { api, report, loaded, refresh } = workspace;
  const [sprints, setSprints] = useState<Sprint[]>([]);
  const [chosen, setChosen] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    api.sprints(me.team_id).then(setSprints, () => setSprints([]));
  }, [api, me.team_id]);

  async function write() {
    setBusy(true);
    setProblem(null);
    try {
      await api.writeReport(me.team_id, chosen || null);
      await refresh();
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Sprint report" className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="mr-auto">
          <h2 className="font-semibold">
            {!loaded ? "Loading…" : report ? reportHeadline(report.metrics) : "Sprint report"}
          </h2>
          <p className="text-sm text-muted">
            {report
              ? `Written ${dayAndTime(report.generated_at)}, asked for by ${nameOf(report.requested_by)}.`
              : "No report yet. Anyone in the team can ask for one, here or by message."}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="text-sm">
            <span className="sr-only">Sprint</span>
            <select
              value={chosen}
              onChange={(event) => setChosen(event.target.value)}
              className="rounded-md border border-line bg-surface px-2 py-1.5"
            >
              <option value="">The running sprint</option>
              {sprints
                .filter((sprint) => sprint.state === "closed")
                .map((sprint) => (
                  <option key={sprint.sprint_id} value={sprint.sprint_id}>
                    {sprint.name}
                  </option>
                ))}
            </select>
          </label>
          <Button look="primary" disabled={busy || !loaded} onClick={() => void write()}>
            {busy ? "Writing…" : "Write report"}
          </Button>
        </div>
      </div>

      {busy && (
        <p role="status" className="text-sm text-muted">
          Code is computing the figures from Jira. Four analysts explain them at the same time, then
          code checks every sentence. With a local model this takes about a minute.
        </p>
      )}
      {problem && <Problem>{problem}</Problem>}
      {report && <ReportView report={report} />}
    </section>
  );
}

function ReportView({ report }: { report: SprintReport }) {
  return (
    <div className="space-y-4">
      <p>{report.summary}</p>
      {report.risks.length > 0 && (
        <div>
          <h3 className="mb-1 text-sm font-semibold">Delivery risks</h3>
          <ul className="space-y-1">
            {report.risks.map((risk) => (
              <li key={risk.text} className="flex items-start gap-2 text-sm">
                <Tag tone="warn">Risk</Tag>
                <span>{risk.text}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="grid gap-3 md:grid-cols-2">
        {report.sections.map((section) => (
          <GroupCard key={section.group} report={report} section={section} />
        ))}
      </div>
      <p className="text-xs text-muted">{howWritten(report)}</p>
    </div>
  );
}

function GroupCard({ report, section }: { report: SprintReport; section: ReportSection }) {
  const facts = factsFor(report, section.fact_ids);
  return (
    <article className="space-y-2 rounded-md border border-line bg-surface p-3">
      <header className="flex items-center gap-2">
        <h3 className="mr-auto text-sm font-semibold">{GROUP_TITLES[section.group]}</h3>
        {section.written_by === "template" && <Tag>From the figures</Tag>}
      </header>
      <Figures group={section.group} metrics={report.metrics} />
      <p className="text-sm">{section.text}</p>
      {section.group === "workload" && <p className="text-xs text-muted">{WORKLOAD_NOTE}</p>}
      {facts.length > 0 && (
        <details className="text-xs text-muted">
          <summary className="cursor-pointer">Figures this text cites</summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {facts.map((fact) => (
              <li key={fact.fact_id}>{fact.text}</li>
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}

function Figures({ group, metrics }: { group: ReportSection["group"]; metrics: SprintMetrics }) {
  switch (group) {
    case "velocity":
      return <Velocity metrics={metrics} />;
    case "commitment": {
      const c = metrics.commitment;
      const done =
        c.completion_percent === null
          ? points(c.completed_committed_points)
          : `${c.completed_committed_points} of ${c.committed_points} (${c.completion_percent}%)`;
      return (
        <Tiles
          items={[
            ["Committed", points(c.committed_points)],
            ["Committed and done", done],
            ["Added later", c.added.length ? `${keys(c.added)} (${points(c.added_points)})` : "none"],
            [metrics.day === null ? "Spillover" : "Not done yet", keys(c.unfinished)],
          ]}
        />
      );
    }
    case "defects": {
      const d = metrics.defects;
      const blocking = Object.entries(d.blocking).map(([defect, blocked]) => `${defect} blocks ${keys(blocked)}`);
      return (
        <>
          <Tiles
            items={[
              ["In the sprint", String(d.in_sprint.length)],
              ["Raised during it", String(d.raised_during_sprint.length)],
              ["Resolved", String(d.resolved.length)],
              ["Reopened", String(d.reopened.length)],
            ]}
          />
          {blocking.length > 0 && <p className="text-sm text-warn">{blocking.join("; ")}</p>}
        </>
      );
    }
    case "workload":
      return (
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted">
            <tr>
              <th className="font-medium">Person</th>
              <th className="font-medium">Tickets</th>
              <th className="font-medium">Story points at the start</th>
            </tr>
          </thead>
          <tbody>
            {metrics.workload.map((share) => (
              <tr key={share.member_id ?? "nobody"}>
                <td>{share.display_name}</td>
                <td>{share.issue_keys.length}</td>
                <td>{points(share.assigned_points)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      );
  }
}

function Velocity({ metrics }: { metrics: SprintMetrics }) {
  const { history, average_points, in_progress } = metrics.velocity;
  const largest = Math.max(1, ...history.map((item) => item.completed_points ?? 0));
  return (
    <div className="space-y-1 text-sm">
      {history.map((item) => (
        <div key={item.sprint_id} className="flex items-center gap-2">
          <span className="w-20 shrink-0 text-muted">{item.name}</span>
          <span
            aria-hidden
            className="h-2 rounded-sm bg-brand"
            style={{ width: `${((item.completed_points ?? 0) / largest) * 60}%` }}
          />
          <span>{points(item.completed_points)}</span>
        </div>
      ))}
      <p className="text-muted">
        {average_points !== null && `Average ${average_points} points per closed sprint. `}
        {in_progress && `Done so far in ${in_progress.name}: ${points(in_progress.completed_points)}.`}
      </p>
    </div>
  );
}

function Tiles({ items }: { items: [string, string][] }) {
  return (
    <dl className="grid grid-cols-2 gap-2 text-sm">
      {items.map(([label, value]) => (
        <div key={label} className="rounded bg-sunken px-2 py-1">
          <dt className="text-xs text-muted">{label}</dt>
          <dd className="font-medium">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
