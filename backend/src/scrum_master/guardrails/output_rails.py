"""Check what an agent is about to say (§3.7)."""

import re
from collections.abc import Collection
from dataclasses import dataclass

from scrum_master.contracts import GuardrailAction, GuardrailStage, GuardrailVerdict
from scrum_master.security.redaction import redact_text

# Source references look like [definition-of-done#2].
_CITATION = re.compile(r"\[([a-z0-9][\w.#-]*)\]", re.IGNORECASE)
_RANKING = re.compile(
    r"\b(?:best|worst|top|bottom|strongest|weakest|fastest|slowest|star)[- ]"
    r"(?:perform\w*|contributor\w*|developer\w*|engineer\w*|member\w*)\b"
    r"|\b(?:under|out)-?perform\w*\b"
    r"|\b(?:rank(?:s|ed|ing)?|leaderboard)\b"
    r"|\b(?:more|less) (?:productive|efficient|capable) than\b"
    r"|\b(?:faster|slower|better|worse) than (?!Sprint\b)[A-Z]\w+",
)
_FORECAST = re.compile(
    r"\b(?:forecast\w*|predict\w*|projected to)\b"
    r"|\b(?:will|won't|is likely to|are likely to|is expected to|should) (?:probably |likely )?"
    r"(?:finish|complete|deliver|miss|slip|hit|reach)\b[^.\n]*\b(?:sprint|date|deadline|goal|by)\b"
    r"|\bon track to\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CheckedAnswer:
    text: str
    verdicts: tuple[GuardrailVerdict, ...]

    @property
    def blocked(self) -> GuardrailVerdict | None:
        return next((v for v in self.verdicts if v.action is GuardrailAction.BLOCK), None)


def check_answer(text: str) -> CheckedAnswer:
    """For everything the assistant says: remove secrets and personal data."""
    clean = redact_text(text)
    if clean == text:
        return CheckedAnswer(text, ())
    return CheckedAnswer(
        clean, (_verdict("redaction", GuardrailAction.REDACT, "Removed private data"),)
    )


def check_report(text: str) -> CheckedAnswer:
    """For sprint reports, which must not rank people or predict delivery (R18)."""
    answer = check_answer(text)
    verdicts = list(answer.verdicts)
    if _RANKING.search(text):
        verdicts.append(_verdict("ranking", GuardrailAction.BLOCK, "Compares or ranks people"))
    if _FORECAST.search(text):
        verdicts.append(_verdict("forecast", GuardrailAction.BLOCK, "Predicts delivery"))
    return CheckedAnswer(answer.text, tuple(verdicts))


def check_citations(text: str, sources: Collection[str]) -> CheckedAnswer:
    """For knowledge answers: every answer cites a source, and only sources it was given."""
    answer = check_answer(text)
    cited = set(find_citations(text))
    unknown = sorted(cited - set(sources))
    verdicts = list(answer.verdicts)
    if not cited:
        verdicts.append(_verdict("citations", GuardrailAction.BLOCK, "Cites no source"))
    elif unknown:
        verdicts.append(
            _verdict("citations", GuardrailAction.BLOCK, f"Unknown sources: {', '.join(unknown)}")
        )
    return CheckedAnswer(answer.text, tuple(verdicts))


def find_citations(text: str) -> list[str]:
    """The source IDs in square brackets, in order."""
    return _CITATION.findall(text)


def _verdict(rail: str, action: GuardrailAction, reason: str) -> GuardrailVerdict:
    return GuardrailVerdict(stage=GuardrailStage.OUTPUT, rail=rail, action=action, reason=reason)
