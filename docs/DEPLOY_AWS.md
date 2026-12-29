# Deploying Atlas on AWS (ECS Fargate)

Region `ap-southeast-2`. One image, one ECS service: **api** (behind an ALB). Ingestion runs as one-off `atlas-worker` tasks started by the API (see section 12).
Replace `<ACCOUNT_ID>`, `<VPC_ID>`, subnet and security-group IDs with your own. Never put secret values in git.

## 0. Prerequisites
- AWS CLI signed in with admin-level access (`aws sts get-caller-identity` works).
- Docker installed (only needed for a manual first push).
- The repo is on GitHub (`main` branch).

## 1. Container registry
```
aws ecr create-repository --repository-name atlas-rag --region ap-southeast-2
```

## 2. Secrets (Secrets Manager)
Store the DB URL (contains the password) as one secret holding a JSON key (console: Other type of secret -> Plaintext):
```
{ "DATABASE_URL": "<postgres url with sslmode=require>" }
```
In the task definition the secret is then referenced with the key suffix:
`"valueFrom": "<secret ARN>:DATABASE_URL::"`
Non-secret settings go straight into the task definition (step 5).

## 3. IAM roles
**a) Task execution role** `atlasEcsExecutionRole`: attach `AmazonECSTaskExecutionRolePolicy` + permission `secretsmanager:GetSecretValue` on `atlas/*`.

**b) Task role** `atlasTaskRole` (trust: `ecs-tasks.amazonaws.com`) — what the app itself may do. Least privilege:
- `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream` on the Titan embed and Nova Lite models (the second one lets the chat answer stream; without it the app logs a warning and falls back to a normal, non-streamed call)
- `s3:PutObject`, `s3:GetObject`, `s3:HeadObject` on `arn:aws:s3:::atlas-rag-s3-bucket/*`
- `cognito-idp:AdminCreateUser, AdminAddUserToGroup, AdminDisableUser, AdminEnableUser, AdminUserGlobalSignOut, AdminDeleteUser` on the user pool ARN

Because of this role, **do not set AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY** in AWS — boto3 uses the role automatically.

**c) GitHub deploy identity.** Preferred where available: a GitHub OIDC provider (`token.actions.githubusercontent.com`) plus a role trusted only for `repo:<org>/<repo>:ref:refs/heads/main`, used via `role-to-assume` in the workflow. Our account type ("new AWS experience") does not offer identity providers without irreversibly activating advanced features, so we use an **IAM user `atlas-github-deploy`** with only ECR push + `ecs:UpdateService` on `service/atlas/*`, and store its access key as GitHub secrets `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (workflow uses them). Rotate that key every few months.

## 4. Network
- Use the same VPC as RDS. Create security groups:
  - `atlas-alb-sg`: inbound 443 (and 80 to redirect) from anywhere.
  - `atlas-task-sg`: inbound 8000 **only from** `atlas-alb-sg`; outbound all.
- On the **RDS security group** add inbound 5432 from `atlas-task-sg`. Ideally make RDS non-public afterwards.
- Tasks need internet/AWS-API access: run in private subnets with a NAT gateway (or VPC endpoints for Bedrock, S3, Cognito, ECR, Secrets Manager, Logs), or public subnets with a public IP for a cheap start.

## 5. ECS cluster, log group, task definitions
```
aws ecs create-cluster --cluster-name atlas
aws logs create-log-group --log-group-name /ecs/atlas
```
Task definition **atlas-api** (Fargate, 0.5 vCPU / 1 GB, awsvpc), container `api`, image `<ACCOUNT_ID>.dkr.ecr.ap-southeast-2.amazonaws.com/atlas-rag:latest`, port 8000, execution role + task role from step 3, logs to `/ecs/atlas`.

Environment (plain): `AWS_REGION=ap-southeast-2`, `S3_BUCKET=atlas-rag-s3-bucket`, `BEDROCK_EMBED_MODEL`, `BEDROCK_CHAT_MODEL`, `EMBED_DIM=1024`, `AUTH_MODE=cognito`, `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID`, `COGNITO_REGION=ap-southeast-2`, `INVITE_SHOW_PASSWORD=false`, `MAX_UPLOAD_MB=10`.
Secrets: `DATABASE_URL` -> `atlas/DATABASE_URL`.

Task definition **atlas-worker**: same image/env/roles, container `worker`, `command: ["python","-m","worker.ingest"]`, no port.

> `AUTH_MODE` must be `cognito` in AWS. `dev` mode trusts request headers and would be wide open.

## 6. Load balancer + HTTPS
1. Request an ACM certificate for your domain (`app.example.com`), validate via DNS.
2. Create an ALB (internet-facing, `atlas-alb-sg`, public subnets), target group type **ip**, port 8000, health check path `/health`.
3. HTTPS:443 listener with the ACM cert -> target group; HTTP:80 -> redirect to 443.
4. Route 53 record `app.example.com` -> ALB (alias).
5. Set the ALB idle timeout to 120 s (chat can take several seconds).

## 7. Run migrations (one-off task, before first start and on schema changes)
```
aws ecs run-task --cluster atlas --launch-type FARGATE --task-definition atlas-api \
  --network-configuration "awsvpcConfiguration={subnets=[<SUBNET>],securityGroups=[<TASK_SG>],assignPublicIp=DISABLED}" \
  --overrides '{"containerOverrides":[{"name":"api","command":["python","scripts/migrate.py"]}]}'
