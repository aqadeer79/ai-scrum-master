"""Relational tables.

ADK creates and owns its session, event, and state tables in the main database, through
`DatabaseSessionService`, so they are not declared here.
"""

from datetime import UTC, datetime
from typing import Any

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
    email: Mapped[str] = mapped_column(unique=True)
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
    message_id: Mapped[str] = mapped_column(String(64), index=True)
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


class RetroBase(DeclarativeBase):
    """Separate metadata: retro tokens live in their own database, unlinked to members."""


class RetroTokenRow(RetroBase):
    """An unspent token. No member, timestamp, or sequence: each could identify an author."""

    __tablename__ = "retro_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    retro_id: Mapped[str] = mapped_column(String(64), index=True)
