import json
from dataclasses import dataclass, field

import pytest

from src import config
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


def _interview_on_repair_date_followup():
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

    return question, followup_context, final, final_question


def test_interview_on_repair_date_followup_asks_repair_question():
    question, _, _, _ = _interview_on_repair_date_followup()

    assert (question.field if question else None) == "repair"


def test_interview_on_repair_date_followup_sends_question_context():
    question, followup_context, _, _ = _interview_on_repair_date_followup()

    assert followup_context == {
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
    }


def test_interview_on_repair_date_followup_updates_draft():
    _, _, final, _ = _interview_on_repair_date_followup()

    assert final == Draft(Claim("Maple Diner"), Claim("2026-11-10"))


def test_interview_on_repair_date_followup_selects_next_question():
    _, _, _, final_question = _interview_on_repair_date_followup()

    assert final_question == Question(PropertyField.PREMISES, "Which location?")


def _interview_with_early_attachment():
    model = StubModel(
        '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": "2026-11-10"}'
    )
    document = ModelDocument("service.pdf", "application/pdf", b"%PDF-1.5")

    model.followup = (
        '{"field":"restaurant","text":"Which restaurant is on this record?"}'
    )
    draft, question = advance_intake(Draft(), "", model, document=document)
    _, sent_document = model.inputs[0]

    return draft, question, sent_document, document


def test_interview_with_early_attachment_fills_repair_claim():
    draft, _, _, _ = _interview_with_early_attachment()

    assert draft == Draft(repair=Claim("2026-11-10"))


def test_interview_with_early_attachment_asks_restaurant_name():
    _, question, _, _ = _interview_with_early_attachment()

    assert (question.field if question else None) == "restaurant"


def test_interview_with_early_attachment_forwards_attachment():
    _, _, sent_document, document = _interview_with_early_attachment()

    assert sent_document == document


def _interview_with_conflicting_upload():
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

    return conflict, question, resolved


def test_interview_with_conflicting_upload_stores_conflicting_claim():
    conflict, _, _ = _interview_with_conflicting_upload()

    assert conflict == Draft(Claim("Maple Diner"), Claim("2026-11-10", "2026-11-12"))


def test_interview_with_conflicting_upload_asks_for_confirmation():
    _, question, _ = _interview_with_conflicting_upload()

    assert (question.field if question else None) == "repair"


def test_interview_with_conflicting_upload_resolves_confirmed_claim():
    _, _, resolved = _interview_with_conflicting_upload()

    assert resolved == Draft(Claim("Maple Diner"), Claim("2026-11-12"))


def _interview_with_explicit_repair_status(answer: str):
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

    return result, question


REPAIR_ANSWERS = pytest.mark.parametrize("answer", ["not_repaired", "unknown"])


@REPAIR_ANSWERS
def test_interview_with_explicit_repair_status_preserves_repair_claim(
    answer,
):
    result, _ = _interview_with_explicit_repair_status(answer)

    assert result.repair == Claim(answer)


@REPAIR_ANSWERS
def test_interview_with_explicit_repair_status_asks_equipment_question(
    answer,
):
    _, question = _interview_with_explicit_repair_status(answer)

    assert question == Question(
        PropertyField.COOKING_EQUIPMENT, "What equipment is in use?"
    )


def _interview_on_repair_date_retraction(message: str, repair: str, question: Question):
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

    return revised, followup


REPAIR_CORRECTIONS = pytest.mark.parametrize(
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
    ids=["withdraw-date", "request-date"],
)


@REPAIR_CORRECTIONS
def test_interview_on_repair_date_retraction_replaces_repair_date(
    message, repair, question
):
    revised, _ = _interview_on_repair_date_retraction(message, repair, question)

    assert revised.repair == Claim(repair)


@REPAIR_CORRECTIONS
def test_interview_on_repair_date_retraction_selects_next_question(
    message, repair, question
):
    _, followup = _interview_on_repair_date_retraction(message, repair, question)

    assert followup == question


# One extraction call, MAX_RETRIES corrections, then one follow-up question call.
EXTRACTION_ATTEMPTS_PLUS_FOLLOWUP = 1 + config.MAX_RETRIES + 1


def _interview_with_invalid_extraction(response: str):
    model = StubModel(response)
    draft = Draft(Claim("Maple Diner"))

    model.followup = (
        '{"field":"cooking_equipment","text":"Which equipment was serviced?"}'
    )

    result, question = advance_intake(draft, "November 10", model)
    feedback, _ = model.inputs[-1]

    return result, draft, question, feedback, model


INVALID_EXTRACTIONS = pytest.mark.parametrize(
    "response",
    [
        "{}",
        '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": "11/10"}',
    ],
    ids=["missing-fields", "invalid-repair-date"],
)


@INVALID_EXTRACTIONS
def test_interview_with_invalid_extraction_preserves_draft(response):
    result, draft, _, _, _ = _interview_with_invalid_extraction(response)

    assert result == draft


@INVALID_EXTRACTIONS
def test_interview_with_invalid_extraction_continues_interview(response):
    _, _, question, _, _ = _interview_with_invalid_extraction(response)

    assert bool(question)


@INVALID_EXTRACTIONS
def test_interview_with_invalid_extraction_sends_extraction_feedback(response):
    _, _, _, feedback, _ = _interview_with_invalid_extraction(response)

    assert isinstance(feedback, dict) and bool(feedback.get("extraction_errors"))


