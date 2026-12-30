"""What every Jira backend provides.

Backends are plumbing: they do not check policy or write audit records. The server's tools do
that before calling a write method (U2, issue 6).

Writes take an idempotency key. Repeating a write with the same key has no further effect, so
a caller that gets `JiraOutcomeUnknownError` can safely try again.
"""

from collections.abc import Sequence
from datetime import date
from typing import Protocol

from scrum_master.contracts import (
    Blocker,
    Contract,
    IssueKey,
    NonEmptyStr,
    Sprint,
    SprintState,
    Ticket,
    TicketAttachment,
    TicketChange,
    TicketComment,
    TicketEvidence,
    TicketStatus,
)
from scrum_master.jira_mcp.jql import Query


class JiraError(Exception):
    """Any failure to read from or write to Jira."""


class JiraAuthError(JiraError):
    """Jira rejected the server's credentials (401)."""


class JiraPermissionError(JiraError):
    """The server's account may not do this (403)."""


class JiraNotFoundError(JiraError):
    """No such issue, sprint, or attachment (404)."""


class JiraRequestError(JiraError):
    """Jira refused the request, or the request makes no sense."""


class JiraUnavailableError(JiraError):
    """Jira is rate limiting or down, and the request had no effect."""


class JiraOutcomeUnknownError(JiraError):
    """A write may or may not have happened. Try again with the same idempotency key."""


class JiraDataError(JiraError):
    """Jira returned something this project cannot interpret."""


class AvailableTransition(Contract):
    transition_id: NonEmptyStr
    to_status: TicketStatus


class JiraUser(Contract):
    """Only what is needed to choose an owner: no email address."""

    account_id: NonEmptyStr
    display_name: NonEmptyStr


class JiraPerson(Contract):
    """Someone who can be assigned tickets. Only the member directory gets their address."""

    account_id: NonEmptyStr
    display_name: NonEmptyStr
    email: NonEmptyStr | None = None


class JiraBackend(Protocol):
    async def list_sprints(
        self, states: Sequence[SprintState] = tuple(SprintState), limit: int = 20
    ) -> list[Sprint]:
        """Newest first."""

    async def get_sprint_issues(self, sprint_id: str) -> list[Ticket]: ...

    async def get_issue(self, issue_key: IssueKey) -> Ticket: ...

    async def search(self, query: Query, limit: int = 50) -> list[Ticket]: ...

    async def list_transitions(self, issue_key: IssueKey) -> list[AvailableTransition]: ...

    async def get_comments(self, issue_key: IssueKey) -> list[TicketComment]:
        """Oldest first."""

    async def get_changelog(self, issue_key: IssueKey) -> list[TicketChange]:
        """Oldest first."""

    async def list_attachments(self, issue_key: IssueKey) -> list[TicketAttachment]: ...

    async def read_attachment(self, attachment_id: str) -> bytes: ...

    async def find_users(self, text: str) -> list[JiraUser]: ...

    async def transition(
        self, issue_key: IssueKey, to_status: TicketStatus, idempotency_key: str
    ) -> None:
        """Raise `JiraRequestError` if the move is not available from the current status."""

    async def set_evidence(
        self, issue_key: IssueKey, evidence: TicketEvidence, idempotency_key: str
    ) -> None:
        """Replace the stored evidence. Use `merge_evidence` first to add to it."""

    async def flag_blocker(
        self, issue_key: IssueKey, blocker: Blocker, idempotency_key: str
    ) -> None: ...

    async def clear_blocker(
        self, issue_key: IssueKey, resolution: str, idempotency_key: str
    ) -> None: ...

    async def add_comment(
        self, issue_key: IssueKey, text: str, idempotency_key: str
    ) -> TicketComment: ...

    async def add_attachment(
        self,
        issue_key: IssueKey,
        filename: str,
        media_type: str,
        content: bytes,
        idempotency_key: str,
    ) -> TicketAttachment: ...

    async def create_action_item(
        self, summary: str, owner_account_id: str, due_date: date, idempotency_key: str
    ) -> IssueKey: ...
