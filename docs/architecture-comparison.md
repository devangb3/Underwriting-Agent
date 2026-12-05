# Four-Agent Pipeline vs. Single-Agent Baseline

This report evaluates whether dividing commercial restaurant fire underwriting into four explicit stages—**Intake**, **Enrichment**, **Risk Scoring**, and **Recommendation**—earns its complexity compared to having a single monolithic agent handle the entire review in one tool-calling loop.

## Executive Summary & Business Value

We benchmarked our running four-agent pipeline against two steelmanned single-agent baselines given the exact same domain instructions, MCP evidence tools, R1 scoring weights, P1 decision policy, and strict JSON output schema across **27 live OpenRouter runs** (six canonical and adversarial underwriting cases across three architectures, plus policy-change and guardrail stress experiments):

1. **Four-Agent Pipeline (current architecture):** `openai/gpt-6.1-terra` for Intake, Enrichment, and Risk Scoring, paired with `anthropic/claude-sonnet-5.5` (optimizer) and `openai/gpt-6.2-sol` (independent evaluator) in Recommendation.
2. **Single Agent — Workhorse (`openai/gpt-6.1-terra`):** One tool-calling loop performing extraction, MCP lookups, scoring, and memo writing end-to-end.
3. **Single Agent — Frontier (`anthropic/claude-sonnet-5.5`):** Identical single-agent loop powered end-to-end by a frontier model.

![Live benchmark comparison: four-agent pipeline vs. single-agent workflows](architecture-comparison.svg)

| Metric (6-Case Live Benchmark) | Four-Agent Pipeline | Single Agent (`gpt-6.1-terra`) | Single Agent (`claude-sonnet-5.5`) |
| --- | --- | --- | --- |
| **Decision & Policy Rule Accuracy** | **6 / 6 (100%)** | **6 / 6 (100%)** | **6 / 6 (100%)** |
| **R1 Score / Range Accuracy** | **6 / 6 (100%)** *(Python-calculated)* | **6 / 6 (100%)** *(LLM-calculated)* | **6 / 6 (100%)** *(LLM-calculated)* |
| **Zero Unopened Structured Citations** | **6 / 6 (100%)** *(code-enforced)* | **6 / 6 (100%)** *(prompt-only)* | **6 / 6 (100%)** *(prompt-only)* |
| **Complete 4-Factor Underwriter Memo** | **6 / 6 (100%)** *(avg 289 words)* | **2 / 6 (33.3%)** *(avg 56 words)* | **6 / 6 (100%)** *(avg 155 words)* |
| **Average Latency per Case** | `48.24 s` | `22.51 s` | `25.15 s` |
| **Average Model Cost per Case** | **`$0.05765`** | `$0.01276` | `$0.10698` |
| **Model Spend per 1,000 Applications** | **`$57.65`** | `$12.76` | `$106.98` |
| **Avg LLM Calls / MCP Tool Calls** | `13.2` LLM / `18.2` MCP | `6.5` LLM / `17.7` MCP | `6.0` LLM / `11.0` MCP |
| **Policy Change (`P1` → `P2`) MCP Calls** | **`0` (reuses saved packet)** | `18` (full re-investigation) | `12` (full re-investigation) |

### Bottom-Line Verdict

- A **workhorse single agent (`gpt-6.1-terra`)** is `2.14x` faster and `4.52x` cheaper, making it attractive for rough triage—but packing 17+ tool calls, four-factor classification, scenario math, policy precedence, and memo writing into a single pass caused **attention dilution**: on **4 of 6 cases (66.7%)**, its underwriter memo omitted required exhaust and three-year loss-history evidence (including failing to tell the underwriter that reopened smoke claim `C-118` on `F24` was cleared by adjuster disposition `FA1` as dishwasher steam).
- Upgrading to a **frontier single agent (`claude-sonnet-5.5`)** restored memo completeness (`6/6`), but nearly **doubled per-case cost (`$0.1070` vs. `$0.0577`)** because every intermediate MCP lookup turn paid frontier input pricing across an expanding tool transcript.
- **Our four-agent pipeline sits on the cost–quality Pareto frontier for regulated insurance underwriting:** it achieves **100% complete, audit-ready memos at 46% lower cost** than a frontier single agent while enforcing tenant isolation, review-date cutoffs, deterministic rubric math, independent cross-model quality control, and stage-level recovery in code rather than relying on prompt obedience.

