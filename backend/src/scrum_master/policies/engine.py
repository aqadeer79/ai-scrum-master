"""Decide whether a Jira change is allowed (R6-R8, R21, R27).

Pure decisions: nothing here writes to Jira or the audit log. The Jira MCP server's write
tools call this first, then audit the result, then act.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from scrum_master.contracts import (
    EvidenceItem,
    GeneralRule,
    IssueKey,
    MeetingRequest,
    PolicyClause,
    PolicyDecision,
    PolicyExplanation,
    PolicyResult,
    QaResult,
    Role,
    TeamMember,
    Ticket,
    TicketEvidence,
    TicketStatus,
    TimeSlot,
    TransitionGate,
    TransitionPolicy,
)

# Looks a member up in the identity store, normally `MemberRepository.get`.
MemberLookup = Callable[[str], Awaitable[TeamMember | None]]


@dataclass(frozen=True)
class VerifiedFacts:
    """What code has checked in Jira and the approval store, never what someone claimed.

    The defaults mean "not checked", which fails the gate that needs the fact.
    """

    attachment_ids: frozenset[str] = frozenset()
    open_blocking_defects: frozenset[IssueKey] | None = None
    approved_by: str | None = None


class PolicyEngine:
    def __init__(self, policy: TransitionPolicy, find_member: MemberLookup) -> None:
        self._policy = policy
        self._find_member = find_member
        self._gates = {(gate.from_status, gate.to_status): gate for gate in policy.gates}

    async def check_transition(
        self,
        actor_id: str,
        ticket: Ticket,
        target: TicketStatus,
        facts: VerifiedFacts,
        claimed: TicketEvidence | None = None,
    ) -> PolicyResult:
        """Check a move, counting evidence on the ticket plus any `claimed` with the request."""
        claimed = claimed or TicketEvidence()
        actor = await self._find_member(actor_id)
        if actor is None:
            return self._deny_rule(GeneralRule.REGISTERED_MEMBER, "The requester is not known.")
        gate = self._gates.get((ticket.status, target))
        if gate is None:
            return self._deny_rule(
                GeneralRule.NEXT_STATUS_ONLY,
                f"{ticket.issue_key} cannot move from {ticket.status} to {target}.",
            )
        if actor.role not in gate.allowed_roles:
            allowed = ", ".join(gate.allowed_roles)
            return self._deny(gate, f"This move is for: {allowed}. The requester is {actor.role}.")
        if denial := self._check_assignment(actor, ticket):
            return denial
        if denial := self._check_evidence_ownership(actor, claimed):
            return denial

        evidence = merge_evidence(ticket.evidence, claimed)
        if missing := await self._missing(gate, ticket, evidence, facts):
            return self._deny(gate, "Required evidence is missing.", missing)
        return self._allow(gate)

    async def check_evidence_update(
        self, actor_id: str, ticket: Ticket, evidence: TicketEvidence
    ) -> PolicyResult:
        """Check who is recording evidence, so a developer cannot record a QA pass."""
        actor = await self._find_member(actor_id)
        if actor is None:
            return self._deny_rule(GeneralRule.REGISTERED_MEMBER, "The requester is not known.")
        return (
            self._check_evidence_ownership(actor, evidence)
            or self._check_assignment(actor, ticket)
            or self._allow(self._policy.rules[GeneralRule.EVIDENCE_OWNERSHIP])
        )

    async def explain(
        self, ticket: Ticket, target: TicketStatus, facts: VerifiedFacts
    ) -> PolicyExplanation:
        """What the move needs and what the ticket still lacks, whoever asks."""
        gate = self._gates.get((ticket.status, target))
        missing = await self._missing(gate, ticket, ticket.evidence, facts) if gate else ()
        return PolicyExplanation(
            issue_key=ticket.issue_key,
            current_status=ticket.status,
            target_status=target,
            gate=gate,
            missing_evidence=missing,
        )

    async def check_member(self, actor_id: str) -> PolicyResult:
        if await self._find_member(actor_id) is None:
            return self._deny_rule(GeneralRule.REGISTERED_MEMBER, "The requester is not known.")
        return self._allow(self._policy.rules[GeneralRule.REGISTERED_MEMBER])

    async def check_blocker(
        self, actor_id: str, ticket: Ticket, *, confirmed_resolved: bool | None = None
    ) -> PolicyResult:
        """Check flagging, or clearing when `confirmed_resolved` is given."""
        actor = await self._find_member(actor_id)
        if actor is None:
            return self._deny_rule(GeneralRule.REGISTERED_MEMBER, "The requester is not known.")
        involved = {ticket.assignee_id, ticket.evidence.qa_owner}
        if actor.role is not Role.SCRUM_MASTER and actor.member_id not in involved:
            return self._deny_rule(
                GeneralRule.BLOCKER, f"The requester is not working on {ticket.issue_key}."
            )
        if confirmed_resolved is False:
            return self._deny_rule(
                GeneralRule.BLOCKER, "The requester has not confirmed that it is resolved."
            )
        return self._allow(self._policy.rules[GeneralRule.BLOCKER])

    async def check_action_item(self, actor_id: str, *, confirmed: bool) -> PolicyResult:
        return await self._check_scrum_master(
            actor_id, GeneralRule.ACTION_ITEM, None if confirmed else "It has not been confirmed."
        )

    async def check_demo_reset(self, actor_id: str) -> PolicyResult:
        return await self._check_scrum_master(actor_id, GeneralRule.DEMO_RESET)

    async def check_meeting(
        self, actor_id: str, request: MeetingRequest, slot: TimeSlot
    ) -> PolicyResult:
        if await self._find_member(actor_id) is None:
            return self._deny_rule(GeneralRule.REGISTERED_MEMBER, "The requester is not known.")
        if actor_id != request.requested_by:
            return self._deny_rule(GeneralRule.MEETING, "Someone else asked for this meeting.")
        if slot not in request.candidate_slots:
            return self._deny_rule(GeneralRule.MEETING, "That time was not offered.")
        return self._allow(self._policy.rules[GeneralRule.MEETING])

    def deny_evidence_file(self, reason: str) -> PolicyResult:
        """For the server, which has read the file and found it unacceptable."""
        return self._deny_rule(GeneralRule.EVIDENCE_FILE, reason)

    async def check_pdm_approval(
        self, actor_id: str, ticket: Ticket, *, confirmed: bool
    ) -> PolicyResult:
        actor = await self._find_member(actor_id)
        if actor is None or actor.role is not Role.PDM:
            return self._deny_rule(GeneralRule.PDM_APPROVAL, "The requester is not the PDM.")
        if ticket.status is not TicketStatus.READY_TO_SHOWCASE:
            return self._deny_rule(
                GeneralRule.PDM_APPROVAL, f"{ticket.issue_key} is {ticket.status}."
            )
        if not confirmed:
            return self._deny_rule(
                GeneralRule.PDM_APPROVAL, "The approval is unknown, expired, or already used."
            )
        return self._allow(self._policy.rules[GeneralRule.PDM_APPROVAL])

    async def check_override(
        self, actor_id: str, ticket: Ticket, target: TicketStatus, reason: str
    ) -> PolicyResult:
        problem = None
        if not reason.strip():
            problem = "No reason was given."
        elif ticket.status is target:
            problem = f"{ticket.issue_key} is already {target}."
        return await self._check_scrum_master(actor_id, GeneralRule.OVERRIDE, problem)

    async def _check_scrum_master(
        self, actor_id: str, rule: GeneralRule, problem: str | None = None
    ) -> PolicyResult:
        actor = await self._find_member(actor_id)
        if actor is None or actor.role is not Role.SCRUM_MASTER:
            return self._deny_rule(rule, "The requester is not the Scrum Master.")
        return self._deny_rule(rule, problem) if problem else self._allow(self._policy.rules[rule])

    def _check_assignment(self, actor: TeamMember, ticket: Ticket) -> PolicyResult | None:
        if actor.role is Role.DEV and ticket.assignee_id != actor.member_id:
            return self._deny_rule(
                GeneralRule.ASSIGNED_WORK, f"{ticket.issue_key} is not assigned to the requester."
            )
        qa_owner = ticket.evidence.qa_owner
        if actor.role is Role.QA and qa_owner not in (None, actor.member_id):
            return self._deny_rule(
                GeneralRule.ASSIGNED_WORK, f"{ticket.issue_key} has a different QA owner."
            )
        return None

    def _check_evidence_ownership(
        self, actor: TeamMember, evidence: TicketEvidence
    ) -> PolicyResult | None:
        permitted = self._policy.evidence_fields.get(actor.role, ())
        refused = sorted(set(_supplied(evidence)) - set(permitted))
        if refused:
            return self._deny_rule(
                GeneralRule.EVIDENCE_OWNERSHIP,
                f"A {actor.role} cannot supply: {', '.join(refused)}.",
            )
        return None

    async def _missing(
        self, gate: TransitionGate, ticket: Ticket, evidence: TicketEvidence, facts: VerifiedFacts
    ) -> tuple[EvidenceItem, ...]:
        return tuple(
            [
                item
                for item in gate.required_evidence
                if not await self._is_satisfied(item, ticket, evidence, facts)
            ]
        )

    async def _is_satisfied(
        self, item: EvidenceItem, ticket: Ticket, evidence: TicketEvidence, facts: VerifiedFacts
    ) -> bool:
        match item:
            case EvidenceItem.ASSIGNEE:
                return ticket.assignee_id is not None
            case EvidenceItem.MERGE_REQUEST_URL:
                return _is_web_link(evidence.merge_request_url)
            case EvidenceItem.QA_OWNER:
                return await self._has_role(evidence.qa_owner, Role.QA)
            case EvidenceItem.QA_PASSED:
                return evidence.qa_result is QaResult.PASSED
            case EvidenceItem.EVIDENCE_ATTACHED:
                return not facts.attachment_ids.isdisjoint(evidence.attachment_ids)
            case EvidenceItem.NO_OPEN_BLOCKING_DEFECT:
                return facts.open_blocking_defects == frozenset()
            case EvidenceItem.PDM_APPROVAL:
                return await self._has_role(facts.approved_by, Role.PDM)
            case (
                EvidenceItem.WORK_START_NOTE
                | EvidenceItem.BUILD_VERSION
                | EvidenceItem.TESTING_NOTES
                | EvidenceItem.TEST_ENVIRONMENT
                | EvidenceItem.DEPLOYED_VERSION
                | EvidenceItem.RELEASE_CONFIRMATION
            ):
                return getattr(evidence, item.value) is not None
        return False  # An evidence item with no check here is never satisfied.

    async def _has_role(self, member_id: str | None, role: Role) -> bool:
        member = await self._find_member(member_id) if member_id else None
        return member is not None and member.role is role

    def _allow(self, clause: PolicyClause | TransitionGate) -> PolicyResult:
        return self._result(PolicyDecision.ALLOWED, clause)

    def _deny(
        self,
        clause: PolicyClause | TransitionGate,
        reason: str,
        missing: tuple[EvidenceItem, ...] = (),
    ) -> PolicyResult:
        return self._result(PolicyDecision.DENIED, clause, reason, missing)

    def _deny_rule(self, rule: GeneralRule, reason: str) -> PolicyResult:
        return self._deny(self._policy.rules[rule], reason)

    def _result(
        self,
        decision: PolicyDecision,
        clause: PolicyClause | TransitionGate,
        reason: str = "",
        missing: tuple[EvidenceItem, ...] = (),
    ) -> PolicyResult:
        return PolicyResult(
            decision=decision,
            policy_version=self._policy.version,
            clause_id=clause.clause_id,
            clause_text=clause.clause_text,
            missing_evidence=missing,
            reason=reason,
        )


def merge_evidence(current: TicketEvidence, claimed: TicketEvidence) -> TicketEvidence:
    """Newly supplied values win, except attachments, which accumulate."""
    supplied = _supplied(claimed)
    attachments = dict.fromkeys(current.attachment_ids + claimed.attachment_ids)
    return current.model_copy(update=supplied | {"attachment_ids": tuple(attachments)})


def _supplied(evidence: TicketEvidence) -> dict[str, object]:
    return {name: value for name, value in evidence if value not in (None, ())}


def _is_web_link(value: str | None) -> bool:
    try:
        parts = urlsplit(value or "")
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)
