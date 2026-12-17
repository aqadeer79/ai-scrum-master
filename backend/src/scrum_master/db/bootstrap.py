"""Make an empty database ready to use."""

from scrum_master.db.engine import Database
from scrum_master.db.repositories import MemberRepository
from scrum_master.synthetic.generator import TEAM_ID, generate


async def prepare_database(database: Database) -> None:
    """Create missing tables, and add the synthetic team if it has no members yet."""
    await database.create_tables()
    members = MemberRepository(database.sessions)
    if not await members.list_for_team(TEAM_ID):
        for member in generate().members:
            await members.save(member)
