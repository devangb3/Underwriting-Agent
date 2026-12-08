"""Narrow persistence protocols for durable underwriting message passing."""

from datetime import date, datetime, timedelta
from typing import Protocol

from src.models.review import Stage
from src.models.workflow import (
    AttemptOutcome,
    ClaimedJob,
    FinalDecision,
    HandoffRecord,
    JsonObject,
    QueueMetrics,
    ReviewSnapshot,
    SubmissionReceipt,
)


class SubmissionStore(Protocol):
    """Accept applications and start new review versions."""

    def count_ready_jobs(self) -> int: ...

    def accept_application(
        self,
        *,
        idempotency_key: str,
        payload_hash: str,
        raw_submission: JsonObject,
        as_of: date,
        initial_stage: Stage,
        initial_input: JsonObject,
        rubric_version: str,
        policy_version: str,
        now: datetime,
    ) -> SubmissionReceipt: ...

    def start_new_review_version(
        self,
        *,
        case_id: str,
        as_of: date,
        initial_stage: Stage,
        initial_input: JsonObject,
        rubric_version: str,
        policy_version: str,
        now: datetime,
    ) -> SubmissionReceipt: ...


class JobQueueStore(Protocol):
    """Lease ready stage jobs, commit validated handoffs, retry, or escalate."""

    def claim_next_job(
        self,
        *,
        stages: tuple[Stage, ...],
        now: datetime,
        lease_ttl: timedelta,
    ) -> ClaimedJob | None: ...

    def commit_handoff(
        self,
        *,
        job_id: str,
        lease_token: str,
        now: datetime,
        output_payload: JsonObject,
        next_stage: Stage | None,
        next_input_payload: JsonObject | None,
        final_decision: FinalDecision | None,
        duration_ms: int,
    ) -> None: ...

    def schedule_retry(
        self,
        *,
        job_id: str,
        lease_token: str,
        now: datetime,
        next_run_at: datetime,
        outcome: AttemptOutcome,
        error_reason: str,
        duration_ms: int,
    ) -> None: ...

    def escalate_job(
        self,
        *,
        job_id: str,
        lease_token: str,
        now: datetime,
        error_reason: str,
        duration_ms: int,
    ) -> None: ...


class ReviewReadStore(Protocol):
    """Read durable review status, committed handoffs, and queue health."""

    def get_latest_review(self, case_id: str) -> ReviewSnapshot: ...

    def get_review(self, case_id: str, review_version: int) -> ReviewSnapshot: ...

    def list_handoffs(
        self, case_id: str, review_version: int
    ) -> list[HandoffRecord]: ...

    def queue_metrics(self, now: datetime) -> QueueMetrics: ...
