"""The teams' current settings. They start from `Settings.teams`, and the Scrum Master may change
a team's schedule while the app runs (U10). Changes are stored and loaded again on start."""

from collections.abc import Iterable, Iterator

from scrum_master.contracts import TeamConfig, TeamSettings


class TeamDirectory:
    def __init__(self, teams: Iterable[TeamConfig]) -> None:
        self._teams = {team.team_id: team for team in teams}

    def __iter__(self) -> Iterator[TeamConfig]:
        return iter(tuple(self._teams.values()))

    def __len__(self) -> int:
        return len(self._teams)

    def __contains__(self, team_id: object) -> bool:
        return team_id in self._teams

    def get(self, team_id: str) -> TeamConfig:
        return self._teams[team_id]

    def replace(self, team: TeamConfig) -> None:
        self._teams[team.team_id] = team

    def update(self, team_id: str, settings: TeamSettings) -> TeamConfig:
        """Validate the team with its new settings, then use them."""
        changed = self._teams[team_id].model_dump() | settings.model_dump()
        team = TeamConfig.model_validate(changed)
        self._teams[team_id] = team
        return team
