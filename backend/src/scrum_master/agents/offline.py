"""Simple rules that stand in for the models, so that demos and tests work offline.

They understand plain, labelled sentences such as "DFR-97 is ready for test. MR:
https://example.com/1, build 1.4.2, testing notes: checked login". A model understands more.
"""

import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from itertools import pairwise

from scrum_master.agents.knowledge.sources import FALLBACK
from scrum_master.agents.meeting.extraction import ExtractedMeeting
from scrum_master.agents.retro.checks import GENERIC_WORDS
from scrum_master.agents.routing import RouteDecision, Specialist
from scrum_master.agents.standup.extraction import ExtractedUpdate, StandupExtraction
from scrum_master.contracts import ModelTask, QaResult, TicketStatus
from scrum_master.guardrails.input_rails import offline_topic
from scrum_master.llm.words import tokenize
from scrum_master.rag.expansion import Expansion
from scrum_master.security.untrusted import (
    DOCUMENT_TAG,
    FEEDBACK_TAG,
    MESSAGE_TAG,
    QUESTION_TAG,
    TICKET_TAG,
    find_untrusted,
)

_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
_ARRANGE = re.compile(
    r"\b(?:schedule|arrange|set up|book|organi[sz]e|find a time|plan)\b[^.]{0,40}"
    r"\b(?:meeting|call|sync|session|chat|time)\b|\b(?:let's|can we|need to) meet\b"
    r"|\bfind (?:a )?time\b|\bbook (?:\d+|an?|half an) ?(?:min|minutes|hours?)\b"
    r"|\b(?:can we|could we|let's) (?:have|do|get) an? (?:meeting|call|sync)\b",
    re.IGNORECASE,
)
_AWAY = re.compile(
    r"\b(?:i am|i'm|i will be|i'll be)\b[^.]{0,20}"
    r"\b(?:away|off|out|absent|on (?:leave|holiday|vacation)|sick)\b|\bon (?:leave|vacation)\b",
    re.IGNORECASE,
)
_REPORT = re.compile(
    r"\b(?:velocity|burndown|spillover|workload|(?:sprint|defect) report)\b", re.IGNORECASE
)
# A request, not a question about how to do it: "can we move it to Ready for Test?"
_MOVE = re.compile(
    r"^(?:(?:can|could|would|will) (?:we|you) |please |let's )*(?:move|mark|set)\b"
    r"(?! (?:a|any) (?:ticket|story|bug))",
    re.IGNORECASE,
)
_ROUTES: tuple[tuple[Specialist, re.Pattern[str]], ...] = (
    (Specialist.MEETING, _ARRANGE),
    (Specialist.SMALLTALK, re.compile(r"^(?:what can you do|what do you do|help)\W*$", re.I)),
    # Before questions, so that a question about the sprint's figures gets the figures.
    (Specialist.SPRINT_REPORT, _REPORT),
    (Specialist.STANDUP, _MOVE),
    (
        Specialist.KNOWLEDGE,
        re.compile(
            r"^(?:what|how|who|when|why|which|where|do|does|did|is|are|was|can|may)\b.*\?$"
            r"|^(?:explain|tell me about|remind me)\b",
            re.I | re.S,
        ),
    ),
    (Specialist.STANDUP, _KEY),
    (Specialist.STANDUP, re.compile(rf"{_AWAY.pattern}|\bblock(?:ed|er)\b", re.I)),
    (
        Specialist.RETROSPECTIVE,
        # Feedback about how the team worked, written as feedback.
        re.compile(
            r"\bretro|\b(?:i felt|i feel|we should|we could have|took too long|ran over"
            r"|went (?:well|badly)|did(?:n't| not) go well|(?:was|were) stressful"
            r"|too many meetings)\b",
            re.I,
        ),
    ),
    (Specialist.MEETING, re.compile(r"\b(?:meeting|call|sync)\b", re.I)),
    (
        Specialist.STANDUP,
        re.compile(
            r"\b(?:finish|complet|start|work|fix|merg|deploy|test|progress|review)\w*", re.I
        ),
    ),
)
_STATUSES: tuple[tuple[TicketStatus, str], ...] = (
    (TicketStatus.READY_FOR_TEST, r"\bready (?:for|to) (?:test\w*|qa)\b"),
    (
        TicketStatus.READY_TO_SHOWCASE,
        r"\bready (?:to|for) showcase\b|\bqa passed\b|\bpassed (?:qa|testing)\b|\btests? passed\b",
    ),
    (TicketStatus.READY_TO_RELEASE, r"\bready (?:to|for) release\b"),
    (
        TicketStatus.IN_TEST,
        r"\bin test\b|\b(?:started|am|now|start) testing\b|\btesting (?:it )?(?:now|today)\b",
    ),
    (TicketStatus.DONE, r"\b(?:released|deployed)\b|\b(?:is|to|move\w*) done\b"),
    (TicketStatus.IN_DEVELOPMENT, r"\bin development\b|\b(?:started|starting|picked up|began)\b"),
)
_END = r"(?=\s*(?:[.;\n]|,\s*(?:build|testing notes|notes|mr|impact|dependency|owner)\b|$))"
_FIELDS: dict[str, str] = {
    "merge_request_url": r"(https?://[^\s,;]+)",
    "build_version": r"\bbuild(?: version)?(?: is|:)?\s+(v?\d[\w.-]*\w|\d)",
    "testing_notes": rf"\b(?:testing |test )?notes?(?: are| is|:)?\s+(.+?){_END}",
    "test_environment": r"\b(?:environment|env)(?: is|:)?\s+([\w./:-]*\w)",
    "deployed_version": r"\b(?:deployed|released)(?: version| as)?:?\s+(v?\d[\w.-]*\w)",
    "release_confirmation": rf"\b(?:confirmation|confirmed)(?: that|:)?\s+(.+?){_END}",
    "qa_owner": r"\bqa owner(?: is|:)?\s+(\w+)",
    "blocker_description": rf"\bblocked (?:by|because(?: of)?|on|as|since)?:?\s*(.+?){_END}",
    "blocker_impact": rf"\bimpact(?: is|:)?\s+(.+?){_END}",
    "blocker_dependency": (
        rf"\b(?:dependency(?: is|:)?|depends on|waiting (?:for|on))\s+(.+?){_END}"
    ),
    "blocker_desired_owner": r"\b(?:owner(?: is|:)?|need help from)\s+(\w+)",
    "blocker_resolution": (
        r"\b(?:blocker|unblocked)\b[^.\n]*?"
        rf"((?:is |was )?(?:resolved|solved|fixed|gone|cleared)\b.*?){_END}"
    ),
}
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "fifteen": 15, "thirty": 30, "forty-five": 45}


