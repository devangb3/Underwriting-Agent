from src.models.domain import Assessment, Suppression


def recommendation_agent(assessment: Assessment) -> str:
    if assessment.findings.suppression == Suppression.UNVERIFIED:
        return "Refer: request dated evidence confirming suppression is operational."
    if assessment.max_points >= 10:
        return "Deny: the demo policy excludes a verified suppression failure."
    return "Approve under the demo fryer suppression policy."
