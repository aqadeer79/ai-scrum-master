"""Guardrail verdicts, model-call telemetry, and user feedback."""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, model_validator

from .base import Contract, NonEmptyStr, new_id, utc_now


class ModelTier(StrEnum):
    GUARD = "guard"
    LOCAL = "local"
    FAST = "fast"
    FRONTIER = "frontier"


class GuardrailStage(StrEnum):
    INPUT = "input"
    OUTPUT = "output"
    TOOL = "tool"
    LOOP = "loop"


class GuardrailAction(StrEnum):
    ALLOW = "allow"
    REDACT = "redact"
    BLOCK = "block"
    ESCALATE = "escalate"


class GuardrailVerdict(Contract):
    stage: GuardrailStage
    rail: NonEmptyStr
    action: GuardrailAction
    categories: tuple[NonEmptyStr, ...] = ()
    reason: str = ""

    @model_validator(mode="after")
    def _explains_itself(self) -> Self:
        if self.action is not GuardrailAction.ALLOW and not self.reason:
            raise ValueError("any verdict other than allow needs a reason")
        return self


class ModelCallRecord(Contract):
    """Content-free on purpose, so it is safe to keep for retrospective runs."""

    call_id: NonEmptyStr = Field(default_factory=new_id)
    run_id: NonEmptyStr
    task: NonEmptyStr
    tier: ModelTier
    model: NonEmptyStr
    input_tokens: Annotated[int, Field(ge=0)]
    output_tokens: Annotated[int, Field(ge=0)]
    latency_ms: Annotated[int, Field(ge=0)]
    cost_usd: Annotated[float, Field(ge=0)]
    cache_hit: bool = False
    fallback_from: NonEmptyStr | None = None
    error: NonEmptyStr | None = None
    called_at: AwareDatetime = Field(default_factory=utc_now)


class Rating(StrEnum):
    UP = "up"
    DOWN = "down"


class AnswerFeedback(Contract):
    feedback_id: NonEmptyStr = Field(default_factory=new_id)
    message_id: NonEmptyStr
    member_id: NonEmptyStr
    rating: Rating
    comment: str = ""
    created_at: AwareDatetime = Field(default_factory=utc_now)
