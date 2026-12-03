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
    incidents: tuple[str, ...] = ()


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
