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
)
def test_load_llm_json_rejects_invalid_payload(content: str, message: str) -> None:
    with pytest.raises(IntakeError, match=message):
        load_llm_json(IntakeTurnClaims, content)
