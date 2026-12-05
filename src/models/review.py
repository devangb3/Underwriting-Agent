"""Types shared by the underwriting review stages and their callers."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, PrivateAttr

from src.agents.risk_scoring.rubric import Assessment
from src.models.language_model import StructuredModel, TextModel
from src.models.tool_chat import ToolModel


@dataclass(frozen=True)
class ReviewModels:
    intake: StructuredModel
    enrichment: ToolModel
    scoring: ToolModel
    optimizer: TextModel
    evaluator: TextModel


type Stage = Literal["intake", "enrichment", "risk_scoring", "recommendation"]


class Verdict(StrEnum):
    APPROVE = "APPROVE"
    DENY = "DENY"
    REFER = "REFER"


type HandoffStatus = Literal["queued", "unavailable"]
type ReviewReason = Literal[
    "policy_referral",
    "stage_failed",
    "unexpected_error",
    "model_unavailable",
    "deadline_exceeded",
]


class Review(BaseModel):
    case_id: str
    as_of: date
    premises_id: str | None = None
    assessment: Assessment | None = None
    policy: str | None = None
    memo: str | None = None
    verdict: Verdict | None = None
    escalation: str | None = None
    failed_stage: Stage | None = None
    reason_code: ReviewReason | None = None
    handoff_status: HandoffStatus | None = None
    _evidence_snapshot: dict[str, object] | None = PrivateAttr(default=None)

    @property
    def evidence_snapshot(self) -> dict[str, object] | None:
        return self._evidence_snapshot

    def retain_evidence(self, evidence: dict[str, object]) -> None:
        self._evidence_snapshot = evidence
