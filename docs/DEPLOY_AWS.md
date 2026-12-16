# Deploying on AWS

The agent is a Python CLI/REPL plus a small read-only web page (the live architecture view). It has **no inbound API and no login of its own**,
so the AWS designs below put it in a private network and reach it with AWS Systems Manager (SSM) or ECS Exec: no open ports, no SSH keys.
For a multi-user service you would wrap `CRMAgent.handle` in an API behind SSO (see README §9); that is not built here.

| | **A. EC2 (CloudFormation)** | **B. ECS Fargate (containers)** |
|---|---|---|
| Best for | fastest way to get a working environment; one team | container pipeline you already run; no hosts to patch |
| You get | 1 instance, `crm-agent` command, live view as a systemd service, SSM access, encrypted disk, IMDSv2 | 1 Fargate task running the live view; chat via ECS Exec in the same container |
| Artifacts | [`deploy/aws/ec2.yaml`](../deploy/aws/ec2.yaml) | [`Dockerfile`](../Dockerfile), [`deploy/aws/ecs-task-definition.json`](../deploy/aws/ecs-task-definition.json), IAM JSONs |
| LLM auth | instance role (Bedrock) | task role (Bedrock) |

> **What I verified and what I did not.** I could not deploy to an AWS account from the build environment. The CloudFormation template passes `cfn-lint`;
> its user-data script is syntax-checked with `bash -n` and the config it writes is loaded by the real config loader; the ECS task definition's field names are checked
> against the AWS CLI's own task-definition skeleton; all of this runs in the test suite (`tests/test_deploy_artifacts.py`). The Bedrock IAM action name and model-id format come from the
> provider's Amazon Bedrock documentation. First deployment is therefore an integration test — run `crm-agent config --test-llm` early.

## 0. Prerequisites (both options)

* AWS CLI v2 and the **Session Manager plugin** (`aws --version`, `session-manager-plugin --version`), credentials with rights to create IAM roles and the resources used.
* A VPC and **private subnet(s) with outbound internet** (NAT gateway) — or VPC endpoints for SSM/ECR/Logs/Bedrock plus your own package mirror.
* For Bedrock: **model access enabled** for the model you want, in the region you will use (Bedrock console → Model access), and that model's id.
* This repository pushed to a git host the instance/CI can read (option A clones it; option B builds the image from it).

## 1. Connecting the LLM on AWS

The agent has three LLM modes (`llm.provider`): `offline` (no LLM), `anthropic` (direct API, key required) and **`bedrock`** (Amazon Bedrock). On AWS use `bedrock`:
no API key exists anywhere; boto3 resolves credentials from the **instance profile / ECS task role** (also SSO, a named profile, or env keys when you run elsewhere).

```toml
# deploy/aws/crm_agent.aws.toml  (see also crm_agent.example.toml for every option)
[llm]
provider = "bedrock"
model = "anthropic.<model-id>"      # the id Bedrock shows for your enabled model (provider prefix included)
timeout_s = 60
max_retries = 3

[llm.bedrock]
region = "us-east-1"                # a region where the Bedrock endpoint AND your model are available
```

| Step | Detail |
|---|---|
| 1. Enable the model | Bedrock console → Model access → request/enable it in your region. Without this every call returns an access error and the agent degrades to offline behaviour, saying so in its notes. |
| 2. IAM | The role needs `bedrock-mantle:CreateInference` on the allowed model ARNs ([`iam-bedrock-invoke-policy.json`](../deploy/aws/iam-bedrock-invoke-policy.json)). The Bedrock docs do not give a resource ARN pattern for it, so the shipped policies use `"Resource": "*"` — **narrow it** to your model ARNs (the ARN appears in the AccessDenied message / CloudTrail once you have tried a call). |
| 3. Install the AWS extra | `pip install ".[aws]"` (adds boto3/botocore; the Docker image already includes it). |
| 4. Verify | `crm-agent config` (what was picked up, and from where) then `crm-agent config --test-llm` (one tiny billed request: reports `OK` or the exact failure). |

Gotchas: if `AWS_BEARER_TOKEN_BEDROCK` is set in the environment it takes priority over the role (per the provider docs) — unset it on EC2/ECS. Region comes from `CRM_AWS_REGION`,
else `[llm.bedrock].region`, else `AWS_REGION`, else `AWS_DEFAULT_REGION`. `auto` mode never selects Bedrock implicitly; set the provider explicitly.

**Alternative — direct API key on AWS:** store the key in Secrets Manager, map it into the container as `ANTHROPIC_API_KEY` (ECS `secrets`, below), set `CRM_LLM=anthropic` and `CRM_LLM_MODEL`.
The config file may name the variable (`api_key_env`) or a mounted file (`api_key_file`) but a literal key in the file is rejected by the loader.

## 2. Option A — one EC2 instance

