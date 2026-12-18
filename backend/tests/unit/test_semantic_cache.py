from datetime import timedelta

import pytest

from scrum_master.contracts import ModelTask, Role, utc_now
from scrum_master.llm import cache as cache_module
from scrum_master.llm.cache import SemanticCache
from scrum_master.llm.embeddings import HashingEmbedder
from tests.support.models import offline_settings

TASK = ModelTask.KNOWLEDGE_ANSWER
QUESTION = "What evidence does Ready for Test need"
ANSWER = {"text": "A merge request, a build version, and testing notes."}


@pytest.fixture
async def cache(database):
    cache = SemanticCache(database.sessions, HashingEmbedder(), offline_settings())
    await cache.put(TASK, Role.DEV, "kb-1", QUESTION, ANSWER)
    return cache


async def test_the_same_question_hits_and_a_different_one_misses(cache):
    assert await cache.get(TASK, Role.DEV, "kb-1", QUESTION.upper() + "?") == ANSWER
    assert await cache.get(TASK, Role.DEV, "kb-1", "What evidence does Done need") is None


async def test_similarity_must_reach_the_threshold(database):
    class Angles:
        model = "angles"

        async def embed(self, texts, purpose):
            angles = {"base": [1.0, 0.0], "close": [0.96, 0.28], "far": [0.94, 0.3412]}
            return [angles[text] for text in texts]

    cache = SemanticCache(database.sessions, Angles(), offline_settings())
    await cache.put(TASK, Role.DEV, "kb-1", "base", ANSWER)
    assert await cache.get(TASK, Role.DEV, "kb-1", "close") == ANSWER
    assert await cache.get(TASK, Role.DEV, "kb-1", "far") is None


async def test_entries_do_not_cross_roles_or_knowledge_base_versions(cache):
    assert await cache.get(TASK, Role.QA, "kb-1", QUESTION) is None
    assert await cache.get(TASK, Role.DEV, "kb-2", QUESTION) is None


async def test_entries_expire(cache, monkeypatch):
    monkeypatch.setattr(cache_module, "utc_now", lambda: utc_now() + timedelta(hours=25))
    assert await cache.get(TASK, Role.DEV, "kb-1", QUESTION) is None


@pytest.mark.parametrize(
    "task", [ModelTask.STANDUP_EXTRACTION, ModelTask.RETRO_THEMES, ModelTask.CHAT]
)
async def test_write_retro_and_private_tasks_are_never_cached(cache, task):
    with pytest.raises(ValueError, match="must not be cached"):
        await cache.put(task, Role.DEV, "kb-1", QUESTION, ANSWER)
    with pytest.raises(ValueError, match="must not be cached"):
        await cache.get(task, Role.DEV, "kb-1", QUESTION)
