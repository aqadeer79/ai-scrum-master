"""Read what a sprint report needs, through the read-only Jira tools of sprint intelligence."""

import asyncio
import re
from collections.abc import Awaitable
from datetime import date
from typing import TypeVar

from pydantic import BaseModel

from scrum_master.contracts import (
    Sprint,
    SprintState,
    TeamMember,
    Ticket,
    TicketChange,
)
from scrum_master.contracts.jira_tools import SprintScope
from scrum_master.jira_mcp.client import JiraTools

T = TypeVar("T")
MAX_PARALLEL_READS = 6
MAX_SPRINTS = 100
_NAMED = re.compile(r"\bsprint\s*#?\s*(\d+)\b", re.IGNORECASE)
_PREVIOUS = re.compile(r"\b(?:last|previous|prior)\s+sprint\b", re.IGNORECASE)


class SprintNotFoundError(LookupError):
    """There is no such sprint, or no sprint at all."""


class PastSprint(BaseModel):
    sprint: Sprint
    tickets: list[Ticket]


class SprintData(BaseModel):
    """Everything the metrics are computed from. Nothing in it comes from a model."""

    team_id: str
    sprint: Sprint
    as_of: date
    tickets: list[Ticket]
    scope: SprintScope
    changes: dict[str, list[TicketChange]]
    # Closed sprints for velocity, oldest first. Includes the reported sprint if it has closed.
    history: list[PastSprint]
    # Display names by member ID and by Jira account ID, since a real Jira uses account IDs.
    names: dict[str, str]


async def load_sprint_data(
    jira: JiraTools,
    team_id: str,
    members: dict[str, TeamMember],
    *,
    sprint_id: str | None,
    wanted: str = "",
    history_sprints: int,
    today: date,
) -> SprintData:
    """Read one sprint, its scope changes and changelogs, and the closed sprints before it.

    Without `sprint_id`, `wanted` may name the sprint, as in "a report for Sprint 13" or "for the
    last sprint". Otherwise the report covers the running sprint.
    """
    limit = asyncio.Semaphore(MAX_PARALLEL_READS)

    async def read(tool: str, result_type: type[T], **arguments) -> T:
        async with limit:
            return await jira.read(tool, result_type, **arguments)

    sprints = await read("list_sprints", list[Sprint], limit=MAX_SPRINTS)
    sprint = _choose(sprints, sprint_id or _named(sprints, wanted))
    closed = sorted(
        (
            item
            for item in sprints
            if item.state is SprintState.CLOSED and item.start_date <= sprint.start_date
        ),
        key=lambda item: item.start_date,
    )[-history_sprints:]
    past = [read("get_sprint_issues", list[Ticket], sprint_id=item.sprint_id) for item in closed]
    tickets, scope, *past_tickets = await _gather(
        read("get_sprint_issues", list[Ticket], sprint_id=sprint.sprint_id),
        read("get_sprint_scope_changes", SprintScope, sprint_id=sprint.sprint_id),
        *past,
    )
    keys = sorted({ticket.issue_key for ticket in tickets})
    logs = await _gather(
        *(read("get_issue_changelog", list[TicketChange], issue_key=key) for key in keys)
    )
    names = {member.member_id: member.display_name for member in members.values()}
    names |= {
        member.jira_account_id: member.display_name
        for member in members.values()
        if member.jira_account_id
    }
    return SprintData(
        team_id=team_id,
        sprint=sprint,
        as_of=today,
        tickets=tickets,
        scope=scope,
        changes=dict(zip(keys, logs, strict=True)),
        history=[
            PastSprint(sprint=item, tickets=found)
            for item, found in zip(closed, past_tickets, strict=True)
        ],
        names=names,
    )


def _named(sprints: list[Sprint], text: str) -> str | None:
    if match := _NAMED.search(text):
        wanted = f"sprint {match[1]}"
        found = [item for item in sprints if item.name.casefold() == wanted]
        if not found:
            raise SprintNotFoundError(f"There is no sprint called Sprint {match[1]}.")
        return found[0].sprint_id
    if _PREVIOUS.search(text):
        closed = [item for item in sprints if item.state is SprintState.CLOSED]
        return max(closed, key=lambda item: item.start_date).sprint_id if closed else None
    return None


def _choose(sprints: list[Sprint], sprint_id: str | None) -> Sprint:
    if sprint_id is not None:
        found = next((item for item in sprints if item.sprint_id == sprint_id), None)
        if found is None:
            raise SprintNotFoundError(f"There is no sprint {sprint_id}.")
        return found
    for state in (SprintState.ACTIVE, SprintState.CLOSED):
        matching = [item for item in sprints if item.state is state]
        if matching:
            return max(matching, key=lambda item: item.start_date)
    raise SprintNotFoundError("There is no running or closed sprint to report on.")


async def _gather(*reads: Awaitable) -> list:
    """Wait for every read, then raise the first error, so that no read is left running."""
    results = await asyncio.gather(*reads, return_exceptions=True)
    if error := next((item for item in results if isinstance(item, BaseException)), None):
        raise error
    return results