```bash
aws cloudformation deploy \
  --region us-east-1 --stack-name crm-agent \
  --template-file deploy/aws/ec2.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
      VpcId=vpc-0123456789abcdef0 SubnetId=subnet-0123456789abcdef0 \
      RepoUrl=https://github.com/<OWNER>/<REPO>.git RepoRef=main \
      LlmProvider=offline
# with the LLM:   LlmProvider=bedrock ModelId=anthropic.<model-id>   [BedrockResourceArns=<arn1>,<arn2>]
```

The stack waits (up to 20 min) for the instance to finish installing and only then reports `CREATE_COMPLETE` (it uses `cfn-signal`; a failed install fails the stack).
It creates: an IAM role (SSM core + optional Bedrock invoke), a security group with **no inbound rules**, an instance with IMDSv2 required and an encrypted gp3 root volume,
and on the instance: a `crm` system user, a venv with the app, `/etc/crm-agent/crm_agent.toml`, data in `/var/lib/crm-agent`, a `crm-agent` wrapper command, and `crm-agent-live.service` (bound to 127.0.0.1).

```bash
aws cloudformation describe-stacks --stack-name crm-agent --region us-east-1 --query "Stacks[0].Outputs" --output table

aws ssm start-session --target i-0123456789abcdef0 --region us-east-1      # shell on the instance (output "StartChat")
crm-agent                                    # the chat
crm-agent config --test-llm                  # verify the LLM connection

# live architecture view on your laptop (output "LiveViewTunnel"), then open http://localhost:8765
aws ssm start-session --target i-0123456789abcdef0 --region us-east-1 \
  --document-name AWS-StartPortForwardingSession --parameters portNumber=8765,localPortNumber=8765
```

Operate: `sudo journalctl -u crm-agent-live -f` · install log `/var/log/cloud-init-output.log` · update:
```bash
sudo -u crm git -C /opt/crm-agent/src pull && sudo -u crm /opt/crm-agent/venv/bin/pip install "/opt/crm-agent/src[aws]" && sudo systemctl restart crm-agent-live
```
Remove everything: `aws cloudformation delete-stack --stack-name crm-agent`.
Private repository? Use a public mirror, or extend the user data to fetch a deploy key from Secrets Manager (grant the role `secretsmanager:GetSecretValue` for that one secret), or build the image (Option B) from CI instead.

## 3. Option B — ECS Fargate

```bash
export AWS_REGION=us-east-1 CLUSTER=crm-agent REPO=crm-agent
export ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export MODEL_ID=anthropic.<model-id> SUBNETS=subnet-aaa,subnet-bbb SG=sg-0123      # SG: no inbound rules

# 1. image (x86_64 to match the task definition)
aws ecr create-repository --repository-name $REPO --image-scanning-configuration scanOnPush=true
aws ecr get-login-password | docker login --username AWS --password-stdin $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com
docker buildx build --platform linux/amd64 -t $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/$REPO:latest --push .

# 2. roles: execution role pulls the image and writes logs; task role calls Bedrock and allows ECS Exec
aws iam create-role --role-name crm-agent-execution --assume-role-policy-document file://deploy/aws/iam-ecs-trust.json
aws iam attach-role-policy --role-name crm-agent-execution --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
aws iam create-role --role-name crm-agent-task --assume-role-policy-document file://deploy/aws/iam-ecs-trust.json
aws iam put-role-policy --role-name crm-agent-task --policy-name crm-agent --policy-document file://deploy/aws/iam-ecs-task-role-policy.json

# 3. logs, cluster, task definition (fill in the placeholders), service
aws logs create-log-group --log-group-name /ecs/crm-agent
aws ecs create-cluster --cluster-name $CLUSTER
sed -e "s/<ACCOUNT_ID>/$ACCOUNT_ID/g" -e "s/<REGION>/$AWS_REGION/g" -e "s/<BEDROCK_MODEL_ID>/$MODEL_ID/g" \
    deploy/aws/ecs-task-definition.json > td.json
aws ecs register-task-definition --cli-input-json file://td.json
aws ecs create-service --cluster $CLUSTER --service-name crm-agent --task-definition crm-agent --desired-count 1 \
  --launch-type FARGATE --enable-execute-command \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SG],assignPublicIp=DISABLED}"
```

Use it — the chat runs *inside the same container* as the live view, so they share `/data/trace.jsonl`:

```bash
TASK=$(aws ecs list-tasks --cluster $CLUSTER --service-name crm-agent --query 'taskArns[0]' --output text)
aws ecs execute-command --cluster $CLUSTER --task $TASK --container crm --interactive --command "python -m crm_agent"
#   inside:  python -m crm_agent config --test-llm      (verifies Bedrock with the task role)

# live view on your laptop via SSM port forwarding to the task, then http://localhost:8765
RUNTIME=$(aws ecs describe-tasks --cluster $CLUSTER --tasks $TASK --query 'tasks[0].containers[?name==`crm`].runtimeId | [0]' --output text)
aws ssm start-session --target ecs:${CLUSTER}_${TASK##*/}_${RUNTIME} \
  --document-name AWS-StartPortForwardingSession --parameters portNumber=8765,localPortNumber=8765
```

