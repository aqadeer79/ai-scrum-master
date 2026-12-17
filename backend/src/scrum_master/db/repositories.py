"""Repositories: contracts in, contracts out. Each call is its own transaction."""

import hashlib
import secrets

from sqlalchemy import delete, select

from scrum_master.contracts import AnswerFeedback, AuditRecord, MeetingRequest, TeamMember
from scrum_master.db.engine import SessionFactory
from scrum_master.db.models import (
    AnswerFeedbackRow,
    AuditRow,
    MeetingRequestRow,
    RetroTokenRow,
    TeamMemberRow,
)


class MemberRepository:
    """The identity store. A member's role comes from here, never from chat or tool input."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, member: TeamMember) -> None:
        async with self._sessions.begin() as session:
            await session.merge(TeamMemberRow(**member.model_dump(mode="json")))

    async def get(self, member_id: str) -> TeamMember | None:
        async with self._sessions() as session:
            row = await session.get(TeamMemberRow, member_id)
            return self._to_contract(row) if row else None

    async def list_for_team(self, team_id: str) -> list[TeamMember]:
        query = (
            select(TeamMemberRow)
            .where(TeamMemberRow.team_id == team_id)
            .order_by(TeamMemberRow.member_id)
        )
        async with self._sessions() as session:
            return [self._to_contract(row) for row in await session.scalars(query)]

    @staticmethod
    def _to_contract(row: TeamMemberRow) -> TeamMember:
        return TeamMember.model_validate(
            {name: getattr(row, name) for name in TeamMember.model_fields}
        )


class MeetingRequestRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, request: MeetingRequest) -> None:
        async with self._sessions.begin() as session:
            await session.merge(
                MeetingRequestRow(
                    request_id=request.request_id,
                    team_id=request.team_id,
                    status=request.status,
                    created_at=request.created_at,
                    document=request.model_dump(mode="json"),
                )
            )

    async def get(self, request_id: str) -> MeetingRequest | None:
        async with self._sessions() as session:
            row = await session.get(MeetingRequestRow, request_id)
            return MeetingRequest.model_validate(row.document) if row else None


class FeedbackRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, feedback: AnswerFeedback) -> None:
        async with self._sessions.begin() as session:
            session.add(
                AnswerFeedbackRow(
                    feedback_id=feedback.feedback_id,
                    message_id=feedback.message_id,
                    rating=feedback.rating,
                    created_at=feedback.created_at,
                    document=feedback.model_dump(mode="json"),
                )
            )

    async def list_for_message(self, message_id: str) -> list[AnswerFeedback]:
        query = (
            select(AnswerFeedbackRow)
            .where(AnswerFeedbackRow.message_id == message_id)
            .order_by(AnswerFeedbackRow.created_at)
        )
        async with self._sessions() as session:
            return [
                AnswerFeedback.model_validate(row.document) for row in await session.scalars(query)
            ]


class AuditRepository:
    """Append-only: there is no way to change or remove an entry.

    Write through `AuditService`, which redacts first.
    """

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def append(self, record: AuditRecord) -> None:
        async with self._sessions.begin() as session:
            session.add(
                AuditRow(
                    audit_id=record.audit_id,
                    action_id=record.action_id,
                    target=record.target,
                    occurred_at=record.occurred_at,
                    outcome=record.outcome,
                    document=record.model_dump(mode="json"),
                )
            )

    async def list(
        self, *, target: str | None = None, action_id: str | None = None, limit: int = 100
    ) -> list[AuditRecord]:
        """The most recent entries, oldest first."""
        query = select(AuditRow).order_by(AuditRow.sequence.desc()).limit(limit)
        if target is not None:
            query = query.where(AuditRow.target == target)
        if action_id is not None:
            query = query.where(AuditRow.action_id == action_id)
        async with self._sessions() as session:
            rows = list(await session.scalars(query))
        return [AuditRecord.model_validate(row.document) for row in reversed(rows)]


class RetroTokenStore:
    """Single-use tokens that prove someone may submit feedback without saying who they are."""

    def __init__(self, retro_sessions: SessionFactory) -> None:
        self._sessions = retro_sessions

    async def issue(self, retro_id: str, count: int) -> list[str]:
        """Return new tokens. Only hashes are stored, so they cannot be read back."""
        tokens = [secrets.token_urlsafe(32) for _ in range(count)]
        async with self._sessions.begin() as session:
            session.add_all(
                RetroTokenRow(token_hash=self._hash(token), retro_id=retro_id) for token in tokens
            )
        return tokens

    async def redeem(self, retro_id: str, token: str) -> bool:
        """Spend a token by deleting it, so concurrent attempts cannot both succeed."""
        statement = delete(RetroTokenRow).where(
            RetroTokenRow.token_hash == self._hash(token), RetroTokenRow.retro_id == retro_id
        )
        async with self._sessions.begin() as session:
            result = await session.execute(statement)
            return result.rowcount == 1

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()
