"""From a free-form message to one record per ticket (R5)."""

import re
from collections.abc import Sequence
from datetime import date

from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field, ValidationError

from scrum_master.agents.deps import AgentDeps, find_member
from scrum_master.agents.grounding import is_quoted, is_supported, mentions
from scrum_master.contracts import (
    Absence,
    Blocker,
    ChannelMessage,
    ModelTask,
    QaResult,
    Role,
    Standup,
    TeamMember,
    Ticket,
    TicketEvidence,
    TicketOutcome,
    TicketStatus,
    TicketUpdate,
)
from scrum_master.llm.adapters import structured_model
from scrum_master.prompts.library import load_prompt

QUOTED_FIELDS = ("merge_request_url", "build_version", "test_environment", "deployed_version")
NOTE_FIELDS = ("work_start_note", "testing_notes", "release_confirmation")
BLOCKER_FIELDS = tuple(Blocker.model_fields)
_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b", re.IGNORECASE)
# Words that point back at something already said: "it also needs a review".
_POINTS_BACK = re.compile(r"\b(?:it|its|it's|this|that|same|(?:the|my) ticket)\b", re.IGNORECASE)

# What a person says to hand a ticket over. Links and "testing notes:" are evidence, not a request.
_NOT_A_REQUEST = re.compile(r"https?://\S+|\btest(?:ing)? notes?\b", re.IGNORECASE)
_HANDS_OVER = re.compile(
    r"\b(?:ready|mov(?:e|ed|es|ing)|mark(?:ed)?|set|status|transition\w*|qa|testers?|hand\w*"
    r"|pass(?:ed|ing)? (?:it )?(?:on|over|to)|done|finish\w*|complet\w*"
    r"|(?:for|to|into) test(?:ing)?|(?:can|please|could) (?:be )?test(?:ed)?)\b",
    re.IGNORECASE,
)


class ExtractedUpdate(BaseModel):
    """What the model returns for one ticket. Nothing here is trusted yet."""

    issue_key: str
    progress: str = ""
    intended_status: TicketStatus | None = None
    work_start_note: str | None = None
    merge_request_url: str | None = None
    build_version: str | None = None
    testing_notes: str | None = None
    qa_owner: str | None = None
    test_environment: str | None = None
    qa_result: QaResult | None = None
    deployed_version: str | None = None
    release_confirmation: str | None = None
    blocker_description: str | None = None
    blocker_impact: str | None = None
    blocker_dependency: str | None = None
    blocker_desired_owner: str | None = None
    blocker_resolution: str | None = None


class StandupExtraction(BaseModel):
    updates: list[ExtractedUpdate] = Field(default_factory=list)
    away_from: date | None = None
    away_until: date | None = None


class TicketDraft(BaseModel):
    """A checked record. `blocker` may still be missing some of its fields."""

    update: TicketUpdate
    blocker: dict[str, str] = Field(default_factory=dict)
    resolution: str | None = None

    @property
    def missing_blocker_fields(self) -> list[str]:
        return [name for name in BLOCKER_FIELDS if self.blocker and name not in self.blocker]


class Drafts(BaseModel):
    tickets: list[TicketDraft] = Field(default_factory=list)
    absence: Absence | None = None
    # The tickets that the person last talked about, if this message names none.
    context: list[str] = Field(default_factory=list)

    @property
    def assumed(self) -> str | None:
        """The ticket that code took from the conversation, because the message names none."""
        return self.context[0] if self.tickets and len(self.context) == 1 else None


def extraction_chain(deps: AgentDeps) -> Runnable[dict[str, str], StandupExtraction]:
    prompt = load_prompt("standup_extraction", 2)
    return RunnableLambda(lambda values: prompt.render(**values)) | structured_model(
        deps.router, ModelTask.STANDUP_EXTRACTION, StandupExtraction
    )


def last_discussed(
    standup: Standup,
    member_id: str,
    message_id: str,
    messages: Sequence[ChannelMessage],
    outcomes: Sequence[TicketOutcome],
) -> list[str]:
    """The sprint's tickets in this person's latest message that was about any, in this stand-up.

    Other people's messages do not count, so nobody can steer what someone else's "it" means.
    """
    known = {ticket.issue_key for ticket in standup.tickets}
    # Also covers a ticket that was described, not named.
    updated: dict[str, list[str]] = {}
    for outcome in outcomes:
        updated.setdefault(outcome.update.update_id.partition(":")[0], []).append(
            outcome.update.issue_key
        )
    for message in reversed(messages):
        if (message.run_id or "").startswith(standup.standup_id):
            break  # The message that opened this stand-up.
        if message.member_id != member_id or message.message_id == message_id:
            continue
        named = [key.upper() for key in _KEY.findall(message.text)]
        found = [key for key in (*named, *updated.get(message.message_id, ())) if key in known]
        if found:
            return list(dict.fromkeys(found))
    return []


