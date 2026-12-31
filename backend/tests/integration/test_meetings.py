"""Meetings from request to invitation, on the offline calendar (U6)."""

import asyncio
from datetime import timedelta

import pytest

from scrum_master.calendar import FakeCalendar
from scrum_master.channels.base import ConflictError
from scrum_master.contracts import AuditOutcome, MeetingStatus, PromptKind, TeamConfig
from tests.support.models import offline_settings

TOMORROW = "Friday 25 December"
REQUEST = (
    "Schedule a 30 minute meeting with Sara tomorrow about the release plan. "
    "We will discuss the dates."
)


class CountingCalendar(FakeCalendar):
    """Counts look-ups, and can have people who keep their calendar private."""

    def __init__(self, *, private=(), **options):
        super().__init__(offline_settings().teams[0].tz, **options)
        self.private = private
        self.lookups = 0

    async def free_busy(self, emails, window, groups=()):
        self.lookups += 1
        busy = dict(await super().free_busy(emails, window, groups))
        return busy | {email: None for email in emails if email.split("@")[0] in self.private}


async def ask_for_slots(team, text=REQUEST):
    (offer,) = await team.say("ali", text)
    assert offer.prompt.kind is PromptKind.SLOT_SELECTION, offer.text
    return offer


async def test_up_to_three_times_are_offered_in_order(team):
    offer = await ask_for_slots(team)
    # Ali is busy from 10 to 11, and Sara from 11 to 12.
    assert [option.label for option in offer.prompt.options] == [
        f"{TOMORROW}, 09:00–09:30",
        f"{TOMORROW}, 09:30–10:00",
        f"{TOMORROW}, 12:00–12:30",
        "None of these",
    ]
    assert team.calendar.events == {}


async def test_choosing_a_time_books_one_meeting_with_a_link(team):
    offer = await ask_for_slots(team)
    (reply,) = await team.answer("ali", offer.prompt, "2")
    (event,) = team.calendar.events.values()
    assert event["attendees"] == ("ali@phoenix.example.com", "sara@phoenix.example.com")
    assert event["slot"].start.hour == 9 and event["slot"].start.minute == 30
    assert "https://meet.example.com/" in reply.text

    entries = await team.app.audit_log.list(action_id=reply.audit_ids[0])
    assert [entry.outcome for entry in entries] == [AuditOutcome.STARTED, AuditOutcome.SUCCEEDED]
    assert entries[0].requested_by == "ali" and entries[0].policy.clause_id == "GP-11"
    request = await team.app.deps.meetings.get(entries[0].target.removeprefix("meeting:"))
    assert request.status is MeetingStatus.BOOKED and request.meet_link in reply.text


async def test_missing_details_cause_one_question_and_no_calendar_call(restart):
    calendar = CountingCalendar()
    team = restart(calendar=calendar)
    (question,) = await team.say("ali", "Please schedule a meeting with Sara")
    assert question.prompt.kind is PromptKind.CLARIFICATION
    for detail in ("how long", "what it is for", "discuss", "when"):
        assert detail in question.text
    assert calendar.lookups == 0

    (offer,) = await team.say("ali", "30 minutes tomorrow about the release. We will discuss dates")
    assert offer.prompt.kind is PromptKind.SLOT_SELECTION and calendar.lookups == 1


async def test_an_incomplete_answer_ends_the_request_without_a_calendar_call(restart):
    calendar = CountingCalendar()
    team = restart(calendar=calendar)
    await team.say("ali", "Please schedule a meeting with Sara")
    (reply,) = await team.say("ali", "30 minutes tomorrow")
    assert reply.prompt is None and "what it is for" in reply.text
    assert calendar.lookups == 0


async def test_ae6_without_a_common_time_only_the_conflicting_people_are_named(team):
    (reply,) = await team.say("ali", REQUEST.replace("Sara", "Sara and Zara"))
    assert "have conflicts: Zara." in reply.text and "wider time window" in reply.text
    assert "Sara" not in reply.text and reply.prompt is None
    assert team.calendar.events == {}


