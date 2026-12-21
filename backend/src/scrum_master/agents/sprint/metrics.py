"""The four metric groups, computed from Jira data by code (R17).

Each group also gives its facts, the sentences that the report's text may cite, and the delivery
risks that code finds in it. Fact IDs depend only on the data, so the same data always gives the
same IDs.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import date

from pydantic import BaseModel

from scrum_master.agents.sprint.data import SprintData
from scrum_master.contracts import (
    ChangeField,
    CommitmentMetrics,
    DefectMetrics,
    MetricFact,
    MetricGroup,
    RiskKind,
    RiskSignal,
    Sprint,
    SprintMetrics,
    SprintState,
    SprintVelocity,
    Ticket,
    TicketStatus,
    TicketType,
    VelocityMetrics,
    WorkloadShare,
)

UNASSIGNED = "Nobody"
_PREFIX = {
    MetricGroup.VELOCITY: "v",
    MetricGroup.COMMITMENT: "c",
    MetricGroup.DEFECTS: "d",
    MetricGroup.WORKLOAD: "w",
}


class GroupResult(BaseModel):
    """One metric group: its values, the facts the text may cite, and the risks code found."""

    group: MetricGroup
    velocity: VelocityMetrics | None = None
    commitment: CommitmentMetrics | None = None
    defects: DefectMetrics | None = None
    workload: list[WorkloadShare] | None = None
    facts: list[MetricFact]
    risks: list[RiskSignal] = []
    # Facts that a summary written without a model starts from.
    highlights: list[str] = []


class _Facts:
    def __init__(self, group: MetricGroup) -> None:
        self.group = group
        self.items: list[MetricFact] = []

    def add(self, text: str) -> str:
        """Each fact is one sentence, because the report cites facts sentence by sentence."""
        if re.search(r"[.!?]\s+\S", text):
            raise ValueError(f"a fact must be one sentence: {text}")
        fact_id = f"{_PREFIX[self.group]}{len(self.items) + 1}"
        self.items.append(MetricFact(fact_id=fact_id, group=self.group, text=text))
        return fact_id


# Velocity


def velocity(data: SprintData) -> GroupResult:
    facts = _Facts(MetricGroup.VELOCITY)
    history = []
    for past in data.history:
        done = [ticket for ticket in past.tickets if ticket.status is TicketStatus.DONE]
        completed = _velocity(past.sprint, done)
        history.append(completed)
        if completed.completed_points is None:
            facts.add(
                f"{past.sprint.name} (closed): its completed story points are unavailable, "
                f"because {_keys(completed.unestimated)} {_have(completed.unestimated)} no "
                "story points."
            )
        else:
            facts.add(
                f"{past.sprint.name} (closed) completed {_points(completed.completed_points)}."
            )
    values = [item.completed_points for item in history]
    average = None
    if len(values) > 1 and None not in values:
        average = round(sum(values) / len(values), 1)
        facts.add(
            f"Average completed per closed sprint, from {history[0].name} to "
            f"{history[-1].name}: {_number(average)} story points."
        )
    highlights = (
        [facts.items[-1].fact_id]
        if history and history[-1].sprint_id == data.sprint.sprint_id
        else []
    )
    in_progress = None
    if data.sprint.state is SprintState.ACTIVE:
        done = [ticket for ticket in data.tickets if ticket.status is TicketStatus.DONE]
        in_progress = _velocity(data.sprint, done)
        so_far = in_progress.completed_points
        if so_far is None:
            facts.add(
                f"Done so far in {data.sprint.name}: unavailable, because "
                f"{_keys(in_progress.unestimated)} {_have(in_progress.unestimated)} no story "
                "points."
            )
        else:
            facts.add(f"Done so far in {data.sprint.name}: {_points(so_far)}.")
    if not facts.items:
        facts.add("No closed sprint is available to measure velocity.")
    metrics = VelocityMetrics(
        history=tuple(history), average_points=average, in_progress=in_progress
    )
    return GroupResult(
        group=MetricGroup.VELOCITY, velocity=metrics, facts=facts.items, highlights=highlights
    )


def _velocity(sprint: Sprint, done: list[Ticket]) -> SprintVelocity:
    total, unestimated = _sum_points(done)
    return SprintVelocity(
        sprint_id=sprint.sprint_id,
        name=sprint.name,
        completed_points=total,
        unestimated=unestimated,
    )


# Commitment and spillover


def commitment(data: SprintData) -> GroupResult:
    facts = _Facts(MetricGroup.COMMITMENT)
    sprint, running = data.sprint, data.sprint.state is SprintState.ACTIVE
    current = {ticket.issue_key: ticket for ticket in data.tickets}
    committed = list(data.scope.committed)
    committed_points, committed_unestimated = _sum_points(committed)
    finished = [
        ticket
        for ticket in committed
        if ticket.issue_key in current and current[ticket.issue_key].status is TicketStatus.DONE
    ]
    finished_points, _ = _sum_points(finished)
    added = list(dict.fromkeys(change.issue_key for change in data.scope.added))
    added_points = _optional_sum(
        change.story_points for change in data.scope.added if change.issue_key in added
    )
    removed = list(dict.fromkeys(change.issue_key for change in data.scope.removed))
    unfinished = [ticket for ticket in data.tickets if ticket.status is not TicketStatus.DONE]
    unfinished_points, _ = _sum_points(unfinished)
    not_started = (
        [t.issue_key for t in unfinished if t.status is TicketStatus.TO_DO] if running else []
    )
    blocked = [ticket.issue_key for ticket in data.tickets if ticket.is_flagged]
    unestimated = sorted(
        {*committed_unestimated, *(t.issue_key for t in data.tickets if t.story_points is None)},
        key=_key_order,
    )
    percent = None
    if committed_points and finished_points is not None:
        percent = round(100 * finished_points / committed_points)

    day, length = sprint_day(sprint, data.as_of), _length(sprint)
    if running:
        period = facts.add(
            f"{sprint.name} runs from {sprint.start_date} to {sprint.end_date}, and "
            f"{data.as_of} is its day {day} of {length}."
        )
    else:
        period = facts.add(
            f"{sprint.name} ran from {sprint.start_date} to {sprint.end_date} and has closed."
        )
    if committed_points is None:
        facts.add(
            f"Committed at the end of the first day: {_tickets(len(committed))}, with story "
            f"points unavailable, because {_keys(committed_unestimated)} "
            f"{_have(committed_unestimated)} none."
        )
    else:
        facts.add(
            f"Committed at the end of the first day: {_tickets(len(committed))}, "
            f"{_points(committed_points)}."
        )
    highlights = [period]
    if committed:
        if percent is None:
            facts.add(f"Of the committed work, {_tickets(len(finished))} {_is(finished)} done.")
        else:
            highlights.append(
                facts.add(
                    f"Of the committed work, {_tickets(len(finished))} {_is(finished)} done: "
                    f"{finished_points} of {committed_points} story points ({percent}%)."
                )
            )
    added_id = None
    if added:
        size = "story points unavailable" if added_points is None else _points(added_points)
        added_id = facts.add(f"Added after the first day: {_keys(added)} ({size}).")
    else:
        facts.add("Nothing was added after the first day.")
    if removed:
        facts.add(f"Removed after the first day: {_keys(removed)}.")
    unfinished_keys = [ticket.issue_key for ticket in unfinished]
    unfinished_id = None
    if unfinished:
        size = (
            "story points unavailable" if unfinished_points is None else _points(unfinished_points)
        )
        label = "Not done yet" if running else "Not finished when the sprint closed (spillover)"
        unfinished_id = facts.add(f"{label}: {_keys(unfinished_keys)} ({size}).")
    else:
        facts.add("Every ticket in the sprint is done.")
    not_started_id = None
    if not_started:
        not_started_id = facts.add(f"Not started yet (To Do): {_keys(not_started)}.")
    blocked_id = None
    if blocked:
        blocked_id = facts.add(f"Flagged as blocked: {_keys(blocked)}.")
    unestimated_id = None
    if unestimated:
        unestimated_id = facts.add(f"Tickets without story points: {_keys(unestimated)}.")

    # A risk may hold only what its facts hold, as a model's text must.
    risks = []
    if blocked_id:
        risks.append(
            RiskSignal(
                kind=RiskKind.OPEN_BLOCKER,
                text=f"{_keys(blocked)} {_is(blocked)} flagged as blocked.",
                fact_ids=(blocked_id,),
            )
        )
    if added_id:
        size = "" if added_points is None else f", {_points(added_points)}"
        risks.append(
            RiskSignal(
                kind=RiskKind.SCOPE_ADDED,
                text=f"Work was added after the first day: {_keys(added)}{size}.",
                fact_ids=(added_id,),
            )
        )
    if unfinished_id and not running:
        risks.append(
            RiskSignal(
                kind=RiskKind.SPILLOVER,
                text=f"{_keys(unfinished_keys)} did not finish and "
                f"{'spills' if len(unfinished) == 1 else 'spill'} over.",
                fact_ids=(unfinished_id,),
            )
        )
    if not_started_id and day is not None and day * 2 > length:
        risks.append(
            RiskSignal(
                kind=RiskKind.NOT_STARTED,
                text=f"On day {day} of {length}, {_keys(not_started)} "
                f"{'has' if len(not_started) == 1 else 'have'} not started.",
                fact_ids=(period, not_started_id),
            )
        )
    if unestimated_id:
        risks.append(
            RiskSignal(
                kind=RiskKind.UNESTIMATED,
                text=f"{_keys(unestimated)} {_have(unestimated)} no story points, so some totals "
                "are unavailable.",
                fact_ids=(unestimated_id,),
            )
        )
    metrics = CommitmentMetrics(
        committed=tuple(ticket.issue_key for ticket in committed),
        committed_points=committed_points,
        completed_committed=tuple(ticket.issue_key for ticket in finished),
        completed_committed_points=finished_points,
        completion_percent=percent,
        added=tuple(added),
        added_points=added_points,
        removed=tuple(removed),
        unfinished=tuple(unfinished_keys),
        unfinished_points=unfinished_points,
        not_started=tuple(not_started),
        open_blockers=tuple(blocked),
        unestimated=tuple(unestimated),
    )
    return GroupResult(
        group=MetricGroup.COMMITMENT,
        commitment=metrics,
        facts=facts.items,
        risks=risks,
        highlights=highlights,
    )


# Defects


def defects(data: SprintData) -> GroupResult:
    facts = _Facts(MetricGroup.DEFECTS)
    sprint = data.sprint
    found = [ticket for ticket in data.tickets if ticket.type is TicketType.DEFECT]
    raised = [
        ticket.issue_key
        for ticket in found
        if ticket.created_at and sprint.start_date <= ticket.created_at.date() <= sprint.end_date
    ]
    resolved = [ticket.issue_key for ticket in found if ticket.status is TicketStatus.DONE]
    still_open = {ticket.issue_key for ticket in found if ticket.status is not TicketStatus.DONE}
    reopened = sorted(
        {
            change.issue_key
            for changes in data.changes.values()
            for change in changes
            if change.field is ChangeField.STATUS
            and change.before == TicketStatus.DONE
            and sprint.start_date <= change.changed_at.date() <= sprint.end_date
        },
        key=_key_order,
    )
    blocking: dict[str, list[str]] = defaultdict(list)
    for ticket in data.tickets:
        for defect in ticket.blocked_by_defects:
            if defect in still_open:
                blocking[defect].append(ticket.issue_key)
    open_keys = [ticket.issue_key for ticket in found if ticket.issue_key in still_open]

    facts.add(f"Defects in {sprint.name}: {_count(found, 'defect')}{_listed(found)}.")
    facts.add(f"Raised during the sprint: {_count(raised, 'defect')}{_listed(raised)}.")
    facts.add(f"Resolved: {_count(resolved, 'defect')}{_listed(resolved)}.")
    reopened_id = facts.add(
        f"Tickets reopened after reaching Done during the sprint: {len(reopened)}"
        f"{_listed(reopened)}."
    )
    facts.add(f"Open defects: {_count(open_keys, 'defect')}{_listed(open_keys)}.")
    blocking_id = None
    if blocking:
        links = "; ".join(f"{defect} blocks {_keys(keys)}" for defect, keys in blocking.items())
        blocking_id = facts.add(f"Open defects that block other tickets: {links}.")
    else:
        facts.add("No open defect blocks another ticket.")

    risks = []
    if blocking_id:
        links = "; ".join(f"{defect} blocks {_keys(keys)}" for defect, keys in blocking.items())
        risks.append(
            RiskSignal(
                kind=RiskKind.BLOCKING_DEFECT,
                text=f"Open defects hold up other work: {links}.",
                fact_ids=(blocking_id,),
            )
        )
    if reopened:
        risks.append(
            RiskSignal(
                kind=RiskKind.REOPENED,
                text=f"{_keys(reopened)} {_was(reopened)} reopened after reaching Done.",
                fact_ids=(reopened_id,),
            )
        )
    metrics = DefectMetrics(
        in_sprint=tuple(ticket.issue_key for ticket in found),
        raised_during_sprint=tuple(raised),
        resolved=tuple(resolved),
        reopened=tuple(reopened),
        open=tuple(open_keys),
        blocking={defect: tuple(keys) for defect, keys in blocking.items()},
    )
    return GroupResult(
        group=MetricGroup.DEFECTS,
        defects=metrics,
        facts=facts.items,
        risks=risks,
        highlights=[blocking_id] if blocking_id else [],
    )


# Workload at sprint start


def workload(data: SprintData) -> GroupResult:
    """Story points per person at the end of the first day. Listed by name, never by size, so
    that the order cannot read as a ranking (R18)."""
    facts = _Facts(MetricGroup.WORKLOAD)
    by_person: dict[str | None, list[Ticket]] = defaultdict(list)
    for ticket in data.scope.committed:
        by_person[ticket.assignee_id].append(ticket)
    shares = []
    for person, tickets in by_person.items():
        total, unestimated = _sum_points(tickets)
        name = data.names.get(person, person) if person else UNASSIGNED
        shares.append(
            WorkloadShare(
                member_id=person,
                display_name=name,
                assigned_points=total,
                issue_keys=tuple(ticket.issue_key for ticket in tickets),
                unestimated=unestimated,
            )
        )
    shares.sort(key=lambda share: (share.member_id is None, share.display_name.casefold()))
    for share in shares:
        who = (
            "Not assigned to anyone"
            if share.member_id is None
            else f"Assigned to {share.display_name}"
        )
        size = (
            f"story points unavailable, because {_keys(share.unestimated)} "
            f"{_have(share.unestimated)} none"
            if share.assigned_points is None
            else _points(share.assigned_points)
        )
        facts.add(f"{who} at the end of the first day: {_tickets(len(share.issue_keys))}, {size}.")
    if not shares:
        facts.add("No work was committed at the end of the first day.")
    return GroupResult(group=MetricGroup.WORKLOAD, workload=shares, facts=facts.items)


# The whole report


GROUPS = {
    MetricGroup.VELOCITY: velocity,
    MetricGroup.COMMITMENT: commitment,
    MetricGroup.DEFECTS: defects,
    MetricGroup.WORKLOAD: workload,
}


def assemble(
    team_id: str, sprint: Sprint, as_of: date, results: Iterable[GroupResult]
) -> tuple[SprintMetrics, list[RiskSignal]]:
    """Put the four groups together, in a fixed order whatever order they finished in."""
    by_group = {result.group: result for result in results}
    if set(by_group) != set(MetricGroup):
        raise ValueError(f"missing metric groups: {set(MetricGroup) - set(by_group)}")
    metrics = SprintMetrics(
        team_id=team_id,
        sprint=sprint,
        as_of=as_of,
        day=sprint_day(sprint, as_of),
        length_days=_length(sprint),
        velocity=by_group[MetricGroup.VELOCITY].velocity,
        commitment=by_group[MetricGroup.COMMITMENT].commitment,
        defects=by_group[MetricGroup.DEFECTS].defects,
        workload=tuple(by_group[MetricGroup.WORKLOAD].workload),
        facts=tuple(fact for group in MetricGroup for fact in by_group[group].facts),
    )
    risks = [risk for group in MetricGroup for risk in by_group[group].risks]
    return metrics, risks


def compute(data: SprintData) -> tuple[SprintMetrics, list[RiskSignal]]:
    """All four groups, one after another, for callers that need no workflow."""
    results = [compute_group(data) for compute_group in GROUPS.values()]
    return assemble(data.team_id, data.sprint, data.as_of, results)


def sprint_day(sprint: Sprint, today: date) -> int | None:
    """Which day of a running sprint `today` is, counting the first day as 1."""
    if sprint.state is not SprintState.ACTIVE:
        return None
    day = (min(today, sprint.end_date) - sprint.start_date).days + 1
    return max(day, 1)


def _length(sprint: Sprint) -> int:
    return (sprint.end_date - sprint.start_date).days + 1


# Wording


def _sum_points(tickets: Iterable[Ticket]) -> tuple[int | None, tuple[str, ...]]:
    """The total, or None with the tickets that have no story points."""
    tickets = list(tickets)
    missing = tuple(ticket.issue_key for ticket in tickets if ticket.story_points is None)
    if missing:
        return None, missing
    return sum(ticket.story_points for ticket in tickets), ()


def _optional_sum(values: Iterable[int | None]) -> int | None:
    values = list(values)
    return None if None in values else sum(values)


def _key_order(key: str) -> tuple[str, int]:
    project, number = key.rsplit("-", 1)
    return project, int(number)


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def _points(value: int) -> str:
    return f"{value} story point" + ("" if value == 1 else "s")


def _tickets(count: int) -> str:
    return f"{count} ticket" + ("" if count == 1 else "s")


def _count(items: list, noun: str) -> str:
    return f"{len(items)} {noun}" + ("" if len(items) == 1 else "s")


def _keys(keys: Iterable[str]) -> str:
    return ", ".join(keys) or "none"


def _listed(items: Iterable[Ticket | str]) -> str:
    keys = [item if isinstance(item, str) else item.issue_key for item in items]
    return f" ({_keys(keys)})" if keys else ""


def _have(keys) -> str:
    return "has" if len(keys) == 1 else "have"


def _is(keys) -> str:
    return "is" if len(keys) == 1 else "are"


def _was(keys) -> str:
    return "was" if len(keys) == 1 else "were"
