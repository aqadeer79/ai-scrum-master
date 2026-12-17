"""Workflow nodes that count against the run's step limit."""

import functools
from collections.abc import AsyncGenerator, Callable
from typing import Any

from google.adk.agents.context import Context
from google.adk.workflow import FunctionNode

from scrum_master.llm.budget import current_run

NodeFunction = Callable[[Context, Any], AsyncGenerator[Any, None]]


def node(function: NodeFunction, *, pauses: bool = False) -> FunctionNode:
    """Wrap an async generator. Set `pauses` if it asks a question, so that it runs again, with
    the answer, when the workflow resumes."""

    @functools.wraps(function)
    async def counted(ctx: Context, node_input: Any):
        current_run().count_step()
        async for item in function(ctx, node_input):
            yield item

    return FunctionNode(func=counted, rerun_on_resume=pauses)
