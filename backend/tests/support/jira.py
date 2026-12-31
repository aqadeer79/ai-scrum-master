"""An offline Jira MCP server, and a short way to call it as someone."""

from dataclasses import dataclass
from typing import Any

from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult
from pydantic import SecretStr

from scrum_master.contracts import JiraWriteResult, Ticket, new_id
from scrum_master.db.bootstrap import prepare_database
from scrum_master.db.engine import Database
from scrum_master.jira_mcp.backends.fake import FakeJiraBackend
from scrum_master.jira_mcp.catalog import ACTOR_META_KEY
from scrum_master.jira_mcp.server import create_server, create_services
from scrum_master.jira_mcp.services import JiraServices
from scrum_master.security.actor_token import ActorTokens, Consumer

SIGNING_KEY = SecretStr("test-signing-key-of-at-least-32-characters")
TOKENS = ActorTokens(SIGNING_KEY)


async def call(
    client: Client, tool: str, actor: str | None, consumer: Consumer, **arguments: Any
) -> CallToolResult:
    meta = {ACTOR_META_KEY: TOKENS.issue(actor, consumer)} if actor else None
    return await client.call_tool(tool, arguments, meta=meta)


@dataclass
class JiraHarness:
    backend: FakeJiraBackend
    services: JiraServices
    server: MCPServer

    async def call(
        self,
        tool: str,
        actor: str | None = None,
        consumer: Consumer = Consumer.STANDUP,
        **arguments: Any,
    ) -> CallToolResult:
        async with Client(self.server) as client:
            return await call(client, tool, actor, consumer, **arguments)

    async def write(
        self, tool: str, actor: str, consumer: Consumer = Consumer.STANDUP, **arguments: Any
    ) -> JiraWriteResult:
        arguments.setdefault("idempotency_key", new_id())
        result = await self.call(tool, actor, consumer, **arguments)
        assert not result.is_error, result.content
        return JiraWriteResult.model_validate(result.structured_content)

    async def ticket(self, issue_key: str) -> Ticket:
        return await self.backend.get_issue(issue_key)


async def jira_harness(database: Database, backend: FakeJiraBackend | None = None) -> JiraHarness:
    await prepare_database(database, demo_team=True)
    backend = backend or FakeJiraBackend()
    services = create_services(database, backend, TOKENS)
    return JiraHarness(backend, services, create_server(services))
