import pytest
from dotenv import dotenv_values
from pydantic import ValidationError

from scrum_master.config.paths import REPO_ROOT
from scrum_master.config.settings import Settings

EXAMPLE = REPO_ROOT / ".env.example"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in dotenv_values(EXAMPLE):
        monkeypatch.delenv(name, raising=False)


def test_example_file_gives_the_defaults():
    assert Settings(_env_file=EXAMPLE) == Settings(_env_file=None)


def test_every_example_variable_is_a_real_setting():
    for name in dotenv_values(EXAMPLE):
        model = Settings
        for part in name.lower().split("__"):
            assert part in model.model_fields, name
            model = model.model_fields[part].annotation


def test_secrets_are_not_shown(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "very-private")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:very-private@db/x")
    assert "very-private" not in repr(Settings(_env_file=None))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ACTOR_TOKEN_SIGNING_KEY", "short"),
        ("TEAMS", '[{"team_id":"a","name":"A","timezone":"Mars/Base"}]'),
        ("TEAMS", '[{"team_id":"a","name":"A"},{"team_id":"a","name":"B"}]'),
        ("RETRO_DATABASE_URL", "postgresql+psycopg://scrum:scrum@localhost:5432/scrum"),
    ],
)
def test_invalid_settings_are_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
