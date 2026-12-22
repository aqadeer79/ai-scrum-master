"""Closed stand-ups as a knowledge source.

Only ticket news is indexed. Who was away, and why, stays out.
"""

from collections.abc import Sequence
from datetime import date

from scrum_master.contracts import (
    AuditOutcome,
    Blocker,
    DocType,
    Standup,
    TeamConfig,
    TeamMember,
    TicketOutcome,
)
from scrum_master.db.repositories import MemberRepository, StandupRepository
from scrum_master.rag.documents import (
    EVERYONE,
    Loaded,
    PastBlocker,
    SourceDocument,
    screen_all,
)


class StandupSource:
    name = "stand-ups"

    def __init__(
        self, standups: StandupRepository, members: MemberRepository, teams: Sequence[TeamConfig]
    ) -> None:
        self._standups = standups
        self._members = members
        self._teams = teams

    async def load(self) -> Loaded:
        documents: list[SourceDocument] = []
        for team in self._teams:
            members = {m.member_id: m for m in await self._members.list_for_team(team.team_id)}
            reported: dict[str, Blocker] = {}
            for standup in await self._standups.closed(team.team_id):
                outcomes = await self._standups.outcomes(standup.standup_id)
                if not outcomes:
                    continue
                day = standup.opened_at.astimezone(team.tz).date()
                documents.append(_summary(standup, outcomes, members, day))
                for outcome in outcomes:
                    update = outcome.update
                    if update.blocker:
                        reported[update.issue_key] = update.blocker
                    if update.blocker_resolution and update.issue_key in reported:
                        solved = reported.pop(update.issue_key)
                        documents.append(
                            _solved(standup, outcome, solved, f"{day}-{standup.standup_id[:8]}")
                        )
        return screen_all(documents)


def _summary(
    standup: Standup, outcomes: list[TicketOutcome], members: dict[str, TeamMember], day: date
) -> SourceDocument:
    titles = {ticket.issue_key: ticket.summary for ticket in standup.tickets}
    sections = []
    for outcome in outcomes:
        update = outcome.update
        lines = [f"{members[update.member_id].display_name}: {' '.join(update.progress.split())}"]
        for result in outcome.results:
            if result.tool != "request_transition":
                continue
            if result.outcome is AuditOutcome.SUCCEEDED:
                lines.append(f"Moved to {result.status}.")
            elif result.outcome is AuditOutcome.DENIED:
                policy = result.policy
                lines.append(f"Not moved, because of policy {policy.clause_id}.")
        if update.blocker:
            lines.append(f"A blocker was reported. {update.blocker.description}")
        if update.blocker_resolution:
            lines.append(f"The blocker is resolved. {update.blocker_resolution}")
        heading = ": ".join(filter(None, [update.issue_key, titles.get(update.issue_key)]))
        sections.append(f"## {heading}\n\n" + "\n".join(lines))
    return _document(
        standup,
        f"standup-{day}-{standup.standup_id[:8]}",
        DocType.STANDUP_SUMMARY,
        f"Stand-up summary, {day}",
        "\n\n".join(sections),
        day,
    )


def _solved(
    standup: Standup, outcome: TicketOutcome, reported: Blocker, suffix: str
) -> SourceDocument:
    solved = PastBlocker(
        issue_key=outcome.update.issue_key,
        description=reported.description,
        impact=reported.impact,
        dependency=reported.dependency,
        resolution=outcome.update.blocker_resolution,
    )
    document = _document(
        standup,
        f"blocker-{solved.issue_key.lower()}-{suffix}",
        DocType.RESOLVED_BLOCKER,
        "Resolved blocker",
        solved.describe(),
    )
    return document.model_copy(update={"blocker": solved})


def _document(
    standup: Standup,
    document_id: str,
    doc_type: DocType,
    title: str,
    text: str,
    as_of: date | None = None,
) -> SourceDocument:
    sprint_ids = {ticket.sprint_id for ticket in standup.tickets if ticket.sprint_id}
    return SourceDocument(
        document_id=document_id.lower(),
        doc_type=doc_type,
        title=title,
        text=text,
        audience=EVERYONE,
        sprint_id=sprint_ids.pop() if len(sprint_ids) == 1 else None,
        sprint=standup.sprint_name or None,
        as_of=as_of,
    )
