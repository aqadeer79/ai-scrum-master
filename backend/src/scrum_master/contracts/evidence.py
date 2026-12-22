"""Advisory captions for screenshot evidence (U11, R28). No decision reads them."""

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from .base import Contract, IssueKey, NonEmptyStr, new_id, utc_now


class ScreenshotCaption(Contract):
    """What the vision model says a screenshot shows. Counts are null when none are visible."""

    summary: Annotated[str, Field(min_length=1, max_length=300)]
    detected_pass_count: Annotated[int, Field(ge=0)] | None = None
    detected_fail_count: Annotated[int, Field(ge=0)] | None = None
    confidence: Annotated[float, Field(ge=0, le=1)]


class CaptionStatus(StrEnum):
    WRITTEN = "written"
    # The caption looked like instructions or held unsafe text, so nobody sees it.
    WITHHELD = "withheld"
    UNAVAILABLE = "unavailable"


class EvidenceCaption(Contract):
    """A caption kept with a screenshot and shown to people.

    Advisory: the evidence gate decides from the attachment, the QA result and open defects,
    never from a caption.
    """

    caption_id: NonEmptyStr = Field(default_factory=new_id)
    issue_key: IssueKey
    attachment_id: NonEmptyStr
    filename: NonEmptyStr
    requested_by: NonEmptyStr
    status: CaptionStatus
    caption: ScreenshotCaption | None = None
    model: NonEmptyStr | None = None
    note: str = ""
    advisory: Literal[True] = True
    created_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _only_written_captions_have_text(self) -> Self:
        if (self.status is CaptionStatus.WRITTEN) != (self.caption is not None):
            raise ValueError("only a written caption has text")
        if self.caption is None and not self.note:
            raise ValueError("say why there is no caption")
        return self

    def for_audit(self) -> dict[str, Any]:
        """How an audit record shows the caption: marked advisory, without withheld text."""
        shown = self.caption.model_dump(mode="json") if self.caption else {}
        return {
            "attachment_id": self.attachment_id,
            "status": self.status.value,
            "advisory": True,
            **shown,
            **({"note": self.note} if self.note else {}),
        }
