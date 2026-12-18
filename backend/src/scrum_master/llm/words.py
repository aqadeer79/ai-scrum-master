"""Split text into words that can be compared, for word search and the offline embedder."""

import re

# Keeps "scrum-42" and "1.4.2" whole.
_WORD = re.compile(r"[a-z][a-z0-9]*-\d+|\d[\d.-]*\d|\w+(?:-\w+)*")
_POSSESSIVE = re.compile(r"['’]s\b")
_STOP_WORDS = frozenset(
    "a about after all an and any are as at be been before by can could did do does for from "
    "had has have how i if in is it its me my of on or our should so that the their them then "
    "there they this to up us was we were what when where which who why will with would you "
    "your".split()
)
_ENDINGS = ("ing", "ment", "ed", "es", "al", "s", "e")


def tokenize(text: str) -> list[str]:
    """Meaningful words, with endings removed so that "approves" matches "approval"."""
    tokens = []
    for word in _WORD.findall(_POSSESSIVE.sub("", text.casefold())):
        parts = word.split("-")
        if len(parts) > 1 and not any(char.isdigit() for char in word):
            tokens += [_stem(part) for part in parts if part not in _STOP_WORDS]
            word = "".join(parts)  # So that "stand-up" also matches "standup".
        if word not in _STOP_WORDS:
            tokens.append(_stem(word))
    return tokens


def _stem(word: str) -> str:
    if any(char.isdigit() for char in word):
        return word
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word.removesuffix(ending)
    return word
