"""Knowledge-base tables: versioned collections of documents and passages (pgvector).

On SQLite, which the tests use, similarity is computed in Python.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from sqlalchemy import delete, select, update

from scrum_master.contracts import DocType, Role, utc_now
from scrum_master.db.engine import SessionFactory
from scrum_master.db.models import KbAliasRow, KbChunkRow, KbCollectionRow, KbDocumentRow
from scrum_master.llm.embeddings import cosine
from scrum_master.rag.chunking import Chunk

LIVE = "live"


@dataclass(frozen=True)
class Collection:
    name: str
    embedding_model: str
    content_hash: str
    gate: dict[str, Any] | None = None

    @property
    def version(self) -> str:
        """Changes whenever an answer built from this collection could change."""
        return f"{self.name}@{self.content_hash[:16]}"


@dataclass(frozen=True)
class IndexedDocument:
    """A document that is new or has changed, ready to store."""

    document_id: str
    source: str
    source_hash: str
    passages: tuple[tuple[Chunk, list[float]], ...]


class KnowledgeStore:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def get(self, name: str) -> Collection | None:
        async with self._sessions() as session:
            row = await session.get(KbCollectionRow, name)
            return _collection(row) if row else None

    async def live(self) -> Collection | None:
        """The collection behind the alias."""
        query = select(KbCollectionRow).join(
            KbAliasRow, (KbAliasRow.collection == KbCollectionRow.name) & (KbAliasRow.alias == LIVE)
        )
        async with self._sessions() as session:
            row = await session.scalar(query)
            return _collection(row) if row else None

    async def names(self) -> list[str]:
        async with self._sessions() as session:
            names = select(KbCollectionRow.name).order_by(KbCollectionRow.created_at)
            return list(await session.scalars(names))

    async def make_live(self, name: str) -> None:
        async with self._sessions.begin() as session:
            await session.merge(KbAliasRow(alias=LIVE, collection=name))

    async def save_gate(self, name: str, report: dict[str, Any]) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                update(KbCollectionRow).where(KbCollectionRow.name == name).values(gate=report)
            )

    async def drop(self, name: str) -> None:
        async with self._sessions.begin() as session:
            for table in (KbChunkRow, KbDocumentRow):
                await session.execute(delete(table).where(table.collection == name))
            await session.execute(delete(KbCollectionRow).where(KbCollectionRow.name == name))

    async def documents(self, name: str) -> dict[str, tuple[str, str]]:
        """Each document's source and hash."""
        query = select(KbDocumentRow).where(KbDocumentRow.collection == name)
        async with self._sessions() as session:
            return {
                row.document_id: (row.source, row.source_hash)
                for row in await session.scalars(query)
            }

    async def apply(
        self,
        name: str,
        embedding_model: str,
        changed: Iterable[IndexedDocument],
        removed: Iterable[str],
    ) -> None:
        """Replace changed documents and delete removed ones, all at once. A search sees the
        collection as it was before or after, never in between."""
        changed, removed = list(changed), list(removed)
        stale = [document.document_id for document in changed] + removed
        async with self._sessions.begin() as session:
            for table in (KbChunkRow, KbDocumentRow):
                await session.execute(
                    delete(table).where(table.collection == name, table.document_id.in_(stale))
                )
            for document in changed:
                session.add(
                    KbDocumentRow(
                        collection=name,
                        document_id=document.document_id,
                        source=document.source,
                        source_hash=document.source_hash,
                        created_at=utc_now(),
                    )
                )
                session.add_all(
                    KbChunkRow(
                        collection=name,
                        chunk_id=chunk.chunk_id,
                        document_id=chunk.document_id,
                        position=position,
                        doc_type=chunk.doc_type,
                        audience=f"|{'|'.join(chunk.audience)}|",
                        embedding=vector,
                        document=chunk.model_dump(mode="json"),
                    )
                    for position, (chunk, vector) in enumerate(document.passages)
                )
            await session.flush()
            hashes = await session.execute(
                select(KbDocumentRow.document_id, KbDocumentRow.source_hash)
                .where(KbDocumentRow.collection == name)
                .order_by(KbDocumentRow.document_id)
            )
            content = "\n".join(f"{document_id} {value}" for document_id, value in hashes)
            row = await session.get(KbCollectionRow, name)
            if row is None:
                row = KbCollectionRow(
                    name=name, embedding_model=embedding_model, created_at=utc_now(), gate=None
                )
                session.add(row)
            row.content_hash = sha256(content.encode()).hexdigest()

    async def chunks(self, name: str, role: Role) -> list[Chunk]:
        """Every passage that this role may read."""
        query = (
            select(KbChunkRow.document)
            .where(*_readable(name, role))
            .order_by(KbChunkRow.document_id, KbChunkRow.position)
        )
        async with self._sessions() as session:
            return [Chunk.model_validate(document) for document in await session.scalars(query)]

    async def nearest(
        self,
        name: str,
        role: Role,
        vector: list[float],
        limit: int,
        doc_type: DocType | None = None,
    ) -> Mapping[str, float]:
        """The passages most like `vector`, by chunk ID, with their cosine similarity."""
        conditions = _readable(name, role)
        if doc_type:
            conditions.append(KbChunkRow.doc_type == doc_type)
        async with self._sessions() as session:
            if session.get_bind().dialect.name == "postgresql":
                distance = KbChunkRow.embedding.cosine_distance(vector)
                rows = await session.execute(
                    select(KbChunkRow.chunk_id, distance)
                    .where(*conditions)
                    .order_by(distance)
                    .limit(limit)
                )
                return {chunk_id: 1 - value for chunk_id, value in rows}
            rows = await session.execute(
                select(KbChunkRow.chunk_id, KbChunkRow.embedding).where(*conditions)
            )
            found = [(chunk_id, cosine(stored, vector)) for chunk_id, stored in rows]
        return dict(sorted(found, key=lambda item: -item[1])[:limit])


def _readable(name: str, role: Role) -> list:
    return [
        KbChunkRow.collection == name,
        KbChunkRow.audience.contains(f"|{role}|", autoescape=True),
    ]


def _collection(row: KbCollectionRow) -> Collection:
    return Collection(row.name, row.embedding_model, row.content_hash, row.gate)
