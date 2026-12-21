"""Turn anonymous comments into themes and proposed actions, on the local model (F3, R15, R32).

An ADK workflow: tag each comment (an LCEL chain run with `.abatch()`), group the tags in code,
draft themes, check them in code, and redraft with the problems at most twice before falling
back to themes built from counts. Then propose actions. The comments carry no author, and their
labels ("c1", "c2") exist only during this run.
"""

import logging
from collections.abc import Sequence

from google.adk import Runner, Workflow
from google.adk.agents.context import Context
from google.adk.apps import App
from google.adk.events import Event
from google.adk.sessions import InMemorySessionService
from google.genai import types
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.nodes import node
from scrum_master.agents.retro.checks import (
    MIN_COMMENTS,
    Comment,
    ThemeDraft,
    check_themes,
    group_topics,
    names_a_person,
    template_themes,
    to_themes,
)
from scrum_master.contracts import (
    FeedbackCategory,
    ModelTask,
    RetroActionItem,
    RetroTheme,
)
from scrum_master.contracts.retrospective import MAX_ACTION_CHARACTERS
from scrum_master.llm.adapters import structured_model, to_request
from scrum_master.llm.providers import ModelError
from scrum_master.llm.router import ModelRouter
from scrum_master.prompts.library import load_prompt

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3  # The first draft and two redrafts.
MAX_CONCURRENT_TAGS = 4
FALLBACK_TOPIC = "other"


class Tag(BaseModel):
    topic: str = Field(max_length=80)


class ProposedAction(BaseModel):
    theme_id: str
    summary: str = Field(max_length=500)


class ProposedActions(BaseModel):
    actions: list[ProposedAction] = Field(default_factory=list)


class Analysis(BaseModel):
    """What the workflow knows so far. It is passed from node to node and never stored."""

    comments: list[Comment]
    names: list[str]  # Team members' names, which no theme or action may contain.
    topics: dict[str, str] = Field(default_factory=dict)
    groups: list[list[str]] = Field(default_factory=list)
    unthemed: int = 0
    draft: ThemeDraft | None = None
    attempts: int = 0
    problems: list[str] = Field(default_factory=list)
    themes: list[RetroTheme] = Field(default_factory=list)
    template: bool = False
    actions: list[RetroActionItem] = Field(default_factory=list)
    finished: bool = False


def tagging_chain(router: ModelRouter) -> Runnable[dict[str, str], Tag]:
    prompt = load_prompt("retro_tagging", 1)
    return RunnableLambda(lambda values: prompt.render(**values)) | structured_model(
        router, ModelTask.RETRO_THEMES, Tag
    )


def build_retro_workflow(deps: AgentDeps) -> Workflow:
    async def start(ctx: Context, node_input: str):
        yield Event(output=Analysis.model_validate_json(node_input))

    async def tag_comments(ctx: Context, node_input: Analysis):
        """One short topic per comment, all at once."""
        analysis = node_input
        chain = tagging_chain(deps.router)
        inputs = [{"comment": comment.text} for comment in analysis.comments]
        tags = await chain.abatch(
            inputs, config={"max_concurrency": MAX_CONCURRENT_TAGS}, return_exceptions=True
        )
        topics = {}
        for comment, tag in zip(analysis.comments, tags, strict=True):
            if isinstance(tag, Exception):
                logger.warning("A comment could not be tagged: %s", type(tag).__name__)
                topics[comment.label] = FALLBACK_TOPIC
            else:
                topics[comment.label] = tag.topic.strip().casefold() or FALLBACK_TOPIC
        yield Event(output=analysis.model_copy(update={"topics": topics}))

    async def group_comments(ctx: Context, node_input: Analysis):
        """Code groups the topics. Single comments are counted but never turned into themes."""
        analysis = node_input
        everything = group_topics(analysis.topics)
        groups = [group for group in everything if len(group) >= MIN_COMMENTS]
        unthemed = sum(len(group) for group in everything if len(group) < MIN_COMMENTS)
        grouped = analysis.model_copy(update={"groups": groups, "unthemed": unthemed})
        yield Event(output=grouped, route="themes" if groups else "none")

    async def draft_themes(ctx: Context, node_input: Analysis):
        analysis = node_input
        prompt = load_prompt("retro_themes", 1).render(
            groups=_describe_groups(analysis), problems=_describe_problems(analysis.problems)
        )
        try:
            draft = await deps.router.generate_structured(
                ModelTask.RETRO_THEMES, to_request(prompt), ThemeDraft
            )
        except ModelError as error:
            logger.warning("The themes could not be drafted: %s", type(error).__name__)
            draft = ThemeDraft()
        yield Event(
            output=analysis.model_copy(update={"draft": draft, "attempts": analysis.attempts + 1})
        )

    async def check_draft(ctx: Context, node_input: Analysis):
        """Show the themes only if code finds nothing wrong. Otherwise redraft, or give up."""
        analysis = node_input
        problems = check_themes(
            analysis.draft or ThemeDraft(), analysis.comments, analysis.names, len(analysis.groups)
        )
        if not problems:
            themes = to_themes(analysis.draft, analysis.comments)
            yield Event(output=analysis.model_copy(update={"themes": themes}), route="passed")
        elif analysis.attempts < MAX_ATTEMPTS:
            logger.info("Redrafting the themes: %s problems", len(problems))
            yield Event(output=analysis.model_copy(update={"problems": problems}), route="retry")
        else:
            yield Event(output=analysis.model_copy(update={"problems": problems}), route="failed")

    async def use_template(ctx: Context, node_input: Analysis):
        analysis = node_input
        themes = template_themes(
            analysis.groups, analysis.comments, analysis.topics, analysis.names
        )
        yield Event(output=analysis.model_copy(update={"themes": themes, "template": True}))

    async def propose_actions(ctx: Context, node_input: Analysis):
        analysis = node_input
        actions = await _propose(deps.router, analysis.themes, analysis.names)
        yield Event(output=analysis.model_copy(update={"actions": actions, "finished": True}))

    draft, check, propose = node(draft_themes), node(check_draft), node(propose_actions)
    group, template = node(group_comments), node(use_template)
    return Workflow(
        name="retrospective_analysis",
        edges=[
            ("START", node(start), node(tag_comments), group),
            (group, {"themes": draft, "none": propose}),
            (draft, check),
            (check, {"passed": propose, "retry": draft, "failed": template}),
            (template, propose),
        ],
    )


