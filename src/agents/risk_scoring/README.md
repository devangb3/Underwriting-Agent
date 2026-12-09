Run:

# Build the standalone risk-scoring image for Fargate (linux/amd64)
docker build --platform linux/amd64 -f Dockerfile.risk-scoring -t underwriting-risk-scoring:latest .

# Run locally against Bedrock (reads AWS creds + env vars)
uv run python -m src.agents.risk_scoring --provider bedrock examples/risk_scoring/B12.json

# Run locally against Ollama (On-prem)
OLLAMA_MODEL=gemma4:26b DISABLE_TRACING=1 uv run python -m src.agents.risk_scoring --provider ollama examples/risk_scoring/B12.json

# Save the assessment to S3 as well as printing it (opt-in)
RESULTS_BUCKET=cohort2-team-devang-underwriting-assessments \
  uv run python -m src.agents.risk_scoring --provider bedrock examples/risk_scoring/B12.json
# Writes s3://<bucket>/risk-scoring/B12/2026-11-11/<UTC timestamp>.json.
# Set RESULTS_PREFIX to change the "risk-scoring" prefix. See docs/assessment-storage.md.
