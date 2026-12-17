"""Anonymous retrospectives."""

from datetime import date
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from .base import Contract, NonEmptyStr, new_id


class FeedbackCategory(StrEnum):
    WENT_WELL = "went_well"
    TO_IMPROVE = "to_improve"
    IDEA = "idea"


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


class RetroActionItem(Contract):
    """R16: confirmed only once it has an owner and a target date."""

    summary: NonEmptyStr
    owner_id: NonEmptyStr | None = None
    target_date: date | None = None
    confirmed: bool = False

    @model_validator(mode="after")
    def _confirmed_is_complete(self) -> Self:
        if self.confirmed and (self.owner_id is None or self.target_date is None):
            raise ValueError("a confirmed action item needs an owner and a target date")
        return self


class Retrospective(Contract):
    retro_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    sprint_id: NonEmptyStr
    themes: tuple[RetroTheme, ...] = ()
    action_items: tuple[RetroActionItem, ...] = ()
