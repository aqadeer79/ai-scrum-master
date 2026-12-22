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


class ModelTask(StrEnum):
    """What a model is asked to do. Settings give each task a tier and limits."""

    SAFETY = "safety"
    TOPIC = "topic"
    ROUTING = "routing"
    STANDUP_EXTRACTION = "standup_extraction"
    MEETING_EXTRACTION = "meeting_extraction"
    CHAT = "chat"
    RETRO_THEMES = "retro_themes"
    RETRO_SUGGESTIONS = "retro_suggestions"
    KNOWLEDGE_ANSWER = "knowledge_answer"
    QUERY_EXPANSION = "query_expansion"
    SPRINT_ANALYSIS = "sprint_analysis"
    RISK_NARRATIVE = "risk_narrative"
    SCREENSHOT_CAPTION = "screenshot_caption"
    JUDGE = "judge"


class GuardrailStage(StrEnum):
    INPUT = "input"
    OUTPUT = "output"
    TOOL = "tool"
    LOOP = "loop"


class GuardrailAction(StrEnum):
    ALLOW = "allow"
    SKIP = "skip"  # The rail could not run.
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
    team_id: str = ""
    # Set when the run handled a message during an open stand-up, so its cost can be counted.
    standup_id: str = ""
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
