"""Scoring rubrics and deterministic point calculation for kitchen fire risk."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal, get_args

from pydantic import Field

from src.agents.risk_scoring.records import RecordStore
from src.models.schemas import ForbidExtra

type CookingCategory = Literal["oven_reheat", "open_flame", "frying_wok_solid_fuel"]
type SuppressionCategory = Literal["current", "inapplicable", "failed"]
type ExhaustCategory = Literal["current", "inapplicable", "overdue_or_defective"]
type LossCategory = Literal["zero", "one", "two_or_more"]

REQUIRED_CATEGORIES: dict[str, tuple[str, ...]] = {
    "cooking": get_args(CookingCategory.__value__),
    "suppression": get_args(SuppressionCategory.__value__),
    "exhaust": get_args(ExhaustCategory.__value__),
    "losses": get_args(LossCategory.__value__),
}

POINTS: dict[str, dict[str, int]] = {
    "cooking": {"oven_reheat": 0, "open_flame": 2, "frying_wok_solid_fuel": 4},
    "suppression": {"current": 0, "inapplicable": 0, "failed": 10},
    "exhaust": {"current": 0, "inapplicable": 0, "overdue_or_defective": 3},
    "losses": {"zero": 0, "one": 1, "two_or_more": 3},
}


class RubricError(ValueError):
    """The requested scoring rubric is unknown or invalid."""


@dataclass(frozen=True)
class Rubric:
    version: str
    points: Mapping[str, Mapping[str, int]]
    instructions: str | None = None

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise RubricError("Rubric version must be non-empty.")
        for factor, categories in REQUIRED_CATEGORIES.items():
            if factor not in self.points:
                raise RubricError(
                    f"Rubric '{self.version}' is missing factor '{factor}'."
                )
            weights = self.points[factor]
            for category in categories:
                if category not in weights:
                    raise RubricError(
                        f"Rubric '{self.version}' is missing category '{factor}.{category}'."
                    )
                value = weights[category]
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise RubricError(
                        f"Rubric '{self.version}' weight for '{factor}.{category}' must be a non-negative integer."
                    )
        if self.instructions is not None and not self.instructions.strip():
            raise RubricError("Rubric instructions must be non-empty when provided.")


R1 = Rubric(version="R1", points=POINTS)
DEFAULT_RUBRIC = R1
RUBRICS: Mapping[str, Rubric] = {R1.version: R1}


def get_rubric(version: str, registry: Mapping[str, Rubric] = RUBRICS) -> Rubric:
    try:
        return registry[version]
    except KeyError as error:
        raise RubricError(f"Unknown rubric version: {version}") from error


class Finding(ForbidExtra):
    reason: str = Field(min_length=1)
    evidence_ids: list[str]
    missing_evidence: str | None


class Scenario(ForbidExtra):
    cooking: CookingCategory
    suppression: SuppressionCategory
    exhaust: ExhaustCategory
    losses: LossCategory


class Findings(ForbidExtra):
    cooking: Finding
    suppression: Finding
    exhaust: Finding
    losses: Finding
    scenarios: list[Scenario] = Field(min_length=1)


def validate_factor_sources(findings: Findings, store: RecordStore) -> None:
    records = {entry["id"]: entry["provider"] for entry in store.index}
    source_rules = {
        "cooking": {"inspections", "service-records"},
        "suppression": {"inspections", "service-records"},
        "exhaust": {"inspections", "service-records"},
        "losses": {"loss-runs"},
    }
    for factor, sources in source_rules.items():
        finding = getattr(findings, factor)
        if not finding.evidence_ids:
            continue
        if not set(finding.evidence_ids) <= records.keys():
            raise AssessmentError(f"{factor} cites a record outside the case.")
        relevant = [
            store.records[record_id]
            for record_id in finding.evidence_ids
            if records[record_id] in sources
        ]
        if factor == "exhaust":
            relevant = [
                item
                for item in relevant
                if (item.model_extra or {}).get("kind") == "exhaust"
            ]
        if not relevant and not finding.missing_evidence:
            raise AssessmentError(f"{factor} needs evidence from an applicable source.")
        if (
            not relevant
            and len({getattr(row, factor) for row in findings.scenarios}) == 1
        ):
            raise AssessmentError(f"Unverified {factor} cannot use a single category.")


class Assessment(ForbidExtra):
    premises_id: str
    as_of: date
    rubric: str = Field(default=DEFAULT_RUBRIC.version, min_length=1)
    findings: Findings
    possible_points: dict[str, list[int]]
    possible_totals: list[int]


class AssessmentError(ValueError):
    """The assessment is unsupported by the inspected evidence."""


def calculate(
    site: str,
    cutoff: date,
    findings: Findings,
    opened: set[str],
    rubric: Rubric = DEFAULT_RUBRIC,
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
        breakdown[factor] = sorted({rubric.points[factor][c] for c in categories})
    totals = {sum(rubric.points[k][v] for k, v in s.items()) for s in scenarios}
    return Assessment(
        premises_id=site,
        as_of=cutoff,
        rubric=rubric.version,
        findings=findings,
        possible_points=breakdown,
        possible_totals=sorted(totals),
    )
