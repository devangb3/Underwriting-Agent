# Lab Submission: Deploying the Underwriting Risk Scoring Agent to AWS and a Simulated On-Prem Environment

- **Selected Agent:** Risk Scoring Agent (`src.agents.risk_scoring`) from the Week 8 commercial restaurant fire underwriting pipeline
- **Why This Agent:** Self-contained, stateless stage that takes an enriched `Case` packet (`examples/risk_scoring/B12.json`) and produces a schema-validated `Assessment` with grounded evidence IDs and deterministic Python R1 rubric totals—no MCP server or upstream stages required to demonstrate end-to-end execution.
- **Test Input Used Across Both Deployments:** `examples/risk_scoring/B12.json` (*Juniper Oven Bakery*, `premises_id: B12`, `as_of: 2026-11-11`, `rubric: R1`, expected total `[0]`).

---

## 1. IAM Roles and Attached Least-Privilege Policies

Rather than reusing a broad default role or personal credentials, two dedicated ECS roles were created in account `104005345381` (`us-east-1`), strictly separating **control-plane bootstrap** (`executionRoleArn`) from **application runtime** (`taskRoleArn`):

### 1a. Task Role — `cohort2-team_devang-underwriting-scoring-task`
- **ARN:** `arn:aws:iam::104005345381:role/cohort2-team_devang-underwriting-scoring-task`
- **Trust Policy:** `ecs-tasks.amazonaws.com`
- **Inline Policy (`cohort2-team_devang-underwriting-scoring-taskPolicy`):**

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeScoringProfile",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": "arn:aws:bedrock:us-east-1:104005345381:inference-profile/us.openai.gpt-6.2-sol"
    },
    {
      "Sid": "InvokeScoringModelThroughProfile",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": [
        "arn:aws:bedrock:us-east-1::foundation-model/openai.gpt-6.2-sol",
        "arn:aws:bedrock:us-east-2::foundation-model/openai.gpt-6.2-sol",
        "arn:aws:bedrock:us-west-2::foundation-model/openai.gpt-6.2-sol"
      ],
      "Condition": {
        "ArnEquals": {
          "bedrock:InferenceProfileArn": "arn:aws:bedrock:us-east-1:104005345381:inference-profile/us.openai.gpt-6.2-sol"
        }
      }
    },
    {
      "Sid": "WriteAssessments",
      "Effect": "Allow",
      "Action": "s3:PutObject",
      "Resource": "arn:aws:s3:::cohort2-team-devang-underwriting-assessments/risk-scoring/*"
    }
  ]
}
```

The `WriteAssessments` statement was added for assessment storage (see [Section 9](#9-persisting-assessments-to-amazon-s3)).

![Task Role Summary](screenshots/2.png)

![Task Role Inline Policy JSON — Bedrock statements](screenshots/1b.png)

![Task Role Inline Policy JSON — WriteAssessments S3 statement](screenshots/1c-task-role-s3-statement.png)

### 1b. Task Execution Role — `cohort2-team_devang-underwriting-exec-role`
- **ARN:** `arn:aws:iam::104005345381:role/cohort2-team_devang-underwriting-exec-role`
- **Trust Policy:** `ecs-tasks.amazonaws.com`
- **Inline Policy (`cohort2-team_devang-underwriting-exec-rolePolicy`):**

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AuthenticateToEcr",
      "Effect": "Allow",
      "Action": "ecr:GetAuthorizationToken",
      "Resource": "*"
    },
    {
      "Sid": "PullScoringImage",
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:GetDownloadUrlForLayer"
      ],
      "Resource": "arn:aws:ecr:us-east-1:104005345381:repository/cohort2-team_devang-underwriting-scoring"
    },
    {
      "Sid": "WriteScoringTaskLogs",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogStream",
        "logs:PutLogEvents"
      ],
      "Resource": "arn:aws:logs:us-east-1:104005345381:log-group:/ecs/cohort2-team_devang-underwriting-scoring:log-stream:*"
    }
  ]
}
```

![Execution Role Summary](screenshots/1.png)

![Execution Role Inline Policy JSON](screenshots/2b.png)

---

## 2. Building, Pushing, and Deploying the Container to ECS/Fargate Under the Dedicated Roles

