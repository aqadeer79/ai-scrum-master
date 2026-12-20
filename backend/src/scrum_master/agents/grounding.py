"""Check that what a model extracted is really in the message.

A model can invent a build number that looks right. Policy would accept it as evidence, so a
value that the person did not write is dropped here.
"""

import re

_COMMON = frozenset("with from that this when have will done work ticke story updat".split())


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def is_quoted(value: str, text: str) -> bool:
    """For links, versions, and names: the value must appear as written."""
    wanted = re.escape(_normal(value).rstrip("."))
    # Not part of something longer, such as "1.4" in "1.4.2".
    pattern = rf"(?<!\w)(?<!\w[.-]){wanted}(?!\w|[.-]\w)"
    return bool(wanted) and re.search(pattern, _normal(text)) is not None


def mentions(summary: str, text: str) -> bool:
    """Whether the text could be about a ticket with this summary: they share a telling word."""
    return not _stems(summary).isdisjoint(_stems(text))


def _stems(text: str) -> set[str]:
    """Words of four letters or more, and abbreviations, cut short so that "searches" matches
    "search"."""
    words = re.findall(r"[A-Z]{2,}\b|\w{4,}", text)
    return {word.casefold()[:5] for word in words} - _COMMON


def is_supported(value: str, text: str) -> bool:
    """For notes, which a model may shorten: most of the words must come from the message."""
    words = re.findall(r"\w+", value.casefold())
    said = set(re.findall(r"\w+", text.casefold()))
    return bool(words) and sum(word in said for word in words) >= 0.7 * len(words)
