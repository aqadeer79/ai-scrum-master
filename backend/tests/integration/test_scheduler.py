"""The scheduler, team settings, operator alerts, and Jira's webhook (U10)."""

import hashlib
import hmac
import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from scrum_master.api.app import create_api
from scrum_master.channels.base import ConflictError, NotAllowedError
from scrum_master.contracts import (
    ActivityKind,
    ChannelKind,
    RetroStatus,
    RunStatus,
    ScheduledJob,
    Weekday,
)
from scrum_master.scheduler.service import last_working_day
from tests.support.jira import SIGNING_KEY
from tests.support.models import offline_settings

KARACHI = ZoneInfo("Asia/Karachi")
STANDUP, RETRO, REPORT, SYNC = (
    ScheduledJob.STANDUP_OPEN,
    ScheduledJob.RETRO_OPEN,
    ScheduledJob.REPORT_GENERATE,
    ScheduledJob.KNOWLEDGE_SYNC,
)
SECRET = "a-webhook-secret-for-tests"


def at(clock, day: int, hour: int, minute: int = 0) -> None:
    """Set the clock to a day of Sprint 14, in Karachi. Days 1 to 3 are in January 2027."""
    year, month = (2027, 1) if day <= 3 else (2026, 12)
    clock.now = datetime(year, month, day, hour, minute, tzinfo=KARACHI)


async def openings(team) -> int:
    messages = await team.app.deps.messages.recent("phoenix", ChannelKind.STANDUP)
    return sum(message.text.startswith("Stand-up is open") for message in messages)


def change(team, **values) -> None:
    current = team.app.team_settings.get("phoenix")
    team.app.deps.teams.update("phoenix", current.model_copy(update=values))


# When jobs run


async def test_the_standup_opens_once_at_its_local_time(team, clock):
    at(clock, 24, 19, 30)  # Thursday.

    (run,) = await team.app.scheduler.catch_up()

    assert (run.job, run.status, run.requested_by) == (STANDUP, RunStatus.SUCCEEDED, "system")
    assert (await team.app.deps.standups.latest("phoenix")).is_open
    assert await team.app.scheduler.catch_up() == []
    assert await team.app.scheduler.run(STANDUP, "phoenix", clock.now) is None
    assert await openings(team) == 1


async def test_the_standup_time_follows_daylight_saving_time(team):
    every_day = tuple(Weekday)
    change(team, timezone="America/New_York", working_days=every_day)
    trigger = team.app.scheduler.trigger(STANDUP, "phoenix")

    times, start = [], datetime(2026, 10, 30, tzinfo=ZoneInfo("UTC"))
    fire = trigger.get_next_fire_time(None, start)
    while fire < datetime(2026, 11, 3, 6, tzinfo=ZoneInfo("UTC")):
        times.append(fire)
        fire = trigger.get_next_fire_time(fire, fire + timedelta(seconds=1))

    local = [moment.astimezone(ZoneInfo("America/New_York")) for moment in times]
    assert [moment.day for moment in local] == [30, 31, 1, 2]  # Clocks went back on 1 Nov.
    assert {moment.time() for moment in local} == {time(19, 30)}
    assert [moment.astimezone(ZoneInfo("UTC")).hour for moment in times] == [23, 23, 0, 0]


async def test_nothing_runs_on_a_day_off(team, clock):
    at(clock, 26, 19, 30)  # Saturday.

    assert await team.app.scheduler.catch_up() == []
    assert await team.app.deps.standups.latest("phoenix") is None
    trigger = team.app.scheduler.trigger(STANDUP, "phoenix")
    friday_evening = datetime(2026, 12, 25, 19, 31, tzinfo=KARACHI)
    monday = trigger.get_next_fire_time(None, friday_evening).astimezone(KARACHI)
    assert (monday.date().isoformat(), monday.time()) == ("2026-12-28", time(19, 30))


async def test_a_restart_during_the_window_neither_posts_again_nor_loses_the_close(
    team, restart, clock
):
    at(clock, 24, 19, 30)
    await team.app.scheduler.catch_up()

    clock.advance(5)
    after_restart = restart()
    assert await after_restart.app.scheduler.catch_up() == []
    clock.advance(15)
    await after_restart.app.channels.close_expired()

    assert not (await after_restart.app.deps.standups.latest("phoenix")).is_open
    assert await openings(after_restart) == 1


async def test_a_run_missed_by_more_than_the_grace_period_is_skipped(team, clock):
    at(clock, 24, 20, 31)  # 61 minutes late.

    assert await team.app.scheduler.catch_up() == []
    assert await team.app.deps.standups.latest("phoenix") is None


