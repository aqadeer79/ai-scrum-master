"""The team's knowledge base: keep it in step with its sources, and search it."""

import asyncio
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from scrum_master.contracts import (
    Blocker,
    Citation,
    DocType,
    KnowledgeSyncReport,
    RejectedSource,
    Role,
)
from scrum_master.llm.embeddings import Embedder, EmbeddingError, Purpose
from scrum_master.rag.chunking import Chunk, split
from scrum_master.rag.documents import KnowledgeSource, PastBlocker, SourceDocument, SourceError
from scrum_master.rag.expansion import Expander, Expansion
from scrum_master.rag.gate import GateReport
from scrum_master.rag.retrieval import (
    CANDIDATES,
    BlendedReranker,
    Candidate,
    Reranker,
    WordIndex,
    best_similarity,
    is_relevant,
    merge_rankings,
)
from scrum_master.rag.store import Collection, IndexedDocument, KnowledgeStore

logger = logging.getLogger(__name__)

RESULTS = 5
MAX_SIMILAR_BLOCKERS = 3
# Below this the best passage is a weak match, and other wordings are worth a model call.
CONFIDENT_SCORE = 0.6
_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b", re.IGNORECASE)
# "The last stand-up" means the newest one, which a search by meaning cannot know.
_LATEST = re.compile(r"\b(?:last|latest|most recent|previous|newest)\b", re.IGNORECASE)
_LATEST_KINDS = (
    (DocType.STANDUP_SUMMARY, re.compile(r"\bstand-?ups?\b", re.IGNORECASE)),
    (DocType.RETRO_ACTIONS, re.compile(r"\bretro(?:spective)?s?\b", re.IGNORECASE)),
    (DocType.SPRINT_REPORT, re.compile(r"\bsprint\b(?!\s*\d)", re.IGNORECASE)),
)
_NAMED_SPRINT = re.compile(r"\bsprint\s*\d", re.IGNORECASE)
MAX_LATEST = 12
Splitter = Callable[[SourceDocument], list[Chunk]]


class KnowledgeError(Exception):
    """The knowledge base cannot do this."""


@dataclass(frozen=True)
class Passage:
    chunk: Chunk
    score: float

    @property
    def citation(self) -> Citation:
        return Citation(source_id=self.chunk.chunk_id, title=self.chunk.header)


@dataclass(frozen=True)
class SimilarBlocker:
    blocker: PastBlocker
    sprint: str
    citation: Citation


