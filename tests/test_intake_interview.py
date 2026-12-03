import json
from dataclasses import dataclass, field

import pytest

from src.agents.intake.errors import IntakeError
from src.agents.intake.interview import (
    Claim,
    Draft,
    Field,
    Question,
    advance_intake,
    next_question,
)
from src.models.language_model import Completion, ModelDocument
from src.models.schemas import IntakeQuestion, LlmResponse


@dataclass
class StubModel:
    content: str
    followup: str = '{"field":"repair","text":"When was the repair?"}'
    inputs: list[tuple[object, ModelDocument | None]] = field(default_factory=list)

    def complete(
        self,
        *,
        instructions: str,
        text: str,
        response_model: type[LlmResponse],
        response_schema: dict[str, object] | None = None,
    ) -> Completion:
        self.inputs.append((json.loads(text), None))
        if response_model is IntakeQuestion:
            return Completion(self.followup, "test/model", None, 10, 5, None)
        return Completion(self.content, "test/model", None, 10, 5, None)

    def complete_document(
        self,
        *,
        instructions: str,
        text: str,
        document: ModelDocument,
        response_model: type[LlmResponse],
        response_schema: dict[str, object] | None = None,
    ) -> Completion:
        self.inputs.append((json.loads(text), document))
        return Completion(self.content, "test/model", None, 10, 5, None)


def test_repair_date_followup_uses_current_question() -> None:
    model = StubModel(
        '{"restaurant": "Maple Diner", "incidents": [], "repair": "date_needed"}'
    )

    first, question = advance_intake(
        Draft(), "I own Maple Diner and the system was repaired.", model
    )
    model.content = '{"restaurant": null, "incidents": [], "repair": "2026-11-10"}'
    final, final_question = advance_intake(
        first, "November 10, 2026", model, previous_question=question
    )
    followup_context, _ = model.inputs[-1]

    assert (
        question.field if question else None,
        followup_context,
        final,
        final_question,
    ) == (
        "repair",
        {
            "draft": {
                "restaurant": {"value": "Maple Diner", "alternative": None},
                "incidents": [],
                "repair": {"value": "date_needed", "alternative": None},
            },
            "question": question.text if question else None,
            "applicant_message": "November 10, 2026",
            "attachment_name": None,
            "attachment_text": None,
        },
        Draft(Claim("Maple Diner"), Claim("2026-11-10")),
        None,
    )


def test_attachment_can_answer_repair_before_restaurant_name() -> None:
    model = StubModel('{"restaurant": null, "incidents": [], "repair": "2026-11-10"}')
    document = ModelDocument("service.pdf", "application/pdf", b"%PDF-1.5")

    model.followup = (
        '{"field":"restaurant","text":"Which restaurant is on this record?"}'
    )
    draft, question = advance_intake(Draft(), "", model, document=document)
    _, sent_document = model.inputs[0]

    assert (draft, question.field if question else None, sent_document) == (
        Draft(repair=Claim("2026-11-10")),
        "restaurant",
        document,
    )


def test_conflicting_upload_prompts_for_applicant_confirmation() -> None:
    original = Draft(Claim("Maple Diner"), Claim("2026-11-10"))
    model = StubModel('{"restaurant": null, "incidents": [], "repair": "2026-11-12"}')

    conflict, question = advance_intake(
        original, "", model, document_text="Repaired 2026-11-12."
    )
    resolved, _ = advance_intake(
        conflict, "November 12 is correct.", model, previous_question=question
    )

    assert (conflict, question.field if question else None, resolved) == (
        Draft(Claim("Maple Diner"), Claim("2026-11-10", "2026-11-12")),
        "repair",
        Draft(Claim("Maple Diner"), Claim("2026-11-12")),
    )


@pytest.mark.parametrize("answer", ["not_repaired", "unknown"])
def test_explicit_repair_answers_can_complete_intake(answer: str) -> None:
    draft = Draft(Claim("Maple Diner"))
    model = StubModel(
        json.dumps({"restaurant": None, "incidents": [], "repair": answer})
    )

    result, question = advance_intake(
        draft, "I don’t know." if answer == "unknown" else "No.", model
    )

    assert (result.repair, question) == (Claim(answer), None)


@pytest.mark.parametrize(
    "response", ["{}", '{"restaurant": null, "incidents": [], "repair": "11/10"}']
)
def test_invalid_model_output_does_not_change_draft(response: str) -> None:
    model = StubModel(response)
    draft = Draft(Claim("Maple Diner"))

    with pytest.raises(IntakeError):
        advance_intake(draft, "November 10", model)


def test_later_unanswered_fields_preserve_existing_claims() -> None:
    model = StubModel('{"restaurant": null, "incidents": [], "repair": null}')
    draft = Draft(Claim("Maple Diner"), Claim("2026-11-10"))

    result, question = advance_intake(draft, "Thanks.", model)

    assert result == draft


@pytest.mark.parametrize("field", ["restaurant", "incidents"])
def test_model_chooses_between_unresolved_fields(field: Field) -> None:
    wording = (
        "Which business is applying?"
        if field == "restaurant"
        else "What incidents have you experienced?"
    )
    model = StubModel("{}", followup=json.dumps({"field": field, "text": wording}))

    question = next_question(Draft(), model, "I need fire coverage.", None)

    assert question == Question(field=field, text=wording)


def test_rejects_question_about_answered_field() -> None:
    model = StubModel("{}", '{"field":"restaurant","text":"Which restaurant?"}')
    draft = Draft(Claim("Maple Diner"))

    with pytest.raises(IntakeError, match="Invalid follow-up"):
        next_question(draft, model, "", None)


def test_water_damage_completes_without_a_suppression_question() -> None:
    incident = "A burst pipe damaged the dining room on December 1."
    model = StubModel(
        json.dumps(
            {"restaurant": "Maple Diner", "incidents": [incident], "repair": None}
        )
    )

    result = advance_intake(Draft(), f"Maple Diner: {incident}", model)

    assert result == (
        Draft(restaurant=Claim("Maple Diner"), incidents=(incident,)),
        None,
    )
