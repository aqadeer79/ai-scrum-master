"""Confirmed retrospective action items, as documents for the knowledge base (KTD4).

Only items that the team confirmed and that exist in Jira. Never feedback, themes, or anything
else from the retrospective, which stay out of the knowledge base (R14).
"""

from collections.abc import Sequence

from scrum_master.contracts import ActionStatus, DocType, Retrospective, TeamConfig, TeamMember
from scrum_master.db.repositories import MemberRepository, RetroRepository
from scrum_master.rag.documents import EVERYONE, Loaded, SourceDocument, screen_all


class RetroActionsSource:
    name = "retrospective-actions"

    def __init__(
        self, retros: RetroRepository, members: MemberRepository, teams: Sequence[TeamConfig]
    ) -> None:
        self._retros = retros
        self._members = members
        self._teams = teams

    async def load(self) -> Loaded:
        documents = []
        for team in self._teams:
            members = {m.member_id: m for m in await self._members.list_for_team(team.team_id)}
            for retro in await self._retros.finished(team.team_id):
                if document := _document(retro, members, team):
                    documents.append(document)
        return screen_all(documents)


def _document(
    retro: Retrospective, members: dict[str, TeamMember], team: TeamConfig
) -> SourceDocument | None:
    created = [a for a in retro.action_items if a.status is ActionStatus.CREATED]
    if not created:
        return None
    lines = []
    for action in created:
        owner = members.get(action.owner_id or "")
        lines.append(
            f"- {action.summary.rstrip('.')}. Owner: {owner.display_name if owner else 'unknown'}. "
            f"Target date: {action.target_date}. Jira: {action.issue_key or 'not known'}."
        )
    day = (retro.closed_at or retro.opened_at).astimezone(team.tz).date()
    return SourceDocument(
        document_id=f"retro-actions-{retro.retro_id[:12].lower()}",
        doc_type=DocType.RETRO_ACTIONS,
        title="Confirmed retrospective action items",
        text="\n".join(lines),
        audience=EVERYONE,
        sprint_id=retro.sprint_id,
        sprint=retro.sprint_name or None,
        as_of=day,
    )
