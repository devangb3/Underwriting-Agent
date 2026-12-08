"""Lease-based durable stage worker for underwriting message passing."""

import random
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Event, Semaphore
from typing import Protocol

from pydantic import TypeAdapter, ValidationError

from src.agents.enrichment.research import research
from src.agents.enrichment.sources import ResearchError
from src.agents.intake.agent import extract_application
from src.agents.intake.errors import IntakeError
from src.agents.recommendation.agent import recommendation_agent
from src.agents.recommendation.policy import Policy, PolicyError, load_policy
from src.agents.risk_scoring.agent import ScoringError, score_risk
from src.agents.risk_scoring.records import Case, RecordError
from src.agents.risk_scoring.rubric import DEFAULT_RUBRIC, Rubric, RubricError
from src.models.domain import Application
from src.models.evidence_gateway import EvidenceError, EvidenceGateway
from src.models.language_model import ModelError
from src.models.review import ReviewModels, Stage
from src.models.store import JobQueueStore
from src.models.workflow import (
    ClaimedJob,
    EnrichmentJobInput,
    FinalDecision,
    IntakeJobInput,
    JsonObject,
    RecommendationJobInput,
    RiskScoringJobInput,
)
from src.observability import record_value, tracer
from src.retry import backoff_delay

ALL_STAGES: tuple[Stage, ...] = (
    "intake",
    "enrichment",
    "risk_scoring",
    "recommendation",
)

TRANSIENT_ERRORS: tuple[type[Exception], ...] = (
    ModelError,
    TimeoutError,
    EvidenceError,
    ResearchError,
)

