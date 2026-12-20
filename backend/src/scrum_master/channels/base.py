"""What any chat surface needs to provide. The web app uses `ChannelService` directly, and a
Google Chat adapter (U12) can implement the same interface."""

from typing import Protocol

from scrum_master.contracts import ChannelKind, ChannelMessage, TeamMember


class ChannelError(Exception):
    """The request cannot be done. The message is safe to show."""


class NotFoundError(ChannelError):
    pass


class NotAllowedError(ChannelError):
    pass


class ConflictError(ChannelError):
    pass


class ChannelAdapter(Protocol):
    async def post(
        self, member: TeamMember, channel: ChannelKind, text: str, message_id: str | None = None
    ) -> list[ChannelMessage]:
        """Handle a message, and return it followed by everything said in response. Repeating a
        `message_id` never does the work twice."""

    async def answer(self, member: TeamMember, prompt_id: str, value: str) -> list[ChannelMessage]:
        """Press a button, or answer a question."""