async def extract(
    deps: AgentDeps,
    standup: Standup,
    member: TeamMember,
    message_id: str,
    text: str,
    context: Sequence[str] = (),
) -> Drafts:
    """Read a message. `context` is what the person last talked about: it is used only when the
    message is about no ticket of its own."""
    if _KEY.search(text) or not context:
        return await _read(deps, standup, member, message_id, text)
    if any(mentions(ticket.summary, text) for ticket in standup.tickets):
        drafts = await _read(deps, standup, member, message_id, text)
        if drafts.tickets or drafts.absence:
            return drafts
    if len(context) > 1:
        # Which one is for the person to say. An absence needs no ticket.
        drafts = await _read(deps, standup, member, message_id, text)
        return drafts.model_copy(update={"context": list(context)})
    (key,) = context
    drafts = await _read(deps, standup, member, message_id, f"{key}: {text}")
    kept = [
        draft.model_copy(
            update={"update": draft.update.model_copy(update={"progress": text.strip()})}
        )
        for draft in drafts.tickets
        if draft.update.issue_key == key and (_says_something(draft) or _POINTS_BACK.search(text))
    ]
    if drafts.absence and not any(_says_something(draft) for draft in kept):
        kept = []
    return drafts.model_copy(update={"tickets": kept, "context": [key]})


def _says_something(draft: TicketDraft) -> bool:
    """More than a remark, such as "no updates today", which need not be about the last ticket."""
    update = draft.update
    return bool(
        update.intended_status
        or update.evidence.model_dump(exclude_defaults=True)
        or draft.blocker
        or draft.resolution
    )


async def _read(
    deps: AgentDeps, standup: Standup, member: TeamMember, message_id: str, text: str
) -> Drafts:
    members = await deps.team_members(standup.team_id)
    today = deps.now().astimezone(deps.team(standup.team_id).tz).date()
    extracted = await extraction_chain(deps).ainvoke(
        {
            "today": today.strftime("%A %Y-%m-%d"),
            "member_names": ", ".join(item.display_name for item in members.values()),
            "tickets": describe_tickets(standup.tickets),
            "message": text,
        }
    )
    drafts: dict[str, TicketDraft] = {}
    for item in extracted.updates:
        draft = _check(item, standup, member, members, message_id, text)
        if draft:
            drafts.setdefault(draft.update.issue_key, draft)
    return Drafts(
        tickets=list(drafts.values()), absence=_absence(extracted, member.member_id, today)
    )


def describe_tickets(tickets: tuple[Ticket, ...]) -> str:
    return "\n".join(
        f"{ticket.issue_key} | {ticket.status} | {ticket.assignee_id} | {ticket.summary}"
        for ticket in tickets
    )


def _check(
    item: ExtractedUpdate,
    standup: Standup,
    member: TeamMember,
    members: dict[str, TeamMember],
    message_id: str,
    text: str,
) -> TicketDraft | None:
    """Keep only what the person really said."""
    key = item.issue_key.strip().upper()
    ticket = next((ticket for ticket in standup.tickets if ticket.issue_key == key), None)
    if not is_quoted(key, text) and not (ticket and mentions(ticket.summary, text)):
        return None  # The model guessed the ticket.

    if item.intended_status is TicketStatus.READY_FOR_TEST and not _asks_for_a_test(text):
        # Models take a link and a build for a request. Without one, only the evidence is kept.
        item = item.model_copy(update={"intended_status": None})
    progress = item.progress if is_supported(item.progress, text) else text
    evidence: dict[str, object] = {}
    for name in QUOTED_FIELDS:
        if (value := getattr(item, name)) and is_quoted(value, text):
            evidence[name] = value.rstrip(".")
    blocker = {
        name: value.strip()
        for name in BLOCKER_FIELDS
        if (value := getattr(item, f"blocker_{name}")) and is_supported(value, text)
    }
    resolution = item.blocker_resolution
    if resolution and not is_supported(resolution, text):
        resolution = None
    for name in NOTE_FIELDS:
        value = getattr(item, name)
        # Models like to file what someone says about a blocker under testing notes too.
        if (
            value
            and is_supported(value, text)
            and (item.intended_status or not (blocker or resolution))
        ):
            evidence[name] = value
    if item.qa_result and item.qa_result.value[:4] in text.casefold():
        evidence["qa_result"] = item.qa_result
    if item.qa_owner and is_quoted(item.qa_owner, text):
        if owner := find_member(item.qa_owner, members):
            evidence["qa_owner"] = owner.member_id

    # What the request itself already says.
    if item.intended_status is TicketStatus.IN_DEVELOPMENT:
        evidence.setdefault("work_start_note", progress)
    if item.intended_status is TicketStatus.IN_TEST and member.role is Role.QA:
        if ticket is None or ticket.evidence.qa_owner is None:
            evidence.setdefault("qa_owner", member.member_id)

    try:
        update = TicketUpdate(
            update_id=f"{message_id}:{key}",
            standup_id=standup.standup_id,
            member_id=member.member_id,
            issue_key=key,
            progress=progress,
            intended_status=item.intended_status,
            evidence=TicketEvidence(**evidence),
        )
    except ValidationError:
        return None  # Not a real ticket key.
    return TicketDraft(update=update, blocker=blocker, resolution=resolution)


def _asks_for_a_test(text: str) -> bool:
    return _HANDS_OVER.search(_NOT_A_REQUEST.sub(" ", text)) is not None


def _absence(extracted: StandupExtraction, member_id: str, today: date) -> Absence | None:
    first = extracted.away_from or extracted.away_until
    if first is None:
        return None
    last = extracted.away_until or first
    if last < first or last < today:
        return None
    return Absence(member_id=member_id, first_day=first, last_day=last)
