import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from scrum_master.calendar import FakeCalendar, GoogleCalendar, create_calendar
from scrum_master.calendar.base import CalendarAccessError, CalendarError
from scrum_master.calendar.google import EVENTS_SCOPE, FREE_BUSY_SCOPE
from scrum_master.calendar.slots import find_slots
from scrum_master.contracts import TeamConfig, TimeSlot
from tests.support.models import offline_settings

TEAM = TeamConfig(team_id="phoenix", name="Team Phoenix", timezone="Asia/Karachi")
NOW = datetime(2026, 12, 17, 8, 0, tzinfo=TEAM.tz)  # A Thursday.
HALF_HOUR = timedelta(minutes=30)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TEAM.tz)


def slot(day: int, start: int, end: int) -> TimeSlot:
    return TimeSlot(start=at(day, start), end=at(day, end))


def starts(search) -> list[tuple[int, int, int]]:
    local = [item.start.astimezone(TEAM.tz) for item in search.slots]
    return [(start.day, start.hour, start.minute) for start in local]


# Slots


def test_the_three_earliest_free_times_are_offered_in_order():
    busy = {"ali": (slot(17, 9, 10),), "sara": (slot(17, 11, 12),)}
    search = find_slots(slot(17, 9, 18), HALF_HOUR, busy, TEAM, NOW)
    assert starts(search) == [(17, 10, 0), (17, 10, 30), (17, 12, 0)]


def test_offered_times_do_not_overlap_each_other():
    search = find_slots(slot(17, 9, 18), timedelta(minutes=45), {"ali": ()}, TEAM, NOW)
    assert starts(search) == [(17, 9, 0), (17, 10, 0), (17, 11, 0)]


def test_past_times_evenings_and_weekends_are_never_offered():
    window = TimeSlot(start=at(17, 0), end=at(21, 11))
    search = find_slots(window, HALF_HOUR, {"ali": ()}, TEAM, now=at(18, 17, 10))
    assert starts(search) == [(18, 17, 30), (21, 9, 0), (21, 9, 30)]


def test_ae6_only_the_people_in_the_way_are_named():
    busy = {"ali": (slot(17, 9, 10),), "zara": (slot(17, 0, 23),), "sara": ()}
    search = find_slots(slot(17, 9, 18), HALF_HOUR, busy, TEAM, NOW)
    assert search.slots == () and search.conflicting == ("zara",)


def test_an_unreadable_calendar_is_reported_not_assumed_free():
    search = find_slots(slot(17, 9, 18), HALF_HOUR, {"ali": (), "guest": None}, TEAM, NOW)
    assert search.slots and search.unknown == ("guest",)


def test_a_window_without_working_hours_blames_nobody():
    search = find_slots(slot(19, 9, 18), HALF_HOUR, {"ali": ()}, TEAM, NOW)
    assert search.slots == () and search.conflicting == ()


# The offline calendar


async def test_the_offline_calendar_books_once_per_request():
    calendar = FakeCalendar(TEAM.tz)
    busy = await calendar.free_busy(["ali@x.example", "guest@x.example"], slot(17, 9, 18))
    assert len(busy["ali@x.example"]) == 2 and busy["guest@x.example"] is None
    when = slot(17, 12, 13)
    first = await calendar.create_event("request-1", "Sync", "", ["ali@x.example"], when)
    again = await calendar.create_event("request-1", "Sync", "", ["ali@x.example"], when)
    assert first == again and first.meet_link and len(calendar.events) == 1


# Google


class GoogleStub:
    def __init__(self, **responses):
        self.requests: list[httpx.Request] = []
        self.scopes: list[str] = []
        self.responses = responses

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            self.scopes.append(parse_qs(request.content.decode())["scope"][0])
            return self.responses.get("token") or httpx.Response(200, json={"access_token": "t"})
        self.requests.append(request)
        name = "freebusy" if request.url.path.endswith("/freeBusy") else request.method.lower()
        return self.responses[name]


