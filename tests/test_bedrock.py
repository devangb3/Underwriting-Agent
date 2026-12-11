"""Unit tests for the Amazon Bedrock Converse ToolModel adapter."""

import json
from collections.abc import Mapping
from importlib.resources import files

import pytest
from botocore.exceptions import ClientError

from src.models.tool_chat import Message
from src.providers.bedrock import (
    DEFAULT_MODEL,
    DEFAULT_REGION,
    MAX_TOKENS,
    Bedrock,
    BedrockError,
)

SAMPLE_TOOL_PARAMS: dict[str, object] = {
    "type": "object",
    "properties": {"ids": {"type": "array", "items": {"type": "string"}}},
    "required": ["ids"],
}

SAMPLE_TOOL: Message = {
    "type": "function",
    "function": {
        "name": "get_records",
        "description": "Open case records by their indexed IDs.",
        "parameters": SAMPLE_TOOL_PARAMS,
    },
}

SAMPLE_SCHEMA: Message = {
    "type": "object",
    "properties": {"status": {"type": "string"}},
    "required": ["status"],
}


class _FakeConverseClient:
    def __init__(
        self,
        response: Mapping[str, object] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.requests: list[dict[str, object]] = []
        self._response = response or {}
        self._error = error

    def converse(self, **kwargs: object) -> Mapping[str, object]:
        self.requests.append(dict(kwargs))
        if self._error is not None:
            raise self._error
        return self._response


def _tool_use_response() -> dict[str, object]:
    return {
        "stopReason": "tool_use",
        "output": {
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "toolUse": {
                            "toolUseId": "tooluse_1",
                            "name": "get_records",
                            "input": {"ids": ["R-1"]},
                        }
                    }
                ],
            }
        },
        "usage": {"inputTokens": 42, "outputTokens": 11, "totalTokens": 53},
    }


def _final_text_response(text: str = '{"status":"ok"}') -> dict[str, object]:
    return {
        "stopReason": "end_turn",
        "output": {
            "message": {
                "role": "assistant",
                "content": [{"text": text}],
            }
        },
        "usage": {"inputTokens": 80, "outputTokens": 20, "totalTokens": 100},
    }


SAMPLE_MESSAGES: list[Message] = [
    {"role": "system", "content": "Assess risk."},
    {"role": "user", "content": '{"premises_id":"B12"}'},
]


# ---------- configuration ----------


def test_bedrock_from_env_uses_default_model_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BEDROCK_MODEL_ID", raising=False)
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.setattr(
        "src.providers.bedrock.boto3.client", lambda *a, **kw: _FakeConverseClient()
    )

    adapter = Bedrock.from_env()

    assert adapter.model == DEFAULT_MODEL


def test_bedrock_from_env_uses_default_region_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BEDROCK_MODEL_ID", raising=False)
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.setattr(
        "src.providers.bedrock.boto3.client", lambda *a, **kw: _FakeConverseClient()
    )

    adapter = Bedrock.from_env()

    assert adapter.region == DEFAULT_REGION


def test_bedrock_from_env_reads_custom_model_and_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BEDROCK_MODEL_ID", "custom.model-v1")
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    monkeypatch.setattr(
        "src.providers.bedrock.boto3.client", lambda *a, **kw: _FakeConverseClient()
    )

    adapter = Bedrock.from_env()

    assert (adapter.model, adapter.region) == ("custom.model-v1", "us-west-2")


def test_bedrock_blank_model_raises_bedrock_error() -> None:
    with pytest.raises(BedrockError, match="BEDROCK_MODEL_ID"):
        Bedrock(model="   ", region="us-east-1", client=_FakeConverseClient())


def test_bedrock_blank_region_raises_bedrock_error() -> None:
    with pytest.raises(BedrockError, match="AWS_REGION"):
        Bedrock(model=DEFAULT_MODEL, region="   ", client=_FakeConverseClient())


# ---------- request translation ----------


def test_bedrock_tool_turn_sends_model_id_and_tool_config() -> None:
    client = _FakeConverseClient(_tool_use_response())
    adapter = Bedrock(model="us.openai.gpt-6.2-sol", client=client)
    messages: list[Message] = [
        {"role": "system", "content": "Assess risk."},
        {"role": "user", "content": '{"premises_id":"B12"}'},
    ]

    adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert client.requests[0]["toolConfig"] == {
        "tools": [
            {
                "toolSpec": {
                    "name": "get_records",
                    "description": "Open case records by their indexed IDs.",
                    "inputSchema": {"json": SAMPLE_TOOL_PARAMS},
                }
            }
        ],
        "toolChoice": {"auto": {}},
    }


