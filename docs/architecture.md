# Durable message passing for underwriting

The proposed production design passes explicit, typed messages between four stages: intake, enrichment, risk scoring, and recommendation. PostgreSQL stores pending jobs and completed handoffs. Each agent takes an input and returns a result, while workers handle delivery, validation, and retries. This keeps underwriting rules easy to test on their own and gives each case a recovery point after every stage.

## Current workflows

The running pipeline uses explicit, in-process message passing. A CLI submission starts with narrative intake. A completed web interview enters enrichment with the applicant's reviewed claims and repair status. Both paths use the same controller and explicit review cutoff. A failed stage returns a case ID, stage, and reason for human review. A policy referral is an accepted recommendation memo.

The research agent selects its next lookup after reading the preceding results. The app hosts an MCP client for each investigation. It initializes a Streamable HTTP session, discovers the evidence tools, and invokes them on the local MCP server. The server reads dated JSON fixtures for the directory, inspections, contractor records and carrier loss runs. The host closes the session after collecting evidence. The application can identify a premises by its site ID or address, and the insured name must match the directory. Each completed report retains the source version and records visible at its cutoff.

The standalone scorer takes a saved `Case` containing the premises ID, review date, summary, missing documents, and evidence batches. The model receives the summary and a record index, then opens selected records with `get_records`. Python checks that cited IDs were opened and calculates R1 points for each scenario. The returned `Assessment` preserves the factor findings and all distinct possible totals. The controller validates the live enrichment report as a scoring case and passes that same case and its assessment to recommendation. Phoenix nests agent, model and tool spans under the review span for CLI submissions. Web intake turns run before submission and have their own traces.

## Planned pipeline handoffs

| Stage | Reads | Produces |
| --- | --- | --- |
| Intake | Submitted application | Structured applicant claims with sources and stated dates |
| Enrichment | Intake output plus inspection, service, and claims records | Verified findings, conflicting claims, and open questions |
| Risk scoring | Findings and the scoring rubric | Score or range, factor breakdown, and supporting evidence or uncertainty |
| Recommendation | Risk assessment and decision policy | Approval, denial, or referral with the rule, reason, and any needed evidence |

Each job tracks the case ID, review version, and stage, and points to its typed input payload. Each review also records its rubric and policy versions. Adding a new document starts a new review version without overwriting the evidence from earlier decisions. See [restaurant fire underwriting](underwriting-design.md) for examples of what each stage needs.

## How a case advances

1. **Accept the application.** In one database transaction, the API saves the application, a client idempotency key, and the intake job, then returns the case ID. Retrying with the same key and payload returns the original case ID; reusing the key with different content returns a conflict.
2. **Claim a stage.** A worker atomically claims a ready job with a fresh lease token and expiry time, records the attempt, and closes the database transaction before calling a model or external lookup. If the worker crashes, another worker can claim the job once the lease expires.
3. **Commit the handoff.** After validating the output, the worker checks its lease token and expiry, saves the result, marks the job complete, and creates the next stage’s job in one transaction. A unique constraint on `(case, review version, stage)` prevents duplicates. The final stage saves the decision and closes the review.

Delivery is **at least once**. If a worker crashes after a model responds but before committing, the next worker may repeat a billable call. Only the worker holding the active lease can advance the case. If it crashes after committing, recovery resumes cleanly at the next stage.

## Retries and referrals

| Outcome | Worker action |
| --- | --- |
| Timeout, rate limit, or temporary outage | Retry the same stage with exponential backoff and jitter (honoring any provider retry delay). Persist the attempt count across restarts. |
| Invalid output or finding that contradicts cited evidence | Log the validation error and run a bounded retry with the original input and specific feedback. |
| Valid finding with missing evidence | Continue normally. For example, an unverified repair passes a score range forward so recommendation can request a dated service certificate. |
| Retry budget exhausted | Stop automation and flag the case for human review with the failed stage, reason, and available evidence. |

## Load and visibility

Start with one job table and a bounded worker pool that processes independent cases in parallel. Per-stage concurrency limits can protect slow inspection services or model rate limits. Monitor queue depth and the age of the oldest ready job. When the service hits its intake limit, return a retryable error instead of accepting more work.

Trace every attempt by case, review version, stage, and attempt number. Record input and output references, queue wait time, run duration, outcome, and token usage. Include retry tokens in total case cost, and mark usage as unknown if a worker loses a response. Measure end-to-end latency from application acceptance to final decision or human escalation, including queue waits and retry delays.

## Runtime failure handling

The controller stops the current case and withholds its memo on a stage failure. The web and batch entry points keep independent requests and files isolated. Responses carry a case or request ID, and diagnostic logs use that ID and the failed operation.

Phoenix records model and operational metadata by default. Set `UNDERWRITING_TRACE_PAYLOADS=1` to include payloads in a controlled environment with synthetic data.

## Reviewer inbox

The web and batch review commands save policy referrals and stopped cases to one SQLite inbox. Set `UNDERWRITING_REVIEW_DB` to use a different private, writable location. Docker Compose mounts a persistent volume at the default location. Restrict access to the database and its backups to underwriting operators.

On a local checkout, run `uv run --locked python -m src.views.reviewer_queue list` to see pending cases. Use `show CASE_ID` to view the submitted claims and available evidence, and `claim CASE_ID --reviewer NAME` to assign the case. For a Compose deployment, run the same commands with `docker compose exec intake python -m src.views.reviewer_queue`.

The browser reuses the review ID when it retries an unconfirmed handoff for the same draft and cutoff. A committed item is returned on replay. The inbox owns a single row per review ID. A failed database write is surfaced so the operator can retry.

## Review time budget

Each four-stage review uses a 180-second elapsed-time budget. Provider operations receive timeouts capped by the remaining budget. New stages and retry waits check the same deadline. Connector retries apply to recognized transport failures. A case that exhausts its budget is routed to the reviewer inbox with the failed stage and available evidence.
