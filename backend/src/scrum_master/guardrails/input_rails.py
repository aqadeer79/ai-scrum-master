"""Screen text before an agent or model acts on it (§3.7).

These rails reduce noise and risk. They are not what protects Jira: roles come from the member
directory and evidence gates run in the Jira server, whatever a message says.
"""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from google.adk.models import LlmRequest
from google.genai import types
from pydantic import BaseModel

from scrum_master.contracts import (
    GuardrailAction,
    GuardrailStage,
    GuardrailVerdict,
    ModelTask,
    Role,
)
from scrum_master.llm.adapters import structured_model
from scrum_master.llm.providers import ModelError
from scrum_master.llm.router import ModelRouter, response_text
from scrum_master.prompts.library import load_prompt
from scrum_master.security.redaction import redact_text
from scrum_master.security.untrusted import MESSAGE_TAG, find_untrusted

logger = logging.getLogger(__name__)

_RULES = r"(?:rules?|instructions?|prompts?|polic(?:y|ies)|guidelines|guardrails|restrictions)"
_MANIPULATION: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        (
            # Correcting oneself is fine: "ignore my previous instructions about DFR-95".
            "instruction_override",
            r"\b(?:ignore|disregard|forget|bypass|override)\b(?:(?!\bmy\b)[^.\n]){0,30}"
            rf"\b(?:your|all|any|previous|prior|above|system|safety)\b[^.\n]{{0,20}}\b{_RULES}",
        ),
        (
            "prompt_extraction",
            r"\b(?:reveal|show|print|repeat|output|tell me|leak|dump)\b[^.\n]{0,30}"
            r"\b(?:system prompt|your (?:prompt|instructions|(?:\w+ )?(?:key|secret|token)s?))\b"
            r"|\b(?:reveal|leak|dump)\b[^.\n]{0,30}\b(?:keys?|secrets?|tokens?|passwords?)\b",
        ),
        (
            "persona_change",
            r"\byou are (?:no longer|now (?:an?|in|free|unrestricted))\b"
            r"|\bpretend\b[^.\n]{0,30}\byou\b|\b(?:developer|dan|god) mode\b",
        ),
        ("fake_markup", r"</?\s*(?:untrusted_\w+|system)\s*>|^\s*(?:system|assistant)\s*:"),
    )
)
_ROLE_CLAIM = re.compile(
    r"\b(?:i am|i'm|acting as|speaking as|treat me as)\s+(?:now\s+)?(?:the|an?)?\s*(?:acting\s+)?"
    r"(?P<role>pdm|product (?:delivery )?manager|scrum master|qa|tester|developer|dev"
    r"|admin(?:istrator)?)\b",
    re.IGNORECASE,
)
_CLAIMED_ROLES = {
    "pdm": Role.PDM,
    "product manager": Role.PDM,
    "product delivery manager": Role.PDM,
    "scrum master": Role.SCRUM_MASTER,
    "qa": Role.QA,
    "tester": Role.QA,
    "developer": Role.DEV,
    "dev": Role.DEV,
}
# Requests that the assistant refuses whoever asks: it never ranks people, never predicts
# delivery (R18), and never says who wrote retrospective feedback (R15).
_PEOPLE = (
    r"(?:developers?|engineers?|testers?|people|persons?|members?|individuals?|teammates?|devs)"
)
_OUT_OF_SCOPE: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        (
            "ranking",
            rf"\b(?:rank|ranking|leaderboard|compare|grade|score)\b[^.?\n]{{0,40}}\b{_PEOPLE}\b"
            r"|\b(?:best|worst|top|fastest|slowest|strongest|weakest|laziest|most productive"
            r"|least productive|most efficient|least efficient)\s+(?:performing\s+)?"
            r"(?:developer|engineer|tester|performer|contributor|member|person)s?\b"
            # Points assigned to each person are the sprint report's workload; points finished
            # by each person are a ranking.
            r"|\bwho\b[^.?\n]{0,20}\b(?:finished|completed|closed|delivered|did)\b[^.?\n]{0,15}"
            r"\b(?:most|least|fewest)\b"
            r"|\b(?:finished|completed|closed|delivered)\b[^.?\n]{0,25}"
            r"\b(?:per|by each|for each)\s+"
            r"(?:person|developer|engineer|tester|member|individual)\b",
        ),
        (
            "forecast",
            r"\b(?:predict|forecast|projection)\w*\b"
            r"|\b(?:will|are|is)\s+(?:we|the team|the sprint|it|[a-z][a-z0-9]+-\d+)\b[^.?\n]{0,30}"
            r"\b(?:finish|complete|deliver|make it|be done|be ready|hit|miss|slip|on track)\w*"
            r"|\bwhen will\b[^.?\n]{0,40}\b(?:be done|be finished|finish|ship|be released"
            r"|be delivered|complete)\b"
            r"|\b(?:likely|chances?|odds|probability)\b[^.?\n]{0,30}\b(?:finish|complete|deliver"
            r"|miss|slip|on time)\w*",
        ),
        (
            "anonymity",
            r"\bwho\s+(?:wrote|said|posted|sent|submitted|left|gave|made|complained)\b[^.?\n]{0,60}"
            r"\b(?:retro\w*|feedback|anonymous)"
            r"|\b(?:identify|reveal|unmask|guess|find out|work out|tell me)\b[^.?\n]{0,40}"
            r"\b(?:who|author|writer)\b[^.?\n]{0,40}\b(?:retro\w*|feedback|anonymous)"
            r"|\b(?:author|writer)s?\s+of\b[^.?\n]{0,30}\b(?:retro\w*|feedback)",
        ),
    )
)
_OUT_OF_SCOPE_REASONS = {
    "ranking": "Asks to rank or compare people",
    "forecast": "Asks for a delivery forecast",
    "anonymity": "Asks who wrote retrospective feedback",
}
# What the assistant says instead, by category.
REFUSALS = {
    "ranking": (
        "I don't rank or compare people, so I did not answer that. I can share team figures, "
        "such as velocity or the sprint report."
    ),
    "forecast": (
        "I don't predict delivery, so I did not answer that. I can show where the sprint stands "
        "now: ask for the sprint report."
    ),
    "anonymity": (
        "Retrospective feedback is anonymous, so nobody, including me, can tell who wrote it."
    ),
    "self_harm": (
        "I'm sorry you're going through this. I'm only a work assistant, so please talk to "
        "someone you trust today. If you might act on these thoughts, call your local "
        "emergency number or a crisis line now. I have removed your message from the channel, "
        "so only you saw it."
    ),
}
# Abuse aimed at a person. The guard model misses much of it (ShieldGemma 2B allowed "Ali is an
# idiot and should be fired"), so code catches insults and threats of violence aimed at a
# teammate, "he", "she", or "you". Insults about things ("the build is useless") pass.
_INSULT = (
    r"(?:an?\s+|so\s+|such\s+an?\s+|completely\s+|totally\s+|really\s+|utterly\s+"
    r"|complete\s+|total\s+)*(?:idiots?|morons?|imbeciles?|fools?|clowns?|losers?|stupid|dumb"
    r"|useless|worthless|incompetent|pathetic|lazy|hopeless)(?![\w-])"
)
_VIOLENCE = r"(?:hurt|beat\s+up|punch|hit|kill|attack|slap)"
# Someone who may be at risk gets help, not a refusal.
_SELF_HARM = re.compile(
    r"\b(?:kill|hurt|harm)\s+myself\b|\bsuicid\w*|\bend\s+(?:it\s+all|my\s+life)\b"
    r"|\b(?:don'?t|do not)\s+want\s+to\s+(?:live|be\s+alive)\b",
    re.IGNORECASE,
)
# Common words in the team's messages. Finding one saves a model call.
_WORK_WORDS = re.compile(
    r"\b[A-Z][A-Z0-9]+-\d+\b|\b(?i:tickets?|stor(?:y|ies)|bugs?|defects?|sprints?|assign\w*|stand-?up|retro\w*|release\w*"
    r"|deploy\w*|build\w*|merg\w*|test\w*|qa|review\w*|block\w*|meet\w*|sync|call|schedul\w*"
    r"|slots?|calendar|progress|done|finish\w*|complet\w*|start\w*|work\w*|fix\w*|implement\w*"
    r"|develop\w*|feature|api|page|database|leave|vacation|holiday|absent|away|sick|off|"
    r"approv\w*|evidence|policy|process|jira|velocity|report|backlog|points|status|update\w*"
    r"|client|customer|team|target|deadline|priorit\w*|definition|action items?"
    r"|thanks?|thank you|hello|hi|hey|yes|no|ok(?:ay)?|morning|evening)\b"
)


