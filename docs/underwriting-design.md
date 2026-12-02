# Restaurant fire underwriting

The project models an insurer reviewing a single independent restaurant for commercial property coverage against fire damage. Cooking methods, inspection findings, repairs, and prior losses give the four agents concrete evidence to examine. We will make use of mock applications, local inspection and claims records, and underwriting rules.

## Four decisions in one review

| Agent | Question | Output |
| --- | --- | --- |
| Intake | What does the owner claim? | A structured account of the location, requested coverage, cooking methods, and declared fire protections. Each claim retains its source and any stated date. |
| Enrichment | Which claims do the records support? | Findings tied to inspections, service certificates, and claims history, including discrepancies and facts that remain unverified. |
| Risk scoring | How serious is the fire risk? | A rubric-based score with evidence for each factor. If an unresolved fact could change the score, the agent shows the score under each plausible condition. |
| Recommendation | What action does the insurer’s policy authorize? | An approval, denial, or referral with the applicable rule and rationale. A referral identifies what the underwriter needs to resolve. |

Each stage makes an independently testable judgment. To test the boundary between scoring and recommendation, apply two policies with different approval limits to the same assessment. The risk score should stay fixed even when the permitted action changes.

## State and model choices

Use explicit message passing within each review. The orchestrator passes each agent’s structured output directly to the next agent. Each handoff belongs to one case and can serve as a standalone test input. The main design cost is deciding which evidence must survive each handoff. For the diner, scoring must pass the suppression status, its source and date, and the outstanding certificate request alongside the score so recommendation can apply the policy.

The lab treats the certificate follow-up as a fresh review with updated evidence. A durable case record would become useful if an underwriter needed to reopen a pending case days later and resume where it stopped.

All four agents will use models through Foundry, with GPT 6.1 Terra as the default. An individual stage can use another model if testing shows a need.

## Cases that demonstrate the design

| Application | Decisive evidence | Expected outcome under the demo policy |
| --- | --- | --- |
| Bakery | Current inspections confirm the declared controls. The loss history shows no prior fire losses. | Approve. |
| Fryer-heavy restaurant | An inspection documents an inoperative suppression system that triggers a policy exclusion. | Deny and cite the exclusion. |
| Diner | The owner reports a repair after a failed inspection. The inspection predates the reported repair. | Refer and request a post-repair service certificate. |

Run the diner a second time with one additional document, a dated certificate confirming the repair. Intake should preserve the same owner statement. Enrichment can now verify the repair, scoring can resolve the conditional assessment, and recommendation will approve as the remaining policy criteria are met.

For the failure demonstration, simulate an inspection lookup timeout on the bakery case. Retry the lookup and escalate to human review if the retry fails. The trace should distinguish that technical failure from the diner’s referral for missing evidence.

## Assignment evidence

Test each agent on its own and capture a complete trace for each of the three applications, including each stage’s inputs, outputs, duration, and token usage. Use the traces to calculate cost and latency per case and assess suitability for real-time and overnight batch review.
