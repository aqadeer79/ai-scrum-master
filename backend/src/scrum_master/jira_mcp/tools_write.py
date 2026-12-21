"""Write tools. Each one identifies the actor, asks policy, audits, and only then calls Jira.

Repeating a request with the same idempotency key returns the first result. If that attempt
failed partway, the repeat finishes the job.
"""

import asyncio
import json
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from scrum_master.contracts import (
    AuditOutcome,
    AuditRecord,
    Blocker,
    ConfirmationKind,
    IssueKey,
    JiraWriteResult,
    NonEmptyStr,
    PolicyDecision,
    PolicyResult,
    Ticket,
    TicketEvidence,
    TicketStatus,
    new_id,
)
from scrum_master.db.repositories import WriteConflictError
from scrum_master.jira_mcp.backends.base import (
    JiraError,
    JiraOutcomeUnknownError,
    JiraRequestError,
    JiraUnavailableError,
)
from scrum_master.jira_mcp.backends.fake import FakeJiraBackend
from scrum_master.jira_mcp.catalog import DEMO_TOOLS, WRITE_TOOLS
from scrum_master.jira_mcp.services import JiraServices
from scrum_master.policies.engine import merge_evidence
from scrum_master.security.images import MAX_IMAGE_BYTES, image_type
from scrum_master.security.redaction import redact_text

IdempotencyKey = Annotated[
    str,
    Field(min_length=8, max_length=200, description="Unique per request. Reuse it to try again."),
]
ShortText = Annotated[NonEmptyStr, Field(max_length=2000)]


@dataclass(frozen=True)
class _Write:
    """One attempt, handed to the code that checks or performs it."""

    actor_id: str
    key: str
    ticket: Ticket | None
    action_id: str = ""

    def step(self, name: str) -> str:
        """The idempotency key for one call to Jira."""
        return f"{sha256(self.key.encode()).hexdigest()[:32]}:{name}"


Check = Callable[[_Write], Awaitable[PolicyResult]]
Act = Callable[[_Write], Awaitable[str | None]]


