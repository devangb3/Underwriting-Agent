import json
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from src.agents.intake.agent import INTAKE_INSTRUCTIONS
from src.models.language_model import ModelDocument
from src.models.schemas import (
    ApplicationClaims,
    IntakeTurnClaims,
    openrouter_json_schema,
)
from src.providers.openrouter import FALLBACK_MODEL, OpenRouter, OpenRouterError


@pytest.mark.parametrize(
    ("prompt", "restaurant", "repair", "model_override"),
    [
        (
            "Maple Diner reports a November 10 repair.",
            "Maple Diner",
            "2026-11-10",
            None,
        ),
        ("I own Cedar Bakery.", "Cedar Bakery", None, "test/model"),
    ],
    ids=["default-model", "override-model"],
)
def test_client_sends_structured_claims_request(
    monkeypatch: pytest.MonkeyPatch,
    prompt: str,
    restaurant: str,
    repair: str | None,
    model_override: str | None,
) -> None:
    model = model_override or "openai/gpt-6.1-terra"
    sent: list[tuple[str, str, str | None, object]] = []

    def send(request: Request, *, timeout: float) -> BytesIO:
        data = request.data
        if not isinstance(data, bytes):
            raise TypeError("Expected a byte-encoded request body")
        sent.append(
            (
                request.full_url,
                request.get_method(),
                request.get_header("Authorization"),
                json.loads(data),
            )
        )
        content = json.dumps(
            {
                "restaurant": restaurant,
                "property_details": [],
                "incidents": [],
                "reported_repair": repair,
            }
        )
        response = json.dumps(
            {
                "model": model,
                "provider": "OpenAI",
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {
                    "prompt_tokens": 130,
                    "completion_tokens": 53,
                    "cost": 0.000395,
                },
            }
        )
        return BytesIO(response.encode("utf-8"))

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    if model_override is not None:
        monkeypatch.setenv("OPENROUTER_MODEL", model_override)
    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    OpenRouter.from_env().complete(
        instructions=INTAKE_INSTRUCTIONS, text=prompt, response_model=ApplicationClaims
    )

    assert sent == [
        (
            "https://openrouter.ai/api/v1/chat/completions",
            "POST",
            "Bearer test-key",
            {
                "model": model,
                "models": [model, FALLBACK_MODEL],
                "messages": [
                    {"role": "system", "content": INTAKE_INSTRUCTIONS},
                    {"role": "user", "content": prompt},
                ],
                "provider": {"require_parameters": True, "ignore": ["azure"]},
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": ApplicationClaims.openrouter_schema_name,
                        "strict": True,
                        "schema": openrouter_json_schema(ApplicationClaims),
                    },
                },
            },
        )
    ]


def test_client_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(OpenRouterError, match="Set OPENROUTER_API_KEY"):
        OpenRouter.from_env()


def test_client_reports_http_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def send(_request: Request, *, timeout: float) -> BytesIO:
        raise HTTPError(_request.full_url, 429, "Too Many Requests", Message(), None)

    model = OpenRouter("test-key")
    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    with pytest.raises(OpenRouterError, match="HTTP 429"):
        model.complete(
            instructions="Extract claims",
            text="Diner",
            response_model=ApplicationClaims,
        )


def test_client_rejects_truncated_model_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    def send(_request: Request, *, timeout: float) -> BytesIO:
        return BytesIO(
            b'{"model":"test/model","choices":[{"finish_reason":"length",'
            b'"message":{"content":"partial response"}}],'
            b'"usage":{"prompt_tokens":130,"completion_tokens":1024}}'
        )

    model = OpenRouter("test-key", "test/model")
    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    with pytest.raises(OpenRouterError, match="incomplete or unsuccessful"):
        model.complete(
            instructions="Extract claims",
            text="Diner",
            response_model=ApplicationClaims,
        )