async def test_the_last_working_day_of_a_sprint_opens_the_retro_and_writes_the_report(team, clock):
    at(clock, 24, 17)  # Thursday; Sprint 14 ends on Sunday 3 January.
    early = await team.app.scheduler.catch_up()
    assert {(run.job, run.status, run.detail) for run in early} == {
        (job, RunStatus.SKIPPED, "Sprint 14 ends on 2027-01-01, not today.")
        for job in (RETRO, REPORT)
    }

    at(clock, 1, 17)  # Friday, its last working day.
    runs = await team.app.scheduler.catch_up()

    assert {(run.job, run.status) for run in runs} == {
        (RETRO, RunStatus.SUCCEEDED),
        (REPORT, RunStatus.SUCCEEDED),
    }
    assert (await team.app.retros.current("phoenix")).status is RetroStatus.COLLECTING
    report = await team.app.deps.reports.latest("phoenix")
    assert (report.metrics.sprint.name, report.requested_by) == ("Sprint 14", "system")
    assert last_working_day(datetime(2027, 1, 3).date(), (Weekday.MON,)).isoformat() == (
        "2026-12-28"
    )


async def test_the_schedule_shows_when_sprint_jobs_will_act(team, clock):
    at(clock, 28, 21)  # Monday; Sprint 14's last working day is Friday 1 January.

    entries = {entry.job: entry for entry in await team.app.scheduler.entries("phoenix")}

    next_runs = {job: entries[job].next_run_at.astimezone(KARACHI) for job in (RETRO, REPORT)}
    assert next_runs == {
        RETRO: datetime(2027, 1, 1, 16, tzinfo=KARACHI),
        REPORT: datetime(2027, 1, 1, 17, tzinfo=KARACHI),
    }
    at(clock, 1, 17, 30)  # The report has already run that day.
    entries = {entry.job: entry for entry in await team.app.scheduler.entries("phoenix")}
    assert entries[REPORT].next_run_at is None and entries[REPORT].enabled
    assert entries[REPORT].note == "No run is due in this sprint."


async def test_the_schedule_says_why_it_cannot_tell_when_the_sprint_ends(team, monkeypatch):
    async def jira_is_down():
        raise ConflictError("Jira did not answer.")

    monkeypatch.setattr(team.app.channels, "sprints", jira_is_down)

    entries = {entry.job: entry for entry in await team.app.scheduler.entries("phoenix")}

    assert entries[RETRO].note == "Jira did not say when the sprint ends."
    assert entries[RETRO].next_run_at is None and entries[STANDUP].next_run_at is not None


async def test_turned_off_jobs_are_not_scheduled(team):
    change(team, open_standups=False)

    entries = {entry.job: entry for entry in await team.app.scheduler.entries("phoenix")}

    assert team.app.scheduler.trigger(STANDUP, "phoenix") is None
    assert not entries[STANDUP].enabled and entries[STANDUP].next_run_at is None
    assert entries[REPORT].enabled and entries[SYNC].team_id is None


async def test_starting_the_scheduler_registers_every_job(team):
    await team.app.scheduler.start()
    try:
        jobs = {job.id: job for job in team.app.scheduler._scheduler.get_jobs()}
        assert set(jobs) == {
            "standup_open:phoenix",
            "retro_open:phoenix",
            "report_generate:phoenix",
            "kb_nightly_sync:*",
        }
        standup = jobs["standup_open:phoenix"].next_run_time.astimezone(KARACHI)
        assert standup.time() == time(19, 30) and standup.weekday() < 5
    finally:
        team.app.scheduler.stop()


# Failures


@pytest.mark.expects_errors
async def test_a_failed_job_raises_an_operator_alert(team, clock, monkeypatch):
    async def jira_is_down(*_):
        raise RuntimeError("Jira did not answer")

    monkeypatch.setattr(team.app.channels, "open_standup", jira_is_down)
    at(clock, 24, 19, 30)

    (run,) = await team.app.scheduler.catch_up()

    assert (run.status, run.detail) == (RunStatus.FAILED, "Jira did not answer.")
    (alert,) = await team.app.alerts.open("phoenix")
    assert alert.text.startswith("The stand-up failed (scheduled run): Jira did not answer.")
    failed = [e for e in team.app.activity.recent("phoenix") if e.kind is ActivityKind.RUN]
    assert failed[-1].status == "failed"

    monkeypatch.undo()
    retried = await team.app.scheduler.run_now(STANDUP, "phoenix", "hina")
    assert (retried.status, retried.scheduled, retried.requested_by) == (
        RunStatus.SUCCEEDED,
        False,
        "hina",
    )


# Through the API


