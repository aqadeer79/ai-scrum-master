"""How the rest of the application uses the Jira tools from code.

Agents that choose tools themselves get a filtered toolset instead: see `agents/toolsets.py`.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any, TypeVar

from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult
from pydantic import TypeAdapter

from scrum_master.contracts import JiraWriteResult
from scrum_master.jira_mcp.catalog import ACTOR_META_KEY, CONSUMER_TOOLS
from scrum_master.security.actor_token import ActorTokens, Consumer
from scrum_master.security.untrusted import unwrap_untrusted

logger = logging.getLogger(__name__)
T = TypeVar("T")


class JiraToolError(Exception):
    """A tool was refused, failed, or could not be reached."""


class JiraTools:
    """The tools of one consumer. `server` is a URL, or a server object in tests.

    `observe` is told about every call: the tool, when it started (`time.monotonic`), the result
    of a write, and any error.
    """

    def __init__(
        self,
        server: str | MCPServer,
        tokens: ActorTokens,
        consumer: Consumer,
        *,
        observe: Callable[[str, float, JiraWriteResult | None, str], None] | None = None,
        attempts: int = 3,
        retry_delay: Callable[[int], float] = lambda attempt: 2.0**attempt,
    ) -> None:
        self._server = server
        self._tokens = tokens
        self._consumer = consumer
        self._observe = observe or (lambda *_: None)
        self._attempts = attempts
        self._retry_delay = retry_delay

    async def read(
        self, tool: str, result_type: type[T], actor_id: str | None = None, **arguments: Any
    ) -> T:
        """Call a read tool. Text comes back without its untrusted tags, so tag it before
        putting it in a prompt."""
        started = time.monotonic()
        try:
            content = await self._call(tool, arguments, actor_id)
        except (JiraToolError, ConnectionError) as error:
            self._observe(tool, started, None, str(error))
            raise JiraToolError(str(error)) from error
        self._observe(tool, started, None, "")
        return TypeAdapter(result_type).validate_python(unwrap_untrusted(content))

    async def write(
        self, tool: str, actor_id: str, idempotency_key: str, **arguments: Any
    ) -> JiraWriteResult:
        """Call a write tool, trying again with the same key if it may not have finished."""
        arguments["idempotency_key"] = idempotency_key
        for attempt in range(1, self._attempts + 1):
            last = attempt == self._attempts
            started = time.monotonic()
            try:
                content = await self._call(tool, arguments, actor_id)
            except (JiraToolError, ConnectionError) as error:
                self._observe(tool, started, None, str(error))
                if isinstance(error, JiraToolError):
                    raise
                if last:
                    raise JiraToolError("the Jira server cannot be reached") from error
            else:
                result = JiraWriteResult.model_validate(content)
                self._observe(tool, started, result, "")
                if last or not result.can_retry:
                    return result
            logger.warning("Trying %s again after attempt %s", tool, attempt)
            await asyncio.sleep(self._retry_delay(attempt))
        raise AssertionError("unreachable")

    async def _call(self, tool: str, arguments: dict[str, Any], actor_id: str | None) -> Any:
        if tool not in CONSUMER_TOOLS[self._consumer]:
            raise JiraToolError(f"{self._consumer} may not use {tool}")
        meta = None
        if actor_id is not None:
            meta = {ACTOR_META_KEY: self._tokens.issue(actor_id, self._consumer)}
        result = await self._send(tool, arguments, meta)
        if result.is_error:
            message = result.content[0].text if result.content else "unknown error"
            raise JiraToolError(message.removeprefix(f"Error executing tool {tool}: "))
        content = result.structured_content
        # MCP results are objects, so the server puts a list inside one.
        return content["result"] if set(content) == {"result"} else content

    async def _send(self, tool: str, arguments: dict[str, Any], meta: Any) -> CallToolResult:
        try:
            async with Client(self._server, read_timeout_seconds=60) as client:
                return await client.call_tool(tool, arguments, meta=meta)
        except Exception as error:
            # The SDK reports a lost connection in many ways, often inside an exception group.
            raise ConnectionError(f"{type(error).__name__} while calling {tool}") from error
