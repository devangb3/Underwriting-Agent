"""Version R1 of the teaching rubric for kitchen fire risk."""

from datetime import date
from typing import Literal

from pydantic import Field

from src.models.schemas import ForbidExtra

POINTS = {
    "cooking": {"oven_reheat": 0, "open_flame": 2, "frying_wok_solid_fuel": 4},
    "suppression": {"current": 0, "inapplicable": 0, "failed": 10},
    "exhaust": {"current": 0, "inapplicable": 0, "overdue_or_defective": 3},
    "losses": {"zero": 0, "one": 1, "two_or_more": 3},
}


class Finding(ForbidExtra):
    reason: str = Field(min_length=1)
    evidence_ids: list[str]
    missing_evidence: str | None


class Scenario(ForbidExtra):
    cooking: Literal["oven_reheat", "open_flame", "frying_wok_solid_fuel"]
    suppression: Literal["current", "inapplicable", "failed"]
    exhaust: Literal["current", "inapplicable", "overdue_or_defective"]
    losses: Literal["zero", "one", "two_or_more"]


class Findings(ForbidExtra):
    cooking: Finding
    suppression: Finding
    exhaust: Finding
    losses: Finding
    scenarios: list[Scenario] = Field(min_length=1)


class Assessment(ForbidExtra):
    premises_id: str
    as_of: date
    rubric: Literal["R1"] = "R1"
    findings: Findings
    possible_points: dict[str, list[int]]
    possible_totals: list[int]


class AssessmentError(ValueError):
    """The assessment is unsupported by the inspected evidence."""


def calculate(
    site: str, cutoff: date, findings: Findings, opened: set[str]
) -> Assessment:
    scenarios = [s.model_dump() for s in findings.scenarios]
    breakdown = {}
    for factor, finding in (
        ("cooking", findings.cooking),
        ("suppression", findings.suppression),
        ("exhaust", findings.exhaust),
        ("losses", findings.losses),
    ):
        if set(finding.evidence_ids) - opened:
            raise AssessmentError(f"{factor} cites an unopened record.")
        categories = {s[factor] for s in scenarios}
        if (
            len(categories) > 1 or not finding.evidence_ids
        ) and not finding.missing_evidence:
            raise AssessmentError(f"Identify the missing evidence for {factor}.")
        if not finding.evidence_ids and len(categories) == 1:
            raise AssessmentError(
                f"Unverified {factor} cannot be assigned a single category."
            )
        breakdown[factor] = sorted({POINTS[factor][c] for c in categories})
    totals = {sum(POINTS[k][v] for k, v in s.items()) for s in scenarios}
    return Assessment(
        premises_id=site,
        as_of=cutoff,
        findings=findings,
        possible_points=breakdown,
        possible_totals=sorted(totals),
    )
