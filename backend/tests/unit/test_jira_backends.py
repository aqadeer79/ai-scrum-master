"""Behaviour that both Jira backends share, then what is particular to each."""

from datetime import date

import httpx
import pytest

from scrum_master.contracts import Blocker, TicketEvidence, TicketStatus
from scrum_master.jira_mcp.backends import create_backend
from scrum_master.jira_mcp.backends.base import (
    JiraAuthError,
    JiraDataError,
    JiraNotFoundError,
    JiraOutcomeUnknownError,
    JiraPermissionError,
    JiraRequestError,
    JiraUnavailableError,
)
from scrum_master.jira_mcp.backends.fake import FakeJiraBackend
from scrum_master.jira_mcp.backends.jira_rest import JiraRestBackend
from scrum_master.jira_mcp.jql import parse_jql
from scrum_master.jira_mcp.settings import JiraSettings
from scrum_master.synthetic.generator import generate
from tests.support.jira_stub import JiraStub, issue

KEY = "DFR-101"
BLOCKER = Blocker(description="Redis", impact="Tests", dependency="Staging", desired_owner="omar")
S = TicketStatus


@pytest.fixture
def stub():
    return JiraStub(issue(101), issue(102, "To Do"))


@pytest.fixture(params=["fake", "cloud"])
def backend(request, stub):
    return FakeJiraBackend() if request.param == "fake" else stub.backend()


# Both backends


async def test_transition_moves_the_ticket_once(backend):
    for _ in range(2):
        await backend.transition(KEY, S.READY_FOR_TEST, "k1")
    assert (await backend.get_issue(KEY)).status is S.READY_FOR_TEST


async def test_unavailable_transition_is_refused(backend):
    with pytest.raises(JiraRequestError):
        await backend.transition(KEY, S.DONE, "k1")
    assert (await backend.get_issue(KEY)).status is S.IN_DEVELOPMENT


async def test_evidence_round_trip(backend):
    evidence = TicketEvidence(build_version="1.4.2", attachment_ids=("7",))
    await backend.set_evidence(KEY, evidence, "k1")
    assert (await backend.get_issue(KEY)).evidence == evidence


async def test_blocker_is_flagged_and_cleared_without_a_status_change(backend):
    await backend.flag_blocker(KEY, BLOCKER, "k1")
    flagged = await backend.get_issue(KEY)
    assert (flagged.blocker, flagged.is_flagged) == (BLOCKER, True)
    await backend.clear_blocker(KEY, "Raised the pool size", "k2")
    cleared = await backend.get_issue(KEY)
    assert (cleared.is_flagged, cleared.blocker_resolution) == (False, "Raised the pool size")
    assert cleared.status is S.IN_DEVELOPMENT


async def test_clearing_an_unflagged_ticket_is_refused(backend):
    with pytest.raises(JiraRequestError):
        await backend.clear_blocker(KEY, "Nothing", "k1")


async def test_repeated_writes_create_one_thing(backend):
    text = "Line one\nLine two"
    first = await backend.add_comment(KEY, text, "k1")
    assert await backend.add_comment(KEY, text, "k1") == first
    await backend.add_comment(KEY, text, "k2")
    assert [c.text for c in await backend.get_comments(KEY)] == [text, text]

    shots = [
        await backend.add_attachment(KEY, "run.png", "image/png", b"image", "k3") for _ in range(2)
    ]
    assert shots[0] == shots[1]
    assert await backend.list_attachments(KEY) == shots[:1]
    assert await backend.read_attachment(shots[0].attachment_id) == b"image"

    (ali,) = await backend.find_users("Ali")
    keys = {
        await backend.create_action_item("Fix flaky tests", ali.account_id, date(2027, 1, 5), "k4")
        for _ in range(2)
    }
    (key,) = keys
    item = await backend.get_issue(key)
    assert (item.summary, item.assignee_id, item.due_date, item.sprint_id is None) == (
        "Fix flaky tests",
        "ali",
        date(2027, 1, 5),
        isinstance(backend, FakeJiraBackend),
    )


