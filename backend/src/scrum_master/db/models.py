"""Relational tables.

ADK creates and owns its session, event, and state tables in the main database, through
`DatabaseSessionService`, so they are not declared here.
"""

from datetime import UTC, date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, DateTime, Dialect, Index, String, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UtcDateTime(TypeDecorator[datetime]):
    """Timezone-aware on every database. SQLite would otherwise drop the offset."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not allowed")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UtcDateTime, dict[str, Any]: JSON}


class TeamMemberRow(Base):
    __tablename__ = "team_members"

    member_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(64), index=True)
    display_name: Mapped[str]
    email: Mapped[str | None] = mapped_column(unique=True)
    role: Mapped[str] = mapped_column(String(32))
    jira_account_id: Mapped[str | None]


class MeetingRequestRow(Base):
    __tablename__ = "meeting_requests"

    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class AnswerFeedbackRow(Base):
    __tablename__ = "answer_feedback"

    feedback_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    message_id: Mapped[str] = mapped_column(index=True)
    rating: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class AuditRow(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_target_time", "target", "occurred_at"),)

    # Insertion order, because two entries can share a timestamp.
    sequence: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    audit_id: Mapped[str] = mapped_column(String(64), unique=True)
    action_id: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str]
    occurred_at: Mapped[datetime]
    outcome: Mapped[str] = mapped_column(String(16))
    document: Mapped[dict[str, Any]]


class ConfirmationRow(Base):
    __tablename__ = "confirmations"

    confirmation_id: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    target: Mapped[str] = mapped_column(index=True)
    confirmed_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    used_for: Mapped[str | None]


class UploadRow(Base):
    __tablename__ = "uploads"

    file_ref: Mapped[str] = mapped_column(primary_key=True)
    uploaded_by: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str]
    media_type: Mapped[str]
    created_at: Mapped[datetime]
    content: Mapped[bytes]


class JiraWriteRow(Base):
    """Remembers finished writes, so repeating a request returns the first result."""

    __tablename__ = "jira_writes"

    write_key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    policy: Mapped[dict[str, Any] | None]
    result: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime]


class ModelCallRow(Base):
    __tablename__ = "model_calls"

    call_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(index=True)
    called_at: Mapped[datetime] = mapped_column(index=True)
    document: Mapped[dict[str, Any]]


class TraceSpanRow(Base):
    """One step of a run, without content (observability/tracing.py)."""

    __tablename__ = "trace_spans"
    __table_args__ = (Index("ix_trace_spans_team_time", "team_id", "started_at"),)

    span_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(32), index=True)
    run_id: Mapped[str] = mapped_column(index=True)
    team_id: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class AnswerScoreRow(Base):
    __tablename__ = "answer_scores"

    question_id: Mapped[str] = mapped_column(primary_key=True)
    team_id: Mapped[str] = mapped_column(String(64), index=True)
    judged_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class GoldenCaseRow(Base):
    """A failure that the Scrum Master promoted, waiting to be exported to the golden set."""

    __tablename__ = "golden_cases"

    case_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    answer_id: Mapped[str] = mapped_column(unique=True)
    promoted_at: Mapped[datetime]
    exported_at: Mapped[datetime | None]
    document: Mapped[dict[str, Any]]


class EvalRunRow(Base):
    __tablename__ = "eval_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    finished_at: Mapped[datetime] = mapped_column(index=True)
    document: Mapped[dict[str, Any]]


class CachedAnswerRow(Base):
    """The semantic cache. Never holds private, retrospective, or write results."""

    __tablename__ = "semantic_cache"

    entry_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope: Mapped[str] = mapped_column(index=True)
    created_at: Mapped[datetime]
    embedding: Mapped[list[float]] = mapped_column(Vector().with_variant(JSON(), "sqlite"))
    answer: Mapped[dict[str, Any]]


class KbCollectionRow(Base):
    """One complete copy of the knowledge base. Only the one behind the alias is searched."""

    __tablename__ = "kb_collections"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    embedding_model: Mapped[str]
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    # The latest quality check, and the content that it checked.
    gate: Mapped[dict[str, Any] | None]


class KbAliasRow(Base):
    __tablename__ = "kb_aliases"

    alias: Mapped[str] = mapped_column(String(32), primary_key=True)
    collection: Mapped[str] = mapped_column(String(32))


class KbDocumentRow(Base):
    __tablename__ = "kb_documents"

    collection: Mapped[str] = mapped_column(String(32), primary_key=True)
    document_id: Mapped[str] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    source_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]


class KbChunkRow(Base):
    __tablename__ = "kb_chunks"
    __table_args__ = (Index("ix_kb_chunks_document", "collection", "document_id"),)

    collection: Mapped[str] = mapped_column(String(32), primary_key=True)
    chunk_id: Mapped[str] = mapped_column(primary_key=True)
    document_id: Mapped[str]
    position: Mapped[int]
    doc_type: Mapped[str] = mapped_column(String(32))
    audience: Mapped[str]  # Like "|dev|qa|".
    embedding: Mapped[list[float]] = mapped_column(Vector().with_variant(JSON(), "sqlite"))
    document: Mapped[dict[str, Any]]


class ChannelMessageRow(Base):
    """Never holds retrospective feedback."""

    __tablename__ = "channel_messages"
    __table_args__ = (Index("ix_channel_messages_channel", "team_id", "channel", "sequence"),)

    sequence: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(unique=True)
    team_id: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(32))
    run_id: Mapped[str | None] = mapped_column(index=True)
    # Set while the message is waiting for an answer.
    open_prompt_id: Mapped[str | None] = mapped_column(index=True)
    open_prompt_for: Mapped[str | None] = mapped_column(String(64))
    document: Mapped[dict[str, Any]]


class StandupRow(Base):
    __tablename__ = "standups"

    standup_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(64), index=True)
    opened_at: Mapped[datetime]
    closes_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]
    document: Mapped[dict[str, Any]]


class SprintReportRow(Base):
    __tablename__ = "sprint_reports"

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(64), index=True)
    sprint_id: Mapped[str] = mapped_column(String(64), index=True)
    generated_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class ScheduledRunRow(Base):
    """`claim` is unique, so each scheduled run happens once per job, team, and local date, even
    across restarts and several servers. Runs started by hand have no claim."""

    __tablename__ = "scheduled_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    claim: Mapped[str | None] = mapped_column(String(160), unique=True)
    job: Mapped[str] = mapped_column(String(32), index=True)
    team_id: Mapped[str | None] = mapped_column(String(64), index=True)
    started_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class OperatorAlertRow(Base):
    __tablename__ = "operator_alerts"

    alert_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str | None] = mapped_column(String(64), index=True)
    raised_at: Mapped[datetime]
    cleared_at: Mapped[datetime | None]
    document: Mapped[dict[str, Any]]


class EvidenceCaptionRow(Base):
    """Advisory captions of screenshot evidence, one per attachment (U11)."""

    __tablename__ = "evidence_captions"

    attachment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    issue_key: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class TeamSettingsRow(Base):
    """Changes that the Scrum Master made to a team's schedule."""

    __tablename__ = "team_settings"

    team_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    updated_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class WebhookEventRow(Base):
    """Jira webhooks already handled, so that a delivery sent again changes nothing."""

    __tablename__ = "webhook_events"

    event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    received_at: Mapped[datetime]


