"""Unit tests for the FallbackToolModel wrapper."""

import pytest

from src.models.language_model import ModelError
from src.models.tool_chat import AssistantMessage, Message, ToolTurn, Usage
from src.providers.fallback import FallbackToolModel, ModelFailure, report_to_stderr

MESSAGES: list[Message] = [{"role": "user", "content": "Score B12."}]
TOOLS: list[Message] = [{"type": "function", "function": {"name": "get_records"}}]
SCHEMA: Message = {"type": "object"}


def _turn(model: str) -> ToolTurn:
    return ToolTurn(
        message=AssistantMessage(role="assistant", content='{"status":"ok"}'),
        model=model,
        usage=Usage(prompt_tokens=10, completion_tokens=5),
    )


class _SucceedingModel:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[tuple[list[Message], list[Message], Message, str]] = []

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        self.calls.append((messages, tools, final_schema, schema_name))
        return _turn(self.name)


class _FailingModel:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        raise self.error


class _RecordingReporter:
    def __init__(self) -> None:
        self.errors: list[ModelFailure] = []

    def __call__(self, error: ModelFailure) -> None:
        self.errors.append(error)


def test_tool_turn_returns_primary_turn_when_primary_succeeds() -> None:
    model = FallbackToolModel(_SucceedingModel("primary"), _SucceedingModel("backup"))

    turn = model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")

    assert turn.model == "primary"


def test_tool_turn_skips_fallback_when_primary_succeeds() -> None:
    fallback = _SucceedingModel("backup")
    model = FallbackToolModel(_SucceedingModel("primary"), fallback)

    model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")

    assert fallback.calls == []


def test_tool_turn_returns_fallback_turn_when_primary_raises_model_error() -> None:
    model = FallbackToolModel(
        _FailingModel(ModelError("ThrottlingException")),
        _SucceedingModel("backup"),
        on_fallback=_RecordingReporter(),
    )

    turn = model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")

    assert turn.model == "backup"


def test_tool_turn_returns_fallback_turn_when_primary_times_out() -> None:
    model = FallbackToolModel(
        _FailingModel(TimeoutError("read timed out")),
        _SucceedingModel("backup"),
        on_fallback=_RecordingReporter(),
    )

    turn = model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")

    assert turn.model == "backup"


def test_tool_turn_sends_same_request_to_fallback() -> None:
    fallback = _SucceedingModel("backup")
    model = FallbackToolModel(
        _FailingModel(ModelError("ThrottlingException")),
        fallback,
        on_fallback=_RecordingReporter(),
    )

    model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")

    assert fallback.calls == [(MESSAGES, TOOLS, SCHEMA, "risk_findings")]


def test_tool_turn_reports_primary_error_before_falling_back() -> None:
    primary_error = ModelError("ThrottlingException")
    reporter = _RecordingReporter()
    model = FallbackToolModel(
        _FailingModel(primary_error),
        _SucceedingModel("backup"),
        on_fallback=reporter,
    )

    model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")

    assert reporter.errors == [primary_error]


def test_tool_turn_raises_fallback_error_when_both_models_fail() -> None:
    model = FallbackToolModel(
        _FailingModel(ModelError("primary down")),
        _FailingModel(ModelError("fallback down")),
        on_fallback=_RecordingReporter(),
    )

    with pytest.raises(ModelError, match="fallback down"):
        model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")


def test_tool_turn_propagates_unexpected_primary_error_without_fallback() -> None:
    fallback = _SucceedingModel("backup")
    model = FallbackToolModel(
        _FailingModel(KeyError("bug")),
        fallback,
        on_fallback=_RecordingReporter(),
    )

    with pytest.raises(KeyError):
        model.tool_turn(MESSAGES, TOOLS, SCHEMA, "risk_findings")


def test_report_to_stderr_names_primary_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    error = ModelError("ThrottlingException")

    report_to_stderr(error)

    assert "ThrottlingException" in capsys.readouterr().err
