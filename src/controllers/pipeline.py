"""Pass a single application through the four underwriting stages in process."""

from datetime import date
from uuid import uuid4

from pydantic import ValidationError

from src.agents.enrichment.research import research
from src.agents.enrichment.sources import ResearchError
from src.agents.intake.agent import extract_application
from src.agents.intake.errors import IntakeError
from src.agents.recommendation.agent import recommendation_agent
from src.agents.recommendation.policy import Policy
from src.agents.risk_scoring.agent import ScoringError, score_risk
from src.agents.risk_scoring.records import Case, RecordError
from src.agents.risk_scoring.rubric import (
    DEFAULT_RUBRIC,
    AssessmentError,
    Rubric,
    RubricError,
)
from src.models.domain import Application
from src.models.evidence_gateway import EvidenceError, EvidenceGateway
from src.models.language_model import ModelError
from src.models.review import Review, ReviewModels, Stage, Verdict
from src.observability import log_failure, record_value, span_scope
from src.retry import CaseDeadlineExceeded, check_deadline, with_case_deadline


@with_case_deadline
def run_review(
    submission: str | Application,
    cutoff: date,
    models: ReviewModels,
    *,
    repair_status: str | None = None,
    rubric: Rubric = DEFAULT_RUBRIC,
    policy: Policy | None = None,
    evidence: EvidenceGateway | None = None,
    case_id: str | None = None,
) -> Review:
    case_id = case_id or str(uuid4())
    site = None
    assessment = None
    report = None
    stage: Stage = "intake"
    with span_scope(
        "underwriting.review",
        {"openinference.span.kind": "CHAIN", "case.id": case_id},
    ) as span:
        record_value(span, "input", {"submission": submission, "as_of": cutoff})
        try:
            check_deadline()
            if isinstance(submission, str):
                application, _ = extract_application(submission, models.intake)
            else:
                application = submission
            stage = "enrichment"
            check_deadline()
            report = research(
                application,
                cutoff,
                models.enrichment,
                repair_status=repair_status,
                evidence=evidence,
            )
            site = report.premises_id
            stage = "risk_scoring"
            check_deadline()
            case = Case.model_validate(report.model_dump())
            assessment = score_risk(case, models.scoring, rubric=rubric)
            stage = "recommendation"
            check_deadline()
            decision = recommendation_agent(
                case,
                assessment,
                models.optimizer,
                models.evaluator,
                policy=policy,
                rubric=rubric,
            )
            check_deadline()
            review = Review(
                case_id=case_id,
                as_of=cutoff,
                premises_id=site,
                assessment=assessment,
                policy=decision.policy,
                memo=decision.memo,
                verdict=decision.verdict,
                escalation="Recommendation needs an underwriter."
                if decision.escalation is not None
                else None,
                failed_stage=stage if decision.escalation is not None else None,
                reason_code="stage_failed"
                if decision.escalation is not None
                else ("policy_referral" if decision.verdict is Verdict.REFER else None),
            )
        except (
            IntakeError,
            ResearchError,
            EvidenceError,
            ValidationError,
            RecordError,
            ScoringError,
            AssessmentError,
            RubricError,
            ModelError,
            TimeoutError,
        ) as error:
            log_failure(stage, error, case_id)
            review = Review(
                case_id=case_id,
                as_of=cutoff,
                premises_id=site,
                assessment=assessment,
                escalation="The case exceeded its review time budget."
                if isinstance(error, CaseDeadlineExceeded)
                else f"Automated {stage.replace('_', ' ')} could not complete.",
                reason_code="deadline_exceeded"
                if isinstance(error, CaseDeadlineExceeded)
                else "stage_failed",
                failed_stage=stage,
            )
        except Exception as exc:
            log_failure(stage, exc, case_id)
            review = Review(
                case_id=case_id,
                as_of=cutoff,
                premises_id=site,
                assessment=assessment,
                escalation="An unexpected processing error requires an underwriter.",
                reason_code="unexpected_error",
                failed_stage=stage,
            )
        if report is not None and review.reason_code is not None:
            try:
                review.retain_evidence(report.model_dump(mode="json"))
            except Exception as exc:
                log_failure("serialize review evidence", exc, case_id)
        record_value(span, "output", review)
        return review
