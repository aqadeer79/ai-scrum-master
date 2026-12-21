"""The four metric groups, computed from the offline board through the Jira tools (U9, R17)."""

import re
from datetime import date

import pytest

from scrum_master.agents.sprint.checks import check_text
from scrum_master.agents.sprint.data import SprintNotFoundError, load_sprint_data
from scrum_master.agents.sprint.metrics import compute
from scrum_master.config.paths import REPO_ROOT
from scrum_master.contracts import RiskKind
from scrum_master.jira_mcp.catalog import CONSUMER_TOOLS
from scrum_master.jira_mcp.client import JiraToolError, JiraTools
from scrum_master.security.actor_token import Consumer
from scrum_master.synthetic.generator import generate
from tests.support.jira import TOKENS

TODAY = date(2026, 12, 17)  # Day 4 of Sprint 14.
MEMBERS = {member.member_id: member for member in generate().members}


@pytest.fixture
def tools_used():
    return []


@pytest.fixture
def reader(jira, tools_used):
    def observe(tool, *_):
        tools_used.append(tool)

    return JiraTools(jira.server, TOKENS, Consumer.SPRINT_INTELLIGENCE, observe=observe)


async def metrics_for(reader, sprint_id=None, wanted="", today=TODAY):
    data = await load_sprint_data(
        reader,
        "phoenix",
        MEMBERS,
        sprint_id=sprint_id,
        wanted=wanted,
        history_sprints=3,
        today=today,
    )
    return compute(data)


def written_report(sprint: int) -> dict:
    """The figures in the synthetic report document for a past sprint."""
    text = (REPO_ROOT / "docs" / "team" / f"sprint-{sprint}-report.md").read_text()
    shares = re.search(r"start of the sprint: (.+?)\. This", text)[1]
    return {
        "completed": int(re.search(r"completed (\d+) story points", text)[1]),
        "committed": int(re.search(r"committed to (\d+) points", text)[1]),
        "added": re.search(r"after the sprint started \((.*?)\)", text)[1].split(", "),
        "unfinished": re.search(r"not finished: (.*?)\.\n", text)[1].split(", "),
        "defects": int(re.search(r"Defects in the sprint: (\d+)", text)[1]),
        "resolved": int(re.search(r"Resolved: (\d+)", text)[1]),
        "reopened": re.search(r"Reopened after reaching Done: \d+ \((.*?)\)", text)[1].split(", "),
        "workload": {
            name: int(points) for name, points in re.findall(r"(\w+) (\d+) points", shares)
        },
    }


@pytest.mark.parametrize("sprint", [11, 12, 13])
async def test_each_metric_matches_the_past_sprint_reports(reader, sprint):
    metrics, _ = await metrics_for(reader, f"sprint-{sprint}")
    expected = written_report(sprint)

    assert metrics.velocity.history[-1].completed_points == expected["completed"]
    assert metrics.commitment.committed_points == expected["committed"]
    assert list(metrics.commitment.added) == expected["added"]
    assert list(metrics.commitment.unfinished) == expected["unfinished"]
    assert len(metrics.defects.in_sprint) == expected["defects"]
    assert len(metrics.defects.resolved) == expected["resolved"]
    assert list(metrics.defects.reopened) == expected["reopened"]
    assert {share.display_name: share.assigned_points for share in metrics.workload} == expected[
        "workload"
    ]


async def test_the_running_sprint(reader):
    metrics, risks = await metrics_for(reader)

    assert (metrics.sprint.name, metrics.day, metrics.length_days) == ("Sprint 14", 4, 14)
    assert [item.completed_points for item in metrics.velocity.history] == [25, 32, 35]
    assert metrics.velocity.average_points == 30.7
    assert metrics.velocity.in_progress.completed_points == 1  # SCRUM-103.
    commitment = metrics.commitment
    # SCRUM-100 joined on day 2, so it is reported as added, never as committed.
    assert "SCRUM-100" not in commitment.committed
    assert commitment.added == ("SCRUM-100",)
    assert (commitment.committed_points, commitment.completed_committed_points) == (43, 1)
    assert commitment.completion_percent == 2
    assert commitment.not_started == ("SCRUM-94",)
    assert metrics.defects.raised_during_sprint == ("SCRUM-100",)
    assert metrics.defects.blocking == {"SCRUM-100": ("SCRUM-99",)}
    # On day 4 a ticket that has not started is not yet a risk.
    assert {risk.kind for risk in risks} == {RiskKind.SCOPE_ADDED, RiskKind.BLOCKING_DEFECT}