VALIDATION_ERRORS: tuple[type[Exception], ...] = (
    IntakeError,
    ValidationError,
    RecordError,
    ScoringError,
    RubricError,
    PolicyError,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _default_jitter() -> float:
    return random.uniform(0.0, 0.25)


@dataclass(frozen=True)
class StageOutcome:
    """Validated stage result ready to be committed as a durable handoff."""

    output_payload: JsonObject
    next_stage: Stage | None = None
    next_input_payload: JsonObject | None = None
    final_decision: FinalDecision | None = None


class StageExecutor(Protocol):
    """Execute one claimed stage job outside any database transaction."""

    def execute(self, job: ClaimedJob) -> StageOutcome: ...


class PipelineStageExecutor:
    """Dispatches claimed stage jobs to the four pure underwriting agents."""

    def __init__(
        self,
        models: ReviewModels,
        *,
        rubrics: dict[str, Rubric] | None = None,
        policy_loader: Callable[[str], Policy] = load_policy,
        evidence: EvidenceGateway | None = None,
    ) -> None:
        self._models = models
        self._rubrics = (
            {DEFAULT_RUBRIC.version: DEFAULT_RUBRIC} if rubrics is None else rubrics
        )
        self._policy_loader = policy_loader
        self._evidence = evidence

    def execute(self, job: ClaimedJob) -> StageOutcome:
        if job.stage == "intake":
            return self._run_intake(job)
        if job.stage == "enrichment":
            return self._run_enrichment(job)
        if job.stage == "risk_scoring":
            return self._run_risk_scoring(job)
        return self._run_recommendation(job)

    def _run_intake(self, job: ClaimedJob) -> StageOutcome:
        payload = IntakeJobInput.model_validate(job.input_payload)
        application, _ = extract_application(payload.submission, self._models.intake)
        next_input = EnrichmentJobInput(
            application=application,
            as_of=payload.as_of,
            repair_status=payload.repair_status,
        ).model_dump(mode="json")
        return StageOutcome(
            output_payload=TypeAdapter(Application).dump_python(
                application, mode="json"
            ),
            next_stage="enrichment",
            next_input_payload=next_input,
        )

    def _run_enrichment(self, job: ClaimedJob) -> StageOutcome:
        payload = EnrichmentJobInput.model_validate(job.input_payload)
        report = research(
            payload.application,
            payload.as_of,
            self._models.enrichment,
            repair_status=payload.repair_status,
            evidence=self._evidence,
        )
        case = Case.model_validate(report.model_dump())
        next_input = RiskScoringJobInput(
            case=case,
            rubric_version=job.rubric_version,
        ).model_dump(mode="json")
        return StageOutcome(
            output_payload=case.model_dump(mode="json"),
            next_stage="risk_scoring",
            next_input_payload=next_input,
        )

    def _run_risk_scoring(self, job: ClaimedJob) -> StageOutcome:
        payload = RiskScoringJobInput.model_validate(job.input_payload)
        rubric = self._rubrics.get(payload.rubric_version)
        if rubric is None:
            raise RubricError(f"Unknown rubric version: {payload.rubric_version}")
        assessment = score_risk(payload.case, self._models.scoring, rubric=rubric)
        next_input = RecommendationJobInput(
            case=payload.case,
            assessment=assessment,
            policy_version=job.policy_version,
        ).model_dump(mode="json")
        return StageOutcome(
            output_payload=assessment.model_dump(mode="json"),
            next_stage="recommendation",
            next_input_payload=next_input,
        )

    def _run_recommendation(self, job: ClaimedJob) -> StageOutcome:
        payload = RecommendationJobInput.model_validate(job.input_payload)
        policy = self._policy_loader(payload.policy_version)
        result = recommendation_agent(
            payload.case,
            payload.assessment,
            self._models.optimizer,
            self._models.evaluator,
            policy=policy,
        )
        decision = FinalDecision(
            premises_id=result.premises_id,
            as_of=result.as_of,
            policy=result.policy,
            memo=result.memo,
            escalation=result.escalation,
        )
        return StageOutcome(
            output_payload=decision.model_dump(mode="json"),
            final_decision=decision,
        )


@dataclass(frozen=True)
class WorkerConfig:
    stages: tuple[Stage, ...] = ALL_STAGES
    lease_ttl: timedelta = timedelta(seconds=60)
    max_attempts: int = 3
    base_backoff_seconds: float = 1.0
    max_workers: int = 4


class StageWorker:
    """Claims leased jobs, executes stages outside transactions, and commits handoffs."""

    def __init__(
        self,
        store: JobQueueStore,
        executor: StageExecutor,
        *,
        config: WorkerConfig = WorkerConfig(),
        clock: Callable[[], datetime] = _utc_now,
        jitter: Callable[[], float] = _default_jitter,
    ) -> None:
        self._store = store
        self._executor = executor
        self._config = config
        self._clock = clock
        self._jitter = jitter

    def process_one(self) -> bool:
        started = self._clock()
        job = self._store.claim_next_job(
            stages=self._config.stages,
            now=started,
            lease_ttl=self._config.lease_ttl,
        )
        if job is None:
            return False

        with tracer.start_as_current_span(
            f"underwriting.stage.{job.stage}",
            attributes={
                "openinference.span.kind": "CHAIN",
                "case.id": job.case_id,
                "review.version": job.review_version,
                "stage.name": job.stage,
                "attempt.number": job.attempt_number,
                "queue.wait_ms": job.queue_wait_ms,
            },
        ) as span:
            record_value(span, "input", job.input_payload)
            try:
                outcome = self._executor.execute(job)
            except TRANSIENT_ERRORS as error:
                self._handle_failure(
                    job,
                    started=started,
                    outcome="retryable_error",
                    reason=str(error) or type(error).__name__,
                )
                return True
            except VALIDATION_ERRORS as error:
                self._handle_failure(
                    job,
                    started=started,
                    outcome="validation_error",
                    reason=str(error) or type(error).__name__,
                )
                return True

            finished = self._clock()
            duration_ms = max(0, int((finished - started).total_seconds() * 1000))
            self._store.commit_handoff(
                job_id=job.job_id,
                lease_token=job.lease_token,
                now=finished,
                output_payload=outcome.output_payload,
                next_stage=outcome.next_stage,
                next_input_payload=outcome.next_input_payload,
                final_decision=outcome.final_decision,
                duration_ms=duration_ms,
            )
            record_value(span, "output", outcome.output_payload)
            return True

    def drain(self, *, max_jobs: int | None = None) -> int:
        processed = 0
        while max_jobs is None or processed < max_jobs:
            if not self.process_one():
                break
            processed += 1
        return processed

    def run_forever(
        self,
        stop_event: Event,
        *,
        poll_interval_seconds: float = 0.5,
    ) -> None:
        slots = Semaphore(self._config.max_workers)
        with ThreadPoolExecutor(max_workers=self._config.max_workers) as pool:
            pending: set[Future[bool]] = set()
            while not stop_event.is_set():
                done = {future for future in pending if future.done()}
                pending -= done
                if not slots.acquire(timeout=poll_interval_seconds):
                    continue
                future = pool.submit(self._run_slot, slots)
                pending.add(future)
                if len(pending) >= self._config.max_workers:
                    stop_event.wait(poll_interval_seconds)

    def _run_slot(self, slots: Semaphore) -> bool:
        try:
            return self.process_one()
        finally:
            slots.release()

    def _handle_failure(
        self,
        job: ClaimedJob,
        *,
        started: datetime,
        outcome: str,
        reason: str,
    ) -> None:
        finished = self._clock()
        duration_ms = max(0, int((finished - started).total_seconds() * 1000))
        if job.attempt_number >= self._config.max_attempts:
            self._store.escalate_job(
                job_id=job.job_id,
                lease_token=job.lease_token,
                now=finished,
                error_reason=reason,
                duration_ms=duration_ms,
            )
            return

        delay = backoff_delay(
            job.attempt_number - 1, base=self._config.base_backoff_seconds
        )
        jitter_seconds = delay * max(0.0, self._jitter())
        next_run_at = finished + timedelta(seconds=delay + jitter_seconds)
        attempt_outcome = (
            "validation_error" if outcome == "validation_error" else "retryable_error"
        )
        self._store.schedule_retry(
            job_id=job.job_id,
            lease_token=job.lease_token,
            now=finished,
            next_run_at=next_run_at,
            outcome=attempt_outcome,
            error_reason=reason,
            duration_ms=duration_ms,
        )
