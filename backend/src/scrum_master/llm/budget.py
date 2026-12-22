"""Per-run limits. Every model call and workflow step counts against the current run."""

import json
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any, TypeVar

from opentelemetry import trace

from scrum_master.config.settings import BudgetSettings
from scrum_master.contracts import new_id

MAX_IDENTICAL_CALLS = 3
tracer = trace.get_tracer(__name__)
ErrorT = TypeVar("ErrorT", bound=BaseException)


class CircuitBreakerError(Exception):
    """The run must stop, and the Scrum Master must hear about it."""

    def __init__(self, rail: str, reason: str) -> None:
        super().__init__(reason)
        self.rail = rail
        self.reason = reason


def find_cause(error: BaseException | None, kind: type[ErrorT]) -> ErrorT | None:
    """Look inside an error, because ADK wraps whatever a plugin or node raises. A node that an
    agent ran keeps the original in `error`, with no cause. Each error is looked at once, since
    the links can form a loop."""
    waiting, seen = [error], set()
    while waiting:
        error = waiting.pop(0)
        if error is None or id(error) in seen:
            continue
        seen.add(id(error))
        if isinstance(error, kind):
            return error
        if isinstance(error, BaseExceptionGroup):
            waiting += error.exceptions
        wrapped = getattr(error, "error", None)
        if isinstance(wrapped, BaseException):
            waiting.append(wrapped)
        waiting += [error.__cause__, error.__context__]
    return None


@dataclass
class Run:
    """One message or job, from start to finish."""

    budget: BudgetSettings = field(default_factory=BudgetSettings)
    run_id: str = field(default_factory=new_id)
    team_id: str = ""
    standup_id: str = ""
    model_calls: int = 0
    steps: int = 0
    tokens: int = 0
    input_tokens: int = 0  # Of `tokens`: what the models read, and what they wrote.
    output_tokens: int = 0
    tool_calls: Counter[str] = field(default_factory=Counter)

    def raise_limits(self, budget: BudgetSettings) -> None:
        """Allow more for work that code knows needs it, such as a sprint report. Limits never
        go down."""
        self.budget = BudgetSettings(
            max_model_calls=max(self.budget.max_model_calls, budget.max_model_calls),
            max_graph_steps=max(self.budget.max_graph_steps, budget.max_graph_steps),
            max_tokens=max(self.budget.max_tokens, budget.max_tokens),
        )

    def count_model_call(self) -> None:
        self.model_calls += 1
        if self.model_calls > self.budget.max_model_calls:
            raise CircuitBreakerError(
                "model_call_limit", f"more than {self.budget.max_model_calls} model calls"
            )

    def count_step(self) -> None:
        self.steps += 1
        if self.steps > self.budget.max_graph_steps:
            raise CircuitBreakerError(
                "step_limit", f"more than {self.budget.max_graph_steps} workflow steps"
            )

    def count_tokens(self, input_tokens: int, output_tokens: int = 0) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.tokens += input_tokens + output_tokens
        if self.tokens > self.budget.max_tokens:
            raise CircuitBreakerError("token_limit", f"more than {self.budget.max_tokens} tokens")

    def count_tool_call(self, tool: str, arguments: Mapping[str, Any]) -> None:
        """Stop a model that keeps making the same call and expecting something else."""
        call = sha256(json.dumps([tool, arguments], sort_keys=True, default=str).encode())
        self.tool_calls[call.hexdigest()] += 1
        if self.tool_calls[call.hexdigest()] > MAX_IDENTICAL_CALLS:
            raise CircuitBreakerError(
                "repeated_call",
                f"{tool} was called more than {MAX_IDENTICAL_CALLS} times with the same arguments",
            )


_current: ContextVar[Run | None] = ContextVar("current_run", default=None)


def current_run() -> Run:
    """The active run, or a new one with default limits for a call made outside any run."""
    return _current.get() or Run()


def active_run() -> Run | None:
    return _current.get()


@contextmanager
def start_run(
    budget: BudgetSettings, run_id: str | None = None, team_id: str = "", name: str = "run"
) -> Iterator[Run]:
    """Everything inside counts against one budget and belongs to one trace, whose root span
    is called `name`."""
    run = Run(budget=budget, run_id=run_id or new_id(), team_id=team_id)
    token = _current.set(run)
    try:
        with tracer.start_as_current_span(name) as span:
            try:
                yield run
            finally:
                span.set_attributes(
                    {
                        "scrum.standup_id": run.standup_id,
                        "scrum.model_calls": run.model_calls,
                        "scrum.steps": run.steps,
                        "scrum.tokens": run.tokens,
                    }
                )
    finally:
        _current.reset(token)
