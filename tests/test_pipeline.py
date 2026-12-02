from datetime import date

import pytest

from src.agents.enrichment.agent import enrichment_agent
from src.agents.intake.agent import intake_agent
from src.agents.recommendation.agent import recommendation_agent
from src.agents.risk_scoring.agent import risk_scoring_agent
from src.controllers.pipeline import review
from src.models.domain import Application, Assessment, Findings, Inspection, Suppression

DINER = Application("Diner", date(2026, 11, 10))


def test_intake_normalizes_name() -> None:
    raw = Application(" Diner ", DINER.reported_repair)
    result = intake_agent(raw)
    assert result == DINER


def test_blank_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="Restaurant name"):
        intake_agent(Application(" "))


@pytest.mark.parametrize(
    ("inspection", "expected"),
    [
        (None, Suppression.UNVERIFIED),
        (Inspection(date(2026, 11, 1), False), Suppression.UNVERIFIED),
        (Inspection(date(2026, 11, 10), False), Suppression.UNVERIFIED),
        (Inspection(date(2026, 11, 11), False), Suppression.FAILED),
        (Inspection(date(2026, 11, 11), True), Suppression.WORKING),
    ],
)
def test_enrichment_preserves_evidence(
    inspection: Inspection | None, expected: Suppression
) -> None:
    result = enrichment_agent(DINER, inspection)
    assert result == Findings(DINER, inspection, expected)


def test_scoring_preserves_uncertainty() -> None:
    findings = Findings(DINER, None, Suppression.UNVERIFIED)
    result = risk_scoring_agent(findings)
    assert result == Assessment(findings, 0, 10)


def test_recommendation_identifies_missing_evidence() -> None:
    assessment = Assessment(Findings(DINER, None, Suppression.UNVERIFIED), 0, 10)
    result = recommendation_agent(assessment)
    assert (
        result == "Refer: request dated evidence confirming suppression is operational."
    )


@pytest.mark.parametrize(("working", "decision"), [(True, "Approve"), (False, "Deny")])
def test_review_with_followup_inspection(working: bool, decision: str) -> None:
    followup = Inspection(date(2026, 11, 12), working)
    result = review(DINER, followup)
    assert result.startswith(decision)
