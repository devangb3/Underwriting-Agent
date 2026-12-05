from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from itertools import repeat

import pytest

from src.agents.intake.agent import IntakeError, extract_application
from src.models.domain import Application
from src.models.language_model import Completion
from src.models.schemas import LlmResponse


@dataclass(frozen=True)
class _StubModel:
    replies: Iterator[str]

    def complete(
        self,
        *,
        instructions: str,
        text: str,
        response_model: type[LlmResponse],
        response_schema: dict[str, object] | None = None,
    ) -> Completion:
        return Completion(next(self.replies), "stub/model", None, 10, 5, None)


@pytest.mark.parametrize(
    ("narrative", "response", "repair"),
    [
        (
            "Maple Diner reports a November 10, 2026 repair.",
            '{"restaurant": " Maple Diner ", "property_details": [], "incidents": [], "reported_repair": "2026-11-10"}',
            date(2026, 11, 10),
        ),
        (
            "Maple Diner requests fire coverage.",
            '{"restaurant": "Maple Diner", "property_details": [], "incidents": [], "reported_repair": null}',
            None,
        ),
    ],
    ids=["dated-repair", "no-repair-date"],
)
def test_extract_application_preserves_reported_claims(
    narrative: str, response: str, repair: date | None
) -> None:
    model = _StubModel(repeat(response))

    application, _ = extract_application(narrative, model)

    assert application == Application("Maple Diner", repair)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        ("not JSON", "invalid JSON"),
        ('{"restaurant": "Diner"}', "invalid application claims"),
        (
            '{"restaurant": null, "property_details": [], "incidents": [], "reported_repair": null}',
            "Restaurant name",
        ),
        (
            '{"restaurant": "Diner", "property_details": [], "incidents": [], "reported_repair": "2026-02-30"}',
            "YYYY-MM-DD",
        ),
        (
            '{"restaurant": "Diner", "property_details": [], "incidents": [], "reported_repair": "20261110"}',
            "YYYY-MM-DD",
        ),
    ],
    ids=[
        "invalid-json",
        "missing-fields",
        "null-restaurant",
        "impossible-date",
        "compact-date",
    ],
)
def test_extract_application_rejects_invalid_model_claims(
    response: str, message: str
) -> None:
    model = _StubModel(repeat(response))

    with pytest.raises(IntakeError, match=message):
        extract_application("I own a diner.", model)


def test_extract_application_requires_narrative() -> None:
    model = _StubModel(iter(("unused",)))

    with pytest.raises(IntakeError, match="Application text is required"):
        extract_application("  ", model)


def test_extract_application_keeps_distinct_incidents() -> None:
    narrative = "Maple Diner had a kitchen fire in June and a break-in in August."
    model = _StubModel(
        iter(
            (
                '{"restaurant":"Maple Diner","reported_repair":null,"property_details": [], "incidents":["Kitchen fire in June","Break-in in August"]}',
            )
        )
    )

    application, _ = extract_application(narrative, model)

    assert application == Application(
        "Maple Diner", incidents=("Kitchen fire in June", "Break-in in August")
    )


def test_intake_recovers_from_malformed_repair_date() -> None:
    rejected = '{"restaurant":"Maple Diner","property_details":[],"incidents":[],"reported_repair":"November 10, 2026"}'
    corrected = rejected.replace("November 10, 2026", "2026-11-10")
    model = _StubModel(iter((rejected, corrected)))

    application, _ = extract_application(
        "Maple Diner repaired F1 on November 10, 2026.", model
    )

    assert application.reported_repair == date(2026, 11, 10)


def test_whitespace_restaurant_rejected():
    from src.agents.intake.agent import application_from_reply

    claims = '{"restaurant":"   ","reported_repair":null,"incidents":[],"property_details":[]}'

    with pytest.raises(IntakeError, match="Restaurant name"):
        application_from_reply(claims)
