# Storing risk assessments in S3

The standalone risk-scoring task prints its `Assessment` to stdout, which ECS sends to CloudWatch Logs. Logs are hard to query and expire, so the task can also save each assessment as a JSON object in S3.

## Decision

- **Opt-in by environment.** Set `RESULTS_BUCKET` to turn on the upload, and optionally `RESULTS_PREFIX` (default `risk-scoring`). When `RESULTS_BUCKET` is unset, the agent behaves exactly as before. Local and on-prem (Ollama) runs need no AWS access.
- **One object per run.** Keys follow `<prefix>/<premises_id>/<as_of>/<UTC timestamp>.json`, for example `risk-scoring/B12/2026-11-11/20261209T150657Z.json`. A re-run never overwrites an earlier assessment, and objects for one premises and review date sit together.
- **Stdout is unchanged.** The JSON is still printed, and the `s3://` URI goes to stderr. A failed upload exits with status 1, so the ECS task shows a non-zero exit code instead of silently losing the result.
- **Separate module.** `src/providers/s3_results.py` holds the S3 adapter. Scoring logic does not import it. Only the CLI entry point wires it in, and tests inject a fake `put_object` client.

## AWS access

The task role gets one extra statement: `s3:PutObject` on `arn:aws:s3:::<bucket>/risk-scoring/*`. It gets no read, list, or delete access. Uploads go through the VPC's existing S3 gateway endpoint, so they never cross the NAT Gateway. The bucket blocks public access and uses default SSE-S3 encryption, so the task needs no KMS permissions.