def google(stub) -> GoogleCalendar:
    settings = offline_settings(
        google_calendar_client_id="id",
        google_calendar_client_secret="secret",
        google_calendar_refresh_token="refresh",
    )
    return GoogleCalendar(settings, transport=httpx.MockTransport(stub))


async def test_free_busy_keeps_only_times_and_reports_private_calendars():
    stub = GoogleStub(
        freebusy=httpx.Response(
            200,
            json={
                "groups": {"leads@x.example": {"calendars": ["hina@x.example"]}},
                "calendars": {
                    "ali@x.example": {
                        "busy": [
                            {
                                "start": "2026-12-17T05:00:00Z",
                                "end": "2026-12-17T06:00:00Z",
                                "summary": "Private appointment",
                            }
                        ]
                    },
                    "hina@x.example": {"busy": []},
                    "guest@x.example": {"errors": [{"reason": "notFound"}], "busy": []},
                },
            },
        )
    )
    busy = await google(stub).free_busy(
        ["ali@x.example", "guest@x.example", "missing@x.example"],
        slot(17, 9, 18),
        ["leads@x.example"],
    )
    assert busy["ali@x.example"][0].start == datetime(2026, 12, 17, 5, tzinfo=UTC)
    assert busy["hina@x.example"] == ()
    assert busy["guest@x.example"] is None and busy["missing@x.example"] is None
    assert "Private" not in str(busy)
    assert stub.scopes == [FREE_BUSY_SCOPE]


async def test_a_group_that_cannot_be_opened_is_unknown():
    stub = GoogleStub(
        freebusy=httpx.Response(
            200, json={"groups": {"leads@x.example": {"errors": [{"reason": "notFound"}]}}}
        )
    )
    busy = await google(stub).free_busy([], slot(17, 9, 18), ["leads@x.example"])
    assert busy == {"leads@x.example": None}


async def test_an_event_carries_a_meet_link_and_its_own_id():
    event = {"id": "abc123", "hangoutLink": "https://meet.google.com/abc"}
    stub = GoogleStub(post=httpx.Response(200, json=event))
    created = await google(stub).create_event(
        "abc123", "Sync", "About SCRUM-101", ["ali@x.example"], slot(17, 12, 13)
    )
    assert created.meet_link == "https://meet.google.com/abc"
    (request,) = stub.requests
    body = json.loads(request.content)
    assert request.url.params["conferenceDataVersion"] == "1"
    assert body["id"] == "abc123" and body["conferenceData"]["createRequest"]["requestId"]
    assert stub.scopes == [EVENTS_SCOPE]


async def test_repeating_a_booking_returns_the_first_event():
    event = {"id": "abc123", "hangoutLink": "https://meet.google.com/abc"}
    stub = GoogleStub(post=httpx.Response(409), get=httpx.Response(200, json=event))
    created = await google(stub).create_event("abc123", "Sync", "", [], slot(17, 12, 13))
    assert created.event_id == "abc123"
    assert [request.method for request in stub.requests] == ["POST", "GET"]


@pytest.mark.parametrize(
    ("responses", "error", "text"),
    [
        (
            {"token": httpx.Response(400, json={"error": "invalid_grant"})},
            CalendarAccessError,
            "expired",
        ),
        ({"post": httpx.Response(403, json={})}, CalendarAccessError, "refused"),
        ({"post": httpx.Response(500)}, CalendarError, "500"),
        (
            {"post": httpx.Response(403, json={"error": "rateLimitExceeded"})},
            CalendarError,
            "403",
        ),
    ],
)
async def test_failures_say_what_to_do_and_leak_nothing(responses, error, text):
    stub = GoogleStub(**responses)
    with pytest.raises(error, match=text) as caught:
        await google(stub).create_event("abc123", "Sync", "", [], slot(17, 12, 13))
    assert "secret" not in str(caught.value) and "refresh" not in str(caught.value)


def test_the_calendar_is_chosen_from_the_settings():
    assert isinstance(create_calendar(offline_settings()), FakeCalendar)
    with pytest.raises(ValueError, match="refresh token"):
        create_calendar(offline_settings(google_calendar_client_id="id"))
