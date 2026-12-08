"""Idempotent application intake and review-version creation with backpressure."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, date, datetime

from pydantic import TypeAdapter

from src.agents.recommendation.policy import DEFAULT_POLICY_VERSION
from src.agents.risk_scoring.rubric import DEFAULT_RUBRIC
from src.models.domain import Application
from src.models.review import Stage
from src.models.store import SubmissionStore
from src.models.workflow import (
    BackpressureError,
    EnrichmentJobInput,
    IntakeJobInput,
    JsonObject,
    SubmissionReceipt,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _payload_hash(payload: JsonObject) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_initial_job(
    submission: str | Application,
    as_of: date,
    repair_status: str | None,
) -> tuple[Stage, JsonObject, JsonObject]:
    if isinstance(submission, str):
        job_input = IntakeJobInput(
            submission=submission,
            as_of=as_of,
            repair_status=repair_status,
        ).model_dump(mode="json")
        raw: JsonObject = {"kind": "narrative", "submission": submission}
        return "intake", job_input, raw
    job_input = EnrichmentJobInput(
        application=submission,
        as_of=as_of,
        repair_status=repair_status,
    ).model_dump(mode="json")
    raw = {
        "kind": "application",
        "application": TypeAdapter(Application).dump_python(submission, mode="json"),
    }
    return "enrichment", job_input, raw


class IntakeService:
    """Accept applications into the durable workflow with idempotency and backpressure."""

    def __init__(
        self,
        store: SubmissionStore,
        *,
        clock: Callable[[], datetime] = _utc_now,
        max_ready_jobs: int | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._max_ready_jobs = max_ready_jobs

    def submit_application(
        self,
        submission: str | Application,
        as_of: date,
        idempotency_key: str,
        *,
        repair_status: str | None = None,
        rubric_version: str = DEFAULT_RUBRIC.version,
        policy_version: str = DEFAULT_POLICY_VERSION,
    ) -> SubmissionReceipt:
        key = idempotency_key.strip()
        if not key:
            raise ValueError("idempotency_key must be non-empty.")
        self._check_backpressure()
        initial_stage, initial_input, raw_submission = _build_initial_job(
            submission, as_of, repair_status
        )
        digest = _payload_hash(
            {
                "initial_stage": initial_stage,
                "initial_input": initial_input,
                "rubric_version": rubric_version,
                "policy_version": policy_version,
            }
        )
        return self._store.accept_application(
            idempotency_key=key,
            payload_hash=digest,
            raw_submission=raw_submission,
            as_of=as_of,
            initial_stage=initial_stage,
            initial_input=initial_input,
            rubric_version=rubric_version,
            policy_version=policy_version,
            now=self._clock(),
        )

    def submit_new_version(
        self,
        case_id: str,
        submission: str | Application,
        as_of: date,
        *,
        repair_status: str | None = None,
        rubric_version: str = DEFAULT_RUBRIC.version,
        policy_version: str = DEFAULT_POLICY_VERSION,
    ) -> SubmissionReceipt:
        self._check_backpressure()
        initial_stage, initial_input, _ = _build_initial_job(
            submission, as_of, repair_status
        )
        return self._store.start_new_review_version(
            case_id=case_id,
            as_of=as_of,
            initial_stage=initial_stage,
            initial_input=initial_input,
            rubric_version=rubric_version,
            policy_version=policy_version,
            now=self._clock(),
        )

    def _check_backpressure(self) -> None:
        if self._max_ready_jobs is None:
            return
        if self._store.count_ready_jobs() >= self._max_ready_jobs:
            raise BackpressureError(
                f"Intake queue limit ({self._max_ready_jobs}) reached. Retry later."
            )
