"""Offline starter using a fictional fryer suppression policy."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class Suppression(StrEnum):
    WORKING = "working"
    FAILED = "failed"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class Application:
    restaurant: str
    reported_repair: date | None = None


@dataclass(frozen=True)
class Inspection:
    inspected_on: date
    working: bool


@dataclass(frozen=True)
class Findings:
    application: Application
    inspection: Inspection | None
    suppression: Suppression


@dataclass(frozen=True)
class Assessment:
    findings: Findings
    min_points: int
    max_points: int


def intake_agent(raw: Application) -> Application:
    name = raw.restaurant.strip()
    if not name:
        raise ValueError("Restaurant name is required")
    return Application(name, raw.reported_repair)


def enrichment_agent(
    application: Application, inspection: Inspection | None
) -> Findings:
    status = Suppression.UNVERIFIED
    if inspection is not None:
        if inspection.working:
            status = Suppression.WORKING
        elif (
            application.reported_repair is None
            or application.reported_repair < inspection.inspected_on
        ):
            status = Suppression.FAILED
    return Findings(application, inspection, status)


def risk_scoring_agent(findings: Findings) -> Assessment:
    # The starter rubric covers only the fryer suppression factor.
    points = {
        Suppression.WORKING: (0, 0),
        Suppression.FAILED: (10, 10),
        Suppression.UNVERIFIED: (0, 10),
    }
    return Assessment(findings, *points[findings.suppression])


def recommendation_agent(assessment: Assessment) -> str:
    if assessment.findings.suppression == Suppression.UNVERIFIED:
        return "Refer: request dated evidence confirming suppression is operational."
    if assessment.max_points >= 10:
        return "Deny: the demo policy excludes a verified suppression failure."
    return "Approve under the demo fryer suppression policy."


def review(raw: Application, inspection: Inspection | None) -> str:
    application = intake_agent(raw)
    findings = enrichment_agent(application, inspection)
    assessment = risk_scoring_agent(findings)
    return recommendation_agent(assessment)
