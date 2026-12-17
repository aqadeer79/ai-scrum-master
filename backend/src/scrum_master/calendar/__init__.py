"""Google Calendar interface (U6)."""

from scrum_master.calendar.base import CalendarClient
from scrum_master.calendar.fake import FakeCalendar
from scrum_master.calendar.google import GoogleCalendar
from scrum_master.config.settings import Settings


def create_calendar(settings: Settings) -> CalendarClient:
    credentials = (
        settings.google_calendar_client_id,
        settings.google_calendar_client_secret,
        settings.google_calendar_refresh_token,
    )
    if all(credentials):
        return GoogleCalendar(settings)
    if any(credentials):
        raise ValueError("Google Calendar needs a client ID, a client secret, and a refresh token")
    return FakeCalendar(settings.teams[0].tz)
