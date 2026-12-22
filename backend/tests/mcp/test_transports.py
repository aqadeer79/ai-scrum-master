"""The same session over stdio and over HTTP, against a real server process."""

import asyncio
import os
import socket
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.models import LlmResponse
from google.genai import types
from mcp import StdioServerParameters
from mcp.client import Client

from scrum_master.agents.knowledge.agent import KNOWLEDGE_TOOLS
from scrum_master.agents.knowledge.sources import FALLBACK
from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.agents.toolsets import jira_toolset
from scrum_master.contracts import ModelTask, new_id
from scrum_master.db.bootstrap import prepare_database
from scrum_master.jira_mcp.catalog import CONSUMER_TOOLS
from scrum_master.jira_mcp.client import JiraToolError, JiraTools
from scrum_master.llm.router import ModelRouter
from scrum_master.security.actor_token import Consumer
from tests.support.app import app_harness
from tests.support.jira import SIGNING_KEY, TOKENS, call
from tests.support.models import offline_settings


class ToolCalls:
    """A model that makes these tool calls, and then answers."""

    model = "scripted"

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests = []

    async def generate(self, task, request):
        if task is not ModelTask.KNOWLEDGE_ANSWER:
            raise ConnectionError("not scripted")
        self.requests.append(request.model_copy(update={"contents": list(request.contents)}))
        answer = self.answers.pop(0)
        part = types.Part(text=answer) if isinstance(answer, str) else None
        part = part or types.Part(function_call=answer)
        return LlmResponse(content=types.Content(role="model", parts=[part]))


def server_environment(tmp_path) -> dict[str, str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": os.pathsep.join(path for path in sys.path if path),
        "DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path}/server.db",
        "RETRO_DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path}/retro.db",
        "ACTOR_TOKEN_SIGNING_KEY": SIGNING_KEY.get_secret_value(),
        "JIRA_BACKEND": "fake",
        "JIRA_MCP_PORT": str(port),
    }


@asynccontextmanager
async def http_server(tmp_path):
    environment = server_environment(tmp_path)
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "scrum_master.jira_mcp.server", env=environment
    )
    base = f"http://127.0.0.1:{environment['JIRA_MCP_PORT']}"
    try:
        async with httpx.AsyncClient() as client:
            for _ in range(300):
                try:
                    if (await client.get(f"{base}/healthz")).is_success:
                        break
                except httpx.TransportError:
                    await asyncio.sleep(0.1)
            else:
                pytest.fail("the server did not start")
        yield f"{base}/mcp"
    finally:
        process.terminate()
        await process.wait()


@asynccontextmanager
async def connect(transport, tmp_path):
    if transport == "stdio":
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "scrum_master.jira_mcp.server", "--stdio"],
            env=server_environment(tmp_path),
        )
        async with Client(parameters) as client:
            yield client
    else:
        async with http_server(tmp_path) as url, Client(url) as client:
            yield client


@pytest.mark.parametrize("transport", ["stdio", "http"])
async def test_a_session_behaves_the_same_on_each_transport(transport, tmp_path):
    standup = Consumer.STANDUP
    move = {"issue_key": "SCRUM-101", "target_status": "Ready for Test"}
    async with connect(transport, tmp_path) as client:
        assert len((await client.list_tools()).tools) == 24

        ticket = await call(client, "get_issue", None, standup, issue_key="SCRUM-12")
        assert "<untrusted_ticket_data>" in ticket.structured_content["description"]

        anonymous = await call(
            client, "request_transition", None, standup, idempotency_key=new_id(), **move
        )
        assert anonymous.is_error

        denied = await call(
            client, "request_transition", "ali", standup, idempotency_key=new_id(), **move
        )
        assert denied.structured_content["outcome"] == "denied"

        request = move | {
            "idempotency_key": new_id(),
            "evidence": {
                "merge_request_url": "https://git.example.com/phoenix/merge/101",
                "build_version": "1.4.2",
                "testing_notes": "Covers guest checkout",
            },
        }
        allowed = await call(client, "request_transition", "ali", standup, **request)
        assert allowed.structured_content["status"] == "Ready for Test"
        repeated = await call(client, "request_transition", "ali", standup, **request)
        assert repeated.structured_content == allowed.structured_content


