"""Shared helpers for structured JSON responses in tool-calling adapters."""

import json
from importlib.resources import files

from src.models.tool_chat import Message


def schema_instruction(schema_name: str, final_schema: Message) -> str:
    """Format an explicit final-response JSON schema instruction."""
    template = (
        files("src.agents.risk_scoring")
        .joinpath("prompts", "final_response.txt")
        .read_text(encoding="utf-8")
    )
    return template.rstrip().format(
        schema_name=schema_name,
        schema_json=json.dumps(final_schema, separators=(",", ":")),
    )


def strip_json_fence(text: str) -> str:
    """Remove a single outer Markdown code fence if a model wrapped its JSON."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return stripped