@pytest.fixture
async def api(restart):
    settings = offline_settings(actor_token_signing_key=SIGNING_KEY, jira_webhook_secret=SECRET)
    team = restart(settings=settings)
    transport = httpx.ASGITransport(create_api(team.app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api") as client:

        async def headers(member_id: str) -> dict[str, str]:
            response = await client.post("/session", json={"member_id": member_id})
            return {"Authorization": f"Bearer {response.json()['token']}"}

        yield team, client, headers


async def test_the_scrum_master_changes_the_schedule_and_it_is_kept(api, restart):
    team, client, headers = api
    ali, hina = await headers("ali"), await headers("hina")
    current = (await client.get("/teams/phoenix/settings", headers=ali)).json()
    morning = current | {"standup_time": "08:00:00", "working_days": ["mon", "wed"]}

    assert (await client.put("/teams/phoenix/settings", json=morning, headers=ali)).status_code == (
        403
    )
    nowhere = morning | {"timezone": "Mars/Olympus"}
    assert (
        await client.put("/teams/phoenix/settings", json=nowhere, headers=hina)
    ).status_code == (422)
    changed = await client.put("/teams/phoenix/settings", json=morning, headers=hina)

    assert changed.status_code == 200 and changed.json()["standup_time"] == "08:00:00"
    schedule = (await client.get("/teams/phoenix/schedule", headers=ali)).json()
    (standup,) = [entry for entry in schedule if entry["job"] == STANDUP]
    assert "08:00 (Asia/Karachi) on Mon and Wed" in standup["description"]
    next_run = datetime.fromisoformat(standup["next_run_at"]).astimezone(KARACHI)
    assert (next_run.time(), next_run.weekday()) == (time(8), 0)  # Monday 28 December.
    entry = (await team.audit("team:phoenix"))[-1]
    assert (entry.action, entry.outcome, entry.requested_by, entry.before["standup_time"]) == (
        "update_team_settings",
        "succeeded",
        "hina",
        "19:30:00",
    )

    later = restart()
    await later.app.team_settings.load()
    assert later.app.team_settings.get("phoenix").standup_time == time(8)


async def test_only_the_scrum_master_runs_jobs_and_sees_alerts(api):
    team, client, headers = api
    ali, hina = await headers("ali"), await headers("hina")

    assert (
        await client.post("/teams/phoenix/schedule/standup_open/run", headers=ali)
    ).status_code == (403)
    assert (await client.get("/teams/phoenix/alerts", headers=ali)).status_code == 403
    run = await client.post("/teams/phoenix/schedule/standup_open/run", headers=hina)
    assert run.status_code == 200 and run.json()["status"] == "succeeded"
    again = await client.post("/teams/phoenix/schedule/standup_open/run", headers=hina)
    assert again.json()["status"] == "skipped"
    assert again.json()["detail"] == "A stand-up was already open."
    assert (await client.get("/teams/phoenix/alerts", headers=hina)).json() == []


def signed(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def test_jira_webhooks_must_be_signed_and_a_replay_changes_nothing(api, monkeypatch):
    team, client, _ = api
    syncs = []

    async def sync():
        syncs.append(1)

    monkeypatch.setattr(team.app.knowledge_refresh, "_sync", sync)
    body = json.dumps({"webhookEvent": "jira:issue_updated", "issue": {"key": "SCRUM-94"}}).encode()
    delivery = {"X-Atlassian-Webhook-Identifier": "delivery-1"}

    unsigned = await client.post("/webhooks/jira", content=body, headers=delivery)
    forged = await client.post(
        "/webhooks/jira",
        content=body,
        headers=delivery | {"X-Hub-Signature": signed(body, "not-the-secret-at-all")},
    )
    assert (unsigned.status_code, forged.status_code) == (401, 401)
    assert syncs == []

    with team.app.activity.listen("phoenix") as events:
        first = await client.post(
            "/webhooks/jira", content=body, headers=delivery | {"X-Hub-Signature": signed(body)}
        )
        replay = await client.post(
            "/webhooks/jira", content=body, headers=delivery | {"X-Hub-Signature": signed(body)}
        )
        assert events.get_nowait().refresh and events.empty()

    assert first.status_code == 202
    assert first.json() == {"accepted": True, "duplicate": False, "issue_key": "SCRUM-94"}
    assert replay.json()["duplicate"] is True
    assert syncs == [1]


async def test_the_webhook_is_off_without_a_secret(client):
    body = b'{"issue": {"key": "SCRUM-94"}}'
    response = await client.post(
        "/api/webhooks/jira", content=body, headers={"X-Hub-Signature": signed(body)}
    )
    assert response.status_code == 503


@pytest.fixture
async def client(team):
    transport = httpx.ASGITransport(create_api(team.app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


# The PDM's release card


async def test_a_release_approval_by_anyone_but_the_pdm_is_refused_and_audited(team):
    await team.app.channels.open_standup("phoenix", "hina")
    card = (await team.app.deps.messages.recent("phoenix", ChannelKind.STANDUP))[-1]
    ali = await team.app.deps.members.get("ali")

    with pytest.raises(NotAllowedError):
        await team.app.channels.answer(ali, card.prompt.prompt_id, "approve")

    (entry,) = await team.audit("SCRUM-97")
    assert (entry.action, entry.outcome, entry.requested_by) == (
        "record_pdm_approval",
        "denied",
        "ali",
    )
    assert entry.policy.reason == "The requester is not the PDM."
    assert (await team.status("SCRUM-97")) == "Ready to Showcase"
