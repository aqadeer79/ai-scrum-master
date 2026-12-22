"""Messages in the three channels."""

from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from .base import Contract, IssueKey, NonEmptyStr, new_id, utc_now
from .knowledge import Citation
from .standup import TicketOutcome


class ChannelKind(StrEnum):
    STANDUP = "standup"
    RETROSPECTIVE = "retrospective"
    SPRINT_INTELLIGENCE = "sprint_intelligence"


class SenderKind(StrEnum):
    MEMBER = "member"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class PromptKind(StrEnum):
    CLARIFICATION = "clarification"
    CONFIRM_RESOLVED = "confirm_resolved"
    SLOT_SELECTION = "slot_selection"
    PDM_APPROVAL = "pdm_approval"
    SUGGESTION = "suggestion"


class PromptOption(Contract):
    value: NonEmptyStr
    label: NonEmptyStr


class Prompt(Contract):
    """Something the assistant is waiting for. Without options, the answer is free text."""

    prompt_id: NonEmptyStr = Field(default_factory=new_id)
    kind: PromptKind
    for_member: NonEmptyStr
    options: tuple[PromptOption, ...] = ()
    issue_key: IssueKey | None = None
    answer: NonEmptyStr | None = None


class ChannelMessage(Contract):
    """Not used for retrospective feedback, which is anonymous: see AnonymousFeedback."""

    message_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    channel: ChannelKind
    sender: SenderKind
    member_id: NonEmptyStr | None = None
    text: NonEmptyStr
    attachment_ids: tuple[NonEmptyStr, ...] = ()
    # Who the assistant is talking to. Missing when it is talking to everyone.
    reply_to: NonEmptyStr | None = None
    # The only member who may see it, as for a reply to someone who may be at risk. Missing when
    # everyone in the channel may.
    visible_to: NonEmptyStr | None = None
    # The run that produced this. A member's message gets one when it has been dealt with.
    run_id: NonEmptyStr | None = None
    # The prompt that a member's message answers.
    answers: NonEmptyStr | None = None
    # The agent session that a prompt belongs to.
    session_id: NonEmptyStr | None = None
    prompt: Prompt | None = None
    outcomes: tuple[TicketOutcome, ...] = ()
    citations: tuple[Citation, ...] = ()
    # Action IDs of other audited actions that this message reports.
    audit_ids: tuple[NonEmptyStr, ...] = ()
    sent_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _sender_is_identified_except_in_retros(self) -> Self:
        if self.channel is ChannelKind.RETROSPECTIVE:
            if self.sender is SenderKind.MEMBER or self.member_id is not None:
                raise ValueError("retrospective messages must not identify a member")
        elif self.sender is SenderKind.MEMBER and self.member_id is None:
            raise ValueError("a member message needs a member_id")
        return self

    def can_see(self, member_id: str) -> bool:
        return self.visible_to is None or self.visible_to == member_id
