"""The stand-up workflow: open, collect, clarify, act through policy, and close (F1).

Agents only read the message. Every change goes through the Jira server, which checks policy.
"""

import logging
from datetime import timedelta

from google.adk import Workflow
from google.adk.agents.context import Context
from google.adk.events import Event
from pydantic import BaseModel, Field

from scrum_master.agents.deps import AgentDeps, find_member
from scrum_master.agents.nodes import node
from scrum_master.agents.standup import wording
from scrum_master.agents.standup.extraction import (
    Drafts,
    TicketDraft,
    extract,
    last_discussed,
)
from scrum_master.agents.turns import Reply, Turn, answer_to, ask, say
from scrum_master.calendar.base import CalendarError
from scrum_master.contracts import (
    Attendance,
    Attendee,
    AuditOutcome,
    Blocker,
    ChannelKind,
    Citation,
    Confirmation,
    ConfirmationKind,
    EvidenceItem,
    PolicyExplanation,
    Prompt,
    PromptKind,
    PromptOption,
    Role,
    Sprint,
    Standup,
    TeamMember,
    Ticket,
    TicketOutcome,
    TicketStatus,
    TimeSlot,
)
from scrum_master.jira_mcp.client import JiraToolError
from scrum_master.policies.engine import VerifiedFacts, merge_evidence
from scrum_master.rag.knowledge_base import SimilarBlocker

logger = logging.getLogger(__name__)

# Evidence that someone can supply by answering a question. The rest comes from Jira.
ASKABLE = {
    EvidenceItem.WORK_START_NOTE,
    EvidenceItem.MERGE_REQUEST_URL,
    EvidenceItem.BUILD_VERSION,
    EvidenceItem.TESTING_NOTES,
    EvidenceItem.TEST_ENVIRONMENT,
    EvidenceItem.DEPLOYED_VERSION,
    EvidenceItem.RELEASE_CONFIRMATION,
}
EXPIRED = "expired"
YES, NO = "yes", "no"


class StandupWork(BaseModel):
    """Passed from node to node while one message is handled."""

    turn: Turn
    drafts: Drafts = Field(default_factory=Drafts)
    outcomes: list[TicketOutcome] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    follow_ups: list[Reply] = Field(default_factory=list)


def build_open_node(deps: AgentDeps):
    async def open_window(ctx: Context, node_input: Turn):
        """Open the response window and say who has which tickets (R3)."""
        turn, team = node_input, deps.team(node_input.team_id)
        sprint = await deps.jira.read("get_active_sprint", Sprint)
        tickets = await deps.jira.read(
            "get_sprint_issues", list[Ticket], sprint_id=sprint.sprint_id
        )
        now = deps.now()
        standup = Standup(
            standup_id=turn.standup_id,
            team_id=turn.team_id,
            opened_at=now,
            closes_at=now + timedelta(minutes=team.standup_window_minutes),
            sprint_name=sprint.name,
            tickets=tuple(tickets),
        )
        await deps.standups.save(standup)
        members = await deps.team_members(turn.team_id)
        closes = standup.closes_at.astimezone(team.tz).strftime("%H:%M")
        yield say(Reply(text=wording.opening(standup, members, closes)))

        waiting = await deps.messages.open_prompts(turn.team_id, ChannelKind.STANDUP)
        asked = {item.prompt.issue_key for item in waiting}
        for ticket in tickets:
            if ticket.status is TicketStatus.READY_TO_SHOWCASE and ticket.issue_key not in asked:
                if card := approval_card(ticket.issue_key, members, turn.standup_id):
                    yield say(card)

    return node(open_window)


