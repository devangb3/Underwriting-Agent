"""Collect applicant claims over successive turns."""

import json
from dataclasses import asdict, dataclass, field

from src.agents.intake.agent import parse_repair_date
from src.agents.intake.errors import IntakeError, ModelOutputError, OutsideIntakeScope
from src.agents.intake.ingest import IntakeModel, extract_turn
from src.agents.intake.prompts import load_prompt
from src.agents.intake.validation import validated_reply
from src.models.domain import PropertyField
from src.models.language_model import Completion, ModelDocument, StructuredModel
from src.models.schemas import (
    IntakeField,
    IntakeQuestion,
    intake_question_schema,
)
from src.observability import observed

type Field = IntakeField

DATE_NEEDED = "date_needed"
NOT_REPAIRED = "not_repaired"
UNKNOWN = "unknown"
REPAIR_LABELS = {
    DATE_NEEDED: "Repair reported, date needed",
    NOT_REPAIRED: "No repair reported",
    UNKNOWN: "Applicant is unsure",
}


@dataclass(frozen=True)
class Claim:
    value: str | None = None
    alternative: str | None = None


@dataclass(frozen=True)
class Draft:
    restaurant: Claim = Claim()
    repair: Claim = Claim()
    incidents: tuple[str, ...] = ()
    property_details: dict[PropertyField, Claim] = field(default_factory=dict)


@dataclass(frozen=True)
class Question:
    field: Field
    text: str


def repair_label(value: str) -> str:
    return REPAIR_LABELS.get(value, value)


def unresolved_fields(draft: Draft) -> list[IntakeField]:
    unresolved: list[IntakeField] = []
    if draft.restaurant.value is None or draft.restaurant.alternative:
        unresolved.append("restaurant")
    for key in PropertyField:
        if (
            key == PropertyField.POST_REPAIR_TEST
            and draft.repair.value in (None, UNKNOWN, NOT_REPAIRED)
            and key not in draft.property_details
        ):
            continue
        claim = draft.property_details.get(key)
        if claim is None or not claim.value or claim.alternative:
            unresolved.append(key)
    if (
        not draft.incidents
        and draft.repair.value is None
        and PropertyField.LOSS_HISTORY not in draft.property_details
    ):
        unresolved.append("incidents")
    if draft.repair.value == DATE_NEEDED or draft.repair.alternative:
        unresolved.append("repair")
    return unresolved


def next_question(
    draft: Draft,
    model: StructuredModel,
    previous_question: Question | None,
    extraction_errors: list[dict[str, object]] | None = None,
) -> Question | None:
    unresolved = unresolved_fields(draft)
    if not unresolved:
        return None

    prompt = json.dumps(
        {
            "draft": asdict(draft),
            "previous_field": previous_question.field if previous_question else None,
            "extraction_errors": extraction_errors,
            "unresolved_fields": unresolved,
        },
        ensure_ascii=False,
    )

    def ask(text: str) -> Completion:
        return model.complete(
            instructions=load_prompt("question_system.txt"),
            text=text,
            response_model=IntakeQuestion,
            response_schema=intake_question_schema(unresolved),
        )

    answer = validated_reply(IntakeQuestion, prompt, ask, {"unresolved": unresolved})
    return Question(answer.field, answer.text.strip())


@observed(
    "intake.advance",
    "AGENT",
    "draft",
    "message",
    "previous_question",
    "document",
    "document_text",
)
def advance_intake(
    draft: Draft,
    message: str,
    model: IntakeModel,
    *,
    previous_question: Question | None = None,
    document: ModelDocument | None = None,
    document_text: str | None = None,
) -> tuple[Draft, Question | None]:
    if not (message.strip() or document or document_text):
        raise IntakeError("Enter an application message or attach a document.")
    context = json.dumps(
        {
            "draft": asdict(draft),
            "question": previous_question.text if previous_question else None,
            "applicant_message": message,
            "attachment_name": document.filename if document else None,
            "attachment_text": document_text,
        },
        ensure_ascii=False,
    )
    try:
        turn = extract_turn(
            context, model, document, incident_count=len(draft.incidents)
        )
    except ModelOutputError as error:
        question = next_question(draft, model, previous_question, error.issues)
        if question is None:
            raise
        return draft, Question(
            question.field, f"I couldn’t reliably read that submission. {question.text}"
        )
    if turn.action == "decline":
        raise OutsideIntakeScope(
            "I can only help with restaurant fire coverage applications. "
            "I can’t assist with that request."
        )
    name = validate_value("restaurant", turn.restaurant)
    repair = validate_value("repair", turn.repair)

    direct_reply = document is None and document_text is None
    answered = previous_question.field if direct_reply and previous_question else None
    incidents = list(draft.incidents)
    for update in turn.incident_updates:
        incidents[update.index] = update.account
    property_details = dict(draft.property_details)
    for item in turn.property_details:
        existing = property_details.get(item.field, Claim())
        property_details[item.field] = _merge_claim(
            existing, item.answer, resolves_conflict=answered == item.field
        )
    updated = Draft(
        _merge_claim(
            draft.restaurant, name, resolves_conflict=answered == "restaurant"
        ),
        _merge_repair(
            draft.repair,
            repair,
            direct_reply=direct_reply,
            resolves_conflict=answered == "repair",
        ),
        tuple(dict.fromkeys((*incidents, *turn.incidents))),
        property_details,
    )
    return updated, next_question(updated, model, previous_question)


def validate_value(field: Field, value: str | None) -> str | None:
    if value is None:
        return None
    if isinstance(field, PropertyField):
        if not value.strip():
            raise IntakeError("Property details must contain an answer.")
        return value.strip()
    if field == "restaurant":
        name = value.strip()
        if not name or len(name) > 200:
            raise IntakeError("Restaurant name must contain 1 to 200 characters.")
        return name
    if value not in REPAIR_LABELS:
        parse_repair_date(value)
    return value


def _merge_claim(
    claim: Claim, incoming: str | None, *, resolves_conflict: bool
) -> Claim:
    if incoming is None:
        return claim
    if claim.value is None or (claim.alternative and resolves_conflict):
        return Claim(incoming)
    if incoming.casefold() == claim.value.casefold() or claim.alternative is not None:
        return claim
    return Claim(claim.value, incoming)


def _merge_repair(
    claim: Claim, incoming: str | None, *, direct_reply: bool, resolves_conflict: bool
) -> Claim:
    if incoming is None:
        return claim
    if (
        direct_reply
        and incoming in (UNKNOWN, DATE_NEEDED)
        and claim.value is not None
        and claim.value not in REPAIR_LABELS
    ):
        return Claim(incoming)
    if claim.alternative is None:
        if claim.value in (None, UNKNOWN) or (
            claim.value == DATE_NEEDED and incoming != NOT_REPAIRED
        ):
            return Claim(incoming)
        if incoming == UNKNOWN or (
            incoming == DATE_NEEDED and claim.value != NOT_REPAIRED
        ):
            return claim
    return _merge_claim(claim, incoming, resolves_conflict=resolves_conflict)
