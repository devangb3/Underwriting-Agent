"""Evidence checks that constrain the model's proposed scenarios."""

from src.agents.risk_scoring.records import Case
from src.agents.risk_scoring.rubric import AssessmentError, Findings
from src.models.loss_history import coverage_gap


def control_states(case: Case) -> set[str]:
    """A subsequent repair makes a failed test uncertain until a matching retest."""
    rows = [r.model_dump() for b in case.evidence for r in b.records]
    active_systems = {r["system_id"] for r in rows if r.get("active_equipment") is True}
    # Older saved packets predate the explicit activity field. A failed system
    # on an official order still cannot be scored as current without a retest.
    ordered_systems = {r.get("system_id") for r in rows if r.get("kind") == "order"}
    record_ids = {row["id"] for row in rows}
    states = set()
    for system in active_systems | ordered_systems:
        history = [r for r in rows if r.get("system_id") == system]
        tests = [
            r
            for r in history
            if r.get("kind") in ("inspection", "functional_test")
            and r.get("control") in ("pass", "fail")
        ]
        if not tests:
            continue
        latest = max(r["performed_at"] for r in tests)
        failures = [
            r for r in tests if r["performed_at"] == latest and r["control"] == "fail"
        ]
        if not failures:
            continue
        repaired = any(
            r.get("kind") == "repair" and r["performed_at"] > latest for r in history
        )
        if repaired:
            states.add("repaired")
        elif system in active_systems and any(
            all(
                ref.rsplit(":", 1)[-1] in record_ids
                for ref in row.get("references", [])
            )
            for row in failures
        ):
            states.add("verified_failure")
        else:
            states.add("failed")
    return states


def has_open_order(case: Case) -> bool:
    orders = sorted(
        (
            r.model_dump()
            for b in case.evidence
            if b.provider == "inspections"
            for r in b.records
        ),
        key=lambda r: r.get("performed_at", ""),
    )
    statuses: dict[str, str] = {}
    for row in orders:
        if row.get("kind") == "order" or row.get("order_id"):
            statuses[row.get("order_id", row["id"])] = row.get(
                "order_status", "unknown"
            )
    return any(status != "closed" for status in statuses.values())


def check_findings(case: Case, findings: Findings) -> None:
    states = control_states(case)
    categories = {s.suppression for s in findings.scenarios}
    if states.intersection({"failed", "verified_failure"}) and categories != {"failed"}:
        raise AssessmentError(
            "The active system failed and has no subsequent repair or passing test. Use failed only."
        )
    if states == {"repaired"} and categories != {"current", "failed"}:
        raise AssessmentError(
            "The repair lacks a matching field test. Include current and failed."
        )
    loss = findings.losses
    gap = coverage_gap(
        case.as_of,
        (
            record.model_dump()
            for batch in case.evidence
            if batch.provider == "loss-runs"
            for record in batch.records
            if record.id in loss.evidence_ids
        ),
    )
    if gap and (
        not loss.missing_evidence or len({s.losses for s in findings.scenarios}) == 1
    ):
        raise AssessmentError(gap)
