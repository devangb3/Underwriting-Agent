# Interactive intake

The intake agent needs to choose its next action after each applicant turn. The model extracts structured claims from the new message or attachment. Pydantic models in `src/models/schemas.py` define the LLM JSON schemas and the browser request payload. Python validates the values, merges them into the draft, and identifies which fields still need clarification.

1. Clarify conflicting claims from different turns. An upload can raise a conflict. The applicant resolves it with a typed reply.
2. Ask for the next missing answer. The model chooses which unresolved field to ask about and writes the question using the latest reply and draft. If the applicant reports a repair without an exact date, ask for the date. An explicit “I don’t know” or “it wasn’t repaired” is an answer.
3. When the restaurant and its incident account are supplied and any suppression repair question is resolved, present the draft for review and download.

Each request carries the current typed draft and the new input. A brief reply such as “November 10, 2026” is interpreted in the context of the current question. The browser keeps the draft, conversation, and attachment names in memory for the current page. Reloading or starting over clears them. Each turn sends only its new attachment with the current draft and question.

Text and UTF-8 text files use the structured text request. Images use an image content part and PDFs use a file content part. The default OpenRouter model supports these inputs and structured output, so each turn makes one extraction call. Incomplete drafts trigger a second, text-only model call for the next question. An extraction failure leaves the prior draft and the pending input available for retry. [OpenRouter image inputs](https://openrouter.ai/docs/guides/overview/multimodal/image-understanding), [PDF inputs](https://openrouter.ai/docs/guides/overview/multimodal/pdfs), [default model capabilities](https://openrouter.ai/openai/gpt-6.1-terra/)

The downloadable JSON contains the restaurant and its reported incident accounts, plus suppression repair details when applicable. A service record uploaded by an applicant can supply a reported date. Verification and the coverage recommendation belong to later review stages. The browser demo finishes at intake, and a person can review the handoff before using it downstream.

Incident accounts accept free text, including multiple events, explicit negative declarations, and later clarifications. The CLI demo refers these accounts for review because its automated scoring policy covers fryer suppression only.
