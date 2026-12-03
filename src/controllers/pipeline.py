"""Pass underwriting results between the review stages."""

from datetime import date

from src.agents.enrichment.agent import enrichment_agent
from src.agents.intake.agent import extract_application, intake_agent
from src.agents.recommendation.agent import recommendation_agent
from src.agents.risk_scoring.agent import risk_scoring_agent
from src.models.domain import Application, Inspection
from src.models.language_model import StructuredModel


def review(raw: Application, inspection: Inspection | None) -> str:
    application = intake_agent(raw)
    if application.incidents:
        return "Refer: review the reported incidents under the applicable underwriting policy."
    findings = enrichment_agent(application, inspection)
    assessment = risk_scoring_agent(findings)
    return recommendation_agent(assessment)


def review_demo(narrative: str, model: StructuredModel) -> tuple[Application, str]:
    application, _ = extract_application(narrative, model)
    inspection = None
    if application.restaurant.casefold() == "maple diner":
        inspection = Inspection(date(2026, 11, 1), working=False)
    return application, review(application, inspection)
