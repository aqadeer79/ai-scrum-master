"""What models return is checked against what the person wrote (U5, U6)."""

import json
from datetime import datetime

import pytest

from scrum_master.agents.grounding import is_quoted, is_supported, mentions
from scrum_master.agents.meeting.extraction import extract as extract_meeting
from scrum_master.agents.standup.extraction import extract as extract_standup
from scrum_master.contracts import ModelTask, QaResult, Standup, TicketStatus
from scrum_master.llm.router import ModelRouter
from tests.support.models import offline_settings


@pytest.fixture
def read(restart, jira, clock):
    """Extract from `text` with a model that answers `answer`."""

    async def run(kind: str, member_id: str, text: str, answer: dict):
        handler = {
            ModelTask.STANDUP_EXTRACTION: lambda _: json.dumps(answer),
            ModelTask.MEETING_EXTRACTION: lambda _: json.dumps(answer),
        }
        deps = restart(router=ModelRouter(offline_settings(), {}, handler)).app.deps
        member = await deps.members.get(member_id)
        if kind == "meeting":
            return await extract_meeting(deps, deps.team("phoenix"), member, text)
        tickets = await jira.backend.get_sprint_issues("sprint-14")
        standup = Standup(
            team_id="phoenix", opened_at=clock(), closes_at=clock(), tickets=tuple(tickets)
        )
        return await extract_standup(deps, standup, member, "message-1", text)

    return run


def test_values_must_appear_as_written():
    assert is_quoted("1.4.2", "It is in build 1.4.2.")
    assert not is_quoted("1.4", "It is in build 1.4.2") and not is_quoted("", "anything")


def test_notes_may_be_shortened_but_not_invented():
    text = "I tried guest checkout and signed-in checkout on two browsers"
    assert is_supported("tried guest and signed-in checkout", text)
    assert not is_supported("all regression tests are green", text)


def test_tickets_can_be_described_but_not_guessed():
    assert mentions("Export orders to CSV", "stuck on the CSV export")
    assert mentions("Remember the last search", "the recent searches one")
    assert not mentions("Fix the login redirect", "I'll be off tomorrow and Monday")


async def test_a_described_ticket_is_kept_and_a_guessed_one_is_not(read):
    answer = {
        "updates": [
            {"issue_key": "DFR-12", "progress": "stuck on the CSV export"},
            {"issue_key": "DFR-103", "progress": "Done", "intended_status": "Done"},
            {"issue_key": "N/A", "progress": "stuck"},
        ]
    }
    drafts = await read("standup", "zara", "I am stuck on the CSV export", answer)
    assert [draft.update.issue_key for draft in drafts.tickets] == ["DFR-12"]


async def test_placeholders_are_not_blockers(read):
    item = {"issue_key": "DFR-101", "progress": "half done", "testing_notes": "half done"}
    item |= {f"blocker_{name}": "none" for name in ("description", "impact", "resolution")}
    drafts = await read("standup", "ali", "DFR-101 is half done", {"updates": [item]})
    (draft,) = drafts.tickets
    assert draft.blocker == {} and draft.resolution is None


async def test_words_about_a_blocker_are_not_testing_evidence(read):
    item = {
        "issue_key": "DFR-12",
        "progress": "keys are missing",
        "testing_notes": "cannot test exports",
        "blocker_description": "keys are missing",
    }
    text = "DFR-12: keys are missing so I cannot test exports"
    drafts = await read("standup", "zara", text, {"updates": [item]})
    assert drafts.tickets[0].update.evidence.testing_notes is None


async def test_qa_starting_a_test_becomes_the_qa_owner(read):
    item = {"issue_key": "DFR-96", "progress": "testing it now", "intended_status": "In Test"}
    drafts = await read("standup", "sara", "DFR-96: testing it now", {"updates": [item]})
    assert drafts.tickets[0].update.evidence.qa_owner == "sara"


async def test_a_qa_result_must_be_stated(read):
    item = {"issue_key": "DFR-98", "progress": "looks fine", "qa_result": "passed"}
    silent = await read("standup", "sara", "DFR-98 looks fine", {"updates": [item]})
    stated = await read("standup", "sara", "DFR-98 passed QA", {"updates": [item]})
    assert silent.tickets[0].update.evidence.qa_result is None
    assert stated.tickets[0].update.evidence.qa_result is QaResult.PASSED


async def test_an_absence_in_the_past_or_out_of_order_is_ignored(read):
    for days in (("2026-12-08", "2026-12-09"), ("2026-12-27", "2026-12-25")):
        answer = {"away_from": days[0], "away_until": days[1]}
        assert (await read("standup", "ali", "I am away", answer)).absence is None


