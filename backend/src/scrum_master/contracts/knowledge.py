"""The team's knowledge base (R25-R27)."""

from enum import StrEnum

from .base import Contract, NonEmptyStr


class DocType(StrEnum):
    """Everything the knowledge base may hold.

    Retrospective feedback, calendar entries, and credentials are missing on purpose: a source of
    any other type is rejected.
    """

    PROCESS = "process"
    SPRINT_REPORT = "sprint_report"
    STANDUP_SUMMARY = "standup_summary"
    RESOLVED_BLOCKER = "resolved_blocker"
    RETRO_ACTIONS = "retro_actions"


class Citation(Contract):
    """A source behind an answer. The text refers to it as [source_id]."""

    source_id: NonEmptyStr
    title: NonEmptyStr


class RejectedSource(Contract):
    name: NonEmptyStr
    reason: NonEmptyStr


class KnowledgeSyncReport(Contract):
    collection: NonEmptyStr
    embedding_model: NonEmptyStr
    added: tuple[NonEmptyStr, ...] = ()
    updated: tuple[NonEmptyStr, ...] = ()
    removed: tuple[NonEmptyStr, ...] = ()
    unchanged: int = 0
    rejected: tuple[RejectedSource, ...] = ()
    # Sources that could not be read. What they gave earlier stays.
    unavailable: tuple[NonEmptyStr, ...] = ()
