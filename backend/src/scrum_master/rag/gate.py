"""The quality a new collection must reach before people's questions go to it (§9).

Scores come from `evals/ragas_report.py`. This module only decides, so a check that could not run
counts as failed.
"""

import math
from collections.abc import Mapping

from pydantic import AwareDatetime, Field

from scrum_master.contracts import Contract, NonEmptyStr, utc_now

MINIMUM_SCORES = {
    "recall_at_3": 0.85,
    "faithfulness": 0.85,
    "answer_relevancy": 0.80,
    "context_recall": 0.80,
}


class GateReport(Contract):
    collection: NonEmptyStr
    content_hash: NonEmptyStr  # What was checked. Anything indexed later was not.
    scores: dict[str, float]
    problems: tuple[NonEmptyStr, ...] = ()
    checked_at: AwareDatetime = Field(default_factory=utc_now)

    @property
    def passed(self) -> bool:
        return not self.problems


def assess(
    collection: str, content_hash: str, scores: Mapping[str, float], leaks: int = 0
) -> GateReport:
    """`leaks` counts restricted passages that reached someone who may not read them."""
    measured = {name: value for name, value in scores.items() if not math.isnan(value)}
    problems = []
    for name, minimum in MINIMUM_SCORES.items():
        if name not in measured:
            problems.append(f"{name} was not measured")
        elif measured[name] < minimum:
            problems.append(f"{name} is {measured[name]:.2f}, below {minimum:.2f}")
    if leaks:
        problems.append(f"{leaks} restricted passages were visible to the wrong role")
    return GateReport(
        collection=collection, content_hash=content_hash, scores=measured, problems=problems
    )
