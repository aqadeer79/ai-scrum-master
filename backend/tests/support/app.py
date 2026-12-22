"""The whole application on an offline board, with a clock that tests can move."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from google.adk.sessions import DatabaseSessionService

from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.application import Application, create_application
from scrum_master.calendar import FakeCalendar
from scrum_master.contracts import AuditRecord, ChannelKind, ChannelMessage, Prompt, TicketStatus
from scrum_master.db.engine import Database
from scrum_master.llm.embeddings import HashingEmbedder
from scrum_master.llm.router import ModelRouter
from tests.support.jira import SIGNING_KEY, JiraHarness, jira_harness
from tests.support.models import offline_settings

READY_FOR_TEST = (
    "is ready for test. MR: https://git.example.com/mr/7, build 1.4.2, testing notes: checked login"
)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


@dataclass
class AppHarness:
    app: Application
    jira: JiraHarness
    calendar: FakeCalendar
    clock: Clock

    async def say(
        self,
        member: str,
        text: str,
        channel: ChannelKind = ChannelKind.STANDUP,
        message_id: str | None = None,
    ) -> list[ChannelMessage]:
        """Post a message and return the replies."""
        person = await self.app.deps.members.get(member)
        return (await self.app.channels.post(person, channel, text, message_id))[1:]

    async def answer(self, member: str, prompt: Prompt, value: str) -> list[ChannelMessage]:
        person = await self.app.deps.members.get(member)
        return (await self.app.channels.answer(person, prompt.prompt_id, value))[1:]

    async def status(self, issue_key: str) -> TicketStatus:
        return (await self.jira.ticket(issue_key)).status

    async def audit(self, target: str | None = None) -> list[AuditRecord]:
        return await self.app.audit_log.list(target=target)

    async def settle(self) -> None:
        """Finish the background work: judging sampled answers, and writing spans, which end
        soon after their runs. Call it before reading either, and before the database closes."""
        await self.app.sampler.drain()
        await self.app.traces.flush()

    def tools_used(self) -> list[str]:
        return [e.name for e in self.app.activity.recent("phoenix") if e.kind == "tool"]


def app_harness(
    database: Database,
    jira: JiraHarness,
    session_url: str,
    clock: Clock,
    *,
    router=None,
    settings=None,
    **parts,
) -> AppHarness:
    """Call it twice with the same arguments to simulate a restart."""
    settings = settings or offline_settings(actor_token_signing_key=SIGNING_KEY)
    calendar = parts.pop("calendar", None) or FakeCalendar(settings.teams[0].tz)
    app = create_application(
        settings,
        database,
        jira_server=jira.server,
        router=router or ModelRouter(settings, {}, OFFLINE_HANDLERS),
        embedders=parts.pop("embedders", None) or [HashingEmbedder()],
        calendar=calendar,
        sessions=DatabaseSessionService(db_url=session_url),
        now=clock,
        **parts,
    )
    return AppHarness(app, jira, calendar, clock)


def demo_clock() -> Clock:
    """The tests' usual time: a Thursday morning in the team's time zone."""
    return Clock(datetime(2026, 12, 17, 9, 5, tzinfo=ZoneInfo("Asia/Karachi")))


@asynccontextmanager
async def fresh_team(
    folder: Path, clock: Clock | None = None, **parts
) -> AsyncIterator[AppHarness]:
    """A new app on new data, so that one evaluation case cannot affect the next."""
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    database = Database(
        f"sqlite+aiosqlite:///{folder}/main.db", f"sqlite+aiosqlite:///{folder}/retro.db"
    )
    await database.create_tables()
    try:
        jira = await jira_harness(database)
        url = f"sqlite+aiosqlite:///{folder}/sessions.db"
        harness = app_harness(database, jira, url, clock or demo_clock(), **parts)
        yield harness
        await harness.settle()
    finally:
        await database.dispose()
