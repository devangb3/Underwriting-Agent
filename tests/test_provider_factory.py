"""Unit tests for the ToolModel provider factory and tracing toggle."""

from unittest.mock import Mock

import pytest

from src import observability
from src.models.tool_chat import AssistantMessage, Message, ToolTurn, Usage
from src.providers.factory import ProviderError, create_tool_model


class _StubModel:
    def __init__(self, name: str) -> None:
        self.name = name

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        return ToolTurn(
            message=AssistantMessage(role="assistant", content="{}"),
            model=self.name,
            usage=Usage(prompt_tokens=1, completion_tokens=1),
        )


def test_create_tool_model_selects_explicit_provider() -> None:
    bedrock_stub = _StubModel("bedrock")
    registry = {
        "bedrock": lambda: bedrock_stub,
        "ollama": lambda: _StubModel("ollama"),
    }

    selected = create_tool_model("bedrock", registry=registry)

    assert selected is bedrock_stub


def test_create_tool_model_reads_model_provider_env_when_omitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama_stub = _StubModel("ollama")
    registry = {
        "bedrock": lambda: _StubModel("bedrock"),
        "ollama": lambda: ollama_stub,
    }
    monkeypatch.setenv("MODEL_PROVIDER", "  OLLAMA ")

    selected = create_tool_model(registry=registry)

    assert selected is ollama_stub


def test_create_tool_model_rejects_unknown_provider() -> None:
    registry = {"bedrock": lambda: _StubModel("bedrock")}

    with pytest.raises(ProviderError, match="Unknown model provider 'unknown'"):
        create_tool_model("unknown", registry=registry)


def test_configure_tracing_skips_registration_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register = Mock()
    monkeypatch.setenv("DISABLE_TRACING", "1")
    monkeypatch.setattr(observability, "register", register)

    observability.configure_tracing()

    register.assert_not_called()
