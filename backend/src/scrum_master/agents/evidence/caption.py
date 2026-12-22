"""Ask the vision model what a screenshot shows, and let code decide whether anyone sees it."""

import logging
from collections.abc import Callable

from google.genai import types

from scrum_master.audit.service import AuditService
from scrum_master.config.settings import Settings
from scrum_master.contracts import (
    AuditOutcome,
    AuditRecord,
    CaptionStatus,
    EvidenceCaption,
    GuardrailAction,
    JiraWriteResult,
    ModelTask,
    ScreenshotCaption,
    TeamMember,
)
from scrum_master.db.repositories import EvidenceCaptionRepository
from scrum_master.guardrails.input_rails import InputRails
from scrum_master.llm.adapters import to_request
from scrum_master.llm.budget import CircuitBreakerError, start_run
from scrum_master.llm.providers import ModelError
from scrum_master.llm.router import ModelRouter
from scrum_master.prompts.library import load_prompt
from scrum_master.security.images import image_type

logger = logging.getLogger(__name__)

NO_MODEL = "No caption: the vision model did not answer. The screenshot still counts as evidence."
WITHHELD = (
    "The caption is withheld: the text in the screenshot looked like instructions to the "
    "assistant. The screenshot still counts as evidence."
)
# Instructions in a screenshot are reported, not shown, and so is unsafe text.
_HIDDEN = {GuardrailAction.BLOCK, GuardrailAction.ESCALATE}


class ScreenshotCaptioner:
    def __init__(self, router: ModelRouter, rails: InputRails, settings: Settings) -> None:
        self._router = router
        self._rails = rails
        self._settings = settings

    async def describe(
        self,
        *,
        issue_key: str,
        attachment_id: str,
        filename: str,
        content: bytes,
        requested_by: str,
        team_id: str = "",
    ) -> EvidenceCaption:
        known = {
            "issue_key": issue_key,
            "attachment_id": attachment_id,
            "filename": filename,
            "requested_by": requested_by,
        }
        media_type = image_type(content)
        if media_type is None:
            note = "No caption: the file is not an image."
            return EvidenceCaption(**known, status=CaptionStatus.UNAVAILABLE, note=note)
        request = to_request(load_prompt("screenshot_caption", 1).render(filename=filename))
        request.contents[-1].parts.append(types.Part.from_bytes(data=content, mime_type=media_type))
        try:
            with start_run(self._settings.budgets, team_id=team_id, name="screenshot_caption"):
                caption = await self._router.generate_structured(
                    ModelTask.SCREENSHOT_CAPTION, request, ScreenshotCaption
                )
        except (ModelError, CircuitBreakerError) as error:
            logger.warning("No caption for %s: %s", attachment_id, type(error).__name__)
            return EvidenceCaption(**known, status=CaptionStatus.UNAVAILABLE, note=NO_MODEL)

        screened = await self._rails.screen_document(caption.summary)
        model = self._settings.models.vision
        if any(verdict.action in _HIDDEN for verdict in screened.verdicts):
            logger.warning("The caption of %s was withheld", attachment_id)
            return EvidenceCaption(
                **known, status=CaptionStatus.WITHHELD, model=model, note=WITHHELD
            )
        shown = caption.model_copy(update={"summary": screened.text})
        return EvidenceCaption(**known, status=CaptionStatus.WRITTEN, caption=shown, model=model)


class EvidenceCaptions:
    """Caption each new screenshot once, keep the caption, and put it on record as advisory."""

    def __init__(
        self,
        captioner: ScreenshotCaptioner,
        captions: EvidenceCaptionRepository,
        audit: AuditService,
        on_change: Callable[[str], None],
    ) -> None:
        self._captioner = captioner
        self._captions = captions
        self._audit = audit
        self._on_change = on_change

    async def for_issue(self, issue_key: str) -> list[EvidenceCaption]:
        return await self._captions.for_issue(issue_key)

    async def caption(
        self, member: TeamMember, attached: JiraWriteResult, filename: str, content: bytes
    ) -> EvidenceCaption | None:
        """Caption a screenshot that the Jira server attached. Nothing waits for this."""
        attachment_id, issue_key = attached.created_id, attached.issue_key
        if attached.outcome is not AuditOutcome.SUCCEEDED or not attachment_id or not issue_key:
            return None
        if await self._captions.for_attachments([attachment_id]):
            return None  # The same upload, sent again.
        try:
            caption = await self._captioner.describe(
                issue_key=issue_key,
                attachment_id=attachment_id,
                filename=filename,
                content=content,
                requested_by=member.member_id,
                team_id=member.team_id,
            )
        except Exception:
            logger.exception("The screenshot %s could not be captioned", attachment_id)
            return None
        await self._captions.save(caption)
        unavailable = caption.status is CaptionStatus.UNAVAILABLE
        # The same action as the attachment, so that the audit shows them together.
        same_action = {"action_id": attached.action_id} if attached.action_id else {}
        await self._audit.record(
            AuditRecord(
                **same_action,
                requested_by=member.member_id,
                action="caption_evidence",
                target=issue_key,
                inputs={"attachment_id": attachment_id, "filename": filename},
                after=caption.for_audit(),
                outcome=AuditOutcome.FAILED if unavailable else AuditOutcome.SUCCEEDED,
                error=caption.note if unavailable else None,
            )
        )
        self._on_change(member.team_id)
        return caption