class RetrospectiveRow(Base):
    __tablename__ = "retrospectives"

    retro_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32))
    opened_at: Mapped[datetime]
    closes_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class RetroParticipantRow(Base):
    """Who asked for a token, so that nobody gets two. Never linked to the token or to feedback,
    and with no time, which could be matched with when feedback arrived."""

    __tablename__ = "retro_participants"
    # Rows are kept in key order, not in the order they arrived, which could be matched up.
    __table_args__ = {"sqlite_with_rowid": False}

    retro_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    member_id: Mapped[str] = mapped_column(String(64), primary_key=True)


class RetroFeedbackRow(Base):
    """One anonymous comment: no author, time, token, or sequence number (R14). The ID is random,
    and comments are read back in a random order."""

    __tablename__ = "retro_feedback"
    # Rows are kept in key order, not in the order they arrived, which could be matched up.
    __table_args__ = {"sqlite_with_rowid": False}

    feedback_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    retro_id: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(32))
    text: Mapped[str]


class TicketOutcomeRow(Base):
    __tablename__ = "ticket_outcomes"

    update_id: Mapped[str] = mapped_column(primary_key=True)
    standup_id: Mapped[str] = mapped_column(String(64), index=True)
    submitted_at: Mapped[datetime]
    document: Mapped[dict[str, Any]]


class AbsenceRow(Base):
    __tablename__ = "absences"

    member_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_day: Mapped[date] = mapped_column(primary_key=True)
    last_day: Mapped[date]
    declared_at: Mapped[datetime]


class RetroBase(DeclarativeBase):
    """Separate metadata: retro tokens live in their own database, unlinked to members."""


class RetroTokenRow(RetroBase):
    """An unspent token. No member, timestamp, or sequence: each could identify an author."""

    __tablename__ = "retro_tokens"
    # Rows are kept in key order, not in the order they arrived, which could be matched up.
    __table_args__ = {"sqlite_with_rowid": False}

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    retro_id: Mapped[str] = mapped_column(String(64), index=True)