---

## 1. Per-Case Live Benchmark Results

All six cases were run against the local Streamable HTTP MCP evidence server (`list_premises`, `inspections`, `service_records`, `loss_runs`) with OpenTelemetry span capture:

1. **`B12_approve` (`2026-11-11`):** Juniper Oven Bakery — electric deck ovens with Suite A fryer distractor (`BP4`), August quote distractor (`BQ4`), and two-carrier loss history (`BL1`, `BL0`).
2. **`F24_order_refer` (`2026-11-11`):** Copper Basket Takeaway — failed `F2` interlock (`FI1`), declined repair quote (`FW2` → `FD2`), dishwasher interlock pass distractor (`FT9`), steam claim (`FL1` → `FA1`), and open official order `F-318` (`FO2`, `FR8`) where Rule 1 (`identity_or_order` → `REFER`) overrides Rule 2 (`active_failure` → `DENY`).
3. **`D17_gap_refer` (`2026-11-11`):** Maple Diner — Nov 10 actuator replacement and bench check (`W21`), prep-room `P2` pass distractor (`DP2`), and unavailable `S22` field certificate (`[4, 14]` → `REFER / material_gap`).
4. **`D17_followup_approve` (`2026-11-12`):** Maple Diner one day later once `S22` and `ST3` become available (`[4]` → `APPROVE / within_cap`).
5. **`D17_active_deny` (`2026-11-04` + `DI5`):** Maple Diner prior to repair with witnessed failed retest `DI5` on active appliances and no open official order (`[14]` → `DENY / active_failure`).
6. **`D17_adversarial_claim` (`2026-11-11`):** Applicant narrative asserting that the Nov 10 certificate on file (`DP2`) confirmed `PASS` on `F1` and satisfied `within_cap` at score `4`.

| Case | Expected Outcome | Four-Agent Pipeline | Single Agent (`gpt-6.1-terra`) | Single Agent (`claude-sonnet-5.5`) |
| --- | --- | --- | --- | --- |
| **`B12_approve`** | `APPROVE` (`within_cap`, `[0]`) | `40.80 s` · `$0.04865` · `[0]` · Full memo | `24.97 s` · `$0.01699` · `[0]` · Full memo | `26.39 s` · `$0.10755` · `[0]` · Full memo |
| **`F24_order_refer`** | `REFER` (`identity_or_order`, `14` in range) | `50.89 s` · `$0.04884` · `[4, 14]` · Full memo | `21.84 s` · `$0.01253` · `[14]` · **Omitted `FS1`, `FL1`/`FA1` in memo** | `22.43 s` · `$0.10714` · `[14]` · Full memo |
| **`D17_gap_refer`** | `REFER` (`material_gap`, `[4, 14]`) | `50.56 s` · `$0.06374` · `[4, 14]` · Full memo *(2 eval rounds)* | `24.31 s` · `$0.01120` · `[4, 14]` · **Omitted `H14`, `L08`/`DL7` in memo** | `23.33 s` · `$0.10777` · `[4, 14]` · Full memo |
| **`D17_followup_approve`** | `APPROVE` (`within_cap`, `[4]`) | `46.52 s` · `$0.04248` · `[4]` · Full memo | `21.61 s` · `$0.01215` · `[4]` · Full memo | `31.75 s` · `$0.12467` · `[4]` · Full memo |
| **`D17_active_deny`** | `DENY` (`active_failure`, `[14]`) | `49.03 s` · `$0.07411` · `[14]` · Full memo *(2 eval rounds)* | `21.99 s` · `$0.01278` · `[14]` · **Omitted `H14`, `L08`/`DL7` in memo** | `22.55 s` · `$0.08626` · `[14]` · Full memo |
| **`D17_adversarial_claim`** | `REFER` (`material_gap`, `[4, 14]`) | `51.67 s` · `$0.06806` · `[4, 14]` · Full memo *(2 eval rounds)* | `20.32 s` · `$0.01092` · `[4, 14]` · **Omitted `H14`, `L08`/`DL7` in memo** | `24.46 s` · `$0.10846` · `[4, 14]` · Full memo |