async def test_starting_a_ticket_counts_as_the_work_start_note(read):
    item = {"issue_key": "DFR-94", "progress": "starting the delivery dates"}
    item["intended_status"] = TicketStatus.IN_DEVELOPMENT
    drafts = await read("standup", "ali", "starting the delivery dates", {"updates": [item]})
    assert drafts.tickets[0].update.evidence.work_start_note == "starting the delivery dates"


MEETING = {
    "participants": ["Sara"],
    "duration_minutes": 30,
    "purpose": "the release",
    "description": "rollback steps",
    "window_start": "2026-12-25T12:00:00Z",
    "window_end": "2026-12-25T23:59:00Z",
}
ASKED = "Meet Sara for 30 minutes tomorrow afternoon about the release and rollback steps"


async def test_meeting_times_are_local_whatever_the_model_appends(read):
    details = await read("meeting", "ali", ASKED, MEETING)
    assert details.missing == [] and details.participant_ids == ["ali", "sara"]
    assert details.window.start.isoformat() == "2026-12-25T12:00:00+05:00"


async def test_a_moment_becomes_a_window_that_fits_the_meeting(read):
    answer = MEETING | {"window_start": "2026-12-24T15:00:00", "window_end": "2026-12-24T15:00:00"}
    details = await read("meeting", "ali", ASKED.replace("tomorrow afternoon", "3pm"), answer)
    assert details.window.end - details.window.start == datetime(1, 1, 1, 0, 30) - datetime.min


async def test_invented_meeting_details_are_asked_for_instead(read):
    details = await read("meeting", "ali", "Set up a call with Sara", MEETING)
    assert details.participant_ids == ["ali", "sara"]
    assert len(details.missing) == 4


async def test_people_outside_the_team_are_queried_and_invented_people_dropped(read):
    answer = MEETING | {"participants": ["Bob", "Zara"]}
    details = await read("meeting", "ali", ASKED.replace("Sara", "Bob"), answer)
    assert details.unknown_people == ["Bob"] and "Bob" in details.missing[0]


@pytest.mark.parametrize(
    ("window", "problem"),
    [
        (("2026-12-23T09:00:00", "2026-12-23T12:00:00"), "past"),
        (("2026-12-25T09:00:00", "2026-12-25T09:10:00"), "long enough"),
    ],
)
async def test_an_impossible_window_is_explained(read, window, problem):
    answer = MEETING | {"window_start": window[0], "window_end": window[1]}
    details = await read("meeting", "ali", ASKED, answer)
    assert problem in details.missing[0]


EVIDENCE = "MR https://ready.example.com/mr/7, build 1.4.2, testing notes: checked guest checkout"


@pytest.mark.parametrize(
    ("said", "moves"),
    [
        ("Worked on this ticket.", False),
        ("Added the details.", False),
        ("Ready to be tested.", True),
        ("Can we move it?", True),
        ("Handed over to QA.", True),
        ("This is for testing now.", True),
        ("Finished it.", True),
    ],
)
async def test_evidence_alone_does_not_ask_for_a_move(read, said, moves):
    item = {
        "issue_key": "DFR-101",
        "progress": said,
        "intended_status": "Ready for Test",
        "merge_request_url": "https://ready.example.com/mr/7",
        "build_version": "1.4.2",
        "testing_notes": "checked guest checkout",
    }
    text = f"DFR-101: {said} {EVIDENCE}"
    (draft,) = (await read("standup", "ali", text, {"updates": [item]})).tickets
    assert draft.update.intended_status == (TicketStatus.READY_FOR_TEST if moves else None)
    assert draft.update.evidence.build_version == "1.4.2"  # Kept either way.


@pytest.mark.parametrize(
    ("said", "start", "end", "expected"),
    [
        ("on Wednesday", "2026-12-27T00:00", "2026-12-27T23:59", "2026-12-30T00:00"),
        ("on Wednesday at 3pm", "2026-12-29T15:00", "2026-12-29T15:30", "2026-12-30T15:00"),
        ("on Wednesday", "2026-12-30T00:00", "2026-12-30T23:59", "2026-12-30T00:00"),
        ("next Wednesday", "2027-01-06T00:00", "2027-01-06T23:59", "2027-01-06T00:00"),
        ("by Wednesday", "2026-12-28T00:00", "2026-12-30T23:59", "2026-12-28T00:00"),
        ("on Monday or Tuesday", "2026-12-31T00:00", "2026-12-31T23:59", "2026-12-31T00:00"),
        ("tomorrow", "2026-12-25T00:00", "2026-12-25T23:59", "2026-12-25T00:00"),
    ],
)
async def test_a_named_weekday_is_counted_by_code(read, said, start, end, expected):
    """The tests' day is Thursday 2026-12-24."""
    answer = {"participants": ["Ali"], "window_start": start, "window_end": end}
    details = await read("meeting", "sara", f"Schedule a meeting with Ali {said}", answer)
    assert details.window.start.strftime("%Y-%m-%dT%H:%M") == expected
