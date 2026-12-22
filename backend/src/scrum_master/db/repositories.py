"""Repositories: contracts in, contracts out. Each call is its own transaction."""

import hashlib
import secrets
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from scrum_master.contracts import (
    Absence,
    AnonymousFeedback,
    AnswerFeedback,
    AnswerScore,
    AuditRecord,
    ChannelKind,
    ChannelMessage,
    Confirmation,
    ConfirmationKind,
    EvalRun,
    EvidenceCaption,
    GoldenCase,
    JiraWriteResult,
    MeetingRequest,
    ModelCallRecord,
    OperatorAlert,
    PolicyResult,
    Retrospective,
    RetroStatus,
    RunStatus,
    ScheduledRun,
    SpanRecord,
    SprintReport,
    Standup,
    TeamMember,
    TeamSettings,
    TicketOutcome,
    TraceSummary,
    Upload,
    new_id,
    utc_now,
)
from scrum_master.db.engine import SessionFactory
from scrum_master.db.models import (
    AbsenceRow,
    AnswerFeedbackRow,
    AnswerScoreRow,
    AuditRow,
    ChannelMessageRow,
    ConfirmationRow,
    EvalRunRow,
    EvidenceCaptionRow,
    GoldenCaseRow,
    JiraWriteRow,
    MeetingRequestRow,
    ModelCallRow,
    OperatorAlertRow,
    RetroFeedbackRow,
    RetroParticipantRow,
    RetrospectiveRow,
    RetroTokenRow,
    ScheduledRunRow,
    SprintReportRow,
    StandupRow,
    TeamMemberRow,
    TeamSettingsRow,
    TicketOutcomeRow,
    TraceSpanRow,
    UploadRow,
    WebhookEventRow,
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

    async def rate(self, feedback: AnswerFeedback) -> None:
        """Keep one rating per member and message: the latest."""
        earlier = [
            item.feedback_id
            for item in await self.list_for_message(feedback.message_id)
            if item.member_id == feedback.member_id
        ]
        async with self._sessions.begin() as session:
            if earlier:
                await session.execute(
                    delete(AnswerFeedbackRow).where(AnswerFeedbackRow.feedback_id.in_(earlier))
                )
            session.add(
                AnswerFeedbackRow(
                    feedback_id=feedback.feedback_id,
                    message_id=feedback.message_id,
                    rating=feedback.rating,
                    created_at=feedback.created_at,
                    document=feedback.model_dump(mode="json"),
                )
            )

    async def since(self, when: datetime, limit: int = 5000) -> list[AnswerFeedback]:
        query = (
            select(AnswerFeedbackRow)
            .where(AnswerFeedbackRow.created_at >= when)
            .order_by(AnswerFeedbackRow.created_at.desc())
            .limit(limit)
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

    async def since(self, when: datetime, limit: int = 5000) -> list[AuditRecord]:
        """Entries from `when` on, newest first."""
        query = (
            select(AuditRow)
            .where(AuditRow.occurred_at >= when)
            .order_by(AuditRow.sequence.desc())
            .limit(limit)
        )
        async with self._sessions() as session:
            return [
                AuditRecord.model_validate(row.document) for row in await session.scalars(query)
            ]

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


class ConfirmationRepository:
    """Single-use confirmations. One lasts an hour and works once, for one target."""

    LIFETIME = timedelta(hours=1)

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, confirmation: Confirmation) -> None:
        """Store it once. Adding the same ID again changes nothing, so it cannot be renewed."""
        with suppress(IntegrityError):
            async with self._sessions.begin() as session:
                session.add(ConfirmationRow(**confirmation.model_dump()))

    def _usable(self, confirmation_id: str, kind: ConfirmationKind, target: str, by: str, key: str):
        row = ConfirmationRow
        return (
            row.confirmation_id == confirmation_id,
            row.kind == kind,
            row.target == target,
            row.confirmed_by == by,
            row.created_at > utc_now() - self.LIFETIME,
            # The request that used it may be repeated.
            or_(row.used_at.is_(None), row.used_for == key),
        )

    async def is_usable(
        self, confirmation_id: str, kind: ConfirmationKind, target: str, by: str, key: str
    ) -> bool:
        conditions = self._usable(confirmation_id, kind, target, by, key)
        async with self._sessions() as session:
            return await session.scalar(select(ConfirmationRow).where(*conditions)) is not None

    async def use(
        self, confirmation_id: str, kind: ConfirmationKind, target: str, by: str, key: str
    ) -> bool:
        """Spend it in one statement, so two requests cannot both succeed."""
        statement = (
            update(ConfirmationRow)
            .where(*self._usable(confirmation_id, kind, target, by, key))
            .values(used_at=func.coalesce(ConfirmationRow.used_at, utc_now()), used_for=key)
        )
        async with self._sessions.begin() as session:
            return (await session.execute(statement)).rowcount == 1

    async def latest_used(
        self, kind: ConfirmationKind, target: str, since: datetime
    ) -> Confirmation | None:
        query = (
            select(ConfirmationRow)
            .where(
                ConfirmationRow.kind == kind,
                ConfirmationRow.target == target,
                ConfirmationRow.used_at >= since,
            )
            .order_by(ConfirmationRow.used_at.desc())
            .limit(1)
        )
        async with self._sessions() as session:
            row = await session.scalar(query)
        if row is None:
            return None
        return Confirmation(**{name: getattr(row, name) for name in Confirmation.model_fields})

    async def clear(self) -> None:
        """For resetting the demo board, whose old approvals must not carry over."""
        async with self._sessions.begin() as session:
            await session.execute(delete(ConfirmationRow))


class UploadRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(
        self,
        *,
        uploaded_by: str,
        filename: str,
        media_type: str,
        content: bytes,
        file_ref: str | None = None,
    ) -> Upload:
        upload = Upload(
            file_ref=file_ref or new_id(),
            uploaded_by=uploaded_by,
            filename=filename,
            media_type=media_type,
            size_bytes=len(content),
        )
        values = upload.model_dump(exclude={"size_bytes"})
        async with self._sessions.begin() as session:
            session.add(UploadRow(**values, content=content))
        return upload

    async def get(self, file_ref: str) -> tuple[Upload, bytes] | None:
        async with self._sessions() as session:
            row = await session.get(UploadRow, file_ref)
        if row is None:
            return None
        names = set(Upload.model_fields) - {"size_bytes"}
        upload = Upload(**{name: getattr(row, name) for name in names}, size_bytes=len(row.content))
        return upload, row.content


class WriteConflictError(Exception):
    """The idempotency key was already used for a different request."""


@dataclass(frozen=True)
class JiraWriteState:
    """What an earlier attempt with the same key got to."""

    allowed_by: PolicyResult | None = None  # Set once the write was about to happen.
    result: JiraWriteResult | None = None


class JiraWriteRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def find(self, write_key: str, request_hash: str) -> JiraWriteState:
        async with self._sessions() as session:
            row = await session.get(JiraWriteRow, write_key)
        if row is None:
            return JiraWriteState()
        if row.request_hash != request_hash:
            raise WriteConflictError("this idempotency key was used for a different request")
        return JiraWriteState(
            allowed_by=PolicyResult.model_validate(row.policy) if row.policy else None,
            result=JiraWriteResult.model_validate(row.result) if row.result else None,
        )

    async def save(
        self,
        write_key: str,
        request_hash: str,
        policy: PolicyResult,
        result: JiraWriteResult | None = None,
    ) -> None:
        row = JiraWriteRow(
            write_key=write_key,
            request_hash=request_hash,
            policy=policy.model_dump(mode="json"),
            result=result.model_dump(mode="json") if result else None,
            created_at=utc_now(),
        )
        async with self._sessions.begin() as session:
            await session.merge(row)

    async def clear(self) -> None:
        """For resetting the demo board."""
        async with self._sessions.begin() as session:
            await session.execute(delete(JiraWriteRow))


class ModelCallRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, record: ModelCallRecord) -> None:
        async with self._sessions.begin() as session:
            session.add(
                ModelCallRow(
                    call_id=record.call_id,
                    run_id=record.run_id,
                    called_at=record.called_at,
                    document=record.model_dump(mode="json"),
                )
            )

    async def since(self, when: datetime, limit: int = 20_000) -> list[ModelCallRecord]:
        query = (
            select(ModelCallRow)
            .where(ModelCallRow.called_at >= when)
            .order_by(ModelCallRow.called_at.desc())
            .limit(limit)
        )
        async with self._sessions() as session:
            return [
                ModelCallRecord.model_validate(row.document) for row in await session.scalars(query)
            ]

    async def list(self, *, run_id: str | None = None, limit: int = 200) -> list[ModelCallRecord]:
        """Newest first."""
        query = select(ModelCallRow).order_by(ModelCallRow.called_at.desc()).limit(limit)
        if run_id is not None:
            query = query.where(ModelCallRow.run_id == run_id)
        async with self._sessions() as session:
            return [
                ModelCallRecord.model_validate(row.document) for row in await session.scalars(query)
            ]


class TraceRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add_many(self, records: Sequence[SpanRecord]) -> None:
        async with self._sessions.begin() as session:
            session.add_all(
                TraceSpanRow(
                    span_id=record.span_id,
                    trace_id=record.trace_id,
                    run_id=record.run_id,
                    team_id=record.team_id,
                    started_at=record.started_at,
                    document=record.model_dump(mode="json"),
                )
                for record in records
            )

    async def for_run(self, run_id: str) -> list[SpanRecord]:
        """Every span of a run, in the order they started."""
        query = select(TraceSpanRow).where(TraceSpanRow.run_id == run_id)
        async with self._sessions() as session:
            spans = [
                SpanRecord.model_validate(row.document) for row in await session.scalars(query)
            ]
        return sorted(spans, key=lambda span: (span.started_at, span.parent_id is not None))

    async def everything(self) -> list[SpanRecord]:
        """For privacy tests."""
        async with self._sessions() as session:
            rows = await session.scalars(select(TraceSpanRow))
            return [SpanRecord.model_validate(row.document) for row in rows]

    async def runs(self, team_id: str, since: datetime, limit: int = 50) -> list[TraceSummary]:
        """The team's latest runs, newest first."""
        query = (
            select(TraceSpanRow)
            .where(TraceSpanRow.team_id == team_id, TraceSpanRow.started_at >= since)
            .order_by(TraceSpanRow.started_at.desc())
            .limit(20_000)
        )
        async with self._sessions() as session:
            spans = [
                SpanRecord.model_validate(row.document) for row in await session.scalars(query)
            ]
        runs: dict[str, list[SpanRecord]] = {}
        for span in spans:
            runs.setdefault(span.run_id, []).append(span)
        summaries = [_summary(run_id, items) for run_id, items in runs.items()]
        return sorted(summaries, key=lambda item: item.started_at, reverse=True)[:limit]


