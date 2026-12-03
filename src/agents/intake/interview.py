"""Collect applicant claims over successive turns."""

from dataclasses import asdict, dataclass

from src.agents.intake.agent import parse_repair_date
from src.agents.intake.errors import IntakeError
from src.agents.intake.ingest import IntakeModel, extract_turn
from src.agents.intake.prompts import load_prompt, render_json_prompt
from src.models.language_model import ModelDocument, StructuredModel
from src.models.schemas import (
    IntakeField,
    IntakeQuestion,
    intake_question_schema,
    load_llm_json,
)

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


@dataclass(frozen=True)
class Question:
    field: Field
    text: str


def repair_label(value: str) -> str:
    return REPAIR_LABELS.get(value, value)


def next_question(
    draft: Draft,
    model: StructuredModel,
    message: str,
    previous_question: Question | None,
) -> Question | None:
    unresolved: list[IntakeField] = []
    if draft.restaurant.value is None or draft.restaurant.alternative:
        unresolved.append("restaurant")
    if not draft.incidents and draft.repair.value is None:
        unresolved.append("incidents")
    if draft.repair.value == DATE_NEEDED or draft.repair.alternative:
        unresolved.append("repair")
    if not unresolved:
        return None

    completion = model.complete(
        instructions=load_prompt("question_system.txt"),
        text=render_json_prompt(
            "question_user.txt",
            draft=asdict(draft),
            latest_reply=message,
            previous_question=previous_question.text if previous_question else None,
            unresolved_fields=unresolved,
        ),
        response_model=IntakeQuestion,
        response_schema=intake_question_schema(unresolved),
    )
    try:
        answer = load_llm_json(IntakeQuestion, completion.content)
    except IntakeError as error:
        raise IntakeError("Invalid follow-up question.") from error
    if answer.field not in unresolved or not answer.text.strip():
        raise IntakeError("Invalid follow-up question.")
    return Question(answer.field, answer.text.strip())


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
    context = render_json_prompt(
        "turn_user.txt",
        draft=asdict(draft),
        question=previous_question.text if previous_question else None,
        applicant_message=message,
        attachment_name=document.filename if document else None,
        attachment_text=document_text,
    )
    turn = extract_turn(context, model, document)
    name = validate_value("restaurant", turn.restaurant)
    repair = validate_value("repair", turn.repair)

    direct_reply = document is None and document_text is None
    answered = previous_question.field if direct_reply and previous_question else None
    updated = Draft(
        _merge_claim(
            draft.restaurant, name, resolves_conflict=answered == "restaurant"
        ),
        _merge_repair(draft.repair, repair, resolves_conflict=answered == "repair"),
        tuple(dict.fromkeys((*draft.incidents, *turn.incidents))),
    )
    return updated, next_question(updated, model, message, previous_question)


def validate_value(field: Field, value: str | None) -> str | None:
    if value is None:
        return None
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
    claim: Claim, incoming: str | None, *, resolves_conflict: bool
) -> Claim:
    if incoming is None:
        return claim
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
