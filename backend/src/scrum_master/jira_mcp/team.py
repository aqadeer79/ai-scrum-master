"""The team, read from the Jira project.

Jira says who is on the team, and `JIRA_ROLES` says what each person does, because Jira has no
such field. Someone without an entry is a developer, the role that may do the least. The
project's lead is the Scrum Master, unless `JIRA_ROLES` says otherwise.
"""

import logging
import re
import unicodedata
from collections.abc import Collection

from scrum_master.contracts import Role, TeamMember
from scrum_master.db.repositories import MemberRepository
from scrum_master.jira_mcp.backends.base import JiraPerson
from scrum_master.jira_mcp.backends.jira_rest import JiraRestBackend
from scrum_master.jira_mcp.settings import JiraSettings
from scrum_master.synthetic.generator import DEMO_ACCOUNT_PREFIX

logger = logging.getLogger(__name__)
MAX_TEAM = 50


class TeamError(Exception):
    """The team cannot be read from Jira, and the operator has to do something."""


class JiraTeam:
    def __init__(
        self, backend: JiraRestBackend, members: MemberRepository, settings: JiraSettings
    ) -> None:
        self._backend = backend
        self._members = members
        self._team_id = settings.team_id
        self._roles = {name.casefold(): role for name, role in settings.roles.items()}

    async def sync(self) -> list[TeamMember]:
        """Copy the project's people to the member directory, and teach the backend their IDs."""
        known = await self._members.list_for_team(self._team_id)
        if any((m.jira_account_id or "").startswith(DEMO_ACCOUNT_PREFIX) for m in known):
            raise TeamError(
                "This database holds the demo team. Use a new one for your Jira project: change "
                "DATABASE_URL and RETRO_DATABASE_URL in .env"
            )
        people = await self._backend.list_people()
        if len(people) > MAX_TEAM:
            people = [person for person in people if self._role(person)]
            if not people or len(people) > MAX_TEAM:
                raise TeamError(
                    f"More than {MAX_TEAM} people can be assigned tickets in this project. Make "
                    "the project private, or list the team in JIRA_ROLES"
                )
        lead = await self._backend.project_lead()
        ids = {m.jira_account_id: m.member_id for m in known}
        for person in people:
            if not person.email:
                logger.warning("Left out a person in Jira, because Jira hides their email address")
                continue
            member_id = ids.get(person.account_id) or _member_id(person, ids.values())
            ids[person.account_id] = member_id
            default = Role.SCRUM_MASTER if person.account_id == lead else Role.DEV
            await self._members.save(
                TeamMember(
                    member_id=member_id,
                    team_id=self._team_id,
                    display_name=person.display_name,
                    email=person.email,
                    role=self._role(person) or default,
                    jira_account_id=person.account_id,
                )
            )
        team = await self._members.list_for_team(self._team_id)
        self._backend.use_accounts({m.jira_account_id: m.member_id for m in team})
        return team

    def _role(self, person: JiraPerson) -> Role | None:
        names = (person.email or "", person.display_name)
        return next((r for n in names if (r := self._roles.get(n.casefold()))), None)


def _member_id(person: JiraPerson, taken: Collection[str]) -> str:
    """A readable ID that stays the same afterwards, because it is stored."""
    plain = unicodedata.normalize("NFKD", person.display_name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", plain.casefold()).strip("-") or "member"
    member_id, number = base, 2
    while member_id in taken:
        member_id, number = f"{base}-{number}", number + 1
    return member_id
