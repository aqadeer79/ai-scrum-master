"""What the Jira MCP server's tools return, beyond plain tickets."""

from typing import Annotated

from pydantic import AwareDatetime, Field

from .audit import AuditOutcome
from .base import Contract, IssueKey, NonEmptyStr
from .jira import Ticket, TicketAttachment, TicketStatus
from .policy import EvidenceItem, PolicyResult, TransitionGate


class JiraWriteResult(Contract):
    """The result of every write tool. A denial or failure changed nothing it does not mention."""

    tool: NonEmptyStr
    outcome: AuditOutcome
    # Finds the matching audit entries. Missing only if the request failed before any were made.
    action_id: NonEmptyStr | None = None
    issue_key: IssueKey | None = None
    status: TicketStatus | None = None
    created_id: NonEmptyStr | None = None
    policy: PolicyResult | None = None
    error: NonEmptyStr | None = None
    # Safe to repeat with the same idempotency key.
    can_retry: bool = False


class PolicyExplanation(Contract):
    issue_key: IssueKey
    current_status: TicketStatus
    target_status: TicketStatus
    # Missing when no rule allows this move.
    gate: TransitionGate | None = None
    missing_evidence: tuple[EvidenceItem, ...] = ()


class ScopeChange(Contract):
    issue_key: IssueKey
    changed_at: AwareDatetime
    story_points: Annotated[int, Field(ge=0)] | None = None


class SprintScope(Contract):
    """Committed work at the start of the sprint, and what changed after that."""

    sprint_id: NonEmptyStr
    committed: tuple[Ticket, ...] = ()
    added: tuple[ScopeChange, ...] = ()
    removed: tuple[ScopeChange, ...] = ()


class AttachmentContent(Contract):
    attachment: TicketAttachment
    content_base64: NonEmptyStr
