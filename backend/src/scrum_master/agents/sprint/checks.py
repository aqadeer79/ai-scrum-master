"""Code checks every sentence that a model writes for a sprint report (R18).

A sentence must not forecast, rank or judge people, or compare people. Every number and ticket
key in it must come from a fact that it cites as [fact_id]. Text that fails is never shown.
"""

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from scrum_master.contracts import MetricFact

MAX_SECTION_CHARACTERS = 600
MAX_SUMMARY_CHARACTERS = 700
MAX_RISK_CHARACTERS = 300
MAX_RISKS = 5

_MARKER = re.compile(r"\[([a-z]\d+)\]")
_MARKER_LIST = re.compile(r"\[([a-z]\d+(?:\s*[,;]\s*[a-z]\d+)+)\]")  # [c1, c6]
_MARKERS_AFTER_END = re.compile(r"([.!?])((?:\s*\[[a-z]\d+\])+)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_ISSUE_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?")
# "One" is left out, because it is also a pronoun ("no one", "the first one").
_NUMBER_WORDS = {
    word: str(value)
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
    if word != "one"
}
_NUMBER_WORD = re.compile(rf"\b({'|'.join(_NUMBER_WORDS)})\b", re.IGNORECASE)

FORECAST = re.compile(
    r"\b(?:will|won'?t|going to|forecast\w*|predict\w*|projected|projection\w*|expect\w*|"
    r"likely|unlikely|probabl\w*|on track|off track|anticipat\w*|is set to|are set to|"
    r"should (?:finish|complete|deliver|be done|land|close)|by the end of (?:the|this) sprint|"
    r"next sprint|remaining days? (?:allow|leave)|enough time|at this (?:pace|rate))\b",
    re.IGNORECASE,
)
JUDGEMENT = re.compile(
    r"\b(?:rank\w*|best|worst|top|bottom|outperform\w*|underperform\w*|perform\w*|"
    r"productiv\w*|efficien\w*|effective\w*|lazy|slack\w*|star|hero\w*|blam\w*|fault\w*|"
    r"weak\w*|strong\w*|excellent|poor\w*|impressive\w*|disappoint\w*|struggl\w*|"
    r"great job|well done|good job|failed|failing|failure|score\w*)\b",
    re.IGNORECASE,
)
# Unfinished work in a running sprint may still be done, so calling it spillover forecasts.
SPILLOVER = re.compile(
    r"\b(?:spill\w*|carr(?:y|ies|ied|ying) over|roll(?:s|ed|ing)? over)\b", re.IGNORECASE
)
# Claims that need no number, so a cited fact must make them too: (what the text says, what
# a fact must say).
CLAIMS = (
    (
        re.compile(
            r"\b(?:unavailable|unknown|unestimated|(?:without|no|missing) story points)\b", re.I
        ),
        re.compile(r"\b(?:unavailable|without story points|no story points)\b", re.I),
    ),
    (re.compile(r"\bblock\w*", re.I), re.compile(r"\bblock", re.I)),
    (re.compile(r"\breopen\w*", re.I), re.compile(r"\breopen", re.I)),
    (re.compile(r"\bnot (?:been )?started\b", re.I), re.compile(r"\bnot started\b", re.I)),
    (SPILLOVER, re.compile(r"\bspill", re.I)),
)
# Words that compare people. Allowed in a sentence only if it names nobody.
COMPARISON = re.compile(
    r"\b(?:more|less|fewer|most|least|higher|highest|lower|lowest|heav\w*|light\w*|bigger|"
    r"biggest|smaller|smallest|larger|largest|than|twice|double|half|majority|bulk|only|just|"
    r"imbalanc\w*|uneven\w*|overload\w*|underload\w*|faster|fastest|slower|slowest|quick\w*|"
    r"behind|ahead|compared|whereas|while|versus|vs)\b",
    re.IGNORECASE,
)


@dataclass
class CheckedText:
    """The text without its citation markers, the facts it cites, and what is wrong with it."""

    text: str
    fact_ids: tuple[str, ...] = ()
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems


