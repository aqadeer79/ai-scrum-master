"""Score a sample of knowledge answers for faithfulness, after they are posted (§9, R31).

Code picks the sample, from a hash of the question's ID, so that a rerun picks the same answers.
The judge only says which claims the sources support; code computes the score from that. With no
judge model available, counting words stands in, and the score says so in its model name.
"""

import asyncio
import contextvars
import hashlib
import logging
import re

from pydantic import BaseModel

from scrum_master.config.settings import Settings
from scrum_master.contracts import AnswerScore, ModelTask, SampledAnswer
from scrum_master.llm.adapters import to_request
from scrum_master.llm.budget import start_run
from scrum_master.llm.providers import ModelError
from scrum_master.llm.router import ModelRouter
from scrum_master.llm.words import tokenize
from scrum_master.prompts.library import load_prompt

logger = logging.getLogger(__name__)

WORD_COUNT = "word-overlap"
# A claim counts as supported by word overlap if this share of its words is in the sources.
OVERLAP = 0.6
MAX_UNSUPPORTED = 5
_CITATION = re.compile(r"\s*\[[a-z0-9][\w.#-]*\]", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


class Claim(BaseModel):
    claim: str
    supported: bool


class Verdict(BaseModel):
    claims: list[Claim]


def is_sampled(question_id: str, rate: float) -> bool:
    digest = hashlib.sha256(question_id.encode()).digest()
    return int.from_bytes(digest[:4]) / 2**32 < rate


def without_citations(text: str) -> str:
    """A judge counts each "[source]" marker as a claim that the sources do not state (§12)."""
    return _CITATION.sub("", text).strip()


def by_word_overlap(sources: str, answer: str) -> Verdict:
    known = set(tokenize(sources))
    claims = []
    for sentence in filter(None, (part.strip() for part in _SENTENCE.split(answer))):
        words = set(tokenize(sentence))
        if words:
            claims.append(
                Claim(claim=sentence, supported=len(words & known) / len(words) >= OVERLAP)
            )
    return Verdict(claims=claims)


def score(sample: SampledAnswer, verdict: Verdict, model: str) -> AnswerScore | None:
    """None if the judge found no claims to check."""
    if not verdict.claims:
        return None
    supported = sum(claim.supported for claim in verdict.claims)
    return AnswerScore(
        question_id=sample.question_id,
        team_id=sample.team_id,
        score=round(supported / len(verdict.claims), 4),
        claims=len(verdict.claims),
        unsupported=tuple(c.claim for c in verdict.claims if not c.supported)[:MAX_UNSUPPORTED],
        model=model,
    )


async def judge(router: ModelRouter, sample: SampledAnswer) -> AnswerScore | None:
    answer = without_citations(sample.answer)
    prompt = load_prompt("faithfulness", 1).render(sources=sample.sources, answer=answer)
    try:
        verdict = await router.generate_structured(ModelTask.JUDGE, to_request(prompt), Verdict)
    except ModelError as error:
        logger.info("No judge model, so counting words instead: %s", type(error).__name__)
        return score(sample, by_word_overlap(sample.sources, answer), WORD_COUNT)
    return score(sample, verdict, router.models_for(ModelTask.JUDGE)[0])


class AnswerSampler:
    """Judges a sample of answers in the background, so that nobody waits for it."""

    def __init__(self, router: ModelRouter, scores, settings: Settings) -> None:
        self._router = router
        self._scores = scores
        self._settings = settings
        self._judging: set[asyncio.Task] = set()

    def submit(self, sample: SampledAnswer) -> bool:
        """Judge it if it is in the sample. True if it is."""
        if not is_sampled(sample.question_id, self._settings.quality.sample_rate):
            return False
        # A context of its own: the judge is a run of its own, not part of the answer's.
        task = asyncio.create_task(self._judge(sample), context=contextvars.Context())
        self._judging.add(task)
        task.add_done_callback(self._judging.discard)
        return True

    async def drain(self) -> None:
        """Wait for every judgement under way. For tests and shutdown."""
        while self._judging:
            await asyncio.gather(*self._judging, return_exceptions=True)

    async def _judge(self, sample: SampledAnswer) -> None:
        budgets = self._settings.budgets
        run_id = f"judge-{sample.question_id}"
        try:
            with start_run(budgets, run_id, sample.team_id, "judge_faithfulness"):
                found = await judge(self._router, sample)
            if found is not None:
                await self._scores.save(found)
        except Exception as error:  # A sample that cannot be judged is skipped, not retried.
            logger.warning("Could not judge an answer's faithfulness: %s", type(error).__name__)
