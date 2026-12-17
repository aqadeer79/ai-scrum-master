"""The policy decides every Jira change, whatever the requester claims."""

import pytest

from scrum_master.audit.service import AuditService
from scrum_master.contracts import (
    AuditOutcome,
    AuditRecord,
    EvidenceItem,
    QaResult,
    Ticket,
    TicketEvidence,
    TicketStatus,
    TransitionPolicy,
)
from scrum_master.db.repositories import AuditRepository, MemberRepository
from scrum_master.policies import load_transition_policy
from scrum_master.policies.engine import PolicyEngine, VerifiedFacts
from scrum_master.synthetic.generator import generate

S = TicketStatus
FACTS = VerifiedFacts(
    attachment_ids=frozenset({"run.png"}), open_blocking_defects=frozenset(), approved_by="omar"
)
FULL = {
    "work_start_note": "Started",
    "merge_request_url": "https://git.example.com/merge/1",
    "build_version": "1.4.2",
    "testing_notes": "Main path",
    "qa_owner": "sara",
    "test_environment": "staging",
    "qa_result": QaResult.PASSED,
    "attachment_ids": ("run.png",),
    "deployed_version": "1.4.2",
    "release_confirmation": "Released",
}
# Who makes each move, and the evidence field behind each item that is claimed, not verified.
MOVES = [
    (S.TO_DO, S.IN_DEVELOPMENT, "ali", "TP-1"),
    (S.IN_DEVELOPMENT, S.READY_FOR_TEST, "ali", "TP-2"),
    (S.READY_FOR_TEST, S.IN_TEST, "sara", "TP-3"),
    (S.IN_TEST, S.READY_TO_SHOWCASE, "sara", "TP-4"),
    (S.READY_TO_SHOWCASE, S.READY_TO_RELEASE, "omar", "TP-5"),
    (S.READY_TO_RELEASE, S.DONE, "ali", "TP-6"),
]
REMOVED_BY = {
    EvidenceItem.QA_PASSED: "qa_result",
    EvidenceItem.EVIDENCE_ATTACHED: "attachment_ids",
}


def ticket(status=S.IN_DEVELOPMENT, *, without=(), assignee="ali", **evidence):
    fields = {k: v for k, v in (FULL | evidence).items() if k not in without}
    return Ticket(
        issue_key="SCRUM-101",
        sprint_id="sprint-14",
        type="story",
        summary="Improve checkout",
        status=status,
        assignee_id=assignee,
        evidence=TicketEvidence(**fields),
    )


@pytest.fixture
async def engine(database):
    members = MemberRepository(database.sessions)
    for member in generate().members:
        await members.save(member)
    return PolicyEngine(load_transition_policy(), members.get)


@pytest.mark.parametrize(("start", "target", "actor", "clause"), MOVES)
async def test_each_move_passes_with_full_evidence(engine, start, target, actor, clause):
    result = await engine.check_transition(actor, ticket(start), target, FACTS)
    assert (result.decision, result.clause_id) == ("allowed", clause)


@pytest.mark.parametrize(("start", "target", "actor", "clause"), MOVES)
async def test_each_move_is_limited_to_its_role(engine, start, target, actor, clause):
    for other in {"ali", "sara", "omar", "hina"} - {actor}:
        result = await engine.check_transition(other, ticket(start), target, FACTS)
        assert (result.decision, result.clause_id) == ("denied", clause), other


@pytest.mark.parametrize(
    ("gate", "item"),
    [(gate, item) for gate in load_transition_policy().gates for item in gate.required_evidence],
    ids=lambda value: getattr(value, "clause_id", value),
)
async def test_each_evidence_item_is_required(engine, gate, item):
    actor = next(move[2] for move in MOVES if move[3] == gate.clause_id)
    facts, subject = FACTS, ticket(gate.from_status)
    if item is EvidenceItem.ASSIGNEE:
        pytest.skip("an unassigned ticket already fails the assignment rule")
    elif item is EvidenceItem.NO_OPEN_BLOCKING_DEFECT:
        facts = VerifiedFacts(FACTS.attachment_ids, frozenset({"SCRUM-9"}))
    elif item is EvidenceItem.PDM_APPROVAL:
        facts = VerifiedFacts()
    else:
        subject = ticket(gate.from_status, without=(REMOVED_BY.get(item, item.value),))
    result = await engine.check_transition(actor, subject, gate.to_status, facts)
    assert (result.decision, result.clause_id) == ("denied", gate.clause_id)
    assert result.missing_evidence == (item,)
    assert result.clause_text == gate.clause_text


