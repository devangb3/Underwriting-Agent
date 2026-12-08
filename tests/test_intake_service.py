"""Unit tests for IntakeService using a deterministic fake SubmissionStore."""

from datetime import UTC, date, datetime

import pytest

from src.controllers.intake_service import IntakeService
from src.models.domain import Application, PropertyField
from src.models.review import Stage
from src.models.workflow import (
    BackpressureError,
    CaseNotFoundError,
    IdempotencyConflictError,
    JsonObject,
    SubmissionReceipt,
)

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
CUTOFF = date(2026, 11, 11)
SAMPLE_APPLICATION = Application(
    restaurant="Maple Diner",
    property_details={
        PropertyField.PREMISES: "D17",
        PropertyField.COOKING_EQUIPMENT: "deep fryer",
        PropertyField.FIRE_CONTROLS: "UL-300 suppression",
    },
)


class _FakeSubmissionStore:
    def __init__(self, *, ready_jobs: int = 0) -> None:
        self.ready_jobs = ready_jobs
        self.cases: dict[str, tuple[str, SubmissionReceipt]] = {}
        self.case_versions: dict[str, int] = {}
        self.last_initial_stage: Stage | None = None
        self.last_rubric_version: str | None = None

    def count_ready_jobs(self) -> int:
        return self.ready_jobs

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
        del raw_submission, as_of, initial_input, policy_version, now
        existing = self.cases.get(idempotency_key)
        if existing is not None:
            stored_hash, receipt = existing
            if stored_hash != payload_hash:
                raise IdempotencyConflictError("Payload mismatch")
            return SubmissionReceipt(
                case_id=receipt.case_id,
                review_version=receipt.review_version,
                job_id=receipt.job_id,
                initial_stage=receipt.initial_stage,
                reused=True,
            )
        case_id = f"case-{len(self.cases) + 1}"
        receipt = SubmissionReceipt(
            case_id=case_id,
            review_version=1,
            job_id=f"job-{len(self.cases) + 1}",
            initial_stage=initial_stage,
            reused=False,
        )
        self.cases[idempotency_key] = (payload_hash, receipt)
        self.case_versions[case_id] = 1
        self.last_initial_stage = initial_stage
        self.last_rubric_version = rubric_version
        self.ready_jobs += 1
        return receipt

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
        del as_of, initial_input, rubric_version, policy_version, now
        if case_id not in self.case_versions:
            raise CaseNotFoundError(f"Unknown case_id: {case_id}")
        next_version = self.case_versions[case_id] + 1
        self.case_versions[case_id] = next_version
        self.ready_jobs += 1
        return SubmissionReceipt(
            case_id=case_id,
            review_version=next_version,
            job_id=f"job-{case_id}-v{next_version}",
            initial_stage=initial_stage,
            reused=False,
        )


def test_intake_service_narrative_submission_enqueues_intake_stage() -> None:
    store = _FakeSubmissionStore()
    service = IntakeService(store, clock=lambda: NOW)

    receipt = service.submit_application("Maple Diner narrative", CUTOFF, "key-1")

    assert receipt.initial_stage == "intake"


def test_intake_service_structured_application_enqueues_enrichment_stage() -> None:
    store = _FakeSubmissionStore()
    service = IntakeService(store, clock=lambda: NOW)

    receipt = service.submit_application(SAMPLE_APPLICATION, CUTOFF, "key-2")

    assert receipt.initial_stage == "enrichment"


def test_intake_service_duplicate_key_same_payload_reuses_case() -> None:
    store = _FakeSubmissionStore()
    service = IntakeService(store, clock=lambda: NOW)
    first = service.submit_application("Maple Diner narrative", CUTOFF, "key-dup")

    second = service.submit_application("Maple Diner narrative", CUTOFF, "key-dup")

    assert (second.case_id, second.reused) == (first.case_id, True)


def test_intake_service_duplicate_key_different_payload_raises_conflict() -> None:
    store = _FakeSubmissionStore()
    service = IntakeService(store, clock=lambda: NOW)
    service.submit_application("Maple Diner narrative", CUTOFF, "key-conflict")

    with pytest.raises(IdempotencyConflictError):
        service.submit_application("Different narrative", CUTOFF, "key-conflict")


def test_intake_service_blank_idempotency_key_raises_value_error() -> None:
    store = _FakeSubmissionStore()
    service = IntakeService(store, clock=lambda: NOW)

    with pytest.raises(ValueError):
        service.submit_application("Maple Diner narrative", CUTOFF, "   ")


def test_intake_service_queue_at_limit_raises_backpressure_error() -> None:
    store = _FakeSubmissionStore(ready_jobs=5)
    service = IntakeService(store, clock=lambda: NOW, max_ready_jobs=5)

    with pytest.raises(BackpressureError):
        service.submit_application("Maple Diner narrative", CUTOFF, "key-full")


def test_intake_service_new_review_version_increments_version() -> None:
    store = _FakeSubmissionStore()
    service = IntakeService(store, clock=lambda: NOW)
    first = service.submit_application(SAMPLE_APPLICATION, CUTOFF, "key-ver")

    second = service.submit_new_version(
        first.case_id, SAMPLE_APPLICATION, date(2026, 11, 12)
    )

    assert second.review_version == 2


def test_intake_service_new_review_version_unknown_case_raises_not_found() -> None:
    store = _FakeSubmissionStore()
    service = IntakeService(store, clock=lambda: NOW)

    with pytest.raises(CaseNotFoundError):
        service.submit_new_version("missing-case", SAMPLE_APPLICATION, CUTOFF)
