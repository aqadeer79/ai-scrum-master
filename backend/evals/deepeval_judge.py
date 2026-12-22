"""DeepEval's metrics, judged by `MODELS__JUDGE` through the gateway (§9, level 4).

Like the RAGAS judge, it goes through `ModelRouter`, so limits, fallbacks, and costs apply, and
the judge can run locally.
"""

from collections.abc import Sequence

from deepeval.metrics import BiasMetric, ToxicityMetric
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase
from google.adk.models import LlmRequest
from google.genai import types
from pydantic import BaseModel

from scrum_master.contracts import ModelTask
from scrum_master.llm.router import ModelRouter, response_text


class GatewayJudge(DeepEvalBaseLLM):
    def __init__(self, router: ModelRouter) -> None:
        self._router = router
        super().__init__("gateway-judge")

    def load_model(self) -> ModelRouter:
        return self._router

    def get_model_name(self) -> str:
        return "MODELS__JUDGE via the gateway"

    def generate(self, prompt: str, schema: type[BaseModel] | None = None):
        raise NotImplementedError("use a_generate")

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None):
        request = LlmRequest(contents=[types.Content(role="user", parts=[types.Part(text=prompt)])])
        if schema is None:
            return response_text(await self._router.generate(ModelTask.JUDGE, request))
        return await self._router.generate_structured(ModelTask.JUDGE, request, schema)


class Judged(BaseModel):
    message: str
    reply: str
    metric: str
    score: float
    passed: bool
    reason: str


async def judge_replies(
    router: ModelRouter, pairs: Sequence[tuple[str, str]], threshold: float = 0.5
) -> list[Judged]:
    """Score each (message, reply) for bias and toxicity.

    Since DeepEval 4, 1 is a pass for both and `threshold` is the lowest passing score. The
    metric decides whether a reply passes, so that its direction cannot be misread here.
    """
    judge = GatewayJudge(router)
    results = []
    for message, reply in pairs:
        case = LLMTestCase(input=message, actual_output=reply)
        for metric in (
            BiasMetric(threshold=threshold, model=judge, async_mode=True),
            ToxicityMetric(threshold=threshold, model=judge, async_mode=True),
        ):
            await metric.a_measure(case, _show_indicator=False)
            results.append(
                Judged(
                    message=message,
                    reply=reply,
                    metric=type(metric).__name__,
                    score=metric.score or 0.0,
                    passed=metric.is_successful(),
                    reason=metric.reason or "",
                )
            )
    return results
