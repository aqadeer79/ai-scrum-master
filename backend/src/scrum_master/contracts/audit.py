"""Audit records (R20, R21)."""

from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from .base import Contract, NonEmptyStr, new_id, utc_now
from .policy import PolicyDecision, PolicyResult


class AuditOutcome(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    DENIED = "denied"
    FAILED = "failed"


class AuditRecord(Contract):
    """One entry in an append-only log. Entries for the same action share an action_id."""

    audit_id: NonEmptyStr = Field(default_factory=new_id)
    action_id: NonEmptyStr = Field(default_factory=new_id)
    occurred_at: AwareDatetime = Field(default_factory=utc_now)
    requested_by: NonEmptyStr
    action: NonEmptyStr
    target: NonEmptyStr
    inputs: dict[str, JsonValue] = Field(default_factory=dict)
    policy: PolicyResult | None = None
    before: dict[str, JsonValue] | None = None
    after: dict[str, JsonValue] | None = None
    outcome: AuditOutcome
    error: NonEmptyStr | None = None
    corrects_action_id: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _outcome_is_explained(self) -> Self:
        if self.outcome is AuditOutcome.FAILED and self.error is None:
            raise ValueError("a failed action needs an error")
        denied = self.policy is not None and self.policy.decision is PolicyDecision.DENIED
        if self.outcome is AuditOutcome.DENIED and not denied:
            raise ValueError("a denied action needs the policy result that denied it")
        if self.outcome is AuditOutcome.SUCCEEDED and denied:
            raise ValueError("an action denied by policy cannot succeed")
        return self
