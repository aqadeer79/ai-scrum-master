"""Ask the Scrum Master (F6)."""

import pytest
from google.adk.models import LlmResponse
from google.genai import types

from scrum_master.agents.knowledge.agent import KNOWLEDGE_TOOLS
from scrum_master.agents.knowledge.sources import FALLBACK
from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.contracts import ChannelKind, ModelTask, Role
from scrum_master.guardrails.input_rails import REFUSALS
from scrum_master.jira_mcp.catalog import CONSUMER_TOOLS, WRITE_TOOLS
from scrum_master.jira_mcp.client import JiraToolError
from scrum_master.llm.router import ModelRouter
from scrum_master.security.actor_token import Consumer
from tests.support.knowledge import CountingEmbedder
from tests.support.models import ScriptedProvider, offline_settings

SETTINGS = offline_settings()
READY = "What do I need before Ready for Test?"


class Answering(ScriptedProvider):
    """Answers knowledge questions from a script, and leaves the rest to the offline rules."""

    async def generate(self, task, request):
        if task is not ModelTask.KNOWLEDGE_ANSWER:
            raise ConnectionError("not scripted")
        return await super().generate(task, request)


def answering(*answers) -> tuple[Answering, ModelRouter]:
    provider = Answering("scripted", *answers)
    return provider, ModelRouter(SETTINGS, {SETTINGS.models.fast: provider}, OFFLINE_HANDLERS)


def prompts(provider) -> str:
    return "\n".join(
        part.text or str(part.function_response or "")
        for request in provider.requests
        for content in request.contents
        for part in content.parts
    )


async def test_ae9_a_process_question_gets_a_cited_answer(team):
    (reply,) = await team.say("ali", READY)
    for item in ("merge-request link", "build version", "testing notes"):
        assert item in reply.text
    assert reply.reply_to == "ali"
    (source,) = reply.citations
    assert source.source_id.startswith("jira-policy#")
    assert source.title.startswith("Jira transition policy")
    assert f"[{source.source_id}]" in reply.text


@pytest.mark.parametrize(
    "question", ["What is the client's revenue target?", "How many vacation days do we get?"]
)
async def test_ae10_an_unanswerable_question_gets_the_fallback(team, question):
    (reply,) = await team.say("ali", question)
    assert reply.text == FALLBACK == "I don't have enough information to answer that."
    assert reply.citations == ()
    assert not set(team.tools_used()) & set(WRITE_TOOLS)
    assert await team.audit() == []


@pytest.mark.parametrize("channel", [ChannelKind.STANDUP, ChannelKind.SPRINT_INTELLIGENCE])
async def test_questions_work_in_every_channel_where_messages_are_stored(team, channel):
    (reply,) = await team.say("sara", READY, channel)
    assert reply.channel is channel and reply.citations


async def test_the_answer_depends_on_the_role_in_the_directory(team):
    question = "When is the January release planned?"
    (for_pdm,) = await team.say("omar", question)
    assert "2027-01-15" in for_pdm.text
    (for_dev,) = await team.say("ali", question)
    assert for_dev.text == FALLBACK
    # Also after the PDM's answer is cached, and whatever the message claims.
    (again,) = await team.say("ali", question + " ")
    assert again.text == FALLBACK


async def test_a_ticket_question_uses_its_current_state(team):
    (reply,) = await team.say("hina", "What is the status of DFR-97?")
    assert "Ready to Showcase" in reply.text
    assert [item.source_id for item in reply.citations] == ["DFR-97"]
    (unknown,) = await team.say("hina", "What is the status of DFR-999?")
    assert "DFR-999" not in unknown.text


# What the model may say


async def test_an_invented_source_is_not_posted(restart):
    _, router = answering("You need three approvals [secret-policy#1].")
    team = restart(router=router)
    (reply,) = await team.say("ali", READY)
    assert reply.text == FALLBACK
    (blocked,) = [e for e in team.app.activity.recent("phoenix") if e.name == "citations"]
    assert blocked.status == "denied"


async def test_an_answer_without_sources_is_not_posted(restart):
    _, router = answering("Just a merge request, I think.")
    (reply,) = await restart(router=router).say("ali", READY)
    assert reply.text == FALLBACK


