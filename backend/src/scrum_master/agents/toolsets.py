"""Jira toolsets for agents that choose their own tools (§3.10)."""

import logging

from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

from scrum_master.jira_mcp.catalog import ACTOR_HEADER, CONSUMER_TOOLS
from scrum_master.security.actor_token import ActorTokens, Consumer

logger = logging.getLogger(__name__)

# Session state key holding the signed-in member. Only the application sets it.
ACTOR_STATE_KEY = "actor_id"


class JiraToolset(McpToolset):
    """Without the Jira server there are no Jira tools, but the agent can do the rest."""

    async def get_tools(self, readonly_context: ReadonlyContext | None = None) -> list[BaseTool]:
        try:
            return await super().get_tools(readonly_context)
        except ConnectionError:
            logger.warning("The Jira server is unavailable, so the agent works without it")
            return []


def jira_toolset(url: str, tokens: ActorTokens, consumer: Consumer) -> McpToolset:
    """The consumer's tools. The actor token goes in a header, where the model cannot see it."""

    def headers(context: ReadonlyContext) -> dict[str, str]:
        actor_id = context.state.get(ACTOR_STATE_KEY)
        return {ACTOR_HEADER: tokens.issue(actor_id, consumer)} if actor_id else {}

    return JiraToolset(
        connection_params=StreamableHTTPConnectionParams(url=url),
        tool_filter=sorted(CONSUMER_TOOLS[consumer]),
        header_provider=headers,
    )
