# How four agents can review a restaurant fire application

## Which applicants can use the same workflow?

The proposed solution supports different types of restaurents including bakeries, cafés, diners, takeaways and fryer-heavy restaurants. Capture the applicant’s own description for context. Drive the follow-up questions from the equipment in use, cooking methods, applicable controls and evidence dates. A café that only reheats food and a café that fries doughnuts should receive different questions. A bakery and a diner using the same equipment under the same conditions should receive the same assessment under the same policy.

| Applicant | What intake should ask | What enrichment must establish | Expected assessment and recommendation under R1/P1 |
| --- | --- | --- | --- |
| **Oven bakery B12** | “Which products do you fry on site, if any? What ovens and other cooking equipment are in use?” | Inspection BI1 documents ovens only and identifies the installed controls. Service record BS1 confirms those controls are current. Loss run BL1 covers three claim-free years. | **0, approve.** These records support each factor. A missing fryer certificate alone would never establish that suppression is inapplicable. |
| **Fryer-heavy takeaway F24** | “Which fryers operate today, which suppression system covers each, and is any defect still open?” | Inspection FI1 identifies a failed test on active line F2. Service record FS1 confirms exhaust maintenance but contains no repair or return-to-service test. Loss run FL1 covers three claim-free years. No later repair is claimed. | **14, deny under the fictional active-equipment suppression clause.** Cite FI1 and F2. A clean exhaust and zero losses cannot clear that specific failure. |
| **Mixed-menu diner D17** | “Which line was repaired, on what date, and did anyone test it afterward?” | Inspection I41 predates the claimed F1 repair. H14 documents exhaust cleaning. L08 covers three claim-free years. | **4–14, refer.** Request a post-repair test for F1. The timeline leaves the current condition unresolved. |

**Test outcomes across applicant types.** Give the takeaway a later passing test for F2 and no other adverse findings: its score falls to 4 and P1 approves. Give the bakery a working doughnut fryer with current verified controls: it scores 4 and also qualifies. Give that same bakery a verified current suppression failure on the active fryer: it scores 14 and P1 recommends denial. Rename any fixture while preserving its identity, equipment and records: its score and action should stay the same. If a business reports an operation the rubric does not cover, preserve the description and refer it for classification. Adding a supported cooking method requires a rubric decision and fixtures.

## What an underwriter actually needs to know

