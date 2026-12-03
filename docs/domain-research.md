# How four agents can review a restaurant fire application

## Which applicants can use the same workflow?

This workflow handles many restaurant types: bakeries, cafés, diners, takeaways, and fryer-heavy restaurants. Keep the applicant’s own description for context, but drive follow-up questions from actual equipment, cooking methods, fire controls, and record dates. A café that only reheats food should get different questions than one that fries doughnuts. A bakery and a diner with the same equipment and records should get the same score and decision under the same policy.

| Applicant | What intake should ask | What enrichment must confirm | Expected result under R1/P1 |
| --- | --- | --- | --- |
| **Oven bakery B12** | “Do you fry anything on site? What ovens and other cooking equipment do you use?” | Inspection BI1 confirms ovens only and lists installed controls. Service record BS1 confirms controls are current. Loss run BL1 shows three claim-free years. | **0, approve.** Records support every factor. A missing fryer certificate alone never proves suppression isn’t needed. |
| **Fryer-heavy takeaway F24** | “Which fryers are active today, what suppression system covers each, and is any defect still open?” | Inspection FI1 shows a failed test on active line F2. Service record FS1 covers exhaust cleaning only, with no repair or retest. Loss run FL1 shows three claim-free years. No repair is claimed. | **14, deny under the fictional active-equipment suppression clause.** Cite FI1 and F2. Clean exhaust and zero losses cannot override an active suppression failure. |
| **Mixed-menu diner D17** | “Which line was repaired, on what date, and was it tested afterward?” | Inspection I41 is older than the claimed F1 repair. H14 covers exhaust cleaning. L08 shows three claim-free years. | **4–14, refer.** Request a post-repair test for F1, since its current state is unverified. |

**Testing across restaurant types.** If the takeaway gets a newer passing test for F2 and no other issues, its score drops to 4 and P1 approves. If the bakery adds a working doughnut fryer with verified controls, it scores 4 and still qualifies; if that fryer has a verified suppression failure, it scores 14 and P1 denies. Renaming any restaurant without changing its equipment or records should produce the same score and action. If a business has an operation outside the rubric, keep the description and refer it for classification. Supporting a new cooking method requires updating the rubric and test fixtures.

## What an underwriter actually needs to know

