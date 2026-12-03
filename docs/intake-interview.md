# Interactive intake

After each applicant message, the intake agent decides what to do next. The model extracts structured facts from the new message or upload. Pydantic models in `src/models/schemas.py` define the LLM JSON schemas and browser request format. Python validates the extracted values, merges them into the draft, and checks what still needs clarification.

1. **Resolve conflicts.** If a new message or upload conflicts with an earlier answer, ask the applicant to clarify with a typed reply.
2. **Ask for missing details.** The model picks the next missing field and asks about it, using the current draft and the previous question. If the applicant mentions a repair without an exact date, ask for the date. An explicit “I don’t know” or “it wasn’t repaired” counts as an answer.
3. **Review and download.** Once the restaurant details, incident history, and any suppression repair questions are complete, show the draft for review and download.

Each request sends the current draft, the last question, and the new input (plus only that turn’s attachment, if any). Short replies like “November 10, 2026” are read in the context of the last question. The browser keeps the draft, chat history, and attachment names in memory for the current page; reloading or starting over clears them.

Plain text and UTF-8 text files use a standard text request. Images use an image content part, and PDFs use a file content part. Because the default OpenRouter model supports these formats and structured output, each turn needs one extraction call. If the draft is still incomplete, a second text-only call writes the next question. If extraction fails, the previous draft and pending input stay ready to retry. [OpenRouter image inputs](https://openrouter.ai/docs/guides/overview/multimodal/image-understanding), [PDF inputs](https://openrouter.ai/docs/guides/overview/multimodal/pdfs), [default model capabilities](https://openrouter.ai/openai/gpt-6.1-terra/)

The downloaded JSON includes the restaurant details, reported incidents, and suppression repair details when relevant. An uploaded service record can supply a reported date. Verification and coverage recommendations happen in later stages; the browser demo stops at intake so a person can review the handoff first.

The model returns a revised account and its position in the current draft when the applicant corrects or clarifies a specific incident. Intake validates that position and replaces the earlier account before adding new incidents. When a typed correction withdraws an exact suppression repair date, intake records whether the date is unknown or still needs to be supplied. The CLI demo refers incident accounts for review because its automated scoring only covers fryer suppression.

## Shared fields for B12, F24, and D17

The intake draft captures the premises, active cooking equipment and methods, installed fire controls, inspection or test findings, hood and duct service, fire-loss history, and the period that history covers. This follows common restaurant underwriting forms: the Distinguished restaurant questionnaire asks for location, cooking appliances, fire protection, and service details, and Utica First asks new applicants for several years of loss runs. The demo uses a three-year lookback and records shorter or unknown periods as stated. [Distinguished restaurant questionnaire](https://21007567.fs1.hubspotusercontent-na1.net/hubfs/21007567/Applications/Distinguished%20Restaurant%20Supplemental.pdf), [Utica First food service program](https://uticafirst.com/commercial-insurance/restaurants.php)

- **B12:** Capture the bakery’s oven-only setup and the fire controls serving those ovens.
- **F24:** Keep the active fryer line, failed test, and open defect separate from exhaust cleaning.
- **D17:** A reported repair triggers a question about a post-repair test. The applicant can report a pass, fail, pending test, or unknown result. Enrichment still verifies the supporting record. [Repository case definitions](domain-research.md)

## Validation and retries

Pydantic validates every extraction and follow-up question. If the model returns invalid output, it gets one retry with the original request, the rejected output, and the field-level errors (plus the original image or PDF, if there was one). If extraction still fails, the chat agent receives the errors and asks the applicant to clarify against the previous draft. If the follow-up question fails validation twice, the UI lets the user retry.
