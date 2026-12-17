"""Find meeting times. Plain code, so the answer never depends on a model (R12, R13)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from scrum_master.calendar.base import BusyTimes
from scrum_master.contracts import TeamConfig, TimeSlot, Weekday

MAX_SLOTS = 3
STEP = timedelta(minutes=30)


@dataclass(frozen=True)
class SlotSearch:
    slots: tuple[TimeSlot, ...] = ()
    # Who stands in the way of the closest option. Empty when there are slots, or when the
    # window has no working hours.
    conflicting: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()


def find_slots(
    window: TimeSlot, duration: timedelta, busy: BusyTimes, team: TeamConfig, now: datetime
) -> SlotSearch:
    """The three earliest times that do not overlap, in working hours, when everyone is free."""
    known = {person: times for person, times in busy.items() if times is not None}
    unknown = tuple(person for person, times in busy.items() if times is None)
    slots: list[TimeSlot] = []
    closest: tuple[str, ...] | None = None
    start = _round_up(max(window.start, now).astimezone(team.tz))
    while start + duration <= window.end and len(slots) < MAX_SLOTS:
        slot = TimeSlot(start=start, end=start + duration)
        if not _in_working_hours(slot, team) or (slots and slot.start < slots[-1].end):
            start += STEP
            continue
        conflicts = _conflicts(slot, known)
        if not conflicts:
            slots.append(slot)
        elif closest is None or len(conflicts) < len(closest):
            closest = conflicts
        start += STEP
    return SlotSearch(tuple(slots), () if slots else closest or (), unknown)


def _conflicts(slot: TimeSlot, busy: Mapping[str, tuple[TimeSlot, ...]]) -> tuple[str, ...]:
    return tuple(
        person
        for person, times in busy.items()
        if any(item.start < slot.end and item.end > slot.start for item in times)
    )


def _in_working_hours(slot: TimeSlot, team: TeamConfig) -> bool:
    start, end = slot.start.astimezone(team.tz), slot.end.astimezone(team.tz)
    return (
        list(Weekday)[start.weekday()] in team.working_days
        and start.date() == end.date()
        and start.time() >= team.workday_start
        and end.time() <= team.workday_end
    )


def _round_up(moment: datetime) -> datetime:
    midnight = datetime.combine(moment.date(), time(), moment.tzinfo)
    return midnight - (midnight - moment) // STEP * STEP
