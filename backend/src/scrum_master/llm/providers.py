"""Where models run: the Gemini API, Ollama, or fixed rules when neither is available."""

from collections.abc import Callable, Mapping
from typing import Any, Protocol

import litellm
from google.adk.models import BaseLlm, Gemini, LlmRequest, LlmResponse
from google.adk.models.lite_llm import LiteLlm
from google.genai import Client, types
from pydantic import BaseModel

from scrum_master.config.settings import Settings
from scrum_master.contracts import ModelTask

litellm.suppress_debug_info = True  # It prints help text to the console on every error.

OFFLINE_MODEL = "offline-rules"

# Answers a task without a model, from the whole prompt: the system text, then the last message.
OfflineHandler = Callable[[str], str]


class ModelError(Exception):
    """No model could answer."""


class Provider(Protocol):
    model: str

    async def generate(self, task: ModelTask, request: LlmRequest) -> LlmResponse: ...


class AdkProvider:
    """Any model that ADK supports."""

    def __init__(self, model: str, llm: BaseLlm) -> None:
        self.model = model
        self._llm = llm

    async def generate(self, task: ModelTask, request: LlmRequest) -> LlmResponse:
        # ADK models edit the request, and a fallback needs the original.
        copy = LlmRequest(
            model=self._llm.model,
            contents=[content.model_copy(deep=True) for content in request.contents],
            config=request.config.model_copy(deep=True),
            tools_dict=request.tools_dict,
        )
        schema = copy.config.response_schema
        if isinstance(self._llm, LiteLlm) and isinstance(schema, type):
            copy.config.response_schema = _with_optional_fields(schema)
        final = None
        async for response in self._llm.generate_content_async(copy):
            final = response
        if final is None:
            raise ModelError(f"{self.model} returned nothing")
        return final


def _with_optional_fields(schema: type[BaseModel]) -> dict[str, Any]:
    """Keep optional fields optional. Given a class, ADK would mark every field as required, and
    a small model then invents values or never stops writing."""
    return {
        "type": "json_schema",
        "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
    }


class OfflineProvider:
    """Deterministic answers for demos and tests without credentials or local models."""

    model = OFFLINE_MODEL

    def __init__(self, handlers: Mapping[ModelTask, OfflineHandler]) -> None:
        self._handlers = handlers

    def supports(self, task: ModelTask) -> bool:
        return task in self._handlers

    async def generate(self, task: ModelTask, request: LlmRequest) -> LlmResponse:
        last = request.contents[-1] if request.contents else types.Content()
        text = "".join(part.text or "" for part in last.parts or ())
        prompt = "\n\n".join(filter(None, [request.config.system_instruction, text]))
        reply = self._handlers[task](prompt)
        answer = types.Content(role="model", parts=[types.Part(text=reply)])
        # The rules use no tokens. Saying so keeps ADK's metrics from warning about each call.
        used = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=0, candidates_token_count=0
        )
        return LlmResponse(content=answer, usage_metadata=used)


def runs_in_ollama(model: str) -> bool:
    """`gemini-*` models use the Gemini API, and every other model runs in Ollama."""
    return not model.startswith("gemini-")


def create_provider(model: str, settings: Settings) -> Provider | None:
    """None if the model needs a credential that is not set."""
    if runs_in_ollama(model):
        # Without hidden reasoning a laptop answers in seconds, which these small tasks need.
        return AdkProvider(
            model,
            LiteLlm(
                model=f"ollama_chat/{model}", api_base=settings.ollama_url, reasoning_effort="none"
            ),
        )
    if settings.gemini_api_key is None:
        return None
    # Explicit, so that Google Cloud variables in the shell cannot redirect calls to Vertex AI.
    client = Client(vertexai=False, api_key=settings.gemini_api_key.get_secret_value())
    return AdkProvider(model, Gemini(model=model, client=client))
