"""The sprint intelligence workflow (§3.6, F4).

    load_sprint ─┬─ velocity_metrics ─── velocity_analyst ───┐
                 ├─ commitment_metrics ─ commitment_analyst ─┤
                 ├─ defects_metrics ──── defects_analyst ────┼─ gather ─ assemble ─ write_report
                 └─ workload_metrics ─── workload_analyst ───┘                         │
                                                                          check_report ┘
                       passed: publish · retry: write_report · failed: use_template ─ publish

Code reads Jira and computes every number. The four branches run at the same time, and `gather`
waits for all of them. Each analyst explains one group and sees only its facts. The report
writer adds a summary and the delivery risks. Code checks every sentence; an analyst's text that
fails is replaced by its facts, and the writer gets two more tries before the template takes
over. See `docs/diagrams/sprint_intelligence.md` for the diagram made from these edges.
"""

import logging
import time
from collections.abc import Callable
from datetime import date

from google.adk import Workflow
from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.context import Context
from google.adk.events import Event
from google.adk.workflow import FunctionNode, JoinNode
from pydantic import BaseModel

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.nodes import node
from scrum_master.agents.sprint.checks import (
    MAX_RISK_CHARACTERS,
    MAX_RISKS,
    MAX_SUMMARY_CHARACTERS,
    CheckedText,
    check_text,
)
from scrum_master.agents.sprint.data import SprintData, SprintNotFoundError, load_sprint_data
from scrum_master.agents.sprint.metrics import GROUPS, GroupResult, assemble
from scrum_master.agents.sprint.skills import report_guide
from scrum_master.agents.sprint.template import (
    group_title,
    render_facts,
    render_message,
    render_risks,
    template_risks,
    template_section,
    template_summary,
)
from scrum_master.agents.turns import Reply, Trigger, Turn, say
from scrum_master.contracts import (
    GuardrailAction,
    GuardrailStage,
    GuardrailVerdict,
    MetricGroup,
    ModelTask,
    ReportRisk,
    ReportSection,
    RiskSignal,
    Sprint,
    SprintMetrics,
    SprintReport,
    SprintState,
    WrittenBy,
)
from scrum_master.llm.adapters import RoutedLlm, to_request
from scrum_master.llm.budget import current_run, find_cause
from scrum_master.llm.providers import ModelError
from scrum_master.prompts.library import load_prompt

logger = logging.getLogger(__name__)
WORKFLOW_NAME = "sprint_intelligence"
MAX_DRAFTS = 3  # The first draft and two redrafts.
CHECK_RAIL = "sprint_report_check"
ANALYSIS_PROMPT = ("sprint_analysis", 1)
REPORT_PROMPT = ("sprint_report", 1)


class Analysis(BaseModel):
    """What an analyst writes. The reasoning is never shown (chain of thought, T5)."""

    reasoning: str = ""
    explanation: str


class ReportDraft(BaseModel):
    reasoning: str = ""
    summary: str
    risks: list[str] = []


class ReportContext(BaseModel):
    """What every step after the metrics needs, without the raw Jira data."""

    turn: Turn
    sprint: Sprint
    as_of: date
    names: list[str]
    sprint_names: list[str]

    @property
    def running(self) -> bool:
        return self.sprint.state is SprintState.ACTIVE


class LoadedSprint(BaseModel):
    context: ReportContext
    data: SprintData


class GroupJob(BaseModel):
    context: ReportContext
    result: GroupResult


class GroupOutcome(BaseModel):
    context: ReportContext
    result: GroupResult
    section: ReportSection


class ReportState(BaseModel):
    context: ReportContext
    metrics: SprintMetrics
    risks: list[RiskSignal]
    sections: list[ReportSection]
    highlights: list[str]
    drafts: int = 0
    draft: ReportDraft | None = None
    problems: list[str] = []
    summary: str | None = None
    summary_ids: list[str] = []
    summary_by: WrittenBy | None = None
    report_risks: list[ReportRisk] = []