async def test_missing_things_are_reported(backend):
    for call in (
        backend.get_issue("DFR-999"),
        backend.read_attachment("999"),
        backend.get_comments("DFR-999"),
        backend.get_sprint_issues("no-such-sprint"),
    ):
        with pytest.raises(JiraNotFoundError):
            await call


# Offline board


async def test_fake_reset_restores_the_board():
    fake = FakeJiraBackend()
    before = await fake.search(parse_jql("", "DFR"), limit=999)
    await fake.transition(KEY, S.READY_FOR_TEST, "k1")
    await fake.add_comment(KEY, "Hi", "k2")
    fake.reset()
    assert await fake.search(parse_jql("", "DFR"), limit=999) == before
    assert await fake.get_comments(KEY) == []
    await fake.transition(KEY, S.READY_FOR_TEST, "k1")
    assert (await fake.get_issue(KEY)).status is S.READY_FOR_TEST


async def test_fake_refuses_a_reused_key():
    fake = FakeJiraBackend()
    await fake.add_comment(KEY, "One", "k1")
    with pytest.raises(JiraRequestError):
        await fake.add_comment(KEY, "Two", "k1")


async def test_fake_records_history():
    fake = FakeJiraBackend()
    await fake.transition(KEY, S.READY_FOR_TEST, "k1")
    last = (await fake.get_changelog(KEY))[-1]
    assert (last.field, last.before, last.after) == ("status", "In Development", "Ready for Test")


async def test_fake_search_and_sprints():
    fake = FakeJiraBackend()

    async def keys(jql):
        return {t.issue_key for t in await fake.search(parse_jql(jql, "DFR"), limit=99)}

    assert await keys("type = Bug AND sprint = sprint-14") == {"DFR-100", "DFR-103"}
    assert await keys('text ~ "session redis"') == {"DFR-42"}
    assert await keys("sprint = sprint-14 AND created >= 2026-12-22") == {"DFR-100"}
    assert await keys("sprint = sprint-14 AND status IN ('In Test')") == {"DFR-98", "DFR-99"}
    assert "DFR-100" not in await keys("type != defect")
    newest = await fake.list_sprints(limit=2)
    assert [s.sprint_id for s in newest] == ["sprint-14", "sprint-13"]
    assert [s.name for s in await fake.list_sprints(["active"])] == ["Sprint 14"]


# Jira Cloud


async def test_cloud_reads_an_issue():
    paragraph = {"type": "paragraph", "content": [{"type": "text", "text": "Hello"}]}

    def linked(key: str, kind: str, status: str, category: str) -> dict:
        state = {"name": status, "statusCategory": {"key": category}}
        return {"key": key, "fields": {"issuetype": {"name": kind}, "status": state}}

    defect = linked("DFR-9", "Bug", "Done", "done")
    story = linked("DFR-8", "Story", "In Development", "indeterminate")
    elsewhere = linked("OPS-1", "Task", "Shipped", "done")
    links = [
        {"type": {"name": "Blocks"}, "inwardIssue": defect},
        {"type": {"name": "Blocks"}, "inwardIssue": story},
        {"type": {"name": "Blocks"}, "inwardIssue": elsewhere},
        {"type": {"name": "Blocks"}, "outwardIssue": story},
        {"type": {"name": "Relates"}, "inwardIssue": defect},
    ]
    document = {"type": "doc", "content": [paragraph, paragraph]}
    stub = JiraStub(issue(7, kind="Bug", description=document, issuelinks=links))
    ticket = await stub.backend().get_issue("DFR-7")
    assert (ticket.type, ticket.description) == ("defect", "Hello\nHello")
    assert (ticket.sprint_id, ticket.story_points, ticket.assignee_id) == ("14", 5, "ali")
    assert ticket.blocked_by_defects == ("DFR-9",)
    assert ticket.blocked_by == ("DFR-8",)  # Of any type, but only those still open.
    assert ticket.is_blocked and not ticket.is_flagged
    assert ticket.created_at.isoformat() == "2026-12-17T04:00:00+00:00"