class WriteTools:
    def __init__(self, services: JiraServices) -> None:
        self._services = services
        self._jira = services.backend
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def register(self, server: MCPServer) -> None:
        annotations = ToolAnnotations(destructiveHint=False, idempotentHint=True)
        for name in WRITE_TOOLS:
            server.tool(name, annotations=annotations)(getattr(self, name))
        if isinstance(self._jira, FakeJiraBackend):
            for name in DEMO_TOOLS:
                server.tool(name, annotations=ToolAnnotations(destructiveHint=True))(
                    getattr(self, name)
                )

    async def update_evidence_fields(
        self,
        context: Context,
        issue_key: IssueKey,
        evidence: TicketEvidence,
        idempotency_key: IdempotencyKey,
    ) -> JiraWriteResult:
        """Record evidence, such as a merge request link, build version, or QA result."""

        async def check(write: _Write) -> PolicyResult:
            return await self._services.engine.check_evidence_update(
                write.actor_id, write.ticket, evidence
            )

        async def act(write: _Write) -> None:
            await self._add_evidence(write.ticket, evidence)
            await self._comment(write, "recorded evidence", _evidence_lines(evidence))

        inputs = {"evidence": _compact(evidence)}
        return await self._run(
            context, "update_evidence_fields", idempotency_key, inputs, check, act, issue_key
        )

    async def attach_evidence(
        self,
        context: Context,
        issue_key: IssueKey,
        file_ref: NonEmptyStr,
        idempotency_key: IdempotencyKey,
    ) -> JiraWriteResult:
        """Attach an uploaded test screenshot and count it as QA evidence."""
        upload = await self._services.uploads.get(file_ref)

        async def check(write: _Write) -> PolicyResult:
            engine = self._services.engine
            policy = await engine.check_evidence_update(
                write.actor_id, write.ticket, TicketEvidence(attachment_ids=(file_ref,))
            )
            if policy.decision is PolicyDecision.DENIED:
                return policy
            if upload is None or upload[0].uploaded_by != write.actor_id:
                return engine.deny_evidence_file("The requester has not uploaded this file.")
            if len(upload[1]) > MAX_IMAGE_BYTES:
                return engine.deny_evidence_file("The file is larger than 5 MB.")
            if image_type(upload[1]) is None:
                return engine.deny_evidence_file("The file is not a PNG, JPEG, or WebP image.")
            return policy

        async def act(write: _Write) -> str:
            details, content = upload
            attached = await self._jira.add_attachment(
                issue_key, details.filename, image_type(content), content, write.step("file")
            )
            await self._add_evidence(
                write.ticket, TicketEvidence(attachment_ids=(attached.attachment_id,))
            )
            await self._comment(write, f"attached test evidence: {details.filename}")
            return attached.attachment_id

        inputs = {"file_ref": file_ref}
        return await self._run(
            context, "attach_evidence", idempotency_key, inputs, check, act, issue_key
        )

    async def request_transition(
        self,
        context: Context,
        issue_key: IssueKey,
        target_status: TicketStatus,
        idempotency_key: IdempotencyKey,
        evidence: TicketEvidence | None = None,
    ) -> JiraWriteResult:
        """Move a ticket to its next status if the requester's role and the evidence allow it.

        A denial cites the policy clause and lists the missing evidence.
        """
        claimed = evidence or TicketEvidence()

        async def check(write: _Write) -> PolicyResult:
            facts = await self._services.verify_facts(write.ticket)
            return await self._services.engine.check_transition(
                write.actor_id, write.ticket, target_status, facts, claimed
            )

        async def act(write: _Write) -> None:
            await self._move(write, target_status, claimed)
            await self._comment(
                write, f"moved this ticket to {target_status}", _evidence_lines(claimed)
            )

        return await self._run(
            context,
            "request_transition",
            idempotency_key,
            {"target_status": target_status, "evidence": _compact(claimed)},
            check,
            act,
            issue_key,
            already_done=lambda ticket: ticket.status is target_status,
            show_captions=True,
        )

    async def flag_blocker(
        self,
        context: Context,
        issue_key: IssueKey,
        description: ShortText,
        impact: ShortText,
        dependency: ShortText,
        desired_owner: ShortText,
        idempotency_key: IdempotencyKey,
    ) -> JiraWriteResult:
        """Flag a ticket as blocked and comment on it. The status does not change."""
        blocker = Blocker(
            description=description,
            impact=impact,
            dependency=dependency,
            desired_owner=desired_owner,
        )

        async def check(write: _Write) -> PolicyResult:
            return await self._services.engine.check_blocker(write.actor_id, write.ticket)

        async def act(write: _Write) -> None:
            await self._jira.flag_blocker(issue_key, blocker, write.step("flag"))
            lines = [f"{_label(name)}: {value}" for name, value in blocker]
            await self._comment(write, "flagged this ticket as blocked", lines)

        return await self._run(
            context,
            "flag_blocker",
            idempotency_key,
            {"blocker": _compact(blocker)},
            check,
            act,
            issue_key,
        )

    async def clear_blocker(
        self,
        context: Context,
        issue_key: IssueKey,
        resolution_note: ShortText,
        confirmation_id: NonEmptyStr,
        idempotency_key: IdempotencyKey,
    ) -> JiraWriteResult:
        """Clear a ticket's blocker flag after someone working on it confirms it is resolved."""
        kind = ConfirmationKind.BLOCKER_RESOLVED

        async def check(write: _Write) -> PolicyResult:
            confirmed = await self._services.confirmations.is_usable(
                confirmation_id, kind, issue_key, write.actor_id, write.key
            )
            return await self._services.engine.check_blocker(
                write.actor_id, write.ticket, confirmed_resolved=confirmed
            )

        async def act(write: _Write) -> None:
            await self._use_confirmation(confirmation_id, kind, issue_key, write)
            if write.ticket.blocker_resolution != resolution_note:
                await self._jira.clear_blocker(issue_key, resolution_note, write.step("clear"))
            await self._comment(write, "confirmed that the blocker is resolved", [resolution_note])

        return await self._run(
            context,
            "clear_blocker",
            idempotency_key,
            {"resolution_note": resolution_note, "confirmation_id": confirmation_id},
            check,
            act,
            issue_key,
        )

    async def add_comment(
        self,
        context: Context,
        issue_key: IssueKey,
        body: Annotated[NonEmptyStr, Field(max_length=5000)],
        idempotency_key: IdempotencyKey,
    ) -> JiraWriteResult:
        """Add a comment. Credentials and email addresses are removed from it first."""

        async def check(write: _Write) -> PolicyResult:
            return await self._services.engine.check_member(write.actor_id)

        async def act(write: _Write) -> str:
            return await self._comment(write, "commented", [body])

        return await self._run(
            context, "add_comment", idempotency_key, {"body": body}, check, act, issue_key
        )

    async def record_pdm_approval(
        self,
        context: Context,
        issue_key: IssueKey,
        approval_id: NonEmptyStr,
        idempotency_key: IdempotencyKey,
    ) -> JiraWriteResult:
        """Record the PDM's approval, which Ready to Release needs. Each approval works once."""
        kind = ConfirmationKind.PDM_APPROVAL

        async def check(write: _Write) -> PolicyResult:
            confirmed = await self._services.confirmations.is_usable(
                approval_id, kind, issue_key, write.actor_id, write.key
            )
            return await self._services.engine.check_pdm_approval(
                write.actor_id, write.ticket, confirmed=confirmed
            )

        async def act(write: _Write) -> None:
            await self._use_confirmation(approval_id, kind, issue_key, write)
            await self._comment(write, "approved this ticket for release")

        return await self._run(
            context,
            "record_pdm_approval",
            idempotency_key,
            {"approval_id": approval_id},
            check,
            act,
            issue_key,
        )

    async def create_action_item(
        self,
        context: Context,
        summary: Annotated[NonEmptyStr, Field(max_length=250)],
        owner_account_id: NonEmptyStr,
        due_date: date,
        retro_id: NonEmptyStr,
        confirmation_id: NonEmptyStr,
        idempotency_key: IdempotencyKey,
    ) -> JiraWriteResult:
        """Create a retrospective action item that the team has confirmed."""
        kind, target = ConfirmationKind.ACTION_ITEM, f"retro:{retro_id}"

        async def check(write: _Write) -> PolicyResult:
            confirmed = await self._services.confirmations.is_usable(
                confirmation_id, kind, target, write.actor_id, write.key
            )
            return await self._services.engine.check_action_item(
                write.actor_id, confirmed=confirmed
            )

        async def act(write: _Write) -> str:
            await self._use_confirmation(confirmation_id, kind, target, write)
            return await self._jira.create_action_item(
                summary, owner_account_id, due_date, write.step("create")
            )

        return await self._run(
            context,
            "create_action_item",
            idempotency_key,
            {
                "summary": summary,
                "owner_account_id": owner_account_id,
                "due_date": due_date.isoformat(),
                "confirmation_id": confirmation_id,
            },
            check,
            act,
            target=target,
        )

    async def override_transition(
        self,
        context: Context,
        issue_key: IssueKey,
        target_status: TicketStatus,
        reason: ShortText,
        idempotency_key: IdempotencyKey,
        corrects_action_id: NonEmptyStr | None = None,
    ) -> JiraWriteResult:
        """Let the Scrum Master correct a status, skipping the evidence gates.

        Pass the audit action ID being corrected, if there is one. The original entry is kept.
        """
        if corrects_action_id and not any(
            entry.target == issue_key
            for entry in await self._services.audit_log.list(action_id=corrects_action_id)
        ):
            raise ToolError(f"No audit entry {corrects_action_id} for {issue_key}.")

        async def check(write: _Write) -> PolicyResult:
            return await self._services.engine.check_override(
                write.actor_id, write.ticket, target_status, reason
            )

        async def act(write: _Write) -> None:
            await self._move(write, target_status, TicketEvidence())
            await self._comment(
                write, f"corrected the status to {target_status}", [f"Reason: {reason}"]
            )

        return await self._run(
            context,
            "override_transition",
            idempotency_key,
            {"target_status": target_status, "reason": reason},
            check,
            act,
            issue_key,
            already_done=lambda ticket: ticket.status is target_status,
            corrects_action_id=corrects_action_id,
            show_captions=True,
        )

    async def reset_synthetic_board(
        self, context: Context, idempotency_key: IdempotencyKey
    ) -> JiraWriteResult:
        """Put the demo board back to its starting state. The audit trail is kept."""

        async def check(write: _Write) -> PolicyResult:
            return await self._services.engine.check_demo_reset(write.actor_id)

        async def act(_: _Write) -> None:
            self._jira.reset()
            await self._services.confirmations.clear()
            await self._services.writes.clear()

        return await self._run(
            context,
            "reset_synthetic_board",
            idempotency_key,
            {},
            check,
            act,
            target="synthetic-board",
        )

    # Shared steps

    async def _run(
        self,
        context: Context,
        tool: str,
        idempotency_key: str,
        inputs: Mapping[str, Any],
        check: Check,
        act: Act,
        issue_key: IssueKey | None = None,
        *,
        target: str | None = None,
        already_done: Callable[[Ticket], bool] | None = None,
        corrects_action_id: str | None = None,
        show_captions: bool = False,
    ) -> JiraWriteResult:
        actor_id = self._services.authorize(context, tool).member_id
        target = target or issue_key
        key = f"{actor_id}:{tool}:{idempotency_key}"
        request = json.dumps([target, inputs], sort_keys=True)
        request_hash = sha256(request.encode()).hexdigest()

        # One write at a time per ticket, so policy never judges a state that is changing.
        async with self._locks[target]:
            try:
                earlier = await self._services.writes.find(key, request_hash)
            except WriteConflictError as error:
                raise ToolError(f"Refused: {error}.") from None
            if earlier.result:
                return earlier.result

            try:
                ticket = await self._jira.get_issue(issue_key) if issue_key else None
                write = _Write(actor_id=actor_id, key=key, ticket=ticket)
                # An earlier attempt may have moved the ticket and then failed. Policy allowed
                # that move, and would now judge the wrong starting status.
                resuming = earlier.allowed_by and already_done and already_done(ticket)
                policy = earlier.allowed_by if resuming else await check(write)
            except JiraError as error:
                return _failure(tool, error, issue_key)

            audited = {
                "requested_by": actor_id,
                "action": tool,
                "target": target,
                "inputs": {**inputs, "idempotency_key": idempotency_key},
                "policy": policy,
                "before": _state(ticket),
            }
            if show_captions and ticket:
                # After the policy check, which never sees them. Kept for people to read (R28).
                audited["before"] = await self._with_captions(ticket, audited["before"])
            if policy.decision is PolicyDecision.DENIED:
                entry = await self._services.audit.record(
                    AuditRecord(**audited, outcome=AuditOutcome.DENIED)
                )
                return JiraWriteResult(
                    tool=tool,
                    outcome=AuditOutcome.DENIED,
                    action_id=entry.action_id,
                    issue_key=issue_key,
                    status=ticket.status if ticket else None,
                    policy=policy,
                )

            await self._services.writes.save(key, request_hash, policy)
            action = None
            try:
                async with self._services.audit.track(
                    **audited, corrects_action_id=corrects_action_id
                ) as action:
                    created_id = await act(
                        _Write(actor_id, key, ticket=ticket, action_id=action.action_id)
                    )
                    after = await self._jira.get_issue(issue_key) if issue_key else None
                    action.after = _state(after) or {"created_id": created_id}
            except JiraError as error:
                return _failure(
                    tool, error, issue_key, action.action_id if action else None, policy
                )
            result = JiraWriteResult(
                tool=tool,
                outcome=AuditOutcome.SUCCEEDED,
                action_id=action.action_id,
                issue_key=issue_key,
                status=after.status if after else None,
                created_id=created_id,
                policy=policy,
            )
            await self._services.writes.save(key, request_hash, policy, result)
            return result

    async def _with_captions(
        self, ticket: Ticket, state: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """The ticket's state, with what the vision model said about its screenshots."""
        ids = ticket.evidence.attachment_ids
        captions = await self._services.captions.for_attachments(ids) if ids else []
        if not captions:
            return state
        return {**(state or {}), "advisory_captions": [item.for_audit() for item in captions]}

    async def _move(self, write: _Write, target: TicketStatus, evidence: TicketEvidence) -> None:
        ticket = write.ticket
        moving = ticket.status is not target
        if moving:
            # Look first, so evidence is not recorded for a move that Jira will refuse.
            offered = await self._jira.list_transitions(ticket.issue_key)
            if target not in {item.to_status for item in offered}:
                raise JiraRequestError(
                    f"Jira does not offer {ticket.issue_key} a move to {target} now"
                )
        await self._add_evidence(ticket, evidence)
        if moving:
            await self._jira.transition(ticket.issue_key, target, write.step("move"))

    async def _add_evidence(self, ticket: Ticket, evidence: TicketEvidence) -> None:
        merged = merge_evidence(ticket.evidence, evidence)
        if merged != ticket.evidence:
            # This replaces the whole value, so doing it twice is harmless and any key will do.
            await self._jira.set_evidence(ticket.issue_key, merged, new_id())

    async def _comment(self, write: _Write, what: str, lines: list[str] | None = None) -> str:
        """Everything in Jira is done by one account, so say who asked."""
        member = await self._services.members.get(write.actor_id)
        text = "\n".join(
            [f"{member.display_name} {what} through the AI Scrum Master.", *(lines or [])]
        )
        comment = await self._jira.add_comment(
            write.ticket.issue_key,
            f"{redact_text(text)}\nAudit reference: {write.action_id}",
            write.step("comment"),
        )
        return comment.comment_id

    async def _use_confirmation(
        self, confirmation_id: str, kind: ConfirmationKind, target: str, write: _Write
    ) -> None:
        if not await self._services.confirmations.use(
            confirmation_id, kind, target, write.actor_id, write.key
        ):
            raise JiraRequestError("the confirmation has already been used")


def _failure(
    tool: str,
    error: JiraError,
    issue_key: IssueKey | None,
    action_id: str | None = None,
    policy: PolicyResult | None = None,
) -> JiraWriteResult:
    return JiraWriteResult(
        tool=tool,
        outcome=AuditOutcome.FAILED,
        action_id=action_id,
        issue_key=issue_key,
        policy=policy,
        error=redact_text(str(error)) or type(error).__name__,
        can_retry=isinstance(error, (JiraUnavailableError, JiraOutcomeUnknownError)),
    )


def _state(ticket: Ticket | None) -> dict[str, Any] | None:
    if ticket is None:
        return None
    return ticket.model_dump(
        mode="json",
        include={"status", "evidence", "blocker", "blocker_resolution"},
        exclude_defaults=True,
    )


def _compact(contract: TicketEvidence | Blocker) -> dict[str, Any]:
    return contract.model_dump(mode="json", exclude_defaults=True)


def _evidence_lines(evidence: TicketEvidence) -> list[str]:
    return [
        f"{_label(name)}: {', '.join(value) if isinstance(value, list) else value}"
        for name, value in _compact(evidence).items()
    ]


def _label(name: str) -> str:
    return name.replace("_", " ").capitalize()
