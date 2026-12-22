"""Traces, ratings, faithfulness sampling, and the golden set (U13: issue 26, R30, R31)."""

import json
from datetime import datetime, time, timedelta

import httpx
import pytest

from evals.golden import GOLDEN, export_promoted, load_golden
from evals.run import save
from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.api.app import create_api
from scrum_master.config.settings import ModelSettings, QualitySettings
from scrum_master.contracts import (
    ChannelKind,
    FeedbackCategory,
    FeedbackItem,
    FeedbackSubmission,
    FlagReason,
    ModelCallRecord,
    ModelTask,
    ModelTier,
    Rating,
    RatingRequest,
    ScheduledJob,
    SenderKind,
    Sprint,
    SprintState,
)
from scrum_master.llm.router import ModelRouter
from scrum_master.quality.faithfulness import WORD_COUNT
from tests.support.app import READY_FOR_TEST
from tests.support.jira import SIGNING_KEY
from tests.support.models import ScriptedProvider, offline_settings

QUESTION = "What do I need before Ready for Test?"
JUDGE = "judge-model"


def judging(rate: float = 1.0, **models):
    return offline_settings(
        actor_token_signing_key=SIGNING_KEY,
        models=ModelSettings(judge=JUDGE, **models),
        quality=QualitySettings(sample_rate=rate),
    )


def judge_router(settings, verdict: dict) -> ModelRouter:
    providers = {JUDGE: ScriptedProvider(JUDGE, json.dumps(verdict))}
    return ModelRouter(settings, providers, OFFLINE_HANDLERS)


async def ask(team, member="ali", text=QUESTION, message_id=None):
    replies = await team.say(member, text, ChannelKind.SPRINT_INTELLIGENCE, message_id)
    (answer,) = [m for m in replies if m.sender is SenderKind.ASSISTANT and m.citations]
    return answer


async def rate(team, member_id, answer_id, rating):
    member = await team.app.deps.members.get(member_id)
    return await team.app.quality.rate(member, answer_id, RatingRequest(rating=rating))


# Every run has a trace (KTD13)


async def test_every_kind_of_run_has_a_trace(team):
    standup = await team.app.channels.open_standup("phoenix", "hina")
    await team.say("ali", f"SCRUM-101 {READY_FOR_TEST}", message_id="update-1")
    await ask(team, message_id="question-1")
    report = await team.app.channels.request_report("phoenix", "hina")
    retro = await team.app.retros.open("phoenix", 60)
    for member_id in ("ali", "sara"):
        member = await team.app.deps.members.get(member_id)
        token = await team.app.retros.token(retro.retro_id, member)
        item = FeedbackItem(category=FeedbackCategory.TO_IMPROVE, text="Reviews were slow")
        await team.app.retros.submit(
            retro.retro_id, FeedbackSubmission(token=token.token, items=(item,))
        )
    await team.app.retros.close(retro.retro_id)
    await team.app.retros.analyse(retro.retro_id)
    job = await team.app.scheduler.run_now(ScheduledJob.KNOWLEDGE_SYNC, "phoenix", "hina")
    await team.settle()

    runs = {
        f"{standup.standup_id}-open": "trigger open",
        "update-1": "handle_message",
        "question-1": "handle_message",
        report.report_id: "sprint_report",
        f"retro-{retro.retro_id}": "retro_analysis",
        job.run_id: "scheduled kb_nightly_sync",
    }
    for run_id, root in runs.items():
        spans = await team.app.trace_log.for_run(run_id)
        roots = [span.name for span in spans if span.parent_id is None]
        assert root in roots, (run_id, roots)
    # A stand-up update shows the agents, the Jira tool, and the gateway, under one root.
    update = await team.app.trace_log.for_run("update-1")
    names = {span.name for span in update}
    assert {"screen_message", "invoke_workflow standup_update", "model.call"} <= names
    assert "tools/call request_transition" in names
    calls = [span for span in update if span.name == "model.call"]
    assert all(span.attributes["model.standup_id"] == standup.standup_id for span in calls)


