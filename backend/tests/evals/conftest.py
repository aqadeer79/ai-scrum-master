import os

import httpx
import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--run-live-evals",
        action="store_true",
        help="also run the evaluations that need local models in Ollama",
    )


def pytest_configure(config):
    config.addinivalue_line("markers", "live: needs models, so only runs with --run-live-evals")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-live-evals"):
        return
    skip = pytest.mark.skip(reason="needs models: add --run-live-evals")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def ollama():
    """The URL of a running Ollama: `OLLAMA_URL`, as for the app."""
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434")
    try:
        httpx.get(f"{url}/api/version", timeout=2).raise_for_status()
    except httpx.HTTPError:
        pytest.fail("start Ollama first: ollama serve")
    return url