- **Dockerfile:** `Dockerfile.risk-scoring` (multi-stage `python:3.12-slim` + `uv`, non-root user `10001:10001`, defaults: `MODEL_PROVIDER=bedrock`, `AWS_REGION=us-east-1`, `BEDROCK_MODEL_ID=us.openai.gpt-6.2-sol`, `DISABLE_TRACING=1`, `ENTRYPOINT ["python", "-m", "src.agents.risk_scoring"]`, `CMD ["examples/risk_scoring/B12.json"]`).
- **ECR Repository & Image:** `104005345381.dkr.ecr.us-east-1.amazonaws.com/cohort2-team_devang-underwriting-scoring:risk-scoring-20261208-211944` (`sha256:16a5ecbd20c964669b13419096660f8e8b39ab8f02cc20869af3aa37eb6b12ae`, `78.1 MB`).
- **ECS Cluster:** `cohort2-team_devang-underwriting` (Fargate serverless).
- **Task Definition:** `cohort2-team_devang-underwriting-scoring:1` (`0.5 vCPU`, `1 GB` RAM, `Linux/X86_64`, `awsvpc`), explicitly bound to `cohort2-team_devang-underwriting-scoring-task` (task role) and `cohort2-team_devang-underwriting-exec-role` (execution role).

![Terminal output of ECR login, docker build, and docker push](screenshots/3.png)

![ECS Task Configuration showing Task Role, Execution Role, and Private Networking](screenshots/3b.png)

---

## 3. Confirmation of AWS Deployment Running and Producing Correct Output (`B12.json`)

- **Task ID:** `34359810cf2743dd8cf5f21f739c49f8`
- **Status:** `STOPPED` (`Essential container in task exited`)
- **Runtime:** Image pull `5 s`, container execution `20 s`
- **CloudWatch Log Group / Stream:** `/ecs/cohort2-team_devang-underwriting-scoring` → `ecs/risk-scoring/34359810cf2743dd8cf5f21f739c49f8`
- **Result Verification (`B12.json`):**
  - `premises_id`: `"B12"`, `as_of`: `"2026-11-11"`, `rubric`: `"R1"`
  - `cooking`: `oven_reheat` (`0` pts, citations `BI0, BA2, BP4, BO8, BI1` — correctly distinguished Suite B's electric deck ovens from Suite A's fryer distractor)
  - `suppression`: `current` (`0` pts)
  - `exhaust`: `current` (`0` pts)
  - `losses`: `zero` (`0` pts)
  - `possible_totals`: `[0]` (matches expected ground-truth R1 total)

![ECS Task Overview and Lifecycle](screenshots/4.png)

![ECS Task Logs — Top (premises_id B12 and cooking finding)](screenshots/5a.png)

![ECS Task Logs — Bottom (possible_points and possible_totals: [0])](screenshots/5b.png)

---

## 4. Networking Configuration (VPC, Subnet, Route Table, Security Group Rules)

- **Dedicated VPC:** `vpc-03f82d57d4364a244` (`cohort2-team_devang-underwriting-vpc`, DNS hostnames & DNS resolution enabled)
- **Private Subnet (Task Placement):** `subnet-0635452cbea4a3d17` (`cohort2-team_devang-underwriting-subnet-private1-us-east-1a`, `10.0.128.0/20`, `us-east-1a`, `Auto-assign public IPv4: No`)
- **Public Subnet (NAT Gateway Placement):** `subnet-00cd8996cd8b673f4` (`cohort2-team_devang-underwriting-subnet-public1-us-east-1a`, `us-east-1a`, routed via `rtb-0e06f1afb244d40a7` → `cohort2-team_devang-underwriting-igw`)
- **Public IP Assignment on Task:** `DISABLED` (ENI `eni-0f5757bbd83d862d6` received private IP `10.0.130.102` only; no public IPv4 address)
- **Private Route Table (`rtb-04687815bfb025843`):**
  - Local VPC CIDR → `local`
  - `0.0.0.0/0` → `nat-0352209869ee5de1c` (`cohort2-team_devang-underwriting-nat-public1-us-east-1a`, outbound-only HTTPS)
  - S3 Gateway Endpoint: `vpce-067a57d9597c5db3c` (`cohort2-team_devang-underwriting-vpce-s3`, `com.amazonaws.us-east-1.s3`). It carries ECR image layer downloads and the assessment uploads from Section 9.
