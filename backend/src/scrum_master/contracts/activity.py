"""What the agents are doing, for the activity panel."""

from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, Field

from .base import Contract, NonEmptyStr, new_id, utc_now
from .channel import ChannelMessage


class ActivityKind(StrEnum):
    RUN = "run"
    STEP = "step"
    AGENT = "agent"
    TOOL = "tool"
    MODEL = "model"
    GUARDRAIL = "guardrail"


class ActivityStatus(StrEnum):
    OK = "ok"
    WAITING = "waiting"
    DENIED = "denied"
    FAILED = "failed"


class ActivityEvent(Contract):
    """Holds names and results, never the text of messages or prompts."""

    event_id: NonEmptyStr = Field(default_factory=new_id)
    run_id: NonEmptyStr
    kind: ActivityKind
    name: NonEmptyStr
    status: ActivityStatus = ActivityStatus.OK
    detail: str = ""
    duration_ms: Annotated[int, Field(ge=0)] | None = None
    occurred_at: AwareDatetime = Field(default_factory=utc_now)


class StreamEvent(Contract):
    """One item on the live stream: an activity entry, or a new or changed message."""

    activity: ActivityEvent | None = None
    message: ChannelMessage | None = None
    # Something changed outside a conversation, such as a ticket in Jira: load it again.
    refresh: bool = False
