"""What the calendar interface provides.

Only busy times come back. Titles, descriptions, and guests of other events are never read.
"""

from collections.abc import Mapping, Sequence
from typing import Protocol

from scrum_master.contracts import Contract, NonEmptyStr, TimeSlot

# Busy times by email address. None means that the calendar could not be read.
BusyTimes = Mapping[str, tuple[TimeSlot, ...] | None]


class CalendarError(Exception):
    """The calendar could not be read or changed. The message is safe to show."""


class CalendarAccessError(CalendarError):
    """The calendar account needs to be connected again."""


class MeetingEvent(Contract):
    event_id: NonEmptyStr
    meet_link: NonEmptyStr | None = None


class CalendarClient(Protocol):
    async def free_busy(
        self, emails: Sequence[str], window: TimeSlot, groups: Sequence[str] = ()
    ) -> BusyTimes:
        """Look up people, plus everyone in `groups`."""

    async def create_event(
        self,
        request_id: str,
        title: str,
        description: str,
        attendees: Sequence[str],
        slot: TimeSlot,
    ) -> MeetingEvent:
        """Invite people to a meeting with a Meet link. The same `request_id` never creates a
        second event."""