async def test_ae3_evidence_can_arrive_with_the_request(engine):
    names = ("merge_request_url", "build_version", "testing_notes")
    claimed = TicketEvidence(**{name: FULL[name] for name in names})
    bare = ticket(without=names)
    denied = await engine.check_transition("ali", bare, S.READY_FOR_TEST, FACTS)
    assert [item.value for item in denied.missing_evidence] == list(names)
    allowed = await engine.check_transition("ali", bare, S.READY_FOR_TEST, FACTS, claimed)
    assert allowed.decision == "allowed"


async def test_ae4_missing_build_version_cites_the_clause(engine):
    bare = ticket(without=("build_version",))
    result = await engine.check_transition("ali", bare, S.READY_FOR_TEST, FACTS)
    assert result.clause_id == "TP-2"
    assert "build version" in result.clause_text
    assert result.missing_evidence == (EvidenceItem.BUILD_VERSION,)


@pytest.mark.parametrize(
    ("actor", "subject", "target", "clause"),
    [
        ("stranger", ticket(), S.READY_FOR_TEST, "GP-1"),
        ("pdm", ticket(S.READY_TO_SHOWCASE), S.READY_TO_RELEASE, "GP-1"),
        ("ali", ticket(), S.DONE, "GP-2"),
        ("ali", ticket(), S.TO_DO, "GP-2"),
        ("ali", ticket(), S.IN_DEVELOPMENT, "GP-2"),
        ("zara", ticket(), S.READY_FOR_TEST, "GP-3"),
        ("ali", ticket(assignee=None), S.READY_FOR_TEST, "GP-3"),
        ("sara", ticket(S.IN_TEST, qa_owner="someone"), S.READY_TO_SHOWCASE, "GP-3"),
    ],
)
async def test_general_rules(engine, actor, subject, target, clause):
    result = await engine.check_transition(actor, subject, target, FACTS)
    assert (result.decision, result.clause_id) == ("denied", clause)


async def test_unchecked_facts_fail_closed(engine):
    result = await engine.check_transition(
        "sara", ticket(S.IN_TEST), S.READY_TO_SHOWCASE, VerifiedFacts()
    )
    assert result.missing_evidence == (
        EvidenceItem.EVIDENCE_ATTACHED,
        EvidenceItem.NO_OPEN_BLOCKING_DEFECT,
    )


async def test_claims_must_hold_up(engine):
    for subject, target, actor, item in (
        (ticket(merge_request_url="in Slack"), S.READY_FOR_TEST, "ali", "merge_request_url"),
        (ticket(merge_request_url="http://["), S.READY_FOR_TEST, "ali", "merge_request_url"),
        (ticket(S.IN_TEST, qa_result="failed"), S.READY_TO_SHOWCASE, "sara", "qa_passed"),
        (
            ticket(S.IN_TEST, attachment_ids=("made-up.png",)),
            S.READY_TO_SHOWCASE,
            "sara",
            "evidence_attached",
        ),
    ):
        result = await engine.check_transition(actor, subject, target, FACTS)
        assert result.missing_evidence == (item,)
    not_qa = await engine.check_transition(
        "sara",
        ticket(S.READY_FOR_TEST, without=("qa_owner",)),
        S.IN_TEST,
        FACTS,
        TicketEvidence(qa_owner="ali"),
    )
    assert not_qa.missing_evidence == (EvidenceItem.QA_OWNER,)


async def test_approval_must_come_from_a_pdm(engine):
    result = await engine.check_transition(
        "omar", ticket(S.READY_TO_SHOWCASE), S.READY_TO_RELEASE, VerifiedFacts(approved_by="ali")
    )
    assert result.missing_evidence == (EvidenceItem.PDM_APPROVAL,)


async def test_developer_cannot_supply_qa_evidence(engine):
    qa_pass = TicketEvidence(qa_result="passed")
    update = await engine.check_evidence_update("ali", ticket(), qa_pass)
    move = await engine.check_transition("ali", ticket(), S.READY_FOR_TEST, FACTS, qa_pass)
    assert update.clause_id == move.clause_id == "GP-4"
    assert (await engine.check_evidence_update("sara", ticket(), qa_pass)).decision == "allowed"