* **Config.** The task definition configures the LLM with environment variables. To use the config file instead, put the TOML in an SSM Parameter Store parameter and map it with
  `"secrets": [{"name": "CRM_CONFIG_TOML", "valueFrom": "arn:aws:ssm:<REGION>:<ACCOUNT_ID>:parameter/crm-agent/config"}]` (the execution role needs `ssm:GetParameters`, plus `kms:Decrypt` for a SecureString).
  A direct-API key maps the same way from Secrets Manager: `{"name": "ANTHROPIC_API_KEY", "valueFrom": "<secret ARN>"}` (execution role: `secretsmanager:GetSecretValue`).
* **State.** The container filesystem is ephemeral: sessions, exports and the (regenerable) synthetic DB disappear when the task is replaced. For durable outbox/sessions mount EFS at `/data` with an access point for uid/gid `10001`.
* **Network.** Private subnets with NAT, or VPC endpoints for ECR (api, dkr), S3, CloudWatch Logs, `ssmmessages` and Bedrock. No load balancer is needed (and none should be added without authentication in front).
* **Stop paying:** `aws ecs update-service --cluster $CLUSTER --service crm-agent --desired-count 0`.
* If the exec shell does not show the expected settings, check `python -m crm_agent config`; the image sets `CRM_VAR_DIR=/data`, and you can pass the others inline with `env CRM_LLM=bedrock ... python -m crm_agent`.

## 4. Security checklist

* No inbound rules anywhere; access is IAM-authenticated (SSM / ECS Exec) and logged by AWS.
* IMDSv2 required; EBS encrypted; non-root container user; image scanning on push.
* **No secret in any file**: the config loader rejects a key named `api_key`, or ending in `secret`, `password` or `token`, and tells you to reference an env var or a secret file. Bedrock needs no key at all.
* Least privilege: replace `"Resource": "*"` with your model ARNs; scope SSM/ECS Exec to named principals.
* Data handling: the agent only ever sends the LLM a first name, language, tone and the sized offer (never ids, phone numbers, balances or scores) plus the RM's own typed text; sessions/exports contain customer features, so keep the volume encrypted and set retention. Review the provider's data-protection terms for your use.
* The app itself has no authentication — do not publish port 8765 (the live view shows customer-adjacent events) and do not put a load balancer in front without SSO.

## 5. Observability on AWS

Every plan, tool step, critic decision and re-plan is a JSON line in `trace.jsonl`. On EC2 ship it with the CloudWatch agent (`/var/lib/crm-agent/trace.jsonl`, a `collect_list` file entry),
then query it with Logs Insights, for example:

```
fields @timestamp, tool, ms, summary | filter kind = "step_end" | stats avg(ms), max(ms), count() by tool
fields @timestamp, note | filter kind = "critic"          # relaxations, compliance repairs
```
On ECS, `awslogs` captures the container's stdout/stderr (the live view and startup); to log agent turns centrally, run the agent as a service (README §9) so its trace goes to stdout.
Useful alarms once it is a service: compliance-block rate, LLM fallback rate (planner → rules, writer → templates), p95 turn latency, Bedrock throttling.

## 6. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `error: No AWS region configured` | set `[llm.bedrock].region`, `CRM_AWS_REGION` or `AWS_REGION` |
| `missing package 'botocore'` | install the extra: `pip install ".[aws]"` (Docker image has it) |
| Notes say `LLM planner unavailable (… AccessDenied …)` | role lacks `bedrock-mantle:CreateInference`, or model access is not enabled in that region; the conversation continues in offline mode |
| `LLM test FAILED … Unable to locate credentials` | no instance/task role on the host, or running locally without `aws configure`/SSO/`CRM_AWS_PROFILE` |
| A role is attached but a *different* identity is used | `AWS_BEARER_TOKEN_BEDROCK`, `AWS_ACCESS_KEY_ID` or `AWS_PROFILE` is set in the environment and takes precedence |
| Stack stuck/failed at the instance | read `/var/log/cloud-init-output.log` (SSM into the instance if it is still up); usual causes: no outbound internet from the subnet, repo URL not reachable, `ModelId` missing (the template's rule blocks that) |
| `TargetNotConnected` from `aws ssm start-session` | instance role missing `AmazonSSMManagedInstanceCore`, or no route to the SSM endpoints (NAT / VPC endpoints) |
| ECS Exec `execute-command` fails | service created without `--enable-execute-command`, task role lacks the `ssmmessages:*` actions, or tasks cannot reach `ssmmessages` |
| `error: unknown setting 'llm.xyz'` | the config file is validated strictly — fix the typo; `python -m crm_agent config` shows the effective values |
