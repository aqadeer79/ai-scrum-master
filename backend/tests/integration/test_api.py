"""The web API (U5)."""

import asyncio
import socket

import httpx
import pytest
import uvicorn

from scrum_master.api.app import create_api
from scrum_master.contracts import StreamEvent, TicketStatus, new_id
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
    replies = (await ali.say(f"SCRUM-101 {READY_FOR_TEST}")).json()
    assert "moved to Ready for Test" in replies[-1]["text"]
    board = (await ali.get("/board")).json()
    (ticket,) = [item for item in board["tickets"] if item["issue_key"] == "SCRUM-101"]
    assert ticket["status"] == "Ready for Test"

    closed = (await hina.post(f"/standups/{standup['standup_id']}/close")).json()
    assert "Ali, SCRUM-101" in closed["summary"]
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
    replies = (await ali.say(f"SCRUM-101 {READY_FOR_TEST}")).json()
    original = replies[-1]["outcomes"][0]["results"][0]["action_id"]
    body = {
        "request_id": "request-1",
        "target_status": "In Development",
        "reason": "The build is broken",
        "corrects_action_id": original,
    }
    refused = (await ali.post("/tickets/SCRUM-101/override", body)).json()
    assert refused["outcome"] == "denied" and refused["policy"]["clause_id"] == "GP-6"

    body["request_id"] = "request-2"
    for _ in range(2):  # Pressing the button twice is harmless.
        result = (await hina.post("/tickets/SCRUM-101/override", body)).json()
    assert result["status"] == "In Development"
    assert await team.status("SCRUM-101") is TicketStatus.IN_DEVELOPMENT
    entries = (await hina.get("/audit", action_id=result["action_id"])).json()
    assert {entry["corrects_action_id"] for entry in entries} == {original}
    # The original entries are still there, and the channel heard about the correction once.
    assert len((await hina.get("/audit", action_id=original)).json()) == 2
    posted = (await ali.get("/channels/standup/messages")).json()
    assert sum(message["text"].startswith("Hina: SCRUM-101") for message in posted) == 1


async def test_a_screenshot_lets_qa_pass_a_ticket(sign_in, team):
    hina, sara = await sign_in("hina"), await sign_in("sara")
    await hina.post("/teams/phoenix/standups/run-now")
    upload = {"params": {"request_id": "upload-01", "filename": "run 1.png"}, "content": PNG}
    result = (await sara.post("/tickets/SCRUM-98/evidence", **upload)).json()
    assert result["outcome"] == "succeeded", result
    replies = (await sara.say("SCRUM-98 tests passed, ready to showcase")).json()
    assert "moved to Ready to Showcase" in replies[1]["text"]
    assert replies[2]["prompt"]["kind"] == "pdm_approval"


async def test_evidence_must_be_a_small_image(sign_in):
    sara = await sign_in("sara")
    params = {"request_id": "upload-01", "filename": "run.png"}
    result = await sara.post("/tickets/SCRUM-98/evidence", params=params, content=b"%PDF-1.7")
    assert result.json()["policy"]["clause_id"] == "GP-9"
    large = await sara.post(
        "/tickets/SCRUM-98/evidence", params=params, content=b"0" * (5 * 1024 * 1024 + 1)
    )
    assert large.status_code == 413
    params["filename"] = "../../etc/passwd"
    unsafe = await sara.post("/tickets/SCRUM-98/evidence", params=params, content=PNG)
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
