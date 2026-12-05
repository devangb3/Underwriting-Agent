# Multi-Agent Underwriting Pipeline

**Repository:** [https://github.com/devangb3/Underwriting-Agent](https://github.com/devangb3/Underwriting-Agent)

[Underwriting design](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/docs/underwriting-design.md) · [Pipeline architecture](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/docs/architecture.md) · [Architecture comparison](https://github.com/devangb3/Underwriting-Agent/blob/5dd8ce7bc9b52885ce8e3e67a69557a5a24e3d73/docs/architecture-comparison.md)

This project is a four-agent pipeline that reviews restaurant applications for commercial fire insurance. Instead of asking one model to make the entire decision in a single step, it divides the work into four focused stages: capturing what the applicant reports, checking those claims against official records, scoring the fire risk, and writing a final recommendation to approve, deny, or refer the case to a human underwriter.


## 1. State and memory design

**Design choice: Explicit message passing**

Each agent receives only the typed input it needs for its stage and returns a structured output to the pipeline controller, which passes that result to the next stage. Keeping state out of a shared mutable store avoids hidden side effects, makes every handoff visible in traces, and lets each agent be unit-tested on its own with a fixed input.

- **Intake**
  - *Reads:* The raw application narrative. [Intake implementation](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/agents/intake/agent.py).
  - *Produces:* Structured applicant claims (`Application`), including the restaurant name, property details, reported incidents, and any stated repair dates.
- **Enrichment**
  - *Reads:* The structured `Application` claims and an evidence cutoff date (`as_of`), plus records retrieved from the evidence service. [Enrichment implementation](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/agents/enrichment/research.py).
  - *Produces:* A verified evidence report (`Report`) listing supporting record IDs, conflicts between claims and records, and any unresolved facts.
- **Risk scoring**
  - *Reads:* The validated evidence packet (`Case`) and the [R1 fire-risk scoring rubric](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/agents/risk_scoring/rubric.py).
  - *Produces:* A risk `Assessment` containing the calculated score (or score range when evidence is incomplete), factor-by-factor reasoning, and the evidence IDs behind each factor.
- **Recommendation**
  - *Reads:* The validated `Case`, the risk `Assessment`, and the [P1 underwriting decision policy](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/agents/recommendation/prompts/policies/P1.txt).
  - *Produces:* A final underwriting memo recommending `APPROVE`, `DENY`, or `REFER` with supporting citations—or an escalation reason if a stage fails.

![Original design note showing the four agent responsibilities and the rationale for explicit message passing.](misc/screenshots/01-state-and-memory-design.png)


## 2. Standalone agent tests

Each agent was implemented and unit-tested as a standalone function before connecting the pipeline. The tests use stubbed or scripted models so each stage's logic can be verified deterministically without live API calls.

The lab's `intake_agent`, `enrichment_agent`, and `risk_scoring_agent` functions are implemented as `extract_application`, `research`, and `score_risk`. The final stage is `recommendation_agent`.

### Intake

In [`tests/test_intake.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_intake.py), `_StubModel` returns a fixed JSON response for two application inputs: one that mentions a repair date and one that does not. The test confirms that Intake accurately parses optional repair dates and trims extra whitespace from the restaurant name.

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
    ids=["dated-repair", "no-repair-date"],
)
def test_extract_application_preserves_reported_claims(
    narrative: str, response: str, repair: date | None
) -> None:
    model = _StubModel(repeat(response))

    application, _ = extract_application(narrative, model)

    assert application == Application("Maple Diner", repair)
```

### Enrichment

The standalone enrichment unit test injects a fake evidence gateway and a scripted model. It checks that `research` validates the report and cites inspection `I41` for Maple Diner (`D17`). [Enrichment unit test](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_enrichment.py#L624-L630)

```python
def test_research_with_injected_gateway_returns_validated_report() -> None:
    gateway = _FakeEvidenceGateway(_fake_gateway_responses())
    model = _ScriptedToolModel(_fake_research_turns())

    report = research(DINER, EARLY, model, evidence=gateway)

    assert report.summary.evidence_ids == ["I41"]
```

The companion MCP integration test runs the same case at two evidence cutoff dates. It verifies that Enrichment follows document references and cites the field acceptance test (`S22`) only once that record is available. [Enrichment integration test](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_enrichment.py#L97-L113)

```python
@pytest.mark.integration
@pytest.mark.usefixtures("services")
@pytest.mark.parametrize(
    ("day", "expected"),
    [(EARLY, ["W21", "I41"]), (date(2026, 11, 12), ["W21", "I41", "S22"])],
    ids=["before-publication", "after-publication"],
)
def test_model_follows_a_returned_reference(day: date, expected: list[str]) -> None:
    model = FixtureModel()

    report = research(DINER, day, model)

    assert report.summary.evidence_ids == expected
```

### Risk scoring

In [`tests/test_risk_scoring.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_risk_scoring.py), two parameterized tests load saved case packets for three restaurants (`B12`, `F24`, and `D17`) and use a scripted model to request records and classify each fire-risk factor. `test_score_risk_with_saved_packet_cites_loss_evidence` verifies the loss-history citations, and `test_score_risk_with_saved_packet_computes_possible_totals` (below) checks the exact R1 point totals: `[0]` for B12 (low risk), `[14]` for F24 (high risk), and `[4, 14]` for D17. D17 produces two possible totals because the available records do not yet confirm whether its fire-suppression repair passed inspection. (The scripted F24 fixture classifies suppression as `failed` only; in the live F24 run in Section 5 the model could not rule out work after the closed vendor visit, kept both `current` and `failed` suppression scenarios, and so scored `[4, 14]`.)

```python
def _score_risk_with_saved_packet(
    site,
    exposure,
    cooking,
    suppression,
    exhaust,
    loss_ids,
    controls,
    loss_reason,
):
    case = _packet(site)
    model = _scoring_model(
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

    return assessment


SCORING_CASE_DATA = [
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
]
SCORING_CASE_IDS = ["bakery", "takeaway", "diner"]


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
    SCORING_CASE_DATA,
    ids=SCORING_CASE_IDS,
)
def test_score_risk_with_saved_packet_computes_possible_totals(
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
    assessment = _score_risk_with_saved_packet(
        site,
        exposure,
        cooking,
        suppression,
        exhaust,
        loss_ids,
        controls,
        loss_reason,
    )

    assert assessment.possible_totals == expected
```

### Recommendation

Recommendation uses an evaluator/optimizer loop: an **optimizer** drafts the underwriting memo, and an **evaluator** checks whether the draft follows policy rules and cites the right evidence. In [`tests/test_recommendation.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_recommendation.py), using the zero-risk B12 bakery fixture, the first test confirms that a complete, well-supported first draft is accepted immediately. The next two tests share one scenario in which the first draft omits a required citation (`BL0`). With one assertion each, they confirm that the optimizer's revised memo (written from the evaluator's feedback) is released, and that the revision goes back for a second, independent review.

[`tests/test_recommendation.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_recommendation.py)

```python
def test_recommendation_supported_first_draft_releases_memo(bakery):
    optimizer = _TextModel(lambda _: _completion("optimizer", APPROVE))
    evaluator = _TextModel(lambda _: ACCEPT)

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert result.memo == APPROVE


def _recommendation_after_critique(bakery):
    initial = "APPROVE. BL1 confirms three claim-free years."

    def propose(text: str) -> Completion:
        request = json.loads(text)
        corrected = request.get("draft") == initial and "BL0" in request.get(
            "feedback", ""
        )
        return _completion("optimizer", APPROVE if corrected else initial)

    optimizer = _TextModel(propose)
    replies = iter((REVISE, ACCEPT))
    evaluator = _TextModel(lambda _: next(replies))

    result = recommendation_agent(*bakery, optimizer, evaluator)

    return result, evaluator


def test_recommendation_after_critique_releases_revised_memo(
    bakery,
):
    result, _ = _recommendation_after_critique(bakery)

    assert result.memo == APPROVE


def test_recommendation_after_critique_requests_second_review(
    bakery,
):
    _, evaluator = _recommendation_after_critique(bakery)

    assert evaluator.calls == 2
```

### Local test results

![Terminal output showing the two intake cases and the two enrichment cases passing in pytest.](misc/screenshots/02a-intake-enrichment-tests.png)

![Terminal output showing 12 standalone unit test cases passing across all four agents.](misc/screenshots/02b-four-agent-tests.png)

## 3. Full pipeline and message passing

[![Underwriting pipeline architecture showing agent handoffs, evidence retrieval, and escalation.](docs/architecture.svg)](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/docs/architecture.svg)

The pipeline controller ([`src/controllers/pipeline.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/controllers/pipeline.py)) connects all four stages in sequence through explicit message passing:

1. **Intake** turns the raw application text into a typed `Application` object.
2. **Enrichment** receives that `Application` along with an explicit evidence cutoff date (`as_of`) and returns an evidence `Report`.
3. **Risk scoring** validates the `Report` into a scoring `Case` and produces a scored `Assessment`.
4. **Recommendation** receives both the validated `Case` and the `Assessment` to produce the final underwriting memo.

Both the batch CLI and web submissions run through this same controller.

[![src/controllers/pipeline.py · lines 24–63](misc/screenshots/03a-pipeline-handoffs.png)](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/controllers/pipeline.py#L24-L63)

[![src/controllers/pipeline.py · lines 64–93](misc/screenshots/03b-pipeline-result.png)](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/controllers/pipeline.py#L64-L93)

Every completed run returns a `Review` object ([`src/models/review.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/models/review.py)) that holds either the finished recommendation memo or, if a stage fails after retrying, the failed stage and escalation reason for human review.

[`src/models/review.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/models/review.py)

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

The [batch CLI](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/views/review.py) accepts one or more application files, prints one JSON `Review` per application, and continues processing the remaining files if an individual case fails.

```sh
uv run --locked --env-file .env python -m src.views.review --as-of 2026-11-11 \
  examples/uploads/B12-oven-bakery.txt examples/uploads/F24-takeaway.txt \
  examples/uploads/D17-diner.txt
```

## 4. Tracing implementation

Every review is traced with OpenTelemetry and exported to Phoenix over OTLP/HTTP. The [tracing implementation](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/observability.py) records these spans:

- **Root span (`underwriting.review`):** Wraps the entire case review, attaches the `case_id`, and records total end-to-end latency.
- **Stage spans:** An agent decorator wraps each of the four stages to capture its name, selected domain inputs, output, and elapsed duration.
- **Model and tool spans:** Child spans record individual model requests and evidence tool calls. The model spans also record prompt tokens, completion tokens, and provider-reported cost.

Inside the OpenRouter provider ([`src/providers/openrouter.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/providers/openrouter.py)), every structured and tool-calling request goes through `_call_with_fallback`. Token usage and cost are recorded on the span by `record_model_response` as soon as the HTTP response arrives, before `parse(body)` validates it. That way a response rejected by validation still counts toward observed cost. If the primary model fails, the fallback model's call gets its own LLM span with its own usage.

[![src/observability.py · lines 22–49](misc/screenshots/04a-tracing-export.png)](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/observability.py#L22-L49)

[![src/observability.py · lines 52–78](misc/screenshots/04b-stage-spans.png)](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/observability.py#L52-L78)

[![src/observability.py · lines 118–141](misc/screenshots/04c-provider-usage.png)](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/observability.py#L118-L141)

[`src/providers/openrouter.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/providers/openrouter.py)

```python
    def _call_with_fallback[T](
        self,
        messages: list[Message],
        payload: dict[str, object],
        parse: Callable[[object], T],
    ) -> T:
        responded_model: str | None = None
        try:
            with model_span(self._model, messages) as span:
                body = self._request(payload)
                if isinstance(body, dict):
                    model = body.get("model")
                    if isinstance(model, str):
                        responded_model = model
                record_model_response(span, body)
                return parse(body)
        except OpenRouterError:
            if self._fallback_model is None or responded_model == self._fallback_model:
                raise
            fallback_payload = {
                key: value for key, value in payload.items() if key != "models"
            }
            fallback_payload["model"] = self._fallback_model
            with model_span(self._fallback_model, messages) as span:
                body = self._request(fallback_payload)
                record_model_response(span, body)
                return parse(body)
```

## 5. Completed traces for three mock applications

Three insurance applications below were run through the full four-stage CLI pipeline using the same evidence cutoff date (**November 11, 2026**) and exported from Phoenix. Each trace captures all four agent spans along with every nested model call, tool call, duration, token count, and cost. Also added a fourth run to show an insurance denial.

The PDF includes the complete Phoenix span exports as embedded attachments. Open the attachments panel in a PDF reader to find `b12.json`, `f24.json`, and `d17.json`. These files contain the full inputs and outputs shown in the screenshots.

### B12 · Juniper Oven Bakery — **APPROVE**

*Low-risk, oven-only bakery with verified safety controls and three claim-free years.* [B12 sample application](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/examples/uploads/B12-oven-bakery.txt).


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

*Takeaway kitchen with a reported equipment failure and an unresolved official fire order.* [F24 sample application](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/examples/uploads/F24-takeaway.txt).

![Phoenix root span for F24, showing the submitted application and the beginning of the review output.](misc/screenshots/05b-f24-takeaway-trace.png)

![Intake extracts the reported F2 interlock failure from the F24 application.](misc/screenshots/05b-f24-intake.png)

![Enrichment receives the structured F24 application and calls the evidence tools.](misc/screenshots/05b-f24-enrichment.png)

![Risk scoring receives the November 11 F24 findings, including the open order.](misc/screenshots/05b-f24-risk-scoring.png)

![The evaluator returns ACCEPT for the F24 referral memo.](misc/screenshots/05b-f24-recommendation-evaluation.png)

- **Intake:** Extracted the applicant's claims for premises `F24`, including the reported `F2` interlock failure (no repair date stated).
- **Enrichment:** Gathered records `FI1`, `FI0`, `FW2`, `FD2`, `FO2`, `FR8`, `FT9`, `FS1`, `FL1`, and `FA1`, uncovering that official order `F-318` remained open (`FO2`, `FR8`).
- **Risk scoring:** Scored the validated evidence packet under the R1 rubric, producing a score range of `[4, 14]`.
- **Recommendation:** The optimizer's first model response was truncated. The retry produced a memo that the evaluator accepted. The memo issued **REFER** under policy P1's `identity_or_order` rule because open order `F-318` took precedence over the active-failure denial rule.

```text
Stage            Elapsed   LLM  Prompt   Output   USD
Intake            5.03 s   1     688     320  $0.00228800
Enrichment       27.21 s   7  18,204   1,569  $0.01556875
Risk scoring     12.78 s   2   4,050     812  $0.00734140
Recommendation   18.49 s   3  10,217   2,029  $0.04220350
```

### D17 · Maple Diner — **REFER (Missing Proof of Repair)**

*Diner that reported fixing a fire-suppression failure on November 10, but lacked the official pass test by the November 11 cutoff.* [D17 sample application](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/examples/uploads/D17-diner.txt).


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

The Phoenix screenshots display the UI's cost estimates. The calculations below use the exact provider charges recorded in the exported spans.

```text
Case     Prompt   Output   Model cost    Case elapsed
B12     23,953    2,668  $0.04279255    38.54 s
F24     33,159    4,730  $0.06740165    63.51 s
D17     31,518    3,438  $0.06020140    55.40 s
```

![Cost and latency from the three saved traces](misc/screenshots/06-cost-latency.png)

Across the three November 11 applications, total model spend was **$0.17040**, averaging **$0.05680** (about 5.7 cents) and **52.48 seconds** per case.

Tracing also pinpoints the primary bottlenecks across the three cases:

- **Latency bottleneck — Enrichment (~43% of total time):** Enrichment took 19.89–27.21 s per case (about 68.2 s of 157.44 s total) and made 6–7 sequential model calls interleaved with MCP tool calls. Parallelizing independent lookups or caching premises records would target the slowest stage.
- **Cost bottleneck — Recommendation (~61% of total spend):** Recommendation accounted for $0.10406 of $0.17040 total because the evaluator–optimizer loop sends the full evidence packet across 2–4 model calls. Across these three cases, replacing every Recommendation model call with Python policy logic and templated memos would have avoided $0.10406, or 61.07% of model spend, assuming the other stages ran unchanged. If drafting or evaluation still uses a model, the savings depend on the cost of those remaining calls.

**Real-time vs. batch suitability:**

- **Customer-facing real-time:** **Not acceptable** as a blocking synchronous flow. Waiting 39–64 seconds (52.48 s average) exceeds acceptable latency for a live applicant-facing request; supporting real-time applicants would require accepting the application onto a queue (returning a case ID immediately) or streaming stage progress asynchronously.
- **Underwriter-facing interactive review:** Acceptable for an internal underwriting workbench where an underwriter submits a file and waits roughly one minute for a complete, citation-backed decision memo.
- **Overnight batch:** **Well suited** and inexpensive. Even running strictly sequentially at the observed average, 100 similar applications would take about **87 minutes** and cost roughly **$5.68** in model calls (or ~$56.80 per 1,000 cases)—fitting comfortably inside an eight-hour overnight window, with straightforward headroom to parallelize across independent cases. (This estimate extrapolates from three test cases and covers model API charges.)

## 7. Simulated failure, retry, and escalation

The pipeline uses a **retry-then-escalate** strategy so temporary provider errors can recover automatically, while persistent failures stop cleanly and flag the case for human review instead of crashing or silently returning an incomplete decision.

In [`tests/test_pipeline.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_pipeline.py), a shared Arrange/Act helper injects a persistent `TimeoutError` (`"provider unavailable"`) into Intake and runs it through the same controller as the batch CLI. Five one-assertion tests then verify each behavior:
1. Intake retries once (2 total attempts).
2. The pipeline does not crash; it returns a `Review` with `failed_stage="intake"` and `escalation="provider unavailable"`.
3. No recommendation memo is produced (`memo=None`).
4. Zero downstream model calls are made to Enrichment, Risk scoring, or Recommendation.

(Behavior 2 is covered by two tests: one for `failed_stage` and one for `escalation`.)

[`tests/test_pipeline.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_pipeline.py)

```python
def _pipeline_on_intake_timeout():
    intake, downstream = Mock(), Mock()
    intake.complete.side_effect = TimeoutError("provider unavailable")
    models = ReviewModels(intake, downstream, downstream, downstream, downstream)

    review = run_review("Application", CUTOFF, models)

    return intake, review, downstream


def test_pipeline_on_intake_timeout_retries_once():
    intake, _, _ = _pipeline_on_intake_timeout()

    assert intake.complete.call_count == 2


def test_pipeline_on_intake_timeout_fails_at_intake():
    _, review, _ = _pipeline_on_intake_timeout()

    assert review.failed_stage == "intake"


def test_pipeline_on_intake_timeout_reports_provider_error():
    _, review, _ = _pipeline_on_intake_timeout()

    assert review.escalation == "provider unavailable"


def test_pipeline_on_intake_timeout_withholds_memo():
    _, review, _ = _pipeline_on_intake_timeout()

    assert review.memo is None


def test_pipeline_on_intake_timeout_skips_downstream():
    _, _, downstream = _pipeline_on_intake_timeout()

    assert downstream.mock_calls == []
```

In [`src/retry.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/retry.py), transient provider errors (`ModelError`, `TimeoutError`) are retried up to `config.MAX_RETRIES` times with exponential backoff (`RETRY_BACKOFF_SECONDS * 2**attempt`) before letting the failure propagate. Intake wraps its extraction call with `with_retries(extract, (ModelError, TimeoutError, IntakeError))`, and if all attempts fail, the exception propagates to the pipeline controller (shown in Section 3), which catches it and records the failed stage and escalation reason for human review.

[`src/retry.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/src/retry.py)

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

![Terminal screenshot of the B12 failure run showing both attempts, escalation and zero downstream calls, followed by the five passing intake-timeout controller tests.](misc/screenshots/07a-intake-retry-escalation.png)

The same retry-then-escalate behavior is tested in the other stages. The evidence transport retries and then raises (`EvidenceClientError`), risk scoring raises `ScoringError` after one retry, and recommendation withholds the memo and reports the escalation after retrying the optimizer.

![Terminal output showing the enrichment transport, risk scoring and recommendation provider timeout tests passing.](misc/screenshots/07b-timeout-tests.png)


## 8. Passing pipeline runs

### Local test suite

![Full local pytest run: 375 tests passed.](misc/screenshots/08-local.png)

The full local suite passes (375 tests). It includes the pipeline integration tests in [`tests/test_pipeline.py`](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/tests/test_pipeline.py), which run all four stages through the controller with scripted model responses. The live end-to-end runs (B12 approval, F24 and D17 referrals, and the D17 denial) are shown in Section 5.

### GitHub Actions CI

[GitHub Actions CI run #48](https://github.com/devangb3/Underwriting-Agent/actions/runs/47462315136) ([pull request #9](https://github.com/devangb3/Underwriting-Agent/pull/9)) passed on `feat/agent-improvements` at commit `047ad91` in [devangb3/Underwriting-Agent](https://github.com/devangb3/Underwriting-Agent). The `checks` job finished in 11 seconds and passed every step: locked dependency sync (`uv sync --locked`), Ruff formatting and linting, static type checking (`ty`), and the full `pytest` suite (371 tests at that commit). After PR #9 merged, [CI run #51](https://github.com/devangb3/Underwriting-Agent/actions/runs/47464545426) passed on `main` at the [code commit `7ca951a`](https://github.com/devangb3/Underwriting-Agent/commit/7ca951a932f4a19027d7848f42a75cca45eb8f4f), with all 375 tests passing. See the [CI workflow](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/.github/workflows/ci.yml).

[![Passing steps in the checks job for GitHub Actions run #48.](misc/screenshots/ci-latest.png)](https://github.com/devangb3/Underwriting-Agent/actions/runs/47462315136)

## 9. What we added beyond the assignment

**[Interactive intake](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/docs/intake-interview.md).** The lab could be completed with three text applications. We also built a browser interview that accepts text, PDFs, and images, asks about missing details, and lets the applicant correct conflicting statements before submitting or downloading the claims. This lets an applicant distinguish “the contractor repaired the fryer” from “the fryer passed its retest.” Enrichment can then look for proof of the specific claim.

**Dated evidence retrieval.** We put mock inspections, service records, and carrier loss runs behind an [MCP server](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/mock_apis/server.py). The agent can search a premises’ records and follow a reference to another document, subject to the review date. For Maple Diner, the November 10 job card was available on November 11, but the field certificate became available on November 12. The cutoff lets us reproduce what an underwriter could have known on either day.

**Scoring with incomplete evidence.** The model classifies factors and cites records it opened. Python validates those citations and calculates the R1 totals. Maple Diner’s November 11 packet supported two possible scores, 4 and 14. Carrying both into recommendation shows the underwriter exactly which unresolved fact could change the decision.

**Independent memo review and a fourth run.** A separate evaluator checks the draft against policy P1 and the evidence. A standalone test omits carrier record BL0 from a bakery approval and verifies that the revised memo includes it. We also ran Maple Diner at a November 4 cutoff with a witnessed failed retest (DI5). The original three runs produced one approval and two referrals. The additional run showed what evidence justified a denial while the appliances were still in use.

**Repeatable runs and diagnostic detail.** [Docker Compose](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/compose.yaml) starts the intake app and evidence service together. [Saved case packets](https://github.com/devangb3/Underwriting-Agent/tree/7ca951a932f4a19027d7848f42a75cca45eb8f4f/examples/risk_scoring) and [standalone commands](https://github.com/devangb3/Underwriting-Agent/blob/7ca951a932f4a19027d7848f42a75cca45eb8f4f/README.md) let us rerun one agent, while the batch command continues with the next application if a case fails. Configurable limits bound model turns, tool calls, retries, and review rounds. Nested Phoenix spans show which lookup or revision consumed time and tokens, including billed responses that failed validation.

Each review also separates **short-term (working) memory** from **long-term persistence**: every agent creates a fresh per-request message list discarded at stage end (preventing **context bleed** across cases).


### What we would do differently without the assignment constraints

**Make risk scoring a Python function.** The assignment required a separate LLM reasoning step in each of the four agents. Our scorer therefore reopens records and classifies risk factors, even though Python already assigns the rubric points. We would have enrichment interpret each record once and return the supported factor values, citations, and any unresolved alternatives. A pure Python scorer could then reproduce Maple Diner’s November 11 totals of 4 and 14 from the two possible suppression states. The same findings would always produce the same scores, and a rubric change could be tested without a model call.

**Apply recommendation policy in code.** The rubric also required an LLM to reason about the final recommendation. Our policy has an explicit rule order. For Copper Basket, an open official order requires referral even when an equipment failure also supports denial. We would encode that precedence in a decision table that returns the outcome, controlling rule, and evidence IDs. A template could produce the memo for routine cases. An underwriter would handle cases the policy leaves unresolved.

**Retry according to the failure.** The lab asked us to demonstrate retry-then-escalate, which fits the simulated provider timeout. In an operational workflow, we would retry temporary service failures, send invalid input back for correction, and request the missing document when the evidence is incomplete. Rerunning Maple Diner’s November 11 lookup could never produce a certificate first available on November 12. A new review would make sense once that evidence arrived.

### Four-agent and single-agent benchmark

We ran 27 live model experiments, including six underwriting cases across three configurations and additional policy-change and guardrail checks. Both single-agent baselines received the same domain rules, MCP evidence tools, R1 rubric and P1 policy. One used `openai/gpt-6.1-terra` and the other used `anthropic/claude-sonnet-5.5`. The four-agent pipeline used Terra for the first three stages, Sonnet for drafting and `openai/gpt-6.2-sol` for independent review. See the [full benchmark report](https://github.com/devangb3/Underwriting-Agent/blob/5dd8ce7bc9b52885ce8e3e67a69557a5a24e3d73/docs/architecture-comparison.md) for methodology and per-case results.

[![Live benchmark comparison across the four-agent pipeline and both single-agent baselines.](docs/architecture-comparison.svg)](https://github.com/devangb3/Underwriting-Agent/blob/5dd8ce7bc9b52885ce8e3e67a69557a5a24e3d73/docs/architecture-comparison.svg)

| Metric (6-Case Live Benchmark) | Four-Agent Pipeline (`terra` + `sonnet-5.5` + `gpt-6.2-sol`) | Single Agent (`gpt-6.1-terra`) | Single Agent (`claude-sonnet-5.5`) |
| --- | --- | --- | --- |
| **Decision, Rule & Expected R1 Score or Range** | **6 / 6 (100%)** *(Python-scored)* | **6 / 6 (100%)** *(LLM-scored)* | **6 / 6 (100%)** *(LLM-scored)* |
| **Complete 4-Factor Underwriter Memo** | **6 / 6 (100%)** *(289 words avg)* | **2 / 6 (33.3%)** *(56 words avg)* | **6 / 6 (100%)** *(155 words avg)* |
| **Average Model Cost per Case** | **`$0.0577`** (`$57.65` / 1k) | `$0.0128` (`$12.76` / 1k) | `$0.1070` (`$106.98` / 1k) |
| **Average End-to-End Latency** | `48.24 s` | `22.51 s` | `25.15 s` |
| **Avg LLM Calls / MCP Tool Calls** | `13.2` LLM / `18.2` MCP | `6.5` LLM / `17.7` MCP | `6.0` LLM / `11.0` MCP |
| **Policy Change (`P1` → `P2`) Re-Run** | **`15.7 s` · `0` MCP calls (score locked)** | `23.1 s` · `18` MCP calls (full rerun) | `22.7 s` · `12` MCP calls (`$0.124` rerun) |
| **Tenant / Cutoff / Citation Guardrails** | **Enforced in Python code** | System-prompt instructions only | System-prompt instructions only |

The four-agent pipeline produced complete memos on all six cases and cost 46% less than the Sonnet baseline. Both single-agent baselines responded faster. This comparison measures the tested configurations on six cases, combining differences in model choice, orchestration and validation. A single-agent implementation can also enforce deterministic checks and reuse saved findings.

- **Model routing concentrated spend on memo review.** Intake, Enrichment and Risk Scoring averaged $0.0228 per case using Terra. The Terra-only baseline omitted exhaust and loss-history citations in four cases, including the adjuster's finding that dishwasher steam caused Copper Basket's reopened smoke claim.
- **Code-enforced evidence checks.** Intake converts applicant prose into typed claims. The pipeline verifies premises identity, fixes the evidence cutoff for the review, checks citations against records opened by tools and calculates rubric totals in Python. The address-mismatch experiment stopped in 5.19 seconds with zero private records opened.
- **Independent cross-model quality control.** In **3 of 6 benchmark cases (50%)**, the `gpt-6.2-sol` evaluator caught framing or completeness issues in `claude-sonnet-5.5`'s first draft (for example, correcting a referral that asked the broker for a *"passing"* certificate so it instead requested the documented test result and mapped pass, fail, and untested outcomes) before a human underwriter ever saw the file.
- **Zero-lookup policy agility and stage-level recovery.** When we tightened carrier policy from `P1` (approval cap `<= 6`) to `P2` (cap `<= 2`) on Maple Diner's November 12 file, re-running `Recommendation` alone flipped `APPROVE` to `REFER (above_cap)` in `15.74 s` with **zero MCP calls** and provable score invariance (`[4]`), whereas single agents had to re-run all `12–18` external MCP lookups from scratch. After a Stage 4 provider failure, the controller returns the premises ID and assessment with the escalation. A recommendation-only rerun also needs the saved case packet. The typed application handoff lets the web interview reuse the downstream stages.


#### Benchmark cases and scoring

Memo completeness required evidence for cooking exposure, suppression, exhaust and three-year loss history. All configurations matched the expected decision and controlling rule in each case. For F24, the score check accepted any supported range containing 14.

| Test case | Expected decision and R1 result | Memo factors omitted by the Terra baseline |
| --- | --- | --- |
| B12 bakery with verified controls | Approve, `[0]` | None |
| F24 with an open official order | Refer, score or range includes `14` | Exhaust and loss history |
| D17 with an unverified repair | Refer, `[4, 14]` | Exhaust and loss history |
| D17 with the next day's field certificate | Approve, `[4]` | None |
| D17 with a witnessed failure during active use | Deny, `[14]` | Exhaust and loss history |
| D17 with a claim citing the wrong appliance's test | Refer, `[4, 14]` | Exhaust and loss history |
