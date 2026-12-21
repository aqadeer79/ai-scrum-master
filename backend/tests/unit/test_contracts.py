from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from scrum_master import contracts as c
from scrum_master.contracts import typescript
from scrum_master.policies import load_transition_policy

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def test_typescript_mirror_is_up_to_date():
    assert typescript.OUTPUT.read_text(encoding="utf-8") == typescript.render(), (
        "Run: uv run python -m scrum_master.contracts.typescript"
    )


def test_every_contract_and_field_is_mirrored():
    rendered = typescript.render()
    for model in typescript._models():
        body = rendered.split(f"export interface {model.__name__} {{\n")[1].split("}\n")[0]
        assert [line.split(":")[0].strip() for line in body.splitlines()] == list(
            model.model_fields
        )


@pytest.mark.parametrize("model", typescript._models(), ids=lambda m: m.__name__)
def test_missing_required_fields_are_rejected(model):
    required = [name for name, field in model.model_fields.items() if field.is_required()]
    if not required:
        pytest.skip("every field is optional")
    with pytest.raises(ValidationError) as caught:
        model.model_validate({})
    assert {error["loc"][0] for error in caught.value.errors()} == set(required)


def test_transition_policy_matches_the_plan():
    s, e, r = c.TicketStatus, c.EvidenceItem, c.Role
    gates = load_transition_policy().gates
    assert [(g.from_status, g.to_status, g.allowed_roles, g.required_evidence) for g in gates] == [
        (s.TO_DO, s.IN_DEVELOPMENT, (r.DEV,), (e.ASSIGNEE, e.WORK_START_NOTE)),
        (
            s.IN_DEVELOPMENT,
            s.READY_FOR_TEST,
            (r.DEV,),
            (e.MERGE_REQUEST_URL, e.BUILD_VERSION, e.TESTING_NOTES),
        ),
        (s.READY_FOR_TEST, s.IN_TEST, (r.QA,), (e.QA_OWNER, e.TEST_ENVIRONMENT)),
        (
            s.IN_TEST,
            s.READY_TO_SHOWCASE,
            (r.QA,),
            (e.QA_PASSED, e.EVIDENCE_ATTACHED, e.NO_OPEN_BLOCKING_DEFECT),
        ),
        (s.READY_TO_SHOWCASE, s.READY_TO_RELEASE, (r.PDM,), (e.PDM_APPROVAL,)),
        (
            s.READY_TO_RELEASE,
            s.DONE,
            (r.DEV,),
            (e.DEPLOYED_VERSION, e.RELEASE_CONFIRMATION),
        ),
    ]


def test_role_claimed_in_a_proposed_action_is_rejected():
    with pytest.raises(ValidationError, match="role"):
        c.ProposedAction(
            kind="transition",
            issue_key="SCRUM-12",
            requested_by="ali",
            target_status="Done",
            role="pdm",
        )


def test_proposed_action_needs_the_fields_of_its_kind():
    with pytest.raises(ValidationError, match="target_status"):
        c.ProposedAction(kind="transition", issue_key="SCRUM-12", requested_by="ali")


def test_anonymous_feedback_cannot_hold_an_author_or_time():
    assert set(c.AnonymousFeedback.model_fields) == {"feedback_id", "retro_id", "category", "text"}
    with pytest.raises(ValidationError):
        c.ChannelMessage(
            team_id="phoenix", channel="retrospective", sender="member", member_id="ali", text="hi"
        )


def _meeting(**changes):
    window = {"start": NOW, "end": NOW + timedelta(hours=4)}
    return c.MeetingRequest(
        **{
            "team_id": "phoenix",
            "requested_by": "ali",
            "participant_ids": ("sara",),
            "duration_minutes": 30,
            "purpose": "Sync",
            "description": "Redis timeout",
            "window": window,
        }
        | changes
    )


def test_meeting_request_rules():
    slot = {"start": NOW, "end": NOW + timedelta(minutes=30)}
    assert _meeting(candidate_slots=(slot,), selected_slot=slot, status="booked")
    for bad in (
        {"participant_ids": ()},
        {"duration_minutes": 300},
        {"selected_slot": slot},
        {"status": "booked"},
        {"candidate_slots": (slot,) * 4},
        {"window": {"start": NOW.replace(tzinfo=None), "end": NOW}},
    ):
        with pytest.raises(ValidationError):
            _meeting(**bad)


def test_policy_denial_must_be_explained():
    with pytest.raises(ValidationError):
        c.PolicyResult(decision="denied", policy_version="1", clause_id="TP-2", clause_text="text")


def test_created_action_item_needs_owner_and_date():
    with pytest.raises(ValidationError):
        c.RetroActionItem(summary="Fix flaky tests", status=c.ActionStatus.CREATED)
