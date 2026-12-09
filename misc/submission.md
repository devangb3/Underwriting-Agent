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
    }
  ]
}
```

![Task Role Summary](screenshots/2.png)

![Task Role Inline Policy JSON](screenshots/1b.png)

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
  - S3 Gateway Endpoint: `vpce-067a57d9597c5db3c` (`cohort2-team_devang-underwriting-vpce-s3`, `com.amazonaws.us-east-1.s3`)
- **Security Group:** `sg-0ca5dc4889ea18490` (`cohort2-team_devang-underwriting-scoring-sg`)
  - **Inbound Rules:** **None** (`0` rules — batch scoring task never accepts incoming connections)
  - **Outbound Rules:** **TCP `443` (HTTPS) to `0.0.0.0/0` only** (`sgr-0f54dad74433a7ccb`; default allow-all egress rule revoked so only TLS traffic to ECR, CloudWatch Logs, and Amazon Bedrock is permitted)

![VPC Resource Map — Dedicated VPC, Subnets, Route Tables, IGW, NAT Gateway, and S3 Endpoint](screenshots/6a-vpc-resource-map.png)

![Security Group Inbound Rules — Zero Inbound Allowed](screenshots/6b-sg-inbound.png)

![Security Group Outbound Rules — HTTPS TCP 443 Only](screenshots/6c-sg-outbound.png)

---

## 5. Simulated On-Prem Setup (Ollama & Modified Agent Code)

> **TODO (Part 2):** Add Ollama model pull/list screenshot and code/config showing `src/providers/ollama.py` + `MODEL_PROVIDER=ollama` calling `http://127.0.0.1:11434`.

---

## 6. Confirmation of Simulated On-Prem Deployment (`B12.json`)

> **TODO (Part 2):** Run `examples/risk_scoring/B12.json` against local Ollama and add terminal output screenshot + output quality notes.

---

## 7. Deployment, Networking, and Access Control Documentation

### 7.1 IAM Access Controls & Least-Privilege Justification
1. **Separation of Execution Role vs. Task Role:**
   - The container process only receives temporary credentials for `cohort2-team_devang-underwriting-scoring-task` via the ECS task metadata endpoint—no static AWS access keys are baked into the image or passed via environment variables.
   - Even if the Python application were compromised, it cannot pull/push ECR images, modify CloudWatch logs, or read other AWS services.
2. **Task Role (`cohort2-team_devang-underwriting-scoring-task`):**
   - Grants **only** `bedrock:InvokeModel`—no `bedrock:*`, no streaming/training/management actions, and no S3/DynamoDB/IAM access.
   - Scoped to a single cross-region inference profile ARN (`arn:aws:bedrock:us-east-1:104005345381:inference-profile/us.openai.gpt-6.2-sol`).
   - Underlying foundation model ARNs are restricted to `openai.gpt-6.2-sol` in the three US routing regions (`us-east-1`, `us-east-2`, `us-west-2`) and gated by `"Condition": {"ArnEquals": {"bedrock:InferenceProfileArn": "..."}}`, preventing direct un-profiled model calls.
3. **Execution Role (`cohort2-team_devang-underwriting-exec-role`):**
   - `ecr:GetAuthorizationToken` requires `Resource: "*"` per AWS IAM specification (registry-level auth token).
   - Image layer pull actions (`ecr:BatchCheckLayerAvailability`, `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer`) are scoped exclusively to `repository/cohort2-team_devang-underwriting-scoring` (read-only; no push/delete).
   - Logging actions (`logs:CreateLogStream`, `logs:PutLogEvents`) are scoped exclusively to `log-group:/ecs/cohort2-team_devang-underwriting-scoring:log-stream:*` (no `logs:CreateLogGroup` wildcard).

### 7.2 Networking Decisions & Reasoning
- **Why a Dedicated VPC (`vpc-03f82d57d4364a244`) & Private Subnet (`subnet-0635452cbea4a3d17`) with `Public IP: DISABLED`:** Rather than piggybacking on another team's VPC in the shared lab account, a dedicated VPC (`cohort2-team_devang-underwriting-vpc`) isolates network boundaries cleanly. Because the risk-scoring agent is a one-shot batch worker that never serves inbound HTTP requests, placing the Fargate task in private subnet `cohort2-team_devang-underwriting-subnet-private1-us-east-1a` (`10.0.128.0/20`) with no public IP (`10.0.130.102` private only) removes all direct internet ingress surface.
- **Why NAT Gateway (`nat-0352209869ee5de1c`) + S3 Gateway Endpoint (`vpce-067a57d9597c5db3c`):** Even with zero inbound traffic, the Fargate task must initiate outbound HTTPS (`TCP 443`) connections to Amazon ECR (image auth/pull), CloudWatch Logs, and Amazon Bedrock (`us.openai.gpt-6.2-sol`). Routing the private subnet (`rtb-04687815bfb025843`) through a NAT Gateway in the public subnet provides one-way outbound connectivity while blocking unsolicited internet ingress; the free S3 Gateway endpoint keeps ECR layer downloads on the AWS backbone. *(In a stricter production enterprise VPC, replacing the NAT Gateway with four AWS PrivateLink Interface Endpoints for `ecr.api`, `ecr.dkr`, `logs`, and `bedrock-runtime` eliminates internet egress altogether.)*
- **Why Zero Inbound / TCP 443-Only Outbound Security Group (`sg-0ca5dc4889ea18490`):** AWS Security Groups are stateful, so return traffic for outbound TLS requests is automatically permitted without any inbound rules. Leaving inbound rules empty enforces default-deny ingress, and replacing the default allow-all egress rule with TCP `443` only prevents accidental plaintext or lateral non-HTTPS traffic.

### 7.3 Architectural Changes Between AWS and Simulated On-Prem (Air-Gapped Considerations)

> **TODO (Part 2 → finalize after Ollama run):** Detail how `ModelProvider` swaps from `BedrockProvider` (IAM task role + AWS Bedrock HTTPS endpoint) to `OllamaProvider` (local loopback `127.0.0.1:11434`, zero external API calls), and what breaks in a true air-gapped environment (no public image registries, no PyPI/`uv` downloads, no managed Bedrock/CloudWatch/IAM endpoints, local model weight distribution & GPU sizing).

---

## 8. Cost, Complexity, and Output-Quality Comparison & Recommendation

> **TODO (Part 2 → finalize after Ollama run):** Complete side-by-side table comparing AWS (ECS Fargate + Bedrock `us.openai.gpt-6.2-sol`) vs. Simulated On-Prem (local Ollama) on cost, operational complexity, latency, and `B12.json` output quality, plus concrete recommendations for strict data-residency vs. standard commercial clients.
