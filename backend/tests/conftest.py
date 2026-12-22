import logging

import pytest

from scrum_master.db.engine import Database
from tests.support.app import app_harness, demo_clock
from tests.support.jira import jira_harness


@pytest.fixture(autouse=True)
def no_hidden_errors(request, caplog):
    """Fail if a test logs an error, because the app turns errors into polite replies.

    Mark a test with `expects_errors` if it causes one on purpose.
    """
    yield
    if request.node.get_closest_marker("expects_errors") is None:
        errors = [r for r in caplog.get_records("call") if r.levelno >= logging.ERROR]
        assert not errors, f"logged: {errors[0].getMessage()}"


@pytest.fixture
async def database(tmp_path):
    db = Database(
        f"sqlite+aiosqlite:///{tmp_path}/main.db", f"sqlite+aiosqlite:///{tmp_path}/retro.db"
    )
    await db.create_tables()
    yield db
    await db.dispose()


@pytest.fixture
async def jira(database):
    return await jira_harness(database)


@pytest.fixture
def clock():
    return demo_clock()


@pytest.fixture
def restart(database, jira, clock, tmp_path):
    """Builds the application again on the same data, as after a crash."""

    def build(**parts):
        url = f"sqlite+aiosqlite:///{tmp_path}/sessions.db"
        return app_harness(database, jira, url, clock, **parts)

    return build


@pytest.fixture
async def team(restart):
    harness = restart()
    yield harness
    await harness.settle()
