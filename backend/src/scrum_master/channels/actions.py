"""Things people do to tickets with a button. No model is involved (F5, F7)."""

from scrum_master.audit.service import AuditService
from scrum_master.contracts import (
    AuditOutcome,
    AuditRecord,
    Confirmation,
    ConfirmationKind,
    JiraWriteResult,
    TeamMember,
    TicketStatus,
)
from scrum_master.db.repositories import ConfirmationRepository, UploadRepository
from scrum_master.jira_mcp.client import JiraTools
from scrum_master.security.images import image_type


class TicketActions:
    def __init__(
        self,
        *,
        standup: JiraTools,
        approval: JiraTools,
        correction: JiraTools,
        confirmations: ConfirmationRepository,
        uploads: UploadRepository,
        audit: AuditService,
    ) -> None:
        self._standup = standup
        self._approval = approval
        self._correction = correction
        self._confirmations = confirmations
        self._uploads = uploads
        self._audit = audit

    async def approve_release(
        self, member: TeamMember, issue_key: str, decision_id: str
    ) -> list[JiraWriteResult]:
        """Record the approval, then move the ticket. The Jira server checks who is asking."""
        await self._confirmations.add(
            Confirmation(
                confirmation_id=decision_id,
                kind=ConfirmationKind.PDM_APPROVAL,
                target=issue_key,
                confirmed_by=member.member_id,
            )
        )
        approved = await self._approval.write(
            "record_pdm_approval",
            member.member_id,
            f"{decision_id}:approve",
            issue_key=issue_key,
            approval_id=decision_id,
        )
        if approved.outcome is not AuditOutcome.SUCCEEDED:
            return [approved]
        moved = await self._approval.write(
            "request_transition",
            member.member_id,
            f"{decision_id}:release",
            issue_key=issue_key,
            target_status=TicketStatus.READY_TO_RELEASE,
        )
        return [approved, moved]

    async def decline_release(self, member: TeamMember, issue_key: str) -> AuditRecord:
        """Nothing changes in Jira, but the decision is on record."""
        return await self._audit.record(
            AuditRecord(
                requested_by=member.member_id,
                action="decline_release",
                target=issue_key,
                outcome=AuditOutcome.SUCCEEDED,
            )
        )

    async def override(
        self,
        member: TeamMember,
        issue_key: str,
        target: TicketStatus,
        reason: str,
        request_id: str,
        corrects_action_id: str | None = None,
    ) -> JiraWriteResult:
        return await self._correction.write(
            "override_transition",
            member.member_id,
            f"{request_id}:override",
            issue_key=issue_key,
            target_status=target,
            reason=reason,
            corrects_action_id=corrects_action_id,
        )

    async def attach_screenshot(
        self, member: TeamMember, issue_key: str, filename: str, content: bytes, request_id: str
    ) -> JiraWriteResult:
        """Store the file, then ask the Jira server to check and attach it."""
        file_ref = f"{member.member_id}-{request_id}"
        if await self._uploads.get(file_ref) is None:
            await self._uploads.add(
                file_ref=file_ref,
                uploaded_by=member.member_id,
                filename=filename,
                media_type=image_type(content) or "application/octet-stream",
                content=content,
            )
        return await self._standup.write(
            "attach_evidence",
            member.member_id,
            f"{request_id}:attach",
            issue_key=issue_key,
            file_ref=file_ref,
        )
