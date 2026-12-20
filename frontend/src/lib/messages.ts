import type { ChannelKind, ChannelMessage, TeamMember } from "@/contracts";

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
