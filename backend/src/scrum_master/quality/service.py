"""Ratings, the operations and quality reports, and promoting failures to the golden set.

Code computes every figure here from stored records. The reports count by task, model, rail,
stand-up, and sprint, never by person: a flagged answer shows the asker's role, not who asked.
"""

import logging
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from scrum_master.agents.deps import AgentDeps
from scrum_master.channels.base import NotAllowedError, NotFoundError
from scrum_master.contracts import (
    FAITHFULNESS_GATE,
    AnswerFeedback,
    AnswerScore,
    ChannelKind,
    ChannelMessage,
    FlaggedAnswer,
    FlagReason,
    GoldenCase,
    GuardrailCount,
    ModelCallRecord,
    ModelTask,
    OperationsReport,
    PromoteRequest,
    QualityReport,
    Rating,
    RatingRequest,
    SenderKind,
    SpanRecord,
    Spend,
    Sprint,
    TaskUsage,
    TeamMember,
)
from scrum_master.db.repositories import (
    AnswerScoreRepository,
    AuditRepository,
    EvalRunRepository,
    FeedbackRepository,
    GoldenCaseRepository,
    ModelCallRepository,
    TraceRepository,
)
from scrum_master.jira_mcp.client import JiraToolError

logger = logging.getLogger(__name__)

MAX_DAYS = 90
SPRINTS_SHOWN = 4
STANDUPS_SHOWN = 10
FLAGGED_SHOWN = 50
GUARDRAIL_BLOCK = "guardrail_block"


def percentile(values: list[int], share: float) -> int:
    if not values:
        return 0
    if len(values) == 1:
        return values[0]
    return round(statistics.quantiles(values, n=100, method="inclusive")[round(share * 100) - 1])


def usage_by_task(calls: list[ModelCallRecord]) -> list[TaskUsage]:
    by_task: dict[str, list[ModelCallRecord]] = defaultdict(list)
    for call in calls:
        by_task[call.task].append(call)
    usage = []
    for task, records in sorted(by_task.items()):
        made = [record for record in records if not record.cache_hit]
        latencies = sorted(record.latency_ms for record in made)
        usage.append(
            TaskUsage(
                task=task,
                calls=len(made),
                errors=sum(record.error is not None for record in made),
                fallbacks=sum(record.fallback_from is not None for record in made),
                cache_hits=len(records) - len(made),
                p50_ms=percentile(latencies, 0.5),
                p95_ms=percentile(latencies, 0.95),
                cost_usd=round(sum(record.cost_usd for record in records), 6),
            )
        )
    return usage


def cache_hit_rate(calls: list[ModelCallRecord]) -> float | None:
    """Of the knowledge answers asked for, the share that the semantic cache gave. An answer
    that took several model calls counts once."""
    answers = [call for call in calls if call.task == ModelTask.KNOWLEDGE_ANSWER]
    hits = sum(call.cache_hit for call in answers)
    fresh = len({call.run_id for call in answers if not call.cache_hit})
    return round(hits / (hits + fresh), 4) if hits + fresh else None


