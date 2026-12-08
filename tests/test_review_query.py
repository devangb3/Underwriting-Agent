"""Unit tests for ReviewQueryService using a deterministic fake ReviewReadStore."""

from datetime import UTC, date, datetime

import pytest

from src.controllers.review_query import ReviewQueryService
from src.models.review import Stage
from src.models.workflow import (
    CaseNotFoundError,
    FinalDecision,
    HandoffRecord,
    JsonObject,
    QueueMetrics,
    ReviewSnapshot,
    ReviewStatus,
)

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
CUTOFF = date(2026, 11, 11)
CASE_ID = "case-1"
FINDING = {"reason": "Inspected.", "evidence_ids": ["E1"], "missing_evidence": None}
CASE_OUTPUT: JsonObject = {
    "premises_id": "D17",
    "as_of": "2026-11-11",
    "summary": {"findings": "Clean.", "evidence_ids": ["E1"], "open_questions": []},
    "missing_documents": [],
    "evidence": [],
}
ASSESSMENT_OUTPUT: JsonObject = {
    "premises_id": "D17",
    "as_of": "2026-11-11",
    "rubric": "R1",
    "findings": {
        "cooking": FINDING,
        "suppression": FINDING,
        "exhaust": FINDING,
        "losses": FINDING,
        "scenarios": [
            {
                "cooking": "oven_reheat",
                "suppression": "current",
                "exhaust": "current",
                "losses": "zero",
            }
        ],
    },
    "possible_points": {"cooking": [0]},
    "possible_totals": [0],
}
DECISION = FinalDecision(
    premises_id="D17", as_of="2026-11-11", policy="accept", memo="Accept D17."
)


def _snapshot(
    *,
    review_version: int = 1,
    status: ReviewStatus = "open",
    final_decision: FinalDecision | None = None,
    failed_stage: Stage | None = None,
    escalation: str | None = None,
) -> ReviewSnapshot:
    return ReviewSnapshot(
        case_id=CASE_ID,
        review_version=review_version,
        as_of=CUTOFF,
        rubric_version="R1",
        policy_version="P1",
        status=status,
        final_decision=final_decision,
        failed_stage=failed_stage,
        escalation=escalation,
    )


def _handoff(stage: Stage, output: JsonObject) -> HandoffRecord:
    return HandoffRecord(
        case_id=CASE_ID,
        review_version=1,
        stage=stage,
        output_payload=output,
        committed_at=NOW,
    )


class _FakeReviewReadStore:
    def __init__(
        self,
        snapshots: list[ReviewSnapshot],
        handoffs: list[HandoffRecord] | None = None,
    ) -> None:
        self._snapshots = {snapshot.review_version: snapshot for snapshot in snapshots}
        self._handoffs = handoffs or []

    def get_latest_review(self, case_id: str) -> ReviewSnapshot:
        if case_id != CASE_ID or not self._snapshots:
            raise CaseNotFoundError(f"Unknown case_id: {case_id}")
        return self._snapshots[max(self._snapshots)]

    def get_review(self, case_id: str, review_version: int) -> ReviewSnapshot:
        if case_id != CASE_ID or review_version not in self._snapshots:
            raise CaseNotFoundError(f"Unknown review: {case_id}/{review_version}")
        return self._snapshots[review_version]

    def list_handoffs(self, case_id: str, review_version: int) -> list[HandoffRecord]:
        return [h for h in self._handoffs if h.review_version == review_version]

    def queue_metrics(self, now: datetime) -> QueueMetrics:
        return QueueMetrics(0, 0, None)


DECIDED_HANDOFFS = [
    _handoff("enrichment", CASE_OUTPUT),
    _handoff("risk_scoring", ASSESSMENT_OUTPUT),
    _handoff("recommendation", DECISION.model_dump(mode="json")),
]


def _decided_service() -> ReviewQueryService:
    snapshot = _snapshot(status="decided", final_decision=DECISION)
    return ReviewQueryService(_FakeReviewReadStore([snapshot], DECIDED_HANDOFFS))


def _closed_review(service: ReviewQueryService) -> JsonObject:
    review = service.progress(CASE_ID).model_dump(mode="json")["review"]
    return review


# ---------- open reviews ----------