async def test_late_in_the_sprint_unstarted_work_is_a_risk(reader):
    _, risks = await metrics_for(reader, today=date(2026, 12, 24))

    (late,) = [risk for risk in risks if risk.kind is RiskKind.NOT_STARTED]
    assert late.text == "On day 11 of 14, SCRUM-94 has not started."


async def test_a_message_can_name_the_sprint(reader):
    named, _ = await metrics_for(reader, wanted="Please write a report for sprint 12")
    previous, _ = await metrics_for(reader, wanted="How did the last sprint go?")

    assert named.sprint.sprint_id == "sprint-12"
    assert previous.sprint.sprint_id == "sprint-13"
    with pytest.raises(SprintNotFoundError, match="Sprint 99"):
        await metrics_for(reader, wanted="a report for Sprint 99")


async def test_rerunning_on_unchanged_data_gives_the_same_metrics(reader):
    assert await metrics_for(reader) == await metrics_for(reader)


async def test_missing_story_points_are_unavailable_not_zero(jira, reader):
    for key in ("SCRUM-94", "SCRUM-103"):
        ticket = jira.backend._tickets[key]
        jira.backend._tickets[key] = ticket.model_copy(update={"story_points": None})

    metrics, risks = await metrics_for(reader)

    assert metrics.velocity.in_progress.completed_points is None
    assert metrics.commitment.committed_points is None
    assert metrics.commitment.completion_percent is None
    assert metrics.commitment.unestimated == ("SCRUM-94", "SCRUM-103")
    (ali,) = [share for share in metrics.workload if share.display_name == "Ali"]
    assert ali.assigned_points is None
    texts = " ".join(fact.text for fact in metrics.facts)
    assert "Done so far in Sprint 14: unavailable, because SCRUM-103 has no story points" in texts
    assert "0 story points" not in texts
    assert RiskKind.UNESTIMATED in {risk.kind for risk in risks}


async def test_reports_read_jira_only_through_the_sprint_tools(reader, tools_used):
    await metrics_for(reader)

    assert set(tools_used) <= CONSUMER_TOOLS[Consumer.SPRINT_INTELLIGENCE]
    with pytest.raises(JiraToolError, match="may not use request_transition"):
        await reader.read("request_transition", dict, issue_key="SCRUM-94")


async def test_the_jira_server_refuses_writes_from_sprint_intelligence(jira):
    result = await jira.call(
        "add_comment",
        "hina",
        Consumer.SPRINT_INTELLIGENCE,
        issue_key="SCRUM-94",
        body="hello",
        idempotency_key="key-1",
    )

    assert result.is_error


async def test_every_fact_is_one_sentence_and_people_are_listed_by_name(reader):
    metrics, _ = await metrics_for(reader)

    for fact in metrics.facts:
        assert not re.search(r"[.!?]\s+\S", fact.text), fact.text
    names = [share.display_name for share in metrics.workload]
    assert names == sorted(names)


@pytest.mark.parametrize(
    ("sprint_id", "today"),
    [
        ("sprint-11", TODAY),
        ("sprint-12", TODAY),
        ("sprint-13", TODAY),
        (None, TODAY),
        (None, date(2026, 12, 24)),
    ],
)
async def test_code_s_own_risks_pass_the_checks_that_models_must_pass(reader, sprint_id, today):
    """The report writer may repeat a risk as it is, so a risk must hold only what its facts
    hold."""
    metrics, risks = await metrics_for(reader, sprint_id, today=today)
    facts = {fact.fact_id: fact for fact in metrics.facts}
    names = [share.display_name for share in metrics.workload]

    assert risks
    for risk in risks:
        cited = risk.text + " " + " ".join(f"[{fact_id}]" for fact_id in risk.fact_ids)
        checked = check_text(
            cited, facts, names=names, sprint_names=[metrics.sprint.name], must_cite=True
        )
        assert checked.problems == [], risk.text
