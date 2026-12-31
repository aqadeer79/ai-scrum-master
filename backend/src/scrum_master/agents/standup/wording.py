"""What the stand-up specialist says. Fixed wording, so a reply never overstates a result."""

from collections.abc import Mapping, Sequence

from scrum_master.contracts import (
    Attendance,
    AuditOutcome,
    EvidenceItem,
    JiraWriteResult,
    Standup,
    TeamMember,
    Ticket,
    TicketOutcome,
    TicketStatus,
)
from scrum_master.rag.knowledge_base import SimilarBlocker

_DONE = {
    "update_evidence_fields": "I saved the evidence for {key}.",
    "add_comment": "I added your note to {key}.",
    "flag_blocker": "{key} is flagged as blocked. Its status has not changed.",
    "clear_blocker": "The blocker on {key} is cleared.",
    "attach_evidence": "The screenshot is attached to {key}.",
    "record_pdm_approval": "The release approval for {key} is recorded.",
}
# The same results, in the stand-up summary.
_SAVED = {
    "update_evidence_fields": "evidence",
    "add_comment": "a note",
    "attach_evidence": "a screenshot",
    "record_pdm_approval": "the release approval",
}
_EVIDENCE_NAMES = {
    EvidenceItem.MERGE_REQUEST_URL: "a merge request link",
    EvidenceItem.BUILD_VERSION: "the build version",
    EvidenceItem.TESTING_NOTES: "testing notes",
    EvidenceItem.WORK_START_NOTE: "a note that work has started",
    EvidenceItem.TEST_ENVIRONMENT: "the test environment",
    EvidenceItem.QA_OWNER: "a QA owner",
    EvidenceItem.QA_PASSED: "a passing QA result",
    EvidenceItem.EVIDENCE_ATTACHED: "a test screenshot attached to the ticket",
    EvidenceItem.NO_OPEN_BLOCKING_DEFECT: "its blocking defects to be closed",
    EvidenceItem.PDM_APPROVAL: "the PDM's approval",
    EvidenceItem.DEPLOYED_VERSION: "the deployed version",
    EvidenceItem.RELEASE_CONFIRMATION: "confirmation that the release works",
    EvidenceItem.ASSIGNEE: "an assignee",
}


def evidence_list(items) -> str:
    return join([_EVIDENCE_NAMES[item] for item in items])


def join(words: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(words[:-1]), *words[-1:]]))


def describe_result(result: JiraWriteResult) -> str:
    key = result.issue_key
    if result.outcome is AuditOutcome.SUCCEEDED:
        if result.tool in ("request_transition", "override_transition"):
            return f"{key} moved to {result.status} (policy {result.policy.clause_id})."
        return _DONE[result.tool].format(key=key)
    if result.outcome is AuditOutcome.DENIED:
        policy = result.policy
        if policy.missing_evidence:
            why = f"It still needs {evidence_list(policy.missing_evidence)}."
        else:
            why = policy.reason
        stays = f"{key} stays {result.status}." if result.status else f"I did not change {key}."
        return f"{stays} {why} Policy {policy.clause_id}: {policy.clause_text}"
    return f"Jira did not confirm a change to {key}: {result.error}. Check the ticket first."


def describe_outcome(outcome: TicketOutcome) -> str:
    lines = [describe_result(result) for result in outcome.results]
    if outcome.problem:
        lines.append(f"{outcome.update.issue_key}: {outcome.problem}")
    return "\n".join(lines)


def similar_blocker(similar: SimilarBlocker) -> str:
    past = similar.blocker
    return (
        f"This looks like {past.issue_key} in {similar.sprint}: “{past.description}”. "
        f"What solved it: {past.resolution} [{similar.citation.source_id}]"
    )


def opening(standup: Standup, members: Mapping[str, TeamMember], closes: str) -> str:
    lines = [
        f"Stand-up is open until {closes}. Send one update per ticket, in your own words. "
        "Say if you are blocked or will be away.",
    ]
    for member_id, member in members.items():
        mine = [ticket for ticket in standup.tickets if _is_active_for(ticket, member_id)]
        if mine:
            tickets = ", ".join(f"{ticket.issue_key} ({ticket.status})" for ticket in mine)
            lines.append(f"{member.display_name}: {tickets}")
    return "\n".join(lines)


def _is_active_for(ticket: Ticket, member_id: str) -> bool:
    testing = ticket.status in (TicketStatus.READY_FOR_TEST, TicketStatus.IN_TEST)
    if testing and ticket.evidence.qa_owner == member_id:
        return True
    return ticket.assignee_id == member_id and ticket.status is not TicketStatus.DONE


def approved(outcomes: Sequence[TicketOutcome]) -> tuple[TicketOutcome, ...]:
    """Only what Jira accepted. What was refused is in the reply to its sender, and in the audit."""
    kept = []
    for outcome in outcomes:
        done = tuple(r for r in outcome.results if r.outcome is AuditOutcome.SUCCEEDED)
        if done:
            kept.append(outcome.model_copy(update={"results": done, "problem": ""}))
    return tuple(kept)


def summary(
    standup: Standup, outcomes: Sequence[TicketOutcome], members: Mapping[str, TeamMember]
) -> str:
    """The approved changes, grouped by kind, with one line for each ticket, then who took part."""
    titles = {ticket.issue_key: ticket.summary for ticket in standup.tickets}
    moved: dict[str, str] = {}
    blocked: dict[str, str] = {}
    cleared: dict[str, str] = {}
    other: dict[str, list[str]] = {}
    for outcome in approved(outcomes):
        update = outcome.update
        key, who = update.issue_key, members[update.member_id].display_name
        ticket = " ".join(filter(None, [f"**{key}**", titles.get(key)]))
        for result in outcome.results:
            if result.tool in ("request_transition", "override_transition"):
                moved[key] = f"{ticket} → {result.status} ({who})"
            elif result.tool == "flag_blocker":
                cleared.pop(key, None)
                why = f": {_one_line(update.blocker.description)}" if update.blocker else ""
                blocked[key] = f"{ticket}{why} ({who})"
            elif result.tool == "clear_blocker":
                blocked.pop(key, None)
                cleared[key] = f"{ticket} ({who})"
            else:
                line = f"{ticket}: {_SAVED[result.tool]} ({who})"
                if line not in other.setdefault(key, []):
                    other[key].append(line)
    # A move already implies that its evidence was saved.
    saved = [line for key, lines in other.items() if key not in moved for line in lines]
    sections = [
        ("Moved", list(moved.values())),
        ("Blocked", list(blocked.values())),
        ("Blockers cleared", list(cleared.values())),
        ("Also saved", saved),
        ("Attendance", _attendance_lines(standup, members)),
    ]
    parts = ["Stand-up summary"]
    if not (moved or blocked or cleared or saved):
        parts.append("No ticket changes were approved.")
    parts += [
        "\n".join([f"**{heading}**", *(f"- {line}" for line in lines)])
        for heading, lines in sections
        if lines
    ]
    return "\n\n".join(parts)


def _attendance_lines(standup: Standup, members: Mapping[str, TeamMember]) -> list[str]:
    lines = []
    for kind, label in (
        (Attendance.RESPONDED, "Responded"),
        (Attendance.EXCUSED, "Excused"),
        (Attendance.MISSING, "No response"),
    ):
        names = [
            members[item.member_id].display_name + (f" ({item.note})" if item.note else "")
            for item in standup.attendees
            if item.attendance is kind
        ]
        if names:
            lines.append(f"{label}: {', '.join(names)}")
    return lines


def _one_line(text: str) -> str:
    return " ".join(text.replace("*", "").split()).rstrip(".")
