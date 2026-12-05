import json
from io import BytesIO
from unittest.mock import Mock
from urllib.request import Request

import pytest

from src.providers.openrouter import OpenRouter, OpenRouterError

FUNCTION = {"name": "inspections", "arguments": '{"premises_id":"D17"}'}
CALL = {"id": "call_a", "type": "function", "function": FUNCTION}


def _transport(finish: str, message: dict[str, object]) -> Mock:
    body = {
        "model": "fixture",
        "choices": [{"finish_reason": finish, "message": message}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 4},
    }
    payload = json.dumps(body).encode()
    return Mock(side_effect=lambda *_args, **_kwargs: BytesIO(payload))


def test_native_tool_response_preserves_call_and_reasoning_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = {
        "role": "assistant",
        "tool_calls": [CALL],
        "reasoning_details": [{"type": "reasoning.encrypted", "data": "opaque"}],
    }
    monkeypatch.setattr(
        "src.providers.openrouter.urlopen", _transport("tool_calls", dict(message))
    )

    turn = OpenRouter("test").tool_turn([], [], {})

    assert turn.message.model_dump(exclude_unset=True) == message


def test_model_can_submit_final_response_without_tool_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "src.providers.openrouter.urlopen",
        _transport("stop", {"role": "assistant", "content": "{}"}),
    )

    turn = OpenRouter("test").tool_turn([], [], {})

    assert turn.message.content == "{}"


def test_truncated_tool_call_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.providers.openrouter.urlopen",
        _transport("length", {"role": "assistant", "tool_calls": [CALL]}),
    )

    with pytest.raises(OpenRouterError, match="incomplete tool-calling"):
        OpenRouter("test").tool_turn([], [], {})


def test_tool_turn_forwards_custom_schema_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, object]] = []

    def fake_urlopen(request: Request, timeout: int = 30) -> BytesIO:
        if isinstance(request.data, bytes):
            captured.append(json.loads(request.data.decode("utf-8")))
        return _transport("stop", {"role": "assistant", "content": "{}"})()

    monkeypatch.setattr("src.providers.openrouter.urlopen", fake_urlopen)

    OpenRouter("test").tool_turn(
        [], [], {"type": "object"}, schema_name="risk_findings"
    )

    assert captured[0]["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "risk_findings",
            "strict": True,
            "schema": {"type": "object"},
        },
    }
