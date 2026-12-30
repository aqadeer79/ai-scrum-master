"""Find sources, let the agent answer from them, and check its citations (F6)."""

import logging
import re

from google.adk import Workflow
from google.adk.agents.context import Context
from google.adk.events import Event
from pydantic import BaseModel

from scrum_master.agents.deps import AgentDeps, names_in_use
from scrum_master.agents.knowledge.agent import build_knowledge_agent
from scrum_master.agents.knowledge.board import (
    describe_board,
    describe_list,
    read_board,
    read_question,
)
from scrum_master.agents.knowledge.sources import (
    FALLBACK,
    Answer,
    Source,
    Sources,
    describe_ticket,
)
from scrum_master.agents.nodes import node
from scrum_master.agents.turns import Reply, Turn, say
from scrum_master.contracts import ModelTask, Role, SampledAnswer, TeamMember, Ticket
from scrum_master.jira_mcp.client import JiraToolError
from scrum_master.llm.embeddings import EmbeddingError
from scrum_master.rag.knowledge_base import Passage

logger = logging.getLogger(__name__)
TASK = ModelTask.KNOWLEDGE_ANSWER
MAX_TICKETS = 3
_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
# Questions that the board may answer when the documents do not.
_ABOUT_WORK = re.compile(
    r"\b(?:tickets?|stor(?:y|ies)|bugs?|defects?|tasks?|sprint|board|assign\w*|block(?:ed|ers?)"
    r"|working on|in test|in development)\b",
    re.IGNORECASE,
)


class Material(BaseModel):
    """What the answer will be based on."""

    turn: Turn
    role: Role
    kb_version: str
    sources: list[Source]
    tickets: list[Source]


def build_knowledge_workflow(deps: AgentDeps) -> Workflow:
    async def find_sources(ctx: Context, node_input: Turn):
        """Look for an earlier answer, then for passages and tickets. The search uses the role
        from the member directory."""
        turn = node_input
        member = await deps.members.get(turn.actor_id)
        if listed := await list_tickets(deps, member, turn.text):
            yield say(_reply(listed, turn))
            return
        version = (await deps.knowledge.live()).version
        # What someone is working on changes at any time, and the cache is shared by role.
        about_someone = await _about_someones_work(deps, turn)
        if not (about_someone or _KEY.search(turn.text)) and (
            known := await _recall(deps, member.role, version, turn.text)
        ):
            yield say(_reply(known, turn))
            return
        passages, tickets = await find(deps, member.role, turn.team_id, turn.text)
        if about_someone or (not passages and not tickets and _ABOUT_WORK.search(turn.text)):
            tickets = [*tickets, *await _board(deps, turn.team_id)]
        if not passages and not tickets:
            yield say(_reply(Answer(text=FALLBACK), turn))
            return
        material = Material(
            turn=turn,
            role=member.role,
            kb_version=version,
            sources=Sources().add(passages),
            tickets=tickets,
        )
        yield Event(output=material, route="found")

    async def write_answer(ctx: Context, node_input: Material):
        """Let the agent answer, and post it only if its citations are real."""
        material, turn = node_input, node_input.turn
        sources = Sources([*material.tickets, *material.sources])
        sources.uses_jira = bool(material.tickets)
        asker = await deps.members.get(turn.actor_id)
        checked = await answer(ctx, deps, asker, turn.text, sources)
        # Answers are kept by role, so one that names the asker is not for anyone else.
        personal = any(name in checked.text for name in asker.names)
        if checked.citations and not sources.uses_jira and not personal:
            await _remember(deps, material, checked)
        if checked.citations and sources.can_judge(checked.citations):
            deps.on_answer(
                SampledAnswer(
                    question_id=turn.message_id,
                    team_id=turn.team_id,
                    answer=checked.text,
                    sources=sources.render(),
                )
            )
        yield say(_reply(checked, turn))

    return Workflow(
        name="ask_the_scrum_master",
        edges=[("START", node(find_sources), {"found": node(write_answer, pauses=True)})],
    )


async def find(
    deps: AgentDeps, role: Role, team_id: str, question: str
) -> tuple[list[Passage], list[Source]]:
    """Passages for this role, and the current state of up to three tickets that it names."""
    passages = await deps.knowledge.search(question, role, expand=True)
    members = await deps.team_members(team_id)
    tickets = []
    for key in list(dict.fromkeys(_KEY.findall(question)))[:MAX_TICKETS]:
        try:
            ticket = await deps.knowledge_jira.read("get_issue", Ticket, issue_key=key)
        except JiraToolError:
            continue  # There is no such ticket, or Jira is down. The documents may do.
        tickets.append(describe_ticket(ticket, members))
    return passages, tickets


async def list_tickets(deps: AgentDeps, asker: TeamMember, question: str) -> Answer | None:
    """The tickets that a plain question asks for, or None if it asks something else."""
    members = await deps.team_members(asker.team_id)
    wanted = read_question(question, asker.member_id, members)
    if wanted is None:
        return None
    try:
        sprint, tickets = await read_board(deps)
    except JiraToolError as error:
        logger.warning("Cannot list tickets, because of %s", error)
        return Answer(text="I can't reach Jira right now, so I can't list tickets. Try again soon.")
    return describe_list(wanted, sprint, tickets, asker.member_id, members)


async def _about_someones_work(deps: AgentDeps, turn: Turn) -> bool:
    """Whether the question is about the asker's work, or that of someone it names."""
    names = map(re.escape, names_in_use(await deps.team_members(turn.team_id)))
    person = rf"\b(?:my|mine|{'|'.join(names)})\b"
    return bool(_ABOUT_WORK.search(turn.text) and re.search(person, turn.text, re.IGNORECASE))


async def _board(deps: AgentDeps, team_id: str) -> list[Source]:
    try:
        sprint, tickets = await read_board(deps)
    except JiraToolError:
        return []
    return [describe_board(sprint, tickets, await deps.team_members(team_id))]


async def answer(
    ctx: Context, deps: AgentDeps, asker: TeamMember, question: str, sources: Sources
) -> Answer:
    """Let the agent answer from `sources`, and keep the answer only if its citations are real."""
    agent, prompt = build_knowledge_agent(deps, asker, sources, question)
    text = await ctx.run_node(agent, node_input=prompt)
    checked, verdicts = sources.check(str(text or ""))
    for verdict in verdicts:
        deps.on_verdict(verdict)
    return checked


def _reply(answer: Answer, turn: Turn) -> Reply:
    return Reply(text=answer.text, reply_to=turn.actor_id, citations=tuple(answer.citations))


async def _recall(deps: AgentDeps, role: Role, version: str, question: str) -> Answer | None:
    try:
        found = await deps.answers.get(TASK, role, version, question)
    except EmbeddingError as error:
        logger.warning("Cannot look for an earlier answer, because of %s", error)
        return None
    if found is None:
        return None
    await deps.router.record_cache_hit(TASK)
    return Answer.model_validate(found)


async def _remember(deps: AgentDeps, material: Material, answer: Answer) -> None:
    try:
        await deps.answers.put(
            TASK,
            material.role,
            material.kb_version,
            material.turn.text,
            answer.model_dump(mode="json"),
        )
    except EmbeddingError as error:
        logger.warning("Cannot keep the answer for later, because of %s", error)
