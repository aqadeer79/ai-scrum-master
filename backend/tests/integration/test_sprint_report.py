"""Sprint intelligence (U9, F4, AE8): the parallel report workflow in the whole application."""

import asyncio
import json
import re

import pytest
from google.adk.models import LlmRequest, LlmResponse
from google.genai import types

from scrum_master.agents.diagrams import MODULE, render_all
from scrum_master.agents.knowledge.agent import REPORT_TOOL, build_knowledge_agent
from scrum_master.agents.knowledge.sources import Sources
from scrum_master.agents.offline import OFFLINE_HANDLERS, explain_metrics, write_sprint_report
from scrum_master.agents.sprint.checks import COMPARISON, FORECAST, JUDGEMENT
from scrum_master.channels.base import ConflictError, NotFoundError
from scrum_master.contracts import (
    AuditOutcome,
    ChannelKind,
    ModelTask,
    WrittenBy,
)
from scrum_master.llm.router import ModelRouter
from tests.support.models import offline_settings

ANALYSIS, WRITER = ModelTask.SPRINT_ANALYSIS, ModelTask.RISK_NARRATIVE
FORECASTING = json.dumps(
    {"summary": "Sprint 14 will finish 43 story points [c2].", "risks": ["DFR-100 [c4]."]}
)


def prompt_text(request: LlmRequest) -> str:
    texts = [part.text or "" for content in request.contents for part in content.parts or ()]
    return "\n\n".join([str(request.config.system_instruction or ""), *texts])


class ReportModel:
    """Answers like the offline rules, unless given answers, and records when it was busy."""

    def __init__(
        self,
        model: str,
        *,
        delay: float = 0,
        writer: list[str] = (),
        analysts: dict[str, str] | None = None,
    ) -> None:
        self.model = model
        self.delay = delay
        self.writer = list(writer)
        # Analysts finish in any order, so their answers go by the facts they were given.
        self.analysts = analysts or {}
        self.prompts: dict[ModelTask, list[str]] = {ANALYSIS: [], WRITER: []}
        self.busy: list[tuple[ModelTask, float, float]] = []
        self.running = self.most_at_once = 0

    async def generate(self, task: ModelTask, request: LlmRequest) -> LlmResponse:
        prompt = prompt_text(request)
        self.prompts[task].append(prompt)
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        started = asyncio.get_running_loop().time()
        await asyncio.sleep(self.delay)
        self.running -= 1
        self.busy.append((task, started, asyncio.get_running_loop().time()))
        if task is WRITER:
            answer = self.writer.pop(0) if self.writer else write_sprint_report(prompt)
        else:
            group = re.search(r"^\[([vcdw])\d+\]", prompt, re.MULTILINE)[1]
            answer = self.analysts.get(group) or explain_metrics(prompt)
        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=answer)]))


@pytest.fixture
def settings():
    return offline_settings()


def with_model(restart, settings, model: ReportModel):
    return restart(router=ModelRouter(settings, {settings.models.local: model}, OFFLINE_HANDLERS))


def messages(team):
    return team.app.deps.messages.recent("phoenix", ChannelKind.SPRINT_INTELLIGENCE)


async def test_a_report_on_the_running_sprint_is_posted_kept_and_audited(team):
    report = await team.app.channels.request_report("phoenix", "hina")

    assert report.metrics.sprint.sprint_id == "sprint-14"
    assert report.metrics.day == 4
    assert report.summary_by is WrittenBy.MODEL
    assert [section.written_by for section in report.sections] == [WrittenBy.MODEL] * 4
    assert report.drafts == 1
    (posted,) = await messages(team)
    assert posted.text.startswith("**Sprint report: Sprint 14** (day 4 of 14)")
    assert posted.reply_to is None  # Asked for in the panel, so it is for everyone.
    assert await team.app.deps.reports.latest("phoenix") == report
    entries = await team.audit("sprint-14")
    assert [entry.outcome for entry in entries] == [AuditOutcome.STARTED, AuditOutcome.SUCCEEDED]
    assert entries[-1].after["report_id"] == report.report_id
    assert posted.audit_ids == (entries[-1].action_id,)


