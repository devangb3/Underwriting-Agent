# Underwriting Insurance Agent

This project explores how four agents can review a restaurant’s application for fire coverage. Intake captures the owner’s claims, enrichment checks them against inspection records, risk scoring assesses the evidence, and recommendation applies a fictional policy to approve, deny, or refer the case. Each agent passes a structured result to the next.

In the demo, a diner owner reports a fryer suppression repair after a failed inspection. OpenRouter extracts the applicant’s claims, and the pipeline refers the case for review because the inspection cannot confirm the later repair.

## Run the demo

From the repository root, set `OPENROUTER_API_KEY` in `.env` and run the demo with Python 3.12 and uv.

```sh
uv run --locked --env-file .env python -m src
```

The default model is `openai/gpt-6.1-terra`. Pass `--prompt` followed by application text to supply custom prompt.

The [design note](docs/underwriting-design.md) describes the remaining agent handoffs and example cases.

## Run the intake workspace

With `OPENROUTER_API_KEY` in `.env`, start the local server from the repository root.

```sh
uv run --locked --env-file .env python -m src.views.web
```

Open [the intake workspace](http://127.0.0.1:48763). The agent asks for any missing information and lets you download the resulting claims as JSON. Use `--port` to choose another port.

The [intake design note](docs/intake-interview.md) describes how questions are selected and how draft state is handled.

