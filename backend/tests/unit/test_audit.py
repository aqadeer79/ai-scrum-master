import asyncio

import pytest
from pydantic import ValidationError

from scrum_master.audit.service import AuditService
from scrum_master.contracts import AuditOutcome, AuditRecord, PolicyResult
from scrum_master.db.repositories import AuditRepository

DENIAL = PolicyResult(
    decision="denied",
    policy_version="1",
    clause_id="TP-2",
    clause_text="Needs a build version.",
    missing_evidence=("build_version",),
)
MOVE = {"requested_by": "ali", "action": "request_transition", "target": "SCRUM-101"}


@pytest.fixture
def log(database):
    return AuditRepository(database.sessions)


@pytest.fixture
def audit(log):
    return AuditService(log)


async def test_success_is_recorded_before_and_after(audit, log):
    allowed = PolicyResult(
        decision="allowed", policy_version="1", clause_id="TP-2", clause_text="text"
    )
    before = {"status": "In Development"}
    async with audit.track(
        **MOVE, inputs={"build_version": "1.4.2"}, policy=allowed, before=before
    ) as entry:
        assert [r.outcome for r in await log.list()] == [AuditOutcome.STARTED]
        entry.after = {"status": "Ready for Test"}

    started, succeeded = await log.list(action_id=entry.action_id)
    assert (started.outcome, succeeded.outcome) == ("started", "succeeded")
    assert (succeeded.before, succeeded.after) == (before, {"status": "Ready for Test"})
    assert succeeded.inputs == {"build_version": "1.4.2"}
    assert succeeded.policy == allowed
    assert succeeded.requested_by == "ali"


@pytest.mark.parametrize("error", [RuntimeError("503 password=hunter2"), asyncio.CancelledError()])
async def test_failure_is_recorded_and_raised(audit, log, error):
    with pytest.raises(type(error)):
        async with audit.track(**MOVE, inputs={}):
            raise error
    failed = (await log.list())[-1]
    assert failed.outcome == "failed"
    assert failed.error.startswith(type(error).__name__)
    assert "hunter2" not in failed.error


async def test_action_does_not_run_when_audit_is_unavailable(database, audit):
    async with database.engine.begin() as connection:
        await connection.exec_driver_sql("DROP TABLE audit_log")
    ran = False
    with pytest.raises(Exception, match="audit_log"):
        async with audit.track(**MOVE, inputs={}):
            ran = True
    assert not ran


async def test_denials_are_recorded_but_never_performed(audit, log):
    await audit.record(AuditRecord(**MOVE, outcome="denied", policy=DENIAL))
    with pytest.raises(ValueError, match="denied"):
        async with audit.track(**MOVE, inputs={}, policy=DENIAL):
            pass
    assert [r.policy for r in await log.list()] == [DENIAL]


async def test_payloads_are_redacted(audit, log):
    inputs = {"actor_token": "abc", "note": "mail ali@example.com"}
    async with audit.track(**MOVE, inputs=inputs):
        pass
    for record in await log.list():
        assert record.inputs == {"actor_token": "[REDACTED]", "note": "mail [REDACTED_EMAIL]"}


async def test_corrections_keep_both_entries(audit, log):
    async with audit.track(**MOVE, inputs={}) as original:
        pass
    correction = {**MOVE, "requested_by": "hina", "action": "override_transition"}
    async with audit.track(**correction, inputs={}, corrects_action_id=original.action_id):
        pass
    history = await log.list(target="SCRUM-101")
    assert [r.requested_by for r in history] == ["ali", "ali", "hina", "hina"]
    assert history[-1].corrects_action_id == original.action_id


async def test_list_returns_the_latest_entries(audit, log):
    for number in range(3):
        await audit.record(AuditRecord(**MOVE, outcome="started", inputs={"n": number}))
    assert [r.inputs["n"] for r in await log.list(limit=2)] == [1, 2]


def test_failure_needs_an_error():
    with pytest.raises(ValidationError):
        AuditRecord(**MOVE, outcome="failed")
