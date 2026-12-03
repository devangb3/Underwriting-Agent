class IntakeError(ValueError):
    """The application or the model's extracted claims are invalid."""


class OutsideIntakeScope(IntakeError):
    """The applicant requested help outside the intake interview."""


class ModelOutputError(IntakeError):
    """A model response still failed validation after one correction."""

    def __init__(self, stage: str, issues: list[dict[str, object]]) -> None:
        self.issues = issues
        super().__init__(f"Invalid {stage} after correction: {issues}")
