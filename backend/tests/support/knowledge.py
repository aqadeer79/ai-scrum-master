"""Knowledge-base parts for tests."""

from scrum_master.contracts import DocType, RejectedSource, Role
from scrum_master.llm.embeddings import EmbeddingError, HashingEmbedder
from scrum_master.rag.documents import EVERYONE, Loaded, SourceDocument, SourceError


def document(document_id: str, text: str, audience: tuple[Role, ...] = EVERYONE) -> SourceDocument:
    return SourceDocument(
        document_id=document_id,
        doc_type=DocType.PROCESS,
        title=document_id.title(),
        text=text,
        audience=audience,
    )


class ListSource:
    """A source whose documents a test can change. `broken` makes it unavailable."""

    name = "list"

    def __init__(self, *documents: SourceDocument) -> None:
        self.documents = list(documents)
        self.rejected: list[RejectedSource] = []
        self.broken = False

    async def load(self) -> Loaded:
        if self.broken:
            raise SourceError("unplugged")
        return Loaded(list(self.documents), list(self.rejected))


class CountingEmbedder(HashingEmbedder):
    """Remembers what it embedded. `broken` makes it unavailable."""

    def __init__(self, model: str = HashingEmbedder.model) -> None:
        self.model = model
        self.texts: list[str] = []
        self.broken = False

    async def embed(self, texts, purpose):
        if self.broken:
            raise EmbeddingError(f"{self.model}: unplugged")
        self.texts += texts
        return await super().embed(texts, purpose)
