"""The checks on a sprint report's text (U9, R18, AE8)."""

import pytest

from scrum_master.agents.sprint.checks import check_text
from scrum_master.contracts import MetricFact, MetricGroup

FACTS = {
    fact.fact_id: fact
    for fact in (
        MetricFact(
            fact_id="v1",
            group=MetricGroup.VELOCITY,
            text="Sprint 12 (closed) completed 32 story points.",
        ),
        MetricFact(
            fact_id="v2",
            group=MetricGroup.VELOCITY,
            text="Sprint 13 (closed) completed 35 story points.",
        ),
        MetricFact(
            fact_id="c1",
            group=MetricGroup.COMMITMENT,
            text="Sprint 14 runs from 2026-12-14 to 2026-12-27, and 2026-12-17 is its day 4 of 14.",
        ),
        MetricFact(
            fact_id="c4",
            group=MetricGroup.COMMITMENT,
            text="Added after the first day: SCRUM-100 (2 story points).",
        ),
        MetricFact(
            fact_id="w1",
            group=MetricGroup.WORKLOAD,
            text="Assigned to Ali at the end of the first day: 6 tickets, 25 story points.",
        ),
        MetricFact(
            fact_id="w2",
            group=MetricGroup.WORKLOAD,
            text="Assigned to Zara at the end of the first day: 4 tickets, 18 story points.",
        ),
    )
}
NAMES = ("Ali", "Zara", "ali", "zara")
SPRINTS = ("Sprint 12", "Sprint 13", "Sprint 14")


def check(text: str, **options):
    return check_text(text, FACTS, names=NAMES, sprint_names=SPRINTS, **options)


def test_cited_figures_pass_and_the_markers_are_removed():
    checked = check(
        "Velocity rose from 32 to 35 story points [v1] [v2]. Sprint 14 is on day 4 of 14 [c1]."
    )

    assert checked.passed, checked.problems
    assert checked.text == "Velocity rose from 32 to 35 story points. Sprint 14 is on day 4 of 14."
    assert checked.fact_ids == ("v1", "v2", "c1")


def test_a_marker_after_the_full_stop_still_counts():
    assert check("The team finished 35 story points. [v2]").passed


@pytest.mark.parametrize(
    "text",
    [
        "The team will finish 35 story points [v2].",
        "At this pace the sprint is likely to slip [c1].",
        "Sprint 14 is on track [c1].",
        "We expect SCRUM-100 to close soon [c4].",
        "The next sprint should go better.",
    ],
)
def test_forecasts_are_rejected(text):
    checked = check(text)

    assert not checked.passed
    assert "forecasts" in checked.problems[0]


@pytest.mark.parametrize(
    "text",
    [
        "Ali was the most productive developer [w1].",
        "Zara's performance was strong [w2].",
        "The team ranked Ali first [w1].",
    ],
)
def test_ranking_and_judging_people_is_rejected(text):
    assert any("judges" in problem for problem in check(text).problems)


@pytest.mark.parametrize(
    "text",
    [
        "Ali was assigned more story points than Zara [w1] [w2].",
        "Zara had the lightest load, with 18 story points [w2].",
        "Ali had 25 story points while Zara had 18 [w1] [w2].",
    ],
)
def test_ae8_people_are_never_compared(text):
    assert any("compares people" in problem for problem in check(text).problems)


def test_ae8_each_persons_figures_on_their_own_pass():
    text = (
        "At the end of the first day, Ali was assigned 6 tickets with 25 story points [w1]. "
        "Zara was assigned 4 tickets with 18 story points [w2]."
    )

    assert check(text).passed


def test_a_number_that_no_cited_fact_contains_is_rejected():
    assert "not in any fact it cites" in check("The team finished 35 story points.").problems[0]
    assert "uses 40, which is not in a cited fact" in check("We did 40 points [v2].").problems[0]
    # A difference is a new number, so the model must not calculate it.
    assert not check("Velocity rose by 3 story points [v1] [v2].").passed
    assert not check("Velocity rose by three story points [v1] [v2].").passed


def test_ticket_keys_and_fact_ids_must_be_real():
    assert "names SCRUM-99" in check("SCRUM-99 was added [c4].").problems[0]
    assert "not a fact" in check("Velocity was 35 [v9].").problems[0]


def test_sprint_names_and_dates_are_checked_like_numbers():
    assert check("Sprint 13 is over.").passed  # A sprint's name is not a figure.
    assert not check("Sprint 14 ends on 2026-12-28 [c1].").passed
    assert check("Sprint 14 ends on 2026-12-27 [c1].").passed


def test_risks_must_cite_a_fact_and_text_has_a_length_limit():
    assert "cites no fact" in check("Work was added late.", must_cite=True).problems[0]
    long = " ".join(["The team finished 35 story points [v2]."] * 20)
    assert any("longer than" in problem for problem in check(long).problems)


def test_several_facts_may_be_cited_in_one_pair_of_brackets():
    facts = {
        "c1": MetricFact(fact_id="c1", group="commitment", text="It is day 8 of 14."),
        "c6": MetricFact(fact_id="c6", group="commitment", text="Not started yet: SCRUM-94."),
    }

    checked = check_text("SCRUM-94 has not started on day 8 of 14 [c1, c6].", facts, names=())

    assert checked.problems == []
    assert checked.fact_ids == ("c1", "c6")


def test_a_running_sprint_has_no_spillover_yet():
    facts = {
        "c5": MetricFact(
            fact_id="c5",
            group="commitment",
            text="Not finished when the sprint closed (spillover): SCRUM-94.",
        ),
    }
    text = "SCRUM-94 is part of the spillover [c5]."

    assert check_text(text, facts, names=()).problems == []
    (problem,) = check_text(text, facts, names=(), running=True).problems
    assert "still running" in problem
    assert check_text("SCRUM-94 is not done yet [c5].", facts, names=(), running=True).passed


def test_a_claim_without_numbers_must_still_come_from_a_cited_fact():
    facts = {
        "c5": MetricFact(
            fact_id="c5", group="commitment", text="Not done yet: SCRUM-94 (5 story points)."
        ),
        "c9": MetricFact(fact_id="c9", group="commitment", text="Flagged as blocked: SCRUM-94."),
    }
    # gemma4:12b wrote this about a total that code had computed.
    invented = "The total for work not done yet is unavailable [c5]."

    (problem,) = check_text(invented, facts, names=()).problems
    assert '"unavailable", but no fact it cites says so' in problem
    assert not check_text("SCRUM-94 is blocked [c5].", facts, names=()).passed
    assert check_text("SCRUM-94 is blocked [c9].", facts, names=()).passed
