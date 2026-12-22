"""Get the local models that the settings name ready in Ollama.

    python -m scrum_master.llm.local_models          # pull the ones Ollama does not have
    python -m scrum_master.llm.local_models --warm   # and load each one, before a demo

Loading a model takes from seconds to a minute, so a demo's first answer would otherwise wait.
Ollama unloads a model after five idle minutes unless `OLLAMA_KEEP_ALIVE` says otherwise.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable

import httpx

from scrum_master.config.settings import Settings, get_settings
from scrum_master.llm.providers import runs_in_ollama

KEEP_ALIVE = "1h"
Report = Callable[[str], None]


def local_models(settings: Settings) -> list[str]:
    """Every model the settings name that runs in Ollama, once each, in their order."""
    named = settings.models.model_dump().values()
    return list(dict.fromkeys(model for model in named if runs_in_ollama(model)))


def _full_name(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


async def prepare(
    client: httpx.AsyncClient, settings: Settings, *, warm: bool = False, report: Report = print
) -> list[str]:
    """Pull what is missing, and load everything if `warm`. Returns the models pulled."""
    tags = await client.get("/api/tags")
    tags.raise_for_status()
    present = {_full_name(item["name"]) for item in tags.json().get("models", [])}
    wanted = local_models(settings)
    missing = [model for model in wanted if _full_name(model) not in present]
    for model in missing:
        await _pull(client, model, report)
    for model in wanted if warm else ():
        report(f"Loading {model}")
        if model == settings.models.embedding:
            body = {"model": model, "input": "warm up", "keep_alive": KEEP_ALIVE}
            loaded = await client.post("/api/embed", json=body)
        else:
            loaded = await client.post(
                "/api/generate", json={"model": model, "keep_alive": KEEP_ALIVE}
            )
        loaded.raise_for_status()
    report(f"Ready: {', '.join(wanted)}")
    return missing


async def _pull(client: httpx.AsyncClient, model: str, report: Report) -> None:
    report(f"Pulling {model}")
    seen = None
    async with client.stream("POST", "/api/pull", json={"model": model}) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            progress = json.loads(line) if line.strip() else {}
            if "error" in progress:
                raise httpx.HTTPError(f"Ollama could not pull {model}: {progress['error']}")
            status = progress.get("status")
            # Downloads report progress many times a second. Show each stage once.
            if status and status != seen and not status.startswith("pulling "):
                report(f"  {status}")
                seen = status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--warm", action="store_true", help="load each model after pulling")
    args = parser.parse_args(argv)
    settings = get_settings()

    async def run() -> None:
        # A pull can download gigabytes, so only connecting has a time limit.
        timeout = httpx.Timeout(30, read=None)
        async with httpx.AsyncClient(base_url=settings.ollama_url, timeout=timeout) as client:
            await prepare(client, settings, warm=args.warm)

    try:
        asyncio.run(run())
    except httpx.HTTPError as error:
        print(f"Ollama at {settings.ollama_url} did not answer: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
