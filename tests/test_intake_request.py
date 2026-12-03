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
