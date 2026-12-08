"""Unit tests for StageWorker lease handling, retries, and escalations."""

from datetime import UTC, datetime, timedelta

from src.agents.risk_scoring.agent import ScoringError
from src.controllers.worker import StageOutcome, StageWorker, WorkerConfig
from src.models.language_model import ModelError
from src.models.review import Stage
from src.models.workflow import AttemptOutcome, ClaimedJob, FinalDecision, JsonObject

START = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)


def _claimed_job(
    *,
    stage: Stage = "risk_scoring",
    attempt_number: int = 1,
) -> ClaimedJob:
    return ClaimedJob(
        job_id="job-1",
        case_id="case-1",
        review_version=1,
        stage=stage,
        input_payload={"case": {}},
        lease_token="lease-1",
        lease_expires_at=START + timedelta(seconds=60),
        attempt_number=attempt_number,
        rubric_version="R1",
        policy_version="P1",
        queue_wait_ms=10,
    )


class _FakeQueueStore:
    def __init__(self, jobs: list[ClaimedJob]) -> None:
        self._jobs = list(jobs)
        self.committed: list[tuple[str, Stage | None, FinalDecision | None]] = []
        self.retries: list[tuple[str, datetime, AttemptOutcome, str]] = []
        self.escalations: list[tuple[str, str]] = []

    def claim_next_job(
        self,
        *,
        stages: tuple[Stage, ...],
        now: datetime,
        lease_ttl: timedelta,
    ) -> ClaimedJob | None:
        del now, lease_ttl
        for index, job in enumerate(self._jobs):
            if job.stage in stages:
                return self._jobs.pop(index)
        return None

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
        del lease_token, now, output_payload, next_input_payload, duration_ms
        self.committed.append((job_id, next_stage, final_decision))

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
        del lease_token, now, duration_ms
        self.retries.append((job_id, next_run_at, outcome, error_reason))

    def escalate_job(
        self,
        *,
        job_id: str,
        lease_token: str,
        now: datetime,
        error_reason: str,
        duration_ms: int,
    ) -> None:
        del lease_token, now, duration_ms
        self.escalations.append((job_id, error_reason))


class _SuccessExecutor:
    def __init__(self, outcome: StageOutcome) -> None:
        self._outcome = outcome

    def execute(self, job: ClaimedJob) -> StageOutcome:
        del job
        return self._outcome


class _FailingExecutor:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def execute(self, job: ClaimedJob) -> StageOutcome:
        del job
        raise self._error


def test_worker_empty_queue_returns_false() -> None:
    store = _FakeQueueStore([])
    worker = StageWorker(
        store,
        _SuccessExecutor(StageOutcome(output_payload={"ok": True})),
        clock=lambda: START,
    )

    processed = worker.process_one()

    assert processed is False


def test_worker_successful_stage_commits_next_handoff() -> None:
    store = _FakeQueueStore([_claimed_job(stage="risk_scoring")])
    outcome = StageOutcome(
        output_payload={"score": 4},
        next_stage="recommendation",
        next_input_payload={"case": {}, "assessment": {}},
    )
    worker = StageWorker(store, _SuccessExecutor(outcome), clock=lambda: START)

    worker.process_one()

    assert store.committed == [("job-1", "recommendation", None)]


def test_worker_transient_error_below_budget_schedules_retry_with_backoff() -> None:
    store = _FakeQueueStore([_claimed_job(attempt_number=2)])
    worker = StageWorker(
        store,
        _FailingExecutor(ModelError("rate limited")),
        config=WorkerConfig(max_attempts=3, base_backoff_seconds=2.0),
        clock=lambda: START,
        jitter=lambda: 0.0,
    )

    worker.process_one()

    assert store.retries == [
        ("job-1", START + timedelta(seconds=4.0), "retryable_error", "rate limited")
    ]


def test_worker_validation_error_below_budget_records_validation_outcome() -> None:
    store = _FakeQueueStore([_claimed_job(attempt_number=1)])
    worker = StageWorker(
        store,
        _FailingExecutor(ScoringError("uncited record")),
        config=WorkerConfig(max_attempts=3, base_backoff_seconds=1.0),
        clock=lambda: START,
        jitter=lambda: 0.0,
    )

    worker.process_one()

    assert store.retries[0][2] == "validation_error"


def test_worker_retry_budget_exhausted_escalates_for_human_review() -> None:
    store = _FakeQueueStore([_claimed_job(attempt_number=3)])
    worker = StageWorker(
        store,
        _FailingExecutor(TimeoutError("upstream timed out")),
        config=WorkerConfig(max_attempts=3),
        clock=lambda: START,
    )

    worker.process_one()

    assert store.escalations == [("job-1", "upstream timed out")]


def test_worker_stage_filter_ignores_other_stages() -> None:
    store = _FakeQueueStore([_claimed_job(stage="enrichment")])
    worker = StageWorker(
        store,
        _SuccessExecutor(StageOutcome(output_payload={})),
        config=WorkerConfig(stages=("risk_scoring",)),
        clock=lambda: START,
    )

    processed = worker.process_one()

    assert processed is False


def test_worker_drain_processes_until_queue_is_empty() -> None:
    store = _FakeQueueStore([_claimed_job(), _claimed_job(stage="recommendation")])
    worker = StageWorker(
        store,
        _SuccessExecutor(StageOutcome(output_payload={})),
        clock=lambda: START,
    )

    count = worker.drain()

    assert count == 2
