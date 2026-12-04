import json
from dataclasses import dataclass, field

import pytest

from src.agents.intake.errors import IntakeError, OutsideIntakeScope
from src.agents.intake.interview import (
    Claim,
    Draft,
    Field,
    Question,
    advance_intake,
    next_question,
)
from src.models.domain import PropertyField
from src.models.language_model import Completion, ModelDocument
from src.models.schemas import IntakeQuestion, LlmResponse


@dataclass
class StubModel:
    content: str
    followup: str = '{"field":"repair","text":"When was the repair?"}'
    correction: str | None = None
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
        if self.correction and "validation_errors" in json.loads(text):
            return Completion(self.correction, "test/model", None, 10, 5, None)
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
        if self.correction and "validation_errors" in json.loads(text):
            return Completion(self.correction, "test/model", None, 10, 5, None)
        return Completion(self.content, "test/model", None, 10, 5, None)


def test_repair_date_followup_uses_current_question() -> None:
    model = StubModel(
        '{"action": "collect", "restaurant": "Maple Diner", "property_details": [], "incidents": [], "incident_updates": [], "repair": "date_needed"}'
    )

    first, question = advance_intake(
        Draft(), "I own Maple Diner and the system was repaired.", model
    )
    model.content = '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": "2026-11-10"}'
    model.followup = '{"field":"premises","text":"Which location?"}'
    final, final_question = advance_intake(
        first, "November 10, 2026", model, previous_question=question
    )
    followup_context, _ = model.inputs[-2]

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
                "property_details": {},
                "incidents": [],
                "repair": {"value": "date_needed", "alternative": None},
            },
            "question": question.text if question else None,
            "applicant_message": "November 10, 2026",
            "attachment_name": None,
            "attachment_text": None,
        },
        Draft(Claim("Maple Diner"), Claim("2026-11-10")),
        Question(PropertyField.PREMISES, "Which location?"),
    )