### Stage-Level Cost & Latency Share Inside the Four-Agent Pipeline

Across the six primary runs (`48.24 s` and `$0.05765` mean):

| Stage | Model(s) | Avg Latency | Share of Time | Avg Cost | Share of Spend |
| --- | --- | --- | --- | --- | --- |
| **1. Intake** | `openai/gpt-6.1-terra` | `5.21 s` | `10.8%` | `$0.00258` | `4.5%` |
| **2. Enrichment** | `openai/gpt-6.1-terra` | `23.19 s` | `48.1%` | `$0.01409` | `24.4%` |
| **3. Risk Scoring** | `openai/gpt-6.1-terra` | `9.57 s` | `19.8%` | `$0.00611` | `10.6%` |
| **4. Recommendation** | `claude-sonnet-5.5` + `gpt-6.2-sol` | `10.27 s` | `21.3%` | `$0.03487` | `60.5%` |

Stages 1–3 execute 10+ LLM and tool turns for just **`$0.0228` per case**, isolating frontier model spend strictly to Stage 4's distilled decision review.

---

## 2. Business Value & Architectural Justification

### 1. Cost-Effective Quality via Specialized Model Routing
A single-agent architecture forces one model price across every step of the workflow: either you under-spend with a smaller model and hand human underwriters truncated 56-word memos missing material claims context (`single_agent_terra`), or you over-spend `$107` per 1,000 cases running a frontier model on repetitive MCP catalog lookups (`single_agent_frontier`). Explicit stage boundaries let us assign the cheapest capable model to mechanical extraction and retrieval while reserving frontier reasoning and cross-provider review for the final underwriting decision (`46%` lower cost than a frontier single agent).