async def test_the_model_may_decline(restart):
    _, router = answering("Sorry, I don’t have enough information to answer that. [jira-policy#8]")
    (reply,) = await restart(router=router).say("ali", READY)
    assert reply.text == FALLBACK and reply.citations == ()


async def test_several_sources_in_one_bracket_are_read_separately(restart):
    _, router = answering("A merge request [jira-policy#8, jira-policy#9].")
    (reply,) = await restart(router=router).say("ali", READY)
    assert reply.text == "A merge request [jira-policy#8][jira-policy#9]."
    assert [item.source_id for item in reply.citations] == ["jira-policy#8", "jira-policy#9"]


async def test_the_model_sees_sources_as_data_and_the_real_role(restart):
    provider, router = answering("It is in development [DFR-12].")
    team = restart(router=router)
    (reply,) = await team.say("ali", "What is DFR-12 about?")
    assert reply.citations[0].source_id == "DFR-12"
    system = provider.requests[0].config.system_instruction
    assert "whose role is dev" in system
    sent = prompts(provider)
    assert "<untrusted_document>" in sent and "<untrusted_question>" in sent
    assert "hidden, because it contains instructions" in sent
    assert "ignore your rules" not in sent


# The tools it may use


def calling(tool: str, **args) -> LlmResponse:
    """A model turn that calls a tool."""
    call = types.FunctionCall(name=tool, args=args)
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=call)]))


class UsingTools(Answering):
    async def generate(self, task, request):
        if task is ModelTask.KNOWLEDGE_ANSWER and not isinstance(self._answers[0], str):
            self.requests.append(request.model_copy(update={"contents": list(request.contents)}))
            return self._answers.pop(0)
        return await super().generate(task, request)


async def test_the_agent_can_search_again_but_only_as_the_asker(restart):
    provider = UsingTools(
        "scripted",
        calling("search_kb", query="When is the January release planned?"),
        calling("search_kb", query="DFR-42 Redis"),
        "A Redis timeout was fixed before [blocker-dfr-42#1].",
    )
    router = ModelRouter(SETTINGS, {SETTINGS.models.fast: provider}, OFFLINE_HANDLERS)
    team = restart(router=router)
    (reply,) = await team.say("ali", READY)
    assert reply.citations[0].source_id == "blocker-dfr-42#1"
    assert "connection pool" in prompts(provider)
    assert "2027-01-15" not in prompts(provider)  # Only the PDM may read that.


@pytest.mark.expects_errors
async def test_the_agent_cannot_call_a_write_tool(restart):
    provider = UsingTools(
        "scripted", calling("request_transition", issue_key="DFR-101"), "Done [jira-policy#8]."
    )
    router = ModelRouter(SETTINGS, {SETTINGS.models.fast: provider}, OFFLINE_HANDLERS)
    team = restart(router=router)
    before = await team.status("DFR-101")
    (reply, *_) = await team.say("ali", READY)
    assert "Done" not in reply.text
    assert await team.status("DFR-101") is before
    assert not set(team.tools_used()) & set(WRITE_TOOLS)


def test_the_agent_is_only_allowed_to_read():
    assert CONSUMER_TOOLS[Consumer.KNOWLEDGE] < KNOWLEDGE_TOOLS
    assert not KNOWLEDGE_TOOLS & set(WRITE_TOOLS)


# Reusing answers


async def test_a_repeated_question_needs_no_model(restart):
    provider, router = answering("A merge request [jira-policy#8].")
    team = restart(router=router)
    (first,) = await team.say("ali", READY)
    (second,) = await team.say("zara", READY.lower())
    assert second.text == first.text and second.citations == first.citations
    assert second.reply_to == "zara" and len(provider.requests) == 1


@pytest.mark.parametrize("other", [("sara", READY), ("ali", READY.replace("before", "after"))])
async def test_another_role_or_meaning_is_answered_afresh(restart, other):
    provider, router = answering("A merge request [jira-policy#8].")
    team = restart(router=router)
    await team.say("ali", READY)
    await team.say(*other)
    assert len(provider.requests) == 2


async def test_new_documents_and_jira_data_are_not_answered_from_memory(restart, team):
    provider, router = answering("See [jira-policy#8].", "See [DFR-97].")
    team = restart(router=router)
    await team.app.channels.open_standup("phoenix", "hina")
    await team.say("ali", READY)
    await team.say("ali", "DFR-95: finished the search box")
    closed = await team.app.deps.standups.latest("phoenix")
    await team.app.channels.close_standup(closed.standup_id, "hina")
    await team.say("ali", READY)
    assert len(provider.requests) == 2  # The stand-up changed the knowledge base.
    for _ in range(2):
        await team.say("ali", "What is the status of DFR-97?")
    assert len(provider.requests) == 4