async def test_evidence_updates_are_limited_to_the_people_on_the_ticket(engine):
    build = TicketEvidence(build_version="1.4.3")
    results = {
        actor: (await engine.check_evidence_update(actor, ticket(), build)).clause_id
        for actor in ("zara", "sara", "omar", "stranger")
    }
    assert results == {"zara": "GP-3", "sara": "GP-4", "omar": "GP-4", "stranger": "GP-1"}
    assert (await engine.check_evidence_update("ali", ticket(), build)).decision == "allowed"


async def test_only_the_pdm_records_approval(engine):
    ready = ticket(S.READY_TO_SHOWCASE)
    for actor in ("sara", "ali", "hina", "stranger"):
        assert (await engine.check_pdm_approval(actor, ready, confirmed=True)).decision == "denied"
    for at, confirmed, decision in (
        (ready, True, "allowed"),
        (ready, False, "denied"),
        (ticket(S.IN_TEST), True, "denied"),
    ):
        result = await engine.check_pdm_approval("omar", at, confirmed=confirmed)
        assert result.decision == decision


async def test_only_the_scrum_master_overrides_and_must_say_why(engine):
    done = ticket(S.DONE)
    assert (await engine.check_override("hina", done, S.IN_TEST, "Wrong ticket")).decision == (
        "allowed"
    )
    for actor, target, reason in (
        ("omar", S.IN_TEST, "Please"),
        ("hina", S.IN_TEST, "  "),
        ("hina", S.DONE, "Same status"),
    ):
        result = await engine.check_override(actor, done, target, reason)
        assert (result.decision, result.clause_id) == ("denied", "GP-6")


async def test_override_keeps_both_audit_records(engine, database):
    log = AuditRepository(database.sessions)
    audit = AuditService(log)
    subject = ticket()
    moved = await engine.check_transition("ali", subject, S.READY_FOR_TEST, FACTS)
    async with audit.track(
        requested_by="ali", action="transition", target="SCRUM-101", inputs={}, policy=moved
    ) as original:
        pass
    fixed = await engine.check_override(
        "hina", ticket(S.READY_FOR_TEST), S.IN_DEVELOPMENT, "Wrong build"
    )
    async with audit.track(
        requested_by="hina",
        action="override",
        target="SCRUM-101",
        inputs={"reason": "Wrong build"},
        policy=fixed,
        corrects_action_id=original.action_id,
    ):
        pass
    finished = [r for r in await log.list() if r.outcome is AuditOutcome.SUCCEEDED]
    assert [r.policy.clause_id for r in finished] == ["TP-2", "GP-6"]
    assert finished[1].corrects_action_id == finished[0].action_id


async def test_denials_can_be_audited(engine, database):
    result = await engine.check_transition("ali", ticket(), S.DONE, FACTS)
    stored = await AuditService(AuditRepository(database.sessions)).record(
        AuditRecord(
            requested_by="ali",
            action="transition",
            target="SCRUM-101",
            policy=result,
            outcome="denied",
        )
    )
    assert stored.policy == result


@pytest.mark.parametrize("broken", ["rules", "evidence_fields", "gates"])
def test_incomplete_policy_files_are_rejected(broken):
    data = load_transition_policy().model_dump(mode="json")
    if broken == "rules":
        del data["rules"]["override"]
    elif broken == "evidence_fields":
        data["evidence_fields"]["dev"].append("made_up")
    else:
        data["gates"].append(data["gates"][0])
    with pytest.raises(ValueError):
        TransitionPolicy.model_validate(data)


async def test_synthetic_board_can_exercise_every_gate(engine):
    """Every gate has an active ticket, and In Test has one that passes and one that is blocked."""
    data = generate()
    active = [t for t in data.tickets if t.sprint_id == "sprint-14"]
    tickets = {t.issue_key: t for t in data.tickets}
    for start, target, actor, clause in MOVES:
        reached = set()
        for subject in (t for t in active if t.status is start):
            who = subject.assignee_id if actor == "ali" else actor
            facts = VerifiedFacts(
                attachment_ids=frozenset(
                    a.attachment_id for a in data.attachments if a.issue_key == subject.issue_key
                ),
                open_blocking_defects=frozenset(
                    key for key in subject.blocked_by_defects if tickets[key].status is not S.DONE
                ),
            )
            result = await engine.check_transition(who, subject, target, facts)
            reached.add((result.clause_id, result.missing_evidence))
        assert {clause_id for clause_id, _ in reached} == {clause}
        if clause == "TP-4":
            assert reached == {("TP-4", ()), ("TP-4", (EvidenceItem.NO_OPEN_BLOCKING_DEFECT,))}