A restaurant name tells us little about the equipment at risk.  Restaurant supplement asks for the number of fryers and woks, whether the suppression system covers all cooking equipment, who services it and when. It asks separately about professional hood and duct cleaning, building sprinklers and electrical updates. That distinction matters when a broker submits a document labeled “kitchen fire service.” The work performed and the appliances covered determine what the document can establish. [AmTrust restaurant supplement, page 1](https://amtrustfinancial.com/AmtrustFinancial/media/AFSI/PDFs/Restaurant/Restaurant-20Supplement-20fillable-20application-204-26-13-1.pdf)

In US Fire Administration data for 2007–2009, cooking caused 59% of reported restaurant building fires. Of those cooking fires, 91% were confined. Electrical malfunction led among nonconfined restaurant fires. Those are shares of reported fires. Estimating a particular restaurant’s annual loss probability would also require exposure data, including restaurants that never reported a loss. Focus the lab on kitchen fire controls and refer a documented unresolved serious electrical defect for specialist review. A broader property model would need building construction, property values, protection and severity data. [USFA restaurant building fires, pp. 1–4](https://apps.usfa.fema.gov/downloads/pdf/statistics/v12i1.pdf)

Maintenance depends on the activity and jurisdiction. Culver City distinguishes exhaust inspections for solid-fuel and high-volume cooking, and calls for cleaning when grease has accumulated. Onslow County distinguishes hood suppression testing from hood cleaning. Record each service type and its own due date. A dated cleaning invoice can support an exhaust finding while leaving suppression unresolved. The mock provider supplies the applicable due date, avoiding a universal maintenance interval. [Culver City Fire Department](https://www.culvercityfd.gov/Fire-Services/Community-Risk-Reduction/Plan-Notes/Fire-Extinguishing-for-Commercial-Cooking-Notes) · [Onslow County servicing guidance](https://www.onslowcountync.gov/2041/Fire-Equipment-Servicing-Guidelines)

Utica First’s published restaurant program calls for verifiable maintenance contracts and three to five years of loss runs for new business, with separate treatment of new ventures. This supports requesting history with an explicit coverage period. An empty search against one carrier can leave a gap after a change of insurer. Use a fictional three-year window in the lab and review shorter trading histories individually. [Utica First restaurant program](https://uticafirst.com/commercial-insurance/restaurants.php)

## Four questions that justify four handoffs

| Agent and accountable question | LLM reasoning task | What code guarantees | How to test this boundary |
| --- | --- | --- | --- |
| Intake — What exactly did the owner assert about this premises? | Extract who said what, when and about which appliance. Distinguish “scheduled,” “repaired” and “passed a test.” | Validate fields, preserve original quote and document ID, allow unknown dates. Output applicant claims. | “We booked service for Friday” must remain a future intention. A bakery name alone cannot establish oven-only cooking. |
| Enrichment — Which assertions survive an independent check? | Select relevant lookups and interpret work descriptions, scope, chronology and contradictions. | Match premises and equipment IDs, enforce review cutoff, retain dated evidence IDs and unresolved conflicts. Output findings by factor. | Supply a newer paid invoice for grease cleaning and an older failed suppression test. The invoice cannot clear the failure. |
| Risk scoring — Which factor does each finding affect, and how much could uncertainty change the assessment? | Map findings to allowed rubric categories and explain plausible alternatives. Identify the evidence with the largest effect on the range. | Validate categories against findings, reject unsupported references, compute points and range from the versioned table. Output contributions and assumptions. | Keep the rubric fixed and paraphrase the technician’s note. Contributions should stay identical. |
| Recommendation — Which action does this carrier authorize today, and what would resolve a referral? | Explain the triggered policy clause and draft one targeted evidence request in language the broker can act on. | Apply policy precedence, validate action/rule IDs, retain the evidence chain and route exceptions to a person. | Apply two approval limits to the same assessment. Only the action and its explanation should change. |

Use the repository’s explicit message passing. Each handoff carries case ID, review version, cutoff and source references. Scoring also passes material conditions such as a verified equipment failure so recommendation can apply an exclusion independently of the total. These are four separately testable functions with bounded model calls. The assignment requires a reasoning call in each. The value of the separation beyond the lab is an empirical question. A fixed sequence with a check between steps fits the workflow pattern described in the assignment’s reference. [Assignment, parts 1–5](../misc/Assignment.pdf) · [Anthropic, Building effective agents](https://www.anthropic.com/research/building-effective-agents)

## Questions to take to the applicant and underwriter

| Ask | Why the answer matters |
| --- | --- |
| Which site and suite are we covering? Which appliances actually run there today? Were any moved or added after the last inspection? | Establishes the location, exposure class and whether a certificate covers the current lineup. |
| When you say “the system was serviced,” what work was done, by whom, and what test result did they record? | Separates a booking, repair invoice and successful return-to-service test. |
| Was the defect recorded by a contractor or under an official open order? Who can close it? | A contractor can establish a functional test. A formal order can still require official closure. |
| What did the last exhaust inspection find, when was cleaning due, and does the receipt cover the duct as well as the visible hood? | Establishes whether the documented exhaust work satisfies the outstanding item. |
| Which insurers covered this location over the last three years? Are multiple entries updates to the same fire? | Establishes history coverage and prevents double-counting a claim. |
| Which verified condition mandates denial, which gaps mandate referral, and who can sign off on an exception? | Makes a carrier appetite rule explicit and gives a reviewer a reproducible decision. |
| Which single document could change the action, who can supply it, and what must it identify? | Turns “send more information” into a request the broker can fulfill. |

## Three mock enrichment APIs

Use three read-only fixture-backed operations. The same inputs and fixture version should return the same dated records. Local functions serving these contracts suffice for the first handoff. An HTTP adapter can expose the same payloads if the demo needs to show network behavior.

| Proposed operation | Request | Successful records |
| --- | --- | --- |
| GET /v1/inspections | premises_id, as_of | inspection_id, observed_at, available_at, suite, appliance_ids, cooking methods, observation text, defect type, order_id and closure status if relevant |
| GET /v1/service-records | premises_id, as_of, optional system_id | document_id, provider_id, available_at, performed_at, service_kind, system_id, appliance_ids, work description, functional_test_result, next_due_at, optional related_defect_id |
| GET /v1/loss-runs | insured_id, premises_id, from, through, as_of | reporting carrier, attested coverage periods, valuation date, unique occurrence IDs, cause, loss date and status. Return covered periods even when claims are empty. |

Every response identifies the fixture version, provider and searched premises. Records must have been available by the review cutoff. Return 200 with an empty record list for a completed search, 404 for an unknown identity, and a retryable 503 or timeout for an unavailable source. An empty loss list counts as zero only with complete attested coverage. A missing service record establishes an evidence gap. A service outage exhausts a bounded retry budget and creates a technical escalation with the source and attempts recorded.

**Dated follow-up to the diner fixture.** The application for D17 says “The fryer line was repaired October 12.” Inspection I41, observed October 5, documents failed suppression on line F1. Service record H14, dated October 13, says “cleaned hood and exhaust duct.” A complete three-year loss run L08 reports zero fire occurrences. At the October 15 cutoff, H14 supports exhaust maintenance and the reported repair remains unverified. On October 18, add S22, a contractor certificate for D17/F1 recording a passed functional test on October 17. A fresh review can use S22. Replaying October 15 must reproduce the original result.

Example successful service lookup for the second review (one relevant record shown):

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

Require an exact premises/system match and scope covering the affected equipment. A newer unrelated document cannot supersede an older finding. Conflicting same-day records with no reliable sequence remain unresolved. A verified open official order requires its own closure record. An acknowledged repair claim after a failed test preserves both facts and triggers review until the test evidence arrives.

## A reproducible score and a separate decision policy

Use an ordinal **0–20 kitchen fire review score**, with larger values indicating more concern. The point values, bands and policy below are proposed teaching choices. The cited research supports asking about the factors. It supplies neither fitted coefficients nor evidence that these cutoffs predict claims.

| Scored factor | Fictional rubric R1 |
| --- | --- |
| Cooking exposure | Oven/reheat only 0, open-flame range without frying 2, deep frying, wok or solid fuel 4. Take the highest observed category once. |
| Suppression protecting the relevant equipment | Verified operational and current, or documented inapplicability accepted by the reviewer, 0. Verified failed 10. Unresolved state permits 0 or 10. |
| Hood and duct maintenance | Current and outstanding findings cleared, or documented inapplicability, 0. Documented overdue or unresolved grease deficiency 3. |
| Prior fire losses at this premises under this insured | Zero distinct fire occurrences in the three-year window 0, one occurrence 1, two or more 3. Count open and closed claims once per occurrence. |

Compute the minimum and maximum totals across evidence-consistent combinations. For an unknown factor use the categories still possible. For example, one confirmed loss with a coverage gap permits 1 or 3 points. Preserve linked assumptions when one missing fact affects two factors. Never average a range into a point estimate. Include factor, possible points, evidence IDs and rubric version in the handoff.

**Policy P1, evaluated in order.** (1) Escalate an exhausted technical failure with its stage and reason. (2) Refer unresolved identity or formal orders for human verification. (3) Recommend denial for a verified current failure of suppression required for the active cooking equipment. (4) Refer for a material evidence gap, a serious open electrical finding, or a new venture with insufficient history. For this lab, inability to establish a scored factor is material. (5) Approve a complete assessment of 6 or less. Refer higher totals for underwriting judgment. Each action is a simulated recommendation.

| Case with complete loss runs unless stated | R1 contributions in table order | P1 result |
| --- | --- | --- |
| Oven-only bakery, current documented controls, no losses | 0 + 0 + 0 + 0 = 0 | Approve. |
| Fryer restaurant, verified current failure, current exhaust, no losses | 4 + 10 + 0 + 0 = 14 | Deny under the suppression clause. A fixed score alone cannot establish the clause. |
| Diner on October 15, claimed repair and cleaning invoice | 4 + {0,10} + 0 + 0 = 4–14 | Refer. Request a dated functional test covering D17/F1 after the claimed repair. |
| Same diner on October 18, matching test passed, no open order | 4 + 0 + 0 + 0 = 4 | Approve under P1. A second policy with an approval cap of 3 refers the same score of 4. |

A claim that the two risks are actuarially equivalent at a given total would require validation. For a future predictive model, define an outcome such as fire claims per insured location-year, obtain exposure periods and earned values plus loss amounts, separate claim frequency from severity, and evaluate on later policy periods with no future documents leaking into earlier reviews. Weight changes in the lab should be versioned and replayed on the same fixtures.

## How to show whether four agents earn their cost

Give a single-call baseline and the four-stage workflow identical applicant text, access to the same records, rubric, policy, deterministic arithmetic and decision rules. Use the same model and fixed review cutoff. Label expected claims, source IDs, factor ranges, actions and request details before running either workflow. Include the three required applications plus the repaired diner, wrong-suite certificate, invoice-only case, partial loss history, same-day contradiction and provider outage. Repeat runs to expose unstable interpretations.

Compare unsupported approvals or denials first, then evidence attribution accuracy, exact factor/range match, correct actions, actionable referrals, elapsed time and measured token cost per case including retries. A correct action supported by the wrong document fails the evidence check. Isolate the scoring and recommendation LLM calls in an additional comparison against rules plus templated explanations to determine what those calls contribute. With a small fixture set, report case counts and individual failures. Claim an advantage only where the comparison demonstrates one.

Trace input/output, source references, rubric/policy versions, model/deployment, actual input and output token counts, attempts and elapsed time by stage. Multiply measured tokens by the applicable deployed rates, sum per case, and compare wall-clock time with agreed interactive and overnight budgets. Keep retries visible even when a later attempt succeeds. NAIC’s model bulletin provides a governance rationale for retaining evidence, testing and oversight. Its applicability depends on jurisdiction. [NAIC model bulletin announcement](https://content.naic.org/article/naic-members-approve-model-bulletin-use-ai-insurers)

**First implementation milestone.** Pass one application from each of the three profiles through intake and enrichment. Check that BI1 supports the bakery’s oven-only classification, FI1 identifies the affected active fryer, and H14 clears only the diner’s exhaust factor. Then attach scoring and recommendation and capture all three end-to-end traces. Finally replay the repaired takeaway and the bakery with a fryer to test sensitivity to conditions, replay the diner with the later certificate to test chronology, and inject the inspection outage into the bakery lookup to test technical escalation.
