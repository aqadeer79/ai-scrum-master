import os

import pytest

from scrum_master.contracts import Blocker, DocType, Role
from scrum_master.db.engine import Database
from scrum_master.rag.documents import FolderSource
from scrum_master.rag.expansion import Expansion
from scrum_master.rag.gate import assess
from scrum_master.rag.knowledge_base import KnowledgeBase, KnowledgeError
from scrum_master.rag.retrieval import merge_rankings
from scrum_master.rag.store import KnowledgeStore
from scrum_master.synthetic.documents import DOCS_DIR
from tests.support.knowledge import CountingEmbedder, ListSource, document

PASSING = {
    "recall_at_3": 0.9,
    "faithfulness": 0.9,
    "answer_relevancy": 0.9,
    "context_recall": 0.9,
}


@pytest.fixture
def store(database):
    return KnowledgeStore(database.sessions)


@pytest.fixture
def embedder():
    return CountingEmbedder()


@pytest.fixture
def source():
    return ListSource(
        document("releases", "Releases happen on Tuesday."),
        document("lunch", "Lunch is at noon."),
        document("budget", "The budget for releases is secret.", (Role.PDM,)),
    )


@pytest.fixture
def small(store, source, embedder):
    """A knowledge base whose sources a test can change."""
    return KnowledgeBase(store, [source], [embedder])


@pytest.fixture
async def phoenix(store, embedder):
    """The synthetic team's documents."""
    base = KnowledgeBase(store, [FolderSource(DOCS_DIR)], [embedder])
    await base.sync()
    return base


def ids(passages) -> list[str]:
    return [passage.chunk.document_id for passage in passages]


# Staying in step with the sources


async def test_only_changed_documents_are_indexed_again(small, source, embedder):
    first = await small.sync()
    assert set(first.added) == {"releases", "lunch", "budget"}
    before = (await small.live()).version
    embedder.texts.clear()

    assert (await small.sync()).unchanged == 3
    assert embedder.texts == [] and (await small.live()).version == before

    source.documents[0] = document("releases", "Releases happen on Friday.")
    report = await small.sync()
    assert (report.updated, report.added, report.unchanged) == (("releases",), (), 2)
    assert embedder.texts == ["[Releases]\nReleases happen on Friday."]
    assert (await small.live()).version != before


async def test_old_passages_disappear(small, source):
    long_text = " ".join(f"Release step {n} takes a while to finish properly." for n in range(20))
    source.documents[0] = document("releases", long_text)
    await small.sync()
    assert len(await small._store.chunks("kb_v1", Role.DEV)) > 3

    source.documents[:2] = [document("releases", "Releases happen on Friday.")]
    report = await small.sync()
    assert report.removed == ("lunch",)
    (only,) = await small._store.chunks("kb_v1", Role.DEV)
    assert only.text == "Releases happen on Friday."
    assert ids(await small.search("When is lunch at noon?", Role.DEV)) == []


async def test_an_unavailable_source_keeps_what_it_gave_before(small, source):
    await small.sync()
    source.broken = True
    report = await small.sync()
    assert report.unavailable == ("list",) and report.removed == ()
    assert ids(await small.search("When do releases happen?", Role.DEV)) == ["releases"]


async def test_changing_the_audience_takes_effect(small, source):
    await small.sync()
    assert "releases" in ids(await small.search("When do releases happen?", Role.DEV))
    source.documents[0] = document("releases", "Releases happen on Tuesday.", (Role.PDM,))
    assert (await small.sync()).updated == ("releases",)
    assert ids(await small.search("When do releases happen?", Role.DEV)) == []


# Searching


@pytest.mark.parametrize("question", ["SCRUM-42", "integration env Redis keeps timing out"])
async def test_ae11_the_key_and_a_paraphrase_both_find_the_blocker(phoenix, question):
    best = await phoenix.search(question, Role.DEV, limit=3)
    assert any("SCRUM-42" in passage.chunk.issue_keys for passage in best)
    assert any("connection pool from 10 to 50" in passage.chunk.content for passage in best)


@pytest.mark.parametrize(
    ("question", "newest"),
    [
        (
            "Which tickets moved to Ready for Test in the last stand-up?",
            "sprint-13-standup-2026-12-03",
        ),
        ("What was our velocity in the last sprint?", "sprint-13-report"),
        ("Who owns the actions from the latest retro?", "sprint-13-retro-actions"),
    ],
)
async def test_the_last_one_is_the_newest(phoenix, question, newest):
    found = await phoenix.search(question, Role.DEV)
    document = [p for p in found if p.chunk.document_id == newest]
    assert found[: len(document)] == document
    every = [c for c in await phoenix._store.chunks("kb_v1", Role.DEV) if c.document_id == newest]
    assert len(document) == len(every)  # Every ticket of that stand-up, not only the best match.


@pytest.mark.parametrize(
    "question",
    [
        "What was our velocity in Sprint 12?",
        "Was SCRUM-42 in the last stand-up?",
        "What is the last step before Done?",
    ],
)
async def test_a_named_sprint_or_ticket_is_searched_as_usual(phoenix, question):
    found = await phoenix.search(question, Role.DEV)
    assert not found or found[0].score < 1.0 or "sprint-13" not in found[0].chunk.document_id


async def test_restricted_passages_are_never_ranked_for_others(phoenix):
    question = "When is the January release planned?"
    assert ids(await phoenix.search(question, Role.PDM))[0] == "release-priorities"
    for role in set(Role) - {Role.PDM}:
        found = await phoenix.search(question, role, limit=100)
        assert "release-priorities" not in ids(found)
        assert all(role in passage.chunk.audience for passage in found)


