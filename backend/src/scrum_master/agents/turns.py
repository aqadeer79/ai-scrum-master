"""What goes into an agent run, and what comes out."""

import json
from enum import StrEnum
from typing import Any

from google.adk.agents.context import Context
from google.adk.events import Event, RequestInput
from google.genai import types

from scrum_master.contracts import (
    ChannelKind,
    Citation,
    Contract,
    NonEmptyStr,
    Prompt,
    TicketOutcome,
)

REPLY_KEY = "reply"
ANSWER_KEY = "answer"


class Trigger(StrEnum):
    OPEN = "open"
    MESSAGE = "message"
    CLOSE = "close"
    REPORT = "report"


class Turn(Contract):
    """One request to the agents.

    The application builds it after identifying the person, and it travels from node to node.
    It is not kept in session state, because members share a session and would overwrite it.
    """

    trigger: Trigger
    team_id: NonEmptyStr
    channel: ChannelKind = ChannelKind.STANDUP
    actor_id: NonEmptyStr
    message_id: NonEmptyStr
    text: str = ""
    standup_id: NonEmptyStr | None = None
    # For a sprint report: which sprint. Without one, the running sprint.
    sprint_id: NonEmptyStr | None = None

    def to_content(self) -> types.Content:
        return types.Content(role="user", parts=[types.Part(text=self.model_dump_json())])


class Reply(Contract):
    """Something to post in the channel."""

    text: NonEmptyStr
    reply_to: NonEmptyStr | None = None
    # Only this member sees it.
    visible_to: NonEmptyStr | None = None
    prompt: Prompt | None = None
    outcomes: tuple[TicketOutcome, ...] = ()
    citations: tuple[Citation, ...] = ()
    audit_ids: tuple[NonEmptyStr, ...] = ()


def say(reply: Reply) -> Event:
    return Event(
        content=types.Content(role="model", parts=[types.Part(text=reply.text)]),
        custom_metadata={REPLY_KEY: reply.model_dump(mode="json")},
    )


def ask(prompt: Prompt, text: str) -> RequestInput:
    """Pause the workflow until this person answers."""
    return RequestInput(
        interrupt_id=prompt.prompt_id, message=text, payload=prompt.model_dump(mode="json")
    )


def answer_content(prompt_id: str, answer: str) -> types.Content:
    """Resume a paused workflow. The answer is inside an object, or ADK would read "9.9" as a
    number."""
    response = types.FunctionResponse(
        id=prompt_id, name="adk_request_input", response={ANSWER_KEY: answer}
    )
    return types.Content(role="user", parts=[types.Part(function_response=response)])


def answer_to(context: Context, prompt_id: str) -> str | None:
    value: Any = context.resume_inputs.get(prompt_id)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    return str(value[ANSWER_KEY]) if isinstance(value, dict) else None


def reply_in(event: Event) -> Reply | None:
    metadata = event.custom_metadata or {}
    return Reply.model_validate(metadata[REPLY_KEY]) if REPLY_KEY in metadata else None


def question_in(event: Event) -> tuple[Prompt, str] | None:
    """The question in an event that paused the workflow."""
    for call in event.get_function_calls():
        if call.id in (event.long_running_tool_ids or ()):
            return Prompt.model_validate(call.args["payload"]), call.args["message"]
    return None
