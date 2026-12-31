"""The code that decides whether a retrospective theme may be shown (R15, AE7)."""

import pytest

from scrum_master.agents.retro.checks import (
    Comment,
    DraftTheme,
    ThemeDraft,
    check_themes,
    group_topics,
    template_themes,
    to_themes,
)
from scrum_master.contracts import FeedbackCategory
from scrum_master.privacy.retrospectives import _count, redact_feedback

IMPROVE, WELL = FeedbackCategory.TO_IMPROVE, FeedbackCategory.WENT_WELL
COMMENTS = [
    Comment("c1", IMPROVE, "Code reviews took 3 days on DFR-42"),
    Comment("c2", IMPROVE, "Reviews waited too long before anyone looked at them at all"),
    Comment("c3", WELL, "The release checklist saved us"),
]
NAMES = ["Ali", "ali", "Sara Khan", "sara"]


def draft(**changes) -> ThemeDraft:
    theme = {
        "title": "Slow code reviews",
        "summary": "Reviews often wait a long time before someone picks them up.",
        "category": IMPROVE,
        "comment_ids": ["c1", "c2"],
    } | changes
    return ThemeDraft(themes=[DraftTheme(**theme)])


def test_topics_that_share_a_word_are_grouped_but_generic_words_do_not_join_them():
    topics = {
        "c1": "code reviews",
        "c2": "slow review",
        "c3": "release checklist",
        "c4": "good sprint",
        "c5": "sprint planning",
    }
    assert group_topics(topics) == [["c1", "c2"], ["c3"], ["c4"], ["c5"]]


def test_a_good_theme_passes():
    assert check_themes(draft(), COMMENTS, NAMES, expected=1) == []


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"comment_ids": ["c1"]}, "at least two comment IDs"),
        ({"comment_ids": ["c1", "c1"]}, "at least two comment IDs"),
        ({"comment_ids": ["c1", "c9"]}, "at least two comment IDs"),
        ({"summary": "Ali says reviews are slow."}, "names a person"),
        ({"summary": "Ask sara.khan@example.com about reviews."}, "names a person"),
        ({"title": "Sara Khan's reviews"}, "names a person"),
        ({"summary": "Reviews took 5 days."}, "mentions '5'"),
        ({"summary": "Reviews were slow on DFR-77."}, "mentions 'DFR-77'"),
        (
            {"summary": "Reviews waited too long before anyone looked at them."},
            "copies a comment",
        ),
        (
            {"title": "A title that is much too long to be read as a short theme title at all ok"},
            "six words",
        ),
    ],
)
def test_a_theme_that_breaks_a_rule_is_refused(changes, problem):
    problems = check_themes(draft(**changes), COMMENTS, NAMES, expected=1)
    assert any(problem in found for found in problems), problems


def test_facts_from_the_cited_comments_are_allowed():
    allowed = draft(summary="Reviews took 3 days, as on DFR-42.")
    assert check_themes(allowed, COMMENTS, NAMES, expected=1) == []


def test_no_themes_for_real_groups_is_a_problem():
    assert check_themes(ThemeDraft(), COMMENTS, NAMES, expected=1)
    assert check_themes(ThemeDraft(), COMMENTS, NAMES, expected=0) == []


def test_template_themes_come_from_counts_and_never_from_a_name():
    topics = {"c1": "ali", "c2": "ali", "c3": "release"}
    (theme,) = template_themes([["c1", "c2"]], COMMENTS, topics, NAMES)
    assert theme.title == "Topic 1" and theme.comment_count == 2
    assert theme.summary == "2 comments about Topic 1: 2 to improve."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Call me on +92 300 1234567", "Call me on [REDACTED_PHONE]"),
        ("Mail a.b@example.com", "Mail [REDACTED_EMAIL]"),
        ("Release 1.4.2 on 2026-12-17 went well", "Release 1.4.2 on 2026-12-17 went well"),
    ],
)
def test_contact_details_are_removed_from_feedback(text, expected):
    assert redact_feedback(text) == expected


def test_the_category_comes_from_the_comments_not_the_model():
    mislabelled = draft(category=WELL, comment_ids=["c1", "c3"])
    (theme,) = to_themes(mislabelled, COMMENTS)
    assert theme.category is IMPROVE  # One to improve and one went well: an even split.
    (theme,) = to_themes(draft(category=WELL), COMMENTS)
    assert theme.category is IMPROVE and theme.comment_count == 2


def test_one_of_something_is_not_plural():
    assert _count(1, "comment", "comments") == "1 comment"
    assert [_count(n, "person", "people") for n in (0, 2)] == ["0 people", "2 people"]
