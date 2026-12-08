# Underwriting Insurance Agent

Intake captures a restaurant owner’s claims. Enrichment checks them against dated inspection, contractor, and carrier records. The pipeline scores the retrieved evidence using rubric R1 and submits the assessment and source records for a P1 recommendation.

## Architecture

![Underwriting agent architecture](docs/architecture.svg)

The pipeline controller passes each application through four agents. Intake collects the applicant's claims. Enrichment checks them against records from the mock servers over MCP. Risk scoring uses a tool to open the records it needs before scoring, and recommendation drafts and reviews the decision. If any stage fails, the case stops for human review. See the [architecture notes](docs/architecture.md) for details.

Use Python 3.12 and uv. Set `OPENROUTER_API_KEY` in `.env` for the web workspace and live agent commands.

## Run with Docker Compose

Set `OPENROUTER_API_KEY` in a local `.env` file for live model calls. From the repository root, start the intake workspace and evidence MCP server with Docker Compose.

```sh
docker compose up --build --wait
```

Open [the intake workspace](http://127.0.0.1:48763). If port 48763 is in use, set `INTAKE_PORT=48764` in `.env` before starting Compose and open that port instead. Upload examples are in `examples/uploads/` . The evidence server is accessible inside Compose at `http://evidence:48801/mcp`.

Run enrichment or score a bundled packet from the intake container. To pass the resulting assessment to recommendation, save it locally and mount it into a one-off container.

```sh
docker compose exec -T intake python -m src.views.research --restaurant "Maple Diner" --premises D17 --reported-repair 2026-11-10 --as-of 2026-11-11
docker compose exec -T intake python -m src.agents.risk_scoring examples/risk_scoring/D17.json > D17-assessment.json
docker compose run --rm -v "$PWD/D17-assessment.json:/tmp/assessment.json:ro" intake python -m src.agents.recommendation examples/risk_scoring/D17.json /tmp/assessment.json
```

Use `docker compose logs` to inspect the services and `docker compose down` to stop them.

## Run the end-to-end pipeline

In the web workspace, complete the interview, select the evidence cutoff under **Review as of**, and choose **Submit for review**. The result includes a case ID and the accepted recommendation or a reason for human review.

For text applications, start the local evidence service with `uv run --locked python -m mock_apis`. In another terminal, pass one or more UTF-8 narratives to the batch command. The historical cutoff below exercises the sample applications against the records available that day.

```sh
uv run --locked --env-file .env python -m src.views.review --as-of 2026-11-11 \
  examples/uploads/B12-oven-bakery.txt examples/uploads/F24-takeaway.txt examples/uploads/D17-diner.txt
```

Override loop limits for one run with `--max-retries`, `--max-research-turns`, `--max-research-tool-calls`, `--max-scoring-turns`, or `--max-recommendation-rounds`. For example, append `--max-retries 3` to the batch command for up to three retries after the initial attempt. Use `0` to disable retries. The web server accepts the same flags at startup. Each standalone agent lists its applicable flags and defaults in `--help`.

The command emits one JSON object per file with its case ID, assessment and recommendation. A failed stage records an escalation reason, and the batch continues. The exit status is 1 if a file failed or a stage escalated. A completed policy referral is a successful review. Search Phoenix for the review span's `case.id` to inspect the handoffs.

## Inspect agent traces

Open the **underwriting-agent** project in [local Phoenix](http://127.0.0.1:6006). Each intake turn or standalone agent invocation creates an agent span with its inputs, output, and duration. Expand it to inspect model and tool calls, failures, token counts, and costs reported by OpenRouter. Uploaded images and PDFs appear as attachment metadata.

The host commands export OTLP/HTTP to `http://127.0.0.1:6006/v1/traces`. Docker Desktop routes Compose commands through `host.docker.internal` to the same collector. Set `PHOENIX_COLLECTOR_ENDPOINT` to override the full URL or `PHOENIX_PROJECT_NAME` to change projects. When embedding the agents in another Python process, call `src.observability.configure_tracing()` once at startup.

## Run the intake agent

```sh
uv run --locked --env-file .env python -m src.views.web
```

Open [the intake workspace](http://127.0.0.1:48763). The agent asks for any missing information and lets you download the resulting claims as JSON. Use `--port` to choose another port.

The [intake design note](docs/intake-interview.md) describes how intake questions are selected.

## Run the enrichment agent

Start the JSON-backed evidence MCP server from the repository root.

```sh
uv run --locked python -m mock_apis
```

In another terminal, supply the business and premises directly to enrichment. This example reviews the diner before its November 12 field certificate became available.

```sh
uv run --locked --env-file .env python -m src.views.research --restaurant "Maple Diner" --premises D17 --reported-repair 2026-11-10 --as-of 2026-11-11
```

The command prints its JSON report to stdout. The enrichment app is the MCP host. Its client connects to `http://127.0.0.1:48801/mcp` over Streamable HTTP, discovers the tools and reuses its session during research. Set `EVIDENCE_MCP_URL` to override the full endpoint. To change the server port, pass `--port` to `mock_apis`. The lab loss-history window covers three years through the most recent October 31.


### Inspect an investigation

The enrichment report includes retrieved evidence and missing documents. Open the enrichment span in Phoenix to inspect each lookup, its arguments, and its result.

The server exposes `list_premises`, `inspections`, `service_records`, and `loss_runs`. Each evidence tool accepts `catalog=true` to list dated titles, `query` to search the scoped archive, and a `document_ids` list to open selected records. The model chooses which MCP tools to call and supplies their arguments. It sees each result before deciding whether to search further or return its report. The host caps each investigation at 24 model turns and 64 tool calls.

For example, run D17 with the November 11 cutoff and repeat with `--as-of 2026-11-12`. In both reviews the inspection points to a repair job card. On November 11 its field certificate is missing. On November 12 the certificate points to a witness sheet for the fryer and grill. A passing test on the prep-room circuit is available at both cutoffs.

## Run the risk scoring agent

From the repository root, pass a saved packet to the scorer agent.

```sh
uv run --locked --env-file .env python -m src.agents.risk_scoring examples/risk_scoring/D17.json
```

The assessment includes findings for cooking, suppression, exhaust, and losses. Each finding lists the cited records and any missing evidence. `possible_points` gives the points for each factor, and `possible_totals` gives the distinct totals for the scenarios the model identified.
### Standalone recommendation

With a saved case and its risk-scoring output, run the evaluator-optimizer recommendation pattern:

```sh
uv run --locked --env-file .env python -m src.agents.risk_scoring examples/risk_scoring/D17.json > /tmp/D17-assessment.json
uv run --locked --env-file .env python -m src.agents.recommendation examples/risk_scoring/D17.json /tmp/D17-assessment.json
```

The result includes the accepted memo or escalation reason. Phoenix shows each optimizer and evaluator attempt.

### Reproduce the grading cases

From the repository root, these runs use the locked environment and require no model credentials.

```sh
uv run --locked pytest -q tests/test_enrichment.py tests/test_risk_scoring.py tests/test_recommendation.py
uv run --locked python -m scripts.grade_benchmark
uv run --locked python -m scripts.replay_timeouts
```

The benchmark regrades the decisions, controlling rules and exact totals captured in the original six-case runs. F24 requires `[14]` and `REFER` because order F-318 remains open. The historical pipeline returned `[4, 14]`, giving it 5/6. Both single-agent baselines scored 6/6.

The timeout replay injects a persistent failure first at bakery intake and then at the inspection transport call. Each output line contains the attempted operations, controller result, downstream model call count and OpenTelemetry spans. A captured run is in [bakery-timeouts.jsonl](examples/failure_runs/bakery-timeouts.jsonl).

For the live November 4 denial, start the evidence server and configure OpenRouter as described above, then run:

```sh
uv run --locked --env-file .env python -m src.views.review --as-of 2026-11-04 examples/uploads/D17-nov4.txt
```

The inspection archive includes the original DI5 witnessed retest. Its November 4 publication date precedes W21 and S22. The expected result is `[14]` and `DENY` under P1.