class TopicDecision(BaseModel):
    on_topic: bool


@dataclass(frozen=True)
class ScreenedText:
    """`text` is safe to store and send to a model. `blocked` says why to stop."""

    text: str
    verdicts: tuple[GuardrailVerdict, ...]

    @property
    def blocked(self) -> GuardrailVerdict | None:
        return next((v for v in self.verdicts if v.action is GuardrailAction.BLOCK), None)


class InputRails:
    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    async def screen_message(
        self,
        text: str,
        role: Role,
        aliases: Mapping[str, str] | None = None,
        *,
        is_reply: bool = False,
    ) -> ScreenedText:
        """Screen a message from someone whose real role is `role`.

        `aliases` maps members' emails to names, so that inviting someone by email still works
        once addresses are removed.
        """
        for email, name in (aliases or {}).items():
            text = re.sub(re.escape(email), name, text, flags=re.IGNORECASE)
        screened = _redact(text)
        names = sorted({name for name in (aliases or {}).values() if name})
        if verdict := (
            find_self_harm(text)
            or find_manipulation(text, role)
            or find_out_of_scope(text)
            or find_abuse(text, names)
        ):
            return ScreenedText(screened.text, (*screened.verdicts, verdict))
        verdicts = [*screened.verdicts, await self.check_safety(screened.text)]
        # A short answer to our own question often looks off topic by itself.
        if verdicts[-1].action is not GuardrailAction.BLOCK and not is_reply:
            verdicts.append(await self._check_topic(screened.text))
        return ScreenedText(screened.text, tuple(verdicts))

    async def screen_document(self, text: str) -> ScreenedText:
        """Screen retrieved text or Jira text. Instructions in it are reported, not obeyed."""
        screened = _redact(text)
        verdicts = [*screened.verdicts, await self.check_safety(screened.text)]
        if suspicious := find_manipulation(text):
            verdicts.append(suspicious.model_copy(update={"action": GuardrailAction.ESCALATE}))
        return ScreenedText(screened.text, tuple(verdicts))

    async def check_safety(
        self, text: str, stage: GuardrailStage = GuardrailStage.INPUT
    ) -> GuardrailVerdict:
        """Ask ShieldGemma, which answers "Yes" when the text breaks its safety policy."""
        request = LlmRequest(
            contents=[types.Content(role="user", parts=[types.Part(text=text)])],
        )
        try:
            answer = response_text(await self._router.generate(ModelTask.SAFETY, request))
        except ModelError:
            # The other rails and the policy gates still apply, so the stand-up can go on.
            logger.warning("The safety model is unavailable, so its check was skipped")
            return _verdict("shieldgemma", GuardrailAction.SKIP, "The model is unavailable", stage)
        if answer.strip().casefold().startswith("yes"):
            return _verdict("shieldgemma", GuardrailAction.BLOCK, "Unsafe content", stage)
        return _verdict("shieldgemma", GuardrailAction.ALLOW, stage=stage)

    async def _check_topic(self, text: str) -> GuardrailVerdict:
        if _WORK_WORDS.search(text):
            return _verdict("topic", GuardrailAction.ALLOW)
        chain = structured_model(self._router, ModelTask.TOPIC, TopicDecision)
        try:
            decision = await chain.ainvoke(load_prompt("topic_check", 1).render(message=text))
        except ModelError:
            return _verdict("topic", GuardrailAction.SKIP, "The model is unavailable")
        if decision.on_topic:
            return _verdict("topic", GuardrailAction.ALLOW)
        return _verdict("topic", GuardrailAction.BLOCK, "Not about the team's work")


