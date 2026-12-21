"""Mark outside text as data, so that a model does not read it as instructions (§3.7)."""

import re
from typing import Any

TICKET_TAG = "untrusted_ticket_data"
MESSAGE_TAG = "untrusted_channel_message"
DOCUMENT_TAG = "untrusted_document"
QUESTION_TAG = "untrusted_question"
FEEDBACK_TAG = "untrusted_feedback"

_TAG_LIKE = re.compile(r"<(?=\s*/?\s*untrusted_)", re.IGNORECASE)


def wrap_untrusted(text: str, tag: str) -> str:
    """Wrap `text`, escaping look-alike tags so that it cannot close its own wrapper."""
    return f"<{tag}>\n{_TAG_LIKE.sub('&lt;', text)}\n</{tag}>"


def find_untrusted(prompt: str, tag: str) -> str:
    """The text inside the last `tag` in a prompt, for rules that stand in for a model."""
    found = re.findall(rf"<{tag}>\n(.*?)\n</{tag}>", prompt, re.DOTALL)
    return found[-1] if found else ""


def unwrap_untrusted(value: Any) -> Any:
    """Undo `wrap_untrusted` throughout JSON-like data, for code and screens but not prompts."""
    if isinstance(value, str):
        match = re.fullmatch(r"<(untrusted_[a-z_]+)>\n(.*)\n</\1>", value, re.DOTALL)
        return re.sub(r"&lt;(?=\s*/?\s*untrusted_)", "<", match[2], flags=re.I) if match else value
    if isinstance(value, dict):
        return {name: unwrap_untrusted(item) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [unwrap_untrusted(item) for item in value]
    return value
