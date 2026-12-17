"""Per-run limits. Every model call and workflow step counts against the current run."""

import json
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any, TypeVar

from scrum_master.config.settings import BudgetSettings
from scrum_master.contracts import new_id

MAX_IDENTICAL_CALLS = 3
ErrorT = TypeVar("ErrorT", bound=BaseException)


class CircuitBreakerError(Exception):
    """The run must stop, and the Scrum Master must hear about it."""

    def __init__(self, rail: str, reason: str) -> None:
        super().__init__(reason)
        self.rail = rail
        self.reason = reason


def find_cause(error: BaseException | None, kind: type[ErrorT]) -> ErrorT | None:
    """Look inside an error, because ADK wraps whatever a plugin or node raises."""
    while error is not None and not isinstance(error, kind):
        if isinstance(error, BaseExceptionGroup):
            return next(filter(None, (find_cause(e, kind) for e in error.exceptions)), None)
        error = error.__cause__ or error.__context__
    return error


@dataclass
class Run:
    """One message or job, from start to finish."""

    budget: BudgetSettings = field(default_factory=BudgetSettings)
    run_id: str = field(default_factory=new_id)
    team_id: str = ""
    model_calls: int = 0
    steps: int = 0
    tokens: int = 0
    tool_calls: Counter[str] = field(default_factory=Counter)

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

    def count_tokens(self, tokens: int) -> None:
        self.tokens += tokens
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


@contextmanager
def start_run(
    budget: BudgetSettings, run_id: str | None = None, team_id: str = ""
) -> Iterator[Run]:
    run = Run(budget=budget, run_id=run_id or new_id(), team_id=team_id)
    token = _current.set(run)
    try:
        yield run
    finally:
        _current.reset(token)
