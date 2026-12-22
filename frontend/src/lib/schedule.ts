import type { ScheduledJob, ScheduledRun, Weekday } from "@/contracts";

export const JOB_TITLES: Record<ScheduledJob, string> = {
  standup_open: "Stand-up",
  retro_open: "Retrospective",
  report_generate: "Sprint report",
  kb_nightly_sync: "Knowledge-base sync",
};

export const WEEKDAYS: { day: Weekday; label: string }[] = [
  { day: "mon", label: "Mon" },
  { day: "tue", label: "Tue" },
  { day: "wed", label: "Wed" },
  { day: "thu", label: "Thu" },
  { day: "fri", label: "Fri" },
  { day: "sat", label: "Sat" },
  { day: "sun", label: "Sun" },
];

/** "19:30:00" from the API is "19:30" in a time input, and back. */
export const toInput = (value: string) => value.slice(0, 5);
export const fromInput = (value: string) => (value.length === 5 ? `${value}:00` : value);

/** Working days in the order of the week, whatever order they were ticked in. */
export function toggleDay(days: readonly Weekday[], day: Weekday): Weekday[] {
  const chosen = days.includes(day) ? days.filter((item) => item !== day) : [...days, day];
  return WEEKDAYS.map((item) => item.day).filter((item) => chosen.includes(item));
}

/** "Succeeded by hand: Opened the stand-up until 19:45." */
export function describeRun(run: ScheduledRun): string {
  const how = run.scheduled ? "" : " by hand";
  const status = run.status.charAt(0).toUpperCase() + run.status.slice(1);
  return run.detail ? `${status}${how}: ${run.detail}` : `${status}${how}.`;
}
