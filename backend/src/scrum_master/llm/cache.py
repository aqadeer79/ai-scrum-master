"""Reuse an earlier answer to a question that means the same (§3.4).

Entries are separate for each role and knowledge-base version, so nobody sees an answer built
from documents they may not read, and new documents make old answers unreachable.
"""

import math
import re
from datetime import timedelta
from hashlib import sha256
from typing import Any, Protocol

import httpx
from sqlalchemy import delete, select

from scrum_master.config.settings import Settings
from scrum_master.contracts import ModelTask, Role, new_id, utc_now
from scrum_master.db.engine import SessionFactory
from scrum_master.db.models import CachedAnswerRow


class Embedder(Protocol):
    model: str

    async def embed(self, text: str) -> list[float]: ...


class OllamaEmbedder:
    def __init__(self, url: str, model: str) -> None:
        self.model = model
        self._url = url

    async def embed(self, text: str) -> list[float]:
        async with httpx.AsyncClient(base_url=self._url, timeout=30) as client:
            response = await client.post("/api/embed", json={"model": self.model, "input": text})
            response.raise_for_status()
            return response.json()["embeddings"][0]


class HashingEmbedder:
    """Offline stand-in that compares words, not meaning."""

    model = "offline-hashing"

    async def embed(self, text: str) -> list[float]:
        vector = [0.0] * 256
        for word in re.findall(r"\w+", text.casefold()):
            vector[int.from_bytes(sha256(word.encode()).digest()[:4]) % len(vector)] += 1
        return vector


class SemanticCache:
    def __init__(self, sessions: SessionFactory, embedder: Embedder, settings: Settings) -> None:
        self._sessions = sessions
        self._embedder = embedder
        self._settings = settings
        self._lifetime = timedelta(hours=settings.semantic_cache.lifetime_hours)

    async def get(
        self, task: ModelTask, role: Role, kb_version: str, question: str
    ) -> dict[str, Any] | None:
        scope = self._scope(task, role, kb_version)
        vector = await self._embedder.embed(question)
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
                row = max(rows, key=lambda item: _cosine(item.embedding, vector), default=None)
        if row is None:
            return None
        similar = _cosine(row.embedding, vector) >= self._settings.semantic_cache.min_similarity
        return row.answer if similar else None

    async def put(
        self, task: ModelTask, role: Role, kb_version: str, question: str, answer: dict[str, Any]
    ) -> None:
        scope = self._scope(task, role, kb_version)
        vector = await self._embedder.embed(question)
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

    def _scope(self, task: ModelTask, role: Role, kb_version: str) -> str:
        route = self._settings.route(task)
        if route.private or not route.cacheable:
            raise ValueError(f"{task} answers must not be cached")
        return f"{task}|{role}|{kb_version}|{self._embedder.model}"


def _cosine(a, b) -> float:
    if len(a) != len(b):
        return 0.0
    lengths = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / lengths if lengths else 0.0
