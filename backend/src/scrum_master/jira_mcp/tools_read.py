"""Read tools. They change nothing, and they mark text from Jira as untrusted."""

import base64
from datetime import UTC, datetime, time, timedelta
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from scrum_master.contracts import (
    AttachmentContent,
    ChangeField,
    IssueKey,
    PolicyExplanation,
    ScopeChange,
    Sprint,
    SprintScope,
    SprintState,
    Ticket,
    TicketAttachment,
    TicketChange,
    TicketComment,
    TicketStatus,
)
from scrum_master.jira_mcp.backends.base import AvailableTransition, JiraUser
from scrum_master.jira_mcp.catalog import READ_TOOLS
from scrum_master.jira_mcp.jql import JqlError, parse_jql
from scrum_master.jira_mcp.services import JiraServices, mark_untrusted, reports_jira_errors
from scrum_master.security.images import MAX_IMAGE_BYTES, image_type

Limit = Annotated[int, Field(ge=1, le=100)]


class ReadTools:
    def __init__(self, services: JiraServices, project_key: str) -> None:
        self._services = services
        self._jira = services.backend
        self._project_key = project_key

    def register(self, server: MCPServer) -> None:
        annotations = ToolAnnotations(readOnlyHint=True)
        for name in READ_TOOLS:
            server.tool(name, annotations=annotations)(reports_jira_errors(getattr(self, name)))

    async def get_active_sprint(self) -> Sprint:
        """Get the sprint that is running now."""
        sprints = await self._jira.list_sprints([SprintState.ACTIVE], limit=1)
        if not sprints:
            raise ToolError("No sprint is active.")
        return mark_untrusted(sprints[0])

    async def list_sprints(
        self, state: SprintState | None = None, limit: Limit = 10
    ) -> list[Sprint]:
        """List sprints, newest first."""
        states = [state] if state else list(SprintState)
        return [mark_untrusted(item) for item in await self._jira.list_sprints(states, limit)]

    async def get_sprint_issues(self, sprint_id: str) -> list[Ticket]:
        """List every ticket in a sprint."""
        return [mark_untrusted(item) for item in await self._jira.get_sprint_issues(sprint_id)]

    async def get_sprint_scope_changes(self, sprint_id: str) -> SprintScope:
        """Get what was committed on the sprint's first day, and what was added or removed later.

        Committed tickets have the assignee and story points they had at the end of that day.
        A ticket moved out to the backlog, not to a later sprint, is not found.
        """
        return mark_untrusted(await self.sprint_scope(sprint_id))

    async def get_my_assigned_issues(self, context: Context, sprint_id: str) -> list[Ticket]:
        """List the sprint's tickets that the signed-in person is assigned to or is testing."""
        actor = self._services.authorize(context, "get_my_assigned_issues").member_id
        return [
            mark_untrusted(ticket)
            for ticket in await self._jira.get_sprint_issues(sprint_id)
            if actor in (ticket.assignee_id, ticket.evidence.qa_owner)
        ]

    async def get_issue(self, issue_key: IssueKey) -> Ticket:
        """Get one ticket with its evidence, blocker, and blocking defects."""
        return mark_untrusted(await self._jira.get_issue(issue_key))

    async def list_available_transitions(self, issue_key: IssueKey) -> list[AvailableTransition]:
        """List the moves Jira offers now. Policy may still refuse one of them."""
        return await self._jira.list_transitions(issue_key)

    async def explain_transition_policy(
        self, issue_key: IssueKey, target_status: TicketStatus
    ) -> PolicyExplanation:
        """Show who can make a move, what evidence it needs, and what is still missing."""
        ticket = await self._jira.get_issue(issue_key)
        facts = await self._services.verify_facts(ticket)
        return await self._services.engine.explain(ticket, target_status, facts)

    async def get_issue_comments(self, issue_key: IssueKey) -> list[TicketComment]:
        """List a ticket's comments, oldest first."""
        return [mark_untrusted(item) for item in await self._jira.get_comments(issue_key)]

    async def get_issue_changelog(self, issue_key: IssueKey) -> list[TicketChange]:
        """List changes to a ticket's status, sprint, points, assignee, and flag, oldest first."""
        return await self._jira.get_changelog(issue_key)

    async def search_issues_jql(self, jql: str, limit: Limit = 50) -> list[Ticket]:
        """Search the project with a small subset of JQL, such as: type = Defect AND status != Done.

        Join clauses with AND. Fields: key, type, status, assignee, sprint, created, and text.
        """
        try:
            query = parse_jql(jql, self._project_key)
        except JqlError as error:
            raise ToolError(str(error)) from None
        return [mark_untrusted(item) for item in await self._jira.search(query, limit)]

    async def list_issue_attachments(self, issue_key: IssueKey) -> list[TicketAttachment]:
        """List a ticket's attachments, without their content."""
        return [mark_untrusted(item) for item in await self._jira.list_attachments(issue_key)]

    async def get_attachment(self, issue_key: IssueKey, attachment_id: str) -> AttachmentContent:
        """Get an image attached to a ticket. Other file types and large files are refused."""
        for item in await self._jira.list_attachments(issue_key):
            if item.attachment_id == attachment_id:
                break
        else:
            raise ToolError(f"{issue_key} has no attachment {attachment_id}.")
        if item.size_bytes > MAX_IMAGE_BYTES:
            raise ToolError("The attachment is too large.")
        content = await self._jira.read_attachment(attachment_id)
        if image_type(content) is None:
            raise ToolError("The attachment is not a PNG, JPEG, or WebP image.")
        return AttachmentContent(
            attachment=mark_untrusted(item), content_base64=base64.b64encode(content).decode()
        )

    async def lookup_user(self, query: Annotated[str, Field(min_length=2)]) -> list[JiraUser]:
        """Find a Jira user by name. Returns the account ID and display name only."""
        return [mark_untrusted(user) for user in await self._jira.find_users(query)]

    async def sprint_scope(self, sprint_id: str) -> SprintScope:
        sprints = await self._jira.list_sprints(limit=100)
        sprint = next((item for item in sprints if item.sprint_id == sprint_id), None)
        if sprint is None:
            raise ToolError(f"No sprint {sprint_id}.")
        # Jira gives sprint dates, not times, so planning on the first day counts as committed.
        baseline = _midnight(sprint.start_date) + timedelta(days=1)
        closing = _midnight(sprint.end_date) + timedelta(days=1)

        # Unfinished tickets may have moved to a later sprint since.
        tickets: dict[str, Ticket] = {}
        for item in sprints:
            if item.start_date >= sprint.start_date:
                for ticket in await self._jira.get_sprint_issues(item.sprint_id):
                    tickets[ticket.issue_key] = ticket

        committed, added, removed = [], [], []
        for ticket in tickets.values():
            changes = await self._jira.get_changelog(ticket.issue_key)
            moves = _moves(ticket, changes, sprint_id)
            at_baseline = [inside for when, inside in moves if when < baseline]
            was_in = bool(at_baseline) and at_baseline[-1]
            if was_in:
                committed.append(_as_of(ticket, changes, baseline))
            for when, inside in moves:
                if baseline <= when < closing and inside is not was_in:
                    change = ScopeChange(
                        issue_key=ticket.issue_key,
                        changed_at=when,
                        story_points=ticket.story_points,
                    )
                    (added if inside else removed).append(change)
                    was_in = inside
        return SprintScope(
            sprint_id=sprint_id,
            committed=tuple(committed),
            added=tuple(added),
            removed=tuple(removed),
        )


