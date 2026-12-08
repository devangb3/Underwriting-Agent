"""SQLAlchemy implementation of the durable underwriting workflow stores."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import cast
from uuid import uuid4

from sqlalchemy import Engine, and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from src.models.review import Stage
from src.models.workflow import (
    AttemptOutcome,
    CaseNotFoundError,
    ClaimedJob,
    FinalDecision,
    HandoffRecord,
    IdempotencyConflictError,
    JsonObject,
    LeaseLostError,
    QueueMetrics,
    ReviewSnapshot,
    ReviewStatus,
    SubmissionReceipt,
)
from src.providers.postgres.orm import (
    CaseRow,
    ReviewRow,
    StageAttemptRow,
    StageHandoffRow,
    StageJobRow,
)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _new_id() -> str:
    return str(uuid4())


class SqlAlchemyWorkflowStore:
    """Transactional PostgreSQL/SQLAlchemy store for cases, jobs, and handoffs."""

    def __init__(
        self,
        engine: Engine,
        *,
        id_factory: Callable[[], str] = _new_id,
    ) -> None:
        self._session_factory: sessionmaker[Session] = sessionmaker(
            bind=engine, expire_on_commit=False
        )
        self._id_factory = id_factory

    def count_ready_jobs(self) -> int:
        with self._session_factory() as session:
            count = session.scalar(
                select(func.count())
                .select_from(StageJobRow)
                .where(StageJobRow.status == "ready")
            )
            return int(count or 0)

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
    ) -> SubmissionReceipt:
        timestamp = _as_utc(now)
        with self._session_factory() as session:
            with session.begin():
                existing = session.scalar(
                    select(CaseRow).where(CaseRow.idempotency_key == idempotency_key)
                )
                if existing is not None:
                    if existing.payload_hash != payload_hash:
                        raise IdempotencyConflictError(
                            f"Idempotency key '{idempotency_key}' was reused with different content."
                        )
                    first_job = session.scalar(
                        select(StageJobRow)
                        .where(
                            StageJobRow.case_id == existing.case_id,
                            StageJobRow.review_version == 1,
                        )
                        .order_by(StageJobRow.created_at.asc())
                    )
                    assert first_job is not None
                    return SubmissionReceipt(
                        case_id=existing.case_id,
                        review_version=1,
                        job_id=first_job.job_id,
                        initial_stage=cast(Stage, first_job.stage),
                        reused=True,
                    )

                case_id = self._id_factory()
                job_id = self._id_factory()
                session.add(
                    CaseRow(
                        case_id=case_id,
                        idempotency_key=idempotency_key,
                        payload_hash=payload_hash,
                        raw_submission=raw_submission,
                        created_at=timestamp,
                    )
                )
                session.add(
                    ReviewRow(
                        case_id=case_id,
                        review_version=1,
                        as_of=as_of,
                        rubric_version=rubric_version,
                        policy_version=policy_version,
                        status="open",
                        created_at=timestamp,
                    )
                )
                session.add(
                    StageJobRow(
                        job_id=job_id,
                        case_id=case_id,
                        review_version=1,
                        stage=initial_stage,
                        input_payload=initial_input,
                        status="ready",
                        attempt_count=0,
                        next_run_at=timestamp,
                        created_at=timestamp,
                        updated_at=timestamp,
                    )
                )
                return SubmissionReceipt(
                    case_id=case_id,
                    review_version=1,
                    job_id=job_id,
                    initial_stage=initial_stage,
                    reused=False,
                )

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
    ) -> SubmissionReceipt:
        timestamp = _as_utc(now)
        with self._session_factory() as session:
            with session.begin():
                case_row = session.get(CaseRow, case_id)
                if case_row is None:
                    raise CaseNotFoundError(f"Unknown case_id: {case_id}")
                latest_version = session.scalar(
                    select(func.max(ReviewRow.review_version)).where(
                        ReviewRow.case_id == case_id
                    )
                )
                next_version = int(latest_version or 0) + 1
                job_id = self._id_factory()
                session.add(
                    ReviewRow(
                        case_id=case_id,
                        review_version=next_version,
                        as_of=as_of,
                        rubric_version=rubric_version,
                        policy_version=policy_version,
                        status="open",
                        created_at=timestamp,
                    )
                )
                session.add(
                    StageJobRow(
                        job_id=job_id,
                        case_id=case_id,
                        review_version=next_version,
                        stage=initial_stage,
                        input_payload=initial_input,
                        status="ready",
                        attempt_count=0,
                        next_run_at=timestamp,
                        created_at=timestamp,
                        updated_at=timestamp,
                    )
                )
                return SubmissionReceipt(
                    case_id=case_id,
                    review_version=next_version,
                    job_id=job_id,
                    initial_stage=initial_stage,
                    reused=False,
                )

    def claim_next_job(
        self,
        *,
        stages: tuple[Stage, ...],
        now: datetime,
        lease_ttl: timedelta,
    ) -> ClaimedJob | None:
        if not stages:
            return None
        timestamp = _as_utc(now)
        with self._session_factory() as session:
            with session.begin():
                claimable = or_(
                    and_(
                        StageJobRow.status == "ready",
                        StageJobRow.next_run_at <= timestamp,
                    ),
                    and_(
                        StageJobRow.status == "leased",
                        StageJobRow.lease_expires_at <= timestamp,
                    ),
                )
                stmt = (
                    select(StageJobRow)
                    .where(StageJobRow.stage.in_(stages), claimable)
                    .order_by(
                        StageJobRow.next_run_at.asc(), StageJobRow.created_at.asc()
                    )
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                job = session.scalar(stmt)
                if job is None:
                    return None

                review = session.get(ReviewRow, (job.case_id, job.review_version))
                assert review is not None

                lease_token = self._id_factory()
                lease_expires_at = timestamp + lease_ttl
                queue_wait_ms = max(
                    0,
                    int((timestamp - _as_utc(job.next_run_at)).total_seconds() * 1000),
                )
                job.status = "leased"
                job.lease_token = lease_token
                job.lease_expires_at = lease_expires_at
                job.attempt_count += 1
                job.updated_at = timestamp

                session.add(
                    StageAttemptRow(
                        attempt_id=self._id_factory(),
                        job_id=job.job_id,
                        case_id=job.case_id,
                        review_version=job.review_version,
                        stage=job.stage,
                        attempt_number=job.attempt_count,
                        started_at=timestamp,
                        queue_wait_ms=queue_wait_ms,
                    )
                )

                return ClaimedJob(
                    job_id=job.job_id,
                    case_id=job.case_id,
                    review_version=job.review_version,
                    stage=cast(Stage, job.stage),
                    input_payload=dict(job.input_payload),
                    lease_token=lease_token,
                    lease_expires_at=lease_expires_at,
                    attempt_number=job.attempt_count,
                    rubric_version=review.rubric_version,
                    policy_version=review.policy_version,
                    queue_wait_ms=queue_wait_ms,
                )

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
    ) -> None:
        timestamp = _as_utc(now)
        with self._session_factory() as session:
            with session.begin():
                job = self._require_active_lease(
                    session, job_id, lease_token, timestamp
                )
                job.status = "completed"
                job.lease_token = None
                job.lease_expires_at = None
                job.updated_at = timestamp

                session.add(
                    StageHandoffRow(
                        case_id=job.case_id,
                        review_version=job.review_version,
                        stage=job.stage,
                        output_payload=output_payload,
                        committed_at=timestamp,
                    )
                )
                self._finish_attempt(
                    session,
                    job,
                    timestamp=timestamp,
                    duration_ms=duration_ms,
                    outcome="succeeded",
                    error_reason=None,
                )

                if next_stage is not None:
                    assert next_input_payload is not None
                    session.add(
                        StageJobRow(
                            job_id=self._id_factory(),
                            case_id=job.case_id,
                            review_version=job.review_version,
                            stage=next_stage,
                            input_payload=next_input_payload,
                            status="ready",
                            attempt_count=0,
                            next_run_at=timestamp,
                            created_at=timestamp,
                            updated_at=timestamp,
                        )
                    )
                elif final_decision is not None:
                    review = session.get(ReviewRow, (job.case_id, job.review_version))
                    assert review is not None
                    review.final_decision = final_decision.model_dump(mode="json")
                    review.closed_at = timestamp
                    if final_decision.escalation is not None:
                        review.status = "human_review"
                        review.failed_stage = job.stage
                        review.escalation = final_decision.escalation
                    else:
                        review.status = "decided"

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
    ) -> None:
        timestamp = _as_utc(now)
        with self._session_factory() as session:
            with session.begin():
                job = self._require_active_lease(
                    session, job_id, lease_token, timestamp
                )
                job.status = "ready"
                job.lease_token = None
                job.lease_expires_at = None
                job.next_run_at = _as_utc(next_run_at)
                job.updated_at = timestamp
                self._finish_attempt(
                    session,
                    job,
                    timestamp=timestamp,
                    duration_ms=duration_ms,
                    outcome=outcome,
                    error_reason=error_reason,
                )

    def escalate_job(
        self,
        *,
        job_id: str,
        lease_token: str,
        now: datetime,
        error_reason: str,
        duration_ms: int,
    ) -> None:
        timestamp = _as_utc(now)
        with self._session_factory() as session:
            with session.begin():
                job = self._require_active_lease(
                    session, job_id, lease_token, timestamp
                )
                job.status = "escalated"
                job.lease_token = None
                job.lease_expires_at = None
                job.updated_at = timestamp
                self._finish_attempt(
                    session,
                    job,
                    timestamp=timestamp,
                    duration_ms=duration_ms,
                    outcome="escalated",
                    error_reason=error_reason,
                )
                review = session.get(ReviewRow, (job.case_id, job.review_version))
                assert review is not None
                review.status = "human_review"
                review.failed_stage = job.stage
                review.escalation = error_reason
                review.closed_at = timestamp

    def get_latest_review(self, case_id: str) -> ReviewSnapshot:
        with self._session_factory() as session:
            review = session.scalar(
                select(ReviewRow)
                .where(ReviewRow.case_id == case_id)
                .order_by(ReviewRow.review_version.desc())
                .limit(1)
            )
            if review is None:
                raise CaseNotFoundError(f"Unknown case_id: {case_id}")
            return self._to_snapshot(review)

    def get_review(self, case_id: str, review_version: int) -> ReviewSnapshot:
        with self._session_factory() as session:
            review = session.get(ReviewRow, (case_id, review_version))
            if review is None:
                raise CaseNotFoundError(
                    f"Unknown review: case_id={case_id}, review_version={review_version}"
                )
            return self._to_snapshot(review)

    def list_handoffs(self, case_id: str, review_version: int) -> list[HandoffRecord]:
        with self._session_factory() as session:
            review = session.get(ReviewRow, (case_id, review_version))
            if review is None:
                raise CaseNotFoundError(
                    f"Unknown review: case_id={case_id}, review_version={review_version}"
                )
            rows = session.scalars(
                select(StageHandoffRow)
                .where(
                    StageHandoffRow.case_id == case_id,
                    StageHandoffRow.review_version == review_version,
                )
                .order_by(StageHandoffRow.committed_at.asc())
            ).all()
            return [
                HandoffRecord(
                    case_id=row.case_id,
                    review_version=row.review_version,
                    stage=cast(Stage, row.stage),
                    output_payload=dict(row.output_payload),
                    committed_at=_as_utc(row.committed_at),
                )
                for row in rows
            ]

    def queue_metrics(self, now: datetime) -> QueueMetrics:
        timestamp = _as_utc(now)
        with self._session_factory() as session:
            ready_count = int(
                session.scalar(
                    select(func.count())
                    .select_from(StageJobRow)
                    .where(
                        StageJobRow.status == "ready",
                        StageJobRow.next_run_at <= timestamp,
                    )
                )
                or 0
            )
            leased_count = int(
                session.scalar(
                    select(func.count())
                    .select_from(StageJobRow)
                    .where(StageJobRow.status == "leased")
                )
                or 0
            )
            oldest_ready = session.scalar(
                select(func.min(StageJobRow.next_run_at)).where(
                    StageJobRow.status == "ready",
                    StageJobRow.next_run_at <= timestamp,
                )
            )
            oldest_age: float | None = None
            if oldest_ready is not None:
                oldest_age = max(
                    0.0, (timestamp - _as_utc(oldest_ready)).total_seconds()
                )
            return QueueMetrics(
                ready_count=ready_count,
                leased_count=leased_count,
                oldest_ready_age_seconds=oldest_age,
            )

    def _require_active_lease(
        self,
        session: Session,
        job_id: str,
        lease_token: str,
        now: datetime,
    ) -> StageJobRow:
        job = session.scalar(
            select(StageJobRow).where(StageJobRow.job_id == job_id).with_for_update()
        )
        if (
            job is None
            or job.status != "leased"
            or job.lease_token != lease_token
            or job.lease_expires_at is None
            or _as_utc(job.lease_expires_at) <= now
        ):
            raise LeaseLostError(
                f"Lease '{lease_token}' is no longer active for job '{job_id}'."
            )
        return job

    def _finish_attempt(
        self,
        session: Session,
        job: StageJobRow,
        *,
        timestamp: datetime,
        duration_ms: int,
        outcome: AttemptOutcome,
        error_reason: str | None,
    ) -> None:
        attempt = session.scalar(
            select(StageAttemptRow)
            .where(
                StageAttemptRow.job_id == job.job_id,
                StageAttemptRow.attempt_number == job.attempt_count,
            )
            .order_by(StageAttemptRow.started_at.desc())
            .limit(1)
        )
        if attempt is not None:
            attempt.finished_at = timestamp
            attempt.duration_ms = duration_ms
            attempt.outcome = outcome
            attempt.error_reason = error_reason

    def _to_snapshot(self, review: ReviewRow) -> ReviewSnapshot:
        decision = (
            FinalDecision.model_validate(review.final_decision)
            if review.final_decision is not None
            else None
        )
        failed_stage = (
            cast(Stage, review.failed_stage)
            if review.failed_stage is not None
            else None
        )
        return ReviewSnapshot(
            case_id=review.case_id,
            review_version=review.review_version,
            as_of=review.as_of,
            rubric_version=review.rubric_version,
            policy_version=review.policy_version,
            status=cast(ReviewStatus, review.status),
            final_decision=decision,
            failed_stage=failed_stage,
            escalation=review.escalation,
        )
