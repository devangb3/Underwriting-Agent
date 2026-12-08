"""Typed contracts and domain exceptions for durable stage-to-stage message passing."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from src.agents.recommendation.policy import DEFAULT_POLICY_VERSION
from src.agents.risk_scoring.records import Case
from src.agents.risk_scoring.rubric import DEFAULT_RUBRIC, Assessment
from src.models.domain import Application
from src.models.review import Review, Stage
from src.models.schemas import ForbidExtra

type ReviewStatus = Literal["open", "decided", "human_review"]
type JobStatus = Literal["ready", "leased", "completed", "escalated"]
type AttemptOutcome = Literal[
    "succeeded", "retryable_error", "validation_error", "escalated"
]
type JsonObject = dict[str, object]


class WorkflowError(Exception):
    """Base error for durable underwriting workflow operations."""


class IdempotencyConflictError(WorkflowError):
    """An idempotency key was reused with a different submission payload."""


class CaseNotFoundError(WorkflowError):
    """The requested case or review version does not exist."""


class LeaseLostError(WorkflowError):
    """A worker tried to commit or update a job whose lease expired or changed."""


class BackpressureError(WorkflowError):
    """The intake queue has reached its configured ready-job limit."""


class IntakeJobInput(ForbidExtra):
    submission: str
    as_of: date
    repair_status: str | None = None


class EnrichmentJobInput(ForbidExtra):
    application: Application
    as_of: date
    repair_status: str | None = None


class RiskScoringJobInput(ForbidExtra):
    case: Case
    rubric_version: str = DEFAULT_RUBRIC.version


class RecommendationJobInput(ForbidExtra):
    case: Case
    assessment: Assessment
    policy_version: str = DEFAULT_POLICY_VERSION


class FinalDecision(ForbidExtra):
    premises_id: str
    as_of: str
    policy: str
    memo: str | None = None
    escalation: str | None = None


@dataclass(frozen=True)
class SubmissionReceipt:
    case_id: str
    review_version: int
    job_id: str
    initial_stage: Stage
    reused: bool = False


@dataclass(frozen=True)
class ClaimedJob:
    job_id: str
    case_id: str
    review_version: int
    stage: Stage
    input_payload: JsonObject
    lease_token: str
    lease_expires_at: datetime
    attempt_number: int
    rubric_version: str
    policy_version: str
    queue_wait_ms: int


@dataclass(frozen=True)
class HandoffRecord:
    case_id: str
    review_version: int
    stage: Stage
    output_payload: JsonObject
    committed_at: datetime


@dataclass(frozen=True)
class ReviewSnapshot:
    case_id: str
    review_version: int
    as_of: date
    rubric_version: str
    policy_version: str
    status: ReviewStatus
    final_decision: FinalDecision | None = None
    failed_stage: Stage | None = None
    escalation: str | None = None


@dataclass(frozen=True)
class QueueMetrics:
    ready_count: int
    leased_count: int
    oldest_ready_age_seconds: float | None


class ReviewProgress(BaseModel):
    """Persisted review status that a caller polls until the review closes."""

    case_id: str
    review_version: int
    status: ReviewStatus
    completed_stages: list[Stage]
    review: Review | None = None
