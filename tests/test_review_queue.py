from datetime import date

import pytest

from src.controllers.handoff import handoff
from src.models.review import Review, Verdict
from src.models.review_queue import ReviewConflict, ReviewQueue


def test_policy_referral_retains_material_for_a_reviewer():
    review = Review(
        case_id="case-1",
        as_of=date(2026, 11, 11),
        verdict=Verdict.REFER,
        reason_code="policy_referral",
        memo="REFER: Request the carrier history.",
    )
    review.retain_evidence({"records": ["BI1"]})
    submission: dict[str, object] = {"narrative": "Example submission"}

    handoff(review, submission)
    item = ReviewQueue.from_env().get(review.case_id)

    assert item is not None and (
        item.submission,
        item.evidence,
        item.review.handoff_status,
    ) == (submission, {"records": ["BI1"]}, "queued")


def test_reviewer_claim_cannot_be_overwritten():
    review = Review(case_id="case-1", as_of=date(2026, 11, 11), failed_stage="intake")
    handoff(review, {})
    queue = ReviewQueue.from_env()
    queue.claim(review.case_id, "first-reviewer")

    claimed = queue.claim(review.case_id, "second-reviewer")

    assert claimed is False


def test_a_case_id_cannot_be_reused_for_a_changed_submission():
    review = Review(case_id="case-1", as_of=date(2026, 11, 11), failed_stage="intake")
    handoff(review, {"narrative": "First"})

    with pytest.raises(ReviewConflict, match="changed submission"):
        handoff(review, {"narrative": "Changed"})
