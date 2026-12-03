# Interactive intake

The intake agent needs to choose its next action after each applicant turn. The model extracts structured claims from the new message or attachment. Pydantic models in `src/models/schemas.py` define the LLM JSON schemas and the browser request payload. Python validates the values, merges them into the draft, and identifies which fields still need clarification.

1. Clarify conflicting claims from different turns. An upload can raise a conflict. The applicant resolves it with a typed reply.
2. Ask for the next missing answer. The model chooses which unresolved field to ask about and writes the question using the draft and previously requested field. If the applicant reports a repair without an exact date, ask for the date. An explicit “I don’t know” or “it wasn’t repaired” is an answer.
3. When the restaurant and its incident account are supplied and any suppression repair question is resolved, present the draft for review and download.

Each request carries the current typed draft and the new input. A brief reply such as “November 10, 2026” is interpreted in the context of the current question. The browser keeps the draft, conversation, and attachment names in memory for the current page. Reloading or starting over clears them. Each turn sends only its new attachment with the current draft and question.

Text and UTF-8 text files use the structured text request. Images use an image content part and PDFs use a file content part. The default OpenRouter model supports these inputs and structured output, so each turn makes one extraction call. Incomplete drafts trigger a second, text-only model call for the next question. An extraction failure leaves the prior draft and the pending input available for retry. [OpenRouter image inputs](https://openrouter.ai/docs/guides/overview/multimodal/image-understanding), [PDF inputs](https://openrouter.ai/docs/guides/overview/multimodal/pdfs), [default model capabilities](https://openrouter.ai/openai/gpt-6.1-terra/)

The downloadable JSON contains the restaurant and its reported incident accounts, plus suppression repair details when applicable. A service record uploaded by an applicant can supply a reported date. Verification and the coverage recommendation belong to later review stages. The browser demo finishes at intake, and a person can review the handoff before using it downstream.

Incident accounts accept free text, including multiple events, explicit negative declarations, and later clarifications. The CLI demo refers these accounts for review because its automated scoring policy covers fryer suppression only.

## Shared fields for B12, F24 and D17

The intake draft now records the premises, active cooking equipment and methods, installed fire controls, inspection or functional test findings, hood and duct service, fire-loss history, and the period that history covers. The property section of the Distinguished restaurant questionnaire collects location, cooking appliances, protection coverage and service information. Utica First asks new applicants for several years of loss runs. The demo uses the three-year lookback specified in the repository research and records shorter or unknown periods as stated. [Distinguished restaurant questionnaire](https://21007567.fs1.hubspotusercontent-na1.net/hubfs/21007567/Applications/Distinguished%20Restaurant%20Supplemental.pdf), [Utica First food service program](https://uticafirst.com/commercial-insurance/restaurants.php)

For B12, capture the bakery’s oven-only operation and the controls serving those ovens. For F24, preserve the active fryer line, failed test and open defect separately from the exhaust cleaning. For D17, a reported repair opens a post-repair test question. The applicant can report a passing or failed test, a pending test, or an unknown result. Enrichment still needs to assess the supporting record. [Repository case definitions](domain-research.md)

## Validation and sample uploads

The interactive agent validates each extraction and follow-up with Pydantic. An invalid reply gets one correction attempt with the original request, rejected output, and field-level validation errors. An image or PDF correction includes the original attachment. If extraction still fails, the chat agent receives the errors and can ask the applicant for clarification against the previous draft. If the question also fails validation twice, the UI offers a retry.
