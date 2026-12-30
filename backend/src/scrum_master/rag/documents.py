"""What goes into the knowledge base, and where it comes from (KTD4).

A source is indexed only if it says what it is and who may read it. The types it may name are
listed in `DocType`, so raw retrospective feedback has no way in.
"""

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Any, Protocol

import yaml
from pydantic import Field, StringConstraints, ValidationError

from scrum_master.contracts import Contract, DocType, IssueKey, NonEmptyStr, RejectedSource, Role
from scrum_master.guardrails.input_rails import find_manipulation
from scrum_master.security.redaction import redact_text

EVERYONE = tuple(Role)
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
_TITLE = re.compile(r"\A\s*# (.+)\n")


class SourceError(Exception):
    """A source cannot be read, or a document may not be indexed."""


class PastBlocker(Contract):
    """A blocker that the team solved (R26)."""

    issue_key: IssueKey
    description: NonEmptyStr
    impact: NonEmptyStr
    dependency: NonEmptyStr
    resolution: NonEmptyStr

    def describe(self) -> str:
        return (
            f"{_sentence(self.description)} Impact: {_sentence(self.impact)} "
            f"Dependency: {_sentence(self.dependency)}\n\n"
            f"How it was resolved: {_sentence(self.resolution)}\n"
        )


class SourceDocument(Contract):
    document_id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$")]
    doc_type: DocType
    title: NonEmptyStr
    text: NonEmptyStr  # Markdown, without the title.
    # Who may read it. Required, so that nothing is shared by accident.
    audience: Annotated[tuple[Role, ...], Field(min_length=1)]
    sprint_id: NonEmptyStr | None = None
    sprint: NonEmptyStr | None = None  # Its name, such as "Sprint 14".
    # The day it describes: a stand-up's day, or the end of a sprint. Finds "the last stand-up".
    as_of: date | None = None
    blocker: PastBlocker | None = None

    @property
    def source_hash(self) -> str:
        """Changes with the text and also with the audience."""
        return sha256(self.model_dump_json().encode()).hexdigest()


@dataclass
class Loaded:
    documents: list[SourceDocument] = field(default_factory=list)
    rejected: list[RejectedSource] = field(default_factory=list)


class KnowledgeSource(Protocol):
    name: str

    async def load(self) -> Loaded:
        """Everything this source has now. Raises `SourceError` if it cannot tell."""
        ...


class FolderSource:
    """Markdown files that start with a block of metadata. See `docs/team`.

    `about_sprints` picks the documents that name a sprint, or those that do not.
    """

    def __init__(
        self, folder: Path, name: str = "team-documents", *, about_sprints: bool | None = None
    ) -> None:
        self.name = name
        self._folder = folder
        self._about_sprints = about_sprints

    async def load(self) -> Loaded:
        paths = sorted(self._folder.glob("*.md"))
        if not paths:
            # An unmounted folder must not look like a team that deleted everything.
            raise SourceError(f"there are no documents in {self._folder}")
        loaded = Loaded()
        for path in paths:
            try:
                document = parse_markdown(path.stem, path.read_text(encoding="utf-8"))
                if self._about_sprints in (None, document.sprint_id is not None):
                    loaded.documents.append(screen(document))
            except (SourceError, UnicodeDecodeError) as error:
                loaded.rejected.append(RejectedSource(name=path.name, reason=str(error)))
        return loaded


class SprintDocuments:
    """The documents that describe a sprint, such as a past report, if Jira has that sprint.

    So the demo's history is not used with a real Jira project, where it never happened.
    """

    name = "sprint-documents"

    def __init__(self, folder: Path, sprint_ids: Callable[[], Awaitable[set[str]]]) -> None:
        self._files = FolderSource(folder, about_sprints=True)
        self._sprint_ids = sprint_ids

    async def load(self) -> Loaded:
        known = await self._sprint_ids()
        found = (await self._files.load()).documents  # The other source reports bad files.
        return Loaded(documents=[item for item in found if item.sprint_id in known])


def parse_markdown(document_id: str, text: str) -> SourceDocument:
    parts = _FRONT_MATTER.match(text)
    if parts is None:
        raise SourceError("it does not start with metadata that says what it is")
    try:
        metadata = yaml.safe_load(parts[1])
    except yaml.YAMLError as error:
        raise SourceError("its metadata is not valid YAML") from error
    title = _TITLE.match(parts[2])
    if not isinstance(metadata, dict) or title is None:
        raise SourceError("it needs metadata and a title")
    metadata.pop("note", None)  # For people who open the file.
    if metadata.get("audience") == "everyone":
        metadata["audience"] = EVERYONE
    values = metadata | {
        "document_id": document_id,
        "title": title[1].strip(),
        "text": parts[2][title.end() :].strip(),
    }
    try:
        return SourceDocument.model_validate(values)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()
        )
        raise SourceError(problems) from error


def render_markdown(document: SourceDocument, note: str) -> str:
    """The reverse of `parse_markdown`."""
    metadata: dict[str, Any] = document.model_dump(
        mode="json", exclude={"document_id", "title", "text"}, exclude_none=True
    )
    if set(document.audience) == set(EVERYONE):
        metadata["audience"] = "everyone"
    front = yaml.safe_dump(metadata | {"note": note}, sort_keys=False, width=1000)
    return f"---\n{front}---\n# {document.title}\n\n{document.text.strip()}\n"


def screen(document: SourceDocument) -> SourceDocument:
    """Remove credentials and personal data, and refuse text that tries to steer a model."""
    if verdict := find_manipulation(document.text):
        raise SourceError(f"{verdict.reason}: {', '.join(verdict.categories)}")
    return document.model_copy(update={"text": redact_text(document.text)})


def screen_all(documents: Sequence[SourceDocument]) -> Loaded:
    loaded = Loaded()
    for document in documents:
        try:
            loaded.documents.append(screen(document))
        except SourceError as error:
            loaded.rejected.append(RejectedSource(name=document.document_id, reason=str(error)))
    return loaded


def _sentence(text: str) -> str:
    return text if text.rstrip().endswith((".", "!", "?")) else f"{text.rstrip()}."
