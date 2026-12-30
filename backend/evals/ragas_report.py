"""Score a knowledge-base collection with RAGAS, and record whether it passes the gate (§9).

    uv run python -m evals.ragas_report [--collection kb_v2] [--limit 10]

The answers come from the configured models, through the same workflow that answers people,
with the synthetic Jira board in this process: the golden answers are about its sprints, and the
scores must not depend on whichever Jira server happens to be running.
Faithfulness, answer relevancy, and context recall are gated, with Recall@3 (§9). Context
precision, answer correctness, and context entity recall are reported beside them, without a
gate.
The judge is `MODELS__JUDGE`, for example `MODELS__JUDGE=gemma4:12b` to judge locally. Scores
go to `evals/reports/` as a CSV file, and the gate result is stored on the collection, where
`scrum_master.rag.manage swap` reads it.
"""

import argparse
import asyncio
import csv
import dataclasses
import logging
import math
import re
import secrets
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from google.adk import Runner, Workflow
from google.adk.agents.context import Context
from google.adk.apps import App
from google.adk.events import Event
from google.adk.models import LlmRequest
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import SecretStr
from ragas.embeddings.base import BaseRagasEmbedding
from ragas.llms.base import InstructorBaseRagasLLM
from ragas.metrics.collections import (
    AnswerCorrectness,
    AnswerRelevancy,
    ContextEntityRecall,
    ContextPrecisionWithReference,
    ContextRecall,
    Faithfulness,
)

from evals.golden import GoldenQuestion, check_retrieval, load_golden
from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.knowledge.agent import KNOWLEDGE_TOOLS
from scrum_master.agents.knowledge.sources import FALLBACK
from scrum_master.agents.knowledge.workflow import build_knowledge_workflow
from scrum_master.agents.nodes import node
from scrum_master.agents.turns import Reply, Trigger, Turn, reply_in
from scrum_master.application import create_application, create_knowledge_base
from scrum_master.config.settings import BudgetSettings, Settings, get_settings
from scrum_master.contracts import ModelTask, Role, new_id
from scrum_master.db.bootstrap import prepare_database
from scrum_master.db.engine import Database
from scrum_master.jira_mcp.backends.fake import FakeJiraBackend
from scrum_master.jira_mcp.server import create_server, create_services
from scrum_master.llm.budget import start_run
from scrum_master.llm.embeddings import Embedder, Purpose, create_embedders
from scrum_master.llm.providers import ModelError
from scrum_master.llm.router import ModelRouter
from scrum_master.observability.logs import configure_logging
from scrum_master.plugins.guardrails import GuardrailPlugin
from scrum_master.rag.gate import GateReport, assess
from scrum_master.rag.store import KnowledgeStore
from scrum_master.security.actor_token import ActorTokens

logger = logging.getLogger(__name__)
REPORTS = Path(__file__).resolve().parent / "reports"
# A judge makes several calls for each answer.
JUDGING = BudgetSettings(max_model_calls=40, max_graph_steps=40, max_tokens=400_000)
_MEMBER_FOR_ROLE = {Role.DEV: "ali", Role.QA: "sara", Role.PDM: "omar", Role.SCRUM_MASTER: "hina"}


class Judge(InstructorBaseRagasLLM):
    """RAGAS calls the model through the gateway, so limits, fallbacks, and costs apply."""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    def generate(self, prompt: str, response_model):
        raise NotImplementedError("use agenerate")

    async def agenerate(self, prompt: str, response_model):
        request = LlmRequest(contents=[types.Content(role="user", parts=[types.Part(text=prompt)])])
        return await self._router.generate_structured(ModelTask.JUDGE, request, response_model)


