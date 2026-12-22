"""Mermaid diagrams drawn from a workflow's own edges, so they cannot drift from the code (T55).

Run `uv run python -m scrum_master.agents.diagrams` to write them to `docs/diagrams/`. A test
fails when they are out of date.
"""

import re
from pathlib import Path
from typing import cast

from google.adk import Workflow
from google.adk.workflow import FunctionNode, JoinNode

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.sprint.workflow import build_sprint_report_workflow
from scrum_master.config.paths import REPO_ROOT

MODULE = "scrum_master.agents.diagrams"
DIAGRAM_DIR = REPO_ROOT / "docs" / "diagrams"
START = "__START__"


def mermaid(workflow: Workflow) -> str:
    """A flowchart of the workflow. Rounded nodes call an agent; the diamond waits for all of
    its inputs; labels are routes."""
    lines = ["flowchart TD"]
    shown: set[str] = set()
    for edge in workflow.graph.edges:
        source, target = edge.from_node, edge.to_node
        label = f"|{edge.route}|" if edge.route else ""
        lines.append(f"    {_node(source, shown)} -->{label} {_node(target, shown)}")
    return "\n".join(lines)


def _node(node, shown: set[str]) -> str:
    key = re.sub(r"\W", "_", node.name)
    if key in shown:
        return key
    shown.add(key)
    if node.name == START:
        return f"{key}((start))"
    if isinstance(node, JoinNode):
        return f"{key}{{{{{node.name}}}}}"
    if isinstance(node, FunctionNode) and node.rerun_on_resume:
        return f"{key}([{node.name}])"
    return f"{key}[{node.name}]"


def render_all() -> dict[Path, str]:
    # Building a workflow only wires its nodes, so it needs no dependencies yet.
    sprint = build_sprint_report_workflow(cast(AgentDeps, None))
    text = f"""# Sprint intelligence workflow

Generated from the workflow's edges by `{MODULE}`. Do not edit it by hand.

Code computes the four metric groups at the same time. Each analyst (rounded) explains one
group, `gather` waits for all four, and the report writer's draft is checked by code. A draft
that fails is written again, at most three times, before code writes the summary itself.

```mermaid
{mermaid(sprint)}
```
"""
    return {DIAGRAM_DIR / f"{sprint.name}.md": text}


def write_all() -> None:
    for path, text in render_all().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    write_all()