A restaurant’s name does not tell you what equipment is at risk. Standard underwriting supplements ask for the number of fryers and woks, whether suppression covers all cooking appliances, and who services it and when. They ask separately about hood and duct cleaning, building sprinklers, and electrical updates. When a broker sends a document labeled “kitchen fire service,” what matters is the exact work done and which appliances it covered. [AmTrust restaurant supplement, page 1](https://amtrustfinancial.com/AmtrustFinancial/media/AFSI/PDFs/Restaurant/Restaurant-20Supplement-20fillable-20application-204-26-13-1.pdf)

In US Fire Administration data (2007–2009), cooking caused 59% of reported restaurant building fires (91% of which stayed confined), while electrical malfunctions led among nonconfined fires. Because these are shares of reported fires rather than full exposure data, they don’t directly predict annual loss probability. This lab focuses on kitchen fire controls and refers any documented, unresolved serious electrical defect for specialist review. A full property model would also need building construction, property values, protection, and loss severity data. [USFA restaurant building fires, pp. 1–4](https://apps.usfa.fema.gov/downloads/pdf/statistics/v12i1.pdf)

Maintenance rules vary by cooking type and local jurisdiction. For example, Culver City sets stricter exhaust inspection rules for solid-fuel and high-volume cooking, and Onslow County treats hood suppression testing separately from hood cleaning. Track each service type and its own due date. A hood cleaning invoice supports exhaust maintenance but says nothing about suppression. The mock provider supplies the applicable due date instead of assuming one universal schedule. [Culver City Fire Department](https://www.culvercityfd.gov/Fire-Services/Community-Risk-Reduction/Plan-Notes/Fire-Extinguishing-for-Commercial-Cooking-Notes) · [Onslow County servicing guidance](https://www.onslowcountync.gov/2041/Fire-Equipment-Servicing-Guidelines)

Utica First’s restaurant program requires verifiable maintenance contracts and three to five years of loss runs for new business, treating new ventures separately. Always record the period a loss run covers: an empty search from one insurer can still leave a gap if the owner switched carriers. This lab uses a fictional three-year window and refers shorter histories for manual review. [Utica First restaurant program](https://uticafirst.com/commercial-insurance/restaurants.php)

## Four questions that justify four handoffs

| Agent and question | LLM reasoning task | What code guarantees | How to test the boundary |
| --- | --- | --- | --- |
| **Intake** — What did the owner claim about this location? | Extract who said what, when, and about which appliance. Distinguish “scheduled,” “repaired,” and “passed a test.” | Validate fields, keep original quotes and document IDs, allow unknown dates. | “We booked service for Friday” must stay a future plan. A bakery name alone cannot prove oven-only cooking. |
| **Enrichment** — Which claims hold up against records? | Choose lookups and interpret work notes, scope, dates, and contradictions. | Match premises and equipment IDs, enforce review cutoff, keep dated evidence IDs and open conflicts. | A newer grease-cleaning invoice cannot clear an older failed suppression test. |
| **Risk scoring** — Which factor does each finding affect, and how much could unknowns change the score? | Map findings to rubric categories, explain plausible alternatives, and highlight what drives the range. | Validate categories against findings, reject unsupported references, compute points and ranges from the versioned rubric. | Rewording a technician’s note without changing the facts should produce the exact same points. |
| **Recommendation** — What action does policy allow today, and what would resolve a referral? | Explain the triggered rule and write one clear, actionable evidence request for the broker. | Apply policy order, validate action/rule IDs, keep the evidence chain, route exceptions to a human. | Running two approval limits on the same assessment should change only the action and explanation. |

The workflow uses explicit message passing. Each handoff carries the case ID, review version, cutoff date, and source IDs. Scoring also passes key conditions—like a verified equipment failure—so recommendation can apply exclusions independently of the numeric total. Each stage is a separately testable function with bounded model calls, matching the assignment’s required workflow pattern. [Assignment, parts 1–5](../misc/Assignment.pdf) · [Anthropic, Building effective agents](https://www.anthropic.com/research/building-effective-agents)

## Questions to ask the applicant and underwriter

| Question | Why it matters |
| --- | --- |
| Which site and suite are we covering? Which appliances run there today, and were any added or moved since the last inspection? | Confirms the location, risk class, and whether certificates match current equipment. |
| When you say “the system was serviced,” what work was done, by whom, and what was the test result? | Separates a booking, a repair invoice, and a passing return-to-service test. |
| Was the defect logged by a contractor or under an official open order? Who can close it? | A contractor can certify a functional test, while an official order may need government sign-off. |
| What did the last exhaust inspection find, when is cleaning due, and does the receipt cover both hood and duct? | Confirms whether the exhaust work clears the open item. |
| Which insurers covered this location over the last three years? Are multiple entries updates to the same fire? | Confirms full history coverage and avoids double-counting one incident. |
| Which verified conditions require denial, which gaps require referral, and who can approve an exception? | Makes carrier rules explicit and decisions reproducible. |
| Which single document could change the decision, who can provide it, and what must it show? | Turns a vague “send more info” into a request the broker can act on. |

## Three mock enrichment APIs

Use three read-only, fixture-backed operations. The same inputs and fixture version must always return the same dated records. Local functions are enough for the first milestone; an HTTP wrapper can be added later to show network behavior.

| Operation | Request | Returned fields |
| --- | --- | --- |
| `GET /v1/inspections` | `premises_id`, `as_of` | `inspection_id`, `observed_at`, `available_at`, `suite`, `appliance_ids`, `cooking_methods`, observation text, `defect_type`, `order_id`, and closure status if relevant |
| `GET /v1/service-records` | `premises_id`, `as_of`, optional `system_id` | `document_id`, `provider_id`, `available_at`, `performed_at`, `service_kind`, `system_id`, `appliance_ids`, work description, `functional_test_result`, `next_due_at`, optional `related_defect_id` |
| `GET /v1/loss-runs` | `insured_id`, `premises_id`, `from`, `through`, `as_of` | reporting carrier, covered periods, valuation date, unique occurrence IDs, cause, loss date, and status (return covered periods even with zero claims) |

Every response includes the fixture version, provider, and searched premises, and only returns records available by the review cutoff (`as_of`). Return `200` with an empty list for a valid search with no records, `404` for an unknown ID, and a retryable `503` or timeout when a source is down. An empty loss list counts as zero losses only when covered periods are complete. A missing service record is an evidence gap. An outage that exhausts retries triggers a technical escalation recording the source and attempt count.

**Dated follow-up for diner D17.** The application states “The fryer line was repaired October 12.” Inspection I41 (October 5) shows failed suppression on line F1. Service record H14 (October 13) shows hood and duct cleaning. Loss run L08 shows zero fires over three full years. At the October 15 cutoff, H14 clears exhaust maintenance, but the repair is still unverified. On October 18, contractor certificate S22 arrives showing a passing functional test on D17/F1 on October 17. A new review uses S22, while replaying October 15 must still produce the original referral.

Example service lookup for the second review:

```json
{
  "fixture_version": "diner-v2",
  "provider": "mock-service-register",
  "premises_id": "D17",
  "as_of": "2026-10-18",
  "records": [{
    "document_id": "S22", "provider_id": "contractor-07",
    "available_at": "2026-10-18", "performed_at": "2026-10-17",
    "service_kind": "suppression_test", "system_id": "SUP1",
    "appliance_ids": ["F1"], "related_defect_id": "I41-F1",
    "work_description": "Tested the repaired fryer-line system and returned it to service.",
    "functional_test_result": "pass", "next_due_at": "2027-04-17"
  }]
}
```

Require an exact match on premises, system, and affected equipment. Newer unrelated documents never override older findings. Conflicting same-day records with no clear order stay unresolved. An open official order needs its own closure record. A claimed repair after a failed test keeps both facts and triggers review until test proof arrives.

## A reproducible score and a separate decision policy

Use an ordinal **0–20 kitchen fire review score**, where higher means more concern. The weights, ranges, and rules below are teaching choices—the research supports asking about these factors, not these exact point values.

| Factor | Fictional rubric R1 |
| --- | --- |
| Cooking exposure | Oven/reheat only: 0; open-flame range without frying: 2; deep frying, wok, or solid fuel: 4. Count only the highest category. |
| Suppression for active equipment | Verified working and current, or accepted as not applicable: 0. Verified failed: 10. Unresolved: 0 or 10. |
| Hood and duct maintenance | Current and clear, or not applicable: 0. Overdue or unresolved grease defect: 3. |
| Prior fire losses (3-year window, same premises & insured) | 0 fires: 0; 1 fire: 1; 2+ fires: 3. Count each open or closed fire once. |

Compute the minimum and maximum total across all possibilities consistent with the evidence. For an unknown factor, include every value still possible (for example, one confirmed fire plus a coverage gap allows 1 or 3 points). Keep linked assumptions together if one unknown affects multiple factors, and never average a range into a single number. Pass the factor, possible points, evidence IDs, and rubric version forward.

**Policy P1 (checked in order):**
1. Escalate exhausted technical failures with the stage and reason.
2. Refer unresolved identity issues or open official orders for human review.
3. Recommend denial for a verified current suppression failure on active cooking equipment.
4. Refer for any material evidence gap (any unscorable factor), serious open electrical defect, or new venture with insufficient history.
5. Approve complete assessments scoring 6 or less; refer higher scores for underwriting judgment.

All actions are simulated recommendations.

| Case (complete loss runs unless noted) | R1 points (in table order) | P1 result |
| --- | --- | --- |
| Oven-only bakery, current controls, no losses | 0 + 0 + 0 + 0 = 0 | Approve. |
| Fryer restaurant, verified failure, current exhaust, no losses | 4 + 10 + 0 + 0 = 14 | Deny under the suppression clause (score alone cannot trigger the clause). |
| Diner on October 15, claimed repair + cleaning invoice | 4 + {0,10} + 0 + 0 = 4–14 | Refer. Request a dated functional test for D17/F1 after the claimed repair. |
| Same diner on October 18, passing test, no open order | 4 + 0 + 0 + 0 = 4 | Approve under P1. A stricter policy with an approval cap of 3 refers the same score of 4. |

Equal scores do not prove actuarial equivalence. A real predictive model would need outcomes (such as fire claims per location-year), exposure and value data, separate frequency and severity models, and out-of-time validation with no future data leakage. Any weight changes in this lab should be versioned and replayed on the same fixtures.

## How to test whether four agents earn their cost

Compare a single-call baseline against the four-stage workflow using the exact same applicant text, records, rubric, policy, deterministic math, model, and cutoff date. Define expected claims, source IDs, score ranges, actions, and referral requests before running either workflow. Test the three main cases plus the repaired diner, wrong-suite certificate, invoice-only case, partial loss history, same-day conflict, and provider outage. Run multiple times to catch inconsistent outputs.

Check unsupported approvals or denials first, then evidence accuracy, exact score/range match, correct actions, actionable referrals, runtime, and total token cost (including retries). A right action citing the wrong document fails the evidence check. Also compare the scoring and recommendation LLM calls against pure rules plus templates to see what the LLM adds. With a small fixture set, report exact counts and individual failures, and only claim an advantage where results prove it.

Log inputs, outputs, source IDs, rubric/policy versions, model, token counts, attempts, and duration for each stage. Calculate total cost from measured tokens and compare wall-clock time against interactive and overnight batch budgets, keeping retries visible even when a retry succeeds. The NAIC model bulletin supports keeping evidence, testing, and oversight, though applicability varies by jurisdiction. [NAIC model bulletin announcement](https://content.naic.org/article/naic-members-approve-model-bulletin-use-ai-insurers)

**First implementation milestone.** Run one application from each of the three profiles through intake and enrichment, verifying that BI1 confirms the bakery’s oven-only setup, FI1 identifies the failed active fryer, and H14 clears only the diner’s exhaust factor. Next, connect scoring and recommendation and capture full traces for all three cases. Finally, replay the repaired takeaway and a bakery with a fryer to test condition changes, replay the diner with the later certificate to test timelines, and inject an inspection outage into the bakery lookup to test technical escalation.