async def test_choosing_twice_books_once(team):
    offer = await ask_for_slots(team)
    first, second = await asyncio.gather(
        team.answer("ali", offer.prompt, "1"), team.answer("ali", offer.prompt, "1")
    )
    assert first == second and len(team.calendar.events) == 1
    with pytest.raises(ConflictError):
        await team.answer("ali", offer.prompt, "2")
    assert len(team.calendar.events) == 1


async def test_choosing_none_books_nothing(team):
    offer = await ask_for_slots(team)
    (reply,) = await team.answer("ali", offer.prompt, "none")
    assert "not booked" in reply.text and team.calendar.events == {}


async def test_a_typed_choice_works_too(team):
    await ask_for_slots(team)
    (reply,) = await team.say("ali", "3")
    assert "12:00–12:30" in reply.text and len(team.calendar.events) == 1


async def test_a_time_that_has_passed_is_not_booked(team):
    offer = await ask_for_slots(team)
    team.clock.advance(timedelta(days=1).total_seconds() / 60)
    (reply,) = await team.answer("ali", offer.prompt, "1")
    assert "has passed" in reply.text and team.calendar.events == {}


async def test_the_choice_survives_a_restart(team, restart):
    offer = await ask_for_slots(team)
    team = restart()
    (reply,) = await team.answer("ali", offer.prompt, "1")
    assert "Booked" in reply.text and len(team.calendar.events) == 1


async def test_expired_access_stops_the_search_with_advice(restart):
    team = restart(calendar=CountingCalendar(access_expired=True))
    (reply,) = await team.say("ali", REQUEST)
    assert "not booked anything" in reply.text and "administrator" in reply.text


async def test_access_lost_before_booking_creates_no_event(team):
    offer = await ask_for_slots(team)
    team.calendar.access_expired = True
    (reply,) = await team.answer("ali", offer.prompt, "1")
    assert "could not book" in reply.text and "administrator" in reply.text
    entries = await team.app.audit_log.list(action_id=reply.audit_ids[0])
    assert entries[-1].outcome is AuditOutcome.FAILED
    assert team.calendar.events == {}


async def test_a_private_calendar_is_called_unknown_not_free(restart):
    team = restart(calendar=CountingCalendar(private=("sara",)))
    offer = await ask_for_slots(team)
    assert "Availability unknown for Sara" in offer.text


async def test_unknown_people_are_asked_about(team):
    (question,) = await team.say("ali", "Schedule a 30 minute call tomorrow about the release")
    assert "who should attend" in question.text


async def test_a_google_group_can_be_invited_by_name(restart):
    team = restart()
    leads = {"leads": "leads@phoenix.example.com"}
    config = TeamConfig(
        team_id="phoenix", name="Team Phoenix", timezone="Asia/Karachi", google_groups=leads
    )
    team.app.deps.teams.replace(config)
    offer = await ask_for_slots(team, REQUEST.replace("Sara", "the leads"))
    assert "Availability unknown for leads" in offer.text
    await team.answer("ali", offer.prompt, "1")
    (event,) = team.calendar.events.values()
    assert event["attendees"] == ("ali@phoenix.example.com", "leads@phoenix.example.com")


async def test_someone_whose_address_is_hidden_is_not_invited(team):
    members = team.app.deps.members
    sara = await members.get("sara")
    await members.save(sara.model_copy(update={"email": None}))
    (reply,) = await team.say("ali", REQUEST)
    assert reply.text.startswith("I cannot invite Sara, because Jira hides")
    assert team.calendar.events == {}


async def test_attendance_works_without_an_address(team):
    members = team.app.deps.members
    for name in ("sara", "zara"):
        member = await members.get(name)
        await members.save(member.model_copy(update={"email": None}))
    standup = await team.app.channels.open_standup("phoenix", "hina")
    closed = await team.app.channels.close_standup(standup.standup_id, "hina")
    notes = {a.member_id: a.note for a in closed.attendees}
    assert notes["sara"] == notes["zara"] == "calendar not available"
