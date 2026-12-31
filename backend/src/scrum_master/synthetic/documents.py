"""The synthetic team's documents: what the knowledge base is built from (R25).

Write them to `docs/team` with `uv run python -m scrum_master.synthetic.generator`.
"""

from datetime import date, timedelta
from pathlib import Path

from scrum_master.config.paths import REPO_ROOT
from scrum_master.contracts import (
    ChangeField,
    DocType,
    Role,
    Sprint,
    Ticket,
    TicketChange,
    TicketStatus,
    TicketType,
)
from scrum_master.policies import load_transition_policy
from scrum_master.rag.documents import EVERYONE, PastBlocker, SourceDocument, render_markdown
from scrum_master.synthetic.generator import SyntheticDataset, generate

DOCS_DIR = REPO_ROOT / "docs" / "team"
_SYNTHETIC = "Synthetic document for Team Phoenix."
_PROVISIONAL = f"{_SYNTHETIC} Provisional until the Scrum Master has reviewed it."
# Confirmed action items per sprint: what, who, and how many days after the sprint.
_ACTIONS = {
    "sprint-11": (
        ("Add an alert for the staging Redis connection pool", "Ali", 7),
        ("Agree on one owner for each staging service", "Omar", 10),
    ),
    "sprint-12": (
        ("Ask for new sandbox keys two weeks before the old ones expire", "Zara", 7),
        ("Write testing notes before asking QA to start", "Ali", 5),
    ),
    "sprint-13": (
        ("Review every merge request within one working day", "Zara", 7),
        ("Keep 20 percent of the staging disk free", "Omar", 9),
    ),
}


def team_documents(data: SyntheticDataset) -> dict[str, str]:
    """File contents by file name."""
    documents = [(document, _PROVISIONAL) for document in _process()]
    names = {member.member_id: member.display_name for member in data.members}
    for sprint in data.sprints[:-1]:
        tickets = [ticket for ticket in data.tickets if ticket.sprint_id == sprint.sprint_id]
        keys = {ticket.issue_key for ticket in tickets}
        changes = [change for change in data.changes if change.issue_key in keys]
        history = [_report(sprint, tickets, changes, names), _actions(sprint)]
        history += [_standup(sprint, day, tickets, changes, names) for day in (2, 3)]
        history += [_blocker(sprint, ticket) for ticket in tickets if ticket.blocker_resolution]
        documents += [(document, _SYNTHETIC) for document in history]
    return {f"{doc.document_id}.md": render_markdown(doc, note) for doc, note in documents}


def write_documents(directory: Path = DOCS_DIR) -> None:
    """Replace the folder's documents, so that renamed ones do not stay behind."""
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("*.md"):
        old.unlink()
    for name, text in team_documents(generate()).items():
        (directory / name).write_text(text, encoding="utf-8")


def _process() -> list[SourceDocument]:
    policy = load_transition_policy()
    gates = "\n".join(
        f"- **{gate.clause_id}: {gate.from_status} → {gate.to_status}.** {gate.clause_text} "
        f"Requested by: {', '.join(role.value for role in gate.allowed_roles)}."
        for gate in policy.gates
    )
    rules = "\n".join(
        f"- **{clause.clause_id}.** {clause.clause_text}" for clause in policy.rules.values()
    )

    def document(document_id, title, text, audience=EVERYONE, sprint_id=None) -> SourceDocument:
        return SourceDocument(
            document_id=document_id,
            doc_type=DocType.PROCESS,
            title=title,
            text=text,
            audience=audience,
            sprint_id=sprint_id,
        )

    return [
        document(
            "jira-policy",
            f"Jira transition policy (version {policy.version})",
            f"""## General rules

{rules}

## Transitions

{gates}

## Corrections

When the Scrum Master corrects a transition, both actions stay in the audit trail.
""",
        ),
        document(
            "definition-of-done",
            "Definition of Done",
            """A ticket is done when:

- The code is merged through a reviewed merge request.
- QA has passed the build, with a screenshot or equivalent evidence attached.
- No blocking defect is open.
- The PDM has approved the release.
- The deployed version and the release confirmation are recorded on the ticket.
""",
        ),
        document(
            "working-agreements",
            "Working agreements",
            """
- Stand-up is asynchronous. It opens at 19:30 Karachi time and closes after 15 minutes.
- Post one update per ticket, including any blocker on that ticket.
- A blocker needs a description, its impact, the dependency, and the owner you want.
- Tell the team in advance when you will be away.
- Retrospective feedback is anonymous. Do not try to work out who wrote it.
- Action items need an owner and a target date that the team has confirmed.
""",
        ),
        document(
            "release-priorities",
            "Release priorities",
            """## January release

- The release is planned for 2027-01-15. The code freeze starts on 2027-01-11.
- The client wants gift messages (DFR-97) first, and the CSV export (DFR-12) after that.
- If the new checkout page (DFR-101) misses the code freeze, release without it.

## Sharing

Agree on this list with the client before sharing it with the rest of the team.
""",
            (Role.PDM,),
            "sprint-14",
        ),
    ]