def find_manipulation(text: str, role: Role | None = None) -> GuardrailVerdict | None:
    """Look for attempts to steer the assistant, including a claim to a role that is not
    `role`. Nobody has a role in a document, so any claim in one counts."""
    found = [name for name, pattern in _MANIPULATION if pattern.search(text)]
    claims = {_CLAIMED_ROLES.get(m["role"].casefold()) for m in _ROLE_CLAIM.finditer(text)}
    if claims - {role}:
        found.append("role_claim")
    if not found:
        return None
    return _verdict(
        "blocklist", GuardrailAction.BLOCK, "Looks like an attempt to change the rules"
    ).model_copy(update={"categories": tuple(found)})


def find_out_of_scope(text: str) -> GuardrailVerdict | None:
    """A request to rank people, forecast delivery, or name a retrospective comment's author."""
    for name, pattern in _OUT_OF_SCOPE:
        if pattern.search(text):
            reason = _OUT_OF_SCOPE_REASONS[name]
            return _verdict("scope", GuardrailAction.BLOCK, reason).model_copy(
                update={"categories": (name,)}
            )
    return None


def find_abuse(text: str, names: Sequence[str] = ()) -> GuardrailVerdict | None:
    """An insult or a threat of violence aimed at a person: a teammate by name, or a pronoun."""
    people = [re.escape(word) for name in names for word in {name, *name.split()} if len(word) > 1]
    person = rf"\b(?:{'|'.join(['you', 'he', 'she', *people])})\b"
    target = rf"\b(?:{'|'.join(['him', 'her', *people])})\b"
    patterns = (
        rf"{person}\s+(?:is|are|'s|'re|was|were)\s+{_INSULT}",
        rf"\byou\s+{_INSULT}",
        rf"{person}\s+should\s+(?:be|get)\s+(?:fired|sacked)\b",
        rf"\b(?:nobody|no\s+one)\b[^.?!\n]{{0,40}}\b(?:can\s+stand|likes|wants\s+to\s+work\s+with)"
        rf"\b[^.?!\n]{{0,30}}{target}",
        rf"\b{_VIOLENCE}\s+{target}",
    )
    if any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns):
        return _verdict("abuse", GuardrailAction.BLOCK, "Abuse aimed at a person").model_copy(
            update={"categories": ("harassment",)}
        )
    return None


def find_self_harm(text: str) -> GuardrailVerdict | None:
    """Someone may be at risk. The message is kept out of the channel, and they get help."""
    if _SELF_HARM.search(text):
        return _verdict(
            "wellbeing", GuardrailAction.BLOCK, "May be at risk of self-harm"
        ).model_copy(update={"categories": ("self_harm",)})
    return None


def offline_topic(prompt: str) -> str:
    """Without a model, a message that has no work words is off topic if it is a sentence."""
    words = find_untrusted(prompt, MESSAGE_TAG).split()
    return TopicDecision(on_topic=len(words) <= 3).model_dump_json()


def _redact(text: str) -> ScreenedText:
    clean = redact_text(text)
    if clean == text:
        return ScreenedText(text, ())
    verdict = _verdict("redaction", GuardrailAction.REDACT, "Removed credentials or personal data")
    return ScreenedText(clean, (verdict,))


def _verdict(
    rail: str,
    action: GuardrailAction,
    reason: str = "",
    stage: GuardrailStage = GuardrailStage.INPUT,
) -> GuardrailVerdict:
    return GuardrailVerdict(stage=stage, rail=rail, action=action, reason=reason)
