"""Base types shared by every contract."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, StringConstraints

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
IssueKey = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]+-[1-9][0-9]*$")]


class Contract(BaseModel):
    """Immutable, and rejects unknown fields so that bad input fails loudly."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def new_id() -> str:
    return uuid4().hex


def utc_now() -> datetime:
    return datetime.now(UTC)
