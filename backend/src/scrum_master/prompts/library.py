"""Load and render prompt templates."""

import re
from functools import lru_cache
from importlib.resources import files
from typing import Annotated, Literal

import yaml
from langchain_core.messages import BaseMessage
from langchain_core.prompts import ChatPromptTemplate
from pydantic import Field, StringConstraints

from scrum_master.contracts import Contract, NonEmptyStr

TRUSTED = "trusted"
_TAG_LIKE = re.compile(r"<(?=\s*/?\s*untrusted_)", re.IGNORECASE)


class PromptError(ValueError):
    """A template, or the values given to it, do not match its declaration."""


class _Message(Contract):
    role: Literal["system", "human", "ai"]
    content: NonEmptyStr


class _PromptFile(Contract):
    description: NonEmptyStr
    include: tuple[NonEmptyStr, ...] = ()
    variables: dict[
        str, Annotated[str, StringConstraints(pattern=r"^(trusted|untrusted_[a-z_]+)$")]
    ] = Field(default_factory=dict)
    messages: Annotated[tuple[_Message, ...], Field(min_length=1)]


class Prompt:
    def __init__(self, name: str, version: int, source: _PromptFile, preamble: str = "") -> None:
        self.name = name
        self.version = version
        self.variables = source.variables
        messages = [(message.role, message.content) for message in source.messages]
        if preamble:
            # Shared text is literal, so its braces are not variables.
            literal = preamble.replace("{", "{{").replace("}", "}}")
            if messages[0][0] == "system":
                messages[0] = ("system", f"{literal}\n\n{messages[0][1]}")
            else:
                messages.insert(0, ("system", literal))
        self.template = ChatPromptTemplate.from_messages(messages)
        self._require_exactly(set(self.template.input_variables), "template uses")

    def render(self, **values: str) -> list[BaseMessage]:
        """Fill the template, wrapping untrusted values in their tags.

        Use this rather than `template`, which does no wrapping.
        """
        self._require_exactly(set(values), "caller passed")
        return self.template.format_messages(
            **{name: self._wrap(name, value) for name, value in values.items()}
        )

    def _wrap(self, name: str, value: str) -> str:
        tag = self.variables[name]
        if tag == TRUSTED:
            return value
        # Escape look-alike tags so the value cannot close its own wrapper.
        return f"<{tag}>\n{_TAG_LIKE.sub('&lt;', value)}\n</{tag}>"

    def _require_exactly(self, actual: set[str], subject: str) -> None:
        declared = set(self.variables)
        if actual != declared:
            raise PromptError(
                f"{self.name} v{self.version}: {subject} {sorted(actual)}, "
                f"but the declared variables are {sorted(declared)}"
            )


@lru_cache
def load_prompt(name: str, version: int) -> Prompt:
    root = files("scrum_master.prompts")
    text = root.joinpath("templates", name, f"v{version}.yaml").read_text(encoding="utf-8")
    source = _PromptFile.model_validate(yaml.safe_load(text))
    preamble = "\n\n".join(
        root.joinpath("shared", f"{part}.txt").read_text(encoding="utf-8").strip()
        for part in source.include
    )
    return Prompt(name, version, source, preamble)
