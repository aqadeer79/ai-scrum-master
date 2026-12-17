"""Everything the agents need, passed in so that tests can replace it."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime

from scrum_master.audit.service import AuditService
from scrum_master.calendar.base import CalendarClient
from scrum_master.config.settings import Settings
from scrum_master.contracts import Blocker, TeamConfig, TeamMember, utc_now
from scrum_master.db.repositories import (
    AbsenceRepository,
    ChannelMessageRepository,
    ConfirmationRepository,
    MeetingRequestRepository,
    MemberRepository,
    StandupRepository,
)
from scrum_master.jira_mcp.client import JiraTools
from scrum_master.llm.router import ModelRouter
from scrum_master.policies.engine import PolicyEngine

# Describes past blockers like this one. The knowledge base provides it in U7 (R26).
SimilarBlockers = Callable[[Blocker], Awaitable[list[str]]]


async def no_similar_blockers(_blocker: Blocker) -> list[str]:
    return []


@dataclass(frozen=True)
class AgentDeps:
    settings: Settings
    router: ModelRouter
    jira: JiraTools  # With the stand-up consumer's tools.
    policy: PolicyEngine
    calendar: CalendarClient
    audit: AuditService
    members: MemberRepository
    messages: ChannelMessageRepository
    standups: StandupRepository
    absences: AbsenceRepository
    meetings: MeetingRequestRepository
    confirmations: ConfirmationRepository
    similar_blockers: SimilarBlockers = field(default=no_similar_blockers)
    now: Callable[[], datetime] = field(default=utc_now)

    def team(self, team_id: str) -> TeamConfig:
        return next(team for team in self.settings.teams if team.team_id == team_id)

    async def team_members(self, team_id: str) -> dict[str, TeamMember]:
        members = await self.members.list_for_team(team_id)
        return {member.member_id: member for member in members}


def find_member(name: str, members: dict[str, TeamMember]) -> TeamMember | None:
    """Match a name that someone typed to exactly one member."""
    wanted = name.strip().lstrip("@").casefold()
    matches = [
        member
        for member in members.values()
        if wanted in (member.member_id.casefold(), member.display_name.casefold())
    ]
    return matches[0] if len(matches) == 1 else None
