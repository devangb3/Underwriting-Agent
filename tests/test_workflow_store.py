"""Integration tests for SqlAlchemyWorkflowStore."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from src.models.workflow import (
    CaseNotFoundError,
    FinalDecision,
    IdempotencyConflictError,
    LeaseLostError,
)
from src.providers.postgres import (
    SqlAlchemyWorkflowStore,
    create_db_engine,
    init_db,
)

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
CUTOFF = date(2026, 11, 11)
LEASE_TTL = timedelta(seconds=60)


def _initialized_store(tmp_path: Path) -> SqlAlchemyWorkflowStore:
    db_url = f"sqlite:///{tmp_path / 'workflow.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    return SqlAlchemyWorkflowStore(engine)


def _accept_sample(
    store: SqlAlchemyWorkflowStore,
    *,
    key: str = "req-1",
    payload_hash: str = "hash-a",
) -> str:
    receipt = store.accept_application(
        idempotency_key=key,
        payload_hash=payload_hash,
        raw_submission={"kind": "narrative", "submission": "Maple Diner"},
        as_of=CUTOFF,
        initial_stage="intake",
        initial_input={"submission": "Maple Diner", "as_of": "2026-11-11"},
        rubric_version="R1",
        policy_version="P1",
        now=NOW,
    )
    return receipt.case_id


@pytest.mark.integration
def test_store_accept_application_same_key_and_hash_returns_existing_case(
    tmp_path: Path,
) -> None:
    store = _initialized_store(tmp_path)
    first_id = _accept_sample(store, key="dup-key", payload_hash="same-hash")

    second = store.accept_application(
        idempotency_key="dup-key",
        payload_hash="same-hash",
        raw_submission={"kind": "narrative", "submission": "Maple Diner"},
        as_of=CUTOFF,
        initial_stage="intake",
        initial_input={"submission": "Maple Diner", "as_of": "2026-11-11"},
        rubric_version="R1",
        policy_version="P1",
        now=NOW,
    )

    assert (second.case_id, second.reused) == (first_id, True)


@pytest.mark.integration
def test_store_accept_application_same_key_different_hash_raises_conflict(
    tmp_path: Path,
) -> None:
    store = _initialized_store(tmp_path)
    _accept_sample(store, key="conflict-key", payload_hash="hash-1")

    with pytest.raises(IdempotencyConflictError):
        _accept_sample(store, key="conflict-key", payload_hash="hash-2")


@pytest.mark.integration
def test_store_claim_and_commit_handoff_creates_next_stage_job(
    tmp_path: Path,
) -> None:
    store = _initialized_store(tmp_path)
    _accept_sample(store)
    claimed = store.claim_next_job(stages=("intake",), now=NOW, lease_ttl=LEASE_TTL)
    assert claimed is not None

    store.commit_handoff(
        job_id=claimed.job_id,
        lease_token=claimed.lease_token,
        now=NOW + timedelta(seconds=5),
        output_payload={"restaurant_name": "Maple Diner"},
        next_stage="enrichment",
        next_input_payload={"application": {}, "as_of": "2026-11-11"},
        final_decision=None,
        duration_ms=5000,
    )
    next_job = store.claim_next_job(
        stages=("enrichment",), now=NOW + timedelta(seconds=6), lease_ttl=LEASE_TTL
    )

    assert next_job is not None and next_job.stage == "enrichment"


@pytest.mark.integration
def test_store_expired_lease_can_be_reclaimed_by_another_worker(
    tmp_path: Path,
) -> None:
    store = _initialized_store(tmp_path)
    _accept_sample(store)
    first = store.claim_next_job(stages=("intake",), now=NOW, lease_ttl=LEASE_TTL)
    assert first is not None

    reclaimed = store.claim_next_job(
        stages=("intake",),
        now=NOW + timedelta(seconds=61),
        lease_ttl=LEASE_TTL,
    )

    assert reclaimed is not None and reclaimed.attempt_number == 2


@pytest.mark.integration
def test_store_stale_lease_commit_raises_lease_lost_error(tmp_path: Path) -> None:
    store = _initialized_store(tmp_path)
    _accept_sample(store)
    first = store.claim_next_job(stages=("intake",), now=NOW, lease_ttl=LEASE_TTL)
    assert first is not None
    store.claim_next_job(
        stages=("intake",),
        now=NOW + timedelta(seconds=61),
        lease_ttl=LEASE_TTL,
    )

    with pytest.raises(LeaseLostError):
        store.commit_handoff(
            job_id=first.job_id,
            lease_token=first.lease_token,
            now=NOW + timedelta(seconds=62),
            output_payload={"ok": True},
            next_stage=None,
            next_input_payload=None,
            final_decision=None,
            duration_ms=1000,
        )


@pytest.mark.integration
def test_store_final_decision_closes_review_as_decided(tmp_path: Path) -> None:
    store = _initialized_store(tmp_path)
    case_id = _accept_sample(store)
    claimed = store.claim_next_job(stages=("intake",), now=NOW, lease_ttl=LEASE_TTL)
    assert claimed is not None

    store.commit_handoff(
        job_id=claimed.job_id,
        lease_token=claimed.lease_token,
        now=NOW + timedelta(seconds=2),
        output_payload={"memo": "APPROVE"},
        next_stage=None,
        next_input_payload=None,
        final_decision=FinalDecision(
            premises_id="D17", as_of="2026-11-11", policy="P1", memo="APPROVE"
        ),
        duration_ms=2000,
    )
    snapshot = store.get_latest_review(case_id)

    assert snapshot.status == "decided"


@pytest.mark.integration
def test_store_escalate_job_marks_review_for_human_review(tmp_path: Path) -> None:
    store = _initialized_store(tmp_path)
    case_id = _accept_sample(store)
    claimed = store.claim_next_job(stages=("intake",), now=NOW, lease_ttl=LEASE_TTL)
    assert claimed is not None

    store.escalate_job(
        job_id=claimed.job_id,
        lease_token=claimed.lease_token,
        now=NOW + timedelta(seconds=3),
        error_reason="Retry budget exhausted",
        duration_ms=3000,
    )
    snapshot = store.get_review(case_id, 1)

    assert snapshot.status == "human_review"


@pytest.mark.integration
def test_store_new_review_version_preserves_prior_handoffs(tmp_path: Path) -> None:
    store = _initialized_store(tmp_path)
    case_id = _accept_sample(store)
    claimed = store.claim_next_job(stages=("intake",), now=NOW, lease_ttl=LEASE_TTL)
    assert claimed is not None
    store.commit_handoff(
        job_id=claimed.job_id,
        lease_token=claimed.lease_token,
        now=NOW + timedelta(seconds=1),
        output_payload={"v": 1},
        next_stage=None,
        next_input_payload=None,
        final_decision=FinalDecision(
            premises_id="D17", as_of="2026-11-11", policy="P1", memo="REFER"
        ),
        duration_ms=1000,
    )

    v2 = store.start_new_review_version(
        case_id=case_id,
        as_of=date(2026, 11, 12),
        initial_stage="enrichment",
        initial_input={"application": {}, "as_of": "2026-11-12"},
        rubric_version="R1",
        policy_version="P1",
        now=NOW + timedelta(days=1),
    )

    assert (v2.review_version, len(store.list_handoffs(case_id, 1))) == (2, 1)


@pytest.mark.integration
def test_store_get_latest_review_unknown_case_raises_not_found(tmp_path: Path) -> None:
    store = _initialized_store(tmp_path)

    with pytest.raises(CaseNotFoundError):
        store.get_latest_review("nonexistent-case")


@pytest.mark.integration
def test_store_queue_metrics_reports_ready_count_and_age(tmp_path: Path) -> None:
    store = _initialized_store(tmp_path)
    _accept_sample(store)

    metrics = store.queue_metrics(NOW + timedelta(seconds=30))

    assert (metrics.ready_count, metrics.oldest_ready_age_seconds) == (1, 30.0)
