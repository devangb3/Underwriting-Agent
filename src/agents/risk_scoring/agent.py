from src.models.domain import Assessment, Findings, Suppression


def risk_scoring_agent(findings: Findings) -> Assessment:
    points = {
        Suppression.WORKING: (0, 0),
        Suppression.FAILED: (10, 10),
        Suppression.UNVERIFIED: (0, 10),
    }
    return Assessment(findings, *points[findings.suppression])
