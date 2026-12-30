"""Everything the agents need, passed in so that tests can replace it."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from google.adk.tools.base_toolset import BaseToolset

from scrum_master.audit.service import AuditService
from scrum_master.calendar.base import CalendarClient
from scrum_master.config.settings import Settings
from scrum_master.config.teams import TeamDirectory
from scrum_master.contracts import (
    GuardrailVerdict,
    SampledAnswer,
    TeamConfig,
    TeamMember,
    utc_now,
)
from scrum_master.db.repositories import (
    AbsenceRepository,
    ChannelMessageRepository,
    ConfirmationRepository,
    MeetingRequestRepository,
    MemberRepository,
    SprintReportRepository,
    StandupRepository,
)
from scrum_master.jira_mcp.client import JiraTools
from scrum_master.llm.cache import SemanticCache
from scrum_master.llm.router import ModelRouter
from scrum_master.policies.engine import PolicyEngine
from scrum_master.rag.knowledge_base import KnowledgeBase


@dataclass(frozen=True)
class AgentDeps:
    settings: Settings
    router: ModelRouter
    jira: JiraTools  # With the stand-up consumer's tools.
    knowledge_jira: JiraTools  # Can only read.
    sprint_jira: JiraTools  # Can only read sprints, tickets, and their history.
    knowledge: KnowledgeBase
    answers: SemanticCache
    policy: PolicyEngine
    calendar: CalendarClient
    audit: AuditService
    members: MemberRepository
    messages: ChannelMessageRepository
    standups: StandupRepository
    absences: AbsenceRepository
    meetings: MeetingRequestRepository
    confirmations: ConfirmationRepository
    reports: SprintReportRepository
    teams: TeamDirectory  # The teams' current settings, which the Scrum Master may change.
    # Tools that the knowledge agent may choose, besides searching the documents.
    knowledge_toolsets: Sequence[BaseToolset] = ()
    on_verdict: Callable[[GuardrailVerdict], None] = field(default=lambda _: None)
    # Told of each fresh knowledge answer, so that a sample can be judged for faithfulness.
    on_answer: Callable[[SampledAnswer], object] = field(default=lambda _: None)
    # Told when an agent starts or finishes: its name, and "started" or how long it took.
    on_agent: Callable[[str, int | None], None] = field(default=lambda *_: None)
    now: Callable[[], datetime] = field(default=utc_now)

    def team(self, team_id: str) -> TeamConfig:
        return self.teams.get(team_id)

    async def team_members(self, team_id: str) -> dict[str, TeamMember]:
        members = await self.members.list_for_team(team_id)
        return {member.member_id: member for member in members}


def find_member(name: str, members: dict[str, TeamMember]) -> TeamMember | None:
    """Match a name that someone typed to exactly one member. Part of a name is enough, if no
    one else on the team has it."""
    wanted = name.strip().lstrip("@").casefold()
    matches = [
        member
        for member in members.values()
        if wanted in (member.member_id.casefold(), member.display_name.casefold())
    ]
    if not matches and (words := set(wanted.split())):
        matches = [m for m in members.values() if words <= set(m.display_name.casefold().split())]
    return matches[0] if len(matches) == 1 else None


def names_in_use(members: Mapping[str, TeamMember]) -> dict[str, str]:
    """Each name that means exactly one member, in lower case, and their ID. Longest first."""
    meanings: dict[str, set[str]] = {}
    for member in members.values():
        for name in member.names:
            meanings.setdefault(name.casefold(), set()).add(member.member_id)
    clear = {name: next(iter(ids)) for name, ids in meanings.items() if len(ids) == 1}
    return dict(sorted(clear.items(), key=lambda item: -len(item[0])))
