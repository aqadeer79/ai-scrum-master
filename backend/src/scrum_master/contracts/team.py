"""Team members, roles, and per-team schedule."""

from datetime import time
from enum import StrEnum
from typing import Annotated
from zoneinfo import ZoneInfo, available_timezones

from pydantic import EmailStr, Field, field_validator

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
    email: EmailStr
    role: Role
    jira_account_id: NonEmptyStr | None = None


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

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError(f"unknown timezone: {value}")
        return value

    @field_validator("standup_time")
    @classmethod
    def _local_time(cls, value: time) -> time:
        if value.tzinfo is not None:
            raise ValueError("standup_time is local to the team timezone; omit the UTC offset")
        return value

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)
