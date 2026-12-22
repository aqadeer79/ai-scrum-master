"""Getting the local models ready before a demo, against a fake Ollama."""

import json

import httpx
import pytest

from scrum_master.config.settings import ModelSettings, Settings
from scrum_master.llm.local_models import local_models, prepare

SETTINGS = Settings(
    models=ModelSettings(
        guard="shieldgemma:2b",
        local="gemma4:12b",
        vision="gemma4:12b",
        embedding="embeddinggemma",
        fast="gemini-3.8-flash",
        frontier="gemini-4-carbon",
    )
)


class FakeOllama:
    def __init__(self, present: list[str], pull_error: str | None = None) -> None:
        self.present = present
        self.pull_error = pull_error
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.url.path, body))
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n} for n in self.present]})
        if request.url.path == "/api/pull":
            if self.pull_error:
                return httpx.Response(200, text=json.dumps({"error": self.pull_error}) + "\n")
            stages = ["pulling manifest", "pulling 3f1c", "pulling 3f1c", "verifying", "success"]
            lines = [json.dumps({"status": stage}) for stage in stages]
            return httpx.Response(200, text="\n".join(lines) + "\n")
        return httpx.Response(200, json={"done": True})


def client(ollama: FakeOllama) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(ollama), base_url="http://ollama")


def test_only_the_models_that_run_in_ollama_are_named_and_each_once():
    assert local_models(SETTINGS) == ["shieldgemma:2b", "gemma4:12b", "embeddinggemma"]


async def test_only_missing_models_are_pulled():
    ollama, said = FakeOllama(["shieldgemma:2b", "embeddinggemma:latest"]), []
    async with client(ollama) as http:
        pulled = await prepare(http, SETTINGS, report=said.append)
    assert pulled == ["gemma4:12b"]
    assert [path for path, _ in ollama.calls] == ["/api/tags", "/api/pull"]
    # Each stage once, and not the many progress lines of a download.
    assert said == [
        "Pulling gemma4:12b",
        "  verifying",
        "  success",
        f"Ready: {', '.join(local_models(SETTINGS))}",
    ]


async def test_warming_loads_each_model_the_way_it_is_used():
    ollama = FakeOllama(["shieldgemma:2b", "gemma4:12b", "embeddinggemma:latest"])
    async with client(ollama) as http:
        assert await prepare(http, SETTINGS, warm=True, report=lambda _: None) == []
    loads = ollama.calls[1:]
    assert [path for path, _ in loads] == ["/api/generate", "/api/generate", "/api/embed"]
    assert [body["model"] for _, body in loads] == local_models(SETTINGS)
    assert all(body["keep_alive"] == "1h" for _, body in loads)


async def test_a_failed_pull_is_reported():
    ollama = FakeOllama([], pull_error="pull model manifest: file does not exist")
    async with client(ollama) as http:
        with pytest.raises(httpx.HTTPError, match="could not pull shieldgemma:2b"):
            await prepare(http, SETTINGS, report=lambda _: None)
