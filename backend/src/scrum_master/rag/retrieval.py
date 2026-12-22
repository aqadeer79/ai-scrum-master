"""Rank passages: by meaning and by words, merged, then scored against the question (§3.8)."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from rank_bm25 import BM25Okapi

from scrum_master.llm.words import tokenize
from scrum_master.rag.chunking import Chunk

CANDIDATES = 50
RRF_K = 60
# Small, because ranking by meaning alone did best on the golden questions. It settles close
# calls, and ranks everything when the embedding model is unavailable.
WORDS_WEIGHT = 0.1


class WordIndex:
    """BM25 over the passages that one role may read."""

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.chunks = {chunk.chunk_id: chunk for chunk in chunks}
        self._tokens = {chunk.chunk_id: tokenize(chunk.content) for chunk in chunks}
        self._bm25 = BM25Okapi(list(self._tokens.values())) if chunks else None

    def search(self, question: str) -> dict[str, float]:
        """Passages that share a word with the question, best first."""
        wanted = set(tokenize(question))
        if not wanted or self._bm25 is None:
            return {}
        scores = self._bm25.get_scores(sorted(wanted))
        found = [
            (chunk_id, float(score))
            for (chunk_id, tokens), score in zip(self._tokens.items(), scores, strict=True)
            if not wanted.isdisjoint(tokens)
        ]
        return dict(sorted(found, key=lambda item: -item[1]))

    def coverage(self, question: str, chunk_id: str) -> float:
        """How much of the question a passage mentions. Rare words count for more."""
        wanted = set(tokenize(question))
        if not wanted:
            return 0.0
        rarest = max(self._bm25.idf.values(), default=1.0)
        weights = {word: max(self._bm25.idf.get(word, rarest), 0.1) for word in wanted}
        present = wanted.intersection(self._tokens[chunk_id])
        return sum(weights[word] for word in present) / sum(weights.values())


def merge_rankings(rankings: Iterable[Iterable[str]]) -> list[str]:
    """Reciprocal Rank Fusion: each list adds 1 / (60 + rank), so no score scale wins."""
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (RRF_K + rank)
    return sorted(scores, key=lambda chunk_id: -scores[chunk_id])


@dataclass(frozen=True)
class Candidate:
    chunk: Chunk
    similarity: float  # Cosine similarity to the question.
    coverage: float  # Share of the question's words, by weight.


class Reranker(Protocol):
    async def score(self, question: str, candidates: Sequence[Candidate]) -> list[float]: ...


class BlendedReranker:
    """Orders candidates by meaning and by matching words.

    The plan asks for a cross-encoder here. See the decision log (§12) for why there is none yet.
    """

    async def score(self, question: str, candidates: Sequence[Candidate]) -> list[float]:
        return [item.similarity + WORDS_WEIGHT * item.coverage for item in candidates]


def is_relevant(candidate: Candidate, min_similarity: float, keys: Iterable[str]) -> bool:
    """Whether a passage is about the question at all. A ticket that it names always counts."""
    if not set(keys).isdisjoint(candidate.chunk.issue_keys):
        return True
    return candidate.similarity >= min_similarity or candidate.coverage >= 0.6


def best_similarity(results: Iterable[Mapping[str, float]], chunk_id: str) -> float:
    return max((result.get(chunk_id, 0.0) for result in results), default=0.0)
