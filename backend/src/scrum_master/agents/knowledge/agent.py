"""The agent that writes answers. It chooses its own tools, and all of them only read (§3.8)."""

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.knowledge.sources import Source, Sources
from scrum_master.agents.sprint.data import SprintNotFoundError, load_sprint_data
from scrum_master.agents.sprint.metrics import compute
from scrum_master.contracts import Citation, ModelTask, TeamMember
from scrum_master.jira_mcp.catalog import CONSUMER_TOOLS
from scrum_master.jira_mcp.client import JiraToolError
from scrum_master.llm.adapters import RoutedLlm, to_request
from scrum_master.prompts.library import load_prompt
from scrum_master.security.actor_token import Consumer
from scrum_master.security.untrusted import DOCUMENT_TAG, TICKET_TAG, wrap_untrusted

SEARCH_TOOL = "search_kb"
REPORT_TOOL = "get_sprint_report"
KNOWLEDGE_TOOLS = CONSUMER_TOOLS[Consumer.KNOWLEDGE] | {SEARCH_TOOL, REPORT_TOOL}


def build_knowledge_agent(
    deps: AgentDeps, asker: TeamMember, sources: Sources, question: str
) -> tuple[LlmAgent, str]:
    """An agent for one question, and its input.

    It is built each time, so that the asker and their role are fixed in code, where the model
    cannot change them.
    """
    role, team_id = asker.role, asker.team_id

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
                    "label": sources.label(item.citation.source_id),
                    "title": item.citation.title,
                    "text": wrap_untrusted(item.text, DOCUMENT_TAG),
                }
                for item in found
            ]
        }

    async def get_sprint_report(sprint: str = "") -> dict[str, Any]:
        """Get a sprint's figures, computed from Jira now: velocity, committed and finished work,
        spillover, defects, and the story points each person was assigned at the start.

        Args:
            sprint: The sprint's name, such as "Sprint 13", or "last sprint". Leave it empty for
                the sprint that is running.
        """
        members = await deps.team_members(team_id)
        team = deps.team(team_id)
        try:
            data = await load_sprint_data(
                deps.sprint_jira,
                team_id,
                members,
                sprint_id=None,
                wanted=sprint,
                history_sprints=team.report_history_sprints,
                today=deps.now().astimezone(team.tz).date(),
            )
        except (SprintNotFoundError, JiraToolError) as error:
            return {"error": str(error)}
        metrics, _ = compute(data)
        source_id = f"report-{metrics.sprint.sprint_id}"
        text = "\n".join(fact.text for fact in metrics.facts)
        title = f"{metrics.sprint.name} figures, computed from Jira"
        sources.add_source(Source(citation=Citation(source_id=source_id, title=title), text=text))
        label = sources.label(source_id)
        return {"label": label, "title": title, "text": wrap_untrusted(text, TICKET_TAG)}

    async def remember_tickets(
        tool: BaseTool, args: dict[str, Any], tool_context: ToolContext, tool_response: Any
    ) -> None:
        if tool.name in (SEARCH_TOOL, REPORT_TOOL):
            return
        failed = isinstance(tool_response, dict) and (
            tool_response.get("isError") or tool_response.get("error")
        )
        if not failed:  # Otherwise the model could cite a ticket that does not exist.
            sources.add_tickets([args, tool_response])

    request = to_request(
        load_prompt("knowledge_answer", 6).render(
            asker_name=asker.display_name,
            asker_id=asker.member_id,
            asker_role=role.value,
            sources=sources.render(),
            question=question,
        )
    )
    agent = LlmAgent(
        name="knowledge",
        model=RoutedLlm(router=deps.router, task=ModelTask.KNOWLEDGE_ANSWER),
        instruction=lambda _: request.config.system_instruction,
        tools=[search_kb, get_sprint_report, *deps.knowledge_toolsets],
        after_tool_callback=remember_tickets,
        include_contents="none",
    )
    return agent, request.contents[0].parts[0].text