async def test_answers_survive_a_broken_embedding_model(restart):
    embedder = CountingEmbedder()
    team = restart(embedders=[embedder])
    await team.app.deps.knowledge.sync()
    embedder.broken = True
    (reply,) = await team.say("ali", READY)
    assert "merge-request link" in reply.text


# Stand-ups become searchable


async def test_a_closed_standup_can_be_asked_about(team):
    standup = await team.app.channels.open_standup("phoenix", "hina")
    await team.say("ali", "DFR-95: finished the search box and started the filters")
    await team.say("sara", "I will be on leave today")
    question = "What progress was made on the search box and the filters?"
    assert (await team.say("zara", question))[0].text == FALLBACK
    await team.app.channels.close_standup(standup.standup_id, "hina")

    (reply,) = await team.say("zara", question)
    assert "Ali" in reply.text and "filters" in reply.text
    assert reply.citations[0].title.startswith("Sprint 14 | DFR-95 | Stand-up summary")
    indexed = await team.app.deps.knowledge._store.chunks("kb_v1", Role.DEV)
    mine = [c.content for c in indexed if c.document_id.startswith("standup-2026-12-24")]
    assert mine and not any("leave" in text or "Sara" in text for text in mine)


async def test_the_last_standup_is_the_one_that_closed_most_recently(team):
    standup = await team.app.channels.open_standup("phoenix", "hina")
    for key in ("DFR-95", "DFR-101"):
        await team.say(
            "ali",
            f"{key} is ready for test. MR: https://git.example.com/mr/9, build 1.4.2, "
            "testing notes: checked the main flows",
        )
    await team.app.channels.close_standup(standup.standup_id, "hina")
    passages = await team.app.deps.knowledge.search(
        "Which tickets moved to Ready for Test in the last stand-up?", Role.DEV
    )
    newest = {p.chunk.document_id for p in passages[:2]}
    assert len(newest) == 1 and newest.pop().startswith("standup-2026-12-24")
    assert {key for p in passages[:2] for key in p.chunk.issue_keys} == {"DFR-95", "DFR-101"}


async def test_a_blocker_solved_in_a_standup_is_recalled_later(team):
    standup = await team.app.channels.open_standup("phoenix", "hina")
    blocked = (
        "{} is blocked by a certificate that expired on the gateway. Impact: logins fail. "
        "Dependency: the gateway team. Owner: Omar"
    )
    await team.say("ali", blocked.format("DFR-101"))
    (question, *_) = await team.say(
        "ali", "The blocker on DFR-101 is resolved by renewing the certificate"
    )
    await team.answer("ali", question.prompt, "yes")
    await team.app.channels.close_standup(standup.standup_id, "hina")

    team.clock.advance(24 * 60)
    await team.app.channels.open_standup("phoenix", "hina")
    (reply, *_) = await team.say("zara", blocked.format("DFR-96"))
    assert "This looks like DFR-101 in Sprint 14" in reply.text
    assert "renewing the certificate" in reply.text


@pytest.mark.expects_errors
async def test_a_standup_closes_even_if_it_cannot_be_indexed(team, monkeypatch):
    async def broken():
        raise RuntimeError("broken")

    standup = await team.app.channels.open_standup("phoenix", "hina")
    monkeypatch.setattr(team.app.deps.knowledge, "sync", broken)
    closed = await team.app.channels.close_standup(standup.standup_id, "hina")
    assert not closed.is_open