def route(prompt: str) -> str:
    message = find_untrusted(prompt, MESSAGE_TAG).strip()
    found = (specialist for specialist, pattern in _ROUTES if pattern.search(message))
    return RouteDecision(specialist=next(found, Specialist.SMALLTALK)).model_dump_json()


def extract_standup(prompt: str) -> str:
    message = find_untrusted(prompt, MESSAGE_TAG)
    today = _now(prompt).date()
    return StandupExtraction(
        updates=[_update(key, text) for key, text in _by_ticket(message).items()],
        **_away_days(message, today),
    ).model_dump_json()


def extract_meeting(prompt: str) -> str:
    message, now = find_untrusted(prompt, MESSAGE_TAG), _now(prompt)
    people = [name for name in _listed(prompt, "team members") if _mentions(message, name)]
    groups = [name for name in _listed(prompt, "groups") if _mentions(message, name)]
    about = re.search(
        r"\b(?:about|regarding|for|to discuss) (?!\d)(?:the )?(.+?)(?=[.:;\n]|$)", message
    )
    details = re.search(
        r"\b(?:description:?|discuss(?:ing)?:?|agenda:?|cover)\s+(.+?)(?=[.;\n]|$)|:\s+(.+?)(?=[.;\n]|$)",
        message,
        re.IGNORECASE,
    )
    start, end = _window(message, now)
    description = next(filter(None, details.groups()), None) if details else None
    # An answer to our question comes on a line of its own. One that names no time or length
    # can only be what the meeting will discuss.
    lines = message.strip().splitlines()
    answer = lines[-1].strip() if len(lines) > 1 else ""
    if not description and answer and not _minutes(answer) and _window(answer, now) == (None, None):
        description = answer
    return ExtractedMeeting(
        participants=people,
        group=None if people else next(iter(groups), None),
        duration_minutes=_minutes(message),
        purpose=about[1].strip() if about else None,
        description=description,
        window_start=start,
        window_end=end,
    ).model_dump_json()


