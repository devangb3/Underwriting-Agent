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
from src.agents.risk_scoring.rubric import DEFAULT_RUBRIC, Rubric
from src.models.domain import Application
from src.models.evidence_gateway import EvidenceError, EvidenceGateway
from src.models.language_model import ModelError
from src.models.review import Review, ReviewModels, Stage
from src.observability import record_value, tracer


def run_review(
    submission: str | Application,
    cutoff: date,
    models: ReviewModels,
    *,
    repair_status: str | None = None,
    rubric: Rubric = DEFAULT_RUBRIC,
    policy: Policy | None = None,
    evidence: EvidenceGateway | None = None,
) -> Review:
    case_id = str(uuid4())
    site = None
    assessment = None
    stage: Stage = "intake"
    with tracer.start_as_current_span(
        "underwriting.review",
        attributes={"openinference.span.kind": "CHAIN", "case.id": case_id},
    ) as span:
        record_value(span, "input", {"submission": submission, "as_of": cutoff})
        try:
            if isinstance(submission, str):
                application, _ = extract_application(submission, models.intake)
            else:
                application = submission
            stage = "enrichment"
            report = research(
                application,
                cutoff,
                models.enrichment,
                repair_status=repair_status,
                evidence=evidence,
            )
            site = report.premises_id
            stage = "risk_scoring"
            case = Case.model_validate(report.model_dump())
            assessment = score_risk(case, models.scoring, rubric=rubric)
            stage = "recommendation"
            decision = recommendation_agent(
                case, assessment, models.optimizer, models.evaluator, policy=policy
            )
            review = Review(
                case_id=case_id,
                as_of=cutoff,
                premises_id=site,
                assessment=assessment,
                policy=decision.policy,
                decision=decision.decision,
                memo=decision.memo,
                escalation=decision.escalation,
                failed_stage=stage if decision.escalation is not None else None,
            )
        except (
            IntakeError,
            ResearchError,
            EvidenceError,
            ValidationError,
            RecordError,
            ScoringError,
            ModelError,
            TimeoutError,
        ) as error:
            review = Review(
                case_id=case_id,
                as_of=cutoff,
                premises_id=site,
                assessment=assessment,
                escalation=str(error) or type(error).__name__,
                failed_stage=stage,
            )
        record_value(span, "output", review)
        return review
