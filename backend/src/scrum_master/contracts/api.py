"""Requests and responses of the web API that are not domain contracts."""

from typing import Annotated

from pydantic import Field, StringConstraints

from .base import Contract, NonEmptyStr
from .jira import Sprint, Ticket, TicketStatus
from .team import Role, TeamMember

# The client makes this up, so that sending the same request again is harmless.
RequestId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]{8,64}$")]


class MemberSummary(Contract):
    member_id: NonEmptyStr
    display_name: NonEmptyStr
    role: Role


class SignInRequest(Contract):
    member_id: NonEmptyStr


class SignedIn(Contract):
    token: NonEmptyStr
    member: TeamMember


class PostMessageRequest(Contract):
    message_id: RequestId
    text: Annotated[NonEmptyStr, Field(max_length=4000)]


class AnswerRequest(Contract):
    value: Annotated[NonEmptyStr, Field(max_length=4000)]


class OverrideRequest(Contract):
    request_id: RequestId
    target_status: TicketStatus
    reason: Annotated[NonEmptyStr, Field(max_length=2000)]
    # The audit entry being corrected, if there is one.
    corrects_action_id: NonEmptyStr | None = None


class BoardView(Contract):
    sprint: Sprint
    tickets: tuple[Ticket, ...] = ()
