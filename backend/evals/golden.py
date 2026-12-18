"""The golden questions for the knowledge base, and the retrieval checks on them."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from scrum_master.contracts import Role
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
