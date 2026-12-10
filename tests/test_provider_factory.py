"""Unit tests for the ToolModel provider factory and tracing toggle."""

from unittest.mock import Mock

import pytest

from src import observability
from src.models.tool_chat import AssistantMessage, Message, ToolTurn, Usage
from src.providers.bedrock import Bedrock
from src.providers.factory import (
    FALLBACK_MAX_TOKENS,
    PROVIDERS,
    ProviderError,
    bedrock_from_env,
    create_tool_model,
)
from src.providers.fallback import FallbackToolModel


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


@pytest.fixture
def bedrock_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setenv("BEDROCK_MODEL_ID", "us.openai.gpt-6.2-sol")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.delenv("BEDROCK_FALLBACK_MODEL_ID", raising=False)
    monkeypatch.delenv("BEDROCK_FALLBACK_REASONING_EFFORT", raising=False)
    monkeypatch.setattr("src.providers.bedrock.boto3.client", lambda *a, **kw: Mock())
    return monkeypatch


def test_bedrock_provider_is_built_by_bedrock_from_env() -> None:
    builder = PROVIDERS["bedrock"]

    assert builder is bedrock_from_env


def test_bedrock_from_env_returns_plain_bedrock_without_fallback_id(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    model = bedrock_from_env()

    assert isinstance(model, Bedrock)


def test_bedrock_from_env_returns_plain_bedrock_for_blank_fallback_id(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "   ")

    model = bedrock_from_env()

    assert isinstance(model, Bedrock)


def test_bedrock_from_env_wraps_primary_when_fallback_id_set(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "us.amazon.ergo-1.0")

    model = bedrock_from_env()

    assert isinstance(model, FallbackToolModel)


def test_bedrock_from_env_fallback_uses_configured_model_id(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", " us.amazon.ergo-1.0 ")

    model = bedrock_from_env()

    assert (
        isinstance(model, FallbackToolModel)
        and isinstance(model.fallback, Bedrock)
        and model.fallback.model == "us.amazon.ergo-1.0"
    )


def test_bedrock_from_env_fallback_uses_primary_region(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("AWS_REGION", "us-west-2")
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "us.amazon.ergo-1.0")

    model = bedrock_from_env()

    assert (
        isinstance(model, FallbackToolModel)
        and isinstance(model.fallback, Bedrock)
        and model.fallback.region == "us-west-2"
    )


def _fallback_bedrock() -> Bedrock:
    model = bedrock_from_env()
    assert isinstance(model, FallbackToolModel)
    assert isinstance(model.fallback, Bedrock)
    return model.fallback


def test_bedrock_from_env_fallback_uses_fallback_max_tokens(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "us.amazon.ergo-1.0")

    fallback = _fallback_bedrock()

    assert fallback.max_tokens == FALLBACK_MAX_TOKENS


def test_bedrock_from_env_fallback_sends_configured_reasoning_effort(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "us.amazon.ergo-1.0")
    bedrock_env.setenv("BEDROCK_FALLBACK_REASONING_EFFORT", " low ")

    fallback = _fallback_bedrock()

    assert fallback.request_fields == {"reasoning_effort": "low"}


def test_bedrock_from_env_fallback_omits_reasoning_effort_when_unset(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "us.amazon.ergo-1.0")

    fallback = _fallback_bedrock()

    assert fallback.request_fields == {}


def test_bedrock_from_env_primary_keeps_default_request(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "us.amazon.ergo-1.0")
    bedrock_env.setenv("BEDROCK_FALLBACK_REASONING_EFFORT", "low")

    model = bedrock_from_env()

    assert (
        isinstance(model, FallbackToolModel)
        and isinstance(model.primary, Bedrock)
        and model.primary.request_fields == {}
    )


def test_bedrock_from_env_rejects_fallback_equal_to_primary(
    bedrock_env: pytest.MonkeyPatch,
) -> None:
    bedrock_env.setenv("BEDROCK_FALLBACK_MODEL_ID", "us.openai.gpt-6.2-sol")

    with pytest.raises(ProviderError, match="must differ"):
        bedrock_from_env()


def test_configure_tracing_skips_registration_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register = Mock()
    monkeypatch.setenv("DISABLE_TRACING", "1")
    monkeypatch.setattr(observability, "register", register)

    observability.configure_tracing()

    register.assert_not_called()
