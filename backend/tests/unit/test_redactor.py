import io
import logging

import pytest

from scrum_master.observability.logs import configure_logging
from scrum_master.security.redaction import REDACTED, redact, redact_text

# Built from parts so that secret scanners do not flag this file.
SECRETS = {
    "google": "AIza" + "B" * 35,
    "github": "ghp_" + "c" * 36,
    "atlassian": "ATATT3x" + "d" * 40,
    "aws": "AKIA" + "E" * 16,
    "jwt": "eyJhbGciOi" + ".eyJzdWIiOi" + ".c2lnbmF0dXJl",
    "openai": "sk-" + "f" * 32,
}


@pytest.mark.parametrize("secret", SECRETS.values(), ids=SECRETS)
def test_known_tokens_are_removed(secret):
    assert redact_text(f"using {secret} now") == f"using {REDACTED} now"


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer hunter2hunter2",
        "Authorization: Basic hunter2hunter2",
        "Authorization: Custom hunter2 hunter2",
        "{'Authorization': 'Bearer hunter2hunter2'}",
        '{"x-api-key": "hunter2"}',
        "Cookie: session=hunter2; other=hunter2",
        "sent Bearer hunter2hunter2",
        "password=hunter2",
        "password='hunter2 hunter2'",
        "GEMINI_API_KEY=hunter2",
        '{"client_secret": "hunter2"}',
        "https://example.com/?access_token=hunter2&page=1",
        "postgresql+psycopg://scrum:hunter2@localhost/db",
        # Built from parts, so that the secret scan (tests/security) does not find a key here.
        "-----BEGIN " + "PRIVATE KEY-----\nhunter2\n-----END PRIVATE KEY-----",
        "-----BEGIN RSA " + "PRIVATE KEY-----\nhunter2 (truncated)",
    ],
)
def test_credentials_in_context_are_removed(text):
    assert "hunter2" not in redact_text(text)


def test_emails_are_removed():
    assert redact_text("ask ali.k+x@mail.example.com.") == "ask [REDACTED_EMAIL]."


def test_ordinary_text_is_kept():
    text = "SCRUM-101 build 1.4.2 uses 1200 tokens; the login token expired at 10:30"
    assert redact_text(text) == text


def test_nested_data():
    data = {
        "headers": {"Authorization": "anything", "Accept": "json"},
        "actor_token": "x",
        "password": None,
        "people": [{"contact": "ali@example.com"}],
        "idempotency_key": "k-1",
        "issue_key": "SCRUM-1",
        "input_tokens": 12,
    }
    assert redact(data) == {
        "headers": {"Authorization": REDACTED, "Accept": "json"},
        "actor_token": REDACTED,
        "password": None,
        "people": [{"contact": "[REDACTED_EMAIL]"}],
        "idempotency_key": "k-1",
        "issue_key": "SCRUM-1",
        "input_tokens": 12,
    }


def test_log_arguments_and_tracebacks_are_redacted():
    root = logging.getLogger()
    previous, level = root.handlers[:], root.level
    root.handlers = []
    try:
        configure_logging()
        stream = io.StringIO()
        root.handlers[0].setStream(stream)
        try:
            raise RuntimeError("password=hunter2")
        except RuntimeError:
            logging.getLogger("x").exception("failed for %s", "ali@example.com")
    finally:
        root.handlers, root.level = previous, level
    assert "RuntimeError" in stream.getvalue()
    assert "hunter2" not in stream.getvalue()
    assert "ali@example.com" not in stream.getvalue()
