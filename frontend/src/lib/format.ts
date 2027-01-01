import type { AuditRecord, JsonValue, Role, Ticket, TicketStatus } from "@/contracts";

export const STATUSES: TicketStatus[] = [
  "To Do",
  "In Development",
  "Ready for Test",
  "In Test",
  "Ready to Showcase",
  "Ready to Release",
  "Done",
];

export const ROLE_NAMES: Record<Role, string> = {
  dev: "Developer",
  qa: "QA",
  pdm: "PDM",
  scrum_master: "Scrum Master",
};

const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
export const timeOf = (moment: string) => clock.format(new Date(moment));

const dayClock = new Intl.DateTimeFormat(undefined, {
  weekday: "long",
  hour: "2-digit",
  minute: "2-digit",
});
/** Such as "Tuesday 16:16", in the browser's language. */
export const dayAndTime = (moment: string) => dayClock.format(new Date(moment));

const shortDay = new Intl.DateTimeFormat(undefined, {
  weekday: "short",
  day: "numeric",
  month: "short",
});
/** Such as "Tue, 29 Dec", in the browser's language. */
export const dayOf = (moment: string) => shortDay.format(new Date(moment));

const fullDay = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
  year: "numeric",
});
/** Such as "29 Dec 2026", in the browser's language. A date without a time stays on its day. */
export const dateOf = (moment: string) =>
  fullDay.format(new Date(moment.length === 10 ? `${moment}T00:00` : moment));

/** "request_transition" becomes "Request transition". */
export function sentence(name: string): string {
  const words = name.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "1 comment", "2 comments". */
export const countOf = (count: number, noun: string) =>
  `${count} ${noun}${count === 1 ? "" : "s"}`;

/** What an audited action came to. A guardrail that stops a message has done its job, so its
 * entry does not read as a failure. */
export const outcomeOf = (record: AuditRecord): AuditRecord["outcome"] | "blocked" =>
  record.action === "guardrail_block" ? "blocked" : record.outcome;

/** Minutes and seconds left, such as "4:09". */
export function countdown(until: string, now: number): string {
  const seconds = Math.max(0, Math.round((Date.parse(until) - now) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** Someone said it is blocked, and nobody has said how that was solved. */
export const isFlagged = (ticket: Ticket) =>
  ticket.blocker !== null && ticket.blocker_resolution === null;

/** Flagged, or waiting for an open issue that a link in Jira says must come first. */
export const isBlocked = (ticket: Ticket) =>
  isFlagged(ticket) || (ticket.blocked_by.length > 0 && ticket.status !== "Done");

/** Assigned to this person, or tested by them. The assistant lists the same tickets as theirs. */
export const isMine = (ticket: Ticket, memberId: string) =>
  ticket.assignee_id === memberId || ticket.evidence.qa_owner === memberId;

/** Entries of one action, in the order they happened. */
export interface AuditedAction {
  actionId: string;
  entries: AuditRecord[];
  last: AuditRecord;
}

/** Newest action first. */
export function groupByAction(records: AuditRecord[]): AuditedAction[] {
  const groups = new Map<string, AuditRecord[]>();
  for (const record of records) {
    const group = groups.get(record.action_id);
    if (group) group.push(record);
    else groups.set(record.action_id, [record]);
  }
  return [...groups]
    .map(([actionId, entries]) => ({ actionId, entries, last: entries[entries.length - 1]! }))
    .sort((a, b) => b.last.occurred_at.localeCompare(a.last.occurred_at));
}

export function show(value: JsonValue | undefined): string {
  if (value === null || value === undefined) return "–";
  if (Array.isArray(value)) return value.map(show).join(", ") || "–";
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([name, item]) => `${sentence(name)}: ${show(item)}`)
      .join("; ");
  }
  return String(value);
}
