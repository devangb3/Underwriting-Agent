import json
from contextlib import suppress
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


def _intake_trace_on_success(spans):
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

    return agent, llm


def test_intake_trace_on_success_names_agent_span(spans):
    agent, _ = _intake_trace_on_success(spans)

    assert agent.name == "intake.extract_application"


def test_intake_trace_on_success_parents_model_span(spans):
    agent, llm = _intake_trace_on_success(spans)

    assert llm.parent.span_id == agent.context.span_id


def test_intake_trace_on_success_records_tokens(spans):
    _, llm = _intake_trace_on_success(spans)

    assert llm.attributes["llm.token_count.total"] == 20


def test_intake_trace_on_success_records_cost(spans):
    _, llm = _intake_trace_on_success(spans)

    assert llm.attributes["llm.cost.total"] == 0.1


def _document_trace_on_provider_error(spans):
    model = OpenRouter("fixture")
    document = ModelDocument("intake.pdf", "application/pdf", b"private fixture")
    with (
        patch.object(model, "_request", side_effect=OpenRouterError("unavailable")),
        suppress(OpenRouterError),
    ):
        model.complete_document(
            instructions="extract",
            text="read",
            document=document,
            response_model=ApplicationClaims,
        )

    (span,) = spans.get_finished_spans()

    return span


def test_document_trace_on_provider_error_marks_span_error(spans):
    span = _document_trace_on_provider_error(spans)

    assert span.status.status_code == StatusCode.ERROR


def test_document_trace_on_provider_error_omits_attachment_bytes(
    spans,
):
    span = _document_trace_on_provider_error(spans)

    assert json.loads(span.attributes["input.value"])[1]["content"] == [
        {"type": "text", "text": "read"},
        {"type": "file"},
    ]


def _completion_trace_on_truncation(spans):
    model = OpenRouter("fixture")
    response = {
        "model": "fixture-model",
        "choices": [{"finish_reason": "length", "message": {"content": "partial"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 30, "cost": 0.02},
    }

    with (
        patch.object(model, "_request", return_value=response),
        suppress(OpenRouterError),
    ):
        model.complete_text(instructions="review", text="B12")

    (span,) = spans.get_finished_spans()

    return span


def test_completion_trace_on_truncation_marks_span_error(spans):
    span = _completion_trace_on_truncation(spans)

    assert span.status.status_code == StatusCode.ERROR


def test_completion_trace_on_truncation_records_finish_reason(spans):
    span = _completion_trace_on_truncation(spans)

    assert span.attributes["openrouter.finish_reason"] == "length"


def test_completion_trace_on_truncation_retains_billed_cost(spans):
    span = _completion_trace_on_truncation(spans)

    assert span.attributes["llm.cost.total"] == 0.02


def test_trace_configuration_uses_selected_project_and_endpoint(monkeypatch):
    monkeypatch.setenv("PHOENIX_PROJECT_NAME", "review-test")
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "http://local.example/traces")
    with patch.object(observability, "register") as register:
        observability.configure_tracing()

    register.assert_called_once_with(
        project_name="review-test",
        endpoint="http://local.example/traces",
        batch=True,
        protocol="http/protobuf",
        verbose=False,
    )


def test_span_serializes_domain_values_without_attachment_bytes(spans):
    from datetime import date

    from src.models.schemas import IntakeQuestion

    values = [
        ModelDocument("report.pdf", "application/pdf", b"secret"),
        IntakeQuestion(field="restaurant", text="Name?"),
        date(2026, 11, 11),
    ]
    with observability.tracer.start_as_current_span("case") as span:
        observability.record_value(span, "input", values)

    recorded = spans.get_finished_spans()[0].attributes
    assert json.loads(recorded["input.value"]) == [
        {"filename": "report.pdf", "media_type": "application/pdf"},
        {"field": "restaurant", "text": "Name?"},
        "2026-11-11",
    ]


@pytest.mark.usefixtures("spans")
def test_unsupported_trace_value_reports_type():
    with (
        observability.tracer.start_as_current_span("case") as span,
        pytest.raises(TypeError, match="Unsupported span attribute: set"),
    ):
        observability.record_value(span, "input", {"unsupported"})
