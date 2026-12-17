"""Audit trail for consequential external actions (R20, R21)."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from scrum_master.contracts import (
    AuditOutcome,
    AuditRecord,
    PolicyDecision,
    PolicyResult,
    new_id,
)
from scrum_master.db.repositories import AuditRepository
from scrum_master.security.redaction import redact


@dataclass
class AuditedAction:
    """Handed to the code performing the action, which sets `after` when it is done."""

    action_id: str
    after: Mapping[str, Any] | None = None


class AuditService:
    def __init__(self, repository: AuditRepository) -> None:
        self._repository = repository

    async def record(self, record: AuditRecord) -> AuditRecord:
        """Redact and append one entry, returning what was stored."""
        redacted = AuditRecord.model_validate(redact(record.model_dump(mode="json")))
        await self._repository.append(redacted)
        return redacted

    @asynccontextmanager
    async def track(
        self,
        *,
        requested_by: str,
        action: str,
        target: str,
        inputs: Mapping[str, Any],
        policy: PolicyResult | None = None,
        before: Mapping[str, Any] | None = None,
        corrects_action_id: str | None = None,
    ) -> AsyncIterator[AuditedAction]:
        """Wrap an external action that policy has allowed.

        `started` is written first, so if the audit store is down the action never runs, and
        a crash midway still leaves a trace. The result follows under the same action ID.
        Record a policy denial with `record` instead.
        """
        if policy is not None and policy.decision is PolicyDecision.DENIED:
            raise ValueError("a denied action must not be performed")

        common = {
            "action_id": new_id(),
            "requested_by": requested_by,
            "action": action,
            "target": target,
            "inputs": dict(inputs),
            "policy": policy,
            "before": None if before is None else dict(before),
            "corrects_action_id": corrects_action_id,
        }
        await self.record(AuditRecord(outcome=AuditOutcome.STARTED, **common))
        entry = AuditedAction(action_id=common["action_id"])
        try:
            yield entry
        except BaseException as error:  # Includes cancellation: the action may have happened.
            await self.record(
                AuditRecord(
                    outcome=AuditOutcome.FAILED,
                    error=f"{type(error).__name__}: {error}",
                    **common,
                )
            )
            raise
        after = None if entry.after is None else dict(entry.after)
        await self.record(AuditRecord(outcome=AuditOutcome.SUCCEEDED, after=after, **common))
