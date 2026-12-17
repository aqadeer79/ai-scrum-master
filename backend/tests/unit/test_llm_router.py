import asyncio

import httpx
import litellm
import pytest
from google.adk.models import LlmResponse
from google.adk.models.lite_llm import LiteLlm
from google.genai import types
from google.genai.errors import ClientError, ServerError
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel

from scrum_master.config.settings import DEFAULT_ROUTES, BudgetSettings, ModelPrice, Route
from scrum_master.contracts import ModelTask, ModelTier
from scrum_master.db.repositories import ModelCallRepository
from scrum_master.llm import router as router_module
from scrum_master.llm.budget import CircuitBreakerError, start_run
from scrum_master.llm.providers import OFFLINE_MODEL, AdkProvider, ModelError, create_provider
from scrum_master.llm.router import ModelRouter, StructuredOutputError, response_text
from tests.support.models import ScriptedProvider, ask, offline_settings, scripted

SETTINGS = offline_settings()
BUSY = ServerError(503, {"error": {"message": "overloaded"}})


class Answer(BaseModel):
    number: int


def test_each_task_goes_to_its_tier():
    router, models = ModelRouter(SETTINGS, {}), SETTINGS.models
    cloud = [models.fast, models.fast_fallback]
    assert router.models_for(ModelTask.SAFETY) == [models.guard]
    assert router.models_for(ModelTask.TOPIC) == [models.local]
    assert router.models_for(ModelTask.STANDUP_EXTRACTION) == [*cloud, models.local]
    assert router.models_for(ModelTask.RISK_NARRATIVE) == [models.frontier, *cloud, models.local]
    assert router.models_for(ModelTask.JUDGE) == [models.judge]


def test_private_tasks_never_reach_a_cloud_model():
    routes = {ModelTask.RETRO_THEMES: Route(tier=ModelTier.FRONTIER, private=True)}
    for settings in (SETTINGS, offline_settings(routes=routes)):
        chain = ModelRouter(settings, {}).models_for(ModelTask.RETRO_THEMES)
        assert chain == [settings.models.local]


@pytest.mark.parametrize(
    "failure",
    [
        BUSY,
        ClientError(429, {"error": {"message": "quota"}}),
        ClientError(404, {"error": {"message": "retired"}}),
        httpx.ConnectError("refused"),
        TimeoutError(),
        litellm.exceptions.APIConnectionError("down", "ollama", "gemma"),
    ],
)
async def test_ae14_an_outage_falls_back_and_is_recorded(failure):
    records = []

    async def record(item):
        records.append(item)

    providers = scripted(SETTINGS, fast=failure, fast_fallback=failure, local="from gemma")
    response = await ModelRouter(SETTINGS, providers, record=record).generate(
        ModelTask.STANDUP_EXTRACTION, ask("hello")
    )
    assert response_text(response) == "from gemma"
    assert [item.model for item in records] == router_chain()
    assert [item.error is None for item in records] == [False, False, True]
    assert records[-1].fallback_from == SETTINGS.models.fast


def router_chain():
    models = SETTINGS.models
    return [models.fast, models.fast_fallback, models.local]


async def test_a_rejected_request_is_not_hidden_by_a_fallback():
    denied = ClientError(403, {"error": {"message": "bad key"}})
    providers = scripted(SETTINGS, fast=denied, fast_fallback="never used")
    with pytest.raises(ClientError):
        await ModelRouter(SETTINGS, providers).generate(ModelTask.CHAT, ask("hi"))


async def test_offline_rules_are_the_last_resort():
    offline = {ModelTask.CHAT: lambda text: f"heard {text}"}
    router = ModelRouter(SETTINGS, scripted(SETTINGS, fast=BUSY), offline)
    assert response_text(await router.generate(ModelTask.CHAT, ask("hi"))) == "heard hi"
    with pytest.raises(ModelError, match="no model is available"):
        await router.generate(ModelTask.ROUTING, ask("hi"))


async def test_limits_come_from_the_route():
    routes = {
        ModelTask.CHAT: Route(
            tier=ModelTier.FAST, temperature=0.4, max_output_tokens=77, timeout_seconds=0.05
        )
    }
    settings = offline_settings(routes=routes)
    providers = scripted(settings, fast="ok")
    await ModelRouter(settings, providers).generate(ModelTask.CHAT, ask("hi"))
    config = providers[settings.models.fast].requests[0].config
    assert (config.temperature, config.max_output_tokens) == (0.4, 77)

    class Slow(ScriptedProvider):
        async def generate(self, task, request):
            await asyncio.sleep(5)

    slow = {settings.models.fast: Slow(settings.models.fast, "late")} | scripted(
        settings, local="in time"
    )
    response = await ModelRouter(settings, slow).generate(ModelTask.CHAT, ask("hi"))
    assert response_text(response) == "in time"


