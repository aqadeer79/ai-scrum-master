"""Remove credentials and personal data before anything reaches a log or audit payload."""

import logging
import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[REDACTED]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"

_CREDENTIAL_NAMES = (
    r"password|passwd|pwd|secret|api[_-]?key|access[_-]?key|private[_-]?key|signing[_-]?key"
    r"|client[_-]?secret|(?:access|refresh|actor|auth|api|bearer|id|session)[_-]?token"
    r"|authorization|credentials?|cookie"
)
# Matches names such as `password`, `GEMINI_API_KEY`, or `token`, but not `idempotency_key`,
# `issue_key`, or `input_tokens`, which an operator needs in order to read the audit trail.
_SECRET_NAME = re.compile(rf"(?:^|[_\-.])(?:{_CREDENTIAL_NAMES})$|^token$", re.IGNORECASE)

PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
# Recognisable tokens: Google, GitHub, Atlassian, AWS, OpenAI-style, Slack, and JWT.
KNOWN_TOKEN = re.compile(
    r"\b(?:AIza[\w-]{30,}|AQ\.[\w-]{20,}|ya29\.[\w-]+|GOCSPX-[\w-]+"
    r"|gh[pousr]_\w{20,}|github_pat_\w{20,}|ATATT[\w=-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|sk-[\w-]{16,}|xox[abprs]-[\w-]{10,}|eyJ[\w-]+\.[\w-]+\.[\w-]+)"
)


def is_secret_name(name: str) -> bool:
    """Whether a setting or field with this name holds a credential."""
    return _SECRET_NAME.search(name) is not None


_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (PRIVATE_KEY, REDACTED),
    # Headers: hide the whole value, whatever the scheme.
    (
        re.compile(
            r"(?i)(\b(?:proxy-)?authorization|\bx-api-key|\bx-goog-api-key|\b(?:set-)?cookie)"
            r"([\"']?\s*[:=]\s*)(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\r\n\"']+)"
        ),
        rf"\1\2{REDACTED}",
    ),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), rf"\1 {REDACTED}"),
    # Credentials inside a URL.
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^\s/@]+@", re.IGNORECASE), rf"\1{REDACTED}@"),
    # name=value and "name": "value".
    (
        re.compile(
            rf"(?i)((?:\b|_)(?:{_CREDENTIAL_NAMES}|token)[\"']?\s*[:=]\s*)"
            r"(?!\[REDACTED)(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;&\"']+)"
        ),
        rf"\1{REDACTED}",
    ),
    (KNOWN_TOKEN, REDACTED),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), REDACTED_EMAIL),
)


def redact_text(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any) -> Any:
    """Redact JSON-like data, hiding the whole value of any field named like a credential."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {
            redact_text(str(name)): (
                REDACTED if item is not None and is_secret_name(str(name)) else redact(item)
            )
            for name, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact(item) for item in value]
    return value


class RedactingFormatter(logging.Formatter):
    """Redacts the finished line, so arguments and tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))
