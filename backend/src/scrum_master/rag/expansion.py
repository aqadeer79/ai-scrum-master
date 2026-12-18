"""Other ways to search for a question that finds little as it was asked (§3.8)."""

import logging
from collections.abc import Awaitable, Callable

from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, Field

from scrum_master.contracts import ModelTask
from scrum_master.llm.adapters import structured_model
from scrum_master.llm.providers import ModelError
from scrum_master.llm.router import ModelRouter
from scrum_master.prompts.library import load_prompt

logger = logging.getLogger(__name__)
MAX_REWRITES = 3


class Expansion(BaseModel):
    """`rewrites` help a short question. `likely_answer` helps a vague one, because an invented
    answer looks more like the right passage than the question does (HyDE). It is only used to
    search, and nobody sees it."""

    rewrites: list[str] = Field(default_factory=list)
    likely_answer: str = ""


Expander = Callable[[str], Awaitable[Expansion]]


def create_expander(router: ModelRouter) -> Expander:
    prompt = load_prompt("query_expansion", 1)
    chain = RunnableLambda(lambda question: prompt.render(question=question)) | structured_model(
        router, ModelTask.QUERY_EXPANSION, Expansion
    )

    async def expand(question: str) -> Expansion:
        try:
            found = await chain.ainvoke(question)
        except ModelError:
            logger.warning("No model could rewrite the question, so it is searched as asked")
            return Expansion()
        return Expansion(
            rewrites=[text for text in found.rewrites if text.strip()][:MAX_REWRITES],
            likely_answer=found.likely_answer.strip(),
        )

    return expand