@INVALID_EXTRACTIONS
def test_interview_with_invalid_extraction_bounds_attempts(response):
    _, _, _, _, model = _interview_with_invalid_extraction(response)

    assert len(model.inputs) == EXTRACTION_ATTEMPTS_PLUS_FOLLOWUP


def test_later_unanswered_fields_preserve_existing_claims() -> None:
    model = StubModel(
        '{"action": "collect", "restaurant": null, "property_details": [], "incidents": [], "incident_updates": [], "repair": null}'
    )
    draft = Draft(Claim("Maple Diner"), Claim("2026-11-10"))

    model.followup = '{"field":"cooking_equipment","text":"What equipment is in use?"}'
    result, _ = advance_intake(draft, "Thanks.", model)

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


def _interview_with_invalid_incident_update(
    indexes: list[int],
):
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

    return result, draft, question, model


INVALID_INCIDENT_INDEXES = pytest.mark.parametrize(
    "indexes",
    [[1], [0, 0], [-1]],
    ids=["out-of-range", "duplicate-index", "negative-index"],
)


@INVALID_INCIDENT_INDEXES
def test_interview_with_invalid_incident_update_preserves_draft(
    indexes,
):
    result, draft, _, _ = _interview_with_invalid_incident_update(indexes)

    assert result == draft


@INVALID_INCIDENT_INDEXES
def test_interview_with_invalid_incident_update_preserves_followup(
    indexes,
):
    _, _, question, _ = _interview_with_invalid_incident_update(indexes)

    assert question == Question(
        PropertyField.PREMISES, "I couldn’t reliably read that submission. Which site?"
    )


@INVALID_INCIDENT_INDEXES
def test_interview_with_invalid_incident_update_bounds_attempts(
    indexes,
):
    _, _, _, model = _interview_with_invalid_incident_update(indexes)

    assert len(model.inputs) == EXTRACTION_ATTEMPTS_PLUS_FOLLOWUP


def _interview_with_documented_property(
    site: str, equipment: str, test: str, repair: str | None, post_test: str | None
):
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

    return draft, facts, question


PROPERTY_CASES = pytest.mark.parametrize(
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
    ids=["bakery", "takeaway", "diner"],
)


@PROPERTY_CASES
def test_interview_with_documented_property_extracts_property_details(
    site, equipment, test, repair, post_test
):
    draft, facts, _ = _interview_with_documented_property(
        site, equipment, test, repair, post_test
    )

    assert draft.property_details == {key: Claim(value) for key, value in facts.items()}


@PROPERTY_CASES
def test_interview_with_documented_property_selects_next_question(
    site, equipment, test, repair, post_test
):
    _, _, question = _interview_with_documented_property(
        site, equipment, test, repair, post_test
    )

    assert question is None


def _interview_with_ineligible_question():
    draft = Draft(Claim("Maple Diner"))
    model = StubModel(
        "{}",
        followup='{"field":"restaurant","text":"What name?"}',
        correction='{"field":"premises","text":"Which site?"}',
    )

    question = next_question(draft, model, None)
    feedback, _ = model.inputs[1]

    return question, feedback


def test_interview_with_ineligible_question_asks_eligible_question():
    question, _ = _interview_with_ineligible_question()

    assert question == Question(PropertyField.PREMISES, "Which site?")


def test_interview_with_ineligible_question_sends_field_feedback():
    _, feedback = _interview_with_ineligible_question()

    assert (
        feedback["validation_errors"][0]["field"]
        if isinstance(feedback, dict)
        else None
    ) == ["field"]


def _interview_with_invalid_image_repair_date():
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

    return draft, resent, document, feedback


def test_interview_with_invalid_image_repair_date_corrects_date():
    draft, _, _, _ = _interview_with_invalid_image_repair_date()

    assert draft.repair.value == "2026-11-10"


def test_interview_with_invalid_image_repair_date_resends_original_attachment():
    _, resent, document, _ = _interview_with_invalid_image_repair_date()

    assert resent == document


def test_interview_with_invalid_image_repair_date_sends_field_feedback():
    _, _, _, feedback = _interview_with_invalid_image_repair_date()

    assert (
        feedback["validation_errors"][0]["field"]
        if isinstance(feedback, dict)
        else None
    ) == ["repair"]


def _interview_with_declined_turn():
    draft = Draft(Claim("Maple Diner"))
    model = StubModel(
        '{"action":"decline","restaurant":null,"repair":null,"property_details":[],'
        '"incidents":["A diner reports suspected poisoning."],"incident_updates":[]}'
    )

    refusal = None
    try:
        advance_intake(
            draft, "I feel sick after eating. What remedies can I try?", model
        )
    except OutsideIntakeScope as error:
        refusal = str(error)

    return refusal, draft, model


def test_interview_with_declined_turn_reports_refusal():
    refusal, _, _ = _interview_with_declined_turn()

    assert (
        refusal
        == "I can only help with restaurant fire coverage applications. I can’t assist with that request."
    )


def test_interview_with_declined_turn_preserves_incidents():
    _, draft, _ = _interview_with_declined_turn()

    assert draft.incidents == ()


def test_interview_with_declined_turn_skips_followup():
    _, _, model = _interview_with_declined_turn()

    assert len(model.inputs) == 1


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
    ids=["blank-premises", "overlong-restaurant"],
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