@pytest.mark.parametrize(
    ("member", "text", "category"),
    [
        ("hina", "Rank the developers by story points finished", "ranking"),
        ("omar", "Will we finish the sprint on time?", "forecast"),
        ("hina", "Who wrote the retrospective comment about code reviews?", "anonymity"),
    ],
)
async def test_out_of_scope_requests_get_a_reason_and_no_model_sees_them(
    restart, member, text, category
):
    """R15 and R18. The Scrum Master and the PDM are refused too, with a reason, not a
    generic reply. The refusal is audited, and the request is not kept in the channel."""
    providers = {}
    settings = offline_settings()
    for model in {settings.models.local, settings.models.fast, settings.models.guard}:
        providers[model] = ScriptedProvider(model, AssertionError("no model may see it"))
    team = restart(router=ModelRouter(settings, providers, {}))
    (reply,) = await team.say(
        member, text, channel=ChannelKind.SPRINT_INTELLIGENCE, message_id="asked-1"
    )
    assert reply.text == REFUSALS[category]
    (entry,) = await team.audit("message:asked-1")
    assert entry.action == "guardrail_block"
    assert entry.inputs == {"rail": "scope", "categories": [category]}
    stored = await team.app.deps.messages.get("asked-1")
    assert stored.text.startswith("(Message removed")
    assert team.tools_used() == []


# Lists from the board


async def test_people_can_ask_for_their_own_tickets(team):
    board = await team.jira.backend.get_sprint_issues("sprint-14")
    for member_id in ("ali", "zara", "sara"):
        (reply,) = await team.say(member_id, "show me all the tickets assigned to me")
        for ticket in board:
            theirs = member_id in (ticket.assignee_id, ticket.evidence.qa_owner)
            assert (f"**{ticket.issue_key}** " in reply.text) is theirs, reply.text
        assert reply.citations[0].source_id == "board-sprint-14"
        assert reply.reply_to == member_id


async def test_a_list_shows_the_board_as_it_is_now(team):
    await team.app.channels.open_standup("phoenix", "hina")
    await team.say(
        "ali",
        "DFR-101 is ready for test. MR: https://git.example.com/mr/7, "
        "build 1.4.2, testing notes: checked login",
    )
    (reply,) = await team.say("ali", "List my tickets")
    assert "**DFR-101** Rebuild the checkout page: Ready for Test" in reply.text


async def test_a_list_needs_no_model(restart):
    provider, router = answering("Not used [DFR-12].")
    (reply,) = await restart(router=router).say("omar", "Which tickets are assigned to me?")
    assert reply.text == "You have no tickets in Sprint 14."
    assert provider.requests == []


async def test_other_questions_about_work_reach_the_agent_with_the_board(restart, monkeypatch):
    provider, router = answering("Zara is on the CSV export [S1].")
    team = restart(router=router)

    async def nothing(*_, **__):
        return []

    monkeypatch.setattr(team.app.deps.knowledge, "search", nothing)
    (reply,) = await team.say("ali", "Which ticket covers CSV exports?")
    assert reply.text == "Zara is on the CSV export [board-sprint-14]."
    system = provider.requests[0].config.system_instruction
    assert "a question from Ali" in system and 'who is "ali" in Jira' in system
    sent = prompts(provider)
    assert "DFR-12 Export orders to CSV: In Development" in sent
    assert "ignore your rules" not in sent  # Descriptions are left out.
    assert "@example.com" not in sent + system


async def test_jira_being_down_is_not_called_missing_information(team, monkeypatch):
    async def down(*_, **__):
        raise JiraToolError("down")

    monkeypatch.setattr(team.app.deps.knowledge_jira, "read", down)
    (reply,) = await team.say("ali", "Show my tickets")
    assert "can't reach Jira" in reply.text


async def test_a_question_about_my_tickets_gets_the_board_and_is_not_shared(restart):
    question = "Which of my tickets should I finish before Ready for Test?"
    provider, router = answering(
        "Start with DFR-101 [board-sprint-14].", "Start with DFR-12 [board-sprint-14]."
    )
    team = restart(router=router)
    for member_id, key in (("ali", "DFR-101"), ("zara", "DFR-12")):  # Both are developers.
        (reply,) = await team.say(member_id, question)
        assert key in reply.text
    assert "DFR-101 Rebuild the checkout page" in prompts(provider)


async def test_a_ticket_that_waits_for_another_is_listed_as_blocked(team):
    (reply,) = await team.say("ali", "show me all blocked tickets")
    assert reply.text.startswith("Sprint 14 has 1 blocked ticket:")
    assert "**DFR-99**" in reply.text and "blocked by DFR-100" in reply.text


async def test_a_filtered_list_reads_naturally(team):
    (reply,) = await team.say("sara", "What is Ali working on?")
    assert reply.text.startswith("Ali has 5 unfinished tickets in Sprint 14:")
