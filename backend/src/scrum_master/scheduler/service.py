"""Runs the team's work on time (U10): the stand-up on working days, the retrospective and the
sprint report on the last working day of each sprint, and the knowledge-base sync every night.

APScheduler fires the jobs. What makes them safe is the run table: each scheduled run is claimed
once per job, team, and local date, so a restart, a run missed while the server was down, or a
second server never does the same work twice.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from scrum_master.agents.deps import AgentDeps
from scrum_master.channels.base import ConflictError
from scrum_master.config.settings import SchedulerSettings
from scrum_master.contracts import (
    ActivityKind,
    ActivityStatus,
    OperatorAlert,
    RetroStatus,
    RunStatus,
    ScheduledJob,
    ScheduledRun,
    ScheduleEntry,
    Sprint,
    SprintState,
    TeamConfig,
    Weekday,
)
from scrum_master.db.repositories import OperatorAlertRepository, ScheduledRunRepository
from scrum_master.llm.budget import start_run
from scrum_master.observability.activity import ActivityHub

logger = logging.getLogger(__name__)

SYSTEM = "system"
TEAM_JOBS = (ScheduledJob.STANDUP_OPEN, ScheduledJob.RETRO_OPEN, ScheduledJob.REPORT_GENERATE)
# These fire on every working day, but act only on the last working day of the sprint.
SPRINT_JOBS = (ScheduledJob.RETRO_OPEN, ScheduledJob.REPORT_GENERATE)
JOB_NAMES = {
    ScheduledJob.STANDUP_OPEN: "stand-up",
    ScheduledJob.RETRO_OPEN: "retrospective",
    ScheduledJob.REPORT_GENERATE: "sprint report",
    ScheduledJob.KNOWLEDGE_SYNC: "knowledge-base sync",
}
_STATUSES = {
    RunStatus.SUCCEEDED: ActivityStatus.OK,
    RunStatus.SKIPPED: ActivityStatus.OK,
    RunStatus.FAILED: ActivityStatus.FAILED,
}


class Skip(Exception):
    """The job had nothing to do. That is not a failure."""


class Scheduler:
    def __init__(
        self,
        deps: AgentDeps,
        settings: SchedulerSettings,
        *,
        channels,  # ChannelService
        retros,  # RetroService
        runs: ScheduledRunRepository,
        alerts: OperatorAlertRepository,
        activity: ActivityHub,
    ) -> None:
        self._deps = deps
        self._settings = settings
        self._channels = channels
        self._retros = retros
        self._runs = runs
        self._alerts = alerts
        self._activity = activity
        self._scheduler: AsyncIOScheduler | None = None

    @property
    def _now(self) -> Callable[[], datetime]:
        return self._deps.now

    @property
    def _grace(self) -> timedelta:
        return timedelta(minutes=self._settings.misfire_grace_minutes)

    # When jobs run

    def jobs(self, team_id: str | None = None) -> list[tuple[ScheduledJob, str | None]]:
        """Every job, or one team's jobs and the jobs that cover every team."""
        teams = [team.team_id for team in self._deps.teams if team_id in (None, team.team_id)]
        return [(job, team) for team in teams for job in TEAM_JOBS] + [
            (ScheduledJob.KNOWLEDGE_SYNC, None)
        ]

    def trigger(self, job: ScheduledJob, team_id: str | None) -> CronTrigger | None:
        """When the job fires, in the team's time zone. None when the team turned it off."""
        if job is ScheduledJob.KNOWLEDGE_SYNC:
            at = self._settings.knowledge_sync_time
            return CronTrigger(hour=at.hour, minute=at.minute, timezone=UTC)
        team = self._deps.team(team_id)
        enabled, at = {
            ScheduledJob.STANDUP_OPEN: (team.open_standups, team.standup_time),
            ScheduledJob.RETRO_OPEN: (team.open_retros, team.retro_time),
            ScheduledJob.REPORT_GENERATE: (team.write_reports, team.report_time),
        }[job]
        if not enabled:
            return None
        days = ",".join(day.value for day in team.working_days)
        return CronTrigger(day_of_week=days, hour=at.hour, minute=at.minute, timezone=team.tz)

    def describe(self, job: ScheduledJob, team_id: str | None) -> str:
        if job is ScheduledJob.KNOWLEDGE_SYNC:
            return (
                "Indexes changed documents and closed stand-ups every night at "
                f"{self._settings.knowledge_sync_time:%H:%M} UTC."
            )
        team = self._deps.team(team_id)
        zone = team.timezone
        if job is ScheduledJob.STANDUP_OPEN:
            return (
                f"Opens the stand-up at {team.standup_time:%H:%M} ({zone}) on "
                f"{_days(team.working_days)}, for {team.standup_window_minutes} minutes."
            )
        if job is ScheduledJob.RETRO_OPEN:
            return (
                f"Opens the retrospective at {team.retro_time:%H:%M} ({zone}) on the last "
                f"working day of each sprint, for {_duration(team.retro_window_minutes)}."
            )
        return (
            f"Writes the sprint report at {team.report_time:%H:%M} ({zone}) on the last working "
            "day of each sprint."
        )

    async def entries(self, team_id: str) -> list[ScheduleEntry]:
        now, entries = self._now(), []
        triggers = {(job, team): self.trigger(job, team) for job, team in self.jobs(team_id)}
        sprint_jobs_on = any(triggers[job, team_id] for job in SPRINT_JOBS)
        sprint_end, why = await self._last_sprint_day(team_id) if sprint_jobs_on else (None, "")
        for (job, team), trigger in triggers.items():
            next_run, note = (trigger.get_next_fire_time(None, now) if trigger else None), ""
            if trigger and job in SPRINT_JOBS:
                next_run = _first_fire_on(trigger, sprint_end, self._deps.team(team_id), now)
                note = "" if next_run else why or "No run is due in this sprint."
            entries.append(
                ScheduleEntry(
                    job=job,
                    team_id=team,
                    description=self.describe(job, team),
                    enabled=trigger is not None,
                    next_run_at=next_run,
                    note=note,
                    last_run=await self._runs.latest(job, team),
                )
            )
        return entries

    async def _last_sprint_day(self, team_id: str) -> tuple[date | None, str]:
        """The day the retrospective and the report next do anything, or why it is unknown."""
        try:
            sprints = await self._channels.sprints()
        except ConflictError as error:
            logger.warning("Cannot tell when the sprint ends: %s", error)
            return None, "Jira did not say when the sprint ends."
        running = next((item for item in sprints if item.state is SprintState.ACTIVE), None)
        if running is None:
            return None, "No sprint is running."
        return last_working_day(running.end_date, self._deps.team(team_id).working_days), ""

    # Starting and stopping

    async def start(self) -> None:
        """Fire jobs on time from now on, and run what a restart missed."""
        self._scheduler = AsyncIOScheduler(
            timezone=UTC,
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": int(self._grace.total_seconds()),
            },
        )
        for job, team_id in self.jobs():
            self._add(job, team_id)
        self._scheduler.start()
        await self.catch_up()

    def stop(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        self._scheduler = None

    def reschedule(self, team_id: str) -> None:
        """Use the team's new settings."""
        if self._scheduler is not None:
            for job in TEAM_JOBS:
                self._add(job, team_id)

    def _add(self, job: ScheduledJob, team_id: str | None) -> None:
        job_id = f"{job}:{team_id or '*'}"
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)
        if trigger := self.trigger(job, team_id):
            self._scheduler.add_job(self._fire, trigger, args=(job, team_id), id=job_id)

    async def _fire(self, job: ScheduledJob, team_id: str | None) -> None:
        await self.run(job, team_id, self._now())

    async def catch_up(self) -> list[ScheduledRun]:
        """Run each job whose latest time passed within the grace period, if nobody ran it.
        A job missed several times runs once."""
        now, done = self._now(), []
        for job, team_id in self.jobs():
            trigger = self.trigger(job, team_id)
            missed, at = None, trigger and trigger.get_next_fire_time(None, now - self._grace)
            while at is not None and at <= now:
                missed = at
                at = trigger.get_next_fire_time(at, at + timedelta(seconds=1))
            if missed is not None and (run := await self.run(job, team_id, missed)):
                done.append(run)
        return done

    # Running a job

    async def run_now(self, job: ScheduledJob, team_id: str | None, member_id: str) -> ScheduledRun:
        """Run it at once, for a demo or after a failure. The last-day-of-sprint check is
        skipped, and the scheduled run for today still happens."""
        return await self.run(job, team_id, self._now(), requested_by=member_id, scheduled=False)

    async def run(
        self,
        job: ScheduledJob,
        team_id: str | None,
        at: datetime,
        *,
        requested_by: str = SYSTEM,
        scheduled: bool = True,
    ) -> ScheduledRun | None:
        """Run the job for the local date of `at`. None if that run was already claimed."""
        zone = self._deps.team(team_id).tz if team_id else UTC
        run = ScheduledRun(
            job=job,
            team_id=team_id,
            run_date=at.astimezone(zone).date(),
            scheduled=scheduled,
            requested_by=requested_by,
            started_at=self._now(),
        )
        if not await self._runs.claim(run):
            return None
        teams = [team_id] if team_id else [team.team_id for team in self._deps.teams]
        with start_run(self._deps.settings.budgets, run.run_id, teams[0], f"scheduled {job}"):
            self._activity.add(
                ActivityKind.RUN, job, status=ActivityStatus.WAITING, detail=_how(run)
            )
            try:
                status, detail = RunStatus.SUCCEEDED, await self._work(run)
            except Skip as skip:
                status, detail = RunStatus.SKIPPED, str(skip)
            except Exception as error:
                logger.exception("The %s failed (%s)", JOB_NAMES[job], _how(run))
                status, detail = RunStatus.FAILED, _explain(error)
            finished = await self._runs.finish(run, status, detail)
            self._activity.add(ActivityKind.RUN, job, status=_STATUSES[status], detail=detail)
        if status is RunStatus.FAILED:
            await self._alerts.raise_(
                OperatorAlert(
                    team_id=team_id,
                    job=job,
                    run_id=run.run_id,
                    text=f"The {JOB_NAMES[job]} failed ({_how(run)}): {detail} Run it again "
                    "from the schedule once the cause is fixed.",
                )
            )
        for team in teams:
            self._activity.changed(team)
        return finished

    async def _work(self, run: ScheduledRun) -> str:
        """Do the job and say what happened, or raise Skip."""
        job, team_id = run.job, run.team_id
        if job is ScheduledJob.KNOWLEDGE_SYNC:
            report = await self._deps.knowledge.sync()
            changed = len(report.added) + len(report.updated) + len(report.removed)
            return f"{changed} sources changed, {report.unchanged} unchanged."
        team = self._deps.team(team_id)
        if job is ScheduledJob.STANDUP_OPEN:
            latest = await self._deps.standups.latest(team_id)
            if latest and latest.is_open:
                raise Skip("A stand-up was already open.")
            standup = await self._channels.open_standup(team_id)
            closes = standup.closes_at.astimezone(team.tz)
            return f"Opened the stand-up until {closes:%H:%M}."
        sprint = await self._ending_sprint(team, run.run_date, force=not run.scheduled)
        if job is ScheduledJob.RETRO_OPEN:
            current = await self._retros.current(team_id)
            if current and current.status in (RetroStatus.COLLECTING, RetroStatus.ANALYSING):
                raise Skip("A retrospective was already open.")
            await self._retros.open(team_id, team.retro_window_minutes)
            return f"Opened the retrospective for {sprint.name}."
        try:
            await self._channels.request_report(team_id, SYSTEM, sprint.sprint_id)
        except ConflictError as error:
            if "already being written" in str(error):
                raise Skip(str(error)) from None
            raise
        return f"Wrote the report on {sprint.name}."

    async def _ending_sprint(self, team: TeamConfig, today: date, *, force: bool) -> Sprint:
        sprints = await self._channels.sprints()
        running = next((item for item in sprints if item.state is SprintState.ACTIVE), None)
        if running is None:
            raise Skip("No sprint is running.")
        last = last_working_day(running.end_date, team.working_days)
        if not force and today != last:
            raise Skip(f"{running.name} ends on {last}, not today.")
        return running


