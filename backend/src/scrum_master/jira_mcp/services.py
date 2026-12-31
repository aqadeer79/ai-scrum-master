"""What the tools share: their dependencies, caller checks, and facts read from Jira."""

import functools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TypeVar

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from scrum_master.audit.service import AuditService
from scrum_master.contracts import (
    Blocker,
    ChangeField,
    ConfirmationKind,
    Contract,
    Sprint,
    Ticket,
    TicketAttachment,
    TicketComment,
    TicketEvidence,
    TicketStatus,
    TransitionPolicy,
)
from scrum_master.db.repositories import (
    AuditRepository,
    ConfirmationRepository,
    EvidenceCaptionRepository,
    JiraWriteRepository,
    MemberRepository,
    UploadRepository,
)
from scrum_master.jira_mcp.backends.base import JiraBackend, JiraError, JiraUser
from scrum_master.jira_mcp.catalog import ACTOR_HEADER, ACTOR_META_KEY, CONSUMER_TOOLS
from scrum_master.policies.engine import PolicyEngine, VerifiedFacts
from scrum_master.security.actor_token import ActorClaims, ActorTokenError, ActorTokens
from scrum_master.security.untrusted import TICKET_TAG, wrap_untrusted

ContractT = TypeVar("ContractT", bound=Contract)

# Text that people type into Jira. Everything else in a ticket is an ID, a number, or an enum.
_FREE_TEXT: dict[type[Contract], tuple[str, ...]] = {
    Ticket: ("summary", "description", "blocker_resolution"),
    Blocker: tuple(Blocker.model_fields),
    TicketEvidence: (
        "work_start_note",
        "merge_request_url",
        "build_version",
        "testing_notes",
        "qa_owner",
        "test_environment",
        "deployed_version",
        "release_confirmation",
    ),
    TicketComment: ("author_name", "text"),
    TicketAttachment: ("filename",),
    Sprint: ("name", "goal"),
    JiraUser: ("display_name",),
}


@dataclass(frozen=True)
class JiraServices:
    backend: JiraBackend
    policy: TransitionPolicy
    tokens: ActorTokens
    members: MemberRepository
    audit: AuditService
    audit_log: AuditRepository
    confirmations: ConfirmationRepository
    uploads: UploadRepository
    # Read only to show captions in the audit trail. Policy never sees them.
    captions: EvidenceCaptionRepository
    writes: JiraWriteRepository

    @functools.cached_property
    def engine(self) -> PolicyEngine:
        return PolicyEngine(self.policy, self.members.get)

    def authorize(self, context: Context, tool: str) -> ActorClaims:
        """Identify the actor from the signed token, whatever the arguments say."""
        meta = context.request_context.meta or {}
        token = meta.get(ACTOR_META_KEY) or (context.headers or {}).get(ACTOR_HEADER.lower())
        try:
            claims = self.tokens.verify(token)
        except ActorTokenError as error:
            raise ToolError(f"Not authorized: {error}.") from None
        if tool not in CONSUMER_TOOLS[claims.consumer]:
            raise ToolError(f"Not authorized: {claims.consumer} may not use {tool}.")
        return claims

    async def verify_facts(self, ticket: Ticket) -> VerifiedFacts:
        attachments = await self.backend.list_attachments(ticket.issue_key)
        defects = [await self.backend.get_issue(key) for key in ticket.blocked_by_defects]
        approval = None
        if ticket.status is TicketStatus.READY_TO_SHOWCASE:
            # An approval from before the ticket last came back here is out of date.
            if since := await self._entered_status_at(ticket):
                approval = await self.confirmations.latest_used(
                    ConfirmationKind.PDM_APPROVAL, ticket.issue_key, since
                )
        return VerifiedFacts(
            attachment_ids=frozenset(item.attachment_id for item in attachments),
            open_blocking_defects=frozenset(
                defect.issue_key for defect in defects if defect.status is not TicketStatus.DONE
            ),
            approved_by=approval.confirmed_by if approval else None,
        )

    async def _entered_status_at(self, ticket: Ticket) -> datetime | None:
        moves = [
            change.changed_at
            for change in await self.backend.get_changelog(ticket.issue_key)
            if change.field is ChangeField.STATUS
        ]
        return max(moves, default=ticket.created_at)


def mark_untrusted(model: ContractT) -> ContractT:
    """Wrap the free text in a result, because results can go straight to a model."""

    def mark(name: str, value: object) -> object:
        if isinstance(value, Contract):
            return mark_untrusted(value)
        if isinstance(value, tuple):
            return tuple(mark(name, item) for item in value)
        if value and name in _FREE_TEXT.get(type(model), ()):
            return wrap_untrusted(str(value), TICKET_TAG)
        return value

    return model.model_copy(update={name: mark(name, value) for name, value in model})


def reports_jira_errors(tool: Callable[..., Awaitable]) -> Callable[..., Awaitable]:
    """Turn expected Jira failures into tool errors that the caller can read."""

    @functools.wraps(tool)
    async def wrapper(*args, **kwargs):
        try:
            return await tool(*args, **kwargs)
        except JiraError as error:
            raise ToolError(f"{type(error).__name__}: {error}") from None

    return wrapper