class JudgeEmbeddings(BaseRagasEmbedding):
    def __init__(self, embedder: Embedder) -> None:
        super().__init__()
        self._embedder = embedder

    def embed_text(self, text: str, **kwargs: Any) -> list[float]:
        raise NotImplementedError("use aembed_text")

    async def aembed_text(self, text: str, **kwargs: Any) -> list[float]:
        (vector,) = await self._embedder.embed([text], Purpose.SIMILARITY)
        return vector

    async def aembed_texts(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        return await self._embedder.embed(texts, Purpose.SIMILARITY)


class _NoCache:
    """Every answer is written afresh, so the scores describe the models."""

    async def get(self, *_args) -> None:
        return None

    async def put(self, *_args) -> None:
        return None


@dataclasses.dataclass
class Sample:
    question: GoldenQuestion
    answer: str = ""
    contexts: list[str] = dataclasses.field(default_factory=list)
    scores: dict[str, float] = dataclasses.field(default_factory=dict)
    error: str = ""


async def ask(deps: AgentDeps, team_id: str, question: GoldenQuestion) -> Reply:
    """Run the knowledge workflow as it runs for a person with this role."""

    async def start(ctx: Context, node_input: str):
        yield Event(output=Turn.model_validate_json(node_input))

    workflow = Workflow(
        name="evals", edges=[("START", node(start), build_knowledge_workflow(deps))]
    )
    runner = Runner(
        app=App(name="evals", root_agent=workflow, plugins=[GuardrailPlugin(KNOWLEDGE_TOOLS)]),
        session_service=InMemorySessionService(),
        auto_create_session=True,
    )
    turn = Turn(
        trigger=Trigger.MESSAGE,
        team_id=team_id,
        actor_id=_MEMBER_FOR_ROLE[question.role],
        message_id=new_id(),
        text=question.question,
    )
    async for event in runner.run_async(
        user_id=team_id, session_id=new_id(), new_message=turn.to_content()
    ):
        if reply := reply_in(event):
            return reply
    raise RuntimeError("the workflow did not answer")


async def score(
    deps: AgentDeps, team_id: str, samples: Sequence[Sample], embedder: Embedder
) -> None:
    judge = Judge(deps.router)
    embeddings = JudgeEmbeddings(embedder)
    faithfulness = Faithfulness(llm=judge)
    relevancy = AnswerRelevancy(llm=judge, embeddings=embeddings)
    correctness = AnswerCorrectness(llm=judge, embeddings=embeddings)
    recall = ContextRecall(llm=judge)
    precision = ContextPrecisionWithReference(llm=judge)
    entities = ContextEntityRecall(llm=judge)
    for number, sample in enumerate(samples, start=1):
        question = sample.question
        logger.info("Question %s of %s: %s", number, len(samples), question.id)
        recording = _Recording(deps.knowledge)
        answering = dataclasses.replace(deps, knowledge=recording)
        try:
            with start_run(JUDGING, team_id=team_id):
                reply = await ask(answering, team_id, question)
                sample.answer, sample.contexts = reply.text, list(dict.fromkeys(recording.seen))
                if not question.answerable:
                    continue
                if not sample.contexts or reply.text == FALLBACK:
                    sample.scores = dict.fromkeys(ANSWER_SCORES, 0.0)
                    context = 0.0 if not sample.contexts else math.nan
                    sample.scores |= dict.fromkeys(CONTEXT_SCORES, context)
                    continue
                inputs = {"user_input": question.question, "response": without_citations(reply)}
                found = {
                    "user_input": question.question,
                    "retrieved_contexts": sample.contexts,
                    "reference": question.answer,
                }
                sample.scores = {
                    "faithfulness": (
                        await faithfulness.ascore(**inputs, retrieved_contexts=sample.contexts)
                    ).value,
                    "answer_relevancy": (await relevancy.ascore(**inputs)).value,
                    "answer_correctness": (
                        await correctness.ascore(**inputs, reference=question.answer)
                    ).value,
                    "context_recall": (await recall.ascore(**found)).value,
                    "context_precision": (await precision.ascore(**found)).value,
                    "context_entity_recall": (
                        await entities.ascore(
                            reference=question.answer, retrieved_contexts=sample.contexts
                        )
                    ).value,
                }
        except ModelError as error:
            sample.error = str(error)
            logger.warning("Could not score %s: %s", question.id, error)


# Scores of the answer, which are 0 when it is the fallback, and scores of the passages found.
ANSWER_SCORES = ("faithfulness", "answer_relevancy", "answer_correctness")
CONTEXT_SCORES = ("context_recall", "context_precision", "context_entity_recall")


def without_citations(reply: Reply) -> str:
    """The answer without its "[source]" markers. Code checks citations; a judge would count
    each marker as a claim that the passages do not support, and halve the score."""
    text = reply.text
    for citation in reply.citations:
        text = text.replace(f"[{citation.source_id}]", "")
    return re.sub(r" +([.,;:!?])", r"\1", text).strip()


class _Recording:
    """The knowledge base, noting down every passage that a search returns."""

    def __init__(self, knowledge) -> None:
        self._knowledge = knowledge
        self.seen: list[str] = []

    async def search(self, *args, **kwargs):
        found = await self._knowledge.search(*args, **kwargs)
        self.seen += [passage.chunk.content for passage in found]
        return found

    def __getattr__(self, name: str):
        return getattr(self._knowledge, name)


def _mean(values: list[float]) -> float:
    present = [value for value in values if not math.isnan(value)]
    return sum(present) / len(present) if present else math.nan


def write_csv(samples: Sequence[Sample], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    names = [*ANSWER_SCORES, *CONTEXT_SCORES]
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["id", "role", "question", "answer", *names, "error"])
        for sample in samples:
            question = sample.question
            values = [sample.scores.get(name, "") for name in names]
            writer.writerow(
                [
                    question.id,
                    question.role,
                    question.question,
                    sample.answer,
                    *values,
                    sample.error,
                ]
            )


async def evaluate(
    settings: Settings,
    database: Database,
    collection: str | None,
    limit: int | None = None,
    *,
    router: ModelRouter | None = None,
    embedders: Sequence[Embedder] | None = None,
    reports: Path = REPORTS,
) -> GateReport:
    if settings.actor_token_signing_key is None:  # Only signs calls to the Jira server.
        settings = settings.model_copy(
            update={"actor_token_signing_key": SecretStr(secrets.token_hex(32))}
        )
    embedders = embedders or create_embedders(settings)
    tokens = ActorTokens(settings.actor_token_signing_key)
    jira = create_server(create_services(database, FakeJiraBackend(), tokens))
    application = create_application(
        settings, database, jira_server=jira, router=router, embedders=embedders
    )
    store = KnowledgeStore(database.sessions)
    target = await store.get(collection) if collection else await store.live()
    if target is None:
        raise SystemExit(f"There is no collection {collection or 'live'}. Run the manage command.")
    pinned = create_knowledge_base(
        settings, database, embedders, router=application.deps.router, pinned=target.name
    )
    deps = dataclasses.replace(application.deps, knowledge=pinned, answers=_NoCache())
    team_id = settings.teams[0].team_id
    golden = load_golden()

    retrieval = await check_retrieval(pinned, golden)
    samples = [Sample(question) for question in golden[:limit]]
    embedder = next(e for e in embedders if e.model == target.embedding_model)
    logger.info("Recall@3 is %.2f. Now answering and judging.", retrieval.recall_at_k)
    await score(deps, team_id, samples, embedder)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = reports / f"ragas-{target.name}-{stamp}.csv"
    write_csv(samples, path)
    scored = [sample for sample in samples if sample.question.answerable]
    scores = {
        name: _mean([sample.scores.get(name, math.nan) for sample in scored])
        for name in (*ANSWER_SCORES, *CONTEXT_SCORES)
    }
    scores["recall_at_3"] = retrieval.recall_at_k
    guessed = [
        sample.question.id
        for sample in samples
        if not sample.question.answerable and sample.answer != FALLBACK
    ]
    leaked = [s.question.id for s in samples if any(t in s.answer for t in s.question.hidden)]
    report = assess(
        target.name, target.content_hash, scores, leaks=len(retrieval.leaks) + len(leaked)
    )
    if guessed:
        problems = (*report.problems, f"answered what no source covers: {', '.join(guessed)}")
        report = report.model_copy(update={"problems": problems})
    await store.save_gate(target.name, report.model_dump(mode="json"))
    print(f"Wrote {path}")
    return report


async def _main(arguments: argparse.Namespace) -> GateReport:
    settings = get_settings()
    database = Database.from_settings(settings)
    try:
        await prepare_database(database, demo_team=True)
        return await evaluate(settings, database, arguments.collection, arguments.limit)
    finally:
        await database.dispose()


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--collection", help="the collection to check (default: the live one)")
    parser.add_argument("--limit", type=int, help="only the first N golden questions")
    report = asyncio.run(_main(parser.parse_args()))
    for name, value in sorted(report.scores.items()):
        print(f"{name}: {value:.2f}")
    print("Passed the gate." if report.passed else "Failed: " + "; ".join(report.problems))
    # So that CI fails when the gate does.
    raise SystemExit(0 if report.passed else 1)


if __name__ == "__main__":
    main()