def build_update_workflow(deps: AgentDeps) -> Workflow:
    async def collect(ctx: Context, node_input: Turn):
        """Turn the message into one record per ticket."""
        turn = node_input
        standup = await deps.standups.get(turn.standup_id) if turn.standup_id else None
        if standup is None or not standup.is_open:
            yield say(
                Reply(
                    text="The stand-up is not open, so I have not changed anything. I record "
                    "ticket updates while it is open.",
                    reply_to=turn.actor_id,
                )
            )
            return
        member = await deps.members.get(turn.actor_id)
        context = last_discussed(
            standup,
            turn.actor_id,
            turn.message_id,
            await deps.messages.recent(turn.team_id, turn.channel),
            await deps.standups.outcomes(standup.standup_id),
        )
        drafts = await extract(deps, standup, member, turn.message_id, turn.text, context)
        yield Event(output=StandupWork(turn=turn, drafts=drafts), route="continue")

    async def clarify(ctx: Context, node_input: StandupWork):
        """Ask once for everything that is missing. Nothing has been sent to Jira yet."""
        work, turn = node_input, node_input.turn
        standup = await deps.standups.get(turn.standup_id)
        member = await deps.members.get(turn.actor_id)
        question = await missing_details(deps, work.drafts, standup, member)
        if question is None:
            yield Event(output=work)
            return
        prompt = Prompt(
            prompt_id=f"{turn.message_id}-details",
            kind=PromptKind.CLARIFICATION,
            for_member=turn.actor_id,
        )
        answer = answer_to(ctx, prompt.prompt_id)
        if answer is None:
            yield ask(prompt, question)
            return
        # Read the whole conversation again, so that the answer can refer to the first message.
        text = f"{turn.text}\n{answer}"
        context = work.drafts.context
        drafts = await extract(deps, standup, member, turn.message_id, text, context)
        yield Event(output=work.model_copy(update={"drafts": drafts}))

    async def record_absence(ctx: Context, node_input: StandupWork):
        """Save a declared absence (R4)."""
        work = node_input
        if absence := work.drafts.absence:
            await deps.absences.save(absence)
            days = f"{absence.first_day:%d %B}"
            if absence.last_day != absence.first_day:
                days += f" to {absence.last_day:%d %B}"
            work.notes.append(f"I noted that you are away: {days}.")
        yield Event(output=work)

    async def apply_updates(ctx: Context, node_input: StandupWork):
        """Ask the Jira server for each change. Tickets do not affect each other."""
        work = node_input
        standup = await deps.standups.get(work.turn.standup_id)
        if not standup.is_open:
            work.drafts = Drafts()
            work.notes.append("The stand-up closed before you answered, so I changed nothing.")
        for draft in work.drafts.tickets:
            outcome = await apply_update(deps, draft, standup)
            await deps.standups.save_outcome(outcome)
            work.outcomes.append(outcome)
        yield Event(output=work)

    async def flag_blockers(ctx: Context, node_input: StandupWork):
        """Flag blocked tickets, recall similar ones, and tell the owner (R9, R26)."""
        work, turn = node_input, node_input.turn
        members = await deps.team_members(turn.team_id)
        for position, draft in enumerate(work.drafts.tickets):
            if not draft.blocker:
                continue
            key = draft.update.issue_key
            if missing := draft.missing_blocker_fields:
                fields = wording.join([name.replace("_", " ") for name in missing])
                work.notes.append(f"I did not flag {key}, because I still need: {fields}.")
                continue
            blocker = Blocker(**draft.blocker)
            outcome = work.outcomes[position]
            try:
                result = await deps.jira.write(
                    "flag_blocker",
                    turn.actor_id,
                    f"{draft.update.update_id}:flag",
                    issue_key=key,
                    **draft.blocker,
                )
            except JiraToolError as error:
                work.outcomes[position] = outcome.model_copy(update={"problem": str(error)})
                continue
            work.outcomes[position] = TicketOutcome(
                update=outcome.update.model_copy(update={"blocker": blocker}),
                results=(*outcome.results, result),
                problem=outcome.problem,
            )
            await deps.standups.save_outcome(work.outcomes[position])
            if result.outcome is AuditOutcome.SUCCEEDED:
                similar = await _similar(deps, blocker, members[turn.actor_id].role)
                work.notes += [wording.similar_blocker(item) for item in similar]
                work.citations += [item.citation for item in similar]
                work.follow_ups += _tell_owner(blocker, key, turn, members)
        yield Event(output=work)

    async def clear_blockers(ctx: Context, node_input: StandupWork):
        """Clear flags only after the person confirms that the blocker is solved (R10)."""
        work, turn = node_input, node_input.turn
        solved = [
            (position, draft)
            for position, draft in enumerate(work.drafts.tickets)
            if draft.resolution and not draft.blocker
        ]
        if not solved:
            yield Event(output=work)
            return
        prompt = Prompt(
            prompt_id=f"{turn.message_id}-resolved",
            kind=PromptKind.CONFIRM_RESOLVED,
            for_member=turn.actor_id,
            options=(
                PromptOption(value=YES, label="Yes, clear it"),
                PromptOption(value=NO, label="No, keep it"),
            ),
        )
        answer = answer_to(ctx, prompt.prompt_id)
        if answer is None:
            keys = wording.join([draft.update.issue_key for _, draft in solved])
            yield ask(prompt, f"Is the blocker on {keys} fully resolved?")
            return
        for position, draft in solved if answer == YES else ():
            work.outcomes[position] = await clear_blocker(deps, draft, work.outcomes[position])
            await deps.standups.save_outcome(work.outcomes[position])
        if answer != YES:
            work.notes.append("I left the blocker in place.")
        yield Event(output=work)

    async def respond(ctx: Context, node_input: StandupWork):
        """Report what really happened to each ticket."""
        work, turn = node_input, node_input.turn
        lines = [wording.describe_outcome(outcome) for outcome in work.outcomes]
        if (key := work.drafts.assumed) and work.outcomes:
            lines.append(f"You did not name a ticket, so I used {key}, the last one you mentioned.")
        text = "\n".join(filter(None, [*lines, *work.notes]))
        yield say(
            Reply(
                text=text or "I could not match that to a ticket, so I changed nothing.",
                reply_to=turn.actor_id,
                outcomes=tuple(work.outcomes),
                citations=tuple(dict.fromkeys(work.citations)),
            )
        )
        members = await deps.team_members(turn.team_id)
        for result in (result for outcome in work.outcomes for result in outcome.results):
            if (
                result.tool == "request_transition"
                and result.outcome is AuditOutcome.SUCCEEDED
                and result.status is TicketStatus.READY_TO_SHOWCASE
            ):
                if card := approval_card(result.issue_key, members, turn.message_id):
                    work.follow_ups.append(card)
        for reply in work.follow_ups:
            yield say(reply)

    first = node(collect)
    return Workflow(
        name="standup_update",
        edges=[
            (
                "START",
                first,
                {"continue": (ask_once := node(clarify, pauses=True))},
            ),
            (
                ask_once,
                node(record_absence),
                node(apply_updates),
                node(flag_blockers),
                node(clear_blockers, pauses=True),
                node(respond),
            ),
        ],
    )


