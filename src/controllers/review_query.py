"""Assemble persisted review progress from durable snapshots and stage handoffs."""

from src.agents.risk_scoring.records import Case
from src.agents.risk_scoring.rubric import Assessment
from src.models.review import Review, Stage
from src.models.store import ReviewReadStore
from src.models.workflow import JsonObject, ReviewProgress, ReviewSnapshot


def _premises_id(
    snapshot: ReviewSnapshot, outputs: dict[Stage, JsonObject]
) -> str | None:
    if snapshot.final_decision is not None:
        return snapshot.final_decision.premises_id
    enrichment = outputs.get("enrichment")
    if enrichment is None:
        return None
    return Case.model_validate(enrichment).premises_id


def _closed_review(
    snapshot: ReviewSnapshot, outputs: dict[Stage, JsonObject]
) -> Review:
    scoring = outputs.get("risk_scoring")
    decision = snapshot.final_decision
    return Review(
        case_id=snapshot.case_id,
        as_of=snapshot.as_of,
        premises_id=_premises_id(snapshot, outputs),
        assessment=None if scoring is None else Assessment.model_validate(scoring),
        policy=None if decision is None else decision.policy,
        memo=None if decision is None else decision.memo,
        escalation=snapshot.escalation,
        failed_stage=snapshot.failed_stage,
    )


class ReviewQueryService:
    """Read one review version and present it in the shape the workspace renders."""

    def __init__(self, store: ReviewReadStore) -> None:
        self._store = store

    def progress(
        self, case_id: str, review_version: int | None = None
    ) -> ReviewProgress:
        snapshot = (
            self._store.get_latest_review(case_id)
            if review_version is None
            else self._store.get_review(case_id, review_version)
        )
        handoffs = self._store.list_handoffs(case_id, snapshot.review_version)
        outputs = {handoff.stage: handoff.output_payload for handoff in handoffs}
        review = (
            None if snapshot.status == "open" else _closed_review(snapshot, outputs)
        )
        return ReviewProgress(
            case_id=snapshot.case_id,
            review_version=snapshot.review_version,
            status=snapshot.status,
            completed_stages=[handoff.stage for handoff in handoffs],
            review=review,
        )
