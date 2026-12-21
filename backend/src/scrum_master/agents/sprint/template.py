"""Report text that code writes: the fallback when a model's text fails the checks, and the
message posted in the channel."""

from collections.abc import Iterable, Sequence

from scrum_master.agents.sprint.metrics import GroupResult
from scrum_master.contracts import (
    MetricFact,
    MetricGroup,
    ReportRisk,
    ReportSection,
    RiskSignal,
    SprintMetrics,
    SprintReport,
    WrittenBy,
)

GROUP_TITLES = {
    MetricGroup.VELOCITY: "Velocity",
    MetricGroup.COMMITMENT: "Commitment and spillover",
    MetricGroup.DEFECTS: "Defects",
    MetricGroup.WORKLOAD: "Workload at sprint start",
}


def group_title(group: MetricGroup, running: bool) -> str:
    """A running sprint has no spillover yet, so its title leaves the word out."""
    return "Commitment" if running and group is MetricGroup.COMMITMENT else GROUP_TITLES[group]


WORKLOAD_NOTE = (
    "These figures show how work was shared out at the start of the sprint. They do not measure "
    "how anyone performed."
)


def template_section(result: GroupResult) -> ReportSection:
    """The group's facts, as they are."""
    return ReportSection(
        group=result.group,
        text=" ".join(fact.text for fact in result.facts),
        fact_ids=tuple(fact.fact_id for fact in result.facts),
        written_by=WrittenBy.TEMPLATE,
    )


def template_summary(
    metrics: SprintMetrics, highlights: Sequence[str], risks: Sequence[RiskSignal]
) -> tuple[str, tuple[str, ...]]:
    facts = {fact.fact_id: fact for fact in metrics.facts}
    chosen = [facts[fact_id] for fact_id in highlights if fact_id in facts]
    found = len(risks)
    ending = (
        "Code found no delivery risks."
        if not found
        else f"Code found {found} delivery risk{'' if found == 1 else 's'}, listed below."
    )
    text = " ".join([*(fact.text for fact in chosen), ending])
    return text, tuple(fact.fact_id for fact in chosen)


def template_risks(risks: Iterable[RiskSignal]) -> tuple[ReportRisk, ...]:
    return tuple(ReportRisk(text=risk.text, fact_ids=risk.fact_ids) for risk in risks)


def render_facts(facts: Iterable[MetricFact]) -> str:
    """Facts for a prompt, one per line, each after its ID."""
    return "\n".join(f"[{fact.fact_id}] {fact.text}" for fact in facts)


def render_risks(risks: Iterable[RiskSignal]) -> str:
    lines = [f"- {risk.text} [{'] ['.join(risk.fact_ids)}]" for risk in risks]
    return "\n".join(lines) or "None."


def render_message(report: SprintReport) -> str:
    """The channel message. The panel at the top of the channel shows the rest."""
    metrics = report.metrics
    when = (
        f"day {metrics.day} of {metrics.length_days}"
        if metrics.is_running
        else f"closed on {metrics.sprint.end_date}"
    )
    lines = [f"**Sprint report: {metrics.sprint.name}** ({when})", "", report.summary]
    if report.risks:
        lines += ["", "**Delivery risks**", *(f"- {risk.text}" for risk in report.risks)]
    note = "Every figure was computed from Jira by code."
    if report.template_only:
        note += " The explanations are the figures themselves this time, because no model text "
        note += "passed the checks."
    lines += ["", f"{note} The full report is at the top of this channel."]
    return "\n".join(lines)
