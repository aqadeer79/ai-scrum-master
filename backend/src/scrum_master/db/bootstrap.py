"""Make an empty database ready to use."""

from scrum_master.db.engine import Database
from scrum_master.db.repositories import MemberRepository
from scrum_master.synthetic.generator import TEAM_ID, generate


async def prepare_database(database: Database, *, demo_team: bool = False) -> None:
    """Create missing tables. `demo_team` also adds the synthetic team, for the offline board, if
    the team has no members yet. With a real Jira project, the Jira server adds the people."""
    await database.create_tables()
    members = MemberRepository(database.sessions)
    if demo_team and not await members.list_for_team(TEAM_ID):
        for member in generate().members:
            await members.save(member)
