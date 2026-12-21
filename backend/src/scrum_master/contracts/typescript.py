"""Generate the frontend's TypeScript types from the Pydantic contracts.

Run `uv run python -m scrum_master.contracts.typescript` after changing a contract.
"""

import json
from pathlib import Path
from typing import Any

from pydantic.json_schema import models_json_schema

from scrum_master import contracts
from scrum_master.config.paths import REPO_ROOT

OUTPUT = REPO_ROOT / "frontend" / "src" / "contracts" / "index.ts"
HEADER = """\
// Generated from backend/src/scrum_master/contracts. Do not edit.
// Regenerate: cd backend && uv run python -m scrum_master.contracts.typescript

export type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };
"""


def _models() -> list[type[contracts.Contract]]:
    exported = (getattr(contracts, name) for name in contracts.__all__)
    return [
        item
        for item in exported
        if isinstance(item, type)
        and issubclass(item, contracts.Contract)
        and item is not contracts.Contract
    ]


def _type(schema: dict[str, Any]) -> str:
    if "$ref" in schema:
        return schema["$ref"].rsplit("/", 1)[-1]
    if "anyOf" in schema:
        return " | ".join(_type(option) for option in schema["anyOf"])
    if "enum" in schema:
        return " | ".join(json.dumps(value) for value in schema["enum"])
    match schema.get("type"):
        case "string":
            return "string"
        case "integer" | "number":
            return "number"
        case "boolean":
            return "boolean"
        case "null":
            return "null"
        case "array":
            return f"Array<{_type(schema['items'])}>"
        case "object":
            # A dict whose keys have a pattern, such as ticket keys, has no additionalProperties.
            values = schema.get("additionalProperties") or next(
                iter(schema["patternProperties"].values())
            )
            return f"Record<string, {_type(values)}>"
    raise ValueError(f"no TypeScript mapping for {schema}")


def render() -> str:
    # Serialization mode: the types describe what the API sends, where defaults are filled in.
    _, schema = models_json_schema([(model, "serialization") for model in _models()])
    blocks = [HEADER]
    for name, definition in sorted(schema["$defs"].items()):
        if name == "JsonValue":
            continue
        if "properties" not in definition:
            blocks.append(f"export type {name} = {_type(definition)};\n")
            continue
        fields = "".join(
            f"  {field}: {_type(spec)};\n" for field, spec in definition["properties"].items()
        )
        blocks.append(f"export interface {name} {{\n{fields}}}\n")
    return "\n".join(blocks)


def write(path: Path = OUTPUT) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(), encoding="utf-8")


if __name__ == "__main__":
    write()