def check_text(
    text: str,
    facts: Mapping[str, MetricFact],
    *,
    names: Collection[str],
    sprint_names: Collection[str] = (),
    max_characters: int = MAX_SECTION_CHARACTERS,
    must_cite: bool = False,
    running: bool = False,
    label: str = "The text",
) -> CheckedText:
    """Check `text`, citing only `facts`. `names` are the team's names, which must not be
    compared or judged. In a `running` sprint, nothing has spilled over yet."""
    text = _MARKER_LIST.sub(
        lambda m: " ".join(f"[{fact_id}]" for fact_id in re.split(r"\s*[,;]\s*", m[1])),
        " ".join(text.split()),
    )
    text = _MARKERS_AFTER_END.sub(lambda m: f"{m[2]}{m[1]}", text)
    problems: list[str] = []
    cited: dict[str, None] = {}
    for sentence in filter(None, _SENTENCE_END.split(text)):
        problems += _check_sentence(sentence, facts, cited, names, sprint_names, running)
    plain = _unmarked(text)
    if not plain:
        problems.append(f"{label} is empty.")
    if len(plain) > max_characters:
        problems.append(f"{label} is longer than {max_characters} characters.")
    if must_cite and not cited:
        problems.append(f"{label} cites no fact.")
    return CheckedText(text=plain, fact_ids=tuple(cited), problems=problems)


def _check_sentence(
    sentence: str,
    facts: Mapping[str, MetricFact],
    cited: dict[str, None],
    names: Collection[str],
    sprint_names: Collection[str],
    running: bool,
) -> list[str]:
    problems = []
    quoted = _short(_unmarked(sentence))
    markers = _MARKER.findall(sentence)
    unknown = [marker for marker in markers if marker not in facts]
    if unknown:
        problems.append(f'"{quoted}" cites {", ".join(unknown)}, which {_is(unknown)} not a fact.')
    sources = [facts[marker] for marker in markers if marker in facts]
    cited.update(dict.fromkeys(fact.fact_id for fact in sources))
    body = _MARKER.sub("", sentence)

    if match := FORECAST.search(body):
        problems.append(f'"{quoted}" forecasts ("{match[0]}"). Describe only what has happened.')
    elif running and (match := SPILLOVER.search(body)):
        problems.append(
            f'"{quoted}" calls unfinished work spillover ("{match[0]}"), but the sprint is still '
            'running. Call it "not done yet".'
        )
    if match := JUDGEMENT.search(body):
        problems.append(f'"{quoted}" judges ("{match[0]}"). Describe the work, not people.')
    named = [name for name in names if re.search(rf"\b{re.escape(name)}\b", body, re.I)]
    if named and (match := COMPARISON.search(body)):
        problems.append(
            f'"{quoted}" compares people ("{match[0]}"). State each person\'s figures without '
            "comparing them."
        )

    source_text = " ".join(fact.text for fact in sources)
    for claim, backing in CLAIMS:
        if (match := claim.search(body)) and not backing.search(source_text):
            problems.append(
                f'"{quoted}" says "{match[0]}", but no fact it cites says so. Cite the fact, or '
                "leave the claim out."
            )
            break
    keys = set(_ISSUE_KEY.findall(body))
    missing_keys = sorted(keys - set(_ISSUE_KEY.findall(source_text)))
    if missing_keys:
        problems.append(
            f'"{quoted}" names {", ".join(missing_keys)} without citing a fact that names '
            f"{'it' if len(missing_keys) == 1 else 'them'}."
        )
    numbers = _numbers(body, sprint_names)
    allowed = _numbers(source_text, sprint_names)
    missing = [number for number in numbers if number not in allowed]
    if missing:
        where = "a cited fact" if sources else "any fact it cites (it cites none)"
        problems.append(
            f'"{quoted}" uses {", ".join(missing)}, which {_is(missing)} not in {where}.'
        )
    return problems


def _numbers(text: str, sprint_names: Collection[str]) -> list[str]:
    """Numbers in the text, apart from those in ticket keys, dates, and sprint names."""
    text = _ISSUE_KEY.sub(" ", text)
    dates = _DATE.findall(text)
    text = _DATE.sub(" ", text)
    for name in sprint_names:
        text = re.sub(rf"\b{re.escape(name)}\b", " ", text, flags=re.I)
    text = _NUMBER_WORD.sub(lambda m: _NUMBER_WORDS[m[0].casefold()], text)
    found = [_normal(number) for number in _NUMBER.findall(text)]
    return list(dict.fromkeys([*dates, *found]))


def _normal(number: str) -> str:
    number = number.replace(",", "")
    return str(int(float(number))) if float(number).is_integer() else number


def _unmarked(text: str) -> str:
    """The text without citation markers or the spaces they leave."""
    text = " ".join(_MARKER.sub("", text).split())
    return re.sub(r"\s+([.,;:!?])", r"\1", text)


def _short(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _is(items) -> str:
    return "is" if len(items) == 1 else "are"