def answer_question(prompt: str) -> str:
    """Quote the source that shares the most words with the question, and then the most pairs of
    neighbouring words, such as "ready test"."""
    wanted = tokenize(find_untrusted(prompt, QUESTION_TAG))
    pairs = set(pairwise(wanted))
    parts = re.split(r"^\[([\w.#-]+)\] ", find_untrusted(prompt, DOCUMENT_TAG), flags=re.MULTILINE)
    best, best_score = FALLBACK, (0.5, 0)
    for source_id, source in zip(parts[1::2], parts[2::2], strict=True):
        words = tokenize(source)
        share = len(set(wanted) & set(words)) / len(set(wanted)) if wanted else 0
        score = (share, sum(pair in pairs for pair in pairwise(words)))
        if share > 0.5 and score > best_score:
            text = re.sub(r"\*\*|^- ", "", source.partition("\n")[2], flags=re.MULTILINE).strip()
            best, best_score = f"{text} [{source_id}]", score
    return best


def retro_themes(prompt: str) -> str:
    """Either a topic for one comment, or themes for groups of comments."""
    text = find_untrusted(prompt, FEEDBACK_TAG)
    if "Give the comment a topic" in prompt:
        words = [
            word
            for word in re.findall(r"[a-z][a-z-]{2,}", text.casefold())
            if tokenize(word) and not set(tokenize(word)) <= GENERIC_WORDS
        ]
        return json.dumps({"topic": " ".join(words[:2]) or "other"})
    themes = []
    for group in re.split(r"\n\n(?=Group: )", text):
        topic = re.match(r"Group: (.+)", group)
        items = re.findall(r"^\[(c\d+)\] \((\w+)\) ", group, re.MULTILINE)
        if topic and len(items) >= 2:
            categories = [category for _, category in items]
            themes.append(
                {
                    "title": topic[1].strip().capitalize(),
                    "summary": f"Several comments are about {topic[1].strip()}.",
                    "category": max(set(categories), key=categories.count),
                    "comment_ids": [label for label, _ in items],
                }
            )
    return json.dumps({"themes": themes})


def retro_actions(prompt: str) -> str:
    themes = re.findall(
        r"^\[(t\d+)\] (.+?) \((?:to_improve|idea)\): ",
        find_untrusted(prompt, FEEDBACK_TAG),
        re.MULTILINE,
    )
    return json.dumps(
        {
            "actions": [
                {
                    "theme_id": theme_id,
                    "summary": f"Agree on one change for {title.casefold()}, and check at the "
                    "next retrospective whether it helped.",
                }
                for theme_id, title in themes
            ]
        }
    )


_FACT = re.compile(r"^\[([vcdw]\d+)\] (.+)$", re.MULTILINE)


def explain_metrics(prompt: str) -> str:
    """Repeat up to three facts with their IDs. For velocity, the latest three."""
    facts = _FACT.findall(find_untrusted(prompt, TICKET_TAG))
    chosen = facts[-3:] if facts and facts[0][0].startswith("v") else facts[:3]
    explanation = " ".join(f"{text.rstrip('.')} [{fact_id}]." for fact_id, text in chosen)
    return json.dumps({"reasoning": "", "explanation": explanation})


def write_sprint_report(prompt: str) -> str:
    """Summarise from the sprint's dates and its committed work, and repeat code's risks."""
    facts = dict(_FACT.findall(find_untrusted(prompt, TICKET_TAG)))
    summary = " ".join(
        f"{facts[fact_id].rstrip('.')} [{fact_id}]." for fact_id in ("c1", "c3") if fact_id in facts
    )
    found = prompt.split("Risks that code found:", 1)[-1]
    risks = [line[2:].strip() for line in found.splitlines() if line.startswith("- ")]
    return json.dumps({"reasoning": "", "summary": summary, "risks": risks})


OFFLINE_HANDLERS = {
    ModelTask.TOPIC: offline_topic,
    ModelTask.ROUTING: route,
    ModelTask.STANDUP_EXTRACTION: extract_standup,
    ModelTask.MEETING_EXTRACTION: extract_meeting,
    ModelTask.KNOWLEDGE_ANSWER: answer_question,
    ModelTask.RETRO_THEMES: retro_themes,
    ModelTask.RETRO_SUGGESTIONS: retro_actions,
    ModelTask.QUERY_EXPANSION: lambda _: Expansion().model_dump_json(),
    ModelTask.SPRINT_ANALYSIS: explain_metrics,
    ModelTask.RISK_NARRATIVE: write_sprint_report,
}


def _by_ticket(message: str) -> dict[str, str]:
    """Split the message at each ticket key. Text before the first key belongs to it."""
    keys = list(_KEY.finditer(message))
    parts: dict[str, list[str]] = defaultdict(list)
    for position, match in enumerate(keys):
        start = match.end() if position else 0
        end = keys[position + 1].start() if position + 1 < len(keys) else len(message)
        parts[match[0]].append(message[start:end].strip(" ,;:-"))
    return {key: "\n".join(filter(None, texts)) for key, texts in parts.items()}


