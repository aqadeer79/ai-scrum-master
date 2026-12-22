"""The router as an ADK model, for agents, and as a LangChain runnable, for chains."""

from collections.abc import AsyncGenerator, Sequence

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types
from langchain_core.messages import BaseMessage
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel

from scrum_master.contracts import ModelTask
from scrum_master.llm.budget import current_run
from scrum_master.llm.router import ModelRouter, Schema


class RoutedLlm(BaseLlm):
    """Give this to an `LlmAgent` as its model."""

    router: ModelRouter
    task: ModelTask
    model: str = "routed"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        # Never streamed, because output rails need the whole answer.
        schema = llm_request.config.response_schema
        if (
            isinstance(schema, type)
            and issubclass(schema, BaseModel)
            and not llm_request.tools_dict
        ):
            run = current_run()
            read, wrote = run.input_tokens, run.output_tokens
            answer = await self.router.generate_structured(self.task, llm_request, schema)
            part = types.Part(text=answer.model_dump_json())
            # Every attempt counts, including those that did not match the schema.
            read, wrote = run.input_tokens - read, run.output_tokens - wrote
            yield LlmResponse(
                content=types.Content(role="model", parts=[part]),
                usage_metadata=types.GenerateContentResponseUsageMetadata(
                    prompt_token_count=read,
                    candidates_token_count=wrote,
                    total_token_count=read + wrote,
                ),
            )
            return
        yield await self.router.generate(self.task, llm_request)


def structured_model(
    router: ModelRouter, task: ModelTask, schema: type[Schema]
) -> Runnable[Sequence[BaseMessage], Schema]:
    """The last step of a chain: messages in, a validated `schema` out."""

    async def run(messages: Sequence[BaseMessage]) -> BaseModel:
        return await router.generate_structured(task, to_request(messages), schema)

    return RunnableLambda(run)


def to_request(messages: Sequence[BaseMessage]) -> LlmRequest:
    system = "\n\n".join(str(message.content) for message in messages if message.type == "system")
    return LlmRequest(
        contents=[
            types.Content(
                role="model" if message.type == "ai" else "user",
                parts=[types.Part(text=str(message.content))],
            )
            for message in messages
            if message.type != "system"
        ],
        config=types.GenerateContentConfig(system_instruction=system or None),
    )
