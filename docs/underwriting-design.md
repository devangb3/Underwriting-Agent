# Restaurant fire underwriting

This project models an insurer reviewing an independent restaurant for commercial property fire coverage. Four agents examine cooking methods, inspection findings, repairs, and prior losses using mock applications, local inspection and claims records, and underwriting rules.

## Four decisions in one review

| Agent | Question | Output |
| --- | --- | --- |
| Intake | What does the owner claim? | Structured details on location, requested coverage, cooking methods, and fire protections, keeping each claim’s source and stated date. |
| Enrichment | What do the records support? | Findings linked to inspections, service certificates, and claims history, including conflicts and unverified facts. |
| Risk scoring | How high is the fire risk? | A rubric-based score with supporting evidence for each factor. When an unresolved fact could change the score, it shows the score range. |
| Recommendation | What action does policy allow? | An approval, denial, or referral with the matching rule and reason. Referrals state what the underwriter still needs. |

Each stage can be tested on its own. To test the boundary between scoring and recommendation, run two policies with different approval limits on the same assessment: the risk score stays the same even if the final action changes.

## State and model choices

Each review uses explicit message passing. The orchestrator sends one agent’s structured output directly to the next, so every handoff can also be used as a standalone test input. The key design choice is deciding what evidence must pass forward. For the diner, scoring must pass the suppression status, its source and date, and the missing certificate request alongside the score so recommendation can apply the policy.

In this lab, a follow-up certificate starts a fresh review with updated evidence. A durable case record would be needed if an underwriter had to reopen a pending case days later and resume where it left off.

All four agents use models through Foundry, defaulting to GPT 6.1 Terra. Any stage can switch models if testing shows a need.

## Cases that demonstrate the design

| Application | Key evidence | Expected outcome under proposed policy |
| --- | --- | --- |
| Bakery | Current inspections confirm declared controls; no prior fire losses. | Approve. |
| Fryer-heavy restaurant | Inspection shows an inoperative suppression system, triggering a policy exclusion. | Deny and cite the exclusion. |
| Diner | Owner reports a repair after a failed inspection, but the inspection is older than the claimed repair. | Refer and request a post-repair service certificate. |

The table records the original proposal. The implemented P1 policy checks for an open official order first. At the November 11 cutoff, the takeaway has an open F-318 order and is referred to an underwriter under that rule.

Run the diner a second time with a dated certificate confirming the repair. Intake keeps the same owner statement, enrichment verifies the repair, scoring resolves the score range, and recommendation approves the application.

To demonstrate failure handling, simulate an inspection lookup timeout on the bakery case. Retry the lookup, and escalate to human review if the retry fails. The trace should clearly separate this technical failure from the diner’s referral for missing evidence.

## Assignment evidence

Test each agent individually and capture a full trace for all three applications, including inputs, outputs, duration, and token usage per stage. Use these traces to calculate cost and latency per case and evaluate whether the workflow fits real-time or overnight batch review.

## Recommendation review

The standalone recommendation agent receives an assessment and the original case for the same premises and cutoff. The optimizer writes a plain-text action and reason. The evaluator checks the decision against P1 and the case evidence. Its entire reply is either ACCEPT or a critique in prose. A critique returns to the optimizer with its original draft for one revision and a second review. Exhausted attempts return a human-review escalation. Phoenix records each optimizer and evaluator attempt and its model call, including text, duration, and reported usage and cost.

After evaluator acceptance, Python validates the decision and reason format. Under P1 it checks the action against the evidence and score before releasing the typed decision and memo. A rejected draft uses the same bounded revision loop.
