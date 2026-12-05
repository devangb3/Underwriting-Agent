from base64 import b64encode

import pytest

from src.agents.intake.agent import IntakeError
from src.models.language_model import ModelDocument
from src.views.intake_request import parse_request


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        (
            "report.PDF",
            b"%PDF-1.5",
            ModelDocument("report.PDF", "application/pdf", b"%PDF-1.5"),
        ),
        ("report.txt", b"Repair reported.", "Repair reported."),
    ],
    ids=["pdf", "text"],
)
def test_parse_request_routes_upload(
    name: str, content: bytes, expected: object
) -> None:
    payload = {
        "draft": None,
        "question": None,
        "message": "",
        "attachment": {"name": name, "base64": b64encode(content).decode("ascii")},
    }

    result = parse_request(payload)

    assert (result.document or result.document_text) == expected


@pytest.mark.parametrize(
    ("name", "encoded", "expected"),
    [
        ("report.png", "aGVsbG8=", "do not match"),
        ("report.pdf", "<invalid>", "could not be read"),
        ("report.docx", "aGVsbG8=", "Attach a PDF"),
        ("report.txt", "/w==", "UTF-8"),
    ],
    ids=["wrong-signature", "invalid-base64", "unsupported-extension", "invalid-utf8"],
)
def test_parse_request_rejects_invalid_upload(
    name: str, encoded: str, expected: str
) -> None:
    payload = {
        "draft": None,
        "question": None,
        "message": "",
        "attachment": {"name": name, "base64": encoded},
    }

    with pytest.raises(IntakeError, match=expected):
        parse_request(payload)


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (None, "valid intake request"),
        ({}, "valid intake request"),
        ({"message": "x" * 10001, "draft": None, "attachment": None}, "10,000"),
        ({"message": " ", "draft": None, "attachment": None}, "Enter a message"),
        (
            {
                "message": "hello",
                "attachment": None,
                "draft": {
                    "restaurant": {"value": None, "alternative": "Diner"},
                    "repair": {"value": None, "alternative": None},
                },
            },
            "existing answer",
        ),
    ],
    ids=[
        "null-body",
        "missing-fields",
        "oversized-message",
        "blank-message",
        "orphaned-alternative",
    ],
)
def test_invalid_intake_request(body, error):
    with pytest.raises(IntakeError, match=error):
        parse_request(body)


@pytest.mark.parametrize(
    ("name", "content", "error"),
    [
        ("", b"hello", "filename"),
        ("report.txt", b"", "nonempty file"),
        ("report.txt", b"a" * 65537, "64 KB"),
        ("report.txt", b"\x00", "plain text"),
    ],
    ids=["missing-filename", "empty-file", "oversized-file", "binary-text"],
)
def test_attachment_limits(name, content, error):
    payload = dict(
        message="",
        draft=None,
        attachment=dict(name=name, base64=b64encode(content).decode()),
    )

    with pytest.raises(IntakeError, match=error):
        parse_request(payload)


@pytest.mark.parametrize(
    ("name", "media", "content"),
    [
        ("photo.jpg", "image/jpeg", b"\xff\xd8\xff"),
        ("photo.webp", "image/webp", b"RIFF0000WEBP"),
    ],
    ids=["jpeg", "webp"],
)
def test_supported_image_signatures(name, media, content):
    payload = dict(
        message="",
        draft=None,
        attachment=dict(name=name, base64=b64encode(content).decode()),
    )

    result = parse_request(payload)

    assert result.document == ModelDocument(name, media, content)


def test_unsupported_media_signature():
    from src.views.intake_request import _matches_format

    assert _matches_format("image/gif", b"GIF89a") is False
