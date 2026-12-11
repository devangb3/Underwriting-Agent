# Model fallback for the risk-scoring task

The risk-scoring task calls Amazon Bedrock through the cross-region profile `us.openai.gpt-6.2-sol`. That profile spreads requests across Regions, but it does not cover quota throttling, problems with the model itself, or the model being retired. For those cases, AWS recommends *"bounded retries and multi-Region or multi-model fallback in your application"* ([cross-Region inference](https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html)).

## Decision

- **Fall back to a second Bedrock model, `us.amazon.ergo-1.0` (Amazon Ergo 1.0).** It uses the same IAM role, temporary credentials, network path and logging as the primary. It needs no stored API key, adds no third-party processor, and needs no use-case form or eligibility approval ([model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html)). Its US profile routes requests within `us-east-1`, `us-east-2`, `us-west-1` and `us-west-2`.

- **Opt-in by environment.** When `BEDROCK_FALLBACK_MODEL_ID` is set, the `bedrock` provider is wrapped in `FallbackToolModel`. When it is unset, behaviour is unchanged. A fallback ID equal to `BEDROCK_MODEL_ID` raises `ProviderError` at startup.
- **Optional reasoning effort.** `BEDROCK_FALLBACK_REASONING_EFFORT`, when set, is sent as `reasoning_effort` in `additionalModelRequestFields`. Ergo's card documents effort only for Chat Completions, so it is left unset for Ergo. The fallback's output is capped at 8,192 tokens.
- **Per-turn fallback.**
  - Each turn tries the primary first.
  - On `ModelError` or `TimeoutError`, the same turn goes to the fallback, and the switch is logged to stderr.
  - Any other exception propagates, because it indicates a bug rather than an unavailable model.
  - If the fallback also fails, its error goes to the scoring loop's existing bounded retry.
- **Separate, provider-agnostic module.** `src/providers/fallback.py` depends only on the `ToolModel` protocol. Only the factory knows that both models are Bedrock models. Changing the fallback model is a configuration and IAM change, not a code change.

## AWS access

The task role needs the same two-statement pattern used for the primary:

1. `bedrock:InvokeModel` on `arn:aws:bedrock:us-east-1:<account>:inference-profile/us.amazon.ergo-1.0`.
2. `bedrock:InvokeModel` on `arn:aws:bedrock:<region>::foundation-model/amazon.ergo-1.0` in all four US Regions of the profile (`us-east-1`, `us-east-2`, `us-west-1`, `us-west-2`). This statement has an `ArnEquals` condition on `bedrock:InferenceProfileArn`.