def build_close_workflow(deps: AgentDeps) -> Workflow:
    async def check_absences(ctx: Context, node_input: Turn):
        """Decide who responded, who is excused, and who is missing (R4, AE1, AE2)."""
        turn = node_input
        standup = await deps.standups.get(turn.standup_id)
        if standup is None or not standup.is_open:
            return
        for message in await deps.messages.open_prompts(turn.team_id, ChannelKind.STANDUP):
            if message.prompt.kind in (PromptKind.CLARIFICATION, PromptKind.CONFIRM_RESOLVED):
                await deps.messages.close_prompt(message.prompt.prompt_id, EXPIRED)
        attendees = await attendance(deps, standup)
        yield Event(output=standup.model_copy(update={"attendees": attendees}), route="continue")

    async def close_and_summarize(ctx: Context, node_input: Standup):
        """Close the window and post the summary."""
        standup = node_input
        members = await deps.team_members(standup.team_id)
        outcomes = await deps.standups.outcomes(standup.standup_id)
        text = wording.summary(standup, outcomes, members)
        await deps.standups.save(
            standup.model_copy(update={"closed_at": deps.now(), "summary": text})
        )
        yield say(Reply(text=text, outcomes=wording.approved(outcomes)))

    return Workflow(
        name="standup_close",
        edges=[("START", node(check_absences), {"continue": node(close_and_summarize)})],
    )