- **Security Group:** `sg-0ca5dc4889ea18490` (`cohort2-team_devang-underwriting-scoring-sg`)
  - **Inbound Rules:** **None** (`0` rules — batch scoring task never accepts incoming connections)
  - **Outbound Rules:** **TCP `443` (HTTPS) to `0.0.0.0/0` only** (`sgr-0f54dad74433a7ccb`; default allow-all egress rule revoked so only TLS traffic to ECR, CloudWatch Logs, Amazon Bedrock, and Amazon S3 is permitted)

![VPC Resource Map — Dedicated VPC, Subnets, Route Tables, IGW, NAT Gateway, and S3 Endpoint](screenshots/6a-vpc-resource-map.png)

![Security Group Inbound Rules — Zero Inbound Allowed](screenshots/6b-sg-inbound.png)

![Security Group Outbound Rules — HTTPS TCP 443 Only](screenshots/6c-sg-outbound.png)

---

## 5. Simulated On-Prem Setup (Ollama & Modified Agent Code)

- **Host ("on-prem" boundary):** Apple M5 laptop, 24 GB unified memory, Ollama `0.40.18` using the `mlx` runner (`100% GPU`).
- **Model:** `gemma4:26b` (open weights, `16 GB`, ID `48eb98ec778c`).
- **Bind address:** The Ollama server listens on loopback only (`127.0.0.1:11434`), so prompts and case evidence never leave the machine.
- **Smaller models tried first:**
  - `llama3.2:latest` (3.2B) and `qwen3:4b` (4.0B) both failed `Findings` schema validation on `B12.json`, including after the agent's validation retry.
  - Llama invented a `{"findings": [...]}` wrapper. Qwen wrapped its JSON in Markdown prose.
  - `gemma4:26b` was the smallest local model that produced a valid assessment.

**How the agent code was changed to call the local model.** The agent loop, scoring prompt, R1 rubric, and evidence checks are identical in both deployments. Only the `ToolModel` implementation behind them changes:

| Piece | File | Role |
|---|---|---|
| Provider registry | `src/providers/factory.py` | `"ollama": Ollama.from_env` sits next to `"bedrock": Bedrock.from_env`. `--provider ollama` or `MODEL_PROVIDER=ollama` selects it. |
| Local adapter | `src/providers/ollama.py` | Sends `POST {OLLAMA_BASE_URL}/api/chat` with `stream: false` and the `get_records` tool. It translates Ollama tool calls and token counts into the shared `ToolTurn` type. |
| Configuration | env vars | `OLLAMA_MODEL` (default `gemma4:26b`), `OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`), `OLLAMA_TIMEOUT` (default `600` s). No credentials. |

```python
# src/providers/ollama.py
DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma4:26b"
DEFAULT_TIMEOUT = 600.0

# src/providers/factory.py
PROVIDERS: Mapping[str, Callable[[], ToolModel]] = {
    "bedrock": Bedrock.from_env,
    "ollama": Ollama.from_env,
    "openrouter": OpenRouter.from_env,
}
```

![Ollama models pulled locally](screenshots/8a-ollama-list.png)

![Ollama adapter pointing at the local loopback endpoint and gemma4:26b](screenshots/8b-ollama-adapter-config.png)

![Ollama adapter tool_turn posting the chat request to {base_url}/api/chat](screenshots/8c-ollama-chat-call.png)

![Provider registry selecting the Ollama adapter for --provider ollama](screenshots/8d-provider-registry.png)

---

## 6. Confirmation of Simulated On-Prem Deployment (`B12.json`)

- **Command:** `DISABLE_TRACING=1 uv run --locked python -m src.agents.risk_scoring --provider ollama examples/risk_scoring/B12.json`
- **Model loaded at run time:** `ollama ps` shows `gemma4:26b` on `100% GPU` via the `mlx` runner. The run made no AWS or other external API calls.
- **Result:** It passed schema and evidence validation, and its final score matches the AWS run. Two more timed runs produced identical scenarios and totals.
- **Latency:** 91–109 s end to end, with the model already warm. The AWS container ran in 20 s.
  - Per-turn breakdown of one run (90.3 s total): the model spent 12.8 s deciding to call `get_records`, then 77.5 s writing the final assessment.
  - That run used 3,775 prompt tokens and 3,110 completion tokens across the two turns.