def test_attachment_can_answer_repair_before_restaurant_name() -> None:
    model = StubModel(
        '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": "2026-11-10"}'
    )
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
    model = StubModel(
        '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": "2026-11-12"}'
    )

    conflict, question = advance_intake(
        original, "", model, document_text="Repaired 2026-11-12."
    )
    model.followup = (
        '{"field":"fire_controls","text":"What protects the cooking line?"}'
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
def test_explicit_repair_answers_allow_equipment_followup(answer: str) -> None:
    draft = Draft(Claim("Maple Diner"))
    model = StubModel(
        json.dumps(
            {
                "action": "collect",
                "restaurant": None,
                "property_details": [],
                "incidents": [],
                "incident_updates": [],
                "repair": answer,
            }
        )
    )

    model.followup = '{"field":"cooking_equipment","text":"What equipment is in use?"}'
    result, question = advance_intake(
        draft, "I don’t know." if answer == "unknown" else "No.", model
    )

    assert (result.repair, question) == (
        Claim(answer),
        Question(PropertyField.COOKING_EQUIPMENT, "What equipment is in use?"),
    )


@pytest.mark.parametrize(
    ("message", "repair", "question"),
    [
        (
            "Correction: I don't know the repair date.",
            "unknown",
            Question(PropertyField.PREMISES, "Which site?"),
        ),
        (
            "Correction: it was repaired, but I haven't provided the date yet.",
            "date_needed",
            Question("repair", "When was it repaired?"),
        ),
    ],
)
def test_applicant_can_retract_previously_reported_repair_date(
    message: str, repair: str, question: Question
) -> None:
    draft = Draft(Claim("Maple Diner"), Claim("2026-11-10"))
    model = StubModel(
        json.dumps(
            {
                "action": "collect",
                "restaurant": None,
                "property_details": [],
                "incidents": [],
                "incident_updates": [],
                "repair": repair,
            }
        ),
        followup=json.dumps({"field": question.field, "text": question.text}),
    )

    revised, followup = advance_intake(draft, message, model)

    assert (revised.repair, followup) == (Claim(repair), question)


@pytest.mark.parametrize(
    "response",
    [
        "{}",
        '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": "11/10"}',
    ],
)
def test_invalid_model_output_does_not_change_draft(response: str) -> None:
    model = StubModel(response)
    draft = Draft(Claim("Maple Diner"))

    model.followup = (
        '{"field":"cooking_equipment","text":"Which equipment was serviced?"}'
    )

    result, question = advance_intake(draft, "November 10", model)
    feedback, _ = model.inputs[-1]

    assert (
        result,
        bool(question),
        isinstance(feedback, dict) and bool(feedback.get("extraction_errors")),
        len(model.inputs),
    ) == (draft, True, True, 3)


def test_later_unanswered_fields_preserve_existing_claims() -> None:
    model = StubModel(
        '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": null}'
    )
    draft = Draft(Claim("Maple Diner"), Claim("2026-11-10"))

    model.followup = '{"field":"cooking_equipment","text":"What equipment is in use?"}'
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

    question = next_question(Draft(), model, None)

    assert question == Question(field=field, text=wording)


def test_rejects_question_about_answered_field() -> None:
    model = StubModel("{}", '{"field":"restaurant","text":"Which restaurant?"}')
    draft = Draft(Claim("Maple Diner"))

    with pytest.raises(IntakeError, match="Choose an unresolved"):
        next_question(draft, model, None)


def test_water_damage_leads_to_a_property_question() -> None:
    incident = "A burst pipe damaged the dining room on December 1."
    model = StubModel(
        json.dumps(
            {
                "action": "collect",
                "restaurant": "Maple Diner",
                "property_details": [],
                "incidents": [incident],
                "incident_updates": [],
                "repair": None,
            }
        )
    )

    model.followup = '{"field":"premises","text":"At which premises?"}'
    result = advance_intake(Draft(), f"Maple Diner: {incident}", model)

    assert result == (
        Draft(restaurant=Claim("Maple Diner"), incidents=(incident,)),
        Question(PropertyField.PREMISES, "At which premises?"),
    )


def test_incident_correction_replaces_the_target_and_keeps_other_events() -> None:
    unchanged = "A kitchen fire damaged the hood in July."
    original = "A burst pipe damaged the dining room on December 1."
    revised = "A burst pipe damaged the storeroom on December 1."
    new = "An oven door broke on December 2."
    draft = Draft(Claim("Maple Diner"), incidents=(unchanged, original))
    model = StubModel(
        json.dumps(
            {
                "action": "collect",
                "restaurant": None,
                "property_details": [],
                "incidents": [new],
                "incident_updates": [{"index": 1, "account": revised}],
                "repair": None,
            }
        ),
        followup='{"field":"premises","text":"Which site?"}',
    )

    result, _ = advance_intake(
        draft, "The burst pipe damaged the storeroom. Also, " + new, model
    )

    assert result.incidents == (unchanged, revised, new)


@pytest.mark.parametrize("indexes", [[1], [0, 0], [-1]])
def test_invalid_incident_update_leaves_the_existing_account_intact(
    indexes: list[int],
) -> None:
    original = "A burst pipe damaged the dining room on December 1."
    draft = Draft(Claim("Maple Diner"), incidents=(original,))
    model = StubModel(
        json.dumps(
            {
                "action": "collect",
                "restaurant": None,
                "property_details": [],
                "incidents": [],
                "incident_updates": [
                    {"index": index, "account": "The storeroom flooded."}
                    for index in indexes
                ],
                "repair": None,
            }
        ),
        followup='{"field":"premises","text":"Which site?"}',
    )

    result, question = advance_intake(draft, "The storeroom flooded.", model)

    assert (result, question, len(model.inputs)) == (
        draft,
        Question(
            PropertyField.PREMISES,
            "I couldn’t reliably read that submission. Which site?",
        ),
        3,
    )


@pytest.mark.parametrize(
    ("site", "equipment", "test", "repair", "post_test"),
    [
        ("B12", "Ovens only", "Oven controls passed", None, None),
        ("F24", "Active fryer F2", "F2 failed; defect open", "not_repaired", None),
        (
            "D17",
            "Fryer F1 and grill",
            "F1 failed before repair",
            "2026-11-10",
            "No later test available",
        ),
    ],
)
def test_property_intake_for_documented_cases(
    site: str, equipment: str, test: str, repair: str | None, post_test: str | None
) -> None:
    facts = {
        PropertyField.PREMISES: site,
        PropertyField.COOKING_EQUIPMENT: equipment,
        PropertyField.FIRE_CONTROLS: "Controls cover the listed equipment",
        PropertyField.INSPECTION_TEST: test,
        PropertyField.EXHAUST_SERVICE: "Contractor cleaned the ducts in October",
        PropertyField.LOSS_HISTORY: "No fire losses",
        PropertyField.LOSS_PERIOD: "Past three years",
    }
    if post_test:
        facts[PropertyField.POST_REPAIR_TEST] = post_test
    response = {
        "action": "collect",
        "incident_updates": [],
        "restaurant": site,
        "repair": repair,
        "incidents": [],
        "property_details": [
            {"field": key, "answer": value} for key, value in facts.items()
        ],
    }
    model = StubModel(json.dumps(response))

    draft, question = advance_intake(Draft(), " ".join(facts.values()), model)

    assert (draft.property_details, question) == (
        {key: Claim(value) for key, value in facts.items()},
        None,
    )


def test_chat_corrects_an_ineligible_question() -> None:
    draft = Draft(Claim("Maple Diner"))
    model = StubModel(
        "{}",
        followup='{"field":"restaurant","text":"What name?"}',
        correction='{"field":"premises","text":"Which site?"}',
    )

    question = next_question(draft, model, None)
    feedback, _ = model.inputs[1]

    assert (
        question,
        feedback["validation_errors"][0]["field"]
        if isinstance(feedback, dict)
        else None,
    ) == (Question(PropertyField.PREMISES, "Which site?"), ["field"])


def test_image_extraction_corrects_invalid_date_using_original_attachment() -> None:
    document = ModelDocument("service.png", "image/png", b"fixture")
    claims = {
        "action": "collect",
        "incident_updates": [],
        "restaurant": None,
        "repair": "2026-02-30",
        "property_details": [],
        "incidents": [],
    }
    model = StubModel(
        json.dumps(claims),
        followup='{"field":"restaurant","text":"Which restaurant?"}',
        correction=json.dumps({**claims, "repair": "2026-11-10"}),
    )

    draft, _ = advance_intake(Draft(), "", model, document=document)
    feedback, resent = model.inputs[1]

    assert (
        draft.repair.value,
        resent,
        feedback["validation_errors"][0]["field"]
        if isinstance(feedback, dict)
        else None,
    ) == ("2026-11-10", document, ["repair"])


def test_declined_turn_discards_even_populated_claims_and_skips_followup() -> None:
    draft = Draft(Claim("Maple Diner"))
    model = StubModel(
        '{"action":"decline","restaurant":null,"repair":null,"property_details":[],'
        '"incidents":["A diner reports suspected poisoning."],"incident_updates":[]}'
    )

    with pytest.raises(OutsideIntakeScope) as refusal:
        advance_intake(
            draft, "I feel sick after eating. What remedies can I try?", model
        )

    assert (str(refusal.value), draft.incidents, len(model.inputs)) == (
        "I can only help with restaurant fire coverage applications. I can’t assist with that request.",
        (),
        1,
    )


@pytest.mark.parametrize(
    ("label", "expected"),
    [("unknown", "Applicant is unsure"), ("2026-11-10", "2026-11-10")],
)
def test_repair_label(label, expected):
    from src.agents.intake.interview import repair_label

    assert repair_label(label) == expected


def test_empty_turn_requires_input():
    with pytest.raises(IntakeError, match="Enter an application"):
        advance_intake(Draft(), " ", StubModel(""))


def test_invalid_turn_on_complete_draft_preserves_validation_error():
    from src.agents.intake.errors import ModelOutputError

    draft = Draft(
        Claim("Diner"),
        Claim("unknown"),
        property_details={key: Claim("unknown") for key in PropertyField},
    )

    with pytest.raises(ModelOutputError):
        advance_intake(draft, "Additional details", StubModel("{}"))


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        (PropertyField.PREMISES, " ", "Property details"),
        ("restaurant", "x" * 201, "Restaurant name"),
    ],
)
def test_draft_rejects_invalid_claim(field, value, message):
    from src.agents.intake.interview import validate_value

    with pytest.raises(IntakeError, match=message):
        validate_value(field, value)


def test_upload_with_same_name_and_uncertain_repair_preserves_prior_claims():
    draft = Draft(Claim("Maple Diner"), Claim("2026-11-10"))
    model = StubModel(
        json.dumps(
            dict(
                action="collect",
                restaurant="MAPLE DINER",
                repair="unknown",
                property_details=[],
                incidents=[],
                incident_updates=[],
            )
        ),
        followup='{"field":"premises","text":"Which site?"}',
    )

    updated, _ = advance_intake(
        draft, "", model, document_text="Maple Diner. Repair date unknown."
    )

    assert updated == draft