async def test_similar_blockers_are_solved_ones_and_at_most_three(store, embedder):
    base = KnowledgeBase(store, [FolderSource(DOCS_DIR)], [embedder])
    blocker = Blocker(
        description="Redis on staging runs into a timeout",
        impact="Tests fail",
        dependency="Redis cluster",
        desired_owner="omar",
    )
    similar = await base.similar_blockers(blocker, Role.DEV)
    assert 1 <= len(similar) <= 3
    assert (similar[0].blocker.issue_key, similar[0].sprint) == ("SCRUM-42", "Sprint 11")
    assert similar[0].citation.source_id == "blocker-scrum-42#1"
    only_blockers = await base.search("staging", Role.DEV, doc_type=DocType.RESOLVED_BLOCKER)
    assert {passage.chunk.doc_type for passage in only_blockers} == {DocType.RESOLVED_BLOCKER}


async def test_other_words_are_tried_only_when_little_is_found(store, source, embedder):
    asked = []

    async def expand(question):
        asked.append(question)
        return Expansion(rewrites=["When do releases happen?"], likely_answer="On Tuesday.")

    base = KnowledgeBase(store, [source], [embedder], expand=expand)
    vague = "When does it go live?"
    assert await base.search(vague, Role.DEV) == [] and asked == []
    assert ids(await base.search(vague, Role.DEV, expand=True)) == ["releases"]
    await base.search("Releases happen on Tuesday", Role.DEV, expand=True)
    assert asked == [vague]


async def test_words_still_work_when_the_embedding_model_is_gone(small, embedder):
    await small.sync()
    embedder.broken = True
    assert ids(await small.search("When do releases happen?", Role.DEV)) == ["releases"]


def test_ranks_are_merged_with_rrf():
    # b: 1/62 + 1/61 beats a: 1/61 + 1/63, and c appears only once.
    assert merge_rankings([["a", "b", "c"], ["b", "x", "a"]]) == ["b", "a", "x", "c"]


# Building and replacing


async def test_the_first_build_falls_back_to_the_stand_in(store, source):
    preferred, stand_in = CountingEmbedder("big-model"), CountingEmbedder()
    preferred.broken = True
    base = KnowledgeBase(store, [source], [preferred, stand_in])
    assert (await base.sync()).embedding_model == stand_in.model
    preferred.broken = False
    await base.search("releases", Role.DEV)
    assert preferred.texts == []  # Vectors of different models cannot be compared.


async def test_questions_go_to_the_new_collection_only_after_it_passes(small, store, source):
    await small.sync()
    report = await small.build()
    assert report.collection == "kb_v2" and (await small.live()).name == "kb_v1"

    with pytest.raises(KnowledgeError, match="not been through the quality gate"):
        await small.swap("kb_v2")

    content = (await store.get("kb_v2")).content_hash
    failed = assess("kb_v2", content, PASSING | {"faithfulness": 0.5})
    await store.save_gate("kb_v2", failed.model_dump(mode="json"))
    with pytest.raises(KnowledgeError, match="faithfulness is 0.50, below 0.85"):
        await small.swap("kb_v2")
    assert (await small.live()).name == "kb_v1"

    await store.save_gate("kb_v2", assess("kb_v2", content, PASSING).model_dump(mode="json"))
    source.documents.append(document("late", "Added while the new one was being checked."))
    report = await small.swap("kb_v2")
    assert (await small.live()).name == "kb_v2" and report.added == ("late",)

    with pytest.raises(KnowledgeError, match="is live"):
        await small.drop("kb_v2")
    await small.drop("kb_v1")
    assert await store.names() == ["kb_v2"]
    assert (await small.build()).collection == "kb_v3"


async def test_a_collection_that_changed_after_its_check_is_not_swapped_in(small, store):
    await small.sync()
    await small.build()
    await store.save_gate("kb_v2", assess("kb_v2", "older", PASSING).model_dump(mode="json"))
    with pytest.raises(KnowledgeError, match="changed since its quality check"):
        await small.swap("kb_v2")
    with pytest.raises(KnowledgeError, match="no collection"):
        await small.swap("kb_v9")


def test_a_check_that_did_not_run_counts_as_failed():
    report = assess("kb_v2", "hash", {"recall_at_3": 1.0, "faithfulness": float("nan")}, leaks=1)
    assert not report.passed
    assert report.problems == (
        "faithfulness was not measured",
        "answer_relevancy was not measured",
        "context_recall was not measured",
        "1 restricted passages were visible to the wrong role",
    )


@pytest.mark.skipif("TEST_POSTGRES_URL" not in os.environ, reason="set TEST_POSTGRES_URL to run")
async def test_postgres_search_matches_sqlite(store, phoenix):
    url = os.environ["TEST_POSTGRES_URL"]
    database = Database(url, f"{url}_retro")
    try:
        await database.create_tables()
        remote = KnowledgeStore(database.sessions)
        base = KnowledgeBase(remote, [FolderSource(DOCS_DIR)], [CountingEmbedder()])
        built = (await base.build()).collection
        for question in ("SCRUM-42", "When is the January release planned?"):
            for role in (Role.DEV, Role.PDM):
                there = await base.search(question, role, collection=built)
                here = await phoenix.search(question, role)
                assert [p.score for p in there] == pytest.approx([p.score for p in here], abs=1e-5)
        await base.drop(built)
    finally:
        await database.dispose()
