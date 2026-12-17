import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from scrum_master.contracts import AnswerFeedback, MeetingRequest, Role, TeamMember
from scrum_master.db.models import Base, RetroBase, RetroTokenRow
from scrum_master.db.repositories import (
    FeedbackRepository,
    MeetingRequestRepository,
    MemberRepository,
    RetroTokenStore,
)


async def test_members_round_trip_and_update(database):
    members = MemberRepository(database.sessions)
    ali = TeamMember(
        member_id="ali", team_id="phoenix", display_name="Ali", email="a@example.com", role="dev"
    )
    await members.save(ali)
    assert await members.get("ali") == ali
    await members.save(ali.model_copy(update={"role": Role.QA}))
    assert [m.role for m in await members.list_for_team("phoenix")] == [Role.QA]
    assert await members.get("nobody") is None


async def test_meeting_requests_round_trip(database):
    meetings = MeetingRequestRepository(database.sessions)
    start = datetime(2026, 12, 17, 14, 0, tzinfo=timezone(timedelta(hours=5)))
    request = MeetingRequest(
        team_id="phoenix",
        requested_by="ali",
        distribution_list="phoenix-devs",
        duration_minutes=30,
        purpose="Sync",
        description="Redis timeout",
        window={"start": start, "end": start + timedelta(hours=3)},
    )
    await meetings.save(request)
    assert await meetings.get(request.request_id) == request


async def test_feedback_round_trip(database):
    feedback = FeedbackRepository(database.sessions)
    entry = AnswerFeedback(message_id="m1", member_id="ali", rating="down", comment="Wrong doc")
    await feedback.add(entry)
    assert await feedback.list_for_message("m1") == [entry]


async def test_retro_tokens_are_single_use_and_bound_to_a_retro(database):
    store = RetroTokenStore(database.retro_sessions)
    token, _ = await store.issue("retro-1", 2)
    assert not await store.redeem("retro-2", token)
    assert not await store.redeem("retro-1", "made-up")
    results = await asyncio.gather(*(store.redeem("retro-1", token) for _ in range(5)))
    assert sorted(results) == [False] * 4 + [True]


async def test_retro_token_store_reveals_nothing_about_people(database):
    assert set(RetroTokenRow.__table__.columns.keys()) == {"token_hash", "retro_id"}
    assert not set(RetroBase.metadata.tables) & set(Base.metadata.tables)
    tokens = await RetroTokenStore(database.retro_sessions).issue("retro-1", 1)
    async with database.retro_sessions() as session:
        assert (await session.scalars(select(RetroTokenRow.token_hash))).all() != tokens