async def test_the_application_and_agent_clients_work_over_http(tmp_path):
    async with http_server(tmp_path) as url:
        tools = JiraTools(url, TOKENS, Consumer.STANDUP)
        ticket = await tools.read("get_issue", dict, issue_key="SCRUM-12")
        assert ticket["summary"] == "Export orders to CSV"  # Tags removed for code.
        result = await tools.write("add_comment", "ali", new_id(), issue_key="SCRUM-12", body="Hi")
        assert result.created_id

        toolset = jira_toolset(url, TOKENS, Consumer.KNOWLEDGE)
        offered = await toolset.get_tools()
        assert {tool.name for tool in offered} == CONSUMER_TOOLS[Consumer.KNOWLEDGE]
        await toolset.close()

        # The Host check blocks DNS rebinding from a web page.
        async with httpx.AsyncClient() as client:
            rebound = await client.post(url, headers={"Host": "evil.example"}, json={})
        assert rebound.status_code == 421

    with pytest.raises(JiraToolError, match="cannot be reached"):
        await JiraTools(url, TOKENS, Consumer.STANDUP, retry_delay=lambda _: 0).write(
            "add_comment", "ali", new_id(), issue_key="SCRUM-12", body="Hi"
        )


async def test_the_knowledge_agent_reads_jira_with_its_own_tools(tmp_path, database, clock):
    """The question names no ticket, so only the agent can find it."""
    await prepare_database(database)
    call = types.FunctionCall(name="get_issue", args={"issue_key": "SCRUM-98"})
    unknown = types.FunctionCall(name="get_issue", args={"issue_key": "SCRUM-999"})
    provider = ToolCalls(call, unknown, "It is in test [SCRUM-98]. So is this one [SCRUM-999].")
    settings = offline_settings()
    router = ModelRouter(settings, {settings.models.fast: provider}, OFFLINE_HANDLERS)
    async with http_server(tmp_path) as url:
        board = SimpleNamespace(server=url)
        sessions = f"sqlite+aiosqlite:///{tmp_path}/sessions.db"
        team = app_harness(database, board, sessions, clock, router=router)
        question = "What is the status of the work on sorting by price, before testing?"
        (reply,) = await team.say("ali", question)
        assert reply.text == FALLBACK  # SCRUM-999 does not exist, so it cannot be cited.

        provider.answers = [call, "It is in test [SCRUM-98]."]
        (reply,) = await team.say("ali", question)
        assert [item.source_id for item in reply.citations] == ["SCRUM-98"]
        offered = provider.requests[0].tools_dict
        assert set(offered) == KNOWLEDGE_TOOLS
        assert "Sort results by price" in provider.requests[-1].model_dump_json(
            include={"contents"}
        )
        (toolset,) = team.app.deps.knowledge_toolsets
        await toolset.close()


async def test_the_knowledge_agent_works_without_the_jira_server():
    toolset = jira_toolset("http://localhost:1/mcp", TOKENS, Consumer.KNOWLEDGE)
    assert await toolset.get_tools() == []


async def test_the_client_refuses_tools_outside_its_list():
    tools = JiraTools("http://localhost:1/mcp", TOKENS, Consumer.KNOWLEDGE)
    with pytest.raises(JiraToolError, match="may not use"):
        await tools.write("add_comment", "ali", new_id(), issue_key="SCRUM-1", body="Hi")


def test_the_agent_toolset_signs_for_the_member_in_session_state():
    class Context(ReadonlyContext):
        def __init__(self, state):
            self._state = state

        @property
        def state(self):
            return self._state

    toolset = jira_toolset("http://localhost:1/mcp", TOKENS, Consumer.KNOWLEDGE)
    token = toolset.header_provider(Context({"actor_id": "ali"}))["X-Actor-Token"]
    assert TOKENS.verify(token).member_id == "ali"
    assert toolset.header_provider(Context({})) == {}