def build_sprint_report_workflow(deps: AgentDeps) -> Workflow:
    async def load_sprint(ctx: Context, node_input: Turn):
        """Read the sprint through the read-only Jira tools."""
        turn = Turn.model_validate(node_input)
        current_run().raise_limits(deps.settings.report_budgets)
        team = deps.team(turn.team_id)
        members = await deps.team_members(turn.team_id)
        try:
            data = await load_sprint_data(
                deps.sprint_jira,
                turn.team_id,
                members,
                sprint_id=turn.sprint_id,
                wanted=turn.text,
                history_sprints=team.report_history_sprints,
                today=deps.now().astimezone(team.tz).date(),
            )
        except SprintNotFoundError as error:
            yield say(Reply(text=str(error), reply_to=_asker(turn)))
            return
        names = {name for member in members.values() for name in member.names}
        names |= {member.member_id for member in members.values()}
        context = ReportContext(
            turn=turn,
            sprint=data.sprint,
            as_of=data.as_of,
            names=sorted(names),
            sprint_names=sorted({data.sprint.name, *(past.sprint.name for past in data.history)}),
        )
        yield Event(output=LoadedSprint(context=context, data=data), route="loaded")

    def metric_node(group: MetricGroup) -> FunctionNode:
        compute = GROUPS[group]

        async def run(ctx: Context, node_input: LoadedSprint):
            """Compute one metric group. No model is involved."""
            loaded = LoadedSprint.model_validate(node_input)
            yield Event(output=GroupJob(context=loaded.context, result=compute(loaded.data)))

        return node(_named(run, f"{group}_metrics"))

    def analyst_node(group: MetricGroup) -> FunctionNode:
        async def run(ctx: Context, node_input: GroupJob):
            """Let an analyst explain one group, and keep the text only if it passes."""
            job = GroupJob.model_validate(node_input)
            section = await _explain(ctx, deps, job)
            yield Event(
                output=GroupOutcome(context=job.context, result=job.result, section=section)
            )

        # A node that calls an agent must be able to run again when the workflow resumes.
        return node(_named(run, f"{group}_analyst"), pauses=True)

    async def assemble_report(ctx: Context, node_input: dict):
        """Put the four groups together, whatever order they finished in."""
        outcomes = [GroupOutcome.model_validate(value) for value in node_input.values()]
        context = outcomes[0].context
        results = [outcome.result for outcome in outcomes]
        metrics, risks = assemble(context.turn.team_id, context.sprint, context.as_of, results)
        by_group = {outcome.section.group: outcome.section for outcome in outcomes}
        yield Event(
            output=ReportState(
                context=context,
                metrics=metrics,
                risks=risks,
                sections=[by_group[group] for group in MetricGroup],
                highlights=[fact for result in _ordered(results) for fact in result.highlights],
            )
        )

    async def write_report(ctx: Context, node_input: ReportState):
        """Let the report writer draft the summary and the risks."""
        state = ReportState.model_validate(node_input)
        state.drafts += 1
        state.draft = await _draft(ctx, deps, state)
        yield Event(output=state)

    async def check_report(ctx: Context, node_input: ReportState):
        """Code decides whether the draft may be shown."""
        state = ReportState.model_validate(node_input)
        if state.draft is None:  # No model could be reached.
            yield Event(output=state, route="failed")
            return
        summary, risks, problems = _check_draft(state)
        if not problems:
            state.summary, state.summary_ids = summary.text, list(summary.fact_ids)
            state.summary_by = WrittenBy.MODEL
            state.report_risks = [
                ReportRisk(text=risk.text, fact_ids=risk.fact_ids) for risk in risks
            ]
            yield Event(output=state, route="passed")
            return
        deps.on_verdict(_rejected("report writer", problems))
        state.problems = problems
        yield Event(output=state, route="retry" if state.drafts < MAX_DRAFTS else "failed")

    async def use_template(ctx: Context, node_input: ReportState):
        """No draft passed, so code writes the summary and the risks."""
        state = ReportState.model_validate(node_input)
        text, ids = template_summary(state.metrics, state.highlights, state.risks)
        state.summary, state.summary_ids, state.summary_by = text, list(ids), WrittenBy.TEMPLATE
        state.report_risks = list(template_risks(state.risks))
        yield Event(output=state)

    async def publish(ctx: Context, node_input: ReportState):
        """Keep the report, record it in the audit trail, and post it."""
        state = ReportState.model_validate(node_input)
        turn = state.context.turn
        report = SprintReport(
            report_id=turn.message_id,
            team_id=turn.team_id,
            requested_by=turn.actor_id,
            metrics=state.metrics,
            summary=state.summary,
            summary_by=state.summary_by,
            sections=tuple(state.sections),
            risks=tuple(state.report_risks),
            drafts=state.drafts,
        )
        async with deps.audit.track(
            requested_by=turn.actor_id,
            action="post_sprint_report",
            target=state.metrics.sprint.sprint_id,
            inputs={"facts": len(state.metrics.facts), "risks_found": len(state.risks)},
        ) as entry:
            await deps.reports.save(report)
            entry.after = {
                "report_id": report.report_id,
                "drafts": report.drafts,
                "summary_by": report.summary_by.value,
                "template_sections": [
                    section.group.value
                    for section in report.sections
                    if section.written_by is WrittenBy.TEMPLATE
                ],
            }
        reply = Reply(
            text=render_message(report), reply_to=_asker(turn), audit_ids=(entry.action_id,)
        )
        yield say(reply)

    load = node(load_sprint)
    gather = JoinNode(name="gather")
    write, check, template, finish = (
        node(write_report, pauses=True),
        node(check_report),
        node(use_template),
        node(publish),
    )
    branches = [(metric_node(group), analyst_node(group)) for group in MetricGroup]
    return Workflow(
        name=WORKFLOW_NAME,
        edges=[
            ("START", load, {"loaded": tuple(metrics for metrics, _ in branches)}),
            *((metrics, analyst, gather) for metrics, analyst in branches),
            (gather, node(assemble_report), write, check),
            (check, {"passed": finish, "retry": write, "failed": template}),
            (template, finish),
        ],
    )


