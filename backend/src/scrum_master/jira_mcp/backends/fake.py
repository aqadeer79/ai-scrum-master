"""An offline, in-memory Jira board loaded with the synthetic team's data."""

from collections.abc import Sequence
from datetime import date
from hashlib import sha256
from typing import Any

from scrum_master.contracts import (
    Blocker,
    ChangeField,
    IssueKey,
    Sprint,
    SprintState,
    Ticket,
    TicketAttachment,
    TicketChange,
    TicketComment,
    TicketEvidence,
    TicketStatus,
    TicketType,
    utc_now,
)
from scrum_master.jira_mcp.backends.base import (
    AvailableTransition,
    JiraNotFoundError,
    JiraRequestError,
    JiraUser,
)
from scrum_master.jira_mcp.jql import Clause, JqlField, Query
from scrum_master.synthetic.generator import SCREENSHOT, SyntheticDataset, generate


class FakeJiraBackend:
    """Behaves like the cloud backend, including idempotent writes.

    A ticket can move to the next status or back to any earlier one.
    """

    def __init__(self, dataset: SyntheticDataset | None = None) -> None:
        self._dataset = dataset or generate()
        self.reset()

    def reset(self) -> None:
        """Restore the starting board. Only the fake backend has this."""
        data = self._dataset
        self._sprints = {sprint.sprint_id: sprint for sprint in data.sprints}
        self._tickets = {ticket.issue_key: ticket for ticket in data.tickets}
        self._changes = list(data.changes)
        self._comments = list(data.comments)
        self._attachments = {item.attachment_id: item for item in data.attachments}
        self._content = {item.attachment_id: SCREENSHOT for item in data.attachments}
        self._users = {
            member.jira_account_id: member for member in data.members if member.jira_account_id
        }
        self._done: dict[str, tuple[tuple, Any]] = {}

    async def list_sprints(
        self, states: Sequence[SprintState] = tuple(SprintState), limit: int = 20
    ) -> list[Sprint]:
        matching = [sprint for sprint in self._sprints.values() if sprint.state in states]
        return sorted(matching, key=lambda sprint: sprint.start_date, reverse=True)[:limit]

    async def get_sprint_issues(self, sprint_id: str) -> list[Ticket]:
        if sprint_id not in self._sprints:
            raise JiraNotFoundError(f"no sprint {sprint_id}")
        return [
            self._with_links(ticket)
            for ticket in self._tickets.values()
            if ticket.sprint_id == sprint_id
        ]

    async def get_issue(self, issue_key: IssueKey) -> Ticket:
        if issue_key not in self._tickets:
            raise JiraNotFoundError(f"no issue {issue_key}")
        return self._with_links(self._tickets[issue_key])

    def _with_links(self, ticket: Ticket) -> Ticket:
        """The ticket with the issues that block it now. The demo board links only defects."""
        still_open = tuple(
            key
            for key in ticket.blocked_by_defects
            if self._tickets[key].status is not TicketStatus.DONE
        )
        return ticket.model_copy(update={"blocked_by": still_open})

    async def search(self, query: Query, limit: int = 50) -> list[Ticket]:
        return [
            self._with_links(ticket)
            for ticket in self._tickets.values()
            if all(_matches(ticket, clause) for clause in query.clauses)
        ][:limit]

    async def list_transitions(self, issue_key: IssueKey) -> list[AvailableTransition]:
        order = list(TicketStatus)
        current = order.index((await self.get_issue(issue_key)).status)
        return [
            AvailableTransition(transition_id=str(index), to_status=status)
            for index, status in enumerate(order)
            if index <= current + 1 and index != current
        ]

    async def get_comments(self, issue_key: IssueKey) -> list[TicketComment]:
        await self.get_issue(issue_key)
        return [comment for comment in self._comments if comment.issue_key == issue_key]

    async def get_changelog(self, issue_key: IssueKey) -> list[TicketChange]:
        await self.get_issue(issue_key)
        return [change for change in self._changes if change.issue_key == issue_key]

    async def list_attachments(self, issue_key: IssueKey) -> list[TicketAttachment]:
        await self.get_issue(issue_key)
        return [item for item in self._attachments.values() if item.issue_key == issue_key]

    async def read_attachment(self, attachment_id: str) -> bytes:
        if attachment_id not in self._content:
            raise JiraNotFoundError(f"no attachment {attachment_id}")
        return self._content[attachment_id]

    async def find_users(self, text: str) -> list[JiraUser]:
        return [
            JiraUser(account_id=account_id, display_name=member.display_name)
            for account_id, member in self._users.items()
            if text.casefold() in member.display_name.casefold()
        ]

    async def transition(
        self, issue_key: IssueKey, to_status: TicketStatus, idempotency_key: str
    ) -> None:
        request = ("transition", issue_key, to_status)
        if self._is_repeat(idempotency_key, request):
            return
        ticket = await self.get_issue(issue_key)
        available = {item.to_status for item in await self.list_transitions(issue_key)}
        if to_status not in available:
            raise JiraRequestError(f"{issue_key} cannot move from {ticket.status} to {to_status}")
        self._update(ticket, ChangeField.STATUS, ticket.status, to_status, status=to_status)
        self._done[idempotency_key] = (request, None)

    async def set_evidence(
        self, issue_key: IssueKey, evidence: TicketEvidence, idempotency_key: str
    ) -> None:
        request = ("evidence", issue_key, evidence)
        if self._is_repeat(idempotency_key, request):
            return
        ticket = await self.get_issue(issue_key)
        self._tickets[issue_key] = ticket.model_copy(update={"evidence": evidence})
        self._done[idempotency_key] = (request, None)

    async def flag_blocker(
        self, issue_key: IssueKey, blocker: Blocker, idempotency_key: str
    ) -> None:
        request = ("flag", issue_key, blocker)
        if self._is_repeat(idempotency_key, request):
            return
        ticket = await self.get_issue(issue_key)
        self._update(
            ticket,
            ChangeField.FLAGGED,
            None,
            "Impediment",
            blocker=blocker,
            blocker_resolution=None,
        )
        self._done[idempotency_key] = (request, None)

    async def clear_blocker(
        self, issue_key: IssueKey, resolution: str, idempotency_key: str
    ) -> None:
        request = ("clear", issue_key, resolution)
        if self._is_repeat(idempotency_key, request):
            return
        ticket = await self.get_issue(issue_key)
        if not ticket.is_flagged:
            raise JiraRequestError(f"{issue_key} is not flagged")
        self._update(ticket, ChangeField.FLAGGED, "Impediment", None, blocker_resolution=resolution)
        self._done[idempotency_key] = (request, None)

    async def add_comment(
        self, issue_key: IssueKey, text: str, idempotency_key: str
    ) -> TicketComment:
        request = ("comment", issue_key, text)
        if self._is_repeat(idempotency_key, request):
            return self._done[idempotency_key][1]
        await self.get_issue(issue_key)
        comment = TicketComment(
            comment_id=f"comment-{len(self._comments) + 1}",
            issue_key=issue_key,
            text=text,
            created_at=utc_now(),
        )
        self._comments.append(comment)
        self._done[idempotency_key] = (request, comment)
        return comment

    async def add_attachment(
        self,
        issue_key: IssueKey,
        filename: str,
        media_type: str,
        content: bytes,
        idempotency_key: str,
    ) -> TicketAttachment:
        request = ("attachment", issue_key, filename, sha256(content).hexdigest())
        if self._is_repeat(idempotency_key, request):
            return self._done[idempotency_key][1]
        await self.get_issue(issue_key)
        attachment = TicketAttachment(
            attachment_id=f"attachment-{len(self._attachments) + 1}",
            issue_key=issue_key,
            filename=filename,
            media_type=media_type,
            size_bytes=len(content),
        )
        self._attachments[attachment.attachment_id] = attachment
        self._content[attachment.attachment_id] = content
        self._done[idempotency_key] = (request, attachment)
        return attachment

    async def create_action_item(
        self, summary: str, owner_account_id: str, due_date: date, idempotency_key: str
    ) -> IssueKey:
        request = ("action item", summary, owner_account_id, due_date)
        if self._is_repeat(idempotency_key, request):
            return self._done[idempotency_key][1]
        if owner_account_id not in self._users:
            raise JiraRequestError("the owner is not a Jira user")
        number = max(int(key.rsplit("-", 1)[1]) for key in self._tickets) + 1
        issue_key = f"DFR-{number}"
        self._tickets[issue_key] = Ticket(
            issue_key=issue_key,
            type=TicketType.TASK,
            summary=summary,
            status=TicketStatus.TO_DO,
            assignee_id=self._users[owner_account_id].member_id,
            due_date=due_date,
            created_at=utc_now(),
        )
        self._done[idempotency_key] = (request, issue_key)
        return issue_key

    def _is_repeat(self, idempotency_key: str, request: tuple) -> bool:
        if idempotency_key not in self._done:
            return False
        if self._done[idempotency_key][0] != request:
            raise JiraRequestError("this idempotency key was used for a different write")
        return True

    def _update(
        self,
        ticket: Ticket,
        field: ChangeField,
        before: str | None,
        after: str | None,
        **values: Any,
    ) -> None:
        self._tickets[ticket.issue_key] = ticket.model_copy(update=values)
        self._changes.append(
            TicketChange(
                issue_key=ticket.issue_key,
                changed_at=utc_now(),
                field=field,
                before=before,
                after=after,
            )
        )


def _matches(ticket: Ticket, clause: Clause) -> bool:
    values = clause.values
    if clause.field is JqlField.TEXT:
        text = f"{ticket.summary} {ticket.description}".casefold()
        return all(word in text for word in values[0].casefold().split())
    if clause.field is JqlField.CREATED:
        if ticket.created_at is None:
            return False
        created, wanted = ticket.created_at.date(), date.fromisoformat(values[0])
        return {
            ">=": created >= wanted,
            "<=": created <= wanted,
            ">": created > wanted,
            "<": created < wanted,
            "=": created == wanted,
        }[clause.operator]
    actual = {
        JqlField.KEY: ticket.issue_key,
        JqlField.TYPE: ticket.type,
        JqlField.STATUS: ticket.status,
        JqlField.ASSIGNEE: ticket.assignee_id,
        JqlField.SPRINT: ticket.sprint_id,
    }[clause.field]
    if clause.operator in ("=", "in"):
        return actual in values
    # Like Jira, "is not X" does not match an empty field.
    return actual is not None and actual not in values
