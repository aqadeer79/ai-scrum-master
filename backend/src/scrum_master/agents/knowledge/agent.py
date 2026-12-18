"""The agent that writes answers. It chooses its own tools, and all of them only read (§3.8)."""

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.knowledge.sources import Sources
from scrum_master.contracts import ModelTask, Role
from scrum_master.jira_mcp.catalog import CONSUMER_TOOLS
from scrum_master.llm.adapters import RoutedLlm, to_request
from scrum_master.prompts.library import load_prompt
from scrum_master.security.actor_token import Consumer
from scrum_master.security.untrusted import DOCUMENT_TAG, wrap_untrusted

SEARCH_TOOL = "search_kb"
KNOWLEDGE_TOOLS = CONSUMER_TOOLS[Consumer.KNOWLEDGE] | {SEARCH_TOOL}


def build_knowledge_agent(
    deps: AgentDeps, role: Role, sources: Sources, question: str
) -> tuple[LlmAgent, str]:
    """An agent for one question, and its input.

    It is built each time, so that the asker's role is fixed in code, where the model cannot
    change it.
    """

    async def search_kb(query: str) -> dict[str, Any]:
        """Search the team's documents: policy, Definition of Done, working agreements, sprint
        reports, stand-up summaries, solved blockers, and retrospective action items.

        Args:
            query: What to look for, in a few words or as a question.
        """
        found = sources.add(await deps.knowledge.search(query, role))
        return {
            "sources": [
                {
                    "source_id": item.citation.source_id,
                    "title": item.citation.title,
                    "text": wrap_untrusted(item.text, DOCUMENT_TAG),
                }
                for item in found
            ]
        }

    async def remember_tickets(
        tool: BaseTool, args: dict[str, Any], tool_context: ToolContext, tool_response: Any
    ) -> None:
        if tool.name == SEARCH_TOOL:
            return
        failed = isinstance(tool_response, dict) and (
            tool_response.get("isError") or tool_response.get("error")
        )
        if not failed:  # Otherwise the model could cite a ticket that does not exist.
            sources.add_tickets([args, tool_response])

    request = to_request(
        load_prompt("knowledge_answer", 2).render(
            asker_role=role.value, sources=sources.render(), question=question
        )
    )
    agent = LlmAgent(
        name="knowledge",
        model=RoutedLlm(router=deps.router, task=ModelTask.KNOWLEDGE_ANSWER),
        instruction=lambda _: request.config.system_instruction,
        tools=[search_kb, *deps.knowledge_toolsets],
        after_tool_callback=remember_tickets,
        include_contents="none",
    )
    return agent, request.contents[0].parts[0].text
