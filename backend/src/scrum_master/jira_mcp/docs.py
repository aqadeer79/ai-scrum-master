"""Generate `docs/jira-mcp-tools.md` from the server itself.

Run `uv run python -m scrum_master.jira_mcp.docs` after changing a tool.
"""

import asyncio
from pathlib import Path

from pydantic import SecretStr

from scrum_master.config.paths import REPO_ROOT
from scrum_master.db.engine import Database
from scrum_master.jira_mcp.backends.fake import FakeJiraBackend
from scrum_master.jira_mcp.catalog import CONSUMER_TOOLS, READ_TOOLS, WRITE_TOOLS
from scrum_master.jira_mcp.server import create_server, create_services
from scrum_master.security.actor_token import ActorTokens

OUTPUT = REPO_ROOT / "docs" / "jira-mcp-tools.md"
HEADER = """\
# Jira MCP tools

Generated from the server. Regenerate with `uv run python -m scrum_master.jira_mcp.docs`.

Every write needs a signed actor token and an `idempotency_key`. The token travels in the request
metadata (`scrum-master/actor-token`) or the `X-Actor-Token` header, never in the arguments. The
server looks up the person's role itself, checks policy, audits the request, and then calls Jira.

Resources: `policy://jira/transitions` and `sprint://{sprint_id}/snapshot`.

| Tool | Kind | Arguments | What it does | Used by |
|---|---|---|---|---|
"""


async def render() -> str:
    # Listing tools touches neither the database nor the board.
    database = Database("sqlite+aiosqlite://", "sqlite+aiosqlite://")
    services = create_services(database, FakeJiraBackend(), ActorTokens(SecretStr("x" * 32)))
    tools = await create_server(services).list_tools()
    await database.dispose()
    rows = []
    for tool in tools:
        kind = (
            "Read" if tool.name in READ_TOOLS else "Write" if tool.name in WRITE_TOOLS else "Demo"
        )
        required = set(tool.input_schema.get("required", ()))
        arguments = ", ".join(
            f"`{name}`" if name in required else f"`{name}` (optional)"
            for name in tool.input_schema.get("properties", {})
        )
        users = ", ".join(
            consumer.replace("_", " ")
            for consumer, names in CONSUMER_TOOLS.items()
            if tool.name in names
        )
        summary = tool.description.split("\n")[0]
        rows.append(f"| `{tool.name}` | {kind} | {arguments or '—'} | {summary} | {users or '—'} |")
    return HEADER + "\n".join(rows) + "\n"


def write(path: Path = OUTPUT) -> None:
    path.write_text(asyncio.run(render()), encoding="utf-8")


if __name__ == "__main__":
    write()
