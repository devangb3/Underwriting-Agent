# Underwriting Insurance Agent

This project explores how four agents can review a restaurant’s application for fire coverage. Intake captures the owner’s claims, enrichment checks them against inspection records, risk scoring assesses the evidence, and recommendation applies a fictional policy to approve, deny, or refer the case. Each agent passes a structured result to the next.

The starter runs offline. In the demo, a diner owner reports a fryer suppression repair after a failed inspection. The pipeline refers the case for review because the inspection cannot confirm the later repair.

## Run the demo

From the repository root, use Python 3.12 and uv.

```sh
uv run --locked python -m underwriting
```

We plan to use GPT 6.1 Terra through Foundry for the agents’ reasoning steps. See the [design note](docs/underwriting-design.md) for the handoffs and example cases.

