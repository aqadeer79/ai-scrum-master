"""Code that groups comments and checks what a model wrote about them (R15, AE7).

A model writes the themes, but these checks decide whether they may be shown.
"""

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field

from scrum_master.contracts import FeedbackCategory, RetroTheme
from scrum_master.llm.words import tokenize

MIN_COMMENTS = 2  # A theme of one comment would be one person's words.
MAX_TITLE = 80
MAX_TITLE_WORDS = 8  # The prompt asks for six.
MAX_SUMMARY = 400
COPIED_WORDS = 8  # This many words in a row from one comment counts as a quote.
# Words that do not say what a comment is about, so they do not join two topics.
GENERIC_WORDS = frozenset(
    tokenize(
        "team work sprint thing things time good great bad better worse more less lot really "
        "went took again too got made make need feel felt also still very everyone people"
    )
)
_SPECIFIC = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b|\b\d[\d.,:/-]*\b")
_EMAIL = re.compile(r"\S+@\S+")
_WORD = re.compile(r"[a-z0-9']+")


@dataclass(frozen=True)
class Comment:
    """A comment as a model sees it: a short label that exists only during this analysis."""

    label: str  # Such as "c3".
    category: FeedbackCategory
    text: str


class DraftTheme(BaseModel):
    title: str = Field(max_length=200)
    summary: str = Field(max_length=1000)
    category: FeedbackCategory
    comment_ids: list[str] = Field(default_factory=list)


class ThemeDraft(BaseModel):
    themes: list[DraftTheme] = Field(default_factory=list)


def group_topics(topics: dict[str, str]) -> list[list[str]]:
    """Comments whose topics share a meaningful word, largest group first. Each comment is in
    exactly one group."""
    labels = list(topics)
    parent = {label: label for label in labels}

    def root(label: str) -> str:
        while parent[label] != label:
            parent[label] = parent[parent[label]]
            label = parent[label]
        return label

    owner: dict[str, str] = {}
    for label in labels:
        for word in set(tokenize(topics[label])) - GENERIC_WORDS:
            if word in owner:
                parent[root(label)] = root(owner[word])
            else:
                owner[word] = label
    groups: dict[str, list[str]] = {}
    for label in labels:
        groups.setdefault(root(label), []).append(label)
    return sorted(groups.values(), key=lambda group: (-len(group), group[0]))


def check_themes(
    draft: ThemeDraft, comments: Sequence[Comment], names: Iterable[str], expected: int
) -> list[str]:
    """What is wrong with the themes, in words that a model can act on. Empty means they may be
    shown. `expected` is how many groups of two or more comments there are."""
    by_label = {comment.label: comment for comment in comments}
    named = _names_pattern(names)
    problems = []
    if expected and not draft.themes:
        problems.append("Write a theme for each group of two or more comments.")
    for theme in draft.themes:
        title = theme.title.strip() or "(untitled)"
        cited = [by_label[label] for label in dict.fromkeys(theme.comment_ids) if label in by_label]
        if len(cited) < MIN_COMMENTS:
            problems.append(f"Theme '{title}' must list at least two comment IDs from the list.")
        words = len(theme.title.split())
        if not words or words > MAX_TITLE_WORDS or len(theme.title) > MAX_TITLE:
            problems.append(f"Theme '{title}' needs a title of up to six words.")
        if not theme.summary.strip() or len(theme.summary) > MAX_SUMMARY:
            problems.append(f"Theme '{title}' needs a summary of one or two sentences.")
        text = f"{theme.title}\n{theme.summary}"
        if (named and named.search(text)) or _EMAIL.search(text):
            problems.append(f"Theme '{title}' names a person. Describe the topic, not people.")
        if any(_copies(text, comment.text) for comment in comments):
            problems.append(f"Theme '{title}' copies a comment word for word. Use your own words.")
        sources = " ".join(comment.text for comment in cited)
        for specific in dict.fromkeys(_SPECIFIC.findall(text)):
            if specific not in sources:
                problems.append(
                    f"Theme '{title}' mentions '{specific}', which its comments do not."
                )
    return problems


def to_themes(draft: ThemeDraft, comments: Sequence[Comment]) -> list[RetroTheme]:
    """Checked themes as they are stored: with a count, never with the comments' labels. The
    category comes from the comments, not from the model."""
    by_label = {comment.label: comment for comment in comments}
    themes = []
    for theme in draft.themes:
        cited = [by_label[label] for label in dict.fromkeys(theme.comment_ids) if label in by_label]
        themes.append(
            RetroTheme(
                title=theme.title.strip(),
                summary=theme.summary.strip(),
                category=main_category(comment.category for comment in cited),
                comment_count=len(cited),
            )
        )
    return themes


# When a theme's comments are evenly split, it is treated as something to improve, so that an
# action is proposed for it rather than none.
_CATEGORY_ORDER = (FeedbackCategory.TO_IMPROVE, FeedbackCategory.IDEA, FeedbackCategory.WENT_WELL)


def main_category(categories: Iterable[FeedbackCategory]) -> FeedbackCategory:
    counts = Counter(categories)
    return max(
        _CATEGORY_ORDER, key=lambda category: (counts[category], -_CATEGORY_ORDER.index(category))
    )


def template_themes(
    groups: Sequence[Sequence[str]],
    comments: Sequence[Comment],
    topics: dict[str, str],
    names: Iterable[str],
) -> list[RetroTheme]:
    """Themes from counts alone, for when the model's themes keep failing the checks."""
    by_label = {comment.label: comment for comment in comments}
    named = _names_pattern(names)
    themes = []
    for number, group in enumerate(groups, start=1):
        counts = Counter(by_label[label].category for label in group)
        topic = Counter(topics[label] for label in group).most_common(1)[0][0].strip()
        if not topic or (named and named.search(topic)) or _EMAIL.search(topic):
            topic = f"Topic {number}"
        parts = [
            f"{counts[category]} {wording}"
            for category, wording in (
                (FeedbackCategory.WENT_WELL, "went well"),
                (FeedbackCategory.TO_IMPROVE, "to improve"),
                (FeedbackCategory.IDEA, "ideas"),
            )
            if counts[category]
        ]
        themes.append(
            RetroTheme(
                title=topic[:MAX_TITLE].capitalize(),
                summary=f"{len(group)} comments about {topic}: {', '.join(parts)}.",
                category=main_category(counts.elements()),
                comment_count=len(group),
            )
        )
    return themes


def names_a_person(text: str, names: Iterable[str]) -> bool:
    named = _names_pattern(names)
    return bool((named and named.search(text)) or _EMAIL.search(text))


def _names_pattern(names: Iterable[str]) -> re.Pattern[str] | None:
    words = sorted({name.strip() for name in names if name.strip()}, key=len, reverse=True)
    if not words:
        return None
    return re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b", re.IGNORECASE)


def _copies(text: str, comment: str) -> bool:
    words = _WORD.findall(comment.casefold())
    if len(words) < COPIED_WORDS:
        return False
    written = f" {' '.join(_WORD.findall(text.casefold()))} "
    return any(
        f" {' '.join(words[start : start + COPIED_WORDS])} " in written
        for start in range(len(words) - COPIED_WORDS + 1)
    )
