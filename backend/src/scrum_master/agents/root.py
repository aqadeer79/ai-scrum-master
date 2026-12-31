"""The root agent: one identity that hands each message to a specialist (R1).

It is a graph whose routing step is an `LlmAgent`. Everything around that step is code, so a
model chooses who answers, but never what is allowed.
"""

import re

from google.adk import Workflow
from google.adk.agents.context import Context
from google.adk.events import Event

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.knowledge.board import read_question
from scrum_master.agents.knowledge.workflow import build_knowledge_workflow
from scrum_master.agents.meeting.workflow import build_meeting_workflow
from scrum_master.agents.nodes import node
from scrum_master.agents.routing import (
    RouteDecision,
    Specialist,
    build_router_agent,
    routing_input,
)
from scrum_master.agents.sprint.workflow import build_sprint_report_workflow
from scrum_master.agents.standup.workflow import (
    build_close_workflow,
    build_open_node,
    build_update_workflow,
)
from scrum_master.agents.turns import Reply, Trigger, Turn, say
from scrum_master.contracts import ChannelKind

ROOT_NAME = "scrum_master"
STANDUP_CHANNEL = frozenset({Specialist.STANDUP, Specialist.MEETING})

# Specialists that do not answer in a channel, and what to say instead.
_ELSEWHERE = {
    Specialist.RETROSPECTIVE: "Please add retrospective feedback in the Retrospective panel, where "
    "it is anonymous. Here, everyone would see that it came from you.",
    Specialist.SPRINT_REPORT: "Please ask for sprint reports in the Sprint intelligence channel.",
}
_THANKS = re.compile(r"\b(?:thanks?|thx|cheers)\b", re.IGNORECASE)
_HELP = (
    "Hello! I can record your ticket updates during the stand-up, flag and clear blockers, arrange "
    "meetings, write sprint reports, and answer questions about how the team works. For example: "
    "“<ticket> is ready for test. MR: <link>, build 1.4.2, testing notes: …”, “Schedule a 30 "
    "minute meeting with <name> tomorrow about the release”, or “What do I need before Ready for "
    "Test?”."
)


def build_root_agent(deps: AgentDeps) -> Workflow:
    router = build_router_agent(deps.router)

    async def receive(ctx: Context, node_input: str):
        """Read the request that the application prepared."""
        turn = Turn.model_validate_json(node_input)
        yield Event(output=turn, route=turn.trigger.value)

    async def classify(ctx: Context, node_input: Turn):
        """Ask the router agent who should answer."""
        turn = node_input
        members = await deps.team_members(turn.team_id)
        if read_question(turn.text, turn.actor_id, members):
            # Plainly a list from the board, which code writes, so no model is needed.
            yield Event(output=turn, route=Specialist.KNOWLEDGE.value)
            return
        recent = await deps.messages.recent(turn.team_id, turn.channel)
        earlier = [
            message
            for message in recent
            if message.message_id != turn.message_id and message.can_see(turn.actor_id)
        ]
        answer = await ctx.run_node(router, node_input=routing_input(turn.text, earlier, members))
        specialist = RouteDecision.model_validate(answer).specialist
        here = turn.channel is ChannelKind.STANDUP
        reports_here = turn.channel is ChannelKind.SPRINT_INTELLIGENCE
        if (
            specialist is Specialist.KNOWLEDGE
            or (specialist in STANDUP_CHANNEL and here)
            or (specialist is Specialist.SPRINT_REPORT and reports_here)
        ):
            yield Event(output=turn, route=specialist.value)
            return
        if specialist in STANDUP_CHANNEL:
            text = "Please send ticket updates and meeting requests in the stand-up channel."
        elif specialist is Specialist.SMALLTALK and _THANKS.search(turn.text):
            text = "You're welcome!"
        else:
            text = _ELSEWHERE.get(specialist, _HELP)
        yield say(Reply(text=text, reply_to=turn.actor_id))

    start = node(receive)
    choose = node(classify, pauses=True)  # A node that calls an agent must be able to resume.
    report = build_sprint_report_workflow(deps)  # Asked for in the channel, or directly.
    return Workflow(
        name=ROOT_NAME,
        edges=[
            (
                "START",
                start,
                {
                    Trigger.OPEN.value: build_open_node(deps),
                    Trigger.MESSAGE.value: choose,
                    Trigger.CLOSE.value: build_close_workflow(deps),
                    Trigger.REPORT.value: report,
                },
            ),
            (
                choose,
                {
                    Specialist.STANDUP.value: build_update_workflow(deps),
                    Specialist.MEETING.value: build_meeting_workflow(deps),
                    Specialist.KNOWLEDGE.value: build_knowledge_workflow(deps),
                    Specialist.SPRINT_REPORT.value: report,
                },
            ),
        ],
    )
