"""Loop budgets for the underwriting pipeline. Retries exclude the initial call."""

MAX_RETRIES = 1
MAX_RESEARCH_TURNS = 24
MAX_RESEARCH_TOOL_CALLS = 64
MAX_SCORING_TURNS = 10
MAX_RECOMMENDATION_ROUNDS = 2