| Field | AWS (Bedrock `us.openai.gpt-6.2-sol`) | On-prem (Ollama `gemma4:26b`) |
|---|---|---|
| `premises_id` / `as_of` / `rubric` | `B12` / `2026-11-11` / `R1` | `B12` / `2026-11-11` / `R1` |
| `cooking` | `oven_reheat`, 0 pts (`BI0, BA2, BP4, BO8, BI1`) | `oven_reheat`, 0 pts (`BA2, BI1`) |
| `suppression` | `current`, 0 pts | `current`, 0 pts (`BS1, BT2`) |
| `exhaust` | `current`, 0 pts | `current`, 0 pts (`BH1`) |
| `losses` | `zero`, 0 pts | `zero`, 0 pts (`BL0, BL1`) |
| `possible_totals` | `[0]` | `[0]` |

**Differences in output quality:**
- **Same decisions.** Both models picked the same category for every factor and arrived at the same R1 total. Gemma also correctly ignored Suite A's fryer and scored Suite B's electric deck ovens.
- **Thinner grounding.** Gemma cited 2 records for the cooking finding, while Bedrock cited 5 and cross-checked the inspection, appliance schedule, permit, and occupancy records. Gemma's suppression reason rests on the ovens' thermal-cutoff test. That is valid for an oven-only kitchen but shallower than Bedrock's reasoning.
- **Schema reliability depends on model size.** The 3–4B open-weight models could not follow the structured output contract at all. A 26B model was the practical minimum for this agent.

![On-prem risk scoring output for B12 (possible_totals: [0])](screenshots/7.png)

![ollama ps — gemma4:26b loaded on the local GPU for the run](screenshots/7a.png)

---

## 7. Deployment, Networking, and Access Control Documentation

### 7.1 IAM Access Controls & Least-Privilege Justification
1. **Separation of Execution Role vs. Task Role:**
   - The container process only receives temporary credentials for `cohort2-team_devang-underwriting-scoring-task` via the ECS task metadata endpoint—no static AWS access keys are baked into the image or passed via environment variables.
   - Even if the Python application were compromised, it cannot pull/push ECR images, modify CloudWatch logs, or read other AWS services.
2. **Task Role (`cohort2-team_devang-underwriting-scoring-task`):**
   - Grants **only** `bedrock:InvokeModel` and `s3:PutObject`. There is no `bedrock:*`, no streaming, training, or management actions, and no DynamoDB or IAM access.
   - S3 access is write-only and limited to one prefix: `arn:aws:s3:::cohort2-team-devang-underwriting-assessments/risk-scoring/*`. The task cannot read, list, or delete objects, or write anywhere outside that prefix. Each run writes a new, timestamped key.
   - Scoped to a single cross-region inference profile ARN (`arn:aws:bedrock:us-east-1:104005345381:inference-profile/us.openai.gpt-6.2-sol`).
   - Underlying foundation model ARNs are restricted to `openai.gpt-6.2-sol` in the three US routing regions (`us-east-1`, `us-east-2`, `us-west-2`) and gated by `"Condition": {"ArnEquals": {"bedrock:InferenceProfileArn": "..."}}`, preventing direct un-profiled model calls.
3. **Execution Role (`cohort2-team_devang-underwriting-exec-role`):**
   - `ecr:GetAuthorizationToken` requires `Resource: "*"` per AWS IAM specification (registry-level auth token).
   - Image layer pull actions (`ecr:BatchCheckLayerAvailability`, `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer`) are scoped exclusively to `repository/cohort2-team_devang-underwriting-scoring` (read-only; no push/delete).
   - Logging actions (`logs:CreateLogStream`, `logs:PutLogEvents`) are scoped exclusively to `log-group:/ecs/cohort2-team_devang-underwriting-scoring:log-stream:*` (no `logs:CreateLogGroup` wildcard).

