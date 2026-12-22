"""Scheduled work, operator alerts, and Jira webhooks (U10)."""

from datetime import date
from enum import StrEnum

from pydantic import AwareDatetime, Field

from .base import Contract, IssueKey, NonEmptyStr, new_id, utc_now


class ScheduledJob(StrEnum):
    STANDUP_OPEN = "standup_open"
    RETRO_OPEN = "retro_open"
    REPORT_GENERATE = "report_generate"
    KNOWLEDGE_SYNC = "kb_nightly_sync"


class RunStatus(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    FAILED = "failed"


class ScheduledRun(Contract):
    """One run of a job. A scheduled run is claimed once per job, team, and local date, so a
    restart or a second server never runs it twice."""

    run_id: NonEmptyStr = Field(default_factory=new_id)
    job: ScheduledJob
    team_id: NonEmptyStr | None = None  # None for work that covers every team.
    run_date: date
    scheduled: bool = True  # False when someone pressed "Run now".
    requested_by: NonEmptyStr
    status: RunStatus = RunStatus.STARTED
    started_at: AwareDatetime = Field(default_factory=utc_now)
    finished_at: AwareDatetime | None = None
    detail: str = ""


class ScheduleEntry(Contract):
    """A job as the web app shows it."""

    job: ScheduledJob
    team_id: NonEmptyStr | None = None
    description: NonEmptyStr
    enabled: bool
    next_run_at: AwareDatetime | None = None
    # Why an enabled job has no next run, such as when no sprint is running.
    note: str = ""
    last_run: ScheduledRun | None = None


class OperatorAlert(Contract):
    """A scheduled job failed. Shown to the Scrum Master until they clear it."""

    alert_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr | None = None
    job: ScheduledJob
    run_id: NonEmptyStr
    text: NonEmptyStr
    raised_at: AwareDatetime = Field(default_factory=utc_now)
    cleared_at: AwareDatetime | None = None
    cleared_by: NonEmptyStr | None = None


class WebhookReceipt(Contract):
    accepted: bool
    duplicate: bool = False
    issue_key: IssueKey | None = None
