"""Which questions code answers from the board, and which it leaves to the agent."""

import pytest

from scrum_master.agents.knowledge.board import NOBODY, BoardQuestion, read_question
from scrum_master.contracts import Role, TeamMember, TicketStatus, TicketType

MEMBERS = {
    name: TeamMember(
        member_id=name,
        team_id="phoenix",
        display_name=name.title(),
        email=f"{name}@example.com",
        role=Role.DEV,
        jira_account_id=f"acc-{name}",
    )
    for name in ("ali", "zara", "sara")
}
MINE = BoardQuestion(person="zara")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("show me all the tickets assigned to me", MINE),
        ("Show me all tickets assigned to Zara", MINE),
        ("my tickets", MINE),
        ("What tickets do I have?", MINE),
        ("How many tickets are assigned to me in this sprint?", MINE),
        ("Can you list Ali's tickets please", BoardQuestion(person="ali")),
        ("What is Ali working on?", BoardQuestion(person="ali", unfinished=True)),
        ("What am I working on right now?", BoardQuestion(person="zara", unfinished=True)),
        ("Which tickets are blocked?", BoardQuestion(blocked=True)),
        ("list my open bugs", BoardQuestion("zara", type=TicketType.DEFECT, unfinished=True)),
        ("Show me the tickets in test", BoardQuestion(status=TicketStatus.IN_TEST)),
        ("which stories are done", BoardQuestion(status=TicketStatus.DONE, type=TicketType.STORY)),
        ("List unassigned tickets", BoardQuestion(person=NOBODY)),
        ("Show all tickets", BoardQuestion()),
    ],
)
def test_plain_lists_are_understood(text, expected):
    assert read_question(text, "zara", MEMBERS) == expected


@pytest.mark.parametrize(
    "text",
    [
        "My tickets are done",  # An update, not a question.
        "I am working on my tickets",
        "Which tickets moved to Ready for Test in the last stand-up?",
        "Which tickets are at risk in the sprint report?",
        "Which tickets are not blocked?",
        "Which tickets are not assigned to me?",
        "What do I need before Ready for Test?",
        "Show me the tickets assigned to Ali and Zara",
        "Who has the most tickets?",
        "Move my tickets to done",
        "What is DFR-12 about?",
        "Show story points assigned per person",
        "Show my tickets from Sprint 13",
    ],
)
def test_anything_else_is_left_to_the_agent(text):
    assert read_question(text, "zara", MEMBERS) is None
