"""Only `jira_mcp.backends` may talk to Jira (§3.11)."""

import ast
from pathlib import Path

import scrum_master

ROOT = Path(scrum_master.__file__).parent
BACKENDS = ROOT / "jira_mcp" / "backends"
JIRA_URLS = ("/rest/api/", "/rest/agile/", "atlassian.net", "api.atlassian.com")
JIRA_LIBRARIES = {"jira", "atlassian"}


def violations(source: str, *, inside_server: bool) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            modules = [node.module or ""]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found += [url for url in JIRA_URLS if url in node.value]
        for module in modules:
            if module.split(".")[0] in JIRA_LIBRARIES:
                found.append(module)
            if module.startswith("scrum_master.jira_mcp.backends") and not inside_server:
                found.append(module)
            if inside_server and module.split(".")[0] in {"httpx", "requests", "aiohttp"}:
                found.append(module)
    return found


def test_no_jira_calls_outside_the_backends():
    bad = {
        str(path.relative_to(ROOT)): found
        for path in ROOT.rglob("*.py")
        if not path.is_relative_to(BACKENDS)
        and (
            found := violations(
                path.read_text(encoding="utf-8"),
                inside_server=path.is_relative_to(ROOT / "jira_mcp"),
            )
        )
    }
    assert bad == {}


def test_the_rule_catches_violations():
    for source in (
        "import jira",
        "from atlassian import Jira",
        "from scrum_master.jira_mcp.backends import create_backend",
        "client.get(f'https://x.atlassian.net/{path}')",
        "client.get('/rest/api/3/issue/SCRUM-1')",
    ):
        assert violations(source, inside_server=False), source
    assert violations("import httpx", inside_server=True)
