"""The server offers exactly the plan's catalog (§3.10)."""

import re

import pytest

from scrum_master.config.paths import REPO_ROOT
from scrum_master.jira_mcp import docs
from scrum_master.jira_mcp.catalog import CONSUMER_TOOLS, DEMO_TOOLS, READ_TOOLS, WRITE_TOOLS
from scrum_master.jira_mcp.server import create_server, create_services
from scrum_master.security.actor_token import Consumer
from tests.support.jira import TOKENS


def planned_tools() -> set[str]:
    plan = (REPO_ROOT / "plan.md").read_text(encoding="utf-8")
    catalog = plan.split("**Tool catalog:", 1)[1].split("**Per-specialist tool filters", 1)[0]
    rows = re.findall(r"^\| \d+ \| (.+?) \|", catalog, re.MULTILINE)
    return {name for row in rows for name in re.findall(r"`(\w+)\(", row)}


async def test_the_server_offers_exactly_the_planned_tools(jira):
    offered = [tool.name for tool in await jira.server.list_tools()]
    assert len(offered) == len(set(offered))
    assert set(offered) == planned_tools()
    assert set(offered) == {*READ_TOOLS, *WRITE_TOOLS, *DEMO_TOOLS}


async def test_the_demo_reset_exists_only_on_the_offline_board(database):
    class OtherBackend:
        pass

    services = create_services(database, OtherBackend(), TOKENS)
    offered = {tool.name for tool in await create_server(services).list_tools()}
    assert offered == {*READ_TOOLS, *WRITE_TOOLS}


async def test_every_tool_is_described_and_none_takes_a_token_or_role(jira):
    for tool in await jira.server.list_tools():
        assert tool.description
        assert not {"actor", "actor_id", "actor_token", "role"} & set(
            tool.input_schema["properties"]
        )
        assert ("idempotency_key" in tool.input_schema["properties"]) is (
            tool.name not in READ_TOOLS
        )


@pytest.mark.parametrize("consumer", [Consumer.KNOWLEDGE, Consumer.SPRINT_INTELLIGENCE])
def test_advisory_consumers_are_read_only(consumer):
    assert CONSUMER_TOOLS[consumer] <= set(READ_TOOLS)


def test_consumers_only_use_tools_that_exist():
    known = {*READ_TOOLS, *WRITE_TOOLS, *DEMO_TOOLS}
    assert set(CONSUMER_TOOLS) == set(Consumer)
    assert all(tools <= known for tools in CONSUMER_TOOLS.values())


async def test_the_tool_document_is_up_to_date():
    assert docs.OUTPUT.read_text(encoding="utf-8") == await docs.render()