# Analysts


async def _explain(ctx: Context, deps: AgentDeps, job: GroupJob) -> ReportSection:
    result, group = job.result, job.result.group
    fallback = template_section(result)
    running = job.context.running
    agent, prompt = _analyst(deps, group, result, running)
    try:
        answer = Analysis.model_validate(await ctx.run_node(agent, node_input=prompt))
    except Exception as error:
        if not find_cause(error, ModelError):
            raise
        logger.warning("The %s analyst got no answer: %s", group, type(error).__name__)
        return fallback
    checked = check_text(
        answer.explanation,
        {fact.fact_id: fact for fact in result.facts},
        names=job.context.names,
        sprint_names=job.context.sprint_names,
        must_cite=True,
        running=running,
        label=f"The {group_title(group, running).lower()} explanation",
    )
    if not checked.passed:
        deps.on_verdict(_rejected(f"{group} analyst", checked.problems))
        return fallback
    return ReportSection(
        group=group, text=checked.text, fact_ids=checked.fact_ids, written_by=WrittenBy.MODEL
    )


def _analyst(
    deps: AgentDeps, group: MetricGroup, result: GroupResult, running: bool
) -> tuple[LlmAgent, str]:
    title = group_title(group, running).lower()
    request = to_request(
        load_prompt(*ANALYSIS_PROMPT).render(
            group=title,
            guide=report_guide(with_risks=False),
            facts=render_facts(result.facts),
        )
    )
    agent = LlmAgent(
        name=f"{group}_analyst_agent",
        description=f"Explains the {title} metrics of a sprint.",
        model=RoutedLlm(router=deps.router, task=ModelTask.SPRINT_ANALYSIS),
        instruction=lambda _: request.config.system_instruction,
        output_schema=Analysis,
        include_contents="none",
        **_activity_callbacks(deps),
    )
    return agent, request.contents[0].parts[0].text