### 7.2 Networking Decisions & Reasoning
- **Why a Dedicated VPC (`vpc-03f82d57d4364a244`) & Private Subnet (`subnet-0635452cbea4a3d17`) with `Public IP: DISABLED`:** Rather than piggybacking on another team's VPC in the shared lab account, a dedicated VPC (`cohort2-team_devang-underwriting-vpc`) isolates network boundaries cleanly. Because the risk-scoring agent is a one-shot batch worker that never serves inbound HTTP requests, placing the Fargate task in private subnet `cohort2-team_devang-underwriting-subnet-private1-us-east-1a` (`10.0.128.0/20`) with no public IP (`10.0.130.102` private only) removes all direct internet ingress surface.
- **Why NAT Gateway (`nat-0352209869ee5de1c`) + S3 Gateway Endpoint (`vpce-067a57d9597c5db3c`):** Even with zero inbound traffic, the Fargate task must initiate outbound HTTPS (`TCP 443`) connections to Amazon ECR (image auth/pull), CloudWatch Logs, and Amazon Bedrock (`us.openai.gpt-6.2-sol`). Routing the private subnet (`rtb-04687815bfb025843`) through a NAT Gateway in the public subnet provides one-way outbound connectivity while blocking unsolicited internet ingress; the free S3 Gateway endpoint keeps ECR layer downloads and the assessment uploads (Section 9) on the AWS backbone, so neither is billed as NAT data processing. *(In a stricter production enterprise VPC, replacing the NAT Gateway with four AWS PrivateLink Interface Endpoints for `ecr.api`, `ecr.dkr`, `logs`, and `bedrock-runtime` eliminates internet egress altogether.)*
- **Why Zero Inbound / TCP 443-Only Outbound Security Group (`sg-0ca5dc4889ea18490`):** AWS Security Groups are stateful, so return traffic for outbound TLS requests is automatically permitted without any inbound rules. Leaving inbound rules empty enforces default-deny ingress, and replacing the default allow-all egress rule with TCP `443` only prevents accidental plaintext or lateral non-HTTPS traffic.

### 7.3 Architectural Changes Between AWS and Simulated On-Prem (Air-Gapped Considerations)

The application code is the same in both deployments. The two differ in where the model runs and in everything around it:

| Concern | AWS deployment | Simulated on-prem deployment |
|---|---|---|
| Model endpoint | Amazon Bedrock `us.openai.gpt-6.2-sol` over HTTPS through a cross-region inference profile | Ollama `gemma4:26b` at `http://127.0.0.1:11434/api/chat` |
| Where case data goes | Leaves the VPC through the NAT Gateway to Bedrock. The `us.` profile may route it to `us-east-1`, `us-east-2`, or `us-west-2`. | Never leaves the host. The loopback bind means it is unreachable even from the LAN. |
| Identity and access | Temporary credentials from the IAM task role, scoped to one inference profile | None. Being on the host is the access control, which makes OS accounts and disk encryption the real controls. |
| Network controls | Private subnet, no public IP, zero inbound rules, TCP 443 egress only | The loopback bind replaces the security group. No egress is required at inference time. |
| Compute | Fargate, 0.5 vCPU / 1 GB, no GPU. Model compute is AWS's problem. | Local Apple M5 GPU with 24 GB unified memory. The team must size, own, and patch it. |
| Packaging and delivery | Docker image built from `python:3.12-slim` and pushed to ECR | Source checkout plus `uv sync --locked`, and model weights from `ollama pull` |
| Logs and traces | CloudWatch Logs through the execution role | Terminal output. Tracing goes to a local Phoenix collector (`127.0.0.1:6006`) or is disabled. |
| Assessment storage | JSON object in a private, SSE-S3-encrypted S3 bucket, written by the task role (`RESULTS_BUCKET` set) | Printed to stdout only (`RESULTS_BUCKET` unset). A real deployment would write to on-prem object storage or a database. |
| Provider selection | `MODEL_PROVIDER=bedrock` (image default) | `--provider ollama` / `MODEL_PROVIDER=ollama` |

**What would break in a real air-gapped environment.** The laptop is not air-gapped: it pulled the model, the Python packages, and Ollama itself from the internet. Inside a true air gap, every step that reached the internet needs an offline substitute:

1. **Container base images and registries.** `python:3.12-slim` and ECR are unreachable. Use an internal registry such as Harbor or Artifactory, seeded with scanned, signed images.
2. **Python dependencies.** `uv sync` cannot reach PyPI. Use a mirrored package index or a pre-built wheelhouse installed offline from the pinned `uv.lock`.
3. **Model weights.** `ollama pull` cannot reach Ollama's registry. Carry the weights in on approved media, verify their checksums, and serve them from an internal model store.
4. **Managed AWS services.** Bedrock, STS/IAM, CloudWatch, and ECS do not exist inside the boundary. Identity moves to the client's directory and service accounts, logs move to a local SIEM or log stack, and scheduling moves to local Docker, Kubernetes, or systemd.
5. **Hardware sizing.** Bedrock hides GPUs. On-prem, the model's memory footprint (16 GB for `gemma4:26b`) and throughput decide which hardware to buy. Smaller models that fit cheaper hardware failed this agent's schema contract.
6. **Updates and certificates.** Model upgrades, OS and CVE patches, CA certificates, and time sync all require a manual import process instead of automatic downloads.