```
(Migrations are already applied to the current RDS, so the first run is a no-op.)

## 8. Create the services
```
aws ecs create-service --cluster atlas --service-name atlas-api --task-definition atlas-api --desired-count 2 \
  --launch-type FARGATE --network-configuration "awsvpcConfiguration={subnets=[<SUBNETS>],securityGroups=[<TASK_SG>]}" \
  --load-balancers targetGroupArn=<TG_ARN>,containerName=api,containerPort=8000

aws ecs create-service --cluster atlas --service-name atlas-worker --task-definition atlas-worker --desired-count 1 \
  --launch-type FARGATE --network-configuration "awsvpcConfiguration={subnets=[<SUBNETS>],securityGroups=[<TASK_SG>]}"
```
The service names must match `API_SERVICE` / `WORKER_SERVICE` in `.github/workflows/deploy.yml`.

## 9. First image
Either push to `main` (GitHub Action builds and deploys) or manually:
```
aws ecr get-login-password | docker login --username AWS --password-stdin <ACCOUNT_ID>.dkr.ecr.ap-southeast-2.amazonaws.com
docker build -t <ACCOUNT_ID>.dkr.ecr.ap-southeast-2.amazonaws.com/atlas-rag:latest .
docker push <ACCOUNT_ID>.dkr.ecr.ap-southeast-2.amazonaws.com/atlas-rag:latest
```
(The services need an image to exist before they can start, so do this before or right after step 8.)

## 10. Verify
- `https://app.example.com/health` -> ok; UI at `/`, API docs at `/scalar`.
- Sign in as the super admin; upload a document; confirm it goes `uploaded` -> `ready` (worker logs in CloudWatch `/ecs/atlas`).
- `aws ecs describe-services --cluster atlas --services atlas-api atlas-worker` shows running count = desired.

## 11. Afterwards (recommended)
- Cognito: SES for invite emails (default sender ~50/day).
- Alarms: ALB 5xx, ECS CPU/memory, worker running count, RDS connections.
- API autoscaling on CPU/request count; worker autoscaling on count of `uploaded` documents.
- Make RDS private, enable automated backups, consider RDS Proxy as task count grows.
- AWS WAF on the ALB; rate limiting (not implemented in the app yet).
- Costs to expect: Fargate tasks, ALB, NAT gateway (largest fixed cost if used), RDS, Bedrock usage.

## 12. On-demand ingestion (one Fargate task per upload) — replaces the always-on worker
Flow: upload -> API saves file + row (`uploaded`) -> API calls `ecs:RunTask` on the `atlas-worker` task definition with
`python -m worker.ingest --doc <id> --only-uploaded` -> task ingests that document and exits (billed per second).
A schedule runs `python -m worker.ingest --once` every 15 min as a safety net (failed launches, crashed tasks).
It reuses the existing subnets, security group and image, so no new networking or RDS rule is needed.
The feature is OFF until the `INGEST_RUN_*` env vars are set on `atlas-api`, so deploy the code first.

**a) API task role (`atlasTaskRole`)** — add:
- `ecs:RunTask` on `arn:aws:ecs:<region>:<account>:task-definition/atlas-worker:*` (condition `ArnEquals ecs:cluster` = the cluster ARN)
- `iam:PassRole` on `atlasEcsExecutionRole` and `atlasTaskRole` (condition `iam:PassedToService = ecs-tasks.amazonaws.com`)

**b) `atlas-api` task definition** — new revision with env vars:
`INGEST_RUN_CLUSTER=atlas`, `INGEST_RUN_TASKDEF=atlas-worker`, `INGEST_RUN_CONTAINER=worker`,
`INGEST_RUN_SUBNETS=<subnet-a>,<subnet-b>`, `INGEST_RUN_SECURITY_GROUPS=<task-sg>`, `INGEST_RUN_PUBLIC_IP=true` (public subnets, no NAT).
Update the `atlas-api` service to the new revision.

**c) Safety-net schedule (EventBridge Scheduler)** — rate(15 minutes), target ECS `RunTask` on cluster `atlas`,
task definition `atlas-worker`, Fargate, same subnets/security group, public IP enabled, container override command
`["python","-m","worker.ingest","--once"]`. Scheduler needs a role with `ecs:RunTask` + `iam:PassRole` (same two roles as above).

**d) Verify, then retire the poller.** Upload a file: a new `atlas-worker` task appears under ECS -> Tasks, logs to
`/ecs/atlas` (`worker/worker/<task-id>`), document goes `uploaded` -> `ready`. Then set the `atlas-worker` SERVICE desired
count to 0 to prove it works on its own, and finally delete the SERVICE (the deploy workflow no longer references it).
KEEP the `atlas-worker` TASK DEFINITION: the API starts every one-off task from it, and each task pulls `:latest` when it starts.

Notes: each upload = one task start (~30-60 s before ingestion begins). Many simultaneous uploads start many tasks; if
Fargate vCPU quota or Bedrock throttling refuses some, the safety-net schedule finishes them. Local dev is unchanged: leave
`INGEST_RUN_*` empty and run `python -m worker.ingest`.
