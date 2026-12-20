"""Evidence gates and policy decisions."""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field, model_validator

from .base import Contract, NonEmptyStr
from .jira import TicketEvidence, TicketStatus
from .team import Role


class EvidenceItem(StrEnum):
    ASSIGNEE = "assignee"
    WORK_START_NOTE = "work_start_note"
    MERGE_REQUEST_URL = "merge_request_url"
    BUILD_VERSION = "build_version"
    TESTING_NOTES = "testing_notes"
    QA_OWNER = "qa_owner"
    TEST_ENVIRONMENT = "test_environment"
    QA_PASSED = "qa_passed"
    EVIDENCE_ATTACHED = "evidence_attached"
    NO_OPEN_BLOCKING_DEFECT = "no_open_blocking_defect"
    PDM_APPROVAL = "pdm_approval"
    DEPLOYED_VERSION = "deployed_version"
    RELEASE_CONFIRMATION = "release_confirmation"


class TransitionGate(Contract):
    clause_id: NonEmptyStr
    clause_text: NonEmptyStr
    from_status: TicketStatus
    to_status: TicketStatus
    allowed_roles: Annotated[tuple[Role, ...], Field(min_length=1)]
    required_evidence: Annotated[tuple[EvidenceItem, ...], Field(min_length=1)]


class GeneralRule(StrEnum):
    """Rules that apply beyond a single transition."""

    REGISTERED_MEMBER = "registered_member"
    NEXT_STATUS_ONLY = "next_status_only"
    ASSIGNED_WORK = "assigned_work"
    EVIDENCE_OWNERSHIP = "evidence_ownership"
    PDM_APPROVAL = "pdm_approval"
    OVERRIDE = "override"
    BLOCKER = "blocker"
    ACTION_ITEM = "action_item"
    EVIDENCE_FILE = "evidence_file"
    DEMO_RESET = "demo_reset"
    MEETING = "meeting"


class PolicyClause(Contract):
    clause_id: NonEmptyStr
    clause_text: NonEmptyStr


class TransitionPolicy(Contract):
    version: NonEmptyStr
    rules: dict[GeneralRule, PolicyClause]
    # Which TicketEvidence fields each role may supply.
    evidence_fields: dict[Role, tuple[NonEmptyStr, ...]]
    gates: Annotated[tuple[TransitionGate, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _is_complete_and_unambiguous(self) -> Self:
        if missing := set(GeneralRule) - set(self.rules):
            raise ValueError(f"missing rules: {sorted(missing)}")
        clauses = [gate.clause_id for gate in self.gates]
        clauses += [clause.clause_id for clause in self.rules.values()]
        moves = [(gate.from_status, gate.to_status) for gate in self.gates]
        if len(set(clauses)) != len(clauses) or len(set(moves)) != len(moves):
            raise ValueError("clause IDs and transitions must be unique")
        fields = {name for names in self.evidence_fields.values() for name in names}
        if fields != set(TicketEvidence.model_fields):
            raise ValueError("evidence_fields must cover exactly the TicketEvidence fields")
        return self


class PolicyDecision(StrEnum):
    ALLOWED = "allowed"
    DENIED = "denied"


class PolicyResult(Contract):
    """R27: a denial always cites its clause."""

    decision: PolicyDecision
    policy_version: NonEmptyStr
    clause_id: NonEmptyStr
    clause_text: NonEmptyStr
    missing_evidence: tuple[EvidenceItem, ...] = ()
    reason: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.decision is PolicyDecision.ALLOWED and self.missing_evidence:
            raise ValueError("an allowed result cannot have missing evidence")
        if self.decision is PolicyDecision.DENIED and not (self.missing_evidence or self.reason):
            raise ValueError("a denial needs missing evidence or a reason")
        return self