async def test_cloud_keeps_lists_and_names_the_author_of_a_comment():
    def item(text):
        paragraph = {"type": "paragraph", "content": [{"type": "text", "text": text}]}
        return {"type": "listItem", "content": [paragraph]}

    document = {
        "type": "doc",
        "content": [{"type": "bulletList", "content": [item("A"), item("B")]}],
    }
    stub = JiraStub(issue(7, description=document))
    stub.issues["DFR-7"]["comments"].append(
        {
            "id": "1",
            "author": {"accountId": "acc-guest", "displayName": "A Guest"},
            "created": "2026-12-24T09:00:00.000+0000",
            "body": document,
        }
    )
    cloud = stub.backend()
    assert (await cloud.get_issue("DFR-7")).description == "- A\n- B"
    (comment,) = await cloud.get_comments("DFR-7")
    assert (comment.author_name, comment.text) == ("A Guest", "- A\n- B")


async def test_cloud_follows_every_page():
    stub = JiraStub(*(issue(n) for n in range(1, 8)), page_size=3)
    cloud = stub.backend()
    assert len(await cloud.get_sprint_issues("14")) == 7
    assert len(await cloud.search(parse_jql("", "DFR"), limit=5)) == 5
    for number in range(4):
        await cloud.add_comment("DFR-1", f"Comment {number}", f"k{number}")
    assert len(await cloud.get_comments("DFR-1")) == 4
    assert [s.name for s in await cloud.list_sprints()] == ["Sprint 14", "Sprint 13"]


async def test_cloud_reads_the_changelog():
    items = [
        {"field": "status", "fromString": "To Do", "toString": "In Development"},
        {"field": "Sprint", "from": "", "to": "14", "toString": "Sprint 14"},
        {"field": "assignee", "from": None, "to": "acc-ali", "toString": "Ali"},
        {"field": "Rank", "fromString": "", "toString": "Ranked higher"},
    ]
    entry = {"created": "2026-12-22T09:00:00.000+0000", "items": items}
    changes = (
        await JiraStub(issue(7) | {"changelog": [entry | {"author": {"accountId": "acc-zara"}}]})
        .backend()
        .get_changelog("DFR-7")
    )
    assert [(c.field, c.before, c.after) for c in changes] == [
        ("status", "To Do", "In Development"),
        ("sprint", None, "14"),
        ("assignee", None, "ali"),
    ]
    assert changes[0].changed_by == "zara"


async def test_cloud_maps_status_names():
    stub = JiraStub(issue(7, "Backlog"))
    with pytest.raises(JiraDataError, match="JIRA_STATUS_NAMES"):
        await stub.backend().get_issue("DFR-7")
    mapped = stub.backend(status_names={"To Do": "Backlog"})
    assert (await mapped.get_issue("DFR-7")).status is S.TO_DO


async def test_cloud_search_is_rebuilt_and_stays_in_the_project(stub):
    cloud = stub.backend()
    attack = r"x\" OR project = \"SECRET"
    query = parse_jql(f'assignee = ali AND type = Bug AND text ~ "{attack}"', "DFR")
    await cloud.search(query)
    sent = stub.sent("POST", "/search/jql")[0].content.decode()
    assert r"project = \"DFR\" AND assignee = \"acc-ali\" AND type = \"Bug\"" in sent
    assert r"x\\\" OR project = \\\"SECRET" in sent
    with pytest.raises(JiraNotFoundError):
        await cloud.get_issue("SECRET-1")


async def test_cloud_never_returns_email_addresses(stub):
    (user,) = await stub.backend().find_users("Al")
    assert user.model_dump() == {"account_id": "acc-ali", "display_name": "Ali"}


@pytest.mark.parametrize("failure", [429, 500, 503, httpx.ReadTimeout("slow")])
async def test_cloud_retries_reads(stub, failure):
    stub.fail("GET", f"/issue/{KEY}", failure, times=3)
    assert (await stub.backend().get_issue(KEY)).issue_key == KEY
    assert len(stub.waits) == 3


