"""Anonymous retrospectives (U8).

Nothing here names who wrote feedback, and nothing records when it was written: either could
identify the author (R14).
"""

from datetime import date
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from .base import Contract, NonEmptyStr, new_id

MAX_FEEDBACK_CHARACTERS = 1000
MAX_FEEDBACK_ITEMS = 5
MAX_ACTION_CHARACTERS = 250

FeedbackText = Annotated[NonEmptyStr, StringConstraints(max_length=MAX_FEEDBACK_CHARACTERS)]
ActionText = Annotated[NonEmptyStr, StringConstraints(max_length=MAX_ACTION_CHARACTERS)]


class FeedbackCategory(StrEnum):
    WENT_WELL = "went_well"
    TO_IMPROVE = "to_improve"
    IDEA = "idea"


class RetroStatus(StrEnum):
    COLLECTING = "collecting"  # Anyone in the team can add feedback.
    ANALYSING = "analysing"  # Closed. Themes are being found on the local model.
    REVIEWING = "reviewing"  # The Scrum Master confirms or drops each proposed action.
    DONE = "done"


class ActionStatus(StrEnum):
    PROPOSED = "proposed"
    CREATED = "created"  # In Jira, with a confirmed owner and target date (R16).
    DROPPED = "dropped"
    FAILED = "failed"  # Jira refused or was unavailable. It can be confirmed again.


class FeedbackItem(Contract):
    """One comment, as someone writes it."""

    category: FeedbackCategory
    text: FeedbackText


class FeedbackSubmission(Contract):
    """Sent without signing in. The token proves that the sender may take part."""

    token: NonEmptyStr
    items: Annotated[tuple[FeedbackItem, ...], Field(min_length=1, max_length=MAX_FEEDBACK_ITEMS)]


class FeedbackReceipt(Contract):
    accepted: int
    # For sending more. It says nothing about who sent this, or that it was sent.
    next_token: NonEmptyStr


class RetroToken(Contract):
    """Shown once, to the person who asked for it. Only its hash is stored."""

    token: NonEmptyStr


class AnonymousFeedback(Contract):
    """R14: deliberately has no author or timestamp, since either could identify someone."""

    feedback_id: NonEmptyStr = Field(default_factory=new_id)
    retro_id: NonEmptyStr
    category: FeedbackCategory
    text: NonEmptyStr


class RetroTheme(Contract):
    title: NonEmptyStr
    summary: NonEmptyStr
    category: FeedbackCategory
    # Never fewer than two, so that a theme cannot be one person's words.
    comment_count: Annotated[int, Field(ge=2)]


class RetroActionItem(Contract):
    """R16: created in Jira only once it has an owner and a target date that the team confirmed."""

    action_id: NonEmptyStr = Field(default_factory=new_id)
    theme: str = ""
    summary: ActionText
    status: ActionStatus = ActionStatus.PROPOSED
    owner_id: NonEmptyStr | None = None
    target_date: date | None = None
    issue_key: str | None = None
    audit_ids: tuple[str, ...] = ()
    problem: str = ""

    @model_validator(mode="after")
    def _created_is_complete(self) -> Self:
        if self.status is ActionStatus.CREATED and (
            self.owner_id is None or self.target_date is None
        ):
            raise ValueError("a created action item needs an owner and a target date")
        return self


class Retrospective(Contract):
    retro_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    sprint_id: NonEmptyStr
    sprint_name: str = ""
    status: RetroStatus = RetroStatus.COLLECTING
    opened_at: AwareDatetime
    closes_at: AwareDatetime
    closed_at: AwareDatetime | None = None
    # Counts only: how many people asked for a token, and how many comments arrived.
    participants: int = 0
    comment_count: int = 0
    unthemed_count: int = 0  # Comments that no other comment shared a theme with.
    themes: tuple[RetroTheme, ...] = ()
    # True if the model's themes kept failing the checks, so they were built from counts only.
    template_themes: bool = False
    action_items: tuple[RetroActionItem, ...] = ()

    @property
    def is_open(self) -> bool:
        return self.status is RetroStatus.COLLECTING


class OpenRetroRequest(Contract):
    # How long feedback is collected. The Scrum Master can also close it early.
    minutes: Annotated[int, Field(ge=5, le=14 * 24 * 60)] = 24 * 60


class ConfirmActionRequest(Contract):
    """The owner and target date that the team agreed, and optionally better wording."""

    owner_id: NonEmptyStr
    target_date: date
    summary: ActionText | None = None
