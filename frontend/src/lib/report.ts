import type { MetricFact, MetricGroup, SprintMetrics, SprintReport } from "@/contracts";

export const GROUP_TITLES: Record<MetricGroup, string> = {
  velocity: "Velocity",
  commitment: "Commitment and spillover",
  defects: "Defects",
  workload: "Workload at sprint start",
};

export const WORKLOAD_NOTE =
  "These figures show how work was shared out at the start of the sprint. They do not measure how anyone performed.";

const shortDay = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

/** "Sprint 14, day 4 of 14" or "Sprint 13, closed on 13 Dec". */
export function reportHeadline(metrics: SprintMetrics): string {
  const { sprint, day, length_days } = metrics;
  if (day !== null) return `${sprint.name}, day ${day} of ${length_days}`;
  return `${sprint.name}, closed on ${shortDay.format(new Date(`${sprint.end_date}T00:00:00Z`))}`;
}

/** A total that code could not compute is shown as such, never as zero. */
export function points(value: number | null): string {
  if (value === null) return "unavailable";
  return `${value} point${value === 1 ? "" : "s"}`;
}

export function keys(items: readonly string[]): string {
  return items.length ? items.join(", ") : "none";
}

export function factsFor(report: SprintReport, ids: readonly string[]): MetricFact[] {
  const wanted = new Set(ids);
  return report.metrics.facts.filter((fact) => wanted.has(fact.fact_id));
}

/** How the text was made, for the note under the report. */
export function howWritten(report: SprintReport): string {
  const fromFigures = report.sections.filter((section) => section.written_by === "template");
  const parts = ["Every figure was computed from Jira by code, and code checked every sentence."];
  if (report.summary_by === "template") {
    parts.push(
      report.drafts
        ? `No summary passed the checks in ${report.drafts} drafts, so it repeats the figures.`
        : "No model was available, so the summary repeats the figures.",
    );
  } else if (report.drafts > 1) {
    parts.push(`The summary passed on draft ${report.drafts}.`);
  }
  if (fromFigures.length) {
    const names = fromFigures.map((section) => GROUP_TITLES[section.group].toLowerCase());
    parts.push(`The ${names.join(", ")} text repeats the figures, because the explanation did not pass.`);
  }
  return parts.join(" ");
}
