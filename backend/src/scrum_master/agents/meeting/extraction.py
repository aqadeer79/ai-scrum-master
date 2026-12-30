"""From a free-form request to complete, checked meeting details (R11)."""

import re
from datetime import datetime, timedelta

from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field

from scrum_master.agents.deps import AgentDeps, find_member
from scrum_master.agents.grounding import is_quoted, is_supported
from scrum_master.contracts import ModelTask, Role, TeamConfig, TeamMember, TimeSlot
from scrum_master.llm.adapters import structured_model
from scrum_master.prompts.library import load_prompt

MIN_MINUTES, MAX_MINUTES = 5, 480

# Groups that every team has, besides its Google Groups.
TEAM_GROUPS: dict[str, tuple[Role, ...]] = {
    "team": tuple(Role),
    "everyone": tuple(Role),
    "developers": (Role.DEV,),
    "devs": (Role.DEV,),
    "qa": (Role.QA,),
}
_SAYS_WHEN = re.compile(
    r"\b(?:today|tonight|tomorrow|morning|afternoon|evening|noon|week|days?|hours?|now"
    r"|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
    r"|jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)\b|\d\s*(?:am|pm)\b|\d:\d\d"
    r"|\d{4}-\d\d-\d\d",
    re.IGNORECASE,
)
_WEEKDAYS = tuple(
    re.compile(rf"\b(?:{names})\b", re.IGNORECASE)
    for names in (
        "mon(?:day)?",
        "tue(?:s(?:day)?)?",
        "wed(?:nesday)?",
        "thu(?:rs(?:day)?)?",
        "fri(?:day)?",
        "sat(?:urday)?",
        "sun(?:day)?",
    )
)
_SAYS_HOW_LONG = re.compile(
    r"\b(?:\d+|an?|one|two|half|quarter|fifteen|thirty|forty-five)[\s-]*(?:an? )?"
    r"(?:m|mins?|minutes?|h|hrs?|hours?)\b",
    re.IGNORECASE,
)


class ExtractedMeeting(BaseModel):
    """What the model returns. Nothing here is trusted yet."""

    participants: list[str] = Field(default_factory=list)
    group: str | None = None
    duration_minutes: int | None = None
    purpose: str | None = None
    description: str | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None


class MeetingDetails(BaseModel):
    """Checked details. Anything the person did not give is still missing."""

    participant_ids: list[str] = Field(default_factory=list)
    google_group: str | None = None
    unknown_people: list[str] = Field(default_factory=list)
    duration_minutes: int | None = None
    purpose: str | None = None
    description: str | None = None
    window: TimeSlot | None = None
    problem: str | None = None

    @property
    def missing(self) -> list[str]:
        """What to ask for, all in one question."""
        wanted = []
        if self.unknown_people:
            names = ", ".join(self.unknown_people)
            wanted.append(f"who you mean by {names}, because I cannot find them on the team")
        elif not self.participant_ids:
            wanted.append("who should attend")
        if self.duration_minutes is None:
            wanted.append("how long it should last")
        if self.purpose is None:
            wanted.append("what it is for")
        if self.description is None:
            wanted.append("what you will discuss")
        if self.window is None:
            wanted.append(self.problem or "when it could take place")
        return wanted


def extraction_chain(deps: AgentDeps) -> Runnable[dict[str, str], ExtractedMeeting]:
    prompt = load_prompt("meeting_extraction", 1)
    return RunnableLambda(lambda values: prompt.render(**values)) | structured_model(
        deps.router, ModelTask.MEETING_EXTRACTION, ExtractedMeeting
    )


async def extract(
    deps: AgentDeps, team: TeamConfig, requester: TeamMember, text: str
) -> MeetingDetails:
    members = await deps.team_members(team.team_id)
    now = deps.now().astimezone(team.tz)
    found = await extraction_chain(deps).ainvoke(
        {
            "now": now.strftime("%A %Y-%m-%d %H:%M"),
            "member_names": ", ".join(member.display_name for member in members.values()),
            "group_names": ", ".join([*TEAM_GROUPS, *team.google_groups]),
            "message": text,
        }
    )
    details = MeetingDetails()
    _add_people(details, found, team, requester, members, text)
    if found.duration_minutes and _SAYS_HOW_LONG.search(text):
        if MIN_MINUTES <= found.duration_minutes <= MAX_MINUTES:
            details.duration_minutes = found.duration_minutes
    for name in ("purpose", "description"):
        value = (getattr(found, name) or "").strip()
        if value and is_supported(value, text):
            setattr(details, name, value)
    if found.window_start and found.window_end and _SAYS_WHEN.search(text):
        start, end = _on_the_day_named(found.window_start, found.window_end, text, now)
        _add_window(details, start, end, team, now)
    return details


def _add_people(
    details: MeetingDetails,
    found: ExtractedMeeting,
    team: TeamConfig,
    requester: TeamMember,
    members: dict[str, TeamMember],
    text: str,
) -> None:
    people: set[str] = set()
    for name in found.participants:
        if not is_quoted(name, text):
            continue  # The model made this person up.
        if member := find_member(name, members):
            people.add(member.member_id)
        else:
            details.unknown_people.append(name)
    group = (found.group or "").strip().casefold()
    if group and is_quoted(group, text):
        groups = {name.casefold(): address for name, address in team.google_groups.items()}
        details.google_group = groups.get(group)
        roles = TEAM_GROUPS.get(group, ())
        people |= {member.member_id for member in members.values() if member.role in roles}
    if people - {requester.member_id} or details.google_group:
        people.add(requester.member_id)
        details.participant_ids = [member_id for member_id in members if member_id in people]


def _on_the_day_named(
    start: datetime, end: datetime, text: str, now: datetime
) -> tuple[datetime, datetime]:
    """Models miscount days. If the person named one weekday and it is not in the window, move the
    window to the next such day, at the same time of day."""
    named = [number for number, name in enumerate(_WEEKDAYS) if name.search(text)]
    days = max((end.date() - start.date()).days, 0)
    if len(named) != 1 or days >= 6:
        return start, end
    if any((start.weekday() + offset) % 7 == named[0] for offset in range(days + 1)):
        return start, end
    day = now.date() + timedelta(days=(named[0] - now.weekday()) % 7 or 7)
    shift = day - start.date()
    return start + shift, end + shift


def _add_window(
    details: MeetingDetails, start: datetime, end: datetime, team: TeamConfig, now: datetime
) -> None:
    """Times are local, as the prompt asks. Models often add a "Z" anyway, which is ignored."""
    start, end = (moment.replace(tzinfo=team.tz) for moment in (start, end))
    length = timedelta(minutes=details.duration_minutes or MIN_MINUTES)
    if end <= start:  # "At 3pm" is a moment, so make room for the meeting.
        end = start + length
    if end <= now:
        details.problem = "a time that is not in the past"
    elif end - start < length:
        details.problem = "a time window that is long enough for the meeting"
    else:
        details.window = TimeSlot(start=start, end=end)