def _summary(run_id: str, spans: list[SpanRecord]) -> TraceSummary:
    ids = {span.span_id for span in spans}
    roots = sorted(
        (span for span in spans if span.parent_id not in ids), key=lambda span: span.started_at
    )
    started = min(span.started_at for span in spans)
    ended = max(span.started_at + timedelta(milliseconds=span.duration_ms) for span in spans)
    return TraceSummary(
        run_id=run_id,
        name=roots[0].name if roots else spans[0].name,
        started_at=started,
        duration_ms=round((ended - started).total_seconds() * 1000),
        spans=len(spans),
        model_calls=sum("model.call_id" in span.attributes for span in spans),
        errors=sum(span.error for span in spans),
    )


class AnswerScoreRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, score: AnswerScore) -> None:
        async with self._sessions.begin() as session:
            await session.merge(
                AnswerScoreRow(
                    question_id=score.question_id,
                    team_id=score.team_id,
                    judged_at=score.judged_at,
                    document=score.model_dump(mode="json"),
                )
            )

    async def since(self, team_id: str, when: datetime) -> list[AnswerScore]:
        query = select(AnswerScoreRow).where(
            AnswerScoreRow.team_id == team_id, AnswerScoreRow.judged_at >= when
        )
        async with self._sessions() as session:
            return [
                AnswerScore.model_validate(row.document) for row in await session.scalars(query)
            ]


class GoldenCaseRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, case: GoldenCase) -> GoldenCase:
        """Promoting the same answer twice keeps the first case."""
        try:
            async with self._sessions.begin() as session:
                session.add(
                    GoldenCaseRow(
                        case_id=case.case_id,
                        answer_id=case.answer_id,
                        promoted_at=case.promoted_at,
                        exported_at=None,
                        document=case.model_dump(mode="json"),
                    )
                )
            return case
        except IntegrityError:
            query = select(GoldenCaseRow).where(GoldenCaseRow.answer_id == case.answer_id)
            async with self._sessions() as session:
                return GoldenCase.model_validate((await session.scalars(query)).one().document)

    async def promoted(self) -> set[str]:
        """The IDs of every promoted answer."""
        async with self._sessions() as session:
            return set(await session.scalars(select(GoldenCaseRow.answer_id)))

    async def unexported(self) -> list[GoldenCase]:
        query = (
            select(GoldenCaseRow)
            .where(GoldenCaseRow.exported_at.is_(None))
            .order_by(GoldenCaseRow.promoted_at)
        )
        async with self._sessions() as session:
            return [GoldenCase.model_validate(row.document) for row in await session.scalars(query)]

    async def mark_exported(self, case_ids: Sequence[str], when: datetime) -> None:
        async with self._sessions.begin() as session:
            for row in await session.scalars(
                select(GoldenCaseRow).where(GoldenCaseRow.case_id.in_(case_ids))
            ):
                row.exported_at = when
                row.document = {**row.document, "exported_at": when.isoformat()}


class EvalRunRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, run: EvalRun) -> None:
        async with self._sessions.begin() as session:
            session.add(
                EvalRunRow(
                    run_id=run.run_id,
                    finished_at=run.finished_at,
                    document=run.model_dump(mode="json"),
                )
            )

    async def latest(self) -> EvalRun | None:
        query = select(EvalRunRow).order_by(EvalRunRow.finished_at.desc()).limit(1)
        async with self._sessions() as session:
            row = (await session.scalars(query)).first()
            return EvalRun.model_validate(row.document) if row else None


class ChannelMessageRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, message: ChannelMessage) -> bool:
        """Store a message. False if it was already stored, so repeats are harmless."""
        prompt = message.prompt if message.prompt and message.prompt.answer is None else None
        try:
            async with self._sessions.begin() as session:
                session.add(
                    ChannelMessageRow(
                        message_id=message.message_id,
                        team_id=message.team_id,
                        channel=message.channel,
                        run_id=message.run_id,
                        open_prompt_id=prompt.prompt_id if prompt else None,
                        open_prompt_for=prompt.for_member if prompt else None,
                        document=message.model_dump(mode="json"),
                    )
                )
        except IntegrityError:
            return False
        return True

    async def get(self, message_id: str) -> ChannelMessage | None:
        query = select(ChannelMessageRow).where(ChannelMessageRow.message_id == message_id)
        async with self._sessions() as session:
            return self._to_contract(await session.scalar(query))

    async def recent(
        self, team_id: str, channel: ChannelKind, limit: int = 100
    ) -> list[ChannelMessage]:
        """The most recent messages, oldest first."""
        query = (
            select(ChannelMessageRow)
            .where(ChannelMessageRow.team_id == team_id, ChannelMessageRow.channel == channel)
            .order_by(ChannelMessageRow.sequence.desc())
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = list(await session.scalars(query))
        return [self._to_contract(row) for row in reversed(rows)]

    async def of_run(self, run_id: str) -> list[ChannelMessage]:
        """What one run said, oldest first."""
        query = (
            select(ChannelMessageRow)
            .where(ChannelMessageRow.run_id == run_id)
            .order_by(ChannelMessageRow.sequence)
        )
        async with self._sessions() as session:
            return [self._to_contract(row) for row in await session.scalars(query)]

    async def mark_handled(self, message_id: str) -> None:
        """Note that a member's message has been dealt with, so that a repeat does nothing."""
        query = select(ChannelMessageRow).where(ChannelMessageRow.message_id == message_id)
        async with self._sessions.begin() as session:
            row = await session.scalar(query)
            row.run_id = message_id
            row.document = row.document | {"run_id": message_id}

    async def open_prompts(
        self, team_id: str, channel: ChannelKind, member_id: str | None = None
    ) -> list[ChannelMessage]:
        """Messages waiting for an answer, newest first."""
        query = (
            select(ChannelMessageRow)
            .where(ChannelMessageRow.team_id == team_id, ChannelMessageRow.channel == channel)
            .where(ChannelMessageRow.open_prompt_id.is_not(None))
            .order_by(ChannelMessageRow.sequence.desc())
        )
        if member_id is not None:
            query = query.where(ChannelMessageRow.open_prompt_for == member_id)
        async with self._sessions() as session:
            return [self._to_contract(row) for row in await session.scalars(query)]

    async def close_prompt(self, prompt_id: str, answer: str) -> bool:
        """Record the answer. False if someone already answered, so only one answer counts."""
        row_for = ChannelMessageRow.open_prompt_id == prompt_id
        async with self._sessions.begin() as session:
            row = await session.scalar(select(ChannelMessageRow).where(row_for).with_for_update())
            if row is None:
                return False
            claimed = await session.execute(
                update(ChannelMessageRow)
                .where(row_for)
                .values(open_prompt_id=None, open_prompt_for=None)
            )
            if claimed.rowcount != 1:
                return False
            prompt = row.document["prompt"] | {"answer": answer}
            row.document = row.document | {"prompt": prompt}
            return True

    @staticmethod
    def _to_contract(row: ChannelMessageRow | None) -> ChannelMessage | None:
        return ChannelMessage.model_validate(row.document) if row else None


class StandupRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, standup: Standup) -> None:
        row = StandupRow(
            standup_id=standup.standup_id,
            team_id=standup.team_id,
            opened_at=standup.opened_at,
            closes_at=standup.closes_at,
            closed_at=standup.closed_at,
            document=standup.model_dump(mode="json"),
        )
        async with self._sessions.begin() as session:
            await session.merge(row)

    async def get(self, standup_id: str) -> Standup | None:
        async with self._sessions() as session:
            row = await session.get(StandupRow, standup_id)
            return Standup.model_validate(row.document) if row else None

    async def latest(self, team_id: str) -> Standup | None:
        query = (
            select(StandupRow)
            .where(StandupRow.team_id == team_id)
            .order_by(StandupRow.opened_at.desc())
            .limit(1)
        )
        async with self._sessions() as session:
            row = await session.scalar(query)
            return Standup.model_validate(row.document) if row else None

    async def closed(self, team_id: str) -> list[Standup]:
        """Oldest first."""
        query = (
            select(StandupRow)
            .where(StandupRow.team_id == team_id, StandupRow.closed_at.is_not(None))
            .order_by(StandupRow.opened_at)
        )
        async with self._sessions() as session:
            return [Standup.model_validate(row.document) for row in await session.scalars(query)]

    async def past_cutoff(self, now: datetime) -> list[Standup]:
        """Stand-ups still open after their window ended."""
        query = select(StandupRow).where(StandupRow.closed_at.is_(None), StandupRow.closes_at < now)
        async with self._sessions() as session:
            return [Standup.model_validate(row.document) for row in await session.scalars(query)]

    async def save_outcome(self, outcome: TicketOutcome) -> None:
        row = TicketOutcomeRow(
            update_id=outcome.update.update_id,
            standup_id=outcome.update.standup_id,
            submitted_at=outcome.update.submitted_at,
            document=outcome.model_dump(mode="json"),
        )
        async with self._sessions.begin() as session:
            await session.merge(row)

    async def outcomes(self, standup_id: str) -> list[TicketOutcome]:
        query = (
            select(TicketOutcomeRow)
            .where(TicketOutcomeRow.standup_id == standup_id)
            .order_by(TicketOutcomeRow.submitted_at)
        )
        async with self._sessions() as session:
            return [
                TicketOutcome.model_validate(row.document) for row in await session.scalars(query)
            ]


class AbsenceRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, absence: Absence) -> None:
        async with self._sessions.begin() as session:
            await session.merge(AbsenceRow(**absence.model_dump()))

    async def is_away(self, member_id: str, day: date) -> bool:
        query = select(AbsenceRow.member_id).where(
            AbsenceRow.member_id == member_id,
            AbsenceRow.first_day <= day,
            AbsenceRow.last_day >= day,
        )
        async with self._sessions() as session:
            return await session.scalar(query) is not None


class SprintReportRepository:
    """Sprint reports, as they were posted. They hold computed metrics and checked text only."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, report: SprintReport) -> None:
        row = SprintReportRow(
            report_id=report.report_id,
            team_id=report.team_id,
            sprint_id=report.metrics.sprint.sprint_id,
            generated_at=report.generated_at,
            document=report.model_dump(mode="json"),
        )
        async with self._sessions.begin() as session:
            await session.merge(row)

    async def get(self, report_id: str) -> SprintReport | None:
        async with self._sessions() as session:
            row = await session.get(SprintReportRow, report_id)
            return SprintReport.model_validate(row.document) if row else None

    async def latest(self, team_id: str, sprint_id: str | None = None) -> SprintReport | None:
        """The newest report for the team, or for one of its sprints."""
        query = select(SprintReportRow).where(SprintReportRow.team_id == team_id)
        if sprint_id is not None:
            query = query.where(SprintReportRow.sprint_id == sprint_id)
        query = query.order_by(SprintReportRow.generated_at.desc()).limit(1)
        async with self._sessions() as session:
            row = await session.scalar(query)
            return SprintReport.model_validate(row.document) if row else None


class ScheduledRunRepository:
    """What the scheduler did. Claiming a run is the lock that stops it from running twice."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def claim(self, run: ScheduledRun) -> bool:
        """Store a new run. False if a scheduled run with the same job, team, and date exists."""
        claim = None
        if run.scheduled:
            claim = f"{run.job}:{run.team_id or '*'}:{run.run_date.isoformat()}"
        try:
            async with self._sessions.begin() as session:
                session.add(
                    ScheduledRunRow(
                        run_id=run.run_id,
                        claim=claim,
                        job=run.job,
                        team_id=run.team_id,
                        started_at=run.started_at,
                        document=run.model_dump(mode="json"),
                    )
                )
        except IntegrityError:
            return False
        return True

    async def finish(self, run: ScheduledRun, status: RunStatus, detail: str) -> ScheduledRun:
        finished = run.model_copy(
            update={"status": status, "detail": detail, "finished_at": utc_now()}
        )
        async with self._sessions.begin() as session:
            await session.execute(
                update(ScheduledRunRow)
                .where(ScheduledRunRow.run_id == run.run_id)
                .values(document=finished.model_dump(mode="json"))
            )
        return finished

    async def latest(self, job: str, team_id: str | None) -> ScheduledRun | None:
        query = select(ScheduledRunRow).where(ScheduledRunRow.job == job)
        query = query.where(
            ScheduledRunRow.team_id.is_(None)
            if team_id is None
            else ScheduledRunRow.team_id == team_id
        )
        query = query.order_by(ScheduledRunRow.started_at.desc()).limit(1)
        async with self._sessions() as session:
            row = await session.scalar(query)
            return ScheduledRun.model_validate(row.document) if row else None

    async def recent(self, limit: int = 50) -> list[ScheduledRun]:
        query = select(ScheduledRunRow).order_by(ScheduledRunRow.started_at.desc()).limit(limit)
        async with self._sessions() as session:
            rows = await session.scalars(query)
            return [ScheduledRun.model_validate(row.document) for row in rows]


class OperatorAlertRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def raise_(self, alert: OperatorAlert) -> None:
        async with self._sessions.begin() as session:
            session.add(
                OperatorAlertRow(
                    alert_id=alert.alert_id,
                    team_id=alert.team_id,
                    raised_at=alert.raised_at,
                    cleared_at=None,
                    document=alert.model_dump(mode="json"),
                )
            )

    async def open(self, team_id: str) -> list[OperatorAlert]:
        """Alerts for the team, or for work that covers every team, newest first."""
        query = (
            select(OperatorAlertRow)
            .where(OperatorAlertRow.cleared_at.is_(None))
            .where(or_(OperatorAlertRow.team_id == team_id, OperatorAlertRow.team_id.is_(None)))
            .order_by(OperatorAlertRow.raised_at.desc())
        )
        async with self._sessions() as session:
            rows = await session.scalars(query)
            return [OperatorAlert.model_validate(row.document) for row in rows]

    async def get(self, alert_id: str) -> OperatorAlert | None:
        async with self._sessions() as session:
            row = await session.get(OperatorAlertRow, alert_id)
            return OperatorAlert.model_validate(row.document) if row else None

    async def clear(self, alert: OperatorAlert, member_id: str) -> OperatorAlert:
        cleared = alert.model_copy(update={"cleared_at": utc_now(), "cleared_by": member_id})
        async with self._sessions.begin() as session:
            await session.execute(
                update(OperatorAlertRow)
                .where(OperatorAlertRow.alert_id == alert.alert_id)
                .values(cleared_at=cleared.cleared_at, document=cleared.model_dump(mode="json"))
            )
        return cleared


class EvidenceCaptionRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, caption: EvidenceCaption) -> None:
        """Keep the newest caption of each attachment."""
        async with self._sessions.begin() as session:
            await session.merge(
                EvidenceCaptionRow(
                    attachment_id=caption.attachment_id,
                    issue_key=caption.issue_key,
                    created_at=caption.created_at,
                    document=caption.model_dump(mode="json"),
                )
            )

    async def for_issue(self, issue_key: str) -> list[EvidenceCaption]:
        """Oldest first, as the screenshots were attached."""
        query = (
            select(EvidenceCaptionRow)
            .where(EvidenceCaptionRow.issue_key == issue_key)
            .order_by(EvidenceCaptionRow.created_at)
        )
        async with self._sessions() as session:
            return [
                EvidenceCaption.model_validate(row.document) for row in await session.scalars(query)
            ]

    async def for_attachments(self, attachment_ids: Sequence[str]) -> list[EvidenceCaption]:
        if not attachment_ids:
            return []
        query = (
            select(EvidenceCaptionRow)
            .where(EvidenceCaptionRow.attachment_id.in_(attachment_ids))
            .order_by(EvidenceCaptionRow.created_at)
        )
        async with self._sessions() as session:
            return [
                EvidenceCaption.model_validate(row.document) for row in await session.scalars(query)
            ]


class TeamSettingsRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, team_id: str, settings: TeamSettings) -> None:
        row = TeamSettingsRow(
            team_id=team_id, updated_at=utc_now(), document=settings.model_dump(mode="json")
        )
        async with self._sessions.begin() as session:
            await session.merge(row)

    async def all(self) -> dict[str, TeamSettings]:
        async with self._sessions() as session:
            rows = await session.scalars(select(TeamSettingsRow))
            return {row.team_id: TeamSettings.model_validate(row.document) for row in rows}


class WebhookEventRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def first_time(self, event_id: str) -> bool:
        """Record the delivery. False if it was handled before."""
        try:
            async with self._sessions.begin() as session:
                session.add(WebhookEventRow(event_id=event_id, received_at=utc_now()))
        except IntegrityError:
            return False
        return True


