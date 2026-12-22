"""Which specialist handles a message (R1)."""

from enum import StrEnum

from google.adk.agents import LlmAgent
from google.adk.models import LlmRequest
from pydantic import BaseModel

from scrum_master.contracts import ChannelMessage, ModelTask, SenderKind, TeamMember
from scrum_master.llm.adapters import RoutedLlm, to_request
from scrum_master.llm.router import ModelRouter
from scrum_master.prompts.library import load_prompt

RECENT_MESSAGES = 8
MAX_MESSAGE_LENGTH = 300


class Specialist(StrEnum):
    STANDUP = "standup"
    MEETING = "meeting"
    KNOWLEDGE = "knowledge"
    RETROSPECTIVE = "retrospective"
    SPRINT_REPORT = "sprint_report"
    SMALLTALK = "smalltalk"


class RouteDecision(BaseModel):
    specialist: Specialist


def build_router_agent(router: ModelRouter) -> LlmAgent:
    # Only the second message of the prompt has variables, so the instructions never change.
    instruction = _render("", "")[0]
    return LlmAgent(
        name="router",
        model=RoutedLlm(router=router, task=ModelTask.ROUTING),
        instruction=lambda _: instruction,  # A function, so that ADK leaves braces alone.
        output_schema=RouteDecision,
        include_contents="none",  # The prompt carries the recent messages.
    )


def routing_input(text: str, recent: list[ChannelMessage], members: dict[str, TeamMember]) -> str:
    return _render(text, trim_history(recent, members))[1]


def routing_request(text: str, recent: str = "(none)") -> LlmRequest:
    """The request that the router agent sends for a message, for evaluations."""
    return to_request(load_prompt("routing", 4).render(message=text, recent_messages=recent))


def trim_history(messages: list[ChannelMessage], members: dict[str, TeamMember]) -> str:
    """The last few messages, shortened, so that the prompt does not grow with the channel."""
    lines = []
    if len(messages) > RECENT_MESSAGES:
        hidden = len(messages) - RECENT_MESSAGES
        lines.append(f"({hidden} earlier messages are not shown)")
    for message in messages[-RECENT_MESSAGES:]:
        known = message.sender is SenderKind.MEMBER and message.member_id in members
        name = members[message.member_id].display_name if known else "Assistant"
        text = " ".join(message.text.split())
        if len(text) > MAX_MESSAGE_LENGTH:
            text = text[:MAX_MESSAGE_LENGTH] + "…"
        lines.append(f"{name}: {text}")
    return "\n".join(lines) or "(none)"


def _render(message: str, recent: str) -> tuple[str, str]:
    request = routing_request(message, recent)
    return request.config.system_instruction, request.contents[0].parts[0].text