def test_bedrock_tool_turn_sends_default_max_tokens() -> None:
    client = _FakeConverseClient(_tool_use_response())
    adapter = Bedrock(client=client)

    adapter.tool_turn(SAMPLE_MESSAGES, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert client.requests[0]["inferenceConfig"] == {"maxTokens": MAX_TOKENS}


def test_bedrock_tool_turn_sends_configured_max_tokens() -> None:
    client = _FakeConverseClient(_tool_use_response())
    adapter = Bedrock(client=client, max_tokens=8192)

    adapter.tool_turn(SAMPLE_MESSAGES, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert client.requests[0]["inferenceConfig"] == {"maxTokens": 8192}


def test_bedrock_tool_turn_omits_request_fields_by_default() -> None:
    client = _FakeConverseClient(_tool_use_response())
    adapter = Bedrock(client=client)

    adapter.tool_turn(SAMPLE_MESSAGES, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert "additionalModelRequestFields" not in client.requests[0]


def test_bedrock_tool_turn_sends_request_fields() -> None:
    client = _FakeConverseClient(_tool_use_response())
    adapter = Bedrock(client=client, request_fields={"reasoning_effort": "low"})

    adapter.tool_turn(SAMPLE_MESSAGES, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert client.requests[0]["additionalModelRequestFields"] == {
        "reasoning_effort": "low"
    }


def test_bedrock_zero_max_tokens_raises_bedrock_error() -> None:
    with pytest.raises(BedrockError, match="max_tokens"):
        Bedrock(client=_FakeConverseClient(), max_tokens=0)


def test_bedrock_tool_turn_appends_rendered_final_response_prompt() -> None:
    client = _FakeConverseClient(_final_text_response())
    adapter = Bedrock(client=client)
    messages: list[Message] = [
        {"role": "system", "content": "Assess risk."},
        {"role": "user", "content": "Start"},
    ]

    adapter.tool_turn(messages, [], SAMPLE_SCHEMA, "risk_findings")

    template = (
        files("src.agents.risk_scoring")
        .joinpath("prompts", "final_response.txt")
        .read_text(encoding="utf-8")
    )
    assert client.requests[0]["system"] == [
        {"text": "Assess risk."},
        {
            "text": template.strip().format(
                schema_name="risk_findings",
                schema_json=json.dumps(SAMPLE_SCHEMA, separators=(",", ":")),
            )
        },
    ]


def test_bedrock_tool_turn_merges_consecutive_tool_results_into_one_user_message() -> (
    None
):
    client = _FakeConverseClient(_final_text_response())
    adapter = Bedrock(client=client)
    messages: list[Message] = [
        {"role": "system", "content": "Assess risk."},
        {"role": "user", "content": "Start"},
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "get_records", "arguments": '{"ids":["R1"]}'},
                },
                {
                    "id": "call-2",
                    "type": "function",
                    "function": {"name": "get_records", "arguments": '{"ids":["R2"]}'},
                },
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": '[{"id":"R1"}]'},
        {"role": "tool", "tool_call_id": "call-2", "content": '[{"id":"R2"}]'},
    ]

    adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    sent_messages = client.requests[0]["messages"]
    last_message = sent_messages[-1] if isinstance(sent_messages, list) else None
    assert last_message == {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": "call-1",
                    "content": [{"text": '[{"id":"R1"}]'}],
                }
            },
            {
                "toolResult": {
                    "toolUseId": "call-2",
                    "content": [{"text": '[{"id":"R2"}]'}],
                }
            },
        ],
    }


# ---------- response parsing ----------


def test_bedrock_tool_turn_parses_tool_use_call() -> None:
    client = _FakeConverseClient(_tool_use_response())
    adapter = Bedrock(client=client)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    turn = adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert [
        (c.id, c.function.name, json.loads(c.function.arguments))
        for c in turn.message.tool_calls
    ] == [("tooluse_1", "get_records", {"ids": ["R-1"]})]


def test_bedrock_tool_turn_strips_markdown_fence_on_final_response() -> None:
    client = _FakeConverseClient(_final_text_response('```json\n{"status":"ok"}\n```'))
    adapter = Bedrock(client=client)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    turn = adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert turn.message.content == '{"status":"ok"}'


def test_bedrock_tool_turn_maps_usage_tokens() -> None:
    client = _FakeConverseClient(_final_text_response())
    adapter = Bedrock(client=client)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    turn = adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")

    assert (turn.usage.prompt_tokens, turn.usage.completion_tokens) == (80, 20)


# ---------- error handling ----------


def test_bedrock_tool_turn_wraps_client_error() -> None:
    aws_error = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "Not authorized"}},
        "Converse",
    )
    client = _FakeConverseClient(error=aws_error)
    adapter = Bedrock(client=client)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    with pytest.raises(BedrockError, match="Bedrock converse request failed"):
        adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")


def test_bedrock_tool_turn_rejects_truncated_stop_reason() -> None:
    truncated = {
        "stopReason": "max_tokens",
        "output": {
            "message": {"role": "assistant", "content": [{"text": '{"status":'}]}
        },
        "usage": {"inputTokens": 10, "outputTokens": 2048},
    }
    client = _FakeConverseClient(truncated)
    adapter = Bedrock(client=client)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    with pytest.raises(BedrockError, match="unexpected stopReason"):
        adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")


def test_bedrock_tool_turn_rejects_empty_final_response() -> None:
    empty = {
        "stopReason": "end_turn",
        "output": {"message": {"role": "assistant", "content": [{"text": "   "}]}},
        "usage": {"inputTokens": 10, "outputTokens": 1},
    }
    client = _FakeConverseClient(empty)
    adapter = Bedrock(client=client)
    messages: list[Message] = [{"role": "user", "content": "Start"}]

    with pytest.raises(BedrockError, match="empty final response"):
        adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")


def test_bedrock_tool_turn_rejects_unsupported_message_role() -> None:
    client = _FakeConverseClient(_final_text_response())
    adapter = Bedrock(client=client)
    messages: list[Message] = [{"role": "developer", "content": "hi"}]

    with pytest.raises(BedrockError, match="Unsupported message role"):
        adapter.tool_turn(messages, [SAMPLE_TOOL], SAMPLE_SCHEMA, "risk_findings")
