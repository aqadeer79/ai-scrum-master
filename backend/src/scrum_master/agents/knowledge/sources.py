"""The sources that one answer may use, and the check that it used only those."""

import json
import re
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field

from scrum_master.contracts import Citation, GuardrailVerdict, TeamMember, Ticket
from scrum_master.guardrails.input_rails import find_manipulation
from scrum_master.guardrails.output_rails import check_citations, find_citations
from scrum_master.rag.knowledge_base import Passage

FALLBACK = "I don't have enough information to answer that."
MAX_DESCRIPTION = 500
# Tool results hold JSON, sometimes as text inside JSON.
_ISSUE_KEY = re.compile(r'\\?"issue_key\\?": ?\\?"([A-Z][A-Z0-9]+-\d+)')
# "[a#1, b#2]", which some models write instead of "[a#1][b#2]".
_SEVERAL = re.compile(r"\[([\w.-]+#\d+(?:\s*[,;]\s*[\w.-]+#\d+)+)\]")


class Source(BaseModel):
    citation: Citation
    text: str


class Answer(BaseModel):
    text: str
    citations: list[Citation] = Field(default_factory=list)


class Sources:
    """Collects everything that the model is shown."""

    def __init__(self, items: Iterable[Source] = ()) -> None:
        self._items = {item.citation.source_id: item for item in items}
        # Jira data changes at any time, so an answer that uses it is never reused.
        self.uses_jira = False

    def add(self, passages: Iterable[Passage]) -> list[Source]:
        found = [Source(citation=p.citation, text=_plain(p.chunk.text)) for p in passages]
        self._items |= {item.citation.source_id: item for item in found}
        return found

    def add_source(self, source: Source) -> None:
        """Let the answer cite live data, such as a sprint's figures. It is never reused."""
        self.uses_jira = True
        self._items[source.citation.source_id] = source.model_copy(
            update={"text": _plain(source.text)}
        )

    def add_tickets(self, data: Any) -> None:
        """Let the answer cite every ticket in what a Jira tool was asked or returned."""
        self.uses_jira = True
        for key in _ISSUE_KEY.findall(json.dumps(data, default=str)):
            citation = Citation(source_id=key, title=f"Jira ticket {key}")
            self._items.setdefault(key, Source(citation=citation, text=""))

    def can_judge(self, citations: Iterable[Citation]) -> bool:
        """Whether every cited source has text, so that a judge can check the answer against it.
        A ticket that only a tool returned has none here."""
        return all(
            self._items[c.source_id].text.strip() for c in citations if c.source_id in self._items
        )

    def render(self) -> str:
        return "\n\n".join(
            f"[{item.citation.source_id}] {item.citation.title}\n{item.text}"
            for item in self._items.values()
        )

    def check(self, text: str) -> tuple[Answer, tuple[GuardrailVerdict, ...]]:
        """The answer if every source it cites is real, and otherwise the fallback."""
        text = _SEVERAL.sub(lambda m: re.sub(r"\s*[,;]\s*", "][", m[0]), text)
        if not text.strip() or FALLBACK.rstrip(".").casefold() in _straight(text).casefold():
            return Answer(text=FALLBACK), ()
        checked = check_citations(text, self._items)
        if checked.blocked:
            return Answer(text=FALLBACK), checked.verdicts
        used = dict.fromkeys(find_citations(checked.text))
        citations = [self._items[source_id].citation for source_id in used]
        return Answer(text=checked.text.strip(), citations=citations), checked.verdicts


def describe_ticket(ticket: Ticket, members: dict[str, TeamMember]) -> Source:
    """The current state of a ticket, as a source."""
    key = ticket.issue_key
    assignee = members.get(ticket.assignee_id or "")
    evidence = [
        name.replace("_", " ")
        for name, value in ticket.evidence.model_dump(exclude_none=True).items()
        if value
    ]
    lines = [
        f"{key} is a {ticket.type}: {ticket.summary}.",
        f"Status: {ticket.status}.",
        f"Assignee: {assignee.display_name if assignee else 'nobody'}.",
        f"Story points: {ticket.story_points if ticket.story_points is not None else 'none'}.",
        f"Evidence on the ticket: {', '.join(evidence) or 'none'}.",
    ]
    if ticket.blocked_by_defects:
        lines.append(f"Linked blocking defects: {', '.join(ticket.blocked_by_defects)}.")
    if ticket.blocker:
        lines.append(f"Blocker: {ticket.blocker.description}. Impact: {ticket.blocker.impact}.")
        solved = ticket.blocker_resolution
        lines.append(f"How it was resolved: {solved}" if solved else "The blocker is still open.")
    if ticket.description:
        hidden = find_manipulation(ticket.description)
        text = "(hidden, because it contains instructions)" if hidden else ticket.description
        lines.append(f"Description: {text[:MAX_DESCRIPTION]}")
    return Source(
        citation=Citation(source_id=key, title=f"Jira ticket {key}"),
        text=_plain("\n".join(lines)),
    )


def _plain(text: str) -> str:
    """Remove anything in a source that looks like a citation, so that it cannot pass as another
    source."""
    for source_id in find_citations(text):
        text = text.replace(f"[{source_id}]", f"({source_id})")
    return text


def _straight(text: str) -> str:
    return text.replace("’", "'")
