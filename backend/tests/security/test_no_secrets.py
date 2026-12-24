"""No credential is committed (T12). The scan reads every file that git tracks, with the same
patterns that the redactor uses to keep credentials out of logs and prompts."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scrum_master.security.redaction import KNOWN_TOKEN, PRIVATE_KEY, is_secret_name

REPO = Path(__file__).resolve().parents[3]

# Published placeholders, used on purpose to test redaction.
PLACEHOLDERS = {"AKIAIOSFODNN7EXAMPLE"}  # AWS's documented example access key ID.


def tracked_files() -> list[Path]:
    git = shutil.which("git")
    if git is None or not (REPO / ".git").exists():
        pytest.skip("needs a git checkout")
    names = subprocess.run(  # noqa: S603 (fixed arguments)
        [git, "ls-files", "-z"], cwd=REPO, capture_output=True, check=True
    ).stdout.split(b"\0")
    return [REPO / name.decode() for name in names if name]


def text_of(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except (FileNotFoundError, IsADirectoryError):
        return None  # Deleted, but not yet committed.
    if b"\0" in data[:8192]:
        return None  # Binary.
    return data.decode("utf-8", errors="replace")


def test_no_env_file_is_tracked():
    env_files = {path.name for path in tracked_files() if path.name.startswith(".env")}
    assert env_files <= {".env.example", ".env.jira.example"}


def test_no_tracked_file_holds_a_key_or_token():
    found = []
    for path in tracked_files():
        text = text_of(path)
        if text is None:
            continue
        for pattern in (PRIVATE_KEY, KNOWN_TOKEN):
            for match in pattern.finditer(text):
                if match.group() in PLACEHOLDERS:
                    continue
                line = text.count("\n", 0, match.start()) + 1
                found.append(f"{path.relative_to(REPO)}:{line}")
    assert found == []


@pytest.mark.parametrize("name", [".env.example", ".env.jira.example"])
def test_the_example_settings_hold_no_credentials(name):
    filled = []
    for line in (REPO / name).read_text().splitlines():
        setting = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*)", line)
        if setting and is_secret_name(setting[1]) and setting[2].strip():
            filled.append(setting[1])
    assert filled == []


def test_the_postman_environment_holds_no_secret_values():
    environment = json.loads((REPO / "postman" / "local.postman_environment.json").read_text())
    filled = [
        value["key"]
        for value in environment["values"]
        if value.get("type") == "secret" and value.get("value")
    ]
    assert filled == []


def test_the_scan_finds_a_key():
    """So that a scan that matches nothing cannot pass the tests above."""
    token = "ghp_" + "a" * 36
    key = "-----BEGIN " + "PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"
    assert KNOWN_TOKEN.search(f"token: {token}")
    assert PRIVATE_KEY.search(key)
    assert is_secret_name("ACTOR_TOKEN_SIGNING_KEY")
    assert not is_secret_name("JIRA_PROJECT_KEY")
