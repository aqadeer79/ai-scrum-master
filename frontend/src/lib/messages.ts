import type { ChannelKind, ChannelMessage, Citation, TeamMember } from "@/contracts";

/** A message that is on its way, or that failed and can be sent again. */
export type LocalMessage = ChannelMessage & { delivery?: "sending" | "failed"; problem?: string };

/** Add new messages at the end and replace ones we already have, keeping their place. */
export function mergeMessages(current: LocalMessage[], incoming: LocalMessage[]): LocalMessage[] {
  const merged = [...current];
  const places = new Map(current.map((message, index) => [message.message_id, index]));
  for (const message of incoming) {
    const place = places.get(message.message_id);
    if (place === undefined) {
      places.set(message.message_id, merged.length);
      merged.push(message);
    } else {
      merged[place] = message;
    }
  }
  return merged;
}

/** What the server has, in its order, plus anything of ours that it has not received. */
export function reloadMessages(current: LocalMessage[], stored: LocalMessage[]): LocalMessage[] {
  const known = new Set(stored.map((message) => message.message_id));
  const unsent = current.filter((message) => message.delivery && !known.has(message.message_id));
  return [...stored, ...unsent];
}

export function draftMessage(member: TeamMember, channel: ChannelKind, text: string): LocalMessage {
  return {
    message_id: crypto.randomUUID(),
    team_id: member.team_id,
    channel,
    sender: "member",
    member_id: member.member_id,
    text,
    attachment_ids: [],
    reply_to: null,
    run_id: null,
    answers: null,
    session_id: null,
    prompt: null,
    outcomes: [],
    citations: [],
    audit_ids: [],
    sent_at: new Date().toISOString(),
    delivery: "sending",
  };
}

/** The audited actions that a message reports, for the audit panel. */
export function auditIds(message: ChannelMessage): string[] {
  const results = message.outcomes.flatMap((outcome) => outcome.results);
  const ids = results.map((result) => result.action_id).filter((id): id is string => id !== null);
  return [...new Set([...message.audit_ids, ...ids])];
}

/** A piece of an answer: text, or the number of the source that backs it. */
export type Cited = { text: string } | { source: number };

/** Replace each "[source_id]" in an answer with the number of that source, counting from 1 in
 * the order of `citations`. A bracket that names no listed source stays as it is. */
export function citedText(text: string, citations: Citation[]): Cited[] {
  if (citations.length === 0) return [{ text }];
  const numbers = new Map(citations.map((citation, index) => [citation.source_id, index + 1]));
  const parts: Cited[] = [];
  let rest = 0;
  for (const match of text.matchAll(/\s?\[([^\]\s]+)\]/g)) {
    const source = numbers.get(match[1] ?? "");
    if (source === undefined) continue;
    if (match.index > rest) parts.push({ text: text.slice(rest, match.index) });
    parts.push({ source });
    rest = match.index + match[0].length;
  }
  if (rest < text.length) parts.push({ text: text.slice(rest) });
  return parts;
}
