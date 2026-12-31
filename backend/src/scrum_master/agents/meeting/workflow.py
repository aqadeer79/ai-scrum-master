"""The meeting workflow: gather details, find times, let the requester choose, and book (F2)."""

from datetime import timedelta
from hashlib import sha256

from google.adk import Workflow
from google.adk.agents.context import Context
from google.adk.events import Event
from pydantic import BaseModel

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.meeting.extraction import MeetingDetails, extract
from scrum_master.agents.nodes import node
from scrum_master.agents.standup.wording import join
from scrum_master.agents.turns import Reply, Turn, answer_to, ask, say
from scrum_master.calendar.base import CalendarError
from scrum_master.calendar.slots import find_slots
from scrum_master.contracts import (
    AuditOutcome,
    AuditRecord,
    MeetingRequest,
    MeetingStatus,
    PolicyDecision,
    Prompt,
    PromptKind,
    PromptOption,
    TeamConfig,
    TimeSlot,
)

NONE = "none"


class MeetingWork(BaseModel):
    """Passed from node to node while one request is handled."""

    turn: Turn
    details: MeetingDetails | None = None
    request: MeetingRequest | None = None
    choice: str | None = None


def build_meeting_workflow(deps: AgentDeps) -> Workflow:
    async def gather_details(ctx: Context, node_input: Turn):
        """Read the request, and ask once for everything that is missing (R11)."""
        turn, team = node_input, deps.team(node_input.team_id)
        requester = await deps.members.get(turn.actor_id)
        prompt = Prompt(
            prompt_id=f"{turn.message_id}-meeting",
            kind=PromptKind.CLARIFICATION,
            for_member=turn.actor_id,
        )
        answer = answer_to(ctx, prompt.prompt_id)
        text = turn.text if answer is None else f"{turn.text}\n{answer}"
        details = await extract(deps, team, requester, text)
        if details.missing and answer is None:
            yield ask(prompt, f"To arrange the meeting I need: {'; '.join(details.missing)}.")
        elif details.missing:
            yield _reply(
                turn,
                f"I still need: {'; '.join(details.missing)}. I have not checked any calendar. "
                "Please send the request again with everything in one message.",
            )
        else:
            yield Event(output=MeetingWork(turn=turn, details=details), route="continue")

    async def find_times(ctx: Context, node_input: MeetingWork):
        """Look up free and busy times, and pick the options in code (R12, R13)."""
        turn, details = node_input.turn, node_input.details
        team = deps.team(turn.team_id)
        members = await deps.team_members(turn.team_id)
        hidden = [members[k].display_name for k in details.participant_ids if not members[k].email]
        if hidden:
            yield _reply(
                turn,
                f"I cannot invite {join(hidden)}, because Jira hides their email address. They can "
                "show it in their Atlassian profile. I have not booked anything.",
            )
            return
        names = {members[key].email: members[key].display_name for key in details.participant_ids}
        groups = [details.google_group] if details.google_group else []
        try:
            busy = await deps.calendar.free_busy(list(names), details.window, groups)
        except CalendarError as error:
            yield _reply(turn, f"I have not booked anything. {error}")
            return

        def name(address: str) -> str:
            return names.get(address) or address.split("@")[0]

        length = timedelta(minutes=details.duration_minutes)
        search = find_slots(details.window, length, busy, team, deps.now())
        request = MeetingRequest(
            # The same message always makes the same request, so a repeat cannot book twice.
            request_id=sha256(turn.message_id.encode()).hexdigest()[:32],
            team_id=turn.team_id,
            requested_by=turn.actor_id,
            participant_ids=tuple(details.participant_ids),
            distribution_list=details.google_group,
            duration_minutes=details.duration_minutes,
            purpose=details.purpose,
            description=details.description,
            window=details.window,
            candidate_slots=search.slots,
            unknown_availability=tuple(name(address) for address in search.unknown),
            status=MeetingStatus.AWAITING_SELECTION
            if search.slots
            else MeetingStatus.NO_COMMON_SLOT,
        )
        await deps.meetings.save(request)
        if search.slots:
            yield Event(output=MeetingWork(turn=turn, request=request), route="continue")
        elif search.conflicting:
            people = join([name(address) for address in search.conflicting])
            yield _reply(
                turn,
                f"There is no time that works for everyone. These people have conflicts: "
                f"{people}. I have not booked anything. Try a wider time window, or change who "
                "attends.",
            )
        else:
            yield _reply(
                turn,
                "That window has no working hours left, so I have not booked anything. Try "
                "another time window.",
            )

    async def choose_slot(ctx: Context, node_input: MeetingWork):
        """Wait for the requester to pick a time."""
        turn, request = node_input.turn, node_input.request
        team = deps.team(turn.team_id)
        prompt = Prompt(
            prompt_id=f"{turn.message_id}-slot",
            kind=PromptKind.SLOT_SELECTION,
            for_member=turn.actor_id,
            options=(
                *(
                    PromptOption(value=str(number), label=describe_slot(slot, team))
                    for number, slot in enumerate(request.candidate_slots, start=1)
                ),
                PromptOption(value=NONE, label="None of these"),
            ),
        )
        answer = answer_to(ctx, prompt.prompt_id)
        if answer is None:
            text = f"When should I book “{request.purpose}”?"
            if request.unknown_availability:
                people = join(list(request.unknown_availability))
                text += f" Availability unknown for {people}, so please check with them."
            yield ask(prompt, text)
            return
        yield Event(output=node_input.model_copy(update={"choice": answer}))

    async def book(ctx: Context, node_input: MeetingWork):
        """Create the one invitation that the requester asked for."""
        turn, choice = node_input.turn, node_input.choice
        team = deps.team(turn.team_id)
        request = await deps.meetings.get(node_input.request.request_id)
        if choice == NONE:
            await deps.meetings.save(request.model_copy(update={"status": MeetingStatus.CANCELLED}))
            yield _reply(turn, "I have not booked anything.")
            return
        slot = request.candidate_slots[int(choice) - 1]
        if slot.start <= deps.now():
            yield _reply(turn, "That time has passed, so I have not booked it. Please ask again.")
            return
        members = await deps.team_members(turn.team_id)
        invited = [members[key].email for key in request.participant_ids]
        if request.distribution_list:
            invited.append(request.distribution_list)
        audited = {
            "requested_by": turn.actor_id,
            "action": "create_meeting",
            "target": f"meeting:{request.request_id}",
            "inputs": {
                "participants": [*request.participant_ids],
                "with_group": request.distribution_list is not None,
                "start": slot.start.isoformat(),
                "end": slot.end.isoformat(),
            },
            "policy": await deps.policy.check_meeting(turn.actor_id, request, slot),
            "before": {"status": request.status},
        }
        if audited["policy"].decision is PolicyDecision.DENIED:
            entry = await deps.audit.record(AuditRecord(**audited, outcome=AuditOutcome.DENIED))
            yield _reply(turn, f"I have not booked it. {entry.policy.clause_text}", entry.action_id)
            return
        try:
            async with deps.audit.track(**audited) as action:
                event = await deps.calendar.create_event(
                    request.request_id, request.purpose, request.description, invited, slot
                )
                action.after = {"status": MeetingStatus.BOOKED, "event_id": event.event_id}
        except CalendarError as error:
            yield _reply(turn, f"I could not book the meeting. {error}", action.action_id)
            return
        await deps.meetings.save(
            request.model_copy(
                update={
                    "status": MeetingStatus.BOOKED,
                    "selected_slot": slot,
                    "meet_link": event.meet_link,
                }
            )
        )
        people = join([members[key].display_name for key in request.participant_ids])
        link = f" Google Meet: {event.meet_link}" if event.meet_link else ""
        yield _reply(
            turn,
            f"Booked “{request.purpose}” for {describe_slot(slot, team)} with "
            f"{people or 'the group'}. Invitations are on their way.{link}",
            action.action_id,
        )

    gather = node(gather_details, pauses=True)
    search = node(find_times)
    return Workflow(
        name="meeting",
        edges=[
            ("START", gather, {"continue": search}),
            (search, {"continue": (choose := node(choose_slot, pauses=True))}),
            (choose, node(book)),
        ],
    )


def describe_slot(slot: TimeSlot, team: TeamConfig) -> str:
    start, end = slot.start.astimezone(team.tz), slot.end.astimezone(team.tz)
    return f"{start:%A %d %B, %H:%M}–{end:%H:%M}"


def _reply(turn: Turn, text: str, *audit_ids: str) -> Event:
    return say(Reply(text=text, reply_to=turn.actor_id, audit_ids=audit_ids))