def test_review_query_open_review_has_no_review() -> None:
    store = _FakeReviewReadStore([_snapshot()], [_handoff("enrichment", CASE_OUTPUT)])
    service = ReviewQueryService(store)

    progress = service.progress(CASE_ID)

    assert progress.review is None


def test_review_query_open_review_lists_completed_stages() -> None:
    store = _FakeReviewReadStore([_snapshot()], [_handoff("enrichment", CASE_OUTPUT)])
    service = ReviewQueryService(store)

    progress = service.progress(CASE_ID)

    assert progress.completed_stages == ["enrichment"]


def test_review_query_open_review_reports_open_status() -> None:
    service = ReviewQueryService(_FakeReviewReadStore([_snapshot()]))

    progress = service.progress(CASE_ID)

    assert progress.status == "open"


# ---------- decided reviews ----------


def test_review_query_decided_review_reports_decided_status() -> None:
    progress = _decided_service().progress(CASE_ID)

    assert progress.status == "decided"


def test_review_query_decided_review_carries_memo() -> None:
    review = _closed_review(_decided_service())

    assert review["memo"] == "Accept D17."


def test_review_query_decided_review_carries_policy() -> None:
    review = _closed_review(_decided_service())

    assert review["policy"] == "accept"


def test_review_query_decided_review_carries_premises_id() -> None:
    review = _closed_review(_decided_service())

    assert review["premises_id"] == "D17"


def test_review_query_decided_review_carries_scored_totals() -> None:
    progress = _decided_service().progress(CASE_ID).model_dump(mode="json")

    assert progress["review"]["assessment"]["possible_totals"] == [0]


def test_review_query_decided_review_has_no_failed_stage() -> None:
    review = _closed_review(_decided_service())

    assert review["failed_stage"] is None


# ---------- escalated reviews ----------


def _escalated_at_risk_scoring() -> ReviewQueryService:
    snapshot = _snapshot(
        status="human_review", failed_stage="risk_scoring", escalation="Model timed out"
    )
    store = _FakeReviewReadStore([snapshot], [_handoff("enrichment", CASE_OUTPUT)])
    return ReviewQueryService(store)


def test_review_query_escalated_review_reports_failed_stage() -> None:
    review = _closed_review(_escalated_at_risk_scoring())

    assert review["failed_stage"] == "risk_scoring"


def test_review_query_escalated_review_carries_escalation_reason() -> None:
    review = _closed_review(_escalated_at_risk_scoring())

    assert review["escalation"] == "Model timed out"


def test_review_query_escalated_review_reads_premises_from_enrichment() -> None:
    review = _closed_review(_escalated_at_risk_scoring())

    assert review["premises_id"] == "D17"


def test_review_query_escalated_review_has_no_assessment() -> None:
    review = _closed_review(_escalated_at_risk_scoring())

    assert review["assessment"] is None


def test_review_query_escalated_before_enrichment_has_no_premises_id() -> None:
    snapshot = _snapshot(
        status="human_review", failed_stage="enrichment", escalation="No records"
    )
    service = ReviewQueryService(_FakeReviewReadStore([snapshot]))

    review = _closed_review(service)

    assert review["premises_id"] is None


# ---------- versions and unknown ids ----------


def test_review_query_without_version_returns_latest_version() -> None:
    store = _FakeReviewReadStore([_snapshot(), _snapshot(review_version=2)])
    service = ReviewQueryService(store)

    progress = service.progress(CASE_ID)

    assert progress.review_version == 2


def test_review_query_with_version_returns_that_version() -> None:
    store = _FakeReviewReadStore([_snapshot(), _snapshot(review_version=2)])
    service = ReviewQueryService(store)

    progress = service.progress(CASE_ID, 1)

    assert progress.review_version == 1


def test_review_query_unknown_case_raises_not_found() -> None:
    service = ReviewQueryService(_FakeReviewReadStore([_snapshot()]))

    with pytest.raises(CaseNotFoundError):
        service.progress("missing-case")


def test_review_query_unknown_version_raises_not_found() -> None:
    service = ReviewQueryService(_FakeReviewReadStore([_snapshot()]))

    with pytest.raises(CaseNotFoundError):
        service.progress(CASE_ID, 9)
