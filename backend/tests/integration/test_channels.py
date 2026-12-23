"""What the channels promise, whatever the agents say (U5)."""

import pytest

from scrum_master.agents.routing import RECENT_MESSAGES, trim_history
from scrum_master.channels.base import ConflictError, NotAllowedError, NotFoundError
from scrum_master.contracts import (
    ChannelKind,
    ChannelMessage,
    SenderKind,
    StreamEvent,
    TicketStatus,
)
from tests.support.app import READY_FOR_TEST


@pytest.fixture
async def standup(team):
    return await team.app.channels.open_standup("phoenix", "hina")


async def test_retrospective_messages_are_refused_and_never_stored(team):
    with pytest.raises(NotAllowedError, match="nothing was saved"):
        await team.say("ali", "The last sprint was too long", ChannelKind.RETROSPECTIVE)
    assert await team.app.deps.messages.recent("phoenix", ChannelKind.RETROSPECTIVE) == []


async def test_only_the_person_asked_can_answer(team, standup):
    (question,) = await team.say("ali", "SCRUM-101 is ready for test")
    with pytest.raises(NotAllowedError):
        await team.answer("zara", question.prompt, "build 1.0")


async def test_answers_must_be_among_the_choices(team, standup):
    card = (await team.app.deps.messages.recent("phoenix", ChannelKind.STANDUP))[-1]
    with pytest.raises(ConflictError, match="not one of the choices"):
        await team.answer("omar", card.prompt, "approve everything")
    assert await team.status("SCRUM-97") is TicketStatus.READY_TO_SHOWCASE


async def test_unknown_questions_are_not_found(team, standup):
    person = await team.app.deps.members.get("ali")
    with pytest.raises(NotFoundError):
        await team.app.channels.answer(person, "nothing", "yes")


async def test_a_message_id_belongs_to_one_person(team, standup):
    await team.say("ali", "SCRUM-101: almost done", message_id="message-1")
    with pytest.raises(ConflictError):
        await team.say("zara", "SCRUM-12: almost done", message_id="message-1")


async def test_a_question_can_be_dropped(team, standup):
    await team.say("ali", "SCRUM-101 is ready for test")
    (reply,) = await team.say("ali", "Never mind")
    assert "dropped" in reply.text
    (reply,) = await team.say("ali", f"SCRUM-101 {READY_FOR_TEST}")
    assert "moved to Ready for Test" in reply.text


@pytest.mark.parametrize("unrelated", ["What is our definition of done?", "SCRUM-95: going well"])
async def test_an_unrelated_message_does_not_use_up_a_question(team, standup, unrelated):
    await team.say("ali", "SCRUM-101 is ready for test. Build 1.4.2")
    (reply,) = await team.say("ali", unrelated)
    assert "SCRUM-101" not in reply.text
    (reply,) = await team.say(
        "ali", "MR https://git.example.com/mr/7, testing notes: checked login"
    )
    assert "SCRUM-101 moved to Ready for Test" in reply.text


async def test_secrets_never_reach_the_channel_or_the_ticket(team, standup):
    # A made-up key, built from parts so that the secret scan does not find it here.
    text = "SCRUM-101: tested with api_key=sk-" + "abcdefghijklmnopqrstuv"
    await team.say("ali", text, message_id="message-1")
    assert "sk-abc" not in (await team.app.deps.messages.get("message-1")).text
    (comment,) = await team.jira.backend.get_comments("SCRUM-101")
    assert "sk-abc" not in comment.text


async def test_colleagues_can_be_invited_by_email(team):
    (offer,) = await team.say(
        "ali",
        "Schedule a 30 minute meeting with sara@phoenix.example.com tomorrow about the release. "
        "We will discuss dates",
    )
    assert offer.prompt.options


async def test_only_one_standup_is_open_at_a_time(team, standup):
    with pytest.raises(ConflictError, match="already open"):
        await team.app.channels.open_standup("phoenix", "hina")


async def test_listeners_see_messages_and_activity_without_message_text(team, standup):
    with team.app.activity.listen("phoenix") as queue:
        await team.say("ali", f"SCRUM-101 {READY_FOR_TEST}")
        seen: list[StreamEvent] = []
        while not (seen and seen[-1].activity and seen[-1].activity.name == "finished"):
            seen.append(queue.get_nowait())
    messages = [event.message for event in seen if event.message]
    assert [message.sender for message in messages] == [SenderKind.MEMBER, SenderKind.ASSISTANT]
    activity = [event.activity for event in seen if event.activity]
    assert {"step", "tool", "guardrail", "run"} <= {event.kind for event in activity}
    assert "checked login" not in str(activity)


async def test_the_router_sees_a_trimmed_history(team):
    members = await team.app.deps.team_members("phoenix")
    messages = [
        ChannelMessage(
            team_id="phoenix",
            channel=ChannelKind.STANDUP,
            sender=SenderKind.MEMBER,
            member_id="ali",
            text=f"message {number} " + "x" * 1000,
        )
        for number in range(20)
    ]
    history = trim_history(messages, members)
    lines = history.splitlines()
    assert lines[0] == "(12 earlier messages are not shown)" and len(lines) == RECENT_MESSAGES + 1
    assert "message 19" in lines[-1] and len(history) < 3000
