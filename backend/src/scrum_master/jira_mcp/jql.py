"""A small, safe subset of JQL.

Queries can come from a model, so they are parsed into known clauses and never passed through
to Jira as text. That keeps every search inside the project and lets the offline board run the
same queries.
"""

import re
from datetime import date
from enum import StrEnum
from typing import Self

from pydantic import model_validator

from scrum_master.contracts import Contract, NonEmptyStr, TicketStatus, TicketType

HELP = (
    "Supported: clauses joined by AND, such as type = Defect, status != Done, "
    'status IN ("In Test", Done), assignee = ali, sprint = sprint-14, key = SCRUM-1, '
    'created >= 2026-12-01, and text ~ "redis timeout".'
)


class JqlError(ValueError):
    """The query is outside the supported subset."""

    def __init__(self, problem: str) -> None:
        super().__init__(f"{problem}. {HELP}")


class JqlField(StrEnum):
    KEY = "key"
    TYPE = "type"
    STATUS = "status"
    ASSIGNEE = "assignee"
    SPRINT = "sprint"
    CREATED = "created"
    TEXT = "text"


class Clause(Contract):
    field: JqlField
    operator: NonEmptyStr
    values: tuple[NonEmptyStr, ...]

    @model_validator(mode="after")
    def _operator_fits_field(self) -> Self:
        allowed = {JqlField.CREATED: {">=", "<=", "=", ">", "<"}, JqlField.TEXT: {"~"}}
        if self.operator not in allowed.get(self.field, {"=", "!=", "in", "not in"}):
            raise ValueError(f"{self.field} does not support {self.operator}")
        return self


class Query(Contract):
    clauses: tuple[Clause, ...] = ()


_TOKEN = re.compile(
    r"""\s*(?:
        "(?P<double>(?:[^"\\]|\\.)*)" | '(?P<single>(?:[^'\\]|\\.)*)'
        | (?P<symbol>!=|>=|<=|[=~<>(),]) | (?P<word>[\w.-]+)
    )""",
    re.VERBOSE,
)
_FIELD_NAMES = {"issuekey": "key", "issue": "key", "issuetype": "type"}
_TYPE_NAMES = {"bug": TicketType.DEFECT}


def parse_jql(jql: str, project_key: str) -> Query:
    """Parse the query. Ordering is ignored, and any other project is refused."""
    tokens = _tokenize(re.split(r"(?i)\border\s+by\b(?=[^\"']*$)", jql)[0])
    clauses: list[Clause] = []
    while tokens:
        if clause := _read_clause(tokens, project_key):
            clauses.append(clause)
        if tokens and _take_word(tokens) != "and":
            raise JqlError("Clauses must be joined by AND")
        elif not tokens and jql.rstrip().lower().endswith(" and"):
            raise JqlError("The query ends with AND")
    return Query(clauses=tuple(clauses))


def _tokenize(text: str) -> list[tuple[str, str]]:
    tokens, position, text = [], 0, text.rstrip()
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            raise JqlError(f"Cannot read the query at character {position + 1}")
        kind, value = match.lastgroup, match.group(match.lastgroup)
        if kind in ("double", "single"):
            value, kind = re.sub(r"\\(.)", r"\1", value), "string"
        tokens.append((kind, value))
        position = match.end()
    return tokens


def _read_clause(tokens: list[tuple[str, str]], project_key: str) -> Clause | None:
    name = _take_word(tokens)
    name = _FIELD_NAMES.get(name, name)
    operator = _take(tokens)[1].lower()
    if operator == "not":
        operator = f"not {_take_word(tokens)}"
    values = _read_list(tokens) if operator in ("in", "not in") else (_take_value(tokens),)
    if name == "project":
        if operator not in ("=", "in") or any(v.upper() != project_key for v in values):
            raise JqlError(f"Only project {project_key} can be searched")
        return None
    if name not in set(JqlField):
        raise JqlError(f"Unknown field {name}")
    field = JqlField(name)
    try:
        values = tuple(_normalize(field, value) for value in values)
        return Clause(field=field, operator=operator, values=values)
    except ValueError as error:
        raise JqlError(f"Cannot use {name} {operator} {', '.join(values)}") from error


def _normalize(field: JqlField, value: str) -> str:
    match field:
        case JqlField.TYPE:
            return _TYPE_NAMES.get(value.lower()) or TicketType(value.lower())
        case JqlField.STATUS:
            by_name = {status.casefold(): status for status in TicketStatus}
            if value.casefold() not in by_name:
                raise ValueError(value)
            return by_name[value.casefold()]
        case JqlField.CREATED:
            return date.fromisoformat(value).isoformat()
        case JqlField.KEY:
            if not re.fullmatch(r"[A-Z][A-Z0-9]+-[1-9][0-9]*", value.upper()):
                raise ValueError(value)
            return value.upper()
    return value


def _read_list(tokens: list[tuple[str, str]]) -> tuple[str, ...]:
    if _take(tokens) != ("symbol", "("):
        raise JqlError("IN needs a list in brackets")
    values = [_take_value(tokens)]
    while (following := _take(tokens)) == ("symbol", ","):
        values.append(_take_value(tokens))
    if following != ("symbol", ")"):
        raise JqlError("The list is not closed")
    return tuple(values)


def _take(tokens: list[tuple[str, str]]) -> tuple[str, str]:
    if not tokens:
        raise JqlError("The query ends too early")
    return tokens.pop(0)


def _take_word(tokens: list[tuple[str, str]]) -> str:
    kind, value = _take(tokens)
    if kind != "word":
        raise JqlError(f"Did not expect {value!r}")
    return value.lower()


def _take_value(tokens: list[tuple[str, str]]) -> str:
    kind, value = _take(tokens)
    if kind == "symbol" or not value.strip():
        raise JqlError("A value is missing")
    return value
