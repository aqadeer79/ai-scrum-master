"""Traces for every run, without content (KTD13, R31).

ADK and the model gateway report spans through OpenTelemetry, and every `start_run` opens a root
span, so each message, report, retrospective analysis, and scheduled job has a trace.
`StoredSpans` keeps only what this module allows: names, models, token counts, costs, timings,
and whether a step failed. Requests, responses, tool arguments, session IDs, span events, and
error messages are dropped, so no trace holds what anyone wrote, and a retrospective's trace
holds no feedback (R14).

OpenTelemetry has one tracer provider per process, so the newest application's store receives
the spans. A server runs one application; tests build one after another.
"""

import asyncio
import logging
import os
import threading
from collections.abc import Iterable
from datetime import UTC, datetime

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.trace import StatusCode

from scrum_master.contracts import ModelCallRecord, SpanRecord
from scrum_master.llm.budget import active_run

logger = logging.getLogger(__name__)

# Standard GenAI attributes that hold names and numbers, never text.
GEN_AI = frozenset(
    {
        "gen_ai.operation.name",
        "gen_ai.agent.name",
        "gen_ai.tool.name",
        "gen_ai.tool.type",
        "gen_ai.request.model",
        "gen_ai.response.model",
        "gen_ai.system",
        "gen_ai.provider.name",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
    }
)
# The gateway copies its content-free call record onto its span (llm/router.py).
GATEWAY = frozenset(f"model.{name}" for name in ModelCallRecord.model_fields)
RUN = frozenset(
    {
        "scrum.run_id",
        "scrum.team_id",
        "scrum.standup_id",
        "scrum.model_calls",
        "scrum.steps",
        "scrum.tokens",
    }
)
ALLOWED = GEN_AI | GATEWAY | RUN
MAX_TEXT = 200
MAX_NAME = 120
Value = str | int | float | bool


def keep(attributes: Iterable[tuple[str, object]]) -> dict[str, Value]:
    """The allowed attributes, with long strings cut short. Lists are dropped: some hold text."""
    kept: dict[str, Value] = {}
    for name, value in attributes:
        if name not in ALLOWED or not isinstance(value, Value):
            continue
        kept[name] = value[:MAX_TEXT] if isinstance(value, str) else value
    return kept


def _moment(nanoseconds: int | None) -> datetime:
    return datetime.fromtimestamp((nanoseconds or 0) / 1e9, UTC)


def to_record(span: ReadableSpan) -> SpanRecord | None:
    """None for a span outside any run."""
    attributes = keep((span.attributes or {}).items())
    run_id = attributes.get("scrum.run_id")
    if not run_id or span.context is None:
        return None
    started, ended = span.start_time or 0, span.end_time or span.start_time or 0
    parent = span.parent
    return SpanRecord(
        trace_id=f"{span.context.trace_id:032x}",
        span_id=f"{span.context.span_id:016x}",
        parent_id=f"{parent.span_id:016x}" if parent else None,
        name=span.name[:MAX_NAME] or "span",
        run_id=str(run_id),
        team_id=str(attributes.get("scrum.team_id", "")),
        started_at=_moment(started),
        duration_ms=max(0, round((ended - started) / 1e6)),
        # Only whether it failed: the description can hold an error message, which can quote text.
        error=span.status.status_code is StatusCode.ERROR,
        attributes=attributes,
    )


class TraceStore:
    """Writes finished spans to the database soon after they end, without slowing the run."""

    def __init__(self, repository) -> None:
        self._repository = repository
        self._pending: list[SpanRecord] = []
        self._lock = threading.Lock()
        self._writing: set[asyncio.Task] = set()

    def add(self, record: SpanRecord) -> None:
        with self._lock:
            self._pending.append(record)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # Not in the event loop: the next flush writes it.
        if not self._writing:
            task = loop.create_task(self.flush())
            self._writing.add(task)
            task.add_done_callback(self._writing.discard)

    async def flush(self) -> None:
        """Write everything that has ended. Tests call this before they read traces."""
        with self._lock:
            records, self._pending = self._pending, []
        if not records:
            return
        try:
            await self._repository.add_many(records)
        except Exception as error:  # A lost trace must never stop the work it describes.
            logger.warning("Could not store %d spans: %s", len(records), type(error).__name__)


class StoredSpans(SpanProcessor):
    def __init__(self) -> None:
        self.store: TraceStore | None = None

    def on_start(self, span: Span, parent_context=None) -> None:
        """Label every span with the run that it belongs to."""
        run = active_run()
        if run is not None:
            span.set_attributes({"scrum.run_id": run.run_id, "scrum.team_id": run.team_id})

    def on_end(self, span: ReadableSpan) -> None:
        if self.store is not None and (record := to_record(span)) is not None:
            self.store.add(record)

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


_processor = StoredSpans()
_installed = False


def install_tracing(store: TraceStore) -> None:
    """Send this process's spans to `store`."""
    global _installed
    # ADK otherwise copies prompts and replies onto its spans. They would be dropped here, but
    # are better never made.
    os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] = "false"
    if not _installed:
        provider = trace.get_tracer_provider()
        if not isinstance(provider, TracerProvider):
            provider = TracerProvider()
            trace.set_tracer_provider(provider)
        provider.add_span_processor(_processor)
        _installed = True
    _processor.store = store