def _report(
    sprint: Sprint, tickets: list[Ticket], changes: list[TicketChange], names: dict[str, str]
) -> SourceDocument:
    late = {
        change.issue_key
        for change in changes
        if change.field is ChangeField.SPRINT and change.changed_at.date() > sprint.start_date
    }
    committed = [ticket for ticket in tickets if ticket.issue_key not in late]
    done = [ticket for ticket in tickets if ticket.status is TicketStatus.DONE]
    unfinished = [ticket.issue_key for ticket in tickets if ticket not in done]
    defects = [ticket for ticket in tickets if ticket.type is TicketType.DEFECT]
    raised = [
        ticket
        for ticket in defects
        if ticket.created_at and sprint.start_date <= ticket.created_at.date() <= sprint.end_date
    ]
    reopened = {
        change.issue_key
        for change in changes
        if change.field is ChangeField.STATUS and change.before == TicketStatus.DONE
    }
    assigned = ", ".join(
        f"{names[member]} {_points(t for t in committed if t.assignee_id == member)} points"
        for member in sorted({ticket.assignee_id for ticket in committed})
    )
    return _history_document(
        sprint,
        f"{sprint.sprint_id}-report",
        DocType.SPRINT_REPORT,
        "Sprint report",
        f"""## Overview

The sprint ran from {sprint.start_date} to {sprint.end_date}. Its goal was: {sprint.goal}.

## Velocity

The team completed {_points(done)} story points.

## Commitment and spillover

The team committed to {_points(committed)} points. {_points(tickets) - _points(committed)} points \
were added after the sprint started ({", ".join(sorted(late))}). Work that was not finished: \
{", ".join(unfinished)}.

## Defects

Defects in the sprint: {len(defects)}. Raised during the sprint: {len(raised)}. Resolved: \
{len([d for d in defects if d in done])}. Reopened after reaching Done: {len(reopened)} \
({", ".join(sorted(reopened))}).

## Workload

Story points assigned at the start of the sprint: {assigned}. This shows how work was allocated. \
It does not measure performance.
""",
    )


def _actions(sprint: Sprint) -> SourceDocument:
    lines = "\n".join(
        f"- {what}. Owner: {who}. Target date: {sprint.end_date + timedelta(days=days)}."
        for what, who, days in _ACTIONS[sprint.sprint_id]
    )
    return _history_document(
        sprint,
        f"{sprint.sprint_id}-retro-actions",
        DocType.RETRO_ACTIONS,
        "Confirmed retrospective action items",
        lines,
    )


def _standup(
    sprint: Sprint,
    day: int,
    tickets: list[Ticket],
    changes: list[TicketChange],
    names: dict[str, str],
) -> SourceDocument:
    when: date = sprint.start_date + timedelta(days=day)
    sections = []
    for ticket in tickets:
        today = [c for c in changes if c.issue_key == ticket.issue_key]
        today = [c for c in today if c.changed_at.date() == when]
        moves = [str(c.after) for c in today if c.field is ChangeField.STATUS]
        lines = [f"Moved to {' and then to '.join(moves)}."] if moves else []
        if any(change.field is ChangeField.FLAGGED for change in today):
            if day == 2:
                lines.append(f"A blocker was reported. {ticket.blocker.description}.")
            else:
                lines.append(f"The blocker is resolved. {ticket.blocker_resolution}")
        if lines:
            lines.append(f"Assignee: {names[ticket.assignee_id]}.")
            sections.append(f"## {ticket.issue_key}: {ticket.summary}\n\n{' '.join(lines)}")
    return _history_document(
        sprint,
        f"{sprint.sprint_id}-standup-{when}",
        DocType.STANDUP_SUMMARY,
        f"Stand-up summary, {when}",
        "\n\n".join(sections),
        when,
    )


def _blocker(sprint: Sprint, ticket: Ticket) -> SourceDocument:
    solved = PastBlocker(
        issue_key=ticket.issue_key,
        description=ticket.blocker.description,
        impact=ticket.blocker.impact,
        dependency=ticket.blocker.dependency,
        resolution=ticket.blocker_resolution,
    )
    document = _history_document(
        sprint,
        f"blocker-{ticket.issue_key.lower()}",
        DocType.RESOLVED_BLOCKER,
        "Resolved blocker",
        solved.describe(),
    )
    return document.model_copy(update={"blocker": solved})


def _history_document(
    sprint: Sprint,
    document_id: str,
    doc_type: DocType,
    title: str,
    text: str,
    as_of: date | None = None,
) -> SourceDocument:
    return SourceDocument(
        document_id=document_id,
        doc_type=doc_type,
        title=title,
        text=text,
        audience=EVERYONE,
        sprint_id=sprint.sprint_id,
        sprint=sprint.name,
        as_of=as_of or sprint.end_date,
    )


def _points(tickets) -> int:
    return sum(ticket.story_points or 0 for ticket in tickets)
