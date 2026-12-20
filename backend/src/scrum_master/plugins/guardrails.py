"""Apply the rails to every model and tool call that ADK makes."""

from collections.abc import Collection
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from scrum_master.guardrails.output_rails import check_answer
from scrum_master.llm.budget import CircuitBreakerError, current_run
from scrum_master.security.redaction import redact, redact_text


class GuardrailPlugin(BasePlugin):
    def __init__(self, allowed_tools: Collection[str]) -> None:
        super().__init__(name="guardrails")
        self._allowed_tools = frozenset(allowed_tools)

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> None:
        for content in llm_request.contents:
            for part in content.parts or ():
                if part.text:
                    part.text = redact_text(part.text)
                if part.function_response and part.function_response.response:
                    part.function_response.response = redact(part.function_response.response)

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> None:
        for part in (llm_response.content and llm_response.content.parts) or ():
            if part.text:
                part.text = check_answer(part.text).text

    async def before_tool_callback(
        self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext
    ) -> None:
        if tool.name not in self._allowed_tools:
            raise CircuitBreakerError("tool_allowlist", f"the agent tried to use {tool.name}")
        current_run().count_tool_call(tool.name, tool_args)
