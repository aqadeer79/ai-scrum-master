"""Settings for the Jira MCP server only.

They live in their own `.env.jira` file so that Jira credentials never reach the API, the
agents, or the UI (§3.10).
"""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from scrum_master.config.paths import REPO_ROOT
from scrum_master.contracts import NonEmptyStr, Role, TicketStatus


class BackendKind(StrEnum):
    FAKE = "fake"
    CLOUD = "cloud"


class JiraSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env.jira",
        env_prefix="JIRA_",
        env_ignore_empty=True,
        extra="ignore",
    )

    backend: BackendKind = BackendKind.CLOUD
    project_key: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]+$")] = "DFR"
    team_id: NonEmptyStr = "phoenix"
    site_url: Annotated[str, Field(pattern=r"^https://[^/\s@]+/?$")] | None = None
    email: str | None = None
    api_token: SecretStr | None = None
    board_id: Annotated[int, Field(gt=0)] | None = None
    # Only statuses that the Jira board names differently, as JSON: {"To Do": "Backlog"}.
    status_names: dict[TicketStatus, str] = Field(default_factory=dict)
    # What each person does, by email address or full name, as JSON: {"sara@example.com": "qa"}.
    roles: dict[NonEmptyStr, Role] = Field(default_factory=dict)

    # Where the MCP server listens, and the Host headers it accepts.
    mcp_host: NonEmptyStr = "127.0.0.1"
    mcp_port: Annotated[int, Field(gt=0, lt=65536)] = 8765
    mcp_allowed_hosts: tuple[NonEmptyStr, ...] = ("localhost:*", "127.0.0.1:*")

    @model_validator(mode="after")
    def _cloud_is_configured(self) -> Self:
        if self.backend is BackendKind.CLOUD:
            needed = ("site_url", "email", "api_token", "board_id")
            missing = [f"JIRA_{n.upper()}" for n in needed if getattr(self, n) is None]
            if missing:
                raise ValueError(
                    f"to use your Jira project, set {', '.join(missing)} in .env.jira. For the "
                    "offline demo board, set JIRA_BACKEND=fake"
                )
        names = [self.status_names.get(status, status.value) for status in TicketStatus]
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("JIRA_STATUS_NAMES maps two statuses to the same name")
        return self
