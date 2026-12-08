"""Replay the bakery intake and inspection timeouts through the review controller."""

import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from mock_apis.records import list_premises
from src.controllers.pipeline import run_review
from src.models.domain import Application, PropertyField
from src.models.review import ReviewModels
from src.models.tool_chat import ToolTurn


def lookup(name: str, arguments: dict[str, str]) -> ToolTurn:
    return ToolTurn.model_validate(
        {
            "model": "scripted",
            "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            "message": {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": name,
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(arguments)},
                    }
                ],
            },
        }
    )


def replay(stage: str) -> dict[str, object]:
    downstream = Mock()
    intake = Mock()
    model = Mock()
    attempts: list[str] = []

    def timeout(operation: str) -> None:
        attempts.append(operation)
        trace.get_current_span().add_event(
            "injected timeout", {"operation": operation, "attempt": len(attempts)}
        )
        raise TimeoutError(f"Injected {operation} timeout")

    async def call_tool(name: str, arguments: dict[str, object]):
        if name == "list_premises":
            return Mock(isError=False, structuredContent=list_premises())
        if name == "inspections":
            timeout(name)
        raise AssertionError(name)

    @asynccontextmanager
    async def connection(_url: str):
        yield AsyncMock(call_tool=call_tool)

    intake.complete.side_effect = lambda **_: timeout("intake")
    cutoff = date(2026, 11, 11)
    model.tool_turn.side_effect = [
        lookup("list_premises", {}),
        lookup("inspections", {"premises_id": "B12", "as_of": cutoff.isoformat()}),
    ]
    models = ReviewModels(intake, model, downstream, downstream, downstream)
    submission = (
        Path("examples/uploads/B12-oven-bakery.txt").read_text()
        if stage == "intake"
        else Application(
            "Juniper Oven Bakery", property_details={PropertyField.PREMISES: "B12"}
        )
    )
    with patch("src.providers.evidence_mcp._connect", connection):
        review = run_review(submission, cutoff, models)
    return {
        "injected_stage": stage,
        "attempts": attempts,
        "review": review.model_dump(mode="json"),
        "subsequent_model_calls": len(downstream.mock_calls)
        + (model.tool_turn.call_count if stage == "intake" else 0),
    }


if __name__ == "__main__":
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    for stage in ("intake", "enrichment"):
        exporter.clear()
        output = replay(stage)
        output["spans"] = [
            json.loads(span.to_json()) for span in exporter.get_finished_spans()
        ]
        print(json.dumps(output))
