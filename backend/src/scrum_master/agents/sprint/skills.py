"""The ADK Skills that guide the report's agents (T52).

Skills live in `prompts/skills/`, in the Agent Skills format that ADK loads. Code loads them,
rather than letting the agents choose, because their rules must always apply: an analyst's
output is structured, without tools to call. The risk skill is loaded only when code found
risks.
"""

from functools import cache
from importlib.resources import files

from google.adk.skills import Skill, load_skill_from_dir

INTERPRETATION = "sprint-report-interpretation"
RISK_FLAGGING = "delivery-risk-flagging"


@cache
def load_skill(name: str) -> Skill:
    return load_skill_from_dir(str(files("scrum_master.prompts").joinpath("skills", name)))


def report_guide(*, with_risks: bool) -> str:
    """The skills' instructions, with the glossary, for a prompt."""
    interpretation = load_skill(INTERPRETATION)
    parts = [
        interpretation.instructions.strip(),
        str(interpretation.resources.get_reference("glossary.md")).strip(),
    ]
    if with_risks:
        parts.append(load_skill(RISK_FLAGGING).instructions.strip())
    return "\n\n".join(parts)
