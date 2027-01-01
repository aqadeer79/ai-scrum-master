"""Sprints, tickets, stand-up updates, and actions proposed against Jira."""

from datetime import date
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, model_validator

from .base import Contract, IssueKey, NonEmptyStr, new_id, utc_now


class TicketStatus(StrEnum):
    """Board order matters: each status moves to the next one."""

    TO_DO = "To Do"
    IN_DEVELOPMENT = "In Development"
    READY_FOR_TEST = "Ready for Test"
    IN_TEST = "In Test"
    READY_TO_SHOWCASE = "Ready to Showcase"
    READY_TO_RELEASE = "Ready to Release"
    DONE = "Done"


class TicketType(StrEnum):
    STORY = "story"
    TASK = "task"
    DEFECT = "defect"


class SprintState(StrEnum):
    FUTURE = "future"
    ACTIVE = "active"
    CLOSED = "closed"


class QaResult(StrEnum):
    PASSED = "passed"
    FAILED = "failed"


class Sprint(Contract):
    sprint_id: NonEmptyStr
    team_id: NonEmptyStr
    name: NonEmptyStr
    state: SprintState
    start_date: date
    end_date: date
    goal: str = ""

    @model_validator(mode="after")
    def _dates_in_order(self) -> Self:
        if self.end_date < self.start_date:
            raise ValueError("end_date is before start_date")
        return self


class Blocker(Contract):
    """R9: all four fields are needed before a ticket can be flagged."""

    description: NonEmptyStr
    impact: NonEmptyStr
    dependency: NonEmptyStr
    desired_owner: NonEmptyStr


class TicketEvidence(Contract):
    """Evidence a participant can claim. Approval and defect checks are resolved by code."""

    work_start_note: NonEmptyStr | None = None
    merge_request_url: NonEmptyStr | None = None
    build_version: NonEmptyStr | None = None
    testing_notes: NonEmptyStr | None = None
    qa_owner: NonEmptyStr | None = None
    test_environment: NonEmptyStr | None = None
    qa_result: QaResult | None = None
    attachment_ids: tuple[NonEmptyStr, ...] = ()
    deployed_version: NonEmptyStr | None = None
    release_confirmation: NonEmptyStr | None = None


class Ticket(Contract):
    issue_key: IssueKey
    sprint_id: NonEmptyStr | None = None
    type: TicketType
    summary: NonEmptyStr
    description: str = ""
    status: TicketStatus
    assignee_id: NonEmptyStr | None = None
    story_points: Annotated[int, Field(ge=0)] | None = None
    evidence: TicketEvidence = TicketEvidence()
    blocker: Blocker | None = None
    blocker_resolution: NonEmptyStr | None = None
    # Defects linked as blocking this ticket, whether or not they are still open.
    blocked_by_defects: tuple[IssueKey, ...] = ()
    # Issues of any type linked as blocking this ticket, and not done yet.
    blocked_by: tuple[IssueKey, ...] = ()
    created_at: AwareDatetime | None = None
    due_date: date | None = None

    @property
    def is_flagged(self) -> bool:
        return self.blocker is not None and self.blocker_resolution is None

    @property
    def is_blocked(self) -> bool:
        """Flagged by someone, or waiting for an issue that a link says must come first."""
        waiting = bool(self.blocked_by) and self.status is not TicketStatus.DONE
        return self.is_flagged or waiting


class ChangeField(StrEnum):
    STATUS = "status"
    SPRINT = "sprint"
    STORY_POINTS = "story_points"
    ASSIGNEE = "assignee"
    FLAGGED = "flagged"


class TicketChange(Contract):
    """One changelog entry. Sprint and assignee values are IDs."""

    issue_key: IssueKey
    changed_at: AwareDatetime
    changed_by: NonEmptyStr | None = None
    field: ChangeField
    before: str | None = None
    after: str | None = None


class TicketComment(Contract):
    comment_id: NonEmptyStr
    issue_key: IssueKey
    author_id: NonEmptyStr | None = None
    # As Jira shows it, for someone who is not on the team.
    author_name: str | None = None
    text: str
    created_at: AwareDatetime


class TicketAttachment(Contract):
    attachment_id: NonEmptyStr
    issue_key: IssueKey
    filename: NonEmptyStr
    media_type: NonEmptyStr
    size_bytes: Annotated[int, Field(ge=0)]


class TicketUpdate(Contract):
    """R5: one structured stand-up record per participant and ticket."""

    update_id: NonEmptyStr = Field(default_factory=new_id)
    standup_id: NonEmptyStr
    member_id: NonEmptyStr
    issue_key: IssueKey
    progress: NonEmptyStr
    intended_status: TicketStatus | None = None
    evidence: TicketEvidence = TicketEvidence()
    blocker: Blocker | None = None
    # How a blocker was solved, once its flag is cleared.
    blocker_resolution: NonEmptyStr | None = None
    notes: str = ""
    submitted_at: AwareDatetime = Field(default_factory=utc_now)


class ActionKind(StrEnum):
    UPDATE_EVIDENCE = "update_evidence"
    TRANSITION = "transition"
    OVERRIDE_TRANSITION = "override_transition"
    FLAG_BLOCKER = "flag_blocker"
    CLEAR_BLOCKER = "clear_blocker"
    ADD_COMMENT = "add_comment"


class ProposedAction(Contract):
    """What an agent wants to do. It carries no role: policy resolves that from the member."""

    action_id: NonEmptyStr = Field(default_factory=new_id)
    kind: ActionKind
    issue_key: IssueKey
    requested_by: NonEmptyStr
    target_status: TicketStatus | None = None
    evidence: TicketEvidence | None = None
    blocker: Blocker | None = None
    note: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _has_what_the_kind_needs(self) -> Self:
        required = {
            ActionKind.UPDATE_EVIDENCE: ("evidence",),
            ActionKind.TRANSITION: ("target_status",),
            ActionKind.OVERRIDE_TRANSITION: ("target_status", "note"),
            ActionKind.FLAG_BLOCKER: ("blocker",),
            ActionKind.CLEAR_BLOCKER: ("note",),
            ActionKind.ADD_COMMENT: ("note",),
        }[self.kind]
        missing = [name for name in required if getattr(self, name) is None]
        if missing:
            raise ValueError(f"{self.kind} requires: {', '.join(missing)}")
        return self