def _how(run: ScheduledRun) -> str:
    return "scheduled run" if run.scheduled else f"run by {run.requested_by}"


def _first_fire_on(
    trigger: CronTrigger, day: date | None, team: TeamConfig, now: datetime
) -> datetime | None:
    """When the trigger fires on that day, unless the day has passed or never comes."""
    if day is None:
        return None
    start = max(now, datetime.combine(day, time(), team.tz))
    fire = trigger.get_next_fire_time(None, start)
    return fire if fire and fire.astimezone(team.tz).date() == day else None


def last_working_day(end: date, working_days: Sequence[Weekday]) -> date:
    """The last day on or before `end` that the team works."""
    days = list(Weekday)
    for back in range(7):
        day = end - timedelta(days=back)
        if days[day.weekday()] in working_days:
            return day
    return end


def _days(days: Sequence[Weekday]) -> str:
    names = [day.value.capitalize() for day in days]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _duration(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"{minutes // 1440} day{'s' if minutes > 1440 else ''}"
    if minutes % 60 == 0:
        return f"{minutes // 60} hour{'s' if minutes > 60 else ''}"
    return f"{minutes} minutes"


def _explain(error: Exception) -> str:
    text = str(error).strip() or type(error).__name__
    return text if text.endswith(".") else f"{text}."
