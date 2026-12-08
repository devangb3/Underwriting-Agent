"""Types shared by the underwriting review stages and their callers."""

from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel

from src.agents.recommendation.decision import Decision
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


class Review(BaseModel):
    case_id: str
    as_of: date
    premises_id: str | None = None
    assessment: Assessment | None = None
    policy: str | None = None
    decision: Decision | None = None
    memo: str | None = None
    escalation: str | None = None
    failed_stage: Stage | None = None
