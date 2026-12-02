# Durable message passing for underwriting

The design uses explicit, typed messages between intake, enrichment, risk scoring, and recommendation. PostgreSQL holds pending work and completed handoffs in durable storage. Each agent receives its input as an argument and returns a result. Workers own delivery, validation, and retries. This keeps underwriting rules independently testable and gives each case a recovery point after every completed stage.

The [review controller](../src/controllers/pipeline.py) calls the agents in one process. Each agent lives in its own directory under `src/agents/`. Shared domain types and model call contracts live in `src/models/`, and the OpenRouter client lives in `src/providers/`. The CLI in `src/views/` parses input and displays the decision. The queue and worker behavior described here are proposed for the production service.

## What crosses each boundary

| Stage | Reads | Produces |
| --- | --- | --- |
| Intake | Submitted application | Structured applicant claims with their sources and stated dates |
| Enrichment | Intake result and relevant inspection, service, and claims records | Findings with supporting evidence, conflicting claims, and unresolved questions |
| Risk scoring | Findings and the applicable scoring rubric | Score or range, factor contributions, and the evidence and uncertainty that explain them |
| Recommendation | Assessment and the applicable decision policy | Approval, denial, or referral with the rule, rationale, and any evidence the underwriter should request |

Each job identifies the case, review version, and stage. Its input is a typed payload or a reference to an immutable payload. The review records its rubric and policy versions. A new document can start a new review version while preserving the evidence behind the earlier decision. See the [restaurant underwriting examples](underwriting-design.md) for the evidence each stage needs.

## How a case advances

1. **Accept the application.** In one transaction, the API records the application, a client-scoped idempotency key, and the intake job. It returns the case ID after commit. If the response is lost, a retry with the same key and application returns the original case ID. Reusing the key with different content returns a conflict.
2. **Claim one stage.** A worker atomically claims an eligible job with a fresh lease token and an expiry time. It records the attempt and releases the database transaction before calling a model or looking up evidence. If the worker dies, another worker can claim the job after expiry.
3. **Commit the handoff.** After validating the result, the worker verifies its lease token and expiry, saves the output, marks the job complete, and inserts the successor job in one transaction. A uniqueness constraint on the case, review version, and stage prevents duplicate jobs. The final stage records the decision and closes the review in its completion transaction.

Delivery is **at least once**. If a worker crashes after a model responds and before the handoff commits, its replacement may repeat a billable call. Only the worker holding the current lease can advance the review. A crash after commit leaves the successor ready to run, so recovery can start there.

## Retries and referrals

| Outcome | Worker action |
| --- | --- |
| Timeout, rate limit, or temporary provider outage | Reschedule the same stage with exponential backoff and jitter, honoring a provider retry delay when supplied. Persist the attempt count across restarts. |
| Malformed result or a finding that contradicts its cited evidence | Record the validation error and allow a bounded retry with the original input and specific feedback. |
| Valid finding with missing evidence | Advance normally. For example, a failed inspection followed by an owner-reported repair leaves suppression unverified. Scoring carries the range forward and recommendation can request a dated service certificate. |
| Retry budget exhausted | Stop automated processing and flag the case for human review with the failed stage, reason, and available evidence. |

## Load and visibility

Start with one job table and a bounded worker pool. Workers process independent cases concurrently. Stage-specific concurrency limits can protect a slow inspection service or a model quota. Monitor queue depth and the age of the oldest ready job. When the service reaches its admission limit, return a retryable response before accepting another application.

Trace each attempt by case, review version, stage, and attempt number. Record input and output references, queue wait, execution duration, outcome, and reported token usage. Count known usage from retries toward case cost and mark usage as unknown when a worker loses the response. Measure end-to-end latency from application acceptance until the system records a decision or flags the case for human review, including queue waits and retry delays.
