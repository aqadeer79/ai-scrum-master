"""The golden questions for the knowledge base, and the retrieval checks on them.

`python -m evals.golden export` adds the answers that the Scrum Master promoted from the Quality
tab to `kb.jsonl`. Review the new lines and commit them: CI checks them from then on.
"""

import argparse
import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from scrum_master.config.settings import get_settings
from scrum_master.contracts import GoldenCase, Role, utc_now
from scrum_master.db.bootstrap import prepare_database
from scrum_master.db.engine import Database
from scrum_master.db.repositories import GoldenCaseRepository
from scrum_master.observability.logs import configure_logging
from scrum_master.rag.knowledge_base import KnowledgeBase

GOLDEN = Path(__file__).resolve().parents[1] / "tests" / "golden" / "kb.jsonl"
K = 3


class GoldenQuestion(BaseModel):
    id: str
    question: str
    role: Role
    # Text that the right passages contain. None means no source answers it.
    passages: list[str]
    # Text that this role must never be shown.
    hidden: list[str] = []
    answer: str  # The reference answer, empty when the right answer is the fallback.

    @property
    def answerable(self) -> bool:
        return bool(self.passages)


def load_golden(path: Path = GOLDEN) -> list[GoldenQuestion]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [GoldenQuestion.model_validate(json.loads(line)) for line in lines if line.strip()]


@dataclass
class RetrievalResult:
    recall_at_k: float
    leaks: list[str] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)
    # Unanswerable questions that still found passages. The answer step must catch these.
    found_for_unanswerable: list[str] = field(default_factory=list)


async def check_retrieval(
    knowledge: KnowledgeBase, questions: list[GoldenQuestion], k: int = K
) -> RetrievalResult:
    """Recall@k: a question counts if every expected passage is in its top k."""
    hits, result = 0, RetrievalResult(0.0)
    answerable = [question for question in questions if question.answerable]
    for question in questions:
        found = await knowledge.search(question.question, question.role)
        shown = [passage.chunk.content for passage in found]
        if any(text in content for text in question.hidden for content in shown):
            result.leaks.append(question.id)
        if not question.answerable:
            if found:
                result.found_for_unanswerable.append(question.id)
            continue
        top = shown[:k]
        if all(any(text in content for content in top) for text in question.passages):
            hits += 1
        else:
            result.misses.append(question.id)
    result.recall_at_k = hits / len(answerable) if answerable else 0.0
    return result


def append_cases(path: Path, cases: list[GoldenCase]) -> int:
    """Add the cases whose IDs are not in `path` yet. How many it added."""
    known = {question.id for question in load_golden(path)} if path.exists() else set()
    lines = [
        json.dumps(line)
        for line in (case.for_golden_set() for case in cases)
        if line["id"] not in known
    ]
    if lines:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        start = "" if not text or text.endswith("\n") else "\n"
        path.write_text(text + start + "\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


async def export_promoted(database: Database, path: Path = GOLDEN) -> list[GoldenCase]:
    """Append the promoted cases that are not in `path` yet, and mark them exported."""
    cases = GoldenCaseRepository(database.sessions)
    waiting = await cases.unexported()
    await asyncio.to_thread(append_cases, path, waiting)
    if waiting:
        await cases.mark_exported([case.case_id for case in waiting], utc_now())
    return waiting


async def _export(path: Path) -> str:
    settings = get_settings()
    database = Database.from_settings(settings)
    try:
        await prepare_database(database)
        exported = await export_promoted(database, path)
    finally:
        await database.dispose()
    if not exported:
        return "No promoted answers are waiting."
    names = "\n".join(f"  {case.for_golden_set()['id']}: {case.question}" for case in exported)
    return f"Added {len(exported)} to {path}. Review them, then commit the file:\n{names}"


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Manage the knowledge base's golden set.")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="add the promoted answers to kb.jsonl")
    export.add_argument("--file", type=Path, default=GOLDEN, help="the golden set to add to")
    arguments = parser.parse_args()
    print(asyncio.run(_export(arguments.file)))


if __name__ == "__main__":
    main()
