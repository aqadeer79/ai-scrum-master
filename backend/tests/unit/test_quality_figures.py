"""Traces without content, and the figures on the Quality tab (U13, R30, R31)."""

from datetime import UTC, datetime, timedelta

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Status, StatusCode
from pydantic import ValidationError

from scrum_master.config.settings import BudgetSettings
from scrum_master.contracts import (
    GoldenCase,
    ModelCallRecord,
    ModelTask,
    ModelTier,
    PromoteRequest,
    Role,
    SampledAnswer,
)
from scrum_master.llm.budget import start_run
from scrum_master.observability.tracing import StoredSpans, keep
from scrum_master.quality.faithfulness import (
    WORD_COUNT,
    by_word_overlap,
    is_sampled,
    score,
    without_citations,
)
from scrum_master.quality.service import cache_hit_rate, percentile, usage_by_task

SECRET = "Ali said the release is late because Zara was ill"


class Collected:
    def __init__(self) -> None:
        self.records = []

    def add(self, record) -> None:
        self.records.append(record)


def traced():
    processor, store = StoredSpans(), Collected()
    processor.store = store
    provider = TracerProvider()
    provider.add_span_processor(processor)
    return provider.get_tracer("test"), store


def test_spans_keep_names_and_numbers_but_no_content():
    tracer, store = traced()
    with (
        start_run(BudgetSettings(), "run-1", "phoenix"),
        tracer.start_as_current_span("call_llm") as span,
    ):
        span.set_attributes(
            {
                "gen_ai.operation.name": "chat",
                "gen_ai.request.model": "gemma4:12b",
                "gen_ai.usage.input_tokens": 120,
                "gcp.vertex.agent.llm_request": SECRET,
                "gcp.vertex.agent.tool_call_args": SECRET,
                "gcp.vertex.agent.session_id": "session-1",
                "gen_ai.conversation.id": "session-1",
                "model.task": "knowledge_answer",
                "model.prompt": SECRET,  # Not a field of the call record.
            }
        )
        span.add_event("gen_ai.user.message", {"content": SECRET})
        span.set_status(Status(StatusCode.ERROR, SECRET))
    (record,) = store.records
    assert record.attributes == {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": "gemma4:12b",
        "gen_ai.usage.input_tokens": 120,
        "model.task": "knowledge_answer",
        "scrum.run_id": "run-1",
        "scrum.team_id": "phoenix",
    }
    assert (record.run_id, record.team_id, record.error) == ("run-1", "phoenix", True)
    assert SECRET not in record.model_dump_json()


def test_a_span_outside_any_run_is_not_kept():
    tracer, store = traced()
    with tracer.start_as_current_span("startup"):
        pass
    assert store.records == []


def test_lists_are_dropped_and_long_values_cut_short():
    kept = keep([("gen_ai.agent.name", "x" * 500), ("gen_ai.request.model", ["a", "b"])])
    assert kept == {"gen_ai.agent.name": "x" * 200}


def test_the_sample_is_about_a_tenth_and_the_same_every_time():
    ids = [f"message-{number}" for number in range(10_000)]
    chosen = [question_id for question_id in ids if is_sampled(question_id, 0.1)]
    assert 900 < len(chosen) < 1100
    assert chosen == [question_id for question_id in ids if is_sampled(question_id, 0.1)]
    assert not any(is_sampled(question_id, 0) for question_id in ids)
    assert all(is_sampled(question_id, 1) for question_id in ids[:100])


def test_code_computes_the_score_from_the_claims():
    sample = SampledAnswer(
        question_id="q1",
        team_id="phoenix",
        answer="It needs a merge-request link [dod#1]. It needs a signed form.",
        sources="[dod#1] Definition of Done\nNeeds a merge-request link and testing notes.",
    )
    answer = without_citations(sample.answer)
    assert answer == "It needs a merge-request link. It needs a signed form."
    found = score(sample, by_word_overlap(sample.sources, answer), WORD_COUNT)
    assert (found.score, found.claims, found.model) == (0.5, 2, WORD_COUNT)
    assert found.unsupported == ("It needs a signed form.",)


def call(task, run_id, *, hit=False, latency=100, cost=0.0, **extra) -> ModelCallRecord:
    return ModelCallRecord(
        run_id=run_id,
        task=task,
        tier=ModelTier.FAST,
        model="gemini-3.8-flash",
        input_tokens=10,
        output_tokens=10,
        latency_ms=latency,
        cost_usd=cost,
        cache_hit=hit,
        **extra,
    )


def test_the_cache_hit_rate_counts_answers_not_calls():
    calls = [
        call(ModelTask.KNOWLEDGE_ANSWER, "a"),
        call(ModelTask.KNOWLEDGE_ANSWER, "a"),  # The same answer, after a tool call.
        call(ModelTask.KNOWLEDGE_ANSWER, "b", hit=True),
        call(ModelTask.ROUTING, "a"),
    ]
    assert cache_hit_rate(calls) == 0.5
    assert cache_hit_rate([call(ModelTask.ROUTING, "a")]) is None


def test_usage_by_task_has_latency_errors_and_fallbacks():
    calls = [call(ModelTask.ROUTING, str(n), latency=n * 10, cost=0.001) for n in range(1, 21)]
    calls.append(call(ModelTask.ROUTING, "x", latency=5, error="TimeoutError"))
    calls.append(call(ModelTask.ROUTING, "y", latency=5, fallback_from="gemini-3.8-flash"))
    (routing,) = usage_by_task(calls)
    assert (routing.calls, routing.errors, routing.fallbacks) == (22, 1, 1)
    assert routing.p50_ms == percentile(sorted(c.latency_ms for c in calls), 0.5)
    assert routing.p95_ms >= routing.p50_ms and routing.cost_usd == 0.02


def test_a_promoted_case_is_a_line_of_the_golden_set():
    case = GoldenCase(
        answer_id="q1:1",
        question="What do I need before Ready for Test?",
        role=Role.DEV,
        passages=("needs a merge-request link",),
        answer="A merge-request link.",
        promoted_by="hina",
        promoted_at=datetime(2026, 12, 17, tzinfo=UTC) + timedelta(hours=1),
    )
    line = case.for_golden_set()
    assert line["id"].startswith("promoted-") and "promoted_by" not in line
    assert set(line) == {"id", "question", "role", "passages", "answer"}


@pytest.mark.parametrize(
    "body", [{"answer": "Yes", "passages": []}, {"answer": "", "passages": ["needs a link"]}]
)
def test_an_answer_needs_its_passages(body):
    with pytest.raises(ValidationError):
        PromoteRequest.model_validate(body)
    assert PromoteRequest.model_validate({}).passages == []  # The fallback was right.
