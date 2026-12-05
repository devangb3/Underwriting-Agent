"""Persist referrals and report whether the reviewer handoff was recorded."""

from src.models.review import Review, Verdict
from src.models.review_queue import ReviewConflict, ReviewQueue
from src.observability import log_failure


def handoff(review: Review, submission: dict[str, object]) -> Review:
    if review.failed_stage is None and review.verdict is not Verdict.REFER:
        return review
    try:
        return ReviewQueue.from_env().enqueue(review, submission)
    except ReviewConflict:
        raise
    except Exception as exc:
        log_failure("reviewer handoff", exc, review.case_id)
        return review.model_copy(update={"handoff_status": "unavailable"})