**Why a client would require this.** Commercial underwriting packets contain insured names and addresses, inspection reports, and loss history. A client may be bound by data-residency regulation, contracts that forbid third-party model processors, or internal policy that no policyholder data reaches an external AI API. With in-boundary hosting, the client can show auditors that the data never left infrastructure they control. The cost is that they take on the model operations a managed service otherwise handles.

---

## 8. Cost, Complexity, and Output-Quality Comparison & Recommendation

| Dimension | AWS (ECS Fargate + Bedrock) | Simulated on-prem (Ollama `gemma4:26b`) |
|---|---|---|
| **Compute cost** | Fargate us-east-1: $0.04048 per vCPU-hour and $0.004445 per GB-hour, so 0.5 vCPU + 1 GB ≈ $0.025/hour. A 20 s scoring run is billed at the 1-minute minimum, about $0.0004 per case. | No per-run charge. Requires an owned GPU host with at least 16 GB GPU or unified memory for the model, plus power and depreciation. |
| **Model cost** | Pay per token on the `us.` profile: about $2.20 per 1M input tokens and $11.00 per 1M output tokens (third-party-reported rates). Applying those rates to the on-prem run's token counts (3,775 in, 3,110 out) gives roughly $0.04 per case, scaling linearly with volume. | Zero marginal cost per token. Capacity is capped by the hardware. |
| **Fixed network cost** | The NAT Gateway is the largest standing cost at $0.045/hour (about $32.85/month for 730 hours) plus $0.045/GB processed. VPC interface endpoints would replace it at a similar hourly cost. | None at inference time. |
| **Latency (B12)** | 20 s container execution, including the Bedrock calls | 91–109 s on an Apple M5 GPU, about 5× slower |
| **Setup complexity** | Higher at the start: two IAM roles, ECR, ECS cluster, task definition, VPC, subnets, NAT, endpoint, security group. After that, AWS operates it. | Lower at the start: install Ollama, pull the model, set one flag. A production version needs GPU servers, offline mirrors, patching, monitoring, and model upgrades owned by the team. |
| **Access control** | Fine-grained, auditable IAM: one action on one inference profile. CloudTrail-ready. | Host-level only. Needs OS hardening and a service account, plus an authenticating proxy if exposed beyond loopback. |
| **Output quality on B12** | Correct (`[0]`), with richer cross-checked citations (5 records for cooking). | Correct (`[0]`) with the same categories, but thinner citations. 3–4B models failed the schema entirely. |
| **Scalability** | Run more tasks in parallel. Bedrock absorbs the load. | Bounded by local GPU memory and throughput. One model instance at a time per host. |
| **Data residency** | Data leaves the VPC to Bedrock. The cross-region `us.` profile can process it in three US regions. | Data stays on the host. |

**Recommendations:**

- **Client with strict data-residency or no-third-party-processing requirements: deploy on-prem with Ollama or another private inference server.**
  - Run `gemma4:26b` or larger on a dedicated GPU server inside the client's network, bound to an internal interface behind authentication rather than loopback.
  - Supply images, wheels, and model weights from internal mirrors.
  - Keep the Python rubric and evidence-ID checks as the safety net, since they caught every malformed answer from the smaller models.
  - Route to human review any assessment whose citations are thinner than the rubric expects.
  - Accept that the team now owns hardware sizing, patching, and model upgrades.
  - If the client accepts a single AWS region but not a third-party API, there is a middle option: in-region Bedrock with a single-region model ID instead of the cross-region `us.` profile, plus PrivateLink endpoints instead of the NAT Gateway.
- **Client without residency constraints: deploy on AWS.**
  - It produced the better-grounded assessment about 5× faster (20 s vs 91–109 s) and needs no GPU hardware.
  - Costs scale with volume, with no idle model capacity.
  - Access is enforced and auditable through IAM, with logs in CloudWatch.
  - The least-privilege roles and the private, ingress-free networking documented above already meet a standard commercial security bar.

---

