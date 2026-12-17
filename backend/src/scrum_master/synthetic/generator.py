"""Generate the synthetic Team Phoenix: members, sprints, tickets, and process documents.

The output is deterministic, so demos and tests are repeatable. Write the documents with
`uv run python -m scrum_master.synthetic.generator`.
"""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from scrum_master.config.paths import REPO_ROOT
from scrum_master.contracts import (
    Blocker,
    QaResult,
    Role,
    Sprint,
    SprintState,
    TeamMember,
    Ticket,
    TicketEvidence,
    TicketStatus,
    TicketType,
)
from scrum_master.policies import load_transition_policy

DOCS_DIR = REPO_ROOT / "docs" / "team"
TEAM_ID = "phoenix"
FIRST_SPRINT, ACTIVE_SPRINT = 11, 14
SPRINT_DAYS = 14
TICKETS_PER_SPRINT = 9
FIRST_ISSUE = 40
STORY_POINTS = (1, 2, 3, 5, 8)

_PEOPLE = (
    ("ali", "Ali", Role.DEV),
    ("zara", "Zara", Role.DEV),
    ("sara", "Sara", Role.QA),
    ("omar", "Omar", Role.PDM),
    ("hina", "Hina", Role.SCRUM_MASTER),
)
_SUBJECTS = (
    "checkout page",
    "payment retries",
    "order search",
    "login session",
    "email receipts",
    "inventory sync",
    "discount rules",
    "admin export",
)
_ACTIVE_STATUSES = (
    TicketStatus.TO_DO,
    TicketStatus.IN_DEVELOPMENT,
    TicketStatus.IN_DEVELOPMENT,
    TicketStatus.READY_FOR_TEST,
    TicketStatus.IN_TEST,
    TicketStatus.READY_TO_SHOWCASE,
    TicketStatus.READY_TO_RELEASE,
    TicketStatus.DONE,
    TicketStatus.TO_DO,
)


@dataclass(frozen=True)
class SyntheticDataset:
    members: tuple[TeamMember, ...]
    sprints: tuple[Sprint, ...]
    tickets: tuple[Ticket, ...]
    documents: dict[str, str]


def generate(seed: int = 14, active_sprint_start: date = date(2026, 12, 14)) -> SyntheticDataset:
    rng = random.Random(seed)  # noqa: S311 - repeatable test data, not security
    sprints = tuple(
        _sprint(number, active_sprint_start) for number in range(FIRST_SPRINT, ACTIVE_SPRINT + 1)
    )
    tickets = tuple(
        _ticket(rng, sprint, sprint_index * TICKETS_PER_SPRINT + position, position)
        for sprint_index, sprint in enumerate(sprints)
        for position in range(TICKETS_PER_SPRINT)
    )
    return SyntheticDataset(_members(), sprints, tickets, _documents())


def write_documents(directory: Path = DOCS_DIR) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in _documents().items():
        (directory / name).write_text(text, encoding="utf-8")


def _members() -> tuple[TeamMember, ...]:
    return tuple(
        TeamMember(
            member_id=member_id,
            team_id=TEAM_ID,
            display_name=name,
            email=f"{member_id}@phoenix.example.com",
            role=role,
            jira_account_id=f"synthetic-{member_id}",
        )
        for member_id, name, role in _PEOPLE
    )


def _sprint(number: int, active_start: date) -> Sprint:
    start = active_start - timedelta(days=SPRINT_DAYS * (ACTIVE_SPRINT - number))
    return Sprint(
        sprint_id=f"sprint-{number}",
        team_id=TEAM_ID,
        name=f"Sprint {number}",
        state=SprintState.ACTIVE if number == ACTIVE_SPRINT else SprintState.CLOSED,
        start_date=start,
        end_date=start + timedelta(days=SPRINT_DAYS - 1),
        goal=f"Improve the {_SUBJECTS[number % len(_SUBJECTS)]}",
    )


