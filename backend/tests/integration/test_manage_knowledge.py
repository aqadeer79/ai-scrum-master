"""The command line and the endpoint that keep the knowledge base up to date."""

import pytest

from scrum_master.contracts import Role
from scrum_master.db.bootstrap import prepare_database
from scrum_master.llm.embeddings import OFFLINE_EMBEDDING
from scrum_master.rag import manage
from scrum_master.rag.gate import MINIMUM_SCORES, assess
from scrum_master.rag.knowledge_base import KnowledgeError
from scrum_master.rag.store import KnowledgeStore
from tests.support.models import offline_settings

# Without a key, a Gemini embedding model leaves only the offline stand-in.
SETTINGS = offline_settings(models={"embedding": "gemini-embedding"})


@pytest.fixture
def command(database):
    async def run(name: str, collection: str | None = None) -> str:
        return await manage.run(name, collection, SETTINGS, database)

    return run


async def test_an_operator_can_replace_the_live_collection(database, command):
    await prepare_database(database, demo_team=True)
    store = KnowledgeStore(database.sessions)
    assert "no collection yet" in await command("status")
    assert f"kb_v1 ({OFFLINE_EMBEDDING})" in await command("sync")
    assert "0 added, 0 updated, 0 removed" in await command("sync")
    assert "kb_v2" in await command("build")
    assert "kb_v2: not live" in await command("status") and "not checked" in await command("status")

    with pytest.raises(KnowledgeError, match="quality gate"):
        await command("swap", "kb_v2")
    content = (await store.get("kb_v2")).content_hash
    failed = assess("kb_v2", content, {})
    await store.save_gate("kb_v2", failed.model_dump(mode="json"))
    assert "failed: recall_at_3 was not measured" in await command("status")
    passed = assess("kb_v2", content, dict.fromkeys(MINIMUM_SCORES, 1.0))
    await store.save_gate("kb_v2", passed.model_dump(mode="json"))

    await command("swap", "kb_v2")
    assert "kb_v2: live" in await command("status") and "passed" in await command("status")
    assert await command("drop", "kb_v1") == "Dropped kb_v1."
    assert await store.chunks("kb_v1", Role.DEV) == []


async def test_a_missing_folder_is_reported(database, tmp_path):
    settings = SETTINGS.model_copy(update={"knowledge_folder": tmp_path / "missing"})
    await prepare_database(database, demo_team=True)
    assert "Unavailable: team-documents" in await manage.run("sync", None, settings, database)
