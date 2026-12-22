"""Turn text into vectors, with EmbeddingGemma in Ollama, the Gemini API, or a word count.

Vectors from different models cannot be compared, so whatever stores them also stores `model`.
"""

import math
from collections.abc import Sequence
from enum import StrEnum
from hashlib import sha256
from typing import Protocol

import httpx
from google.genai import Client, errors, types

from scrum_master.config.settings import Settings
from scrum_master.llm.providers import runs_in_ollama
from scrum_master.llm.words import tokenize

BATCH = 64
OFFLINE_EMBEDDING = "offline-hashing"


class EmbeddingError(Exception):
    """The embedding model cannot be used right now."""


class Purpose(StrEnum):
    """What a vector is for. Embedding models are trained with a different prompt for each."""

    DOCUMENT = "document"
    QUESTION = "question"
    SIMILARITY = "similarity"  # To compare two questions.


class Embedder(Protocol):
    model: str
    # A passage less similar to the question than this is about something else.
    min_relevance: float

    async def embed(self, texts: Sequence[str], purpose: Purpose) -> list[list[float]]: ...


class OllamaEmbedder:
    # Measured with EmbeddingGemma on the golden questions (tests/golden/kb.jsonl).
    min_relevance = 0.3
    _GEMMA_PROMPTS = {
        Purpose.DOCUMENT: "title: none | text: ",
        Purpose.QUESTION: "task: search result | query: ",
        Purpose.SIMILARITY: "task: sentence similarity | query: ",
    }

    def __init__(
        self, url: str, model: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.model = model
        self._url = url
        self._transport = transport

    async def embed(self, texts: Sequence[str], purpose: Purpose) -> list[list[float]]:
        prefix = self._GEMMA_PROMPTS[purpose] if self.model.startswith("embeddinggemma") else ""
        vectors: list[list[float]] = []
        # The model may have to load first.
        async with httpx.AsyncClient(
            base_url=self._url, timeout=120, transport=self._transport
        ) as client:
            for start in range(0, len(texts), BATCH):
                batch = [prefix + text for text in texts[start : start + BATCH]]
                try:
                    response = await client.post(
                        "/api/embed", json={"model": self.model, "input": batch}
                    )
                    response.raise_for_status()
                except httpx.HTTPError as error:
                    raise EmbeddingError(f"{self.model}: {type(error).__name__}") from error
                vectors += response.json()["embeddings"]
        return vectors


class GeminiEmbedder:
    # Not measured yet. A new collection must pass the quality gate before it is used.
    min_relevance = 0.55
    _TASKS = {
        Purpose.DOCUMENT: "RETRIEVAL_DOCUMENT",
        Purpose.QUESTION: "RETRIEVAL_QUERY",
        Purpose.SIMILARITY: "SEMANTIC_SIMILARITY",
    }

    def __init__(self, client: Client, model: str) -> None:
        self.model = model
        self._client = client

    async def embed(self, texts: Sequence[str], purpose: Purpose) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            try:
                response = await self._client.aio.models.embed_content(
                    model=self.model,
                    contents=list(texts[start : start + BATCH]),
                    config=types.EmbedContentConfig(task_type=self._TASKS[purpose]),
                )
            except (errors.APIError, httpx.HTTPError) as error:
                raise EmbeddingError(f"{self.model}: {type(error).__name__}") from error
            vectors += [item.values for item in response.embeddings]
        return vectors


class HashingEmbedder:
    """Offline stand-in that compares words, not meaning."""

    model = OFFLINE_EMBEDDING
    min_relevance = 0.15

    async def embed(self, texts: Sequence[str], purpose: Purpose) -> list[list[float]]:
        return [self._count(text) for text in texts]

    def _count(self, text: str) -> list[float]:
        vector = [0.0] * 256
        for word in tokenize(text):
            vector[int.from_bytes(sha256(word.encode()).digest()[:4]) % len(vector)] += 1
        return vector


def create_embedders(settings: Settings) -> list[Embedder]:
    """The configured model first, then the offline stand-in."""
    model, embedders = settings.models.embedding, []
    if runs_in_ollama(model):
        embedders.append(OllamaEmbedder(settings.ollama_url, model))
    elif settings.gemini_api_key:
        client = Client(vertexai=False, api_key=settings.gemini_api_key.get_secret_value())
        embedders.append(GeminiEmbedder(client, model))
    return [*embedders, HashingEmbedder()]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        return 0.0
    lengths = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / lengths if lengths else 0.0