@pytest.mark.parametrize(
    ("name", "media_type", "expected"),
    [
        (
            "repair.pdf",
            "application/pdf",
            {
                "type": "file",
                "file": {
                    "filename": "repair.pdf",
                    "file_data": "data:application/pdf;base64,Zml4dHVyZQ==",
                },
            },
        ),
        (
            "repair.png",
            "image/png",
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64,Zml4dHVyZQ=="},
            },
        ),
    ],
    ids=["pdf", "png"],
)
def test_client_sends_multimodal_input(
    monkeypatch: pytest.MonkeyPatch, name: str, media_type: str, expected: object
) -> None:
    messages: list[object] = []

    def send(request: Request, *, timeout: float) -> BytesIO:
        if not isinstance(request.data, bytes):
            raise TypeError("Expected a byte-encoded request body")
        messages.extend(json.loads(request.data)["messages"])
        return BytesIO(
            b'{"model":"test/model","choices":[{"finish_reason":"stop",'
            b'"message":{"content":"{}"}}],"usage":{"prompt_tokens":100,"completion_tokens":5}}'
        )

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)
    model = OpenRouter("test-key")
    document = ModelDocument(name, media_type, b"fixture")

    model.complete_document(
        instructions="Extract claims",
        text="Read this",
        document=document,
        response_model=IntakeTurnClaims,
    )

    assert messages == [
        {"role": "system", "content": "Extract claims"},
        {"role": "user", "content": [{"type": "text", "text": "Read this"}, expected]},
    ]


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (b"invalid", "invalid JSON"),
        (b"null", "incomplete"),
        (b"{}", "incomplete"),
        (b'{"model":"test","usage":{}}', "incomplete"),
        (
            b'{"model":"test","usage":{"prompt_tokens":1,"completion_tokens":1},"choices":[]}',
            "incomplete",
        ),
        (
            b'{"model":"test","usage":{"prompt_tokens":1,"completion_tokens":1},"choices":[{"finish_reason":"stop"}]}',
            "incomplete",
        ),
        (
            b'{"model":"test","usage":{"prompt_tokens":1,"completion_tokens":1},"choices":[{"finish_reason":"stop","message":{"content":""}}]}',
            "incomplete",
        ),
    ],
    ids=[
        "invalid-json",
        "null",
        "empty-object",
        "missing-choices",
        "empty-choices",
        "missing-message",
        "empty-content",
    ],
)
def test_invalid_provider_reply(monkeypatch, reply, message):
    monkeypatch.setattr(
        "src.providers.openrouter.urlopen", lambda *_args, **_kwargs: BytesIO(reply)
    )
    model = OpenRouter("fixture")

    with pytest.raises(OpenRouterError, match=message):
        model.complete_text(instructions="review", text="Diner")


def test_provider_connection_error(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(
        "src.providers.openrouter.urlopen", Mock(side_effect=OSError("offline"))
    )

    with pytest.raises(OpenRouterError, match="Could not complete"):
        OpenRouter("fixture").complete_text(instructions="review", text="Diner")


def test_tool_turn_requires_response_object(monkeypatch):
    monkeypatch.setattr(
        "src.providers.openrouter.urlopen", lambda *_args, **_kwargs: BytesIO(b"null")
    )

    with pytest.raises(OpenRouterError, match="tool-calling response"):
        OpenRouter("fixture").tool_turn([], [], {})


def _completion_bytes(model: str, content: str) -> BytesIO:
    body = {
        "model": model,
        "provider": "Google",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0001},
    }
    return BytesIO(json.dumps(body).encode("utf-8"))


def test_complete_http_failure_falls_back_to_gemini_4_neon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def send(request: Request, *, timeout: float) -> BytesIO:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise HTTPError(request.full_url, 429, "Too Many Requests", Message(), None)
        return _completion_bytes(FALLBACK_MODEL, '{"restaurant":"Diner"}')

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    result = OpenRouter("test-key").complete(
        instructions="Extract claims",
        text="Diner",
        response_model=ApplicationClaims,
    )

    assert result.model == "google/gemini-4-neon"