# The report writer


async def _draft(ctx: Context, deps: AgentDeps, state: ReportState) -> ReportDraft | None:
    analyses = "\n\n".join(
        f"{group_title(section.group, state.context.running)}: {section.text}"
        for section in state.sections
    )
    problems = ""
    if state.problems:
        listed = "\n".join(f"- {problem}" for problem in state.problems)
        problems = f"Your last draft failed these checks. Fix them:\n{listed}\n"
    request = to_request(
        load_prompt(*REPORT_PROMPT).render(
            guide=report_guide(with_risks=bool(state.risks)),
            facts=render_facts(state.metrics.facts),
            analyses=analyses,
            risks=render_risks(state.risks),
            problems=problems,
        )
    )
    agent = LlmAgent(
        name="report_writer",
        description="Writes a sprint report's summary and delivery risks.",
        model=RoutedLlm(router=deps.router, task=ModelTask.RISK_NARRATIVE),
        instruction=lambda _: request.config.system_instruction,
        output_schema=ReportDraft,
        include_contents="none",
        **_activity_callbacks(deps),
    )
    try:
        return ReportDraft.model_validate(
            await ctx.run_node(agent, node_input=request.contents[0].parts[0].text)
        )
    except Exception as error:  # ADK wraps what the model raised.
        if not find_cause(error, ModelError):
            raise
        logger.warning("The report writer got no answer: %s", type(error).__name__)
        return None


def _check_draft(state: ReportState) -> tuple[CheckedText, list[CheckedText], list[str]]:
    facts = {fact.fact_id: fact for fact in state.metrics.facts}
    options = {
        "names": state.context.names,
        "sprint_names": state.context.sprint_names,
        "running": state.context.running,
    }
    summary = check_text(
        state.draft.summary,
        facts,
        max_characters=MAX_SUMMARY_CHARACTERS,
        label="The summary",
        **options,
    )
    risks = [
        check_text(
            text,
            facts,
            max_characters=MAX_RISK_CHARACTERS,
            must_cite=True,
            label=f"Risk {number}",
            **options,
        )
        for number, text in enumerate(state.draft.risks, start=1)
    ]
    problems = [*summary.problems, *(problem for risk in risks for problem in risk.problems)]
    if len(risks) > MAX_RISKS:
        problems.append(f"There are {len(risks)} risks. Give at most {MAX_RISKS}.")
    if state.risks and not risks:
        problems.append(f"Code found {len(state.risks)} risks, but the draft lists none.")
    return summary, risks, problems


# Helpers


def _activity_callbacks(deps: AgentDeps) -> dict:
    """Agent callbacks that show each agent starting and finishing in the activity panel."""
    started: dict[str, float] = {}

    async def before(callback_context: CallbackContext) -> None:
        started[callback_context.agent_name] = time.monotonic()
        deps.on_agent(callback_context.agent_name, None)

    async def after(callback_context: CallbackContext) -> None:
        began = started.pop(callback_context.agent_name, time.monotonic())
        deps.on_agent(callback_context.agent_name, round((time.monotonic() - began) * 1000))

    return {"before_agent_callback": before, "after_agent_callback": after}


def _rejected(writer: str, problems: list[str]) -> GuardrailVerdict:
    return GuardrailVerdict(
        stage=GuardrailStage.OUTPUT,
        rail=CHECK_RAIL,
        action=GuardrailAction.BLOCK,
        reason=f"The {writer}'s text failed: {problems[0]}"[:500],
    )


def _asker(turn: Turn) -> str | None:
    """Answer the person who asked in the channel. A report asked for in the panel, or by the
    scheduler, is for everyone."""
    return turn.actor_id if turn.trigger is Trigger.MESSAGE else None


def _named(function: Callable, name: str) -> Callable:
    function.__name__ = function.__qualname__ = name
    return function


def _ordered(results: list[GroupResult]) -> list[GroupResult]:
    order = list(MetricGroup)
    return sorted(results, key=lambda result: order.index(result.group))
