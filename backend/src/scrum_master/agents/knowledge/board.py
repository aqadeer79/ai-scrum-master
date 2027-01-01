"""Lists from the board, such as "show me all the tickets assigned to me".

Code answers these: it reads the question word by word, filters the sprint's tickets, and writes
the list. So a list is never missing a ticket, and a model never has to guess who "me" is. A
question with a word that this does not know is left to the agent.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from scrum_master.agents.deps import AgentDeps, names_in_use
from scrum_master.agents.knowledge.sources import Answer, Source
from scrum_master.contracts import Citation, Sprint, TeamMember, Ticket, TicketStatus, TicketType

MAX_TICKETS = 100
NOBODY = "nobody"
_ORDER = {status: position for position, status in enumerate(TicketStatus)}

_ASKS = re.compile(
    r"^(?:(?:can|could|would|will) you |please |hey |hi )*"
    r"(?:show|list|give|get|tell|display|see|find|what|what's|whats|which|how many|do|does|is|are"
    r"|(?:all )?(?:of )?my (?:tickets|stories|bugs|tasks|issues)$|(?:all )?tickets assigned)\b"
)
# Taken out in this order. What is left at the end was not understood.
_OPENING = re.compile(
    r"^(?:(?:can|could|would|will) you |please |hey |hi )*"
    r"(?:(?:show|give|get|tell|find) (?:me|us)\b)?"
)
_STATUSES: tuple[tuple[TicketStatus, str], ...] = (
    (TicketStatus.READY_FOR_TEST, r"ready (?:for|to) test(?:ing)?"),
    (TicketStatus.READY_TO_SHOWCASE, r"ready (?:for|to) showcase"),
    (TicketStatus.READY_TO_RELEASE, r"ready (?:for|to) release"),
    (TicketStatus.IN_DEVELOPMENT, r"in (?:development|dev|progress)"),
    (TicketStatus.IN_TEST, r"in test(?:ing)?|being tested"),
    (TicketStatus.TO_DO, r"to[ -]?do|not started"),
    (TicketStatus.DONE, r"done|finished|completed|closed"),
)
_UNFINISHED = r"open|unfinished|remaining|not done|left|outstanding|pending"
_BLOCKED = r"blocked|flagged"
_WORKING = r"working on|on (?:my|his|her|their) plate"
_UNASSIGNED = r"unassigned|not assigned(?: to (?:anyone|anybody))?|assigned to (?:nobody|no one)"
_TYPES = ((TicketType.DEFECT, r"bugs?|defects?"), (TicketType.STORY, r"stor(?:y|ies)"))
_NOUN = r"tickets?|issues?|tasks?|items?|work"
_ME = r"me|my|mine|i|i'm|im|myself"
_FILLER = frozenset(
    "show list give get tell display see find what what's whats which how many all the a any of on "
    "in for to is are am do does have has had there s we us our team everyone everything with that "
    "assigned please currently current right now today this sprint sprint's board status you can "
    "every each and their his her".split()
)


@dataclass(frozen=True)
class BoardQuestion:
    person: str | None = None  # A member ID, or NOBODY.
    status: TicketStatus | None = None
    type: TicketType | None = None
    blocked: bool = False
    unfinished: bool = False

    def fits(self, ticket: Ticket) -> bool:
        if self.person == NOBODY and ticket.assignee_id:
            return False
        if self.person not in (None, NOBODY, ticket.assignee_id, ticket.evidence.qa_owner):
            return False
        return (
            self.status in (None, ticket.status)
            and self.type in (None, ticket.type)
            and (ticket.is_blocked or not self.blocked)
            and (ticket.status is not TicketStatus.DONE or not self.unfinished)
        )


def read_question(
    text: str, asker_id: str, members: Mapping[str, TeamMember]
) -> BoardQuestion | None:
    """What to list, or None if any of the question is not understood."""
    rest = re.sub(r"[?!.,:;]+(?=\s|$)", " ", text.casefold().replace("’", "'"))
    rest = " ".join(rest.split())
    if not _ASKS.search(rest):
        return None  # A statement, such as "my tickets are done", is an update.
    rest = _OPENING.sub(" ", rest)

    def take(pattern: str) -> bool:
        nonlocal rest
        rest, found = re.subn(rf"(?<![\w-])(?:{pattern})(?![\w-])", " ", rest)
        return found > 0

    working = take(_WORKING)
    nobody = take(_UNASSIGNED)
    unfinished = take(_UNFINISHED) or working
    statuses = [status for status, pattern in _STATUSES if take(pattern)]
    blocked = take(_BLOCKED)
    types = [kind for kind, pattern in _TYPES if take(pattern)]
    noun = take(_NOUN)
    named = names_in_use(members)
    people = list(
        dict.fromkeys(who for name, who in named.items() if take(rf"{re.escape(name)}(?:'s)?"))
    )
    if take(_ME) and asker_id not in people:
        people.append(asker_id)
    known = set(rest.replace("'s", " ").split()) <= _FILLER
    if not known or not (noun or types or (working and people)):
        return None
    if len(statuses) > 1 or len(types) > 1 or len(people) + nobody > 1:
        return None  # Several at once: the agent can take these one by one.
    return BoardQuestion(
        person=NOBODY if nobody else next(iter(people), None),
        status=next(iter(statuses), None),
        type=next(iter(types), None),
        blocked=blocked,
        unfinished=unfinished,
    )


async def read_board(deps: AgentDeps) -> tuple[Sprint, list[Ticket]]:
    """The running sprint and its tickets now, in the order of the board."""
    sprint = await deps.knowledge_jira.read("get_active_sprint", Sprint)
    tickets = await deps.knowledge_jira.read(
        "search_issues_jql",
        list[Ticket],
        jql=f"sprint = {sprint.sprint_id}",
        limit=MAX_TICKETS,
    )
    return sprint, sorted(tickets, key=lambda t: (_ORDER[t.status], int(t.issue_key.split("-")[1])))


def describe_list(
    question: BoardQuestion,
    sprint: Sprint,
    tickets: Sequence[Ticket],
    asker_id: str,
    members: Mapping[str, TeamMember],
) -> Answer:
    found = [ticket for ticket in tickets if question.fits(ticket)]
    kind = {TicketType.DEFECT: "defect", TicketType.STORY: "story"}.get(question.type, "ticket")
    plural = "stories" if kind == "story" else f"{kind}s"
    words = [
        str(len(found) or "no"),
        *(["unfinished"] if question.unfinished else []),
        *(["blocked"] if question.blocked else []),
        kind if len(found) == 1 else plural,
        *([f"marked {question.status}"] if question.status else []),
    ]
    count = " ".join(words)
    if question.person == NOBODY:
        head = f"{sprint.name} has {count} with no assignee"
    elif question.person == asker_id:
        head = f"You have {count} in {sprint.name}"
    elif question.person:
        head = f"{members[question.person].display_name} has {count} in {sprint.name}"
    else:
        head = f"{sprint.name} has {count}"
    lines = [f"- {_line(ticket, question, members)}" for ticket in found]
    text = "\n".join([f"{head}{':' if found else '.'}", *lines])
    return Answer(text=text, citations=[_citation(sprint)])


def describe_board(
    sprint: Sprint, tickets: Sequence[Ticket], members: Mapping[str, TeamMember]
) -> Source:
    """The whole board, as a source for the agent. Descriptions are left out."""
    lines = [f"{sprint.name} runs from {sprint.start_date} to {sprint.end_date}. Its tickets now:"]
    for ticket in tickets:
        points = "no" if ticket.story_points is None else ticket.story_points
        lines.append(f"- {_line(ticket, BoardQuestion(), members)}, {ticket.type}, {points} points")
    blocked = [ticket.issue_key for ticket in tickets if ticket.is_blocked]
    lines.append(f"Blocked now: {', '.join(blocked) or 'none'}. No other ticket is blocked.")
    return Source(citation=_citation(sprint), text="\n".join(lines).replace("**", ""))


def _line(ticket: Ticket, question: BoardQuestion, members: Mapping[str, TeamMember]) -> str:
    def name(member_id: str | None) -> str:
        return members[member_id].display_name if member_id in members else "nobody"

    parts = [f"**{ticket.issue_key}** {ticket.summary}: {ticket.status}"]
    if ticket.is_blocked:
        by = f" by {', '.join(ticket.blocked_by)}" if ticket.blocked_by else ""
        parts.append(f"blocked{by}")
    tester = ticket.evidence.qa_owner
    if question.person is None or (question.person == tester and tester != ticket.assignee_id):
        parts.append(f"assigned to {name(ticket.assignee_id)}")
        if tester:
            parts.append(f"tested by {name(tester)}")
    return ", ".join(parts)


def _citation(sprint: Sprint) -> Citation:
    return Citation(source_id=f"board-{sprint.sprint_id}", title=f"{sprint.name} board, read now")
