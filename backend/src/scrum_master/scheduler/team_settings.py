"""The Scrum Master's changes to the team's schedule: stored, audited, and used at once."""

from pydantic import ValidationError

from scrum_master.audit.service import AuditService
from scrum_master.channels.base import ConflictError
from scrum_master.config.teams import TeamDirectory
from scrum_master.contracts import TeamMember, TeamSettings
from scrum_master.db.repositories import TeamSettingsRepository


class TeamSettingsService:
    def __init__(
        self,
        teams: TeamDirectory,
        stored: TeamSettingsRepository,
        audit: AuditService,
        on_change,  # Called with the team ID, to reschedule its jobs.
    ) -> None:
        self._teams = teams
        self._stored = stored
        self._audit = audit
        self._on_change = on_change

    async def load(self) -> None:
        """Use the changes stored for teams that still exist."""
        for team_id, settings in (await self._stored.all()).items():
            if team_id in self._teams:
                self._teams.update(team_id, settings)

    def get(self, team_id: str) -> TeamSettings:
        return TeamSettings.of(self._teams.get(team_id))

    async def update(
        self, team_id: str, settings: TeamSettings, member: TeamMember
    ) -> TeamSettings:
        """Only for the team's Scrum Master; the API checks the role."""
        before = self.get(team_id)
        try:
            team = self._teams.update(team_id, settings)  # Validates before it changes anything.
        except ValidationError as error:
            problem = error.errors()[0]["msg"].removeprefix("Value error, ")
            raise ConflictError(f"Those settings cannot be used: {problem}.") from None
        async with self._audit.track(
            requested_by=member.member_id,
            action="update_team_settings",
            target=f"team:{team_id}",
            inputs=settings.model_dump(mode="json"),
            before=before.model_dump(mode="json"),
        ) as action:
            await self._stored.save(team_id, settings)
            action.after = settings.model_dump(mode="json")
        self._on_change(team_id)
        return TeamSettings.of(team)
