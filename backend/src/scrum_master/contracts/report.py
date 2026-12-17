"""Sprint intelligence report. Every number is computed by code, never by a model."""

from typing import Annotated

from pydantic import AwareDatetime, Field

from .base import Contract, IssueKey, NonEmptyStr, new_id, utc_now

Count = Annotated[int, Field(ge=0)]


class SprintVelocity(Contract):
    sprint_id: NonEmptyStr
    completed_points: Count


class CommitmentMetrics(Contract):
    committed_points: Count
    added_points: Count
    completed_points: Count
    spillover_issue_keys: tuple[IssueKey, ...] = ()


class DefectMetrics(Contract):
    created: Count
    resolved: Count
    reopened: Count
    open_blocking: Count


class WorkloadShare(Contract):
    """Points assigned at sprint start. This is allocation, not a performance measure (R18)."""

    member_id: NonEmptyStr
    assigned_points: Count


class SprintReport(Contract):
    report_id: NonEmptyStr = Field(default_factory=new_id)
    team_id: NonEmptyStr
    sprint_id: NonEmptyStr
    velocity: tuple[SprintVelocity, ...]
    commitment: CommitmentMetrics
    defects: DefectMetrics
    workload: tuple[WorkloadShare, ...]
    narrative: str = ""
    risks: tuple[NonEmptyStr, ...] = ()
    generated_at: AwareDatetime = Field(default_factory=utc_now)
