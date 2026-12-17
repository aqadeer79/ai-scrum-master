"""Hand a stopped run to the Scrum Master (§3.7)."""

from collections.abc import Awaitable, Callable

from scrum_master.audit.service import AuditService
from scrum_master.contracts import AuditOutcome, AuditRecord, GuardrailVerdict
from scrum_master.llm.budget import CircuitBreakerError, Run

# Posts a message to the team's Scrum Master.
TellScrumMaster = Callable[[str], Awaitable[None]]


class Escalation:
    def __init__(self, audit: AuditService, tell_scrum_master: TellScrumMaster) -> None:
        self._audit = audit
        self._tell = tell_scrum_master

    async def stopped(self, error: CircuitBreakerError, run: Run, requested_by: str) -> None:
        """The circuit breaker tripped. Audit first, so a failed message still leaves a record."""
        await self._audit.record(
            AuditRecord(
                requested_by=requested_by,
                action="circuit_breaker",
                target=f"run:{run.run_id}",
                inputs={
                    "rail": error.rail,
                    "model_calls": run.model_calls,
                    "steps": run.steps,
                    "tokens": run.tokens,
                },
                outcome=AuditOutcome.FAILED,
                error=error.reason,
            )
        )
        await self._tell(
            f"I stopped a request from {requested_by} because of {error.reason}. "
            f"Please take it from here. Run reference: {run.run_id}."
        )

    async def blocked(
        self, verdict: GuardrailVerdict, message_id: str, requested_by: str
    ) -> AuditRecord:
        """A rail blocked a message. The message itself is not copied into the audit trail."""
        return await self._audit.record(
            AuditRecord(
                requested_by=requested_by,
                action="guardrail_block",
                target=f"message:{message_id}",
                inputs={"rail": verdict.rail, "categories": list(verdict.categories)},
                outcome=AuditOutcome.FAILED,
                error=verdict.reason,
            )
        )
