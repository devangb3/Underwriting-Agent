from src.models.domain import Application, Findings, Inspection, Suppression


def enrichment_agent(
    application: Application, inspection: Inspection | None
) -> Findings:
    status = Suppression.UNVERIFIED
    if inspection is not None:
        if inspection.working:
            status = Suppression.WORKING
        elif (
            application.reported_repair is None
            or application.reported_repair < inspection.inspected_on
        ):
            status = Suppression.FAILED
    return Findings(application, inspection, status)
