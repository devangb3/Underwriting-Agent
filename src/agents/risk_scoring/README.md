Run:

# Build the standalone risk-scoring image for Fargate (linux/amd64)
docker build --platform linux/amd64 -f Dockerfile.risk-scoring -t underwriting-risk-scoring:latest .

# Run locally against Bedrock (reads AWS creds + env vars)
uv run python -m src.agents.risk_scoring --provider bedrock examples/risk_scoring/B12.json

# Run locally against Ollama (On-prem)
OLLAMA_MODEL=llama3.1:8b DISABLE_TRACING=1 uv run python -m src.agents.risk_scoring --provider ollama examples/risk_scoring/B12.json