class QualityService:
    def __init__(
        self,
        deps: AgentDeps,
        *,
        feedback: FeedbackRepository,
        scores: AnswerScoreRepository,
        golden: GoldenCaseRepository,
        evaluations: EvalRunRepository,
        model_calls: ModelCallRepository,
        traces: TraceRepository,
        audit_log: AuditRepository,
    ) -> None:
        self._deps = deps
        self._feedback = feedback
        self._scores = scores
        self._golden = golden
        self._evaluations = evaluations
        self._model_calls = model_calls
        self._traces = traces
        self._audit_log = audit_log

    # Ratings

    async def rate(
        self, member: TeamMember, message_id: str, request: RatingRequest
    ) -> AnswerFeedback:
        """Keep a member's thumbs up or down on one of the assistant's messages."""
        message = await self._deps.messages.get(message_id)
        if (
            message is None
            or message.team_id != member.team_id
            or not message.can_see(member.member_id)
            or message.sender is not SenderKind.ASSISTANT
        ):
            raise NotFoundError("There is no such answer.")
        if message.channel is ChannelKind.RETROSPECTIVE:
            # A rating there would tie a member to a retrospective, which stays anonymous.
            raise NotAllowedError("Messages in the retrospective cannot be rated.")
        feedback = AnswerFeedback(
            message_id=message_id,
            member_id=member.member_id,
            rating=request.rating,
            comment=request.comment.strip(),
        )
        await self._feedback.rate(feedback)
        return feedback

    # Reports

    def _since(self, days: int) -> datetime:
        return self._deps.now() - timedelta(days=max(1, min(days, MAX_DAYS)))

    async def _team_calls(self, team_id: str, since: datetime) -> list[ModelCallRecord]:
        return [call for call in await self._model_calls.since(since) if call.team_id == team_id]

    async def operations(self, team_id: str, days: int = 7) -> OperationsReport:
        since = self._since(days)
        calls = await self._team_calls(team_id, since)
        return OperationsReport(
            since=since,
            model_calls=sum(not call.cache_hit for call in calls),
            cost_usd=round(sum(call.cost_usd for call in calls), 6),
            cache_hit_rate=cache_hit_rate(calls),
            tasks=usage_by_task(calls),
            standups=await self._spend_per_standup(calls),
            sprints=await self._spend_per_sprint(team_id, calls),
            traces=await self._traces.runs(team_id, since),
        )

    async def _spend_per_standup(self, calls: list[ModelCallRecord]) -> list[Spend]:
        grouped: dict[str, list[ModelCallRecord]] = defaultdict(list)
        for call in calls:
            if call.standup_id:
                grouped[call.standup_id].append(call)
        spends = []
        for standup_id, records in grouped.items():
            standup = await self._deps.standups.get(standup_id)
            if standup is None:
                continue
            opened = standup.opened_at.astimezone(self._deps.team(standup.team_id).tz)
            label = f"{opened:%a %d %b}" + (
                f", {standup.sprint_name}" if standup.sprint_name else ""
            )
            spends.append(
                Spend(
                    key=standup_id,
                    label=label,
                    started_on=opened.date(),
                    calls=sum(not record.cache_hit for record in records),
                    cost_usd=round(sum(record.cost_usd for record in records), 6),
                )
            )
        return sorted(spends, key=lambda spend: spend.started_on, reverse=True)[:STANDUPS_SHOWN]

    async def _spend_per_sprint(self, team_id: str, calls: list[ModelCallRecord]) -> list[Spend]:
        """Calls on the team's local dates from each sprint's first day to its last."""
        try:
            sprints = await self._deps.sprint_jira.read("list_sprints", list[Sprint], limit=12)
        except JiraToolError as error:
            logger.warning("Cannot read the sprints for their spend: %s", error)
            return []
        tz = self._deps.team(team_id).tz
        latest = sorted(
            (sprint for sprint in sprints if sprint.team_id == team_id),
            key=lambda sprint: sprint.start_date,
        )[-SPRINTS_SHOWN:]
        spends = []
        for sprint in reversed(latest):
            records = [
                call
                for call in calls
                if sprint.start_date <= call.called_at.astimezone(tz).date() <= sprint.end_date
            ]
            spends.append(
                Spend(
                    key=sprint.sprint_id,
                    label=sprint.name,
                    started_on=sprint.start_date,
                    calls=sum(not record.cache_hit for record in records),
                    cost_usd=round(sum(record.cost_usd for record in records), 6),
                )
            )
        return spends

    async def spans(self, team_id: str, run_id: str) -> list[SpanRecord]:
        spans = await self._traces.for_run(run_id)
        if not spans or any(span.team_id != team_id for span in spans):
            raise NotFoundError("There is no such run.")
        return spans

    async def quality(self, team_id: str, days: int = 7) -> QualityReport:
        since = self._since(days)
        members = await self._deps.team_members(team_id)
        feedback = [item for item in await self._feedback.since(since) if item.member_id in members]
        scores = await self._scores.since(team_id, since)
        return QualityReport(
            since=since,
            evaluation=await self._evaluations.latest(),
            knowledge_gate=await self._deps.knowledge.current_gate(),
            rated_up=sum(item.rating is Rating.UP for item in feedback),
            rated_down=sum(item.rating is Rating.DOWN for item in feedback),
            sampled=len(scores),
            faithfulness=(
                round(statistics.fmean(score.score for score in scores), 4) if scores else None
            ),
            guardrails=await self._guardrail_blocks(since, members),
            flagged=await self._flagged(team_id, feedback, scores),
        )

    async def _guardrail_blocks(
        self, since: datetime, members: dict[str, TeamMember]
    ) -> list[GuardrailCount]:
        """Blocked messages by rail and category. Who sent them is not shown."""
        counts: Counter[tuple[str, str]] = Counter()
        for entry in await self._audit_log.since(since):
            if entry.action != GUARDRAIL_BLOCK or entry.requested_by not in members:
                continue
            rail = str(entry.inputs.get("rail", "unknown"))
            categories = entry.inputs.get("categories") or [""]
            for category in categories if isinstance(categories, list) else [categories]:
                counts[rail, str(category)] += 1
        return [
            GuardrailCount(rail=rail, category=category, blocks=blocks)
            for (rail, category), blocks in counts.most_common()
        ]

    async def _flagged(
        self, team_id: str, feedback: list[AnswerFeedback], scores: list[AnswerScore]
    ) -> list[FlaggedAnswer]:
        """Answers rated down, or scored below the faithfulness gate."""
        down = Counter(item.message_id for item in feedback if item.rating is Rating.DOWN)
        found: dict[str, tuple[ChannelMessage, set[FlagReason], AnswerScore | None]] = {}
        for answer_id in down:
            answer = await self._deps.messages.get(answer_id)
            if answer is not None:
                found[answer_id] = (answer, {FlagReason.RATED_DOWN}, None)
        for score in scores:
            if score.score >= FAITHFULNESS_GATE:
                continue
            for answer in await self._deps.messages.of_run(score.question_id):
                if answer.sender is SenderKind.ASSISTANT and answer.citations:
                    _, reasons, _ = found.setdefault(answer.message_id, (answer, set(), None))
                    reasons.add(FlagReason.LOW_FAITHFULNESS)
                    found[answer.message_id] = (answer, reasons, score)
        scored = {score.question_id: score for score in scores}
        promoted = await self._golden.promoted()
        flagged = []
        for answer_id, (answer, reasons, score) in found.items():
            question = await self._question_of(answer)
            if question is None or answer.team_id != team_id or answer.visible_to:
                continue
            asker = await self._deps.members.get(question.member_id or "")
            if asker is None:
                continue
            score = score or scored.get(question.message_id)
            flagged.append(
                FlaggedAnswer(
                    answer_id=answer_id,
                    question_id=question.message_id,
                    question=question.text,
                    answer=answer.text,
                    asked_by_role=asker.role,
                    reasons=tuple(sorted(reasons)),
                    faithfulness=score.score if score else None,
                    rated_down=down[answer_id],
                    promoted=answer_id in promoted,
                    answered_at=answer.sent_at,
                )
            )
        flagged.sort(key=lambda item: item.answered_at, reverse=True)
        return flagged[:FLAGGED_SHOWN]

    async def _question_of(self, answer: ChannelMessage) -> ChannelMessage | None:
        """The member's message that the answer replied to: its run has the message's ID."""
        if answer.sender is not SenderKind.ASSISTANT or not answer.run_id:
            return None
        question = await self._deps.messages.get(answer.run_id)
        if question is None or question.sender is not SenderKind.MEMBER:
            return None
        return question

    # The golden set

    async def promote(
        self, member: TeamMember, answer_id: str, request: PromoteRequest
    ) -> GoldenCase:
        """Turn a failed answer into a knowledge question for the golden set."""
        answer = await self._deps.messages.get(answer_id)
        question = await self._question_of(answer) if answer else None
        if answer is None or question is None or answer.team_id != member.team_id:
            raise NotFoundError("There is no such answer.")
        if answer.channel is ChannelKind.RETROSPECTIVE or answer.visible_to:
            raise NotAllowedError("This answer cannot go into the golden set.")
        asker = await self._deps.members.get(question.member_id or "")
        if asker is None:
            raise NotFoundError("There is no such answer.")
        case = GoldenCase(
            answer_id=answer_id,
            question=question.text,
            role=asker.role,
            passages=tuple(text.strip() for text in request.passages),
            answer=request.answer.strip(),
            promoted_by=member.member_id,
        )
        return await self._golden.add(case)