def _ticket(rng: random.Random, sprint: Sprint, offset: int, position: int) -> Ticket:
    issue_key = f"SCRUM-{FIRST_ISSUE + offset}"
    is_defect = position % 4 == 3
    subject = rng.choice(_SUBJECTS)
    if sprint.state is SprintState.ACTIVE:
        status = _ACTIVE_STATUSES[position]
    else:
        # The last ticket of each past sprint did not finish, so reports have spillover.
        unfinished = position == TICKETS_PER_SPRINT - 1
        status = TicketStatus.IN_DEVELOPMENT if unfinished else TicketStatus.DONE

    blocker = resolution = None
    summary = f"Fix an error in the {subject}" if is_defect else f"Improve the {subject}"
    if issue_key == "SCRUM-42":  # The past blocker that AE11 expects the assistant to recall.
        summary = "Cache the session lookup in Redis"
        blocker = Blocker(
            description="Blocked by staging Redis timeout",
            impact="Session tests cannot run on staging",
            dependency="Staging Redis cluster",
            desired_owner="omar",
        )
        resolution = "Raised the Redis connection pool from 10 to 50 and set a 2 s timeout."

    return Ticket(
        issue_key=issue_key,
        sprint_id=sprint.sprint_id,
        type=TicketType.DEFECT if is_defect else TicketType.STORY,
        summary=summary,
        status=status,
        assignee_id=rng.choice(("ali", "zara")),
        story_points=rng.choice(STORY_POINTS),
        evidence=_evidence(issue_key, status),
        blocker=blocker,
        blocker_resolution=resolution,
    )


def _evidence(issue_key: str, status: TicketStatus) -> TicketEvidence:
    """Everything the ticket must have collected to reach its current status."""
    steps: tuple[tuple[TicketStatus, dict], ...] = (
        (TicketStatus.IN_DEVELOPMENT, {"work_start_note": "Started work"}),
        (
            TicketStatus.READY_FOR_TEST,
            {
                "merge_request_url": f"https://git.example.com/phoenix/merge/{issue_key}",
                "build_version": f"1.4.{issue_key.removeprefix('SCRUM-')}",
                "testing_notes": "Covers the main path and the error path",
            },
        ),
        (TicketStatus.IN_TEST, {"qa_owner": "sara", "test_environment": "staging"}),
        (
            TicketStatus.READY_TO_SHOWCASE,
            {"qa_result": QaResult.PASSED, "attachment_ids": (f"{issue_key}-test-run.png",)},
        ),
        (
            TicketStatus.DONE,
            {
                "deployed_version": f"1.4.{issue_key.removeprefix('SCRUM-')}",
                "release_confirmation": "Released and checked in production",
            },
        ),
    )
    order = list(TicketStatus)
    collected: dict = {}
    for reached, fields in steps:
        if order.index(status) >= order.index(reached):
            collected |= fields
    return TicketEvidence(**collected)


def _documents() -> dict[str, str]:
    policy = load_transition_policy()
    gates = "\n".join(
        f"- **{gate.clause_id}: {gate.from_status} → {gate.to_status}.** {gate.clause_text} "
        f"Requested by: {', '.join(role.value for role in gate.allowed_roles)}."
        for gate in policy.gates
    )
    return {
        "jira-policy.md": f"""# Jira transition policy (version {policy.version})

Synthetic document for Team Phoenix. Provisional until the Scrum Master has reviewed it.

{gates}

The Scrum Master can override or correct any transition. Both actions stay in the audit trail.
""",
        "definition-of-done.md": """# Definition of Done

Synthetic document for Team Phoenix.

A ticket is done when:

- The code is merged through a reviewed merge request.
- QA has passed the build, with a screenshot or equivalent evidence attached.
- No blocking defect is open.
- The PDM has approved the release.
- The deployed version and the release confirmation are recorded on the ticket.
""",
        "working-agreements.md": """# Working agreements

Synthetic document for Team Phoenix.

- Stand-up is asynchronous. It opens at 19:30 Karachi time and closes after 15 minutes.
- Post one update per ticket, including any blocker on that ticket.
- A blocker needs a description, its impact, the dependency, and the owner you want.
- Tell the team in advance when you will be away.
- Retrospective feedback is anonymous. Do not try to work out who wrote it.
- Action items need an owner and a target date that the team has confirmed.
""",
    }


if __name__ == "__main__":
    write_documents()
