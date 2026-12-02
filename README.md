# Pre-departure underwriting for group travel accident insurance

A trip organizer requests accident coverage for a group of people traveling to a conference. Before departure, the underwriter needs to know who is traveling, which legs they share, and whether the requested benefits fit the terms the desk can quote. The assistant turns the application, traveler roster, bookings and amendments into a decision brief. The underwriter reviews the evidence and sets the quote terms.

Group trips make this a useful multi-agent problem. A traveler can have a canceled booking, two flight numbers can describe the same aircraft, and separate outbound groups can reunite on the return. The business value is reducing the time the underwriter spends reconstructing the trip and asking for information the organizer already supplied. AIG Australia's conference-trip application asks for the largest number of insured travelers on one flight. Chubb describes flat-dollar accident benefits for employees traveling on business. The rules and limits below are fictional choices for the lab. [AIG conference-trip questions, p. 8](https://www.aig.com.au/content/dam/aig/apac/australia/documents-new/accident-and-health/aig-corporate-travel-insurance-proposal-form.pdf.coredownload.pdf#page=8) · [Chubb business travel accident coverage](https://www.chubb.com/us-en/business-insurance/business-travel-accident-insurance.html)

## A quote request from New York to Lisbon

Ten conference attendees request a $250,000 accidental-death benefit per person. The organizer's email says the group is split between two flights. The confirmed outbound bookings show five people on each. A later amendment puts **all ten on the same flight home**.

> **Refer for senior underwriting approval.** On the Lisbon–New York return, ten travelers each request $250,000, giving $2.5 million in requested benefits on one flight. This exceeds the quoting desk's $2 million authority by $500,000. See the group roster and the confirmed return amendment. The organizer has already supplied the information needed for this referral.

The calculation uses requested benefits before any policy aggregate. If a new confirmed booking splits the return five and five as well, the peak drops to $1.25 million. With the other criteria satisfied, the same group is ready to quote.

## Four handoffs

Choose one shared case record per application and run. Preserve the original documents, dated amendments and evidence references so the underwriter can check the decisive booking from the final brief. Each agent owns one section. A stage advances only after its output is complete for that run.

| Agent | Reads | Produces |
| --- | --- | --- |
| Intake | Organizer's request, application and roster | Trip purpose, origin, destination, dates, traveler IDs, requested benefit per person and document inventory. |
| Enrichment | Intake record, bookings and amendments | A traveler list for each operating flight and date. Resolve superseded bookings and codeshares using explicit references. Flag any missing or contradictory assignment with its source. |
| Risk scoring | Confirmed flight groups, requested benefits and pilot guide | Identify the applicable program rules and flight groups. Code sums each flight's requested benefits and calculates a concentration score equal to peak requested benefits divided by desk authority, expressed as a percentage. Cite the controlling leg and any uncertainty. |
| Recommendation | Assessment, evidence and guide | A quote-ready brief, a senior referral with the amount over authority, a targeted request for a missing fact, or a recommendation to decline under the program's stated exclusion. |

All four functions use an LLM for their reasoning step and get a standalone known-input test. Arithmetic and rule checks run in code. When a missing assignment could change the decision, ask for the specific booking detail.

## Demo cases under the fictional guide

The pilot covers conference trips on scheduled commercial flights. Up to and including $2 million in requested benefits per flight is within desk authority. A higher total requires senior approval. An itinerary requiring private-charter coverage falls outside this pilot.

| Submission | Expected outcome |
| --- | --- |
| Design forum | **Approve for quoting.** Ten travelers split five and five on distinct flights in both directions. Peak $1.25 million, score 62.5%. |
| Lisbon conference | **Refer to senior underwriting.** Ten travelers share the return flight after rebooking. Peak $2.5 million, score 125%. |
| Regional summit | **Deny under this program.** Four travelers request $250,000 each, and a confirmed charter contract requires coverage on a private flight. The $1 million peak is within authority, but the itinerary falls outside the product. |

Replay the clean approval case with a persistent timeout retrieving a booking amendment. Retry with bounded backoff, then stop and refer internally with the failed document and attempt count. An incomplete itinerary must never produce a quote-ready result.

## Measuring the payoff

The primary measure is **active underwriter minutes to a correct first decision**. Compare manual file review with review of an agent-prepared brief on equivalent cases. Count missed shared flights and unnecessary follow-up questions. Separately, give a single-prompt baseline the same documents and rules to see whether the four agents improve decision accuracy and evidence quality enough to justify their cost and latency.

Capture complete traces for three applications with agent inputs, outputs, timestamps, durations and token usage. Calculate actual per-case model cost and wall-clock latency, assess real-time and overnight use, and document the failure replay and a passing CI run in the ordered screenshot PDF. [Assignment, pp. 2–4](misc/Assignment.pdf)
