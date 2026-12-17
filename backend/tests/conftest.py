import pytest

from scrum_master.db.engine import Database


@pytest.fixture
async def database(tmp_path):
    db = Database(
        f"sqlite+aiosqlite:///{tmp_path}/main.db", f"sqlite+aiosqlite:///{tmp_path}/retro.db"
    )
    await db.create_tables()
    yield db
    await db.dispose()