def test_complete_http_failure_redirects_payload_to_fallback_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads: list[dict[str, object]] = []

    def send(request: Request, *, timeout: float) -> BytesIO:
        if not isinstance(request.data, bytes):
            raise TypeError("Expected a byte-encoded request body")
        payloads.append(json.loads(request.data))
        if len(payloads) == 1:
            raise HTTPError(request.full_url, 503, "Unavailable", Message(), None)
        return _completion_bytes(FALLBACK_MODEL, '{"restaurant":"Diner"}')

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    OpenRouter("test-key", "anthropic/claude-sonnet-5.5").complete(
        instructions="Extract claims",
        text="Diner",
        response_model=ApplicationClaims,
    )

    assert (payloads[1]["model"], "models" in payloads[1]) == (
        "google/gemini-4-neon",
        False,
    )


def test_complete_text_connection_error_falls_back_to_gemini_4_neon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def send(_request: Request, *, timeout: float) -> BytesIO:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("connection reset")
        return _completion_bytes(FALLBACK_MODEL, "Fallback memo")

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    result = OpenRouter("test-key", "openai/gpt-6.2-sol").complete_text(
        instructions="Draft memo", text="Case"
    )

    assert result.content == "Fallback memo"


def test_complete_document_truncated_reply_falls_back_to_gemini_4_neon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def send(_request: Request, *, timeout: float) -> BytesIO:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return BytesIO(
                b'{"model":"openai/gpt-6.1-terra","choices":[{"finish_reason":"length",'
                b'"message":{"content":"partial"}}],'
                b'"usage":{"prompt_tokens":10,"completion_tokens":20}}'
            )
        return _completion_bytes(FALLBACK_MODEL, "{}")

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)
    document = ModelDocument("repair.pdf", "application/pdf", b"fixture")

    result = OpenRouter("test-key").complete_document(
        instructions="Extract claims",
        text="Read this",
        document=document,
        response_model=IntakeTurnClaims,
    )

    assert result.model == "google/gemini-4-neon"


def test_tool_turn_http_failure_falls_back_to_gemini_4_neon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def send(request: Request, *, timeout: float) -> BytesIO:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise HTTPError(request.full_url, 502, "Bad Gateway", Message(), None)
        return _completion_bytes(FALLBACK_MODEL, '{"findings":[]}')

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    turn = OpenRouter("test-key").tool_turn(
        [{"role": "user", "content": "Check records"}], [], {"type": "object"}
    )

    assert turn.model == "google/gemini-4-neon"


def test_client_using_fallback_model_as_primary_omits_models_array(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads: list[dict[str, object]] = []

    def send(request: Request, *, timeout: float) -> BytesIO:
        if not isinstance(request.data, bytes):
            raise TypeError("Expected a byte-encoded request body")
        payloads.append(json.loads(request.data))
        return _completion_bytes(FALLBACK_MODEL, "ok")

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    OpenRouter("test-key", FALLBACK_MODEL).complete_text(
        instructions="Draft", text="Case"
    )

    assert "models" not in payloads[0]


def test_client_using_fallback_model_as_primary_does_not_retry_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def send(request: Request, *, timeout: float) -> BytesIO:
        nonlocal attempts
        attempts += 1
        raise HTTPError(request.full_url, 503, "Unavailable", Message(), None)

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    with pytest.raises(OpenRouterError):
        OpenRouter("test-key", FALLBACK_MODEL).complete_text(
            instructions="Draft", text="Case"
        )

    assert attempts == 1


def test_client_does_not_retry_when_server_fallback_already_failed_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def send(_request: Request, *, timeout: float) -> BytesIO:
        nonlocal attempts
        attempts += 1
        return BytesIO(
            json.dumps(
                {
                    "model": FALLBACK_MODEL,
                    "choices": [
                        {"finish_reason": "length", "message": {"content": "partial"}}
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 20},
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    with pytest.raises(OpenRouterError):
        OpenRouter("test-key").complete_text(instructions="Draft", text="Case")

    assert attempts == 1
