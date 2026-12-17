from scrum_master.contracts import Role, SprintState, TicketStatus
from scrum_master.synthetic.generator import DOCS_DIR, generate


def test_output_is_repeatable():
    assert generate() == generate()
    assert generate(seed=1).tickets != generate(seed=2).tickets


def test_team_and_sprints_support_the_demo():
    data = generate()
    assert {member.role for member in data.members} == set(Role)
    assert [s.name for s in data.sprints] == ["Sprint 11", "Sprint 12", "Sprint 13", "Sprint 14"]
    assert [s.state for s in data.sprints].count(SprintState.ACTIVE) == 1
    for earlier, later in zip(data.sprints, data.sprints[1:], strict=False):
        assert earlier.end_date < later.start_date


def test_tickets_are_consistent():
    data = generate()
    tickets = {ticket.issue_key: ticket for ticket in data.tickets}
    assert len(tickets) == len(data.tickets)
    assert {t.sprint_id for t in data.tickets} == {s.sprint_id for s in data.sprints}
    assert {t.assignee_id for t in data.tickets} <= {m.member_id for m in data.members}
    active = {t.status for t in data.tickets if t.sprint_id == "sprint-14"}
    assert active == set(TicketStatus)
    recalled = tickets["SCRUM-42"]
    assert recalled.sprint_id == "sprint-11"
    assert "Redis timeout" in recalled.blocker.description
    assert recalled.blocker_resolution


def test_committed_documents_are_up_to_date():
    for name, text in generate().documents.items():
        assert (DOCS_DIR / name).read_text(encoding="utf-8") == text, (
            "Run: uv run python -m scrum_master.synthetic.generator"
        )
