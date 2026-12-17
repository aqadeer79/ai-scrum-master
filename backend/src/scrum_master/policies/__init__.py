"""Versioned transition policy. Its evaluation arrives with U2."""

from importlib.resources import files

from scrum_master.contracts import TransitionPolicy


def load_transition_policy(version: str = "1") -> TransitionPolicy:
    source = files(__name__).joinpath(f"transitions.v{version}.json")
    return TransitionPolicy.model_validate_json(source.read_text(encoding="utf-8"))
