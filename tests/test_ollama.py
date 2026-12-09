"""Unit tests for the local Ollama ToolModel adapter."""

import json
from importlib.resources import files

import pytest

from src.models.tool_chat import Message
from src.providers.ollama import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    Ollama,
    OllamaError,
)

SAMPLE_TOOL: Message = {
    "type": "function",
    "function": {
        "name": "get_records",
        "description": "Open case records by their indexed IDs.",
        "parameters": {
            "type": "object",
            "properties": {"ids": {"type": "array", "items": {"type": "string"}}},
            "required": ["ids"],
        },
    },
}

SAMPLE_SCHEMA: Message = {
    "type": "object",
    "properties": {"status": {"type": "string"}},
    "required": ["status"],
}


class _FakeOllamaTransport:
    def __init__(
        self,
        response: object = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, object], float]] = []
        self._response = response
        self._error = error

    def post_json(self, url: str, payload: dict[str, object], timeout: float) -> object:
        self.calls.append((url, payload, timeout))
        if self._error is not None:
            raise self._error
        return self._response


def _tool_call_response() -> dict[str, object]:
    return {
        "model": "gemma4:26b",
        "done": True,
        "message": {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "type": "function",
                    "function": {
                        "name": "get_records",
                        "arguments": {"ids": ["R-1"]},
                    },
                }
            ],
        },
        "prompt_eval_count": 55,
        "eval_count": 14,
    }


def _final_response(content: str = '{"status":"ok"}') -> dict[str, object]:
    return {
        "model": "gemma4:26b",
        "done": True,
        "message": {"role": "assistant", "content": content},
        "prompt_eval_count": 90,
        "eval_count": 25,
    }


# ---------- configuration ----------


def test_ollama_from_env_uses_default_model_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_TIMEOUT", raising=False)

    adapter = Ollama.from_env()

    assert adapter.model == DEFAULT_MODEL


def test_ollama_from_env_uses_default_base_url_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_TIMEOUT", raising=False)

    adapter = Ollama.from_env()

    assert adapter.base_url == DEFAULT_BASE_URL


def test_ollama_from_env_rejects_non_numeric_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OLLAMA_TIMEOUT", "not-a-number")

    with pytest.raises(OllamaError, match="OLLAMA_TIMEOUT"):
        Ollama.from_env()


def test_ollama_blank_model_raises_ollama_error() -> None:
    with pytest.raises(OllamaError, match="OLLAMA_MODEL"):
        Ollama(model="   ", transport=_FakeOllamaTransport())


def test_ollama_nonpositive_timeout_raises_ollama_error() -> None:
    with pytest.raises(OllamaError, match="OLLAMA_TIMEOUT"):
        Ollama(timeout=0, transport=_FakeOllamaTransport())


# ---------- request translation ----------


def test_ollama_tool_turn_posts_to_chat_endpoint_with_stream_false() -> None:
    transport = _FakeOllamaTransport(_final_response())
    adapter = Ollama(
        model="qwen2.5:7b",
        base_url="http://127.0.0.1:11434/",
        transport=transport,
    )
    messages: list[Message] = [
        {"role": "system", "content": "Assess risk."},
        {"role": "user", "content": "Start"},
    ]

    adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    url, payload, _timeout = transport.calls[0]
    assert (url, payload["model"], payload["stream"]) == (
        "http://127.0.0.1:11434/api/chat",
        "qwen2.5:7b",
        False,
    )


def test_ollama_tool_turn_without_system_prepends_final_response_prompt() -> None:
    transport = _FakeOllamaTransport(_final_response())
    adapter = Ollama(transport=transport)
    user_message: Message = {"role": "user", "content": "Start"}

    adapter.tool_turn([user_message], [], SAMPLE_SCHEMA, "risk_findings")

    template = (
        files("src.agents.risk_scoring")
        .joinpath("prompts", "final_response.txt")
        .read_text(encoding="utf-8")
    )
    assert transport.calls[0][1]["messages"] == [
        {
            "role": "system",
            "content": template.strip().format(
                schema_name="risk_findings",
                schema_json=json.dumps(SAMPLE_SCHEMA, separators=(",", ":")),
            ),
        },
        user_message,
    ]


def test_ollama_tool_turn_converts_assistant_tool_call_arguments_to_dict() -> None:
    transport = _FakeOllamaTransport(_final_response())
    adapter = Ollama(transport=transport)
    messages: list[Message] = [
        {"role": "user", "content": "Start"},
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "ollama-call-1",
                    "type": "function",
                    "function": {"name": "get_records", "arguments": '{"ids":["R1"]}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "ollama-call-1", "content": '[{"id":"R1"}]'},
    ]

    adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    sent_messages = transport.calls[0][1]["messages"]
    tool_calls = (
        sent_messages[2]["tool_calls"] if isinstance(sent_messages, list) else None
    )
    assert tool_calls == [
        {
            "type": "function",
            "function": {"name": "get_records", "arguments": {"ids": ["R1"]}},
        }
    ]


# ---------- response parsing ----------


def test_ollama_tool_turn_parses_tool_calls_with_generated_id() -> None:
    transport = _FakeOllamaTransport(_tool_call_response())
    adapter = Ollama(transport=transport)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    turn = adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert [
        (c.id, c.function.name, json.loads(c.function.arguments))
        for c in turn.message.tool_calls
    ] == [("ollama-call-1", "get_records", {"ids": ["R-1"]})]


def test_ollama_tool_turn_strips_markdown_fence_on_final_response() -> None:
    transport = _FakeOllamaTransport(_final_response('```json\n{"status":"ok"}\n```'))
    adapter = Ollama(transport=transport)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    turn = adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert turn.message.content == '{"status":"ok"}'


def test_ollama_tool_turn_maps_token_usage() -> None:
    transport = _FakeOllamaTransport(_final_response())
    adapter = Ollama(transport=transport)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    turn = adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert (turn.usage.prompt_tokens, turn.usage.completion_tokens) == (90, 25)


# ---------- error handling ----------


def test_ollama_tool_turn_propagates_transport_error() -> None:
    transport = _FakeOllamaTransport(error=OllamaError("Ollama returned HTTP 500."))
    adapter = Ollama(transport=transport)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    with pytest.raises(OllamaError, match="HTTP 500"):
        adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")


def test_ollama_tool_turn_rejects_incomplete_response() -> None:
    incomplete = {
        "model": "gemma4:26b",
        "done": False,
        "message": {"role": "assistant", "content": '{"status":'},
    }
    transport = _FakeOllamaTransport(incomplete)
    adapter = Ollama(transport=transport)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    with pytest.raises(OllamaError, match="incomplete response"):
        adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")


def test_ollama_tool_turn_rejects_empty_final_response() -> None:
    transport = _FakeOllamaTransport(_final_response("   "))
    adapter = Ollama(transport=transport)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    with pytest.raises(OllamaError, match="empty final response"):
        adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")