async def test_the_four_analysts_run_at_once_and_the_writer_waits_for_all(restart, settings):
    model = ReportModel(settings.models.local, delay=0.2)
    team = with_model(restart, settings, model)

    await team.app.channels.request_report("phoenix", "hina")

    analysts = [(start, end) for task, start, end in model.busy if task is ANALYSIS]
    (writer,) = [start for task, start, _ in model.busy if task is WRITER]
    assert len(analysts) == 4
    assert model.most_at_once == 4
    assert writer >= max(end for _, end in analysts)
    steps = [event.name for event in team.app.activity.recent("phoenix") if event.kind == "agent"]
    assert {"velocity_analyst_agent", "workload_analyst_agent", "report_writer"} <= set(steps)


async def test_analysts_see_only_their_own_facts(restart, settings):
    model = ReportModel(settings.models.local)
    team = with_model(restart, settings, model)

    await team.app.channels.request_report("phoenix", "hina")

    for prompt in model.prompts[ANALYSIS]:
        cited = set(re.findall(r"^\[([vcdw])\d+\]", prompt, re.MULTILINE))
        assert len(cited) == 1, cited
    (writer,) = model.prompts[WRITER]
    assert set(re.findall(r"^\[([vcdw])\d+\]", writer, re.MULTILINE)) == set("vcdw")


async def test_a_draft_that_forecasts_is_written_again(restart, settings):
    model = ReportModel(settings.models.local, writer=[FORECASTING])
    team = with_model(restart, settings, model)

    report = await team.app.channels.request_report("phoenix", "hina")

    assert report.drafts == 2
    assert report.summary_by is WrittenBy.MODEL
    assert "forecasts" in model.prompts[WRITER][1]  # The writer is told what was wrong.
    blocked = [e for e in team.app.activity.recent("phoenix") if e.kind == "guardrail"]
    assert blocked and blocked[0].name == "sprint_report_check"


async def test_after_three_failed_drafts_code_writes_the_summary(restart, settings):
    model = ReportModel(settings.models.local, writer=[FORECASTING] * 3)
    team = with_model(restart, settings, model)

    report = await team.app.channels.request_report("phoenix", "hina")

    assert report.drafts == 3
    assert report.summary_by is WrittenBy.TEMPLATE
    assert report.summary.endswith("Code found 2 delivery risks, listed below.")
    assert [risk.text for risk in report.risks] == [
        "Work was added after the first day: DFR-100, 2 story points.",
        "Open defects hold up other work: DFR-100 blocks DFR-99.",
    ]
    assert "will" not in report.summary


async def test_ae8_an_analyst_that_ranks_people_is_replaced_by_the_figures(restart, settings):
    ranking = json.dumps(
        {"explanation": "Ali carried the team with 25 story points, more than Zara [w1] [w2]."}
    )
    model = ReportModel(settings.models.local, analysts={"w": ranking})
    team = with_model(restart, settings, model)

    report = await team.app.channels.request_report("phoenix", "hina")

    workload = report.sections[-1]
    assert workload.written_by is WrittenBy.TEMPLATE
    assert workload.text == (
        "Assigned to Ali at the end of the first day: 6 tickets, 25 story points. "
        "Assigned to Zara at the end of the first day: 4 tickets, 18 story points."
    )


async def test_ae8_no_report_text_forecasts_ranks_or_compares_people(team):
    report = await team.app.channels.request_report("phoenix", "hina")

    texts = [report.summary, *(s.text for s in report.sections), *(r.text for r in report.risks)]
    names = ("Ali", "Zara", "Sara", "Omar", "Hina")
    for text in texts:
        assert not FORECAST.search(text) and not JUDGEMENT.search(text), text
        for sentence in re.split(r"(?<=\.)\s+", text):
            if any(name in sentence for name in names):
                assert not COMPARISON.search(sentence), sentence


async def test_the_narrative_cites_only_computed_metrics(team):
    report = await team.app.channels.request_report("phoenix", "hina")

    facts = {fact.fact_id: fact.text for fact in report.metrics.facts}
    for text, cited in [
        (report.summary, ()),
        *((section.text, section.fact_ids) for section in report.sections),
        *((risk.text, risk.fact_ids) for risk in report.risks),
    ]:
        assert set(cited) <= set(facts)
        numbers = set(re.findall(r"\d+", text))
        assert numbers <= set(re.findall(r"\d+", " ".join(facts.values()))), text