def _update(key: str, text: str) -> ExtractedUpdate:
    values = {
        name: match[1].strip().rstrip(".")
        for name, pattern in _FIELDS.items()
        if (match := re.search(pattern, text, re.IGNORECASE)) and match[1].strip()
    }
    if not re.search(r"\bblocked\b", text, re.IGNORECASE) or "blocker_resolution" in values:
        values = {
            name: value
            for name, value in values.items()
            if not name.startswith("blocker_") or name == "blocker_resolution"
        }
    result = None
    if re.search(
        r"\b(?:qa|tests?|testing)\b[^.\n]{0,20}\bpassed\b|\bpassed (?:qa|testing)\b", text, re.I
    ):
        result = QaResult.PASSED
    elif re.search(
        r"\b(?:qa|tests?|testing)\b[^.\n]{0,20}\bfailed\b|\bfailed (?:qa|testing)\b", text, re.I
    ):
        result = QaResult.FAILED
    found = (status for status, pattern in _STATUSES if re.search(pattern, text, re.IGNORECASE))
    return ExtractedUpdate(
        issue_key=key,
        progress=text or key,
        intended_status=next(found, None),
        qa_result=result,
        **values,
    )


def _away_days(message: str, today: date) -> dict[str, date]:
    if not _AWAY.search(message):
        return {}
    day = _day_in(message, today) or today
    span = re.search(r"\bfrom\s+(\w+)\s+(?:to|until|till|through)\s+(\w+)", message, re.I)
    if span and (first := _day_in(span[1], today)) and (last := _day_in(span[2], today)):
        return {"away_from": first, "away_until": last if last >= first else last + timedelta(7)}
    if until := re.search(r"\b(?:until|till|through)\s+(\w+)", message, re.IGNORECASE):
        return {"away_from": today, "away_until": _day_in(until[1], today) or today}
    return {"away_from": day, "away_until": day}


def _now(prompt: str) -> datetime:
    found = re.search(r"\b(?:It is now|Today is) \w+ (\d{4}-\d\d-\d\d)(?: (\d\d:\d\d))?", prompt)
    return datetime.fromisoformat(f"{found[1]}T{found[2] or '00:00'}")


def _listed(prompt: str, what: str) -> list[str]:
    found = re.search(rf"\bThe {what} are: ([^.\n]+)\.", prompt)
    return [name.strip() for name in found[1].split(",")] if found else []


def _mentions(message: str, name: str) -> bool:
    return re.search(rf"\b{re.escape(name)}\b", message, re.IGNORECASE) is not None


def _minutes(message: str) -> int | None:
    if re.search(r"\bhalf an hour\b", message, re.IGNORECASE):
        return 30
    found = re.search(
        r"\b(\d+(?:\.5)?|an?|one|two|fifteen|thirty|forty-five)[\s-]*(min|m\b|hour|hr|h\b)",
        message,
        re.IGNORECASE,
    )
    if not found:
        return None
    amount = _NUMBERS.get(found[1].casefold()) or float(found[1])
    return round(amount * (60 if found[2].casefold().startswith("h") else 1))


def _day_in(message: str, today: date) -> date | None:
    text = message.casefold()
    if written := re.search(r"\b\d{4}-\d\d-\d\d\b", text):
        return date.fromisoformat(written[0])
    if "tomorrow" in text:
        return today + timedelta(days=1)
    if re.search(r"\b(?:today|this (?:morning|afternoon))\b", text):
        return today
    for number, name in enumerate(_DAYS):
        if re.search(rf"\b{name}\b", text):
            return today + timedelta(days=(number - today.weekday()) % 7 or 7)
    return None


def _window(message: str, now: datetime) -> tuple[datetime | None, datetime | None]:
    text = message.casefold()
    if found := re.search(r"\bnext (\d+) days?\b", text):
        return now, now + timedelta(days=int(found[1]))
    if "this week" in text:
        return now, datetime.combine(now.date() + timedelta(days=4 - now.weekday()), time(23, 59))
    if "next week" in text:
        monday = now.date() + timedelta(days=7 - now.weekday())
        return (
            datetime.combine(monday, time()),
            datetime.combine(monday + timedelta(days=4), time(23, 59)),
        )
    day = _day_in(message, now.date())
    if day is None:
        return None, None
    start, end = time(), time(23, 59)
    if "morning" in text:
        end = time(12)
    elif "afternoon" in text:
        start = time(12)
    return datetime.combine(day, start), datetime.combine(day, end)
