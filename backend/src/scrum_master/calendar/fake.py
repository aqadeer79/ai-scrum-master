"""An offline calendar for the synthetic team."""

from collections.abc import Mapping, Sequence
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from scrum_master.calendar.base import BusyTimes, CalendarAccessError, MeetingEvent
from scrum_master.contracts import TimeSlot

# Daily meetings by member, in local time. Zara is away all day, every day.
_DAILY: Mapping[str, tuple[tuple[time, time], ...]] = {
    "ali": ((time(10), time(11)), (time(14), time(15))),
    "zara": ((time(0), time(23, 59)),),
    "sara": ((time(11), time(12)),),
    "omar": ((time(9), time(10, 30)), (time(15), time(16))),
    "hina": ((time(12), time(13)),),
}


class FakeCalendar:
    """Keeps events in memory. Addresses it does not know have not shared their calendar."""

    def __init__(self, timezone: ZoneInfo, *, access_expired: bool = False) -> None:
        self._timezone = timezone
        self.access_expired = access_expired
        self.events: dict[str, dict] = {}

    async def free_busy(
        self, emails: Sequence[str], window: TimeSlot, groups: Sequence[str] = ()
    ) -> BusyTimes:
        self._check_access()
        return {email: self._busy(email, window) for email in (*emails, *groups)}

    async def create_event(
        self,
        request_id: str,
        title: str,
        description: str,
        attendees: Sequence[str],
        slot: TimeSlot,
    ) -> MeetingEvent:
        self._check_access()
        self.events.setdefault(
            request_id, {"title": title, "attendees": tuple(attendees), "slot": slot}
        )
        return MeetingEvent(
            event_id=request_id, meet_link=f"https://meet.example.com/{request_id[:10]}"
        )

    def _busy(self, email: str, window: TimeSlot) -> tuple[TimeSlot, ...] | None:
        hours = _DAILY.get(email.split("@")[0])
        if hours is None:
            return None
        day = window.start.astimezone(self._timezone).date()
        last = window.end.astimezone(self._timezone).date()
        busy = []
        while day <= last:
            for start, end in hours:
                slot = TimeSlot(
                    start=datetime.combine(day, start, self._timezone),
                    end=datetime.combine(day, end, self._timezone),
                )
                if slot.start < window.end and slot.end > window.start:
                    busy.append(slot)
            day += timedelta(days=1)
        return tuple(busy)

    def _check_access(self) -> None:
        if self.access_expired:
            raise CalendarAccessError(
                "Google Calendar access has expired. Ask an administrator to connect it again."
            )