## 9. Persisting Assessments to Amazon S3

The first deployment wrote each assessment only to CloudWatch Logs, which are hard to query and eventually expire. The task now also saves every assessment as a JSON object in S3. The scoring logic is unchanged.

**Code change.**
- `src/providers/s3_results.py` adds `S3AssessmentStore`, which uploads the `Assessment` with `PutObject` (`ContentType: application/json`) and returns its `s3://` URI.
- The upload is opt-in. It runs only when `RESULTS_BUCKET` is set, so local and on-prem (Ollama) runs behave exactly as before.
- Object keys follow `<prefix>/<premises_id>/<as_of>/<UTC timestamp>.json`, with the prefix defaulting to `risk-scoring`. A re-run never overwrites an earlier assessment.
- The JSON is still printed to stdout. The URI goes to stderr. A failed upload exits with status 1, so ECS reports the task as failed instead of silently losing the result.
- Unit tests use a fake `put_object` client and cover the bucket, key, body, content type, configuration, and upload-error paths. The design is recorded in `docs/assessment-storage.md`.

**Bucket: `cohort2-team-devang-underwriting-assessments` (`us-east-1`).**
- S3 bucket names cannot contain underscores, so the team prefix uses `team-devang` instead of `team_devang`.
- Block all public access is on, ACLs are disabled, and default encryption is SSE-S3. With SSE-S3, the task role needs no KMS permissions.
- The only new IAM permission is the `WriteAssessments` statement in Section 1a.
- No networking change was needed. Uploads leave the private subnet through the existing S3 Gateway Endpoint (`vpce-067a57d9597c5db3c`) on TCP 443, which the security group already allows.

![S3 bucket — Block all public access On](screenshots/9a-s3-block-public-access.png)

![S3 bucket — Default encryption SSE-S3](screenshots/9b-s3-default-encryption.png)

**Image and task definition.**
- New image: `104005345381.dkr.ecr.us-east-1.amazonaws.com/cohort2-team_devang-underwriting-scoring:risk-scoring-20261209-204636` (`sha256:52c5255736f95941b3c42d896b05c12fe486d0ae725de8b4f27505513e9737c1`). It was built from the same `Dockerfile.risk-scoring`. Only the changed application layers were pushed.
- Task definition `cohort2-team_devang-underwriting-scoring:2` uses the new image and adds the environment variable `RESULTS_BUCKET=cohort2-team-devang-underwriting-assessments`. The task role, execution role, size (`0.5 vCPU`, `1 GB`), and logging are unchanged from revision 1.

![Terminal output of ECR login, docker build, and docker push for the new image](screenshots/9c-ecr-push-s3-image.png)

![Task definition revision 2 — same task and execution roles](screenshots/9d-taskdef-rev2.png)

**Run and verification (`B12.json`).**
- **Task ID:** `4061a6af13614428a0ea23de18740a42` (revision `:2`). Same private subnet, security group, and no public IP as Section 3.
- **Runtime:** Image pull 4 s, container execution 20 s, container exit code `0`.
- **Logs:** `Saved assessment to s3://cohort2-team-devang-underwriting-assessments/risk-scoring/B12/2026-11-11/20261209T205355Z.json`, followed by the assessment with `possible_totals: [0]`.
- **S3 object:** `risk-scoring/B12/2026-11-11/20261209T205355Z.json`, 2,405 bytes, `application/json`, encrypted with SSE-S3 (`AES256`).
- **Result:** All four factor categories match the Section 3 run: `oven_reheat`, `current`, `current`, `zero`. `possible_totals` is `[0]`.

![ECS task on revision 2 — Stopped after a 20 s run](screenshots/9e-task-rev2-overview.png)

![Task logs — Saved assessment to S3 URI](screenshots/9f-task-rev2-logs-saved.png)

![Task logs — possible_totals: [0]](screenshots/9g-task-rev2-logs-totals.png)

![S3 object listing under risk-scoring/B12/2026-11-11/](screenshots/9h-s3-object-list.png)

![Stored assessment JSON opened from S3](screenshots/9i-s3-object-content.png)

**Cost.** S3 adds almost nothing at this volume. Each run is one `PutObject` request (about $0.005 per 1,000 requests) and about 2.4 KB of S3 Standard storage (about $0.023 per GB-month). The gateway endpoint is free and keeps the upload off the NAT Gateway's per-GB charge.
