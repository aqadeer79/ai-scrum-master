"""The one governed way to call a model (U3).

Picks the model for a task, applies its limits, falls back when a provider is unavailable, and
records every attempt. Records and traces never contain prompts or answers.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import TypeVar

import httpx
from google.adk.models import LlmRequest, LlmResponse
from google.genai import types
from opentelemetry import trace
from pydantic import BaseModel, ValidationError

from scrum_master.config.settings import Route, Settings
from scrum_master.contracts import ModelCallRecord, ModelTask, ModelTier, utc_now
from scrum_master.llm.budget import current_run
from scrum_master.llm.providers import (
    ModelError,
    OfflineHandler,
    OfflineProvider,
    Provider,
    create_provider,
    runs_in_ollama,
)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)
Schema = TypeVar("Schema", bound=BaseModel)
Recorder = Callable[[ModelCallRecord], Awaitable[None]]

MAX_PARSE_RETRIES = 2


class StructuredOutputError(ModelError):
    """The answer still did not match the schema after the allowed retries."""


class ModelRouter:
    def __init__(
        self,
        settings: Settings,
        providers: Mapping[str, Provider],
        offline: Mapping[ModelTask, OfflineHandler] | None = None,
        record: Recorder | None = None,
    ) -> None:
        """`providers` maps model IDs to providers. A missing one is skipped."""
        self._settings = settings
        self._providers = providers
        self._offline = OfflineProvider(offline or {})
        self._record = record

    def record_with(self, record: Recorder) -> None:
        """Send call records to `record`, unless the router has a recorder already."""
        self._record = self._record or record

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        offline: Mapping[ModelTask, OfflineHandler],
        record: Recorder | None = None,
    ) -> "ModelRouter":
        models = settings.models
        ids = {
            models.guard,
            models.local,
            models.fast,
            models.fast_fallback,
            models.frontier,
            models.judge,
            models.vision,
        }
        found = {model: create_provider(model, settings) for model in ids}
        return cls(settings, {m: p for m, p in found.items() if p}, offline, record)

    def models_for(self, task: ModelTask) -> list[str]:
        """The models to try, in order (§3.4)."""
        route, models = self._settings.route(task), self._settings.models
        if task is ModelTask.JUDGE:
            return [models.judge]  # Pinned: a fallback would make scores incomparable.
        if task is ModelTask.SCREENSHOT_CAPTION:
            return [models.vision]
        cloud = [models.fast, models.fast_fallback]
        chain = {
            ModelTier.GUARD: [models.guard],
            ModelTier.LOCAL: [models.local],
            ModelTier.FAST: [*cloud, models.local],
            ModelTier.FRONTIER: [models.frontier, *cloud, models.local],
        }[route.tier]
        if route.private:
            chain = [model for model in chain if runs_in_ollama(model)]
        return list(dict.fromkeys(chain))

    async def generate(self, task: ModelTask, request: LlmRequest) -> LlmResponse:
        route = self._settings.route(task)
        request.config.temperature = route.temperature
        request.config.max_output_tokens = route.max_output_tokens

        chain = [self._providers[m] for m in self.models_for(task) if m in self._providers]
        if self._offline.supports(task):
            chain.append(self._offline)
        failed_model = None
        for provider in chain:
            try:
                return await self._attempt(provider, task, request, failed_model)
            except Exception as error:
                if not _is_unavailable(error):
                    raise
                logger.warning(
                    "%s is unavailable for %s: %s", provider.model, task, type(error).__name__
                )
                failed_model = failed_model or provider.model
        raise ModelError(f"no model is available for {task}")

    async def generate_structured(
        self, task: ModelTask, request: LlmRequest, schema: type[Schema]
    ) -> Schema:
        """Get an answer that matches `schema`, telling the model about its mistakes."""
        request.config.response_schema = schema
        request.config.response_mime_type = "application/json"
        for attempt in range(MAX_PARSE_RETRIES + 1):
            text = response_text(await self.generate(task, request))
            try:
                return schema.model_validate_json(_strip_code_fence(text))
            except ValidationError as error:
                logger.warning("%s gave an invalid answer on attempt %s", task, attempt + 1)
                problems = error.json(include_input=False, include_url=False, include_context=False)
            request.contents += [
                types.Content(role="model", parts=[types.Part(text=text or "(empty)")]),
                types.Content(
                    role="user",
                    parts=[
                        types.Part(
                            text=f"That did not match the schema. Problems: {problems}\n"
                            "Answer again with only the corrected JSON."
                        )
                    ],
                ),
            ]
        raise StructuredOutputError(f"no valid answer for {task}")

    async def record_cache_hit(self, task: ModelTask) -> None:
        """Count an answer that needed no model, so that the hit rate can be seen (R30)."""
        run = current_run()
        record = ModelCallRecord(
            run_id=run.run_id,
            team_id=run.team_id,
            standup_id=run.standup_id,
            task=task,
            tier=self._settings.route(task).tier,
            model="semantic-cache",
            input_tokens=0,
            output_tokens=0,
            latency_ms=0,
            cost_usd=0,
            cache_hit=True,
        )
        await self._save(record)

    async def _attempt(
        self, provider: Provider, task: ModelTask, request: LlmRequest, failed_model: str | None
    ) -> LlmResponse:
        route = self._settings.route(task)
        run = current_run()
        run.count_model_call()
        started = time.monotonic()
        response, error = None, None
        with tracer.start_as_current_span("model.call") as span:
            try:
                async with asyncio.timeout(self._timeout(provider.model, route)):
                    response = await provider.generate(task, request)
                return response
            except Exception as caught:
                error = type(caught).__name__
                raise
            finally:
                usage = response.usage_metadata if response else None
                input_tokens = (usage and usage.prompt_token_count) or 0
                # Thinking is billed as output.
                output_tokens = (usage and usage.candidates_token_count) or 0
                output_tokens += (usage and usage.thoughts_token_count) or 0
                record = ModelCallRecord(
                    run_id=run.run_id,
                    team_id=run.team_id,
                    standup_id=run.standup_id,
                    task=task,
                    tier=route.tier,
                    model=provider.model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=round((time.monotonic() - started) * 1000),
                    cost_usd=self._cost(provider.model, input_tokens, output_tokens),
                    fallback_from=failed_model,
                    error=error,
                )
                for name, value in record.model_dump(mode="json", exclude_none=True).items():
                    span.set_attribute(f"model.{name}", value)
                await self._save(record)
                if response:
                    run.count_tokens(input_tokens, output_tokens)

    def _timeout(self, model: str, route: Route) -> float:
        if not runs_in_ollama(model) or route.tier is ModelTier.GUARD:
            return route.timeout_seconds
        return max(route.timeout_seconds, self._settings.local_timeout_seconds)

    async def _save(self, record: ModelCallRecord) -> None:
        if self._record is None:
            return
        try:
            await self._record(record)
        except Exception:  # Losing a measurement is better than losing the answer.
            logger.exception("could not save a model call record")

    def _cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        today = utc_now().date()
        prices = [
            price
            for price in self._settings.model_prices
            if price.model == model and price.valid_from <= today
        ]
        if not prices:
            return 0.0
        price = max(prices, key=lambda item: item.valid_from)
        return (input_tokens * price.input + output_tokens * price.output) / 1_000_000


def response_text(response: LlmResponse) -> str:
    parts = (response.content and response.content.parts) or ()
    return "".join(part.text for part in parts if part.text and not part.thought)


def _is_unavailable(error: Exception) -> bool:
    """Whether another model might do better. A rejected key or request is a real error."""
    if isinstance(error, (TimeoutError, ConnectionError, httpx.TransportError)):
        return True
    # Gemini errors have `code` and LiteLLM errors have `status_code`.
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    # 404 means that the model was retired, or not pulled into Ollama.
    return isinstance(status, int) and (status in (404, 408, 429) or status >= 500)


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    return text