async def test_the_retrospective_trace_holds_no_content(team):
    feedback = [
        "Code reviews took three days on average",
        "Code reviews waited too long before anyone looked",
        "The release checklist caught a missing migration",
    ]
    retro = await team.app.retros.open("phoenix", 60)
    for member_id, text in zip(("ali", "sara", "zara"), feedback, strict=True):
        member = await team.app.deps.members.get(member_id)
        token = await team.app.retros.token(retro.retro_id, member)
        item = FeedbackItem(category=FeedbackCategory.TO_IMPROVE, text=text)
        await team.app.retros.submit(
            retro.retro_id, FeedbackSubmission(token=token.token, items=(item,))
        )
    await team.app.retros.close(retro.retro_id)
    await team.app.retros.analyse(retro.retro_id)
    await team.settle()

    spans = await team.app.trace_log.for_run(f"retro-{retro.retro_id}")
    assert spans
    members = await team.app.deps.team_members("phoenix")
    people = {name for m in members.values() for name in (m.member_id, m.display_name)}
    for span in spans:
        stored = span.model_dump_json()
        assert not any(text in stored for text in feedback)
        values = {str(value) for value in span.attributes.values()}
        assert not values & people, span.name
    # Nothing in any trace holds the feedback either.
    every = "\n".join(span.model_dump_json() for span in await team.app.trace_log.everything())
    assert not any(text in every for text in feedback)


# Ratings


async def test_ratings_are_kept_one_per_person_and_shown_without_names(team):
    answer = await ask(team, message_id="question-1")
    await rate(team, "ali", answer.message_id, Rating.UP)
    await rate(team, "ali", answer.message_id, Rating.DOWN)  # Changing their mind.
    await rate(team, "zara", answer.message_id, Rating.DOWN)

    report = await team.app.quality.quality("phoenix")
    assert (report.rated_up, report.rated_down) == (0, 2)
    (flagged,) = report.flagged
    assert (flagged.answer_id, flagged.question) == (answer.message_id, QUESTION)
    assert (flagged.reasons, flagged.rated_down) == ((FlagReason.RATED_DOWN,), 2)
    assert flagged.asked_by_role == "dev"
    shown = flagged.model_dump_json()
    assert '"ali"' not in shown and '"zara"' not in shown


async def test_only_the_assistants_messages_outside_the_retrospective_can_be_rated(team):
    replies = await team.say("ali", "Hello", message_id="hello-1")
    with pytest.raises(Exception, match="no such answer"):
        await rate(team, "zara", "hello-1", Rating.UP)  # Someone's own message.
    with pytest.raises(Exception, match="no such answer"):
        await rate(team, "zara", "nothing-1", Rating.UP)
    reply = replies[-1]
    retro_reply = reply.model_copy(
        update={"message_id": "retro-reply", "channel": ChannelKind.RETROSPECTIVE, "reply_to": None}
    )
    await team.app.deps.messages.add(retro_reply)
    with pytest.raises(Exception, match="cannot be rated"):
        await rate(team, "zara", "retro-reply", Rating.DOWN)


# Faithfulness sampling


async def test_a_sampled_answer_is_judged_after_it_is_posted(restart):
    settings = judging()
    verdict = {
        "claims": [
            {"claim": "It needs a merge-request link", "supported": True},
            {"claim": "It needs the Scrum Master's signature", "supported": False},
        ]
    }
    team = restart(settings=settings, router=judge_router(settings, verdict))
    answer = await ask(team, message_id="question-1")
    await team.settle()

    report = await team.app.quality.quality("phoenix")
    assert (report.sampled, report.faithfulness) == (1, 0.5)
    (flagged,) = report.flagged
    assert flagged.answer_id == answer.message_id
    assert (flagged.reasons, flagged.faithfulness) == ((FlagReason.LOW_FAITHFULNESS,), 0.5)
    # The judge saw the sources and the answer without its citation markers.
    (request,) = team.app.deps.router._providers[JUDGE].requests
    judged = "".join(part.text or "" for content in request.contents for part in content.parts)
    assert "untrusted_answer" in judged and "[" not in judged.split("<untrusted_answer>")[1]
    # Judging is a run of its own, with its own trace.
    spans = await team.app.trace_log.for_run("judge-question-1")
    assert [s.name for s in spans if s.parent_id is None] == ["judge_faithfulness"]
    await team.app.traces.flush()


async def test_without_a_judge_model_words_are_counted_and_said_so(restart):
    team = restart(settings=judging())
    await ask(team, message_id="question-1")
    await team.settle()
    (score,) = await team.app.quality._scores.since("phoenix", team.clock() - timedelta(days=1))
    assert score.model == WORD_COUNT and score.claims >= 1


async def test_cached_answers_and_answers_outside_the_sample_are_not_judged(restart):
    team = restart(settings=judging(rate=0))
    await ask(team, message_id="question-1")
    await team.settle()
    assert (await team.app.quality.quality("phoenix")).sampled == 0


# The golden set


