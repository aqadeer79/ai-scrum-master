"""The golden questions, and the knowledge base measured against them (§9, L2)."""

import csv

import pytest

from evals.golden import check_retrieval, load_golden
from evals.ragas_report import Judge, evaluate, without_citations
from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.agents.turns import Reply
from scrum_master.contracts import Citation, Role
from scrum_master.db.bootstrap import prepare_database
from scrum_master.llm.embeddings import HashingEmbedder, OllamaEmbedder
from scrum_master.llm.router import ModelRouter
from scrum_master.rag.documents import FolderSource
from scrum_master.rag.gate import MINIMUM_SCORES
from scrum_master.rag.knowledge_base import KnowledgeBase, KnowledgeError
from scrum_master.rag.store import KnowledgeStore
from scrum_master.synthetic.documents import DOCS_DIR
from tests.support.models import ScriptedProvider, offline_settings

GOLDEN = load_golden()


async def documents_for(role: Role) -> str:
    loaded = await FolderSource(DOCS_DIR).load()
    return "\n".join(d.text for d in loaded.documents if role in d.audience)


async def test_the_golden_set_matches_the_documents():
    assert len({question.id for question in GOLDEN}) == len(GOLDEN)
    assert sum(question.answerable for question in GOLDEN) >= 30
    assert sum(not question.answerable for question in GOLDEN) >= 5
    for question in GOLDEN:
        readable = await documents_for(question.role)
        for text in question.passages:
            # Headers come from metadata, so check the words after them.
            assert text.rsplit("]", 1)[-1].strip() in readable or text.startswith("["), question.id
        for text in question.hidden:
            assert text not in readable, question.id
        assert question.answerable == bool(question.answer), question.id


@pytest.fixture
async def offline_base(database):
    base = KnowledgeBase(
        KnowledgeStore(database.sessions), [FolderSource(DOCS_DIR)], [HashingEmbedder()]
    )
    await base.sync()
    return base


async def test_offline_retrieval_never_shows_a_role_what_it_may_not_read(offline_base):
    result = await check_retrieval(offline_base, GOLDEN)
    assert result.leaks == []
    # The word-counting stand-in is much weaker than a real model. This only guards against
    # it getting worse: it measured 0.69 on 2026-12-18.
    assert result.recall_at_k >= 0.65


@pytest.mark.live
async def test_retrieval_with_embeddinggemma_passes_the_gate(database, ollama):
    base = KnowledgeBase(
        KnowledgeStore(database.sessions),
        [FolderSource(DOCS_DIR)],
        [OllamaEmbedder(ollama, "embeddinggemma")],
    )
    await base.sync()
    result = await check_retrieval(base, GOLDEN)
    assert result.recall_at_k >= MINIMUM_SCORES["recall_at_3"], result.misses
    assert result.leaks == []


async def test_a_collection_that_cannot_be_judged_is_not_swapped_in(database, tmp_path):
    """Without a judge model nothing is measured, so the gate fails and blocks the swap."""
    await prepare_database(database, demo_team=True)
    settings = offline_settings(actor_token_signing_key="k" * 32)
    router = ModelRouter(settings, {}, OFFLINE_HANDLERS)
    embedders = [HashingEmbedder()]
    store = KnowledgeStore(database.sessions)
    base = KnowledgeBase(store, [FolderSource(DOCS_DIR)], embedders)
    await base.sync()
    await base.build()

    report = await evaluate(
        settings, database, "kb_v2", 1, router=router, embedders=embedders, reports=tmp_path
    )
    assert not report.passed
    assert "faithfulness was not measured" in report.problems
    assert (await store.get("kb_v2")).gate["problems"] == list(report.problems)
    with pytest.raises(KnowledgeError, match="failed the quality gate"):
        await base.swap("kb_v2")
    assert (await base.live()).name == "kb_v1"

    (written,) = tmp_path.glob("ragas-kb_v2-*.csv")
    rows = list(csv.DictReader(written.open(encoding="utf-8")))
    (row,) = rows
    assert row["id"] == GOLDEN[0].id and "merge-request link" in row["answer"]
    assert "no model is available for judge" in row["error"]


def test_the_judge_does_not_see_citation_markers():
    reply = Reply(
        text="Add the link [jira-policy#8]. Keep [draft] notes [jira-policy#8][DFR-97].",
        citations=(
            Citation(source_id="jira-policy#8", title="Policy"),
            Citation(source_id="DFR-97", title="Ticket"),
        ),
    )
    assert without_citations(reply) == "Add the link. Keep [draft] notes."


async def test_the_judge_goes_through_the_gateway():
    from pydantic import BaseModel

    class Verdict(BaseModel):
        verdict: int

    settings = offline_settings()
    provider = ScriptedProvider(settings.models.judge, '{"verdict": 1}')
    judge = Judge(ModelRouter(settings, {settings.models.judge: provider}))
    assert await judge.agenerate("Is it faithful?", Verdict) == Verdict(verdict=1)
    assert provider.tasks == ["judge"]
