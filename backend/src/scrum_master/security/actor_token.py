"""Short-lived signed tokens that tell the Jira MCP server who is acting (§3.10).

The application signs a token after it has identified the person. Models never see one: it
travels in request metadata or a header, not in a tool's arguments.
"""

from datetime import timedelta
from enum import StrEnum

from pydantic import SecretStr, ValidationError

from scrum_master.contracts import Contract, NonEmptyStr
from scrum_master.security.signing import InvalidTokenError, TokenSigner

AUDIENCE = "jira-mcp"


class Consumer(StrEnum):
    """Who is calling the Jira tools. Each consumer may use only its own tools."""

    STANDUP = "standup"
    RETRO = "retro"
    SPRINT_INTELLIGENCE = "sprint_intelligence"
    KNOWLEDGE = "knowledge"
    APPROVAL = "approval"
    CORRECTION = "correction"
    DEMO = "demo"


class ActorTokenError(Exception):
    """The token is missing, forged, expired, or malformed."""


class ActorClaims(Contract):
    """Deliberately has no role: the server looks that up itself."""

    member_id: NonEmptyStr
    consumer: Consumer


class ActorTokens:
    def __init__(self, signing_key: SecretStr, lifetime: timedelta = timedelta(minutes=5)) -> None:
        self._signer = TokenSigner(signing_key, AUDIENCE, lifetime)

    def issue(self, member_id: str, consumer: Consumer) -> str:
        return self._signer.issue(member_id, consumer=consumer.value)

    def verify(self, token: str | None) -> ActorClaims:
        if not token:
            raise ActorTokenError("this tool needs a signed actor token")
        try:
            claims = self._signer.verify(token)
            return ActorClaims(member_id=claims["sub"], consumer=claims.get("consumer"))
        except (InvalidTokenError, ValidationError) as error:
            raise ActorTokenError("the actor token is not valid") from error
