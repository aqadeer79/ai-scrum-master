"""Stand-ups: the window, who took part, and what happened to each ticket (R3-R5)."""

from datetime import date
from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from .base import Contract, NonEmptyStr, new_id, utc_now
from .jira import Ticket, TicketUpdate
from .jira_tools import JiraWriteResult


class Attendance(StrEnum):
    RESPONDED = "responded"
    EXCUSED = "excused"
    MISSING = "missing"


class Attendee(Contract):
    member_id: NonEmptyStr
    attendance: Attendance
    # Why someone is excused, without any detail from their calendar.
    note: str = ""


class Absence(Contract):
    """Declared by the member. The reason is never stored."""

    member_id: NonEmptyStr
    first_day: date
    last_day: date
    declared_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _days_in_order(self) -> Self:
        if self.last_day < self.first_day:
            raise ValueError("last_day is before first_day")
        return self


class TicketOutcome(Contract):
    """One ticket update, and the result of everything it asked for."""

    update: TicketUpdate
    results: tuple[JiraWriteResult, ...] = ()
    # What the assistant could not do, such as find the ticket.
    problem: str = ""


class Standup(Contract):
    standup_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    opened_at: AwareDatetime
    closes_at: AwareDatetime
    closed_at: AwareDatetime | None = None
    sprint_name: str = ""
    # The sprint's tickets when the window opened. Questions use these; the Jira server decides.
    tickets: tuple[Ticket, ...] = ()
    attendees: tuple[Attendee, ...] = ()
    summary: str = ""

    @property
    def is_open(self) -> bool:
        return self.closed_at is None
