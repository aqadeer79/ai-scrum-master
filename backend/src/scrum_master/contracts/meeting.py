"""Meeting coordination."""

from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, model_validator

from .base import Contract, NonEmptyStr, new_id, utc_now


class TimeSlot(Contract):
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def _ends_after_start(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class MeetingStatus(StrEnum):
    AWAITING_SELECTION = "awaiting_selection"
    NO_COMMON_SLOT = "no_common_slot"
    BOOKED = "booked"
    CANCELLED = "cancelled"


class MeetingRequest(Contract):
    """R11: complete before any availability check."""

    request_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    requested_by: NonEmptyStr
    participant_ids: tuple[NonEmptyStr, ...] = ()
    distribution_list: NonEmptyStr | None = None
    duration_minutes: Annotated[int, Field(ge=5, le=480)]
    purpose: NonEmptyStr
    description: NonEmptyStr
    window: TimeSlot
    status: MeetingStatus = MeetingStatus.AWAITING_SELECTION
    candidate_slots: Annotated[tuple[TimeSlot, ...], Field(max_length=3)] = ()
    selected_slot: TimeSlot | None = None
    # Members whose calendars could not be read. They are not assumed to be free.
    unknown_availability: tuple[NonEmptyStr, ...] = ()
    meet_link: NonEmptyStr | None = None
    created_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _is_schedulable(self) -> Self:
        if not self.participant_ids and not self.distribution_list:
            raise ValueError("participants or a distribution list are required")
        if self.window.end - self.window.start < timedelta(minutes=self.duration_minutes):
            raise ValueError("the window is shorter than the meeting")
        if self.selected_slot and self.selected_slot not in self.candidate_slots:
            raise ValueError("the selected slot must be one of the candidates")
        if self.status is MeetingStatus.BOOKED and self.selected_slot is None:
            raise ValueError("a booked meeting needs the requester's selected slot")
        return self
