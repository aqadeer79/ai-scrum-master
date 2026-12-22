"""Traces, answer quality, and the operator's dashboard (KTD13, R30, R31).

Nothing here holds what a person wrote to a retrospective: traces keep no content at all, and
the quality records are about knowledge answers, which are never anonymous.
"""

from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from .base import Contract, NonEmptyStr, new_id, utc_now
from .operations import Rating
from .team import Role

Score = Annotated[float, Field(ge=0, le=1)]
# The §9 bar for faithfulness. An answer below it is flagged for the operator.
FAITHFULNESS_GATE = 0.85


class SpanRecord(Contract):
    """One step of a run, without content: names, models, token counts, and timings."""

    trace_id: NonEmptyStr
    span_id: NonEmptyStr
    parent_id: NonEmptyStr | None = None
    name: NonEmptyStr
    run_id: str = ""
    team_id: str = ""
    started_at: AwareDatetime
    duration_ms: Annotated[int, Field(ge=0)]
    error: bool = False
    # Only names, numbers, and flags from an allowlist (observability/tracing.py).
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)


class TraceSummary(Contract):
    """One run's trace. A message has two root spans: screening it, then handling it."""

    run_id: NonEmptyStr
    name: NonEmptyStr  # The first root span's.
    started_at: AwareDatetime
    duration_ms: int
    spans: int
    model_calls: int
    errors: int


class RatingRequest(Contract):
    rating: Rating
    comment: Annotated[str, Field(max_length=500)] = ""


class AnswerScore(Contract):
    """How much of a sampled knowledge answer its sources support. Code computes the score
    from the judge's verdict on each claim."""

    question_id: NonEmptyStr  # The message that asked; the answer's run has the same ID.
    team_id: NonEmptyStr
    score: Score
    claims: Annotated[int, Field(ge=0)]
    unsupported: tuple[str, ...] = ()
    model: NonEmptyStr
    judged_at: AwareDatetime = Field(default_factory=utc_now)


class FlagReason(StrEnum):
    RATED_DOWN = "rated_down"
    LOW_FAITHFULNESS = "low_faithfulness"


class FlaggedAnswer(Contract):
    answer_id: NonEmptyStr
    question_id: NonEmptyStr
    question: NonEmptyStr
    answer: NonEmptyStr
    asked_by_role: Role
    reasons: tuple[FlagReason, ...]
    faithfulness: Score | None = None
    rated_down: Annotated[int, Field(ge=0)] = 0
    promoted: bool = False
    answered_at: AwareDatetime


class SampledAnswer(Contract):
    """A fresh knowledge answer and what it was written from. Held in memory, never stored."""

    question_id: NonEmptyStr
    team_id: NonEmptyStr
    answer: NonEmptyStr
    sources: NonEmptyStr


class PromoteRequest(Contract):
    """What the answer should have said, and text from the source that says it. With no
    passages, no document answers the question, and the right answer is the fallback."""

    answer: Annotated[str, Field(max_length=1000)] = ""
    passages: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=5
    )

    @model_validator(mode="after")
    def _answer_goes_with_passages(self) -> Self:
        if bool(self.answer.strip()) != bool(self.passages):
            raise ValueError("give both the answer and its passages, or neither")
        return self


class GoldenCase(Contract):
    """A failure that the operator turned into a knowledge question for `tests/golden/kb.jsonl`.
    It reaches CI once a person exports it and commits the file."""

    case_id: NonEmptyStr = Field(default_factory=new_id)
    answer_id: NonEmptyStr
    question: NonEmptyStr
    role: Role
    passages: tuple[NonEmptyStr, ...] = ()
    answer: str = ""  # Empty when the right answer is the fallback.
    promoted_by: NonEmptyStr
    promoted_at: AwareDatetime = Field(default_factory=utc_now)
    exported_at: AwareDatetime | None = None

    def for_golden_set(self) -> dict[str, Any]:
        """A line of kb.jsonl."""
        return {
            "id": f"promoted-{self.case_id[:8]}",
            "question": self.question,
            "role": self.role.value,
            "passages": list(self.passages),
            "answer": self.answer,
        }


class EvalRun(Contract):
    """The summary of `python -m evals.run --save`."""

    run_id: NonEmptyStr = Field(default_factory=new_id)
    mode: NonEmptyStr
    passed: bool
    finished_at: AwareDatetime
    summary: dict[str, JsonValue]


class TaskUsage(Contract):
    task: NonEmptyStr
    calls: int
    errors: int
    fallbacks: int
    cache_hits: int
    p50_ms: int
    p95_ms: int
    cost_usd: float


class Spend(Contract):
    """Model spend for one stand-up or one sprint."""

    key: NonEmptyStr
    label: NonEmptyStr
    started_on: date | None = None
    calls: int
    cost_usd: float


class OperationsReport(Contract):
    since: AwareDatetime
    model_calls: int
    cost_usd: float
    cache_hit_rate: Score | None = None
    tasks: list[TaskUsage]
    standups: list[Spend]
    sprints: list[Spend]
    traces: list[TraceSummary]


class GuardrailCount(Contract):
    rail: NonEmptyStr
    category: str
    blocks: int


class QualityReport(Contract):
    since: AwareDatetime
    evaluation: EvalRun | None = None
    knowledge_gate: dict[str, JsonValue] | None = None
    rated_up: int
    rated_down: int
    sampled: int
    faithfulness: Score | None = None
    faithfulness_gate: float = FAITHFULNESS_GATE
    guardrails: list[GuardrailCount]
    flagged: list[FlaggedAnswer]
