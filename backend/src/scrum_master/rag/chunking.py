"""Split documents into passages that make sense on their own.

Headings come first, then sentences. Each passage starts with a header such as
"[Sprint 14 | SCRUM-102 | Stand-up summary]", so that search and the model both know what it is
about.
"""

import re
from datetime import date

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from scrum_master.contracts import Contract, DocType, IssueKey, NonEmptyStr, Role
from scrum_master.rag.documents import PastBlocker, SourceDocument

CHUNK_SIZE = 300
# Enough to repeat one short sentence at the start of the next passage.
SENTENCE_OVERLAP = 80
_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
_sections = MarkdownHeaderTextSplitter([("##", "section")], strip_headers=True)
_sentences = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=SENTENCE_OVERLAP,
    separators=[r"\n\n", r"\n", r"(?<=[.!?])\s+", r"\s+"],
    is_separator_regex=True,
    keep_separator="end",  # Otherwise it joins sentences with the pattern itself.
)


class Chunk(Contract):
    """One passage. `audience` is checked before anything is ranked."""

    chunk_id: NonEmptyStr  # Also how answers cite it, such as "jira-policy#3".
    document_id: NonEmptyStr
    doc_type: DocType
    header: NonEmptyStr
    text: NonEmptyStr
    audience: tuple[Role, ...]
    sprint_id: NonEmptyStr | None = None
    issue_keys: tuple[IssueKey, ...] = ()
    as_of: date | None = None
    blocker: PastBlocker | None = None

    @property
    def content(self) -> str:
        """What is embedded, searched, and shown to the model."""
        return f"[{self.header}]\n{self.text}"


def split(document: SourceDocument) -> list[Chunk]:
    pieces = [
        (section.metadata.get("section", ""), text)
        for section in _sections.split_text(document.text)
        for text in _sentences.split_text(section.page_content)
    ]
    return to_chunks(document, pieces)


def to_chunks(document: SourceDocument, pieces: list[tuple[str, str]]) -> list[Chunk]:
    """Turn (section, text) pairs into numbered chunks with headers."""
    chunks = []
    for number, (section, text) in enumerate(pieces, start=1):
        about = document.blocker.issue_key if document.blocker else None
        keys = _KEY.findall(section) or ([about] if about else [])
        # A heading such as "SCRUM-102: Email receipts" is the ticket, not a section of its own.
        topic = section.partition(": ")[2] if keys and not about else section
        parts = [document.sprint, *keys, document.title, topic]
        chunks.append(
            Chunk(
                chunk_id=f"{document.document_id}#{number}",
                document_id=document.document_id,
                doc_type=document.doc_type,
                header=" | ".join(filter(None, parts)),
                text=text,
                audience=document.audience,
                sprint_id=document.sprint_id,
                issue_keys=tuple(dict.fromkeys([*keys, *_KEY.findall(text)])),
                as_of=document.as_of,
                blocker=document.blocker,
            )
        )
    return chunks
