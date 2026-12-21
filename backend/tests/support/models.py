"""Scripted models for tests."""

from collections.abc import Sequence

from google.adk.models import LlmRequest, LlmResponse
from google.genai import types

from scrum_master.config.settings import SchedulerSettings, Settings
from scrum_master.contracts import ModelTask


class ScriptedProvider:
    """Gives the next answer each time, raising it if it is an exception. The last one repeats."""

    def __init__(self, model: str, *answers: str | Exception, tokens: int = 10) -> None:
        self.model = model
        self.requests: list[LlmRequest] = []
        self.tasks: list[ModelTask] = []
        self._answers = list(answers)
        self._tokens = tokens

    async def generate(self, task: ModelTask, request: LlmRequest) -> LlmResponse:
        self.tasks.append(task)
        self.requests.append(request.model_copy(update={"contents": list(request.contents)}))
        answer = self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]
        if isinstance(answer, Exception):
            raise answer
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=answer)]),
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=self._tokens, candidates_token_count=self._tokens
            ),
        )


def offline_settings(**values) -> Settings:
    """Settings that ignore the developer's own `.env` file. The scheduler stays off unless a
    test turns it on, so that starting the API never opens a stand-up by itself."""
    values.setdefault("scheduler", SchedulerSettings(enabled=False))
    return Settings(_env_file=None, **values)


def ask(text: str) -> LlmRequest:
    return LlmRequest(contents=[types.Content(role="user", parts=[types.Part(text=text)])])


def scripted(settings: Settings, **answers: str | Exception | Sequence) -> dict:
    """Providers by tier name: scripted(settings, fast="hello", local=TimeoutError())."""
    providers = {}
    for tier, answer in answers.items():
        model = getattr(settings.models, tier)
        script = answer if isinstance(answer, (list, tuple)) else [answer]
        providers[model] = ScriptedProvider(model, *script)
    return providers