async def analyse(deps: AgentDeps, comments: Sequence[Comment], names: Sequence[str]) -> Analysis:
    """Run the workflow with nothing kept afterwards: its session lives only in memory."""
    workflow = build_retro_workflow(deps)
    runner = Runner(
        app=App(name="retrospective", root_agent=workflow),
        session_service=InMemorySessionService(),
        auto_create_session=True,
    )
    start = Analysis(comments=list(comments), names=list(names))
    message = types.Content(role="user", parts=[types.Part(text=start.model_dump_json())])
    finished = None
    async for event in runner.run_async(user_id="retro", session_id="retro", new_message=message):
        output = event.output
        if isinstance(output, Analysis) and output.finished:
            finished = output
        elif isinstance(output, dict) and output.get("finished"):
            finished = Analysis.model_validate(output)
    if finished is None:
        raise RuntimeError("the analysis did not finish")
    return finished


async def _propose(
    router: ModelRouter, themes: list[RetroTheme], names: Sequence[str]
) -> list[RetroActionItem]:
    """At most one action per theme to improve or idea. Any that fail the checks are left out."""
    wanted = {
        f"t{number}": theme
        for number, theme in enumerate(themes, start=1)
        if theme.category != FeedbackCategory.WENT_WELL
    }
    if not wanted:
        return []
    described = "\n".join(
        f"[{theme_id}] {theme.title} ({theme.category}): {theme.summary}"
        for theme_id, theme in wanted.items()
    )
    prompt = load_prompt("retro_actions", 1).render(themes=described)
    try:
        proposed = await router.generate_structured(
            ModelTask.RETRO_SUGGESTIONS, to_request(prompt), ProposedActions
        )
    except ModelError as error:
        logger.warning("No actions could be proposed: %s", type(error).__name__)
        return []
    actions, seen = [], set()
    for action in proposed.actions:
        summary = " ".join(action.summary.split())
        theme_id = action.theme_id.strip().strip("[]")
        if (
            theme_id in wanted
            and theme_id not in seen
            and summary
            and len(summary) <= MAX_ACTION_CHARACTERS
            and not names_a_person(summary, names)
        ):
            seen.add(theme_id)
            actions.append(RetroActionItem(theme=wanted[theme_id].title, summary=summary))
    return actions


def _describe_groups(analysis: Analysis) -> str:
    by_label = {comment.label: comment for comment in analysis.comments}
    return "\n\n".join(
        f"Group: {analysis.topics[group[0]]}\n"
        + "\n".join(
            f"[{label}] ({by_label[label].category}) {by_label[label].text}" for label in group
        )
        for group in analysis.groups
    )


def _describe_problems(problems: list[str]) -> str:
    if not problems:
        return ""
    listed = "\n".join(f"- {problem}" for problem in problems)
    return f"\nYour previous answer had these problems. Fix them:\n{listed}\n"
