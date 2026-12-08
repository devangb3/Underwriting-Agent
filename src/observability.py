"""Phoenix export and OpenInference spans shared by the underwriting agents."""

import json
import logging
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import date
from functools import wraps
from inspect import signature
from traceback import format_tb

from opentelemetry import trace
from phoenix.otel import register
from pydantic import BaseModel

from src.models.language_model import ModelDocument
from src.models.tool_chat import Message, ToolCall

tracer = trace.get_tracer("underwriting")
logger = logging.getLogger(__name__)


def log_failure(operation: str, exc: Exception, case_id: str = "-") -> None:
    """Record stack locations without logging exception messages or local values."""
    logger.error(
        "%s failed case_id=%s exception=%s\n%s",
        operation,
        case_id,
        type(exc).__name__,
        "".join(format_tb(exc.__traceback__)),
    )


def configure_tracing() -> None:
    try:
        _register_tracing()
    except Exception as exc:
        log_failure("configure tracing", exc)


def _register_tracing() -> None:
    register(
        project_name=os.getenv("PHOENIX_PROJECT_NAME", "underwriting-agent"),
        endpoint=os.getenv(
            "PHOENIX_COLLECTOR_ENDPOINT", "http://127.0.0.1:6006/v1/traces"
        ),
        protocol="http/protobuf",
        batch=True,
        verbose=False,
    )


def _json_value(value: object) -> object:
    if isinstance(value, ModelDocument):
        return {"filename": value.filename, "media_type": value.media_type}
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Unsupported span attribute: {type(value).__name__}")


def record_value(span: trace.Span, key: str, value: object) -> None:
    if os.getenv("UNDERWRITING_TRACE_PAYLOADS") != "1":
        return
    try:
        if span.is_recording():
            span.set_attribute(f"{key}.value", json.dumps(value, default=_json_value))
            span.set_attribute(f"{key}.mime_type", "application/json")
    except Exception as exc:
        log_failure("record trace payload", exc)


def observed[**P, R](
    name: str, kind: str, *inputs: str
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Capture selected domain inputs, the result, and errors at a stage boundary."""

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        parameters = signature(function)

        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
            with tracer.start_as_current_span(
                name, attributes={"openinference.span.kind": kind}
            ) as span:
                if span.is_recording():
                    bound = parameters.bind(*args, **kwargs).arguments
                    record_value(
                        span,
                        "input",
                        {key: bound[key] for key in inputs if key in bound},
                    )
                result = function(*args, **kwargs)
                record_value(span, "output", result)
                return result

        return wrapped

    return decorate


@contextmanager
def tool_span(call: ToolCall) -> Generator[trace.Span, None, None]:
    name = call.function.name
    with tracer.start_as_current_span(
        name, attributes={"openinference.span.kind": "TOOL", "tool.name": name}
    ) as span:
        record_value(span, "input", call.function.arguments)
        yield span


@contextmanager
def model_span(
    model: str, messages: list[Message]
) -> Generator[trace.Span, None, None]:
    with tracer.start_as_current_span(
        "OpenRouter.chat",
        attributes={"openinference.span.kind": "LLM", "llm.model_name": model},
    ) as span:
        if span.is_recording():
            # Multimodal requests contain base64 uploads. Keep the text and attachment type.
            safe_messages = []
            for message in messages:
                content = message.get("content")
                if isinstance(content, list):
                    content = [
                        part
                        if not isinstance(part, dict) or part.get("type") == "text"
                        else {"type": part.get("type")}
                        for part in content
                    ]
                    message = {**message, "content": content}
                safe_messages.append(message)
            record_value(span, "input", safe_messages)
        yield span


def record_model_response(span: trace.Span, body: object) -> None:
    """Capture provider usage even when a truncated response fails validation."""
    if not span.is_recording() or not isinstance(body, dict):
        return
    model = body.get("model")
    if isinstance(model, str):
        span.set_attribute("llm.model_name", model)
    choices = body.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        record_value(span, "output", choices[0].get("message"))
        reason = choices[0].get("finish_reason")
        if isinstance(reason, str):
            span.set_attribute("openrouter.finish_reason", reason)
    usage = body.get("usage")
    if isinstance(usage, dict):
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        if type(prompt) is int and type(completion) is int:
            span.set_attribute("llm.token_count.prompt", prompt)
            span.set_attribute("llm.token_count.completion", completion)
            span.set_attribute("llm.token_count.total", prompt + completion)
        cost = usage.get("cost")
        if type(cost) in (float, int):
            span.set_attribute("llm.cost.total", cost)
