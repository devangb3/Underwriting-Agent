"""Shared helpers for structured JSON responses in tool-calling adapters."""

import json

from src.models.tool_chat import Message


def schema_instruction(schema_name: str, final_schema: Message) -> str:
    """Format an explicit final-response JSON schema instruction."""
    rendered = json.dumps(final_schema, separators=(",", ":"))
    return (
        f"When you are done calling tools and ready to return the final "
        f"{schema_name} response, reply with ONLY a valid JSON object matching "
        f"this JSON Schema (no markdown fences or surrounding prose):\n{rendered}"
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
