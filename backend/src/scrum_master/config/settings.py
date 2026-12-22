"""Application settings, read from the environment and the repo's `.env` file.

Integrations are optional: an unset credential means "use the offline fake" (R32).
"""

from datetime import date, time
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from scrum_master.config.paths import REPO_ROOT
from scrum_master.contracts import ModelTask, ModelTier, TeamConfig


class ModelSettings(BaseModel):
    """Model IDs per tier. `gemini-*` models use the Gemini API, and the rest use Ollama."""

    guard: str = "shieldgemma:2b"
    local: str = "gemma4:12b"
    fast: str = "gemini-3.8-flash"
    fast_fallback: str = "gemini-3.5-flash-lite"
    frontier: str = "gemini-4-carbon"
    judge: str = "gemini-4-carbon"
    vision: str = "gemma4:12b"
    embedding: str = "embeddinggemma"


class ModelPrice(BaseModel):
    """US dollars per million tokens, from a given day. Local models are free."""

    model: str
    valid_from: date = date(2026, 1, 1)
    input: Annotated[float, Field(ge=0)]
    output: Annotated[float, Field(ge=0)]


class Route(BaseModel):
    """How one task calls a model."""

    tier: ModelTier
    temperature: Annotated[float, Field(ge=0, le=2)] = 0.0
    max_output_tokens: Annotated[int, Field(gt=0)] = 4096
    timeout_seconds: Annotated[float, Field(gt=0)] = 30
    # Private tasks never leave this environment, even when the local model is down.
    private: bool = False
    cacheable: bool = False


DEFAULT_ROUTES: dict[ModelTask, Route] = {
    ModelTask.SAFETY: Route(tier=ModelTier.GUARD, max_output_tokens=16, timeout_seconds=10),
    ModelTask.TOPIC: Route(tier=ModelTier.LOCAL, max_output_tokens=512, timeout_seconds=15),
    ModelTask.ROUTING: Route(tier=ModelTier.FAST, max_output_tokens=2048, timeout_seconds=15),
    ModelTask.STANDUP_EXTRACTION: Route(tier=ModelTier.FAST),
    ModelTask.MEETING_EXTRACTION: Route(tier=ModelTier.FAST),
    ModelTask.CHAT: Route(tier=ModelTier.FAST, temperature=0.1),
    ModelTask.RETRO_THEMES: Route(
        tier=ModelTier.LOCAL, temperature=0.2, timeout_seconds=120, private=True
    ),
    ModelTask.RETRO_SUGGESTIONS: Route(
        tier=ModelTier.LOCAL, temperature=0.7, timeout_seconds=120, private=True
    ),
    ModelTask.KNOWLEDGE_ANSWER: Route(tier=ModelTier.FAST, temperature=0.1, cacheable=True),
    ModelTask.QUERY_EXPANSION: Route(
        tier=ModelTier.FAST, temperature=0.3, max_output_tokens=1024, timeout_seconds=15
    ),
    ModelTask.SPRINT_ANALYSIS: Route(
        tier=ModelTier.FAST, temperature=0.1, max_output_tokens=2048, timeout_seconds=30
    ),
    ModelTask.RISK_NARRATIVE: Route(
        tier=ModelTier.FRONTIER, temperature=0.2, max_output_tokens=8192, timeout_seconds=90
    ),
    ModelTask.SCREENSHOT_CAPTION: Route(tier=ModelTier.LOCAL, timeout_seconds=120),
    ModelTask.JUDGE: Route(tier=ModelTier.FRONTIER, max_output_tokens=8192, timeout_seconds=90),
}


class QualitySettings(BaseModel):
    # The share of fresh knowledge answers that the judge scores for faithfulness (§9).
    sample_rate: Annotated[float, Field(ge=0, le=1)] = 0.1


class CacheSettings(BaseModel):
    """The semantic cache in front of knowledge answers."""

    min_similarity: Annotated[float, Field(gt=0, le=1)] = 0.95
    lifetime_hours: Annotated[float, Field(gt=0)] = 24


class SchedulerSettings(BaseModel):
    """Scheduled stand-ups, retrospectives, reports, and knowledge-base syncs (U10)."""

    enabled: bool = True
    # A run missed while the server was down still happens on start, if it is at most this late.
    misfire_grace_minutes: Annotated[int, Field(ge=1, le=1440)] = 60
    # The nightly knowledge-base sync, in UTC.
    knowledge_sync_time: time = time(2)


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
    # Local models may have to load first, so they get at least this long. Guard models do not,
    # because every message waits for them.
    local_timeout_seconds: Annotated[float, Field(gt=0)] = 120
    models: ModelSettings = ModelSettings()
    # Only the tasks to change, as JSON: {"chat": {"tier": "local"}}.
    routes: dict[ModelTask, Route] = Field(default_factory=dict)
    # Checked 2026-12-17 at https://ai.google.dev/gemini-api/docs/pricing.
    model_prices: tuple[ModelPrice, ...] = (
        ModelPrice(model="gemini-3.8-flash", input=0.75, output=3.75),
        ModelPrice(model="gemini-3.8-flash", valid_from=date(2027, 1, 1), input=1.50, output=7.50),
        ModelPrice(model="gemini-3.5-flash-lite", input=0.30, output=2.50),
        ModelPrice(model="gemini-4-carbon", input=4.00, output=20.00),
    )
    budgets: BudgetSettings = BudgetSettings()
    # A sprint report makes seven model calls, or up to three times as many if answers do not
    # parse, and runs about twenty workflow steps.
    report_budgets: BudgetSettings = BudgetSettings(
        max_model_calls=24, max_graph_steps=30, max_tokens=150_000
    )
    semantic_cache: CacheSettings = CacheSettings()
    quality: QualitySettings = QualitySettings()

    # The documents that the knowledge base is built from.
    knowledge_folder: Path = REPO_ROOT / "docs" / "team"

    # Jira MCP server
    jira_mcp_url: str = "http://localhost:8765/mcp"
    actor_token_signing_key: Annotated[SecretStr, Field(min_length=32)] | None = None

    # Web API. Keep it on this machine: the demo sign-in lets anyone be any team member.
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    # Scheduler, and the secret that Jira signs its webhooks with. Without the secret, the
    # webhook refuses every request.
    scheduler: SchedulerSettings = SchedulerSettings()
    jira_webhook_secret: Annotated[SecretStr, Field(min_length=16)] | None = None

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

    def route(self, task: ModelTask) -> Route:
        return self.routes.get(task, DEFAULT_ROUTES[task])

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
