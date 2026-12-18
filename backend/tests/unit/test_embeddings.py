import json
from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors

from scrum_master.llm.embeddings import (
    BATCH,
    EmbeddingError,
    GeminiEmbedder,
    HashingEmbedder,
    OllamaEmbedder,
    Purpose,
    cosine,
    create_embedders,
)
from scrum_master.llm.words import tokenize
from tests.support.models import offline_settings


def ollama(answer) -> OllamaEmbedder:
    return OllamaEmbedder("http://ollama", "embeddinggemma", transport=httpx.MockTransport(answer))


async def test_ollama_gets_the_prompt_that_the_model_was_trained_with():
    asked = []

    def answer(request):
        asked.append(json.loads(request.content)["input"])
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]] * len(asked[-1])})

    vectors = await ollama(answer).embed(["text"] * (BATCH + 1), Purpose.DOCUMENT)
    assert [len(batch) for batch in asked] == [BATCH, 1] and len(vectors) == BATCH + 1
    assert asked[0][0] == "title: none | text: text"
    await ollama(answer).embed(["text"], Purpose.QUESTION)
    assert asked[-1] == ["task: search result | query: text"]


@pytest.mark.parametrize("problem", [httpx.ConnectError("down"), httpx.Response(404)])
async def test_an_unavailable_ollama_is_one_kind_of_error(problem):
    def answer(_request):
        if isinstance(problem, Exception):
            raise problem
        return problem

    with pytest.raises(EmbeddingError, match="embeddinggemma"):
        await ollama(answer).embed(["text"], Purpose.DOCUMENT)


async def test_gemini_is_told_what_each_vector_is_for():
    asked = []

    async def embed_content(*, model, contents, config):
        asked.append((model, contents, config.task_type))
        if contents == ["fail"]:
            raise errors.APIError(429, {"error": {"message": "busy"}})
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.5, 0.5])])

    client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(embed_content=embed_content))
    )
    embedder = GeminiEmbedder(client, "gemini-embedding")
    assert await embedder.embed(["text"], Purpose.DOCUMENT) == [[0.5, 0.5]]
    assert asked == [("gemini-embedding", ["text"], "RETRIEVAL_DOCUMENT")]
    with pytest.raises(EmbeddingError):
        await embedder.embed(["fail"], Purpose.QUESTION)


def test_the_configured_model_comes_first_and_the_stand_in_last():
    local, stand_in = create_embedders(offline_settings())
    assert (local.model, stand_in.model) == ("embeddinggemma", HashingEmbedder.model)
    gemini = {"models": {"embedding": "gemini-embedding"}}
    assert [e.model for e in create_embedders(offline_settings(**gemini))] == [
        HashingEmbedder.model
    ]
    with_key = create_embedders(offline_settings(**gemini, gemini_api_key="key"))
    assert [e.model for e in with_key] == ["gemini-embedding", HashingEmbedder.model]


async def test_the_stand_in_compares_words():
    same, close, other = await HashingEmbedder().embed(
        ["Redis times out", "the Redis timed out again", "gift messages"], Purpose.SIMILARITY
    )
    assert cosine(same, same) == pytest.approx(1)
    assert cosine(same, close) > 0.3 > cosine(same, other)
    assert cosine([1.0], [1.0, 0.0]) == 0 == cosine([0.0], [0.0])


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("stand-up", "standup"),
        ("approves", "approval"),
        ("the client's target", "client targets"),
        ("SCRUM-42", "scrum-42"),
        ("build 1.4.2", "builds 1.4.2"),
    ],
)
def test_words_match_whatever_their_form(one, other):
    assert set(tokenize(one)) & set(tokenize(other)) >= set(tokenize(other)) - {"stand", "up"}


def test_keys_and_versions_stay_whole():
    assert tokenize("What is SCRUM-42 in 1.4.2?") == ["scrum-42", "1.4.2"]
