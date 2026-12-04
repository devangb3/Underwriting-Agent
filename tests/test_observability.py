import json
from unittest.mock import patch

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from src import observability
from src.agents.intake.agent import extract_application
from src.models.language_model import ModelDocument
from src.models.schemas import ApplicationClaims
from src.providers.openrouter import OpenRouter, OpenRouterError


@pytest.fixture
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(observability, "tracer", provider.get_tracer("test"))
    yield exporter
    provider.shutdown()


def test_intake_exports_model_usage_under_agent(spans):
    model = OpenRouter("fixture")
    response = {
        "model": "fixture-model",
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "cost": 0.1},
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "restaurant": "Bakery",
                            "reported_repair": None,
                            "incidents": [],
                            "property_details": [],
                        }
                    )
                },
            }
        ],
    }

    with patch.object(model, "_request", return_value=response):
        extract_application("Bakery", model)

    llm, agent = spans.get_finished_spans()
    assert (
        agent.name,
        llm.parent.span_id,
        llm.attributes["llm.token_count.total"],
        llm.attributes["llm.cost.total"],
    ) == ("intake.extract_application", agent.context.span_id, 20, 0.1)


def test_failed_document_call_records_error_and_omits_binary(spans):
    model = OpenRouter("fixture")
    document = ModelDocument("intake.pdf", "application/pdf", b"private fixture")
    with (
        patch.object(model, "_request", side_effect=OpenRouterError("unavailable")),
        pytest.raises(OpenRouterError),
    ):
        model.complete_document(
            instructions="extract",
            text="read",
            document=document,
            response_model=ApplicationClaims,
        )

    (span,) = spans.get_finished_spans()
    assert (
        span.status.status_code,
        json.loads(span.attributes["input.value"])[1]["content"],
    ) == (StatusCode.ERROR, [{"type": "text", "text": "read"}, {"type": "file"}])


def test_rejected_completion_retains_billed_usage(spans):
    model = OpenRouter("fixture")
    response = {
        "model": "fixture-model",
        "choices": [{"finish_reason": "length", "message": {"content": "partial"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 30, "cost": 0.02},
    }

    with (
        patch.object(model, "_request", return_value=response),
        pytest.raises(OpenRouterError),
    ):
        model.complete_text(instructions="review", text="B12")

    (span,) = spans.get_finished_spans()
    assert (
        span.status.status_code,
        span.attributes["openrouter.finish_reason"],
        span.attributes["llm.cost.total"],
    ) == (StatusCode.ERROR, "length", 0.02)
