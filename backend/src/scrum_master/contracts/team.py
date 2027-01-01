"""Team members, roles, and per-team schedule."""

from datetime import time
from enum import StrEnum
from typing import Annotated, Self
from zoneinfo import ZoneInfo, available_timezones

from pydantic import EmailStr, Field, field_validator, model_validator

from .base import Contract, NonEmptyStr


class Role(StrEnum):
    DEV = "dev"
    QA = "qa"
    PDM = "pdm"
    SCRUM_MASTER = "scrum_master"


class Weekday(StrEnum):
    MON = "mon"
    TUE = "tue"
    WED = "wed"
    THU = "thu"
    FRI = "fri"
    SAT = "sat"
    SUN = "sun"


class TeamMember(Contract):
    member_id: NonEmptyStr
    team_id: NonEmptyStr
    display_name: NonEmptyStr
    # Unknown if Jira hides it. Only calendars need it.
    email: EmailStr | None = None
    role: Role
    jira_account_id: NonEmptyStr | None = None

    @property
    def names(self) -> tuple[str, ...]:
        """What people may call them: their full name, and each part of it."""
        parts = [part for part in self.display_name.split() if len(part) > 2]
        return tuple(dict.fromkeys([self.display_name, *parts]))


class TeamConfig(Contract):
    team_id: NonEmptyStr
    name: NonEmptyStr
    timezone: NonEmptyStr = "UTC"
    standup_time: time = time(19, 30)
    standup_window_minutes: Annotated[int, Field(ge=1, le=240)] = 15
    working_days: Annotated[tuple[Weekday, ...], Field(min_length=1)] = (
        Weekday.MON,
        Weekday.TUE,
        Weekday.WED,
        Weekday.THU,
        Weekday.FRI,
    )
    # Meetings are only offered between these local times on working days.
    workday_start: time = time(9)
    workday_end: time = time(18)
    # How many closed sprints a sprint report's velocity covers.
    report_history_sprints: Annotated[int, Field(ge=1, le=10)] = 3
    # What the scheduler does (U10). The buttons in the web app work either way.
    open_standups: bool = True
    # On the last working day of each sprint, open the retrospective and write the report.
    open_retros: bool = True
    retro_time: time = time(16)
    retro_window_minutes: Annotated[int, Field(ge=30, le=4320)] = 1440
    write_reports: bool = True
    report_time: time = time(17)
    # Google Groups that can be invited by name, such as {"leads": "leads@example.com"}.
    google_groups: dict[NonEmptyStr, EmailStr] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        return _known_timezone(value)

    @field_validator("standup_time", "workday_start", "workday_end", "retro_time", "report_time")
    @classmethod
    def _local_time(cls, value: time) -> time:
        return _local_time(value)

    @model_validator(mode="after")
    def _workday_in_order(self) -> Self:
        if self.workday_end <= self.workday_start:
            raise ValueError("workday_end must be after workday_start")
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


class TeamSettings(Contract):
    """What the Scrum Master may change about the team's schedule."""

    timezone: NonEmptyStr
    standup_time: time
    standup_window_minutes: Annotated[int, Field(ge=1, le=240)]
    working_days: Annotated[tuple[Weekday, ...], Field(min_length=1)]
    open_standups: bool
    open_retros: bool
    retro_time: time
    retro_window_minutes: Annotated[int, Field(ge=30, le=4320)]
    write_reports: bool
    report_time: time

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        return _known_timezone(value)

    @field_validator("standup_time", "retro_time", "report_time")
    @classmethod
    def _local_time(cls, value: time) -> time:
        return _local_time(value)

    @classmethod
    def of(cls, team: TeamConfig) -> Self:
        return cls.model_validate(team.model_dump(include=set(cls.model_fields)))


def _known_timezone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError(f"unknown timezone: {value}")
    return value


def _local_time(value: time) -> time:
    if value.tzinfo is not None:
        raise ValueError("team times are local to the team timezone; omit the UTC offset")
    return value
