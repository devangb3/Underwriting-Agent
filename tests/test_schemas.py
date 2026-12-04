import pytest

from src.agents.intake.errors import IntakeError
from src.models.schemas import ApplicationClaims, IntakeTurnClaims, load_llm_json


def test_load_llm_json_parses_application_claims() -> None:
    claims = load_llm_json(
        ApplicationClaims,
        '{"restaurant": "Maple Diner", "property_details": [], "incidents": [], "reported_repair": null}',
    )

    assert claims.restaurant == "Maple Diner"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not JSON", "invalid JSON"),
        ('{"restaurant": "Diner"}', "invalid application claims"),
        (
            '{"restaurant": null, "property_details": [], "incidents": [], "repair": "11/10", "extra": true}',
            "invalid application claims",
        ),
    ],
    ids=["invalid-json", "missing-fields", "unexpected-field"],
)
def test_load_llm_json_rejects_invalid_payload(content: str, message: str) -> None:
    with pytest.raises(IntakeError, match=message):
        load_llm_json(IntakeTurnClaims, content)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"repair": "20261110"}, "YYYY-MM-DD"),
        ({"restaurant": " "}, "restaurant name"),
        (
            {"property_details": [{"field": "premises", "answer": "D17"}] * 2},
            "each property field",
        ),
    ],
    ids=["compact-date", "blank-restaurant", "duplicate-property"],
)
def test_extracted_claim_constraints(overrides, message):
    from pydantic import ValidationError

    from src.models.schemas import IntakeTurnClaims

    claims = dict(
        action="collect",
        restaurant=None,
        repair=None,
        incidents=[],
        incident_updates=[],
        property_details=[],
    )

    with pytest.raises(ValidationError, match=message):
        IntakeTurnClaims.model_validate({**claims, **overrides})


def test_question_schema_without_properties_is_preserved(monkeypatch):
    from src.models import schemas

    monkeypatch.setattr(
        schemas, "openrouter_json_schema", lambda model: {"type": "object"}
    )

    assert schemas.intake_question_schema(["restaurant"]) == {"type": "object"}
