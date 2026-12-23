"""From a free-form message to one record per ticket (R5)."""

from datetime import date

from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field, ValidationError

from scrum_master.agents.deps import AgentDeps, find_member
from scrum_master.agents.grounding import is_quoted, is_supported, mentions
from scrum_master.contracts import (
    Absence,
    Blocker,
    ModelTask,
    QaResult,
    Role,
    Standup,
    TeamMember,
    Ticket,
    TicketEvidence,
    TicketStatus,
    TicketUpdate,
)
from scrum_master.llm.adapters import structured_model
from scrum_master.prompts.library import load_prompt

QUOTED_FIELDS = ("merge_request_url", "build_version", "test_environment", "deployed_version")
NOTE_FIELDS = ("work_start_note", "testing_notes", "release_confirmation")
BLOCKER_FIELDS = tuple(Blocker.model_fields)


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


def extraction_chain(deps: AgentDeps) -> Runnable[dict[str, str], StandupExtraction]:
    prompt = load_prompt("standup_extraction", 2)
    return RunnableLambda(lambda values: prompt.render(**values)) | structured_model(
        deps.router, ModelTask.STANDUP_EXTRACTION, StandupExtraction
    )


async def extract(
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


def _absence(extracted: StandupExtraction, member_id: str, today: date) -> Absence | None:
    first = extracted.away_from or extracted.away_until
    if first is None:
        return None
    last = extracted.away_until or first
    if last < first or last < today:
        return None
    return Absence(member_id=member_id, first_day=first, last_day=last)