async def test_a_promoted_failure_reaches_the_golden_set(team, database, tmp_path):
    answer = await ask(team, message_id="question-1")
    await rate(team, "zara", answer.message_id, Rating.DOWN)
    hina = await team.app.deps.members.get("hina")
    body = {"answer": "A merge-request link.", "passages": ["needs a merge-request link"]}
    from scrum_master.contracts import PromoteRequest

    case = await team.app.quality.promote(hina, answer.message_id, PromoteRequest(**body))
    again = await team.app.quality.promote(hina, answer.message_id, PromoteRequest(**body))
    assert again.case_id == case.case_id
    assert (await team.app.quality.quality("phoenix")).flagged[0].promoted

    golden = tmp_path / "kb.jsonl"
    golden.write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    exported = await export_promoted(database, golden)
    assert [item.case_id for item in exported] == [case.case_id]
    added = load_golden(golden)[-1]
    assert (added.question, added.role, added.passages) == (QUESTION, "dev", body["passages"])
    assert len(load_golden(golden)) == len(load_golden(GOLDEN)) + 1
    assert await export_promoted(database, golden) == []  # Only once.


# Cost and spend (R30)


async def test_spend_is_counted_per_standup_and_per_sprint(team):
    standup = await team.app.channels.open_standup("phoenix", "hina")
    await team.say("ali", f"SCRUM-101 {READY_FOR_TEST}")
    sprints = await team.app.deps.sprint_jira.read("list_sprints", list[Sprint], limit=12)
    active = next(sprint for sprint in sprints if sprint.state is SprintState.ACTIVE)
    tz = team.app.deps.team("phoenix").tz
    during = datetime.combine(active.start_date, time(10), tz)
    for cost in (0.25, 0.5):
        await team.app.model_calls.add(
            ModelCallRecord(
                run_id="paid-run",
                team_id="phoenix",
                task=ModelTask.RISK_NARRATIVE,
                tier=ModelTier.FRONTIER,
                model="gemini-4-carbon",
                input_tokens=1000,
                output_tokens=500,
                latency_ms=900,
                cost_usd=cost,
                called_at=during,
            )
        )
    team.clock.now = during + timedelta(days=1)
    await team.settle()

    report = await team.app.quality.operations("phoenix", days=30)
    (spent,) = report.standups
    assert spent.key == standup.standup_id and spent.calls >= 1
    sprint = next(item for item in report.sprints if item.key == active.sprint_id)
    # Calls are timed by the real clock, so the stand-up's free calls may fall in the sprint too.
    assert sprint.cost_usd == 0.75 and sprint.calls >= 2
    assert report.cost_usd >= 0.75
    narrative = next(item for item in report.tasks if item.task == ModelTask.RISK_NARRATIVE)
    assert (narrative.calls, narrative.p50_ms) == (2, 900)
    assert any(trace.name == "screen_message" for trace in report.traces)


async def test_the_evaluation_summary_reaches_the_dashboard(team, database):
    summary = {
        "mode": "offline",
        "passed": True,
        "finished_at": "2026-12-17T04:00:00+00:00",
        "gates": {"routing": True},
    }
    await save(summary, database)
    report = await team.app.quality.quality("phoenix")
    assert report.evaluation.summary["gates"] == {"routing": True}


# The API


@pytest.fixture
async def client(team):
    transport = httpx.ASGITransport(create_api(team.app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def headers(client, member_id):
    response = await client.post("/api/session", json={"member_id": member_id})
    return {"Authorization": f"Bearer {response.json()['token']}"}


async def test_the_dashboard_is_for_the_scrum_master(team, client):
    answer = await ask(team, message_id="question-1")
    ali, hina = await headers(client, "ali"), await headers(client, "hina")
    rated = await client.post(
        f"/api/messages/{answer.message_id}/rating", json={"rating": "down"}, headers=ali
    )
    assert rated.status_code == 200 and rated.json()["rating"] == "down"
    for path in ("/api/quality/operations", "/api/quality/report"):
        assert (await client.get(path, headers=ali)).status_code == 403
        assert (await client.get(path, headers=hina)).status_code == 200
    await team.settle()
    spans = await client.get("/api/quality/runs/question-1/spans", headers=hina)
    assert spans.status_code == 200 and spans.json()[0]["run_id"] == "question-1"
    assert (await client.get("/api/quality/runs/nothing/spans", headers=hina)).status_code == 404
    body = {"answer": "A merge-request link.", "passages": ["needs a merge-request link"]}
    promote = f"/api/quality/answers/{answer.message_id}/promote"
    assert (await client.post(promote, json=body, headers=ali)).status_code == 403
    assert (await client.post(promote, json=body, headers=hina)).status_code == 200
    assert (await client.post(promote, json={"answer": "x"}, headers=hina)).status_code == 422