class RetroRepository:
    """Retrospectives, the anonymous feedback in them, and who has taken part."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, retro: Retrospective) -> None:
        row = RetrospectiveRow(
            retro_id=retro.retro_id,
            team_id=retro.team_id,
            status=retro.status.value,
            opened_at=retro.opened_at,
            closes_at=retro.closes_at,
            document=retro.model_dump(mode="json"),
        )
        async with self._sessions.begin() as session:
            await session.merge(row)

    async def get(self, retro_id: str) -> Retrospective | None:
        async with self._sessions() as session:
            row = await session.get(RetrospectiveRow, retro_id)
            return Retrospective.model_validate(row.document) if row else None

    async def latest(self, team_id: str) -> Retrospective | None:
        query = (
            select(RetrospectiveRow)
            .where(RetrospectiveRow.team_id == team_id)
            .order_by(RetrospectiveRow.opened_at.desc())
            .limit(1)
        )
        async with self._sessions() as session:
            row = await session.scalar(query)
            return Retrospective.model_validate(row.document) if row else None

    async def past_cutoff(self, now: datetime) -> list[Retrospective]:
        """Retrospectives still collecting feedback after their window ended."""
        query = select(RetrospectiveRow).where(
            RetrospectiveRow.status == RetroStatus.COLLECTING.value,
            RetrospectiveRow.closes_at <= now,
        )
        async with self._sessions() as session:
            rows = await session.scalars(query)
            return [Retrospective.model_validate(row.document) for row in rows]

    async def with_status(self, status: RetroStatus) -> list[Retrospective]:
        query = select(RetrospectiveRow).where(RetrospectiveRow.status == status.value)
        async with self._sessions() as session:
            rows = await session.scalars(query)
            return [Retrospective.model_validate(row.document) for row in rows]

    async def finished(self, team_id: str) -> list[Retrospective]:
        """Retrospectives whose themes are known, oldest first."""
        query = (
            select(RetrospectiveRow)
            .where(
                RetrospectiveRow.team_id == team_id,
                RetrospectiveRow.status.in_([RetroStatus.REVIEWING.value, RetroStatus.DONE.value]),
            )
            .order_by(RetrospectiveRow.opened_at)
        )
        async with self._sessions() as session:
            rows = await session.scalars(query)
            return [Retrospective.model_validate(row.document) for row in rows]

    async def join(self, retro_id: str, member_id: str) -> bool:
        """Record that someone takes part. False if they already have."""
        try:
            async with self._sessions.begin() as session:
                session.add(RetroParticipantRow(retro_id=retro_id, member_id=member_id))
        except IntegrityError:
            return False
        return True

    async def participants(self, retro_id: str) -> int:
        query = select(func.count()).where(RetroParticipantRow.retro_id == retro_id)
        async with self._sessions() as session:
            return await session.scalar(query) or 0

    async def has_joined(self, retro_id: str, member_id: str) -> bool:
        async with self._sessions() as session:
            row = await session.get(RetroParticipantRow, (retro_id, member_id))
            return row is not None

    async def add_feedback(self, feedback: list[AnonymousFeedback]) -> None:
        async with self._sessions.begin() as session:
            session.add_all(
                RetroFeedbackRow(
                    feedback_id=item.feedback_id,
                    retro_id=item.retro_id,
                    category=item.category.value,
                    text=item.text,
                )
                for item in feedback
            )

    async def reshuffle(self, retro_id: str) -> None:
        """Write the feedback again in a random order. Some databases keep rows in the order they
        arrived, which could be compared with the order people asked for tokens."""
        rows = [
            {
                "feedback_id": new_id(),
                "retro_id": retro_id,
                "category": item.category.value,
                "text": item.text,
            }
            for item in await self.feedback(retro_id)
        ]
        async with self._sessions.begin() as session:
            await session.execute(
                delete(RetroFeedbackRow).where(RetroFeedbackRow.retro_id == retro_id)
            )
            if rows:
                await session.execute(insert(RetroFeedbackRow), rows)

    async def feedback(self, retro_id: str) -> list[AnonymousFeedback]:
        """In a random order, so that the order says nothing about who wrote what."""
        query = select(RetroFeedbackRow).where(RetroFeedbackRow.retro_id == retro_id)
        async with self._sessions() as session:
            rows = list(await session.scalars(query))
        secrets.SystemRandom().shuffle(rows)
        return [
            AnonymousFeedback(
                feedback_id=row.feedback_id,
                retro_id=row.retro_id,
                category=row.category,
                text=row.text,
            )
            for row in rows
        ]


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

    async def discard(self, retro_id: str) -> None:
        """Delete the unspent tokens of a retrospective that has closed."""
        async with self._sessions.begin() as session:
            await session.execute(delete(RetroTokenRow).where(RetroTokenRow.retro_id == retro_id))

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()
