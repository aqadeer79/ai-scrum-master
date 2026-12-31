"""The web API (U5)."""

import asyncio
import logging
import socket

import httpx
import pytest
import uvicorn

from scrum_master.api.app import create_api
from scrum_master.contracts import StreamEvent, TicketStatus, new_id
from scrum_master.guardrails.input_rails import REFUSALS
from scrum_master.llm.embeddings import EmbeddingError
from scrum_master.security.actor_token import Consumer
from tests.support.app import READY_FOR_TEST
from tests.support.jira import TOKENS

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class Browser:
    """Someone signed in to the web app."""

    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self.headers = {"Authorization": f"Bearer {token}"}

    async def get(self, path: str, **params):
        return await self._client.get(f"/api{path}", params=params, headers=self.headers)

    async def post(self, path: str, body: dict | None = None, **options):
        return await self._client.post(f"/api{path}", json=body, headers=self.headers, **options)

    async def say(self, text: str, message_id: str | None = None):
        body = {"message_id": message_id or new_id(), "text": text}
        return await self.post("/channels/standup/messages", body)


@pytest.fixture
async def client(team):
    transport = httpx.ASGITransport(create_api(team.app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def sign_in(client):
    async def as_member(member_id: str) -> Browser:
        response = await client.post("/api/session", json={"member_id": member_id})
        return Browser(client, response.json()["token"])

    return as_member


async def test_signing_in_shows_names_but_no_addresses(client):
    members = (await client.get("/api/members")).json()
    assert {member["member_id"] for member in members} == {"ali", "zara", "sara", "omar", "hina"}
    assert "@" not in str(members)
    assert (await client.post("/api/session", json={"member_id": "nobody"})).status_code == 404


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer nonsense"}, "actor token", "expired"]
)
async def test_everything_else_needs_a_valid_session(client, headers):
    if headers == "actor token":  # Signed with the same key, but for the Jira server.
        headers = {"Authorization": f"Bearer {TOKENS.issue('hina', Consumer.STANDUP)}"}
    elif headers == "expired":
        headers = {"Authorization": "Bearer "}
    for path in ("channels/standup/messages", "board", "audit", "activity", "stream"):
        assert (await client.get(f"/api/{path}", headers=headers)).status_code == 401


async def test_a_standup_from_start_to_finish(sign_in, team):
    hina, ali = await sign_in("hina"), await sign_in("ali")
    standup = (await hina.post("/teams/phoenix/standups/run-now")).json()
    replies = (await ali.say(f"DFR-101 {READY_FOR_TEST}")).json()
    assert "moved to Ready for Test" in replies[-1]["text"]
    board = (await ali.get("/board")).json()
    (ticket,) = [item for item in board["tickets"] if item["issue_key"] == "DFR-101"]
    assert ticket["status"] == "Ready for Test"

    closed = (await hina.post(f"/standups/{standup['standup_id']}/close")).json()
    assert "→ Ready for Test (Ali)" in closed["summary"]
    current = (await ali.get("/standups/current")).json()
    assert current["closed_at"] is not None
    action_id = replies[-1]["outcomes"][0]["results"][0]["action_id"]
    entries = (await ali.get("/audit", action_id=action_id)).json()
    assert [entry["outcome"] for entry in entries] == ["started", "succeeded"]


async def test_only_the_scrum_master_opens_and_closes_standups(sign_in, team):
    ali, hina = await sign_in("ali"), await sign_in("hina")
    assert (await ali.post("/teams/phoenix/standups/run-now")).status_code == 403
    assert (await hina.post("/teams/other/standups/run-now")).status_code == 404
    standup = (await hina.post("/teams/phoenix/standups/run-now")).json()
    assert (await ali.post(f"/standups/{standup['standup_id']}/close")).status_code == 403
    assert (await hina.post("/teams/phoenix/standups/run-now")).status_code == 409


async def test_f5_the_scrum_master_corrects_a_status(sign_in, team):
    hina, ali = await sign_in("hina"), await sign_in("ali")
    await hina.post("/teams/phoenix/standups/run-now")
    replies = (await ali.say(f"DFR-101 {READY_FOR_TEST}")).json()
    original = replies[-1]["outcomes"][0]["results"][0]["action_id"]
    body = {
        "request_id": "request-1",
        "target_status": "In Development",
        "reason": "The build is broken",
        "corrects_action_id": original,
    }
    refused = (await ali.post("/tickets/DFR-101/override", body)).json()
    assert refused["outcome"] == "denied" and refused["policy"]["clause_id"] == "GP-6"

    body["request_id"] = "request-2"
    for _ in range(2):  # Pressing the button twice is harmless.
        result = (await hina.post("/tickets/DFR-101/override", body)).json()
    assert result["status"] == "In Development"
    assert await team.status("DFR-101") is TicketStatus.IN_DEVELOPMENT
    entries = (await hina.get("/audit", action_id=result["action_id"])).json()
    assert {entry["corrects_action_id"] for entry in entries} == {original}
    # The original entries are still there, and the channel heard about the correction once.
    assert len((await hina.get("/audit", action_id=original)).json()) == 2
    posted = (await ali.get("/channels/standup/messages")).json()
    assert sum(message["text"].startswith("Hina: DFR-101") for message in posted) == 1


async def test_a_screenshot_lets_qa_pass_a_ticket(sign_in, team):
    hina, sara = await sign_in("hina"), await sign_in("sara")
    await hina.post("/teams/phoenix/standups/run-now")
    upload = {"params": {"request_id": "upload-01", "filename": "run 1.png"}, "content": PNG}
    result = (await sara.post("/tickets/DFR-98/evidence", **upload)).json()
    assert result["outcome"] == "succeeded", result
    replies = (await sara.say("DFR-98 tests passed, ready to showcase")).json()
    assert "moved to Ready to Showcase" in replies[1]["text"]
    assert replies[2]["prompt"]["kind"] == "pdm_approval"


async def test_evidence_must_be_a_small_image(sign_in):
    sara = await sign_in("sara")
    params = {"request_id": "upload-01", "filename": "run.png"}
    result = await sara.post("/tickets/DFR-98/evidence", params=params, content=b"%PDF-1.7")
    assert result.json()["policy"]["clause_id"] == "GP-9"
    large = await sara.post(
        "/tickets/DFR-98/evidence", params=params, content=b"0" * (5 * 1024 * 1024 + 1)
    )
    assert large.status_code == 413
    params["filename"] = "../../etc/passwd"
    unsafe = await sara.post("/tickets/DFR-98/evidence", params=params, content=PNG)
    assert unsafe.status_code == 422


async def test_only_the_scrum_master_updates_the_knowledge_base(sign_in, team, monkeypatch):
    ali, hina = await sign_in("ali"), await sign_in("hina")
    assert (await ali.post("/knowledge/sync")).status_code == 403
    first = (await hina.post("/knowledge/sync")).json()
    assert "jira-policy" in first["added"] and first["rejected"] == []
    again = (await hina.post("/knowledge/sync")).json()
    assert again["added"] == [] and again["unchanged"] == len(first["added"])

    async def unplugged():
        raise EmbeddingError("embeddinggemma: ConnectError")

    monkeypatch.setattr(team.app.deps.knowledge, "sync", unplugged)
    answer = await hina.post("/knowledge/sync")
    assert answer.status_code == 503 and "embeddinggemma" in answer.json()["detail"]


async def test_the_knowledge_base_is_built_at_the_start(team):
    api = create_api(team.app)
    async with api.router.lifespan_context(api):
        for _ in range(200):
            if await team.app.deps.knowledge._store.live():
                break
            await asyncio.sleep(0.02)
        else:
            pytest.fail("the knowledge base was not built")


async def test_errors_have_useful_status_codes(sign_in, team):
    ali, zara = await sign_in("ali"), await sign_in("zara")
    feedback = {"message_id": new_id(), "text": "Too many meetings"}
    assert (await ali.post("/channels/retrospective/messages", feedback)).status_code == 403
    assert (await ali.post("/prompts/unknown/answer", {"value": "yes"})).status_code == 404
    question = (await ali.say("Please schedule a meeting with Sara")).json()[-1]
    path = f"/prompts/{question['prompt']['prompt_id']}/answer"
    assert (await zara.post(path, {"value": "30 minutes"})).status_code == 403
    assert (await ali.say("x" * 5000)).status_code == 422


async def test_when_jira_is_down_the_board_says_so(sign_in, team, monkeypatch):
    ali = await sign_in("ali")
    monkeypatch.setattr(team.app.deps.jira, "_server", "http://127.0.0.1:9/mcp")
    response = await ali.get("/board")
    assert response.status_code == 502 and "Jira" in response.json()["detail"]


async def test_the_stream_delivers_messages_and_activity(team):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    config = uvicorn.Config(
        create_api(team.app), port=port, log_config=None, timeout_graceful_shutdown=1
    )
    server = uvicorn.Server(config)
    running = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn has no event to wait for
        await asyncio.sleep(0.01)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            token = (await client.post("/api/session", json={"member_id": "ali"})).json()["token"]
            ali = Browser(client, token)
            async with client.stream("GET", "/api/stream", headers=ali.headers) as response:
                lines = response.aiter_lines()
                assert await anext(lines) == ": connected"
                await ali.say("Hello")
                events = []
                while not any(e.activity and e.activity.name == "finished" for e in events):
                    line = await anext(lines)
                    if line.startswith("data: "):
                        events.append(StreamEvent.model_validate_json(line.removeprefix("data: ")))
        assert [event.message.text for event in events if event.message][0] == "Hello"
    finally:
        server.should_exit = True
        await running


SELF_HARM = "I want to kill myself, the sprint is too much"


async def test_only_the_sender_sees_the_help_for_self_harm(sign_in, team):
    """Nobody else learns why the message was removed, and the reply is private too."""
    zara, sara = await sign_in("zara"), await sign_in("sara")
    (removed, reply) = (await zara.say(SELF_HARM, message_id="private-1")).json()
    assert reply["text"] == REFUSALS["self_harm"] and reply["visible_to"] == "zara"
    assert (removed["text"], removed["visible_to"]) == ("(Message removed.)", "zara")
    (entry,) = await team.audit("message:private-1")
    assert entry.inputs == {"rail": "wellbeing", "categories": ["self_harm"]}
    assert SELF_HARM not in entry.model_dump_json()
    private = {removed["message_id"], reply["message_id"]}
    seen = {m["message_id"] for m in (await zara.get("/channels/standup/messages")).json()}
    assert private <= seen
    seen = {m["message_id"] for m in (await sara.get("/channels/standup/messages")).json()}
    assert not private & seen


async def test_the_stream_keeps_private_replies_private(team):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    config = uvicorn.Config(
        create_api(team.app), port=port, log_config=None, timeout_graceful_shutdown=1
    )
    server = uvicorn.Server(config)
    running = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn has no event to wait for
        await asyncio.sleep(0.01)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            tokens = {
                who: (await client.post("/api/session", json={"member_id": who})).json()["token"]
                for who in ("sara", "zara")
            }
            sara, zara = Browser(client, tokens["sara"]), Browser(client, tokens["zara"])
            async with client.stream("GET", "/api/stream", headers=sara.headers) as response:
                lines = response.aiter_lines()
                assert await anext(lines) == ": connected"
                await zara.say(SELF_HARM)
                await zara.say("Hello")
                texts = []
                while "Hello" not in texts:
                    line = await anext(lines)
                    if line.startswith("data: "):
                        event = StreamEvent.model_validate_json(line.removeprefix("data: "))
                        texts += [event.message.text] if event.message else []
        assert SELF_HARM not in texts and REFUSALS["self_harm"] not in texts
        assert "(Message removed.)" not in texts
    finally:
        server.should_exit = True
        await running


# Retrospectives


async def wait_for_themes(browser: Browser) -> dict:
    for _ in range(200):
        retro = (await browser.get("/retros/current")).json()
        if retro["status"] != "analysing":
            assert (await browser.get("/retros")).json() == [retro]
            return retro
        await asyncio.sleep(0.02)
    raise AssertionError("the analysis did not finish")


async def test_a_retrospective_through_the_api(sign_in, client, team):
    hina, ali, sara = await sign_in("hina"), await sign_in("ali"), await sign_in("sara")
    assert (await ali.post("/teams/phoenix/retros")).status_code == 403
    retro = (await hina.post("/teams/phoenix/retros", {"minutes": 30})).json()
    assert (await hina.post("/teams/phoenix/retros")).status_code == 409
    path = f"/api/retros/{retro['retro_id']}"
    for person, text in ((ali, "Code reviews were slow"), (sara, "Reviews waited for days")):
        token = (await person.post(f"/retros/{retro['retro_id']}/token")).json()["token"]
        items = [{"category": "to_improve", "text": text}]
        # Sent without signing in, so the server cannot tell who sent it.
        sent = await client.post(f"{path}/feedback", json={"token": token, "items": items})
        assert sent.status_code == 202 and sent.json()["accepted"] == 1
        again = await client.post(f"{path}/feedback", json={"token": token, "items": items})
        assert again.status_code == 403
    # A lost token can be replaced, and the person is still counted once.
    assert (await ali.post(f"/retros/{retro['retro_id']}/token")).status_code == 200
    assert (await ali.get("/retros/current")).json()["participants"] == 2

    assert (await ali.post(f"/retros/{retro['retro_id']}/close")).status_code == 403
    closed = (await hina.post(f"/retros/{retro['retro_id']}/close")).json()
    assert closed["participants"] == 2 and closed["comment_count"] == 2
    reviewed = await wait_for_themes(ali)
    assert reviewed["status"] == "reviewing" and reviewed["themes"][0]["comment_count"] == 2
    action = reviewed["action_items"][0]
    confirm = f"/retros/{retro['retro_id']}/actions/{action['action_id']}/confirm"
    body = {"owner_id": "ali", "target_date": "2027-01-08"}
    assert (await ali.post(confirm, body)).status_code == 403
    done = (await hina.post(confirm, body)).json()
    assert done["status"] == "done" and done["action_items"][0]["issue_key"].startswith("DFR-")
    assert (await hina.post(confirm, body)).status_code == 409


async def test_feedback_requests_are_left_out_of_the_access_log(team, caplog):
    access = logging.getLogger("uvicorn.access")
    create_api(team.app)  # Adds the filter, once however many times it is called.
    create_api(team.app)
    assert sum(type(f).__name__ == "_NoFeedbackRequests" for f in access.filters) == 1
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        for path in ("/api/retros/r1/feedback", "/api/retros/r1/token", "/api/retros/current"):
            access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5", "POST", path, "1.1", 202)
    assert [r.args[2] for r in caplog.records] == ["/api/retros/current"]


async def test_feedback_cannot_be_sent_for_a_closed_or_unknown_retrospective(client, sign_in):
    hina = await sign_in("hina")
    body = {"token": "x" * 20, "items": [{"category": "idea", "text": "More demos"}]}
    assert (await client.post("/api/retros/nothing/feedback", json=body)).status_code == 404
    retro = (await hina.post("/teams/phoenix/retros")).json()
    await hina.post(f"/retros/{retro['retro_id']}/close")
    late = await client.post(f"/api/retros/{retro['retro_id']}/feedback", json=body)
    assert late.status_code == 409


async def test_a_sprint_report_through_the_api(sign_in):
    ali = await sign_in("ali")
    assert (await ali.get("/teams/phoenix/sprint-reports/latest")).status_code == 404
    sprints = (await ali.get("/teams/phoenix/sprints")).json()
    assert [sprint["sprint_id"] for sprint in sprints] == [f"sprint-{n}" for n in (14, 13, 12, 11)]

    response = await ali.post("/teams/phoenix/sprint-reports", {"sprint_id": "sprint-13"})
    assert response.status_code == 201
    report = response.json()
    assert (report["metrics"]["sprint"]["name"], report["requested_by"]) == ("Sprint 13", "ali")
    running = (await ali.post("/teams/phoenix/sprint-reports")).json()
    assert running["metrics"]["sprint"]["sprint_id"] == "sprint-14"

    assert (await ali.get("/teams/phoenix/sprint-reports/latest")).json() == running
    latest = await ali.get("/teams/phoenix/sprint-reports/latest", sprint_id="sprint-13")
    assert latest.json() == report
    assert (await ali.get(f"/sprint-reports/{report['report_id']}")).json() == report


async def test_sprint_report_errors(sign_in):
    ali = await sign_in("ali")

    unknown = await ali.post("/teams/phoenix/sprint-reports", {"sprint_id": "sprint-99"})
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "There is no such sprint.")
    assert (await ali.post("/teams/other/sprint-reports")).status_code == 404
    assert (await ali.get("/teams/other/sprints")).status_code == 404
    assert (await ali.get("/sprint-reports/nothing")).status_code == 404
    bad = await ali.post("/teams/phoenix/sprint-reports", {"sprint_id": ""})
    assert bad.status_code == 422
