"""Validate and translate intake requests from the browser."""

from base64 import b64decode
from binascii import Error
from dataclasses import dataclass
from datetime import date
from pathlib import PurePath

from pydantic import ValidationError, field_validator

from src.agents.intake.agent import parse_repair_date
from src.agents.intake.errors import IntakeError
from src.agents.intake.interview import (
    REPAIR_LABELS,
    Claim,
    Draft,
    Field,
    Question,
    unresolved_fields,
    validate_value,
)
from src.models.domain import Application
from src.models.language_model import ModelDocument
from src.models.schemas import (
    AttachmentPayload,
    ClaimPayload,
    DraftPayload,
    ForbidExtra,
    IntakeRequestPayload,
)

MAX_FILE_BYTES = 6 * 1024 * 1024
MAX_TEXT_FILE_BYTES = 64 * 1024
MAX_REQUEST_BYTES = 8 * 1024 * 1024 + 100 * 1024
MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


@dataclass(frozen=True)
class IntakeRequest:
    draft: Draft
    previous_question: Question | None
    message: str
    document: ModelDocument | None
    document_text: str | None


def parse_request(body: object) -> IntakeRequest:
    if not isinstance(body, dict):
        raise IntakeError("Send a valid intake request.")
    try:
        payload = IntakeRequestPayload.model_validate(body)
    except ValidationError as error:
        raise IntakeError("Send a valid intake request.") from error
    if len(payload.message) > 10_000:
        raise IntakeError("Keep your message under 10,000 characters.")

    draft = _draft_from_payload(payload.draft)
    document, document_text = _parse_attachment(payload.attachment)
    if not (payload.message.strip() or document or document_text):
        raise IntakeError("Enter a message or attach a document.")
    previous_question = (
        Question(payload.question.field, payload.question.text)
        if payload.question is not None
        else None
    )
    return IntakeRequest(
        draft, previous_question, payload.message, document, document_text
    )


def _draft_from_payload(data: DraftPayload | None) -> Draft:
    if data is None:
        return Draft()
    return Draft(
        _claim_from_payload("restaurant", data.restaurant),
        _claim_from_payload("repair", data.repair),
        data.incidents,
        {
            key: _claim_from_payload(key, claim)
            for key, claim in data.property_details.items()
        },
    )


def _claim_from_payload(field: Field, data: ClaimPayload) -> Claim:
    if data.alternative is not None and data.value is None:
        raise IntakeError("A conflicting claim requires an existing answer.")
    return Claim(
        validate_value(field, data.value), validate_value(field, data.alternative)
    )


def _parse_attachment(
    data: AttachmentPayload | None,
) -> tuple[ModelDocument | None, str | None]:
    if data is None:
        return None, None
    name = data.name
    encoded = data.base64
    if not name or len(name) > 255:
        raise IntakeError("Use a filename between 1 and 255 characters.")
    try:
        content = b64decode(encoded, validate=True)
    except (ValueError, Error) as error:
        raise IntakeError(
            "The attachment could not be read. Reattach the file."
        ) from error
    if not content or len(content) > MAX_FILE_BYTES:
        raise IntakeError("Attach a nonempty file up to 6 MB.")

    extension = PurePath(name).suffix.lower()
    if extension == ".txt":
        return None, _read_text(content)
    media_type = MEDIA_TYPES.get(extension)
    if media_type is None:
        raise IntakeError("Attach a PDF, PNG, JPG, WebP, or TXT file.")
    if not _matches_format(media_type, content):
        raise IntakeError("The file contents do not match its extension.")
    return ModelDocument(name, media_type, content), None


def _read_text(content: bytes) -> str:
    if len(content) > MAX_TEXT_FILE_BYTES:
        raise IntakeError("Attach a text file up to 64 KB.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise IntakeError("Save the text file as UTF-8 and attach it again.") from error
    if not text.strip() or "\x00" in text:
        raise IntakeError("Attach a nonempty plain text file.")
    return text


def _matches_format(media_type: str, content: bytes) -> bool:
    if media_type == "application/pdf":
        return content.startswith(b"%PDF-")
    if media_type == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return content.startswith(b"\xff\xd8\xff")
    if media_type == "image/webp":
        return content.startswith(b"RIFF") and content[8:12] == b"WEBP"
    return False


class ReviewRequest(ForbidExtra):
    draft: DraftPayload
    as_of: date

    @field_validator("as_of", mode="before")
    @classmethod
    def validate_cutoff(cls, value: object) -> date:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError("Use YYYY-MM-DD for the review date.")
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("Use YYYY-MM-DD for the review date.")
        return parsed


def parse_review(body: object) -> tuple[Application, date, str | None]:
    try:
        payload = ReviewRequest.model_validate(body)
    except ValidationError as error:
        raise IntakeError("Submit the completed draft and review date.") from error
    draft = _draft_from_payload(payload.draft)
    if unresolved_fields(draft) or not draft.restaurant.value:
        raise IntakeError(
            "Complete the outstanding intake questions before submitting."
        )
    repair = draft.repair.value
    application = Application(
        draft.restaurant.value,
        None if repair in REPAIR_LABELS else parse_repair_date(repair),
        draft.incidents,
        {
            key: claim.value
            for key, claim in draft.property_details.items()
            if claim.value
        },
    )
    return (
        application,
        payload.as_of,
        "reported" if application.reported_repair else repair,
    )
