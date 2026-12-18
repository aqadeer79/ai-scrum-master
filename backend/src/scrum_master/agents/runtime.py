"""Runs the root agent and turns its events into replies.

ADK stores every event in the database. That is what lets a paused workflow resume, even in a new
process, and what lets `replay` show afterwards exactly what a run did.
"""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass

from google.adk import Runner
from google.adk.apps import App, ResumabilityConfig
from google.adk.events import Event
from google.adk.sessions import BaseSessionService
from google.genai import types

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.knowledge.agent import KNOWLEDGE_TOOLS
from scrum_master.agents.root import ROOT_NAME, build_root_agent
from scrum_master.agents.turns import Reply, question_in, reply_in
from scrum_master.contracts import ActivityKind, ActivityStatus
from scrum_master.observability.activity import ActivityHub
from scrum_master.plugins.guardrails import GuardrailPlugin


@dataclass(frozen=True)
class RunStep:
    """One thing that a stored run did."""

    run: str  # What ADK calls an invocation.
    name: str
    said: str = ""
    asked: str = ""


class AgentRuntime:
    def __init__(
        self, deps: AgentDeps, sessions: BaseSessionService, activity: ActivityHub
    ) -> None:
        self._sessions = sessions
        self._activity = activity
        self._runner = Runner(
            app=App(
                name=ROOT_NAME,
                root_agent=build_root_agent(deps),
                # Only the knowledge agent chooses tools, and all of them only read.
                plugins=[GuardrailPlugin(KNOWLEDGE_TOOLS)],
                resumability_config=ResumabilityConfig(is_resumable=True),
            ),
            session_service=sessions,
        )
        # ADK refuses to append to a session that someone else has changed in the meantime.
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def run(
        self, team_id: str, session_id: str, content: types.Content
    ) -> AsyncIterator[Reply]:
        """Send a request, or an answer to a question, and yield what the agents say."""
        async with self._locks[session_id]:
            found = await self._sessions.get_session(
                app_name=ROOT_NAME, user_id=team_id, session_id=session_id
            )
            if found is None:
                await self._sessions.create_session(
                    app_name=ROOT_NAME, user_id=team_id, session_id=session_id
                )
            shown = {_step_key(event) for event in found.events} if found else set()
            events = self._runner.run_async(
                user_id=team_id, session_id=session_id, new_message=content
            )
            async with aclosing(events):
                async for event in events:
                    question = question_in(event)
                    step, key = _step(event), _step_key(event)
                    if step and key not in shown:
                        waiting = ActivityStatus.WAITING if question else ActivityStatus.OK
                        self._activity.add(ActivityKind.STEP, step, status=waiting)
                        shown.add(key)
                    if reply := reply_in(event):
                        yield reply
                    elif question:
                        prompt, text = question
                        yield Reply(text=text, reply_to=prompt.for_member, prompt=prompt)

    async def replay(self, team_id: str, session_id: str) -> list[RunStep]:
        """Rebuild what happened from the stored events."""
        session = await self._sessions.get_session(
            app_name=ROOT_NAME, user_id=team_id, session_id=session_id
        )
        steps, shown = [], set()
        for event in session.events if session else ():
            name, reply, question = _step(event), reply_in(event), question_in(event)
            if name and (reply or _step_key(event) not in shown):
                shown.add(_step_key(event))
                steps.append(
                    RunStep(
                        run=event.invocation_id,
                        name=name,
                        said=reply.text if reply else "",
                        asked=question[1] if question else "",
                    )
                )
        return steps


def _step_key(event: Event) -> tuple:
    """When a workflow resumes, ADK sends the events of finished steps again, without running
    them. They have the same key as before."""
    path = event.node_info.path if event.node_info else None
    return event.invocation_id, path, question_in(event) is not None


def _step(event: Event) -> str | None:
    """The workflow node that made this event, from a path like "scrum_master@1/classify@1"."""
    path = event.node_info.path if event.node_info else None
    if not path:
        return None
    name = path.rsplit("/", 1)[-1].split("@")[0]
    return None if name == ROOT_NAME else name
