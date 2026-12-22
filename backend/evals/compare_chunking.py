"""Compare structure-aware chunking with semantic chunking on the golden questions (§3.8).

    uv run python -m evals.compare_chunking

Semantic chunking starts a new passage where the meaning of neighbouring sentences changes most.
It uses the configured embedding model, and the result goes in the decision log.
"""

import asyncio
import re
import statistics
import tempfile

from evals.golden import check_retrieval, load_golden
from scrum_master.config.settings import get_settings
from scrum_master.db.engine import Database
from scrum_master.llm.embeddings import Embedder, Purpose, cosine, create_embedders
from scrum_master.rag.chunking import Chunk, split, to_chunks
from scrum_master.rag.documents import FolderSource, SourceDocument
from scrum_master.rag.knowledge_base import KnowledgeBase
from scrum_master.rag.store import KnowledgeStore

MAX_CHARACTERS = 600
_SENTENCE = re.compile(r"(?<=[.!?:])\s+|\n+")


def sentences(document: SourceDocument) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(document.text) if part.strip()]


async def semantic_splitter(documents: list[SourceDocument], embedder: Embedder):
    """Cut where neighbouring sentences are least alike: below the document's lower quartile."""
    cuts: dict[str, list[str]] = {}
    for document in documents:
        parts = sentences(document)
        vectors = await embedder.embed(parts, Purpose.DOCUMENT)
        similar = [cosine(a, b) for a, b in zip(vectors, vectors[1:], strict=False)]
        limit = statistics.quantiles(similar, n=4)[0] if len(similar) >= 4 else -1.0
        pieces, current = [], [parts[0]]
        for sentence, similarity in zip(parts[1:], similar, strict=True):
            too_long = len(" ".join([*current, sentence])) > MAX_CHARACTERS
            if similarity < limit or too_long:
                pieces.append(" ".join(current))
                current = []
            current.append(sentence)
        cuts[document.document_id] = [*pieces, " ".join(current)]

    def split_semantically(document: SourceDocument) -> list[Chunk]:
        texts = [re.sub(r"^#+\s*", "", text) for text in cuts[document.document_id]]
        return to_chunks(document, [("", text) for text in texts])

    return split_semantically


async def main() -> None:
    settings = get_settings()
    embedder = create_embedders(settings)[0]
    source = FolderSource(settings.knowledge_folder)
    documents = (await source.load()).documents
    golden = load_golden()
    splitters = {
        "structure-aware (headings, then sentences)": split,
        "semantic (cut where meaning changes)": await semantic_splitter(documents, embedder),
    }
    with tempfile.TemporaryDirectory() as folder:
        for name, splitter in splitters.items():
            database = Database(
                f"sqlite+aiosqlite:///{folder}/{len(name)}.db",
                f"sqlite+aiosqlite:///{folder}/{len(name)}-retro.db",
            )
            await database.create_tables()
            base = KnowledgeBase(
                KnowledgeStore(database.sessions), [source], [embedder], splitter=splitter
            )
            await base.sync()
            count = sum(len(splitter(document)) for document in documents)
            line = f"{name}: {count} passages"
            for k in (1, 3, 5):
                result = await check_retrieval(base, golden, k)
                line += f", recall@{k} {result.recall_at_k:.2f}"
            print(f"{line}, leaks {len(result.leaks)} ({embedder.model})")
            await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