@pytest.mark.expects_errors  # ADK logs each agent that fails.
async def test_without_any_model_the_report_comes_from_the_template(restart, settings):
    team = restart(router=ModelRouter(settings, {}, {}))

    report = await team.app.channels.request_report("phoenix", "hina")

    assert report.template_only
    assert report.drafts == 1  # The writer was asked once, and no model answered.
    assert "The explanations are the figures themselves" in (await messages(team))[-1].text


async def test_model_context_has_no_email_addresses(restart, settings):
    model = ReportModel(settings.models.local)
    team = with_model(restart, settings, model)
    ali = await team.app.deps.members.get("ali")
    await team.app.deps.members.save(ali.model_copy(update={"display_name": "ali@example.com"}))

    await team.app.channels.request_report("phoenix", "hina")

    prompts = [*model.prompts[ANALYSIS], *model.prompts[WRITER]]
    assert prompts and not any("ali@example.com" in prompt for prompt in prompts)


async def test_rerunning_on_unchanged_data_reproduces_the_metrics(team):
    first = await team.app.channels.request_report("phoenix", "hina")
    second = await team.app.channels.request_report("phoenix", "ali")

    assert first.report_id != second.report_id
    assert first.metrics == second.metrics


async def test_a_member_asks_in_the_channel(team):
    (reply,) = await team.say(
        "ali", "Please write the sprint report", ChannelKind.SPRINT_INTELLIGENCE
    )

    assert reply.text.startswith("**Sprint report: Sprint 14**")
    assert reply.reply_to == "ali"
    report = await team.app.deps.reports.latest("phoenix")
    assert report.requested_by == "ali"


async def test_reports_are_written_only_in_their_channel(team):
    (reply,) = await team.say("ali", "Please write the sprint report", ChannelKind.STANDUP)

    assert reply.text == "Please ask for sprint reports in the Sprint intelligence channel."
    assert await team.app.deps.reports.latest("phoenix") is None


async def test_a_sprint_that_does_not_exist(team):
    (reply,) = await team.say(
        "ali", "Please write the sprint report for Sprint 99", ChannelKind.SPRINT_INTELLIGENCE
    )

    assert reply.text == "There is no sprint called Sprint 99."
    with pytest.raises(NotFoundError):
        await team.app.channels.request_report("phoenix", "hina", "sprint-99")


async def test_one_report_at_a_time(restart, settings):
    team = with_model(restart, settings, ReportModel(settings.models.local, delay=0.2))

    first = asyncio.create_task(team.app.channels.request_report("phoenix", "hina"))
    await asyncio.sleep(0.05)
    with pytest.raises(ConflictError, match="already being written"):
        await team.app.channels.request_report("phoenix", "ali")
    assert (await first).metrics.sprint.sprint_id == "sprint-14"


async def test_the_knowledge_agent_reads_a_sprints_figures(team):
    sources = Sources()
    agent, _ = build_knowledge_agent(
        team.app.deps, await team.app.deps.members.get("ali"), sources, "Velocity?"
    )
    (tool,) = [tool for tool in agent.tools if getattr(tool, "__name__", "") == REPORT_TOOL]

    found = await tool("Sprint 13")
    missing = await tool("Sprint 99")

    assert found["label"] == "S1"
    assert "Sprint 13 (closed) completed 35 story points." in found["text"]
    assert sources.uses_jira  # Live figures, so the answer is never reused.
    assert sources.render().startswith("[S1] Sprint 13 figures, computed from Jira")
    answer, _ = sources.check("Velocity was 35 [S1].")
    assert [c.source_id for c in answer.citations] == ["report-sprint-13"]
    assert missing == {"error": "There is no sprint called Sprint 99."}


def test_the_workflow_diagrams_are_up_to_date():
    for path, text in render_all().items():
        assert path.read_text() == text, f"Run: uv run python -m {MODULE}"
