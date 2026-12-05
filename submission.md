# Multi-Agent Underwriting Pipeline

**Repository:** [https://github.com/devangb3/Underwriting-Agent](https://github.com/devangb3/Underwriting-Agent)

This project is a four-agent pipeline that reviews restaurant applications for commercial fire insurance. Instead of asking one model to make the entire decision in a single step, it divides the work into four focused stages: capturing what the applicant reports, checking those claims against official records, scoring the fire risk, and writing a final recommendation to approve, deny, or refer the case to a human underwriter.


## 1. State and memory design

**Design choice: Explicit message passing** (rather than a shared state store).

Each agent receives only the typed input it needs for its stage and returns a structured output to the pipeline controller, which passes that result to the next stage. Keeping state out of a shared mutable store avoids hidden side effects, makes every handoff visible in traces, and lets each agent be unit-tested on its own with a fixed input.

- **Intake**
  - *Reads:* The raw application narrative.
  - *Produces:* Structured applicant claims (`Application`), including the restaurant name, property details, reported incidents, and any stated repair dates.
- **Enrichment**
  - *Reads:* The structured `Application` claims and an evidence cutoff date (`as_of`), plus records retrieved from the evidence service.
  - *Produces:* A verified evidence report (`Report`) listing supporting record IDs, conflicts between claims and records, and any unresolved facts.
- **Risk scoring**
  - *Reads:* The validated evidence packet (`Case`) and the R1 fire-risk scoring rubric.
  - *Produces:* A risk `Assessment` containing the calculated score (or score range when evidence is incomplete), factor-by-factor reasoning, and the evidence IDs behind each factor.
- **Recommendation**
  - *Reads:* The validated `Case`, the risk `Assessment`, and the P1 underwriting decision policy.
  - *Produces:* A final underwriting memo recommending `APPROVE`, `DENY`, or `REFER` with supporting citations—or an escalation reason if a stage fails.

![Original design note showing the four agent responsibilities and the rationale for explicit message passing.](misc/screenshots/01-state-and-memory-design.png)


## 2. Standalone agent tests

Each agent was implemented and unit-tested as a standalone function before connecting the pipeline. The tests use stubbed or scripted models so each stage's logic can be verified deterministically without live API calls.

### Intake

In `tests/test_intake.py`, `StubModel` returns a fixed JSON response for two application inputs: one that mentions a repair date and one that does not. The test confirms that Intake accurately parses optional repair dates and trims extra whitespace from the restaurant name.

```python
@pytest.mark.parametrize(
    ("narrative", "response", "repair"),
    [
        (
            "Maple Diner reports a November 10, 2026 repair.",
            '{"restaurant": " Maple Diner ", "property_details": [], "incidents": [], "reported_repair": "2026-11-10"}',
            date(2026, 11, 10),
        ),
        (
            "Maple Diner requests fire coverage.",
            '{"restaurant": "Maple Diner", "property_details": [], "incidents": [], "reported_repair": null}',
            None,
        ),
    ],
)
def test_extract_application_preserves_reported_claims(
    narrative: str, response: str, repair: date | None
) -> None:
    model = StubModel(response)

    application, _ = extract_application(narrative, model)

    assert application == Application("Maple Diner", repair)
```

### Enrichment

Enrichment looks up supporting documents through a local MCP evidence server. In `tests/test_enrichment.py`, this test runs Maple Diner (`D17`), which reported a repair on November 10, under two different evidence cutoff dates. Using a scripted model (`FixtureModel`), it verifies that Enrichment follows document references and only cites the field acceptance test (`S22`) on a cutoff date when that record is actually available.

```python
@pytest.mark.parametrize(
    ("day", "expected"),
    [(EARLY, ["W21", "I41"]), (date(2026, 11, 12), ["W21", "I41", "S22"])],
)
def test_model_follows_a_returned_reference(
    services: EvidenceClient, day: date, expected: list[str]
) -> None:
    model = FixtureModel()

    report = research(DINER, day, model)

    assert report.summary.evidence_ids == expected
```

### Risk scoring

In `tests/test_risk_scoring.py`, a parameterized test loads saved case packets for three restaurants (`B12`, `F24`, and `D17`) and uses a scripted model to request records and classify each fire-risk factor. The scorer verifies the loss-history citations and computes the exact R1 point totals: `[0]` for B12 (low risk), `[14]` for F24 (high risk), and `[4, 14]` for D17. D17 produces two possible totals because the available records do not yet confirm whether its fire-suppression repair passed inspection.

```python
@pytest.mark.parametrize(
    (
        "site",
        "exposure",
        "cooking",
        "suppression",
        "exhaust",
        "loss_ids",
        "controls",
        "loss_reason",
        "expected",
    ),
    [
        (
            "B12",
            "oven_reheat",
            ["BI1", "BA2"],
            ["BS1", "BT2"],
            ["BH1"],
            ["BL1", "BL0"],
            ["current"],
            "The current and predecessor carriers cover all three years with no occurrences.",
            [0],
        ),
        (
            "F24",
            "frying_wok_solid_fuel",
            ["FI1"],
            ["FI1", "FO2", "FD2"],
            ["FS1"],
            ["FL1", "FA1"],
            ["failed"],
            "The adjuster attributed C-118 to dishwasher steam with no ignition.",
            [14],
        ),
        (
            "D17",
            "frying_wok_solid_fuel",
            ["I41", "DI4"],
            ["I41", "W21"],
            ["H14"],
            ["L08", "DL7"],
            ["current", "failed"],
            "The current and pre-transfer runs cover all three years with no occurrences.",
            [4, 14],
        ),
    ],
)
def test_score_saved_packet(
    site,
    exposure,
    cooking,
    suppression,
    exhaust,
    loss_ids,
    controls,
    loss_reason,
    expected,
):
    case = packet(site)
    model = scoring_model(
        exposure,
        cooking,
        suppression,
        exhaust,
        loss_ids[0],
        controls,
        (loss_reason, None),
        ["zero"],
    )

    assessment = score_risk(case, model)

    assert (assessment.findings.losses.evidence_ids, assessment.possible_totals) == (
        loss_ids,
        expected,
    )
```

### Recommendation

Recommendation uses a evaluator/optimizer loop: an **optimizer** drafts the underwriting memo, and an **evaluator** checks whether the draft follows policy rules and cites the right evidence. In `tests/test_recommendation.py`, using the zero-risk B12 bakery fixture, the first test confirms that a complete, well-supported first draft is accepted immediately. The second test simulates an initial draft that omits a required citation (`BL0`), confirming that the optimizer revises the memo using the evaluator's feedback and submits the updated draft for a second review.

`tests/test_recommendation.py`

```python
def test_accepts_supported_first_draft(bakery):
    optimizer = Mock()
    optimizer.complete_text.return_value = completion("optimizer", APPROVE)
    evaluator = Mock()
    evaluator.complete_text.return_value = ACCEPT

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert result.memo == APPROVE


def test_revision_uses_specific_feedback_and_gets_independent_review(bakery):
    optimizer = Mock()
    initial = "APPROVE. BL1 confirms three claim-free years."

    def propose(**kwargs):
        request = json.loads(kwargs["text"])
        corrected = request.get("draft") == initial and "BL0" in request.get(
            "feedback", ""
        )
        return completion("optimizer", APPROVE if corrected else initial)

    optimizer.complete_text.side_effect = propose
    evaluator = Mock()
    evaluator.complete_text.side_effect = [REVISE, ACCEPT]

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert (result.memo, evaluator.complete_text.call_count) == (
        APPROVE,
        2,
    )
```

### Local test results

![Terminal output showing the two intake cases and the two enrichment cases passing in pytest.](misc/screenshots/02a-intake-enrichment-tests.png)

*Initial standalone test run covering Intake and Enrichment. All four test cases passed.*

![Terminal output showing nine standalone test cases passing across all four agents.](misc/screenshots/02b-four-agent-tests.png)

*Full standalone test run across all four agents (Intake, Enrichment, Risk scoring, and Recommendation). All nine test cases passed.*

## 3. Full pipeline and message passing

The pipeline controller (`src/controllers/pipeline.py`) connects all four stages in sequence through explicit message passing:

1. **Intake** turns the raw application text into a typed `Application` object.
2. **Enrichment** receives that `Application` along with an explicit evidence cutoff date (`as_of`) and returns an evidence `Report`.
3. **Risk scoring** validates the `Report` into a scoring `Case` and produces a scored `Assessment`.
4. **Recommendation** receives both the validated `Case` and the `Assessment` to produce the final underwriting memo.

Both the batch CLI and web submissions run through this same controller.

![src/controllers/pipeline.py · lines 22–54](misc/screenshots/03a-pipeline-handoffs.png)

![src/controllers/pipeline.py · lines 55–83](misc/screenshots/03b-pipeline-result.png)

Every completed run returns a `Review` object (`src/models/review.py`) that holds either the finished recommendation memo or, if a stage fails after retrying, the failed stage and escalation reason for human review.

`src/models/review.py`

```python
class Review(BaseModel):
    case_id: str
    as_of: date
    premises_id: str | None = None
    assessment: Assessment | None = None
    policy: str | None = None
    memo: str | None = None
    escalation: str | None = None
    failed_stage: Stage | None = None
```

The batch CLI accepts one or more application files, prints one JSON `Review` per application, and continues processing the remaining files if an individual case fails.

```sh
uv run --locked --env-file .env python -m src.views.review --as-of 2026-11-11 \
  examples/uploads/B12-oven-bakery.txt examples/uploads/F24-takeaway.txt \
  examples/uploads/D17-diner.txt
```

## 4. Tracing implementation

Every review is traced with OpenTelemetry and exported to Phoenix over OTLP/HTTP so each step can be audited end-to-end:

- **Root span (`underwriting.review`):** Wraps the entire case review, attaches the `case_id`, and records total end-to-end latency.
- **Stage spans:** An agent decorator wraps each of the four stages to capture the agent name, its exact input and output, and its elapsed duration.
- **Model and tool spans:** Nested inside each stage to log every LLM request, tool call, prompt/output token count, and provider-reported cost.

Inside the OpenRouter provider (`src/providers/openrouter.py`), token usage and cost are recorded on the span immediately after the HTTP response arrives—before schema validation runs. That ensures any response rejected by validation still counts toward observed cost.

![src/observability.py · lines 21–49](misc/screenshots/04a-tracing-export.png)

![src/observability.py · lines 51–78](misc/screenshots/04b-stage-spans.png)

![src/observability.py · lines 116–141](misc/screenshots/04c-provider-usage.png)

`src/providers/openrouter.py`

```python
    def tool_turn(
        self, messages: list[Message], tools: list[Message], final_schema: Message
    ) -> ToolTurn:
        payload: Message = {
            "model": self._model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "provider": {"require_parameters": True, "ignore": ["azure"]},
            "max_completion_tokens": 2048,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "research_findings",
                    "strict": True,
                    "schema": final_schema,
                },
            },
        }
        with model_span(self._model, messages) as span:
            body = self._request(payload)
            record_model_response(span, body)
            return _parse_turn(body)
```

## 5. Completed traces for three mock applications

Three insurance applications below were run through the full four-stage CLI pipeline using the same evidence cutoff date (**November 11, 2026**) and exported from Phoenix. Each trace captures all four agent spans along with every nested model call, tool call, duration, token count, and cost. Also added a fourth run to show an insurance denial.

### B12 · Juniper Oven Bakery — **APPROVE**

*Low-risk, oven-only bakery with verified safety controls and three claim-free years.*


![Phoenix root span for B12, showing the submitted application and the beginning of the review output.](misc/screenshots/05a-b12-bakery-trace.png)

![B12 intake extracting structured claims from the bakery narrative.](misc/screenshots/05a-b12-intake.png)

![B12 enrichment receiving the intake claims and review cutoff.](misc/screenshots/05a-b12-enrichment.png)

![B12 risk scoring receiving the enrichment findings, with the recommendation span visible below it.](misc/screenshots/05a-b12-risk-scoring.png)


- **Intake:** Parsed the bakery's application narrative into typed claims for premises `B12` (no repair date stated).
- **Enrichment:** Retrieved and cross-checked the supporting records (`BI1`, `BA2`, `BO8`, `BI0`, `BP4`, `BS1`, `BT2`, `BH1`, `BQ4`, `BL0`, `BL1`), confirming verified oven controls and continuous claim-free coverage.
- **Risk scoring:** Evaluated the validated records under the R1 rubric and calculated a single score of `[0]`.
- **Recommendation:** Issued **APPROVE** under policy's `within_cap` rule because the evidence was complete and the score of `0` fell well within the maximum approval cap of `6`.

```text
Stage            Elapsed   LLM  Prompt   Output   USD
Intake            3.17 s   1     684     194  $0.00165400
Enrichment       19.89 s   6  13,173   1,134  $0.01303890
Risk scoring      7.49 s   2   4,005     428  $0.00542515
Recommendation    7.99 s   2   6,091     912  $0.02267450
```

### F24 · Copper Basket Takeaway — **REFER (Open Official Order)**

*Takeaway kitchen with a reported equipment failure and an unresolved official fire order.*

![Phoenix root span for F24, showing the submitted application and the beginning of the review output.](misc/screenshots/05b-f24-takeaway-trace.png)

![Intake extracts the reported F2 interlock failure from the F24 application.](misc/screenshots/05b-f24-intake.png)

![Enrichment receives the structured F24 application and calls the evidence tools.](misc/screenshots/05b-f24-enrichment.png)

![Risk scoring receives the November 11 F24 findings, including the open order.](misc/screenshots/05b-f24-risk-scoring.png)

![The evaluator returns ACCEPT for the F24 referral memo.](misc/screenshots/05b-f24-recommendation-evaluation.png)

- **Intake:** Extracted the applicant's claims for premises `F24`, including the reported `F2` interlock failure (no repair date stated).
- **Enrichment:** Gathered records `FI1`, `FI0`, `FW2`, `FD2`, `FO2`, `FR8`, `FT9`, `FS1`, `FL1`, and `FA1`, uncovering that official order `F-318` remained open (`FO2`, `FR8`).
- **Risk scoring:** Scored the validated evidence packet under the R1 rubric, producing a score range of `[4, 14]`.
- **Recommendation:** Issued **REFER** to a human underwriter under policy P1's `identity_or_order` rule. Because official order `F-318` was still open, policy's first-priority referral rule took precedence over the active-failure denial rule.

```text
Stage            Elapsed   LLM  Prompt   Output   USD
Intake            5.03 s   1     688     320  $0.00228800
Enrichment       27.21 s   7  18,204   1,569  $0.01556875
Risk scoring     12.78 s   2   4,050     812  $0.00734140
Recommendation   18.49 s   3  10,217   2,029  $0.04220350
```

### D17 · Maple Diner — **REFER (Missing Proof of Repair)**

*Diner that reported fixing a fire-suppression failure on November 10, but lacked the official pass test by the November 11 cutoff.*


![Phoenix root span for D17, showing the submitted application and the beginning of the review output.](misc/screenshots/05c-d17-diner-trace.png)

![November 11 Maple Diner trace showing intake, enrichment, risk scoring, and recommendation with each stage’s duration.](misc/screenshots/05c-d17-referral-overview.png)

- **Intake:** Captured typed claims for premises `D17`, including the stated repair date of `2026-11-10`.
- **Enrichment:** Collected records `I41`, `DI4`, `W21`, `DP2`, `H14`, `DL7`, and `L08`. While `I41` documented the earlier failure and `W21` documented repair work, the official `F1` field acceptance test (`S22`) had not yet been recorded as of November 11.
- **Risk scoring:** Produced an R1 score range of `[4, 14]` because the suppression system's pass/fail status remained unverified at the cutoff.
- **Recommendation:** Issued **REFER** under policy P1's `material_gap` rule, sending the file back to the broker to provide proof that the `F1` suppression system passed testing.

```text
Stage            Elapsed   LLM  Prompt   Output   USD
Intake            6.45 s   1     685     398  $0.00267500
Enrichment       21.05 s   6  13,166   1,200  $0.01256305
Risk scoring     11.88 s   3   5,856     542  $0.00578335
Recommendation   16.01 s   4  11,811   1,298  $0.03918000
```

### Additional denial case · Maple Diner before repair — **DENY**

To verify the pipeline's denial path as well, Maple Diner was also tested using an earlier **November 4** cutoff—before the reported repair. With only the original records, the first run returned **REFER** because the status of work request `W21` was still unclear. Adding one inspection record (`DI5`) with a witnessed failed retest that day, both cooking appliances still in active use, repair still pending, and no open official order—removed that ambiguity.

This case completed all four stages and returned **DENY** under policy P1's `active_failure` rule, citing `DI4` to identify the cooking appliances and `DI5` to establish their failed condition at the cutoff. 

![Terminal showing the November 4 D17 denial under the active equipment failure rule, citing the witnessed retest in DI5.](misc/screenshots/05d-d17-denial-memo.png)

![Phoenix recommendation span receiving the November 4 D17 evidence, including the failed DI5 retest.](misc/screenshots/05d-d17-recommendation-input.png)


## 6. Cost and latency per case

Each case's total cost is the sum of the provider-reported `llm.cost.total` across every model call in the trace (including optimizer drafts and evaluator review rounds). Every observed model call reported both token counts and provider cost. End-to-end latency is the total elapsed time of the root `underwriting.review` span.

```text
Case     Prompt   Output   Model cost    Case elapsed
B12     23,953    2,668  $0.04279255    38.54 s
F24     33,159    4,730  $0.06740165    63.51 s
D17     31,518    3,438  $0.06020140    55.40 s
```

![Cost and latency from the three saved traces](misc/screenshots/06-cost-latency.png)

Across the three November 11 applications, total model spend was **$0.17040**, averaging **$0.05680** (about 5.7 cents) and **52.48 seconds** per case.

Tracing also pinpoints the primary bottlenecks across the three cases:

- **Latency bottleneck — Enrichment (~43% of total time):** Enrichment took 19.89–27.21 s per case (68.15 s of 157.45 s total) because it runs 6–7 sequential model and MCP tool turns. Parallelizing independent lookups or caching premises records would yield the largest speed gain.
- **Cost bottleneck — Recommendation (~61% of total spend):** Recommendation accounted for $0.10406 of $0.17040 total because the evaluator–optimizer loop sends the full evidence packet across 2–4 model calls. Encoding policy P1's rule precedence in Python would cut per-case spend by more than half.

**Real-time vs. batch suitability:**

- **Customer-facing real-time:** **Not acceptable** as a blocking synchronous flow. Waiting 39–64 seconds (52.48 s average) exceeds acceptable latency for a live applicant-facing request; supporting real-time applicants would require accepting the application onto a queue (returning a case ID immediately) or streaming stage progress asynchronously.
- **Underwriter-facing interactive review:** Acceptable for an internal underwriting workbench where an underwriter submits a file and waits roughly one minute for a complete, citation-backed decision memo.
- **Overnight batch:** **Well suited** and inexpensive. Even running strictly sequentially at the observed average, 100 similar applications would take about **87 minutes** and cost roughly **$5.68** in model calls (or ~$56.80 per 1,000 cases)—fitting comfortably inside an eight-hour overnight window, with straightforward headroom to parallelize across independent cases. (This estimate extrapolates from three test cases and covers model API charges.)

## 7. Simulated failure, retry, and escalation

The pipeline uses a **retry-then-escalate** strategy so temporary provider errors can recover automatically, while persistent failures stop cleanly and flag the case for human review instead of crashing or silently returning an incomplete decision.

In `tests/test_pipeline.py`, an integration test injects a persistent `TimeoutError` (`"provider unavailable"`) into Intake. Using the same controller as the batch CLI, the test verifies four behaviors:
1. Intake retries once (2 total attempts).
2. The pipeline does not crash; it returns a `Review` with `failed_stage="intake"` and `escalation="provider unavailable"`.
3. No recommendation memo is produced (`memo=None`).
4. Zero downstream model calls are made to Enrichment, Risk scoring, or Recommendation.

`tests/test_pipeline.py`

```python
def test_pipeline_retries_intake_timeout_then_stops():
    intake, downstream = Mock(), Mock()
    intake.complete.side_effect = TimeoutError("provider unavailable")
    models = ReviewModels(intake, downstream, downstream, downstream, downstream)

    review = run_review("Application", CUTOFF, models)

    assert (
        intake.complete.call_count,
        review.failed_stage,
        review.escalation,
        review.memo,
        downstream.mock_calls,
    ) == (2, "intake", "provider unavailable", None, [])
```

In `src/retry.py`, transient provider errors (`ModelError`, `TimeoutError`) are retried up to `config.MAX_RETRIES` times with exponential backoff (`RETRY_BACKOFF_SECONDS * 2**attempt`) before letting the failure propagate. Intake wraps its extraction call with `with_retries(extract, (ModelError, TimeoutError, IntakeError))`, and if all attempts fail, the exception propagates to the pipeline controller (shown in Section 3), which catches it and records the failed stage and escalation reason for human review.

`src/retry.py`

```python
def backoff_delay(attempt: int, base: float | None = None) -> float:
    initial = config.RETRY_BACKOFF_SECONDS if base is None else base
    if initial <= 0:
        return 0.0
    return initial * (2**attempt)


def with_retries[T](
    call: Callable[[], T],
    errors: tuple[type[Exception], ...],
    *,
    sleep: Callable[[float], None] = default_sleep,
    backoff: float | None = None,
) -> T:
    for attempt in range(config.MAX_RETRIES):
        try:
            return call()
        except errors:
            wait_before_retry(attempt, sleep=sleep, backoff=backoff)
    return call()
```

To demonstrate this end-to-end, the B12 controller run below injected a timeout on every Intake call, printing each attempt followed by the escalated `Review` and confirmation that zero downstream calls occurred.

![Terminal screenshot of the B12 failure run showing both attempts, escalation, zero downstream calls and the passing controller test.](misc/screenshots/07a-intake-retry-escalation.png)

![Terminal output showing the enrichment transport timeout and recommendation provider timeout tests passing.](misc/screenshots/07b-timeout-tests.png)


## 8. Passing pipeline runs

### Local pipeline and integration tests

![Completed B12 review and local integration test](misc/screenshots/08-local.png)

The screenshot above shows a completed end-to-end B12 review returning an approval memo alongside the local integration test, which exercises all four stages across `B12`, `F24`, and `D17` using scripted model responses.

### GitHub Actions CI

GitHub Actions CI run #48 passed on `feat/agent-improvements` at commit `047ad91` (`feat: enhance retry mechanism with exponential backoff and introduce evidence gateway for improved error handling`) in [devangb3/Underwriting-Agent](https://github.com/devangb3/Underwriting-Agent). The `checks` job finished in 11 seconds and passed every step: locked dependency sync (`uv sync --locked`), Ruff formatting and linting, static type checking (`ty`), and the full `pytest` suite (371 tests).

![Passing steps in the checks job for GitHub Actions run #48.](misc/screenshots/ci-latest.png)

## 9. What we added beyond the assignment

**Interactive intake.** The lab could be completed with three text applications. We also built a browser interview that accepts text, PDFs, and images, asks about missing details, and lets the applicant correct conflicting statements before submitting or downloading the claims. This lets an applicant distinguish “the contractor repaired the fryer” from “the fryer passed its retest.” Enrichment can then look for proof of the specific claim.

**Dated evidence retrieval.** We put mock inspections, service records, and carrier loss runs behind an MCP server. The agent can search a premises’ records and follow a reference to another document, subject to the review date. For Maple Diner, the November 10 job card was available on November 11, but the field certificate became available on November 12. The cutoff lets us reproduce what an underwriter could have known on either day.

**Scoring with incomplete evidence.** The model classifies factors and cites records it opened. Python validates those citations and calculates the R1 totals. Maple Diner’s November 11 packet supported two possible scores, 4 and 14. Carrying both into recommendation shows the underwriter exactly which unresolved fact could change the decision.

**Independent memo review and a fourth run.** A separate evaluator checks the draft against policy P1 and the evidence. A standalone test omits carrier record BL0 from a bakery approval and verifies that the revised memo includes it. We also ran Maple Diner at a November 4 cutoff with a witnessed failed retest (DI5). The original three runs produced one approval and two referrals. The additional run showed what evidence justified a denial while the appliances were still in use.

**Repeatable runs and diagnostic detail.** Docker Compose starts the intake app and evidence service together. Saved case packets and standalone commands let us rerun one agent, while the batch command continues with the next application if a case fails. Configurable limits bound model turns, tool calls, retries, and review rounds. Nested Phoenix spans show which lookup or revision consumed time and tokens, including billed responses that failed validation.

Each review also separates **short-term (working) memory** from **long-term persistence**: every agent creates a fresh per-request message list discarded at stage end (preventing **context bleed** across cases).


### What we would do differently without the assignment constraints

**Make risk scoring a Python function.** The assignment required a separate LLM reasoning step in each of the four agents. Our scorer therefore reopens records and classifies risk factors, even though Python already assigns the rubric points. We would have enrichment interpret each record once and return the supported factor values, citations, and any unresolved alternatives. A pure Python scorer could then reproduce Maple Diner’s November 11 totals of 4 and 14 from the two possible suppression states. The same findings would always produce the same scores, and a rubric change could be tested without a model call.

**Apply recommendation policy in code.** The rubric also required an LLM to reason about the final recommendation. Our policy has an explicit rule order. For Copper Basket, an open official order requires referral even when an equipment failure also supports denial. We would encode that precedence in a decision table that returns the outcome, controlling rule, and evidence IDs. A template could produce the memo for routine cases. An underwriter would handle cases the policy leaves unresolved.

**Retry according to the failure.** The lab asked us to demonstrate retry-then-escalate, which fits the simulated provider timeout. In an operational workflow, we would retry temporary service failures, send invalid input back for correction, and request the missing document when the evidence is incomplete. Rerunning Maple Diner’s November 11 lookup could never produce a certificate first available on November 12. A new review would make sense once that evidence arrived.