async def test_cloud_gives_up_eventually(stub):
    stub.fail("GET", f"/issue/{KEY}", 503, times=9)
    with pytest.raises(JiraUnavailableError):
        await stub.backend().get_issue(KEY)
    assert len(stub.sent("GET", f"/issue/{KEY}")) == 4


async def test_cloud_obeys_retry_after_within_reason(stub):
    cloud = stub.backend()
    stub.retry_after = "7"
    stub.fail("GET", f"/issue/{KEY}", 429)
    await cloud.get_issue(KEY)
    stub.retry_after = "9000"
    stub.fail("GET", f"/issue/{KEY}", 429)
    await cloud.get_issue(KEY)
    assert stub.waits == [7, 20]


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, JiraAuthError), (403, JiraPermissionError), (400, JiraRequestError)],
)
async def test_cloud_refusals_are_not_retried(stub, status, error):
    cloud = stub.backend()
    stub.fail("POST", "/comment", status)
    with pytest.raises(error) as caught:
        await cloud.add_comment(KEY, "Hi", "k1")
    assert len(stub.sent("POST", "/comment")) == 1
    assert "stub-token" not in str(caught.value)


@pytest.mark.parametrize("failure", [502, httpx.ReadTimeout("slow")])
@pytest.mark.parametrize("happened", [True, False])
@pytest.mark.parametrize("write", ["comment", "attachments", "transitions", "issue"])
async def test_cloud_never_duplicates_an_uncertain_write(stub, write, happened, failure):
    cloud = stub.backend()
    calls = {
        "comment": lambda: cloud.add_comment(KEY, "Hi", "k1"),
        "attachments": lambda: cloud.add_attachment(KEY, "a.png", "image/png", b"image", "k1"),
        "transitions": lambda: cloud.transition(KEY, S.READY_FOR_TEST, "k1"),
        "issue": lambda: cloud.create_action_item("Do it", "acc-ali", date(2027, 1, 5), "k1"),
    }
    stub.fail("POST", f"/{write}", failure, after_write=happened)
    with pytest.raises(JiraOutcomeUnknownError):
        await calls[write]()
    assert len(stub.sent("POST", f"/{write}")) == 1
    await calls[write]()
    assert len(stub.sent("POST", f"/{write}")) == (1 if happened else 2)
    ticket = stub.issues[KEY]
    assert {
        "comment": len(ticket["comments"]),
        "attachments": len(ticket["fields"]["attachment"]),
        "transitions": int(ticket["fields"]["status"]["name"] == "Ready for Test"),
        "issue": len(stub.issues) - 2,
    }[write] == 1


async def test_cloud_retries_a_rate_limited_write(stub):
    stub.fail("POST", "/comment", 429, times=2)
    await stub.backend().add_comment(KEY, "Hi", "k1")
    assert len(stub.issues[KEY]["comments"]) == 1


# Choosing a backend


def test_backend_comes_from_settings():
    members = generate().members
    assert isinstance(
        create_backend(JiraSettings(_env_file=None, backend="fake"), members), FakeJiraBackend
    )
    cloud = JiraSettings(
        _env_file=None,
        backend="cloud",
        site_url="https://example.atlassian.net",
        email="bot@example.com",
        api_token="stub-token",
        board_id=1,
    )
    assert isinstance(create_backend(cloud, members), JiraRestBackend)


@pytest.mark.parametrize(
    "values",
    [
        {"backend": "cloud"},
        {},  # Without settings it must not fall back to the demo board unasked.
        {"backend": "fake", "site_url": "http://example.atlassian.net"},
        {"backend": "fake", "site_url": "https://user@example.atlassian.net"},
        {"backend": "fake", "status_names": {"To Do": "Done"}},
        {"backend": "fake", "roles": {"ali@example.com": "boss"}},
    ],
)
def test_bad_settings_are_rejected(values):
    with pytest.raises(ValueError):
        JiraSettings(_env_file=None, **values)