async def missing_details(
    deps: AgentDeps, drafts: Drafts, standup: Standup, member: TeamMember
) -> str | None:
    """One question covering every gap, or None."""
    if not drafts.tickets:
        if drafts.absence:
            return None
        if len(drafts.context) > 1:
            return f"Which ticket do you mean: {' or '.join(drafts.context)}?"
        return "Which ticket is this about, and what changed on it?"
    questions = []
    snapshot = {ticket.issue_key: ticket for ticket in standup.tickets}
    for draft in drafts.tickets:
        key, target = draft.update.issue_key, draft.update.intended_status
        if fields := draft.missing_blocker_fields:
            names = wording.join([name.replace("_", " ") for name in fields])
            questions.append(f"To flag {key} as blocked I need: {names}.")
        ticket = snapshot.get(key)
        if target is None or ticket is None:
            continue
        explanation = await _explain(deps, ticket, draft, target)
        # If the person may not make this move anyway, the Jira server's refusal explains why.
        if explanation.gate is None or member.role not in explanation.gate.allowed_roles:
            continue
        if member.role is Role.DEV and ticket.assignee_id != member.member_id:
            continue
        if any(item in ASKABLE for item in explanation.missing_evidence):
            # They may have added it since the stand-up opened, here or in Jira itself.
            try:
                ticket = await deps.jira.read("get_issue", Ticket, issue_key=key)
            except JiraToolError:
                logger.warning("Could not read %s again before asking for evidence", key)
            explanation = await _explain(deps, ticket, draft, target)
        if gaps := [item for item in explanation.missing_evidence if item in ASKABLE]:
            questions.append(f"To move {key} to {target} I need {wording.evidence_list(gaps)}.")
    return "\n".join(questions) or None


async def _explain(
    deps: AgentDeps, ticket: Ticket, draft: TicketDraft, target: TicketStatus
) -> PolicyExplanation:
    evidence = merge_evidence(ticket.evidence, draft.update.evidence)
    ticket = ticket.model_copy(update={"evidence": evidence})
    return await deps.policy.explain(ticket, target, VerifiedFacts())


async def apply_update(deps: AgentDeps, draft: TicketDraft, standup: Standup) -> TicketOutcome:
    update = draft.update
    key, actor, results = update.issue_key, update.member_id, []
    evidence = update.evidence.model_dump(mode="json", exclude_defaults=True)
    current = next((item.status for item in standup.tickets if item.issue_key == key), None)

    async def write(tool: str, step: str, **arguments):
        result = await deps.jira.write(
            tool, actor, f"{update.update_id}:{step}", issue_key=key, **arguments
        )
        results.append(result)
        return result

    problem = ""
    try:
        if update.intended_status and update.intended_status is not current:
            moved = await write(
                "request_transition",
                "move",
                target_status=update.intended_status,
                evidence=evidence,
            )
            # Keep what they did give, so that next time they only add what was missing.
            if evidence and moved.policy and moved.policy.missing_evidence:
                await write("update_evidence_fields", "evidence", evidence=evidence)
        elif evidence:
            await write("update_evidence_fields", "evidence", evidence=evidence)
        elif not draft.blocker and not draft.resolution:
            await write("add_comment", "note", body=update.progress)
    except JiraToolError as error:
        problem = str(error)
    return TicketOutcome(update=update, results=tuple(results), problem=problem)


async def _similar(deps: AgentDeps, blocker: Blocker, role: Role) -> list[SimilarBlocker]:
    """Advice only, so a problem here must not spoil the update (R26)."""
    try:
        return await deps.knowledge.similar_blockers(blocker, role)
    except Exception:
        logger.exception("Could not look for similar blockers")
        return []


async def clear_blocker(
    deps: AgentDeps, draft: TicketDraft, outcome: TicketOutcome
) -> TicketOutcome:
    update = draft.update
    confirmation = Confirmation(
        confirmation_id=f"{update.update_id}:resolved",
        kind=ConfirmationKind.BLOCKER_RESOLVED,
        target=update.issue_key,
        confirmed_by=update.member_id,
    )
    await deps.confirmations.add(confirmation)
    try:
        result = await deps.jira.write(
            "clear_blocker",
            update.member_id,
            f"{update.update_id}:clear",
            issue_key=update.issue_key,
            resolution_note=draft.resolution,
            confirmation_id=confirmation.confirmation_id,
        )
    except JiraToolError as error:
        return outcome.model_copy(update={"problem": str(error)})
    if result.outcome is AuditOutcome.SUCCEEDED:
        update = update.model_copy(update={"blocker_resolution": draft.resolution})
    return outcome.model_copy(update={"update": update, "results": (*outcome.results, result)})