def _midnight(day) -> datetime:
    return datetime.combine(day, time(), tzinfo=UTC)


def _moves(
    ticket: Ticket, changes: list[TicketChange], sprint_id: str
) -> list[tuple[datetime, bool]]:
    """When the ticket entered (True) or left (False) the sprint."""

    def holds(value: str | None) -> bool:  # Jira lists every sprint a ticket has been in.
        return sprint_id in [part.strip() for part in (value or "").split(",")]

    sprint_changes = [change for change in changes if change.field is ChangeField.SPRINT]
    if not sprint_changes:  # It was created in its sprint and never moved.
        created = ticket.created_at
        return [(created, True)] if created and ticket.sprint_id == sprint_id else []
    moves = [(change.changed_at, holds(change.after)) for change in sprint_changes]
    if holds(sprint_changes[0].before) and ticket.created_at:
        moves.insert(0, (ticket.created_at, True))
    return moves


def _as_of(ticket: Ticket, changes: list[TicketChange], when: datetime) -> Ticket:
    """Undo later changes to the assignee and story points."""
    earlier: dict[str, object] = {}
    for change in changes:
        if change.changed_at < when:
            continue
        if change.field is ChangeField.ASSIGNEE:
            earlier.setdefault("assignee_id", change.before or None)
        elif change.field is ChangeField.STORY_POINTS:
            earlier.setdefault("story_points", int(float(change.before)) if change.before else None)
    return ticket.model_copy(update=earlier)
