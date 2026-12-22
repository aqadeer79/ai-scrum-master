"""The live feed behind the agent-activity panel.

Kept in memory, because it is only a view. The audit trail and the stored session events are the
lasting records.
"""

import asyncio
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager

from scrum_master.contracts import (
    ActivityEvent,
    ActivityKind,
    ActivityStatus,
    AuditOutcome,
    ChannelMessage,
    GuardrailAction,
    GuardrailVerdict,
    JiraWriteResult,
    ModelCallRecord,
    StreamEvent,
)
from scrum_master.llm.budget import current_run

KEPT_EVENTS = 300
MAX_WAITING = 1000


class ActivityHub:
    def __init__(self) -> None:
        self._events: dict[str, deque[ActivityEvent]] = defaultdict(
            lambda: deque(maxlen=KEPT_EVENTS)
        )
        self._listeners: dict[str, set[asyncio.Queue[StreamEvent]]] = defaultdict(set)

    def recent(self, team_id: str) -> list[ActivityEvent]:
        """Oldest first."""
        return list(self._events[team_id])

    @contextmanager
    def listen(self, team_id: str) -> Iterator[asyncio.Queue[StreamEvent]]:
        """A queue of everything that happens from now on."""
        queue: asyncio.Queue[StreamEvent] = asyncio.Queue(MAX_WAITING)
        self._listeners[team_id].add(queue)
        try:
            yield queue
        finally:
            self._listeners[team_id].discard(queue)

    def message(self, message: ChannelMessage) -> None:
        self._send(message.team_id, StreamEvent(message=message))

    def add(self, kind: ActivityKind, name: str, **details) -> None:
        """Record something that the current run did."""
        run = current_run()
        event = ActivityEvent(run_id=run.run_id, kind=kind, name=name, **details)
        self._events[run.team_id].append(event)
        self._send(run.team_id, StreamEvent(activity=event))

    def changed(self, team_id: str) -> None:
        """Tell the team's open web apps to load the board and panels again."""
        self._send(team_id, StreamEvent(refresh=True))

    def _send(self, team_id: str, event: StreamEvent) -> None:
        for queue in self._listeners[team_id]:
            if not queue.full():  # A stuck browser loses events. It must not block the agents.
                queue.put_nowait(event)

    # What other parts of the application report

    def agent(self, name: str, duration_ms: int | None) -> None:
        """An agent started (no duration) or finished."""
        status = ActivityStatus.WAITING if duration_ms is None else ActivityStatus.OK
        detail = "started" if duration_ms is None else "finished"
        self.add(ActivityKind.AGENT, name, status=status, detail=detail, duration_ms=duration_ms)

    def tool_call(
        self, tool: str, started: float, result: JiraWriteResult | None, error: str
    ) -> None:
        status, detail = ActivityStatus.OK, ""
        if error or (result and result.outcome is AuditOutcome.FAILED):
            status = ActivityStatus.FAILED
        elif result and result.outcome is AuditOutcome.DENIED:
            status, detail = ActivityStatus.DENIED, f"policy {result.policy.clause_id}"
        elif result and result.policy:
            detail = f"policy {result.policy.clause_id}"
        if result and result.issue_key:
            detail = " · ".join(filter(None, [result.issue_key, detail]))
        duration = round((time.monotonic() - started) * 1000)
        self.add(ActivityKind.TOOL, tool, status=status, detail=detail, duration_ms=duration)

    def model_call(self, record: ModelCallRecord) -> None:
        detail = f"{record.task}, {record.input_tokens + record.output_tokens} tokens"
        if record.fallback_from:
            detail += f", in place of {record.fallback_from}"
        self.add(
            ActivityKind.MODEL,
            record.model,
            status=ActivityStatus.FAILED if record.error else ActivityStatus.OK,
            detail=f"{detail}, {record.error}" if record.error else detail,
            duration_ms=record.latency_ms,
        )

    def guardrail(self, verdict: GuardrailVerdict) -> None:
        stopped = verdict.action in (GuardrailAction.BLOCK, GuardrailAction.ESCALATE)
        self.add(
            ActivityKind.GUARDRAIL,
            verdict.rail,
            status=ActivityStatus.DENIED if stopped else ActivityStatus.OK,
            detail=f"{verdict.stage}: {verdict.action}",
        )