class KnowledgeBase:
    def __init__(
        self,
        store: KnowledgeStore,
        sources: Sequence[KnowledgeSource],
        embedders: Sequence[Embedder],
        *,
        expand: Expander | None = None,
        reranker: Reranker | None = None,
        splitter: Splitter = split,
        observe: Callable[[str, float, None, str], None] | None = None,
        pinned: str | None = None,
    ) -> None:
        """`embedders` holds the preferred model first. The others are used only if a first
        collection must be built while the preferred one is unavailable. `pinned` searches one
        collection whether or not it is live, to check it before a swap."""
        self._store = store
        self._sources = sources
        self._embedders = embedders
        self._expand = expand
        self._reranker = reranker or BlendedReranker()
        self._split = splitter
        self._observe = observe or (lambda *_: None)
        self._pinned = pinned
        self._writing = asyncio.Lock()
        self._indexes: dict[tuple[str, Role], WordIndex] = {}

    # Keeping it in step

    async def sync(self) -> KnowledgeSyncReport:
        """Index what changed in the sources since the last time, and forget what is gone."""
        async with self._writing:
            live = await self._store.live()
            if live is None:
                return await self._first_build()
            return await self._update(live.name, self._embedder_for(live))

    async def current_gate(self) -> dict | None:
        """The live collection's quality gate, for the dashboard. Builds nothing."""
        live = await self._store.live()
        if live is None:
            return None
        return {
            "collection": live.name,
            "embedding_model": live.embedding_model,
            **(live.gate or {}),
        }

    async def live(self) -> Collection:
        """The collection that questions go to. The first question builds it if need be."""
        if self._pinned:
            if pinned := await self._store.get(self._pinned):
                return pinned
            raise KnowledgeError(f"there is no collection {self._pinned}")
        if found := await self._store.live():
            return found
        async with self._writing:
            if await self._store.live() is None:
                await self._first_build()
        return await self._store.live()

    async def _first_build(self) -> KnowledgeSyncReport:
        """There is nothing to compare it with yet, so the quality gate does not apply."""
        for embedder in self._embedders:
            try:
                report = await self._update("kb_v1", embedder)
            except EmbeddingError as error:
                logger.warning("Cannot build the knowledge base with %s", error)
            else:
                await self._store.make_live(report.collection)
                return report
        raise KnowledgeError("no embedding model is available")

    async def _update(self, name: str, embedder: Embedder) -> KnowledgeSyncReport:
        documents: dict[str, tuple[str, SourceDocument]] = {}
        rejected: list[RejectedSource] = []
        unavailable: list[str] = []
        for source in self._sources:
            try:
                loaded = await source.load()
            except SourceError as error:
                logger.warning("The source %s is unavailable: %s", source.name, error)
                unavailable.append(source.name)
                continue
            rejected += loaded.rejected
            for document in loaded.documents:
                documents[document.document_id] = (source.name, document)

        known = await self._store.documents(name)
        changed = {
            document_id: (source, document)
            for document_id, (source, document) in documents.items()
            if document_id not in known or known[document_id][1] != document.source_hash
        }
        removed = [
            document_id
            for document_id, (source, _) in known.items()
            if document_id not in documents and source not in unavailable
        ]
        if changed or removed or await self._store.get(name) is None:
            chunks = {
                document_id: self._split(document) for document_id, (_, document) in changed.items()
            }
            texts = [chunk.content for pieces in chunks.values() for chunk in pieces]
            vectors = iter(await embedder.embed(texts, Purpose.DOCUMENT) if texts else [])
            indexed = [
                IndexedDocument(
                    document_id=document_id,
                    source=source,
                    source_hash=document.source_hash,
                    passages=tuple((chunk, next(vectors)) for chunk in chunks[document_id]),
                )
                for document_id, (source, document) in changed.items()
            ]
            await self._store.apply(name, embedder.model, indexed, removed)
        for item in rejected:
            logger.warning("Did not index %s: %s", item.name, item.reason)
        return KnowledgeSyncReport(
            collection=name,
            embedding_model=embedder.model,
            added=tuple(item for item in changed if item not in known),
            updated=tuple(item for item in changed if item in known),
            removed=tuple(removed),
            unchanged=len(documents) - len(changed),
            rejected=tuple(rejected),
            unavailable=tuple(unavailable),
        )

    # Replacing it

    async def build(self) -> KnowledgeSyncReport:
        """Build a new collection beside the live one, with the preferred embedding model."""
        async with self._writing:
            taken = await self._store.names()
            number = max((int(name.removeprefix("kb_v")) for name in taken), default=0) + 1
            return await self._update(f"kb_v{number}", self._embedders[0])

    async def swap(self, name: str) -> KnowledgeSyncReport:
        """Send questions to another collection, if it passed the quality gate as it is now."""
        candidate = await self._store.get(name)
        if candidate is None:
            raise KnowledgeError(f"there is no collection {name}")
        if candidate.gate is None:
            raise KnowledgeError(f"{name} has not been through the quality gate")
        report = GateReport.model_validate(candidate.gate)
        if report.content_hash != candidate.content_hash:
            raise KnowledgeError(f"{name} has changed since its quality check")
        if not report.passed:
            raise KnowledgeError(f"{name} failed the quality gate: {'; '.join(report.problems)}")
        await self._store.make_live(name)
        return await self.sync()  # Add what arrived while it was being checked.

    async def drop(self, name: str) -> None:
        live = await self._store.live()
        if live and live.name == name:
            raise KnowledgeError(f"{name} is live")
        await self._store.drop(name)

    # Searching

    async def search(
        self,
        question: str,
        role: Role,
        *,
        doc_type: DocType | None = None,
        limit: int = RESULTS,
        expand: bool = False,
        collection: str | None = None,
    ) -> list[Passage]:
        """The passages that answer `question`, best first. Only what `role` may read is ranked.

        With `expand`, a question that finds little is also searched in other words.
        """
        started = time.monotonic()
        place = await (self._store.get(collection) if collection else self.live())
        if place is None:
            raise KnowledgeError(f"there is no collection {collection}")
        newest = await self._newest(place, role, question, doc_type)
        found = await self._rank(place, role, question, Expansion(), doc_type)
        weak = not (newest or found) or (found and found[0].score < CONFIDENT_SCORE)
        if expand and self._expand and weak and not newest:
            other = await self._expand(question)
            if other.rewrites or other.likely_answer:
                found = await self._rank(place, role, question, other, doc_type)
        self._observe("search_kb", started, None, "")
        if newest:
            shown = {passage.chunk.chunk_id for passage in newest}
            rest = [passage for passage in found if passage.chunk.chunk_id not in shown]
            return [*newest, *rest][: max(limit, len(newest))]
        return found[:limit]

    async def _newest(
        self, place: Collection, role: Role, question: str, doc_type: DocType | None
    ) -> list[Passage]:
        """Every passage of the newest stand-up, sprint report, or retrospective, if the question
        asks for the last one. A question that names a sprint or a ticket is left to the search."""
        if not _LATEST.search(question) or _KEY.search(question) or _NAMED_SPRINT.search(question):
            return []
        kind = next((kind for kind, words in _LATEST_KINDS if words.search(question)), None)
        if kind is None or doc_type not in (None, kind):
            return []
        index = await self._index(place, role)
        dated = [c for c in index.chunks.values() if c.doc_type is kind and c.as_of]
        if not dated:
            return []
        newest = max(dated, key=lambda chunk: (chunk.as_of, chunk.document_id)).document_id
        chunks = [chunk for chunk in dated if chunk.document_id == newest]
        return [Passage(chunk, 1.0) for chunk in chunks[:MAX_LATEST]]

    async def similar_blockers(self, blocker: Blocker, role: Role) -> list[SimilarBlocker]:
        """Up to three solved blockers like this one (R26)."""
        question = f"{blocker.description}. {blocker.dependency}"
        passages = await self.search(question, role, doc_type=DocType.RESOLVED_BLOCKER, limit=10)
        found: dict[str, SimilarBlocker] = {}
        for passage in passages:
            chunk = passage.chunk
            if chunk.blocker:
                similar = SimilarBlocker(
                    chunk.blocker, chunk.header.split(" | ")[0], passage.citation
                )
                found.setdefault(chunk.document_id, similar)
        return list(found.values())[:MAX_SIMILAR_BLOCKERS]

    async def _rank(
        self,
        place: Collection,
        role: Role,
        question: str,
        other: Expansion,
        doc_type: DocType | None,
    ) -> list[Passage]:
        index = await self._index(place, role)
        embedder = next((e for e in self._embedders if e.model == place.embedding_model), None)
        questions = [question, *other.rewrites]
        by_meaning = [
            await self._store.nearest(place.name, role, vector, CANDIDATES, doc_type)
            for vector in await self._vectors(place, embedder, questions, other.likely_answer)
        ]
        by_words = [
            [
                chunk_id
                for chunk_id in index.search(text)
                if doc_type in (None, index.chunks[chunk_id].doc_type)
            ][:CANDIDATES]
            for text in questions
        ]
        candidates = [
            Candidate(
                chunk=index.chunks[chunk_id],
                similarity=best_similarity(by_meaning, chunk_id),
                coverage=max(index.coverage(text, chunk_id) for text in questions),
            )
            for chunk_id in merge_rankings([*by_meaning, *by_words])[:CANDIDATES]
            if chunk_id in index.chunks
        ]
        keys = {key.upper() for key in _KEY.findall(question)}
        minimum = embedder.min_relevance if embedder else 1.0
        relevant = [item for item in candidates if is_relevant(item, minimum, keys)]
        scores = await self._reranker.score(question, relevant)
        passages = [Passage(c.chunk, s) for c, s in zip(relevant, scores, strict=True)]
        return sorted(passages, key=lambda passage: -passage.score)

    async def _vectors(
        self, place: Collection, embedder: Embedder | None, questions: list[str], passage: str
    ) -> list[list[float]]:
        """None if the collection's own model is unavailable. Word search still works then."""
        if embedder is None:
            logger.warning("%s needs %s, so rebuild it", place.name, place.embedding_model)
            return []
        try:
            vectors = await embedder.embed(questions, Purpose.QUESTION)
            return vectors + (await embedder.embed([passage], Purpose.DOCUMENT) if passage else [])
        except EmbeddingError as error:
            logger.warning("Searching by words only, because of %s", error)
            return []

    async def _index(self, place: Collection, role: Role) -> WordIndex:
        key = (place.version, role)
        if key not in self._indexes:
            index = WordIndex(await self._store.chunks(place.name, role))
            # Forget older versions of this collection.
            self._indexes = {
                known: value
                for known, value in self._indexes.items()
                if known[0] == place.version or not known[0].startswith(f"{place.name}@")
            } | {key: index}
        return self._indexes[key]

    def _embedder_for(self, collection: Collection) -> Embedder:
        for embedder in self._embedders:
            if embedder.model == collection.embedding_model:
                return embedder
        raise KnowledgeError(
            f"{collection.name} was built with {collection.embedding_model}, so build a new one"
        )