async def test_budget_breaches_trip_the_circuit_breaker():
    router = ModelRouter(SETTINGS, scripted(SETTINGS, fast="ok"))
    with start_run(BudgetSettings(max_model_calls=2)) as run:
        await router.generate(ModelTask.CHAT, ask("1"))
        await router.generate(ModelTask.CHAT, ask("2"))
        with pytest.raises(CircuitBreakerError, match="2 model calls") as caught:
            await router.generate(ModelTask.CHAT, ask("3"))
        assert caught.value.rail == "model_call_limit" and run.tokens == 40
    with start_run(BudgetSettings(max_tokens=15)), pytest.raises(CircuitBreakerError) as caught:
        await router.generate(ModelTask.CHAT, ask("1"))
    assert caught.value.rail == "token_limit"
    with start_run(BudgetSettings(max_graph_steps=1)) as run:
        run.count_step()
        with pytest.raises(CircuitBreakerError):
            run.count_step()


async def test_an_invalid_answer_is_explained_to_the_model_and_retried():
    providers = scripted(SETTINGS, fast=["nonsense", '```json\n{"number": 7}\n```'])
    router = ModelRouter(SETTINGS, providers)
    answer = await router.generate_structured(ModelTask.CHAT, ask("A number?"), Answer)
    assert answer == Answer(number=7)
    second = providers[SETTINGS.models.fast].requests[1]
    assert "did not match the schema" in second.contents[-1].parts[0].text
    assert second.config.response_schema is Answer


async def test_ae15_parsing_stops_after_two_retries():
    providers = scripted(SETTINGS, fast='{"number": "seven"}')
    with pytest.raises(StructuredOutputError):
        await ModelRouter(SETTINGS, providers).generate_structured(
            ModelTask.CHAT, ask("A number?"), Answer
        )
    assert len(providers[SETTINGS.models.fast].requests) == 3


async def test_calls_are_stored_and_traced_without_their_content(database, monkeypatch):
    exporter = InMemorySpanExporter()
    tracing = TracerProvider()
    tracing.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(router_module, "tracer", tracing.get_tracer("test"))

    settings = offline_settings(
        model_prices=[
            ModelPrice(model="gemini-3.8-flash", input=1, output=2),
            ModelPrice(model="gemini-3.8-flash", valid_from="2999-01-01", input=100, output=100),
        ]
    )
    calls = ModelCallRepository(database.sessions)
    router = ModelRouter(settings, scripted(settings, fast="private words"), record=calls.add)
    with start_run(BudgetSettings()) as run:
        await router.generate(ModelTask.CHAT, ask("secret words"))

    (stored,) = await calls.list(run_id=run.run_id)
    assert (stored.input_tokens, stored.output_tokens) == (10, 10)
    assert stored.cost_usd == pytest.approx(30 / 1_000_000)
    (span,) = exporter.get_finished_spans()
    assert span.attributes["model.model"] == "gemini-3.8-flash"
    assert span.attributes["model.tier"] == "fast"
    assert "words" not in stored.model_dump_json() + str(dict(span.attributes))


@pytest.mark.expects_errors
async def test_a_broken_call_log_does_not_lose_the_answer():
    async def broken(_record):
        raise RuntimeError("database is down")

    router = ModelRouter(SETTINGS, scripted(SETTINGS, fast="ok"), record=broken)
    assert response_text(await router.generate(ModelTask.CHAT, ask("hi"))) == "ok"


def test_gemini_needs_a_key_and_other_models_go_to_ollama():
    assert create_provider("gemini-3.8-flash", SETTINGS) is None
    assert isinstance(create_provider("gemma4:12b", SETTINGS), AdkProvider)
    keyed = offline_settings(gemini_api_key="test-key")
    assert create_provider("gemini-3.8-flash", keyed).model == "gemini-3.8-flash"
    router = ModelRouter.from_settings(SETTINGS, {})
    assert OFFLINE_MODEL not in router.models_for(ModelTask.CHAT)


async def test_local_models_are_not_told_that_every_field_is_required():
    sent = []

    class Recorder(LiteLlm):
        async def generate_content_async(self, llm_request, stream=False):
            sent.append(llm_request.config.response_schema)
            yield LlmResponse(content=types.Content(parts=[types.Part(text="{}")]))

    class Build(BaseModel):
        version: str | None = None

    request = ask("hello")
    request.config.response_schema = Build
    provider = AdkProvider("gemma", Recorder(model="ollama_chat/gemma"))
    await provider.generate(ModelTask.CHAT, request)
    assert "required" not in sent[0]["json_schema"]["schema"]


def test_local_models_get_time_to_load_but_guards_do_not():
    router = ModelRouter(offline_settings(), {})
    fast, guard = DEFAULT_ROUTES[ModelTask.ROUTING], DEFAULT_ROUTES[ModelTask.SAFETY]
    assert router._timeout("gemini-3.8-flash", fast) == 15
    assert router._timeout("gemma4:12b", fast) == 120
    assert router._timeout("shieldgemma:2b", guard) == 10
