"""Messages in the three channels."""

from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from .base import Contract, NonEmptyStr, new_id, utc_now


class ChannelKind(StrEnum):
    STANDUP = "standup"
    RETROSPECTIVE = "retrospective"
    SPRINT_INTELLIGENCE = "sprint_intelligence"


class SenderKind(StrEnum):
    MEMBER = "member"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class ChannelMessage(Contract):
    """Not used for retrospective feedback, which is anonymous: see AnonymousFeedback."""

    message_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    channel: ChannelKind
    sender: SenderKind
    member_id: NonEmptyStr | None = None
    text: NonEmptyStr
    attachment_ids: tuple[NonEmptyStr, ...] = ()
    sent_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _sender_is_identified_except_in_retros(self) -> Self:
        if self.channel is ChannelKind.RETROSPECTIVE:
            if self.sender is SenderKind.MEMBER or self.member_id is not None:
                raise ValueError("retrospective messages must not identify a member")
        elif self.sender is SenderKind.MEMBER and self.member_id is None:
            raise ValueError("a member message needs a member_id")
        return self