async def attendance(deps: AgentDeps, standup: Standup) -> tuple[Attendee, ...]:
    """Developers and QA are expected. Calendars show only that someone is busy, never why."""
    members = await deps.team_members(standup.team_id)
    expected = [m for m in members.values() if m.role in (Role.DEV, Role.QA)]
    responded = {
        outcome.update.member_id for outcome in await deps.standups.outcomes(standup.standup_id)
    }
    day = standup.opened_at.astimezone(deps.team(standup.team_id).tz).date()
    away = {m.member_id for m in expected if await deps.absences.is_away(m.member_id, day)}
    silent = [m for m in expected if m.member_id not in responded | away]
    window = TimeSlot(start=standup.opened_at, end=standup.closes_at)
    try:
        emails = [m.email for m in silent if m.email]
        busy = await deps.calendar.free_busy(emails, window) if emails else {}
    except CalendarError:
        busy = {}

    def attendee(member: TeamMember) -> Attendee:
        kind, note = Attendance.MISSING, ""
        if member.member_id in responded:
            kind = Attendance.RESPONDED
        elif member.member_id in away:
            kind, note = Attendance.EXCUSED, "said they would be away"
        elif (times := busy.get(member.email)) is None:
            note = "calendar not available"
        elif _covers(times, window):
            kind, note = Attendance.EXCUSED, "calendar shows busy"
        return Attendee(member_id=member.member_id, attendance=kind, note=note)

    return tuple(attendee(member) for member in expected)


def _covers(times: tuple[TimeSlot, ...], window: TimeSlot) -> bool:
    reached = window.start
    for item in sorted(times, key=lambda item: item.start):
        if item.start > reached:
            break
        reached = max(reached, item.end)
    return reached >= window.end


def _tell_owner(
    blocker: Blocker, issue_key: str, turn: Turn, members: dict[str, TeamMember]
) -> list[Reply]:
    """Notify the person who is needed, and offer to arrange a meeting (AE5)."""
    owner = find_member(blocker.desired_owner, members)
    asker = members[turn.actor_id].display_name
    if owner is None or owner.member_id == turn.actor_id:
        return []
    offer = Prompt(
        prompt_id=f"{turn.message_id}-{issue_key}-meet",
        kind=PromptKind.SUGGESTION,
        for_member=turn.actor_id,
        issue_key=issue_key,
        options=(
            PromptOption(
                value=f"Schedule a 30 minute meeting with {owner.display_name} in the next "
                f"2 days about the blocker on {issue_key}. We will discuss: "
                f"{blocker.description}",
                label="Find a time",
            ),
            PromptOption(value=NO, label="No thanks"),
        ),
    )
    return [
        Reply(
            text=f"{owner.display_name}, {asker} needs your help with {issue_key}: "
            f"{blocker.description.rstrip('.')}. Impact: {blocker.impact.rstrip('.')}.",
            reply_to=owner.member_id,
        ),
        Reply(
            text=f"Do you want me to find a time with {owner.display_name}?",
            reply_to=turn.actor_id,
            prompt=offer,
        ),
    ]


def approval_card(issue_key: str, members: dict[str, TeamMember], cause: str) -> Reply | None:
    """Ask the PDM to approve a release (F7)."""
    pdm = next((member for member in members.values() if member.role is Role.PDM), None)
    if pdm is None:
        return None
    return Reply(
        text=f"{pdm.display_name}, {issue_key} has passed QA. Do you approve it for release?",
        reply_to=pdm.member_id,
        prompt=Prompt(
            prompt_id=f"{cause}-{issue_key}-approval",
            kind=PromptKind.PDM_APPROVAL,
            for_member=pdm.member_id,
            issue_key=issue_key,
            options=(
                PromptOption(value="approve", label="Approve"),
                PromptOption(value="decline", label="Decline"),
            ),
        ),
    )
