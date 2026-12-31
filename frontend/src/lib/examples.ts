import type { MemberSummary, TeamMember, Ticket, TicketStatus } from "@/contracts";

export interface Example {
  label: string;
  text: string;
}

/**
 * Starting points for a message, about real tickets on the board. The person replaces the parts in
 * brackets. An example is left out if no ticket fits it.
 */
export function messageExamples(
  me: TeamMember,
  members: MemberSummary[],
  tickets: Ticket[],
): Example[] {
  const find = (status: TicketStatus, mine = false) =>
    tickets.find((t) => t.status === status && (!mine || t.assignee_id === me.member_id));
  const examples: Example[] = [];
  const add = (label: string, ticket: Ticket | undefined, text: string) => {
    if (ticket) examples.push({ label, text: `${ticket.issue_key} ${text}` });
  };

  if (me.role === "dev") {
    const current = find("In Development", true);
    add("Start work", find("To Do", true), "I started work on this today");
    add(
      "Ready for test",
      current,
      "is ready for test. MR: <link>, build <version>, testing notes: <what you checked>",
    );
    add(
      "Blocked",
      current,
      "is blocked by <what>. Impact: <what cannot be done>. Dependency: <what you wait for>. Owner: <name>",
    );
  }
  if (me.role === "qa") {
    add("Start testing", find("Ready for Test"), "I am testing this now. Environment: <where>");
    add("QA passed", find("In Test"), "passed QA, ready to showcase");
  }
  const other = members.find((member) => member.member_id !== me.member_id);
  if (other) {
    examples.push({
      label: "Meeting",
      text: `Schedule a 30 minute meeting with ${other.display_name} tomorrow about <topic>`,
    });
  }
  return examples;
}