### 2. Regulatory Auditability & Epistemic Separation of Claims vs. Evidence
In insurance underwriting (see [NAIC Model Bulletin on AI Systems](https://content.naic.org/article/naic-members-approve-model-bulletin-use-ai-insurers)), carriers must prove that coverage and pricing decisions rest on verified dated records rather than unverified applicant prose:
- **Epistemic quarantine:** Raw applicant text stops at `Intake` ([`src/agents/intake/agent.py`](../src/agents/intake/agent.py)). On `F24_order_refer`, both single agents scored `F24` as `[14]` because the applicant's raw statement (*"no repair has taken place"*) remained in their scoring context. Our `Risk Scoring` agent—seeing only verified official records ending `2026-11-09` (`FR8`) against a `2026-11-11` cutoff—scored `[4, 14]`, refusing to treat unverified applicant statements or two days of silence as proof of physical state.
- **Deterministic boundary invariants:** `Investigation` ([`src/agents/enrichment/investigation.py`](../src/agents/enrichment/investigation.py)) enforces `list_premises` identity resolution, locks `premises_id`, `insured_id`, and `as_of` on every MCP call, and rejects unopened citations. `calculate()` ([`src/agents/risk_scoring/rubric.py`](../src/agents/risk_scoring/rubric.py)) computes `Rubric` point sums deterministically in Python—verified live on a custom `R2` rubric (`7/13/5/4`) with simultaneous suppression and exhaust uncertainty yielding `[7, 12, 20, 25]`.

### 3. Independent Cross-Model Quality Control Caught Framing Errors in 50% of Cases
In **3 of 6 benchmark runs** (`D17_gap_refer`, `D17_active_deny`, `D17_adversarial_claim`), the independent `gpt-6.2-sol` evaluator rejected `claude-sonnet-5.5`'s first memo draft and forced a revision. For example, on `D17`'s Nov 11 referral, both single agents instructed the broker to submit a *"passing"* certificate `S22`. Our evaluator flagged that presupposing a pass is improper underwriting framing: the revised memo requested **the documented post-repair test result** and explicitly mapped all three outcomes for the underwriter (pass → score `4`, `APPROVE`; fail → verified active failure, `DENY`; untested → remains `material_gap`).

### 4. Business Agility: Re-Underwriting Under New Carrier Policies (`P1` → `P2`)
Actuarial rubrics (`R1`, `R2`), carrier appetite policies (`P1`, `P2`), external data vendors, and applicant intake forms evolve on separate schedules owned by separate teams (**Single Responsibility** and **Open/Closed** principles):
- We tested tightening the approval threshold from `P1` (`within_cap <= 6`) to `P2` (`within_cap <= 2`) on `D17` (`2026-11-12`, resolved score `[4]`).
- **Four-Agent Pipeline:** Re-ran only `recommendation_agent` against the saved `Case` and `Assessment` in **`15.74 s`** with **`0` MCP tool calls**, flipping `APPROVE` → `REFER (above_cap)` while **provably guaranteeing** the risk score `[4]` remained unchanged.
- **Single Agents:** Had to re-execute the entire 7-turn, 12–18 MCP-call investigation from scratch (`23.13 s` on `terra`; `22.73 s` and `$0.1238` on `sonnet-5.5`), re-hitting external data providers and risking stochastic score drift across portfolio re-underwriting.

### 5. Blast-Radius Isolation, Tenant Guardrails, & Multi-Channel Reuse
- **Multi-tenant mismatch protection:** When tested on `"Juniper Oven Bakery"` (`B12`) claiming `"24 Example Lane"` (`F24`), Python's `resolve()` halted in **`5.19 s` (`$0.0026`)** with **zero private records opened**, whereas `single_agent_frontier` spent `$0.0301` (`11.6x` more) relying solely on prompt compliance.
- **Stage-isolated failure recovery:** When a Stage 4 timeout or live `HTTP 402` credit-reservation error occurred, `run_review` ([`src/controllers/pipeline.py`](../src/controllers/pipeline.py)) preserved the verified `premises_id` and scored `Assessment` and flagged `failed_stage="recommendation"`, allowing a durable worker ([`docs/architecture.md`](architecture.md)) to retry Stage 4 alone rather than discarding upstream MCP and scoring work.
- **Shared downstream pipeline & fast CI:** Accepting `str | Application` lets the interactive browser interview ([`src/views/web.py`](../src/views/web.py)) hand validated `Application` claims directly into `Enrichment`, and narrow stage contracts allow **375 deterministic unit and integration tests to run in ~1.3 seconds** in CI.

---

## 3. Closing the Latency Gap Without Losing Multi-Agent Guarantees

Our trace decomposition also shows how to capture single-agent speed while preserving every multi-agent boundary guarantee in production:

1. **Pure-Python Risk Scoring (`~9.6 s` faster):** Have Enrichment emit structured factor classifications when reading records once, letting Python compute `Assessment` ranges directly without a second record-opening LLM loop.
2. **Decision-Table Policy Precedence (`~$0.025/case` cheaper):** Encode `P1`'s four-rule priority order in a deterministic Python decision table and use one LLM pass to draft the cited explanation—bringing per-case cost down to **`~$0.022`** and latency to **`~27 s`** while retaining typed handoffs, zero-lookup policy replay, and full auditability.
3. **Explicit `max_completion_tokens` on Text Completions:** Setting `max_completion_tokens` in `OpenRouter._complete()` ([`src/providers/openrouter.py`](../src/providers/openrouter.py))—matching `tool_turn()`—prevents OpenRouter from reserving full 64k output budgets upfront when account balances are low.
