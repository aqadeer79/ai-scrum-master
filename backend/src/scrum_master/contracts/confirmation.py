"""Single-use records that a person confirmed something, and files they uploaded."""

from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, Field

from .base import Contract, NonEmptyStr, new_id, utc_now


class ConfirmationKind(StrEnum):
    PDM_APPROVAL = "pdm_approval"
    BLOCKER_RESOLVED = "blocker_resolved"
    ACTION_ITEM = "action_item"


class Confirmation(Contract):
    """Created by the application when someone presses a button, never by a model."""

    confirmation_id: NonEmptyStr = Field(default_factory=new_id)
    kind: ConfirmationKind
    target: NonEmptyStr
    confirmed_by: NonEmptyStr
    created_at: AwareDatetime = Field(default_factory=utc_now)
    used_at: AwareDatetime | None = None


class Upload(Contract):
    """A file waiting to be attached to a ticket. The content is stored separately."""

    file_ref: NonEmptyStr = Field(default_factory=new_id)
    uploaded_by: NonEmptyStr
    filename: NonEmptyStr
    media_type: NonEmptyStr
    size_bytes: Annotated[int, Field(ge=0)]
    created_at: AwareDatetime = Field(default_factory=utc_now)
