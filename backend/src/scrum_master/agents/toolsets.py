"""Jira toolsets for agents that choose their own tools (§3.10)."""

from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

from scrum_master.jira_mcp.catalog import ACTOR_HEADER, CONSUMER_TOOLS
from scrum_master.security.actor_token import ActorTokens, Consumer

# Session state key holding the signed-in member. Only the application sets it.
ACTOR_STATE_KEY = "actor_id"


def jira_toolset(url: str, tokens: ActorTokens, consumer: Consumer) -> McpToolset:
    """The consumer's tools. The actor token goes in a header, where the model cannot see it."""

    def headers(context: ReadonlyContext) -> dict[str, str]:
        actor_id = context.state.get(ACTOR_STATE_KEY)
        return {ACTOR_HEADER: tokens.issue(actor_id, consumer)} if actor_id else {}

    return McpToolset(
        connection_params=StreamableHTTPConnectionParams(url=url),
        tool_filter=sorted(CONSUMER_TOOLS[consumer]),
        header_provider=headers,
    )
