"""Sprint intelligence report (R17, R18). Every number is computed by code, never by a model.

A value that cannot be computed honestly, because a ticket has no story points, is `None` and
shown as "unavailable", never as zero.
"""

from datetime import date
from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, Field

from .base import Contract, IssueKey, NonEmptyStr, new_id, utc_now
from .jira import Sprint

Count = Annotated[int, Field(ge=0)]
FactId = Annotated[str, Field(pattern=r"^[vcdw][1-9][0-9]*$")]


class MetricGroup(StrEnum):
    VELOCITY = "velocity"
    COMMITMENT = "commitment"
    DEFECTS = "defects"
    WORKLOAD = "workload"


class MetricFact(Contract):
    """One computed value, in words. The report's text cites it as [fact_id]."""

    fact_id: FactId
    group: MetricGroup
    text: NonEmptyStr


class SprintVelocity(Contract):
    sprint_id: NonEmptyStr
    name: NonEmptyStr
    completed_points: Count | None
    # Finished tickets without story points, which make the total unavailable.
    unestimated: tuple[IssueKey, ...] = ()


class VelocityMetrics(Contract):
    # Closed sprints, oldest first. Includes the reported sprint if it has closed.
    history: tuple[SprintVelocity, ...] = ()
    average_points: float | None = None
    # The reported sprint while it is still running: the points done so far.
    in_progress: SprintVelocity | None = None


class CommitmentMetrics(Contract):
    """Commitment is what was in the sprint at the end of its first day. Work added later is
    reported on its own and never counts as committed."""

    committed: tuple[IssueKey, ...] = ()
    committed_points: Count | None = None
    completed_committed: tuple[IssueKey, ...] = ()
    completed_committed_points: Count | None = None
    completion_percent: Annotated[int, Field(ge=0, le=100)] | None = None
    added: tuple[IssueKey, ...] = ()
    added_points: Count | None = None
    removed: tuple[IssueKey, ...] = ()
    # Spillover once the sprint has closed; work not done yet while it runs.
    unfinished: tuple[IssueKey, ...] = ()
    unfinished_points: Count | None = None
    not_started: tuple[IssueKey, ...] = ()
    open_blockers: tuple[IssueKey, ...] = ()
    unestimated: tuple[IssueKey, ...] = ()


class DefectMetrics(Contract):
    in_sprint: tuple[IssueKey, ...] = ()
    raised_during_sprint: tuple[IssueKey, ...] = ()
    resolved: tuple[IssueKey, ...] = ()
    # Any ticket moved back out of Done during the sprint.
    reopened: tuple[IssueKey, ...] = ()
    open: tuple[IssueKey, ...] = ()
    # Open defects linked as blocking another ticket, with the tickets they block.
    blocking: dict[IssueKey, tuple[IssueKey, ...]] = Field(default_factory=dict)


class WorkloadShare(Contract):
    """Points assigned at sprint start. This is allocation, not a performance measure (R18)."""

    member_id: NonEmptyStr | None  # None for work that nobody was assigned.
    display_name: NonEmptyStr
    assigned_points: Count | None
    issue_keys: tuple[IssueKey, ...] = ()
    unestimated: tuple[IssueKey, ...] = ()


class SprintMetrics(Contract):
    team_id: NonEmptyStr
    sprint: Sprint
    as_of: date
    # Calendar days, counting the first day as day 1. Set only while the sprint runs.
    day: Annotated[int, Field(ge=1)] | None = None
    length_days: Annotated[int, Field(ge=1)]
    velocity: VelocityMetrics
    commitment: CommitmentMetrics
    defects: DefectMetrics
    workload: tuple[WorkloadShare, ...] = ()
    facts: tuple[MetricFact, ...] = ()

    @property
    def is_running(self) -> bool:
        return self.day is not None


class RiskKind(StrEnum):
    BLOCKING_DEFECT = "blocking_defect"
    OPEN_BLOCKER = "open_blocker"
    SCOPE_ADDED = "scope_added"
    SPILLOVER = "spillover"
    NOT_STARTED = "not_started"
    REOPENED = "reopened"
    UNESTIMATED = "unestimated"


class RiskSignal(Contract):
    """A delivery risk that code found in the metrics. Its text is the template wording."""

    kind: RiskKind
    text: NonEmptyStr
    fact_ids: tuple[FactId, ...] = Field(min_length=1)


class WrittenBy(StrEnum):
    MODEL = "model"
    TEMPLATE = "template"  # The model's text failed the checks, or no model was asked.


class ReportSection(Contract):
    group: MetricGroup
    text: NonEmptyStr
    fact_ids: tuple[FactId, ...] = ()
    written_by: WrittenBy


class ReportRisk(Contract):
    text: NonEmptyStr
    fact_ids: tuple[FactId, ...] = Field(min_length=1)


class SprintReport(Contract):
    report_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    requested_by: NonEmptyStr
    metrics: SprintMetrics
    summary: NonEmptyStr
    summary_by: WrittenBy
    sections: tuple[ReportSection, ...]
    risks: tuple[ReportRisk, ...] = ()
    # How many drafts the report writer made. Zero when the summary came from the template
    # without asking a model.
    drafts: Annotated[int, Field(ge=0)] = 0
    generated_at: AwareDatetime = Field(default_factory=utc_now)

    @property
    def template_only(self) -> bool:
        return self.summary_by is WrittenBy.TEMPLATE and all(
            section.written_by is WrittenBy.TEMPLATE for section in self.sections
        )


class SprintReportRequest(Contract):
    """Ask for a report. Without a sprint, the report covers the sprint that is running."""

    sprint_id: NonEmptyStr | None = None
