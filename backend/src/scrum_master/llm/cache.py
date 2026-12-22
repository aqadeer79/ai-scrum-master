"""Reuse an earlier answer to a question that means the same (§3.4).

Entries are separate for each role and knowledge-base version, so nobody sees an answer built
from documents they may not read, and new documents make old answers unreachable. They are also
separate for questions that differ in a number, a ticket, or a word such as "not".
"""

import re
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select

from scrum_master.config.settings import Settings
from scrum_master.contracts import ModelTask, Role, new_id, utc_now
from scrum_master.db.engine import SessionFactory
from scrum_master.db.models import CachedAnswerRow
from scrum_master.llm.embeddings import Embedder, Purpose, cosine

# Words that change the meaning of a question but barely change its vector. With EmbeddingGemma,
# long questions that differ only in the ticket key score 0.98, and "before" and "after" 0.97.
_SPECIFICS = re.compile(
    r"\b(?:[a-z][a-z0-9]*-\d+|\d[\d.-]*|not|no|never|without|except|cannot|\w+n't|before|after)\b"
)


class SemanticCache:
    def __init__(self, sessions: SessionFactory, embedder: Embedder, settings: Settings) -> None:
        self._sessions = sessions
        self._embedder = embedder
        self._settings = settings
        self._lifetime = timedelta(hours=settings.semantic_cache.lifetime_hours)

    async def get(
        self, task: ModelTask, role: Role, kb_version: str, question: str
    ) -> dict[str, Any] | None:
        scope = self._scope(task, role, kb_version, question)
        (vector,) = await self._embedder.embed([question], Purpose.SIMILARITY)
        fresh = (
            select(CachedAnswerRow)
            .where(CachedAnswerRow.scope == scope)
            .where(CachedAnswerRow.created_at > utc_now() - self._lifetime)
        )
        async with self._sessions() as session:
            if session.get_bind().dialect.name == "postgresql":
                distance = CachedAnswerRow.embedding.cosine_distance(vector)
                row = await session.scalar(fresh.order_by(distance).limit(1))
            else:
                rows = list(await session.scalars(fresh))
                row = max(rows, key=lambda item: cosine(item.embedding, vector), default=None)
        if row is None:
            return None
        similar = cosine(row.embedding, vector) >= self._settings.semantic_cache.min_similarity
        return row.answer if similar else None

    async def put(
        self, task: ModelTask, role: Role, kb_version: str, question: str, answer: dict[str, Any]
    ) -> None:
        scope = self._scope(task, role, kb_version, question)
        (vector,) = await self._embedder.embed([question], Purpose.SIMILARITY)
        async with self._sessions.begin() as session:
            await session.execute(
                delete(CachedAnswerRow).where(
                    CachedAnswerRow.created_at <= utc_now() - self._lifetime
                )
            )
            session.add(
                CachedAnswerRow(
                    entry_id=new_id(),
                    scope=scope,
                    created_at=utc_now(),
                    embedding=vector,
                    answer=answer,
                )
            )

    def _scope(self, task: ModelTask, role: Role, kb_version: str, question: str) -> str:
        route = self._settings.route(task)
        if route.private or not route.cacheable:
            raise ValueError(f"{task} answers must not be cached")
        specifics = ",".join(sorted(set(_SPECIFICS.findall(question.casefold()))))
        return f"{task}|{role}|{kb_version}|{self._embedder.model}|{specifics}"
