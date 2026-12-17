"""Application settings, read from the environment and the repo's `.env` file.

Integrations are optional: an unset credential means "use the offline fake" (R32).
"""

from functools import lru_cache
from typing import Annotated, Self

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from scrum_master.config.paths import REPO_ROOT
from scrum_master.contracts import TeamConfig


class ModelSettings(BaseModel):
    """Model IDs per tier. Chosen in U3, so they are unset until then."""

    guard: str | None = None
    local: str | None = None
    fast: str | None = None
    frontier: str | None = None
    judge: str | None = None
    vision: str | None = None
    embedding: str | None = None


class BudgetSettings(BaseModel):
    """Limits per agent run. Exceeding any of them trips the circuit breaker."""

    max_model_calls: Annotated[int, Field(gt=0)] = 8
    max_graph_steps: Annotated[int, Field(gt=0)] = 12
    max_tokens: Annotated[int, Field(gt=0)] = 50_000


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_nested_delimiter="__",
        env_ignore_empty=True,
        extra="ignore",
    )

    # Models
    gemini_api_key: SecretStr | None = None
    ollama_url: str = "http://localhost:11434"
    models: ModelSettings = ModelSettings()
    budgets: BudgetSettings = BudgetSettings()

    # Jira MCP server
    jira_mcp_url: str = "http://localhost:8765/mcp"
    actor_token_signing_key: Annotated[SecretStr, Field(min_length=32)] | None = None

    # Google Calendar
    google_calendar_client_id: str | None = None
    google_calendar_client_secret: SecretStr | None = None
    google_calendar_refresh_token: SecretStr | None = None

    # Storage. Secret because the URLs contain passwords. Retro tokens have their own database.
    database_url: SecretStr = SecretStr("postgresql+psycopg://scrum:scrum@localhost:5432/scrum")
    retro_database_url: SecretStr = SecretStr(
        "postgresql+psycopg://scrum:scrum@localhost:5432/scrum_retro"
    )

    teams: Annotated[tuple[TeamConfig, ...], Field(min_length=1)] = (
        TeamConfig(team_id="phoenix", name="Team Phoenix", timezone="Asia/Karachi"),
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if len({team.team_id for team in self.teams}) != len(self.teams):
            raise ValueError("team IDs must be unique")
        if self.database_url == self.retro_database_url:
            raise ValueError("retro tokens need a database separate from the main one")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
