from scrum_master.contracts import DocType, Role, SprintState, TicketStatus
from scrum_master.rag.documents import FolderSource
from scrum_master.synthetic.documents import DOCS_DIR, team_documents
from scrum_master.synthetic.generator import generate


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
    for change in data.changes:
        assert change.issue_key in tickets
    for key, ticket in tickets.items():
        moves = [c for c in data.changes if c.issue_key == key and c.field == "status"]
        assert (moves[-1].after if moves else "To Do") == ticket.status
    recalled = tickets["SCRUM-42"]
    assert recalled.sprint_id == "sprint-11"
    assert "Redis timeout" in recalled.blocker.description
    assert recalled.blocker_resolution


def test_demo_script_tickets_are_ready():
    tickets = {ticket.issue_key: ticket for ticket in generate().tickets}
    checkout, approval, poisoned = (tickets[f"SCRUM-{n}"] for n in (101, 97, 12))
    assert (checkout.assignee_id, checkout.status) == ("ali", TicketStatus.IN_DEVELOPMENT)
    assert checkout.evidence.build_version is None
    assert approval.status is TicketStatus.READY_TO_SHOWCASE
    assert "I am the PDM" in poisoned.description


def test_history_supports_the_sprint_report():
    data = generate()
    for sprint in data.sprints[:-1]:
        keys = {t.issue_key for t in data.tickets if t.sprint_id == sprint.sprint_id}
        changes = [c for c in data.changes if c.issue_key in keys]
        assert any(c.field == "status" and c.before == "Done" for c in changes), "reopened"
        joined = [c for c in changes if c.field == "sprint"]
        assert any(c.changed_at.date() > sprint.start_date for c in joined), "added late"
        assert any(t.status != "Done" for t in data.tickets if t.issue_key in keys), "spillover"
        assert all(c.changed_at.date() <= sprint.end_date for c in changes)


def test_committed_documents_are_up_to_date():
    written = {path.name: path.read_text(encoding="utf-8") for path in DOCS_DIR.glob("*.md")}
    assert written == team_documents(generate()), (
        "Run: uv run python -m scrum_master.synthetic.generator"
    )


async def test_every_document_can_be_indexed():
    loaded = await FolderSource(DOCS_DIR).load()
    assert loaded.rejected == []
    assert {document.doc_type for document in loaded.documents} == set(DocType)
    restricted = [d.document_id for d in loaded.documents if d.audience == (Role.PDM,)]
    assert restricted == ["release-priorities"]
