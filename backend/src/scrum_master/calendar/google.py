"""Google Calendar, through its REST API.

Uses one refresh token but asks for a separate, narrower access token for each job: reading
free/busy times cannot change anything, and creating events cannot read free/busy details.
"""

import re
from collections.abc import Sequence
from typing import Any

import httpx

from scrum_master.calendar.base import (
    BusyTimes,
    CalendarAccessError,
    CalendarError,
    MeetingEvent,
)
from scrum_master.config.settings import Settings
from scrum_master.contracts import TimeSlot

TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an address, not a secret
API_URL = "https://www.googleapis.com/calendar/v3"
FREE_BUSY_SCOPE = "https://www.googleapis.com/auth/calendar.freebusy"
EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
MAX_GROUP_MEMBERS = 50


class GoogleCalendar:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._transport = transport

    async def free_busy(
        self, emails: Sequence[str], window: TimeSlot, groups: Sequence[str] = ()
    ) -> BusyTimes:
        body = {
            "timeMin": window.start.isoformat(),
            "timeMax": window.end.isoformat(),
            "groupExpansionMax": MAX_GROUP_MEMBERS,
            "items": [{"id": address} for address in (*emails, *groups)],
        }
        found = (await self._request(FREE_BUSY_SCOPE, "POST", "/freeBusy", json=body)).json()
        calendars = found.get("calendars", {})
        # A group that could not be opened is reported like a person whose calendar is private.
        closed = [name for name in groups if found.get("groups", {}).get(name, {}).get("errors")]
        # Google leaves out addresses it knows nothing about.
        people = dict.fromkeys([*emails, *closed, *(set(calendars) - set(groups))])
        return {person: _busy_times(calendars.get(person)) for person in people}

    async def create_event(
        self,
        request_id: str,
        title: str,
        description: str,
        attendees: Sequence[str],
        slot: TimeSlot,
    ) -> MeetingEvent:
        # Google rejects a second event with the same ID, so a repeat cannot double-book. IDs may
        # only use 0-9 and a-v.
        event_id = re.sub(r"[^0-9a-v]", "", request_id.lower())
        if len(event_id) < 5:
            raise ValueError("request_id is too short to make an event ID")
        body = {
            "id": event_id,
            "summary": title,
            "description": description,
            "start": {"dateTime": slot.start.isoformat()},
            "end": {"dateTime": slot.end.isoformat()},
            "attendees": [{"email": email} for email in attendees],
            "conferenceData": {
                "createRequest": {
                    "requestId": request_id,
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            },
        }
        path = "/calendars/primary/events"
        response = await self._request(
            EVENTS_SCOPE,
            "POST",
            path,
            params={"conferenceDataVersion": 1, "sendUpdates": "all"},
            json=body,
            accept={409},
        )
        if response.status_code == 409:
            response = await self._request(EVENTS_SCOPE, "GET", f"{path}/{event_id}")
        event = response.json()
        return MeetingEvent(event_id=event["id"], meet_link=event.get("hangoutLink"))

    async def _request(
        self, scope: str, method: str, path: str, *, accept: set[int] = frozenset(), **options: Any
    ) -> httpx.Response:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=20) as client:
                token = await self._access_token(client, scope)
                response = await client.request(
                    method, API_URL + path, headers={"Authorization": f"Bearer {token}"}, **options
                )
        except httpx.TransportError as error:
            raise CalendarError("Google Calendar cannot be reached. Try again shortly.") from error
        if response.status_code in (401, 403) and not _is_rate_limit(response):
            raise CalendarAccessError(
                "Google Calendar refused access. Ask an administrator to connect it again."
            )
        if response.is_error and response.status_code not in accept:
            raise CalendarError(
                f"Google Calendar returned an error ({response.status_code}). Try again shortly."
            )
        return response

    async def _access_token(self, client: httpx.AsyncClient, scope: str) -> str:
        settings = self._settings
        response = await client.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": settings.google_calendar_client_id,
                "client_secret": settings.google_calendar_client_secret.get_secret_value(),
                "refresh_token": settings.google_calendar_refresh_token.get_secret_value(),
                "scope": scope,
            },
        )
        if response.status_code in (400, 401, 403):
            raise CalendarAccessError(
                "Google Calendar access has expired. Ask an administrator to connect it again."
            )
        if response.is_error:
            raise CalendarError("Google sign-in is unavailable. Try again shortly.")
        return response.json()["access_token"]


def _busy_times(calendar: dict[str, Any] | None) -> tuple[TimeSlot, ...] | None:
    if calendar is None or calendar.get("errors"):
        return None
    # Only the times are kept, whatever else the answer holds.
    return tuple(TimeSlot(start=item["start"], end=item["end"]) for item in calendar["busy"])


def _is_rate_limit(response: httpx.Response) -> bool:
    return "rateLimitExceeded" in response.text or "RATE_LIMIT" in response.text
