import os

import pytest
from google.adk.sessions import DatabaseSessionService

from scrum_master.audit.service import AuditService
from scrum_master.contracts import AnonymousFeedback, new_id
from scrum_master.db.engine import Database
from scrum_master.db.repositories import AuditRepository, RetroRepository, RetroTokenStore


async def _check_storage(database: Database, url: str) -> None:
    """Our tables and ADK's share the main database, and sessions survive a restart."""
    run = {"app_name": "scrum-master", "user_id": "ali"}
    service = DatabaseSessionService(db_url=url)
    created = await service.create_session(**run, state={"standup_id": "s1"})
    restarted = DatabaseSessionService(db_url=url)
    loaded = await restarted.get_session(**run, session_id=created.id)
    assert loaded is not None
    assert loaded.state["standup_id"] == "s1"
    await restarted.delete_session(**run, session_id=created.id)

    audit = AuditService(AuditRepository(database.sessions))
    async with audit.track(requested_by="ali", action="test", target="SCRUM-1", inputs={}) as entry:
        entry.after = {"status": "Done"}
    stored = await AuditRepository(database.sessions).list(action_id=entry.action_id)
    assert [r.outcome for r in stored] == ["started", "succeeded"]

    tokens = RetroTokenStore(database.retro_sessions)
    (token,) = await tokens.issue("retro-test", 1)
    assert await tokens.redeem("retro-test", token)
    assert not await tokens.redeem("retro-test", token)

    retros = RetroRepository(database.sessions)
    retro_id = new_id()
    assert await retros.join(retro_id, "ali")
    assert not await retros.join(retro_id, "ali")  # One token each.
    texts = {"Reviews were slow", "Demos went well"}
    await retros.add_feedback(
        [AnonymousFeedback(retro_id=retro_id, category="idea", text=text) for text in texts]
    )
    await retros.reshuffle(retro_id)
    assert {item.text for item in await retros.feedback(retro_id)} == texts
    assert await retros.participants(retro_id) == 1


async def test_sqlite(database, tmp_path):
    await _check_storage(database, f"sqlite+aiosqlite:///{tmp_path}/main.db")


@pytest.mark.skipif("TEST_POSTGRES_URL" not in os.environ, reason="set TEST_POSTGRES_URL to run")
async def test_postgres():
    """Opt-in: `docker compose up -d postgres`, then set TEST_POSTGRES_URL to the server URL."""
    url = os.environ["TEST_POSTGRES_URL"]
    database = Database(url, f"{url}_retro")
    try:
        await database.create_tables()
        await _check_storage(database, url)
    finally:
        await database.dispose()
