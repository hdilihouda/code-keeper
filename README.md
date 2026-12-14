# Code-Keeper

A CI/CD platform for the `crud-master` microservices (a movie catalogue and a billing service behind an API gateway), deployed to two AWS environments, **staging** and **production**.

- **GitLab** runs on AWS EC2 and is deployed with **Ansible** (`ansible-gitlab/`).
- The **infrastructure** (VPC, ECS Fargate, RDS, RabbitMQ, monitoring) is **Terraform**, applied by its own pipeline (`infrastructure/`).
- Each **application** has its own repository and pipeline (`inventory-app/`, `billing-app/`, `api-gateway-app/`).

This repository gathers the five GitLab repositories for review. The pipelines run at http://16.192.251.129:8929/code-keeper

## Contents

1. [Architecture](#1-architecture)
2. [Repositories and pipelines](#2-repositories-and-pipelines)
3. [Tools](#3-tools)
4. [Prerequisites](#4-prerequisites)
5. [Setup](#5-setup)
6. [Usage](#6-usage)
7. [Security](#7-security)
8. [Cost and teardown](#8-cost-and-teardown)
9. [Troubleshooting](#9-troubleshooting)
10. [Known limits](#10-known-limits)

## 1. Architecture

```mermaid
flowchart LR
  dev["Developers"] -->|push / merge request| gl
  subgraph ec2["AWS EC2, deployed with Ansible"]
    gl["GitLab CE"]
    rb["build runner<br/>tags docker, build"]
    rd["deploy runner<br/>tag deploy, protected"]
    gl --> rb
    gl --> rd
  end
  rb -->|push image| ecr[("Amazon ECR")]
  rd -->|Terraform, ECS update| env
  subgraph env["Staging and production (same design, separate VPCs)"]
    alb["Load balancer"] --> gw["api-gateway"]
    gw --> inv["inventory"] --> db[("RDS PostgreSQL")]
    gw --> mq["RabbitMQ"] --> bill["billing"] --> db
  end
  ecr -.->|image pull| env
```

- Users call the **API gateway** through an Application Load Balancer with a Cognito token.
- The gateway forwards `/api/movies` to **inventory-app** and publishes `/api/billing` orders to **RabbitMQ**, which **billing-app** consumes.
- Services run on **ECS Fargate** in private subnets, with auto-scaling, health checks and CloudWatch alarms. See `infrastructure/README.md` for the detailed diagram.

## 2. Repositories and pipelines

| Repository | Content | Pipeline |
|---|---|---|
| `ansible-gitlab` | GitLab and runners playbook, backup and restore, EC2 host in `terraform/` | syntax check, task list, `terraform validate` |
| `infrastructure` | Terraform modules, both environments, IAM in `bootstrap/` and `cicd-iam/` | Terraform stages (below) |
| `inventory-app` | REST API with PostgreSQL | CI and CD |
| `billing-app` | RabbitMQ consumer with PostgreSQL | CI and CD |
| `api-gateway-app` | Gateway, OpenAPI, Postman collection, load test | CI and CD |

### Application pipeline

| Stage | What it does |
|---|---|
| build | installs dependencies, compiles and packages |
| test | unit tests, and integration tests with real PostgreSQL or RabbitMQ |
| scan | Snyk dependencies (blocks on HIGH) and Snyk Code (reports) |
| containerize | builds the image, scans it with Trivy, pushes it to ECR (`main` only) |
| deploy-staging | automatic rolling update in staging |
| approval | manual approval by a Maintainer |
| deploy-production | rolling update in production |

**Zero downtime:** new ECS tasks must pass their health checks before the old ones stop (`minimumHealthyPercent=100`, `maximumPercent=200`). The ECS circuit breaker rolls back a failed deployment.

### Infrastructure pipeline

```mermaid
flowchart LR
  i["init"] --> v["validate"] --> p["plan"] --> s["apply staging"] --> a["manual approval"] --> pr["apply production"]
  d["manual destroy"]
```

Merge requests run `init` and `validate` only, without AWS access. Terraform state is stored in S3 with locking, one state per environment and module.

## 3. Tools

| Tool | Used for | Why |
|---|---|---|
| GitLab CE | code, reviews, pipelines | required, and everything is in one place |
| GitLab Runner | running jobs | tags separate build and deploy jobs |
| Ansible | installing and configuring GitLab | repeatable and idempotent |
| Terraform | GitLab host and both environments | plan before apply, remote state |
| Docker | GitLab, runners, applications, tests | same image everywhere |
| ECS Fargate, ECR, RDS, ALB | running the services | managed, with no application servers to patch |
| pytest, Docker Compose | tests | tests against real services |
| Snyk, Trivy, ECR scanning | security scans | code, dependencies and images |
| Renovate | dependency updates | updates go through merge requests |

## 4. Prerequisites

- An AWS account (region `eu-north-1`).
- AWS CLI 2.32 or newer, Terraform 1.11 or newer (the pipeline uses 1.17.2), Git and Python 3.
- Ansible in a virtual environment:
  ```bash
  python3 -m venv ~/ansible-venv
  ~/ansible-venv/bin/pip install -r ansible-gitlab/requirements.txt
  ```
- An SSH key in `~/.ssh/gitlab-ec2`. For an existing server, copy the original key. For a new one: `ssh-keygen -t ed25519 -f ~/.ssh/gitlab-ec2`
- A Snyk token and an email address for alarms.

## 5. Setup

### Sign in to AWS

```bash
aws login --region eu-north-1
eval "$(aws configure export-credentials --format env)"
```

These are temporary administrator credentials. **Do not run the Ansible playbook with them**, because it copies the AWS keys in your terminal into GitLab.

### First installation in a new account

1. **State bucket:** create a versioned S3 bucket named `code-keeper-tfstate-<account-id>`, and set that name in the `backend.hcl`, `common.tfvars`, `bootstrap/variables.tf` and `cicd-iam/versions.tf` files.
2. **Pipeline user:**
   ```bash
   aws iam create-user --user-name gitlab-ci-terraform
   cd infrastructure/bootstrap
   terraform init -backend-config=../environments/production/backend.hcl \
     -backend-config=key=bootstrap/terraform.tfstate
   terraform apply
   ```
3. **GitLab server:**
   ```bash
   cd ansible-gitlab/terraform
   terraform init -backend-config=backend.hcl
   terraform apply
   ```
4. **GitLab and runners:** open a new terminal, export the access key of `gitlab-ci-terraform` (not the administrator), `TF_VAR_alert_email`, `ECR_REGISTRY` and `SNYK_TOKEN`, then:
   ```bash
   cd ansible-gitlab
   ~/ansible-venv/bin/ansible-playbook -i inventory.ec2.ini deploy-gitlab.yml \
     -e gitlab_protected_branch_push_level=40
   ```
   Level 40 allows the first push. Run the playbook again without that option afterwards to lock `main`.
5. **Code:** push each folder to its GitLab project (`git subtree split --prefix=<folder>`).
6. **Environments:** run the `infrastructure` pipeline.
7. **Application users:** apply `infrastructure/cicd-iam`, then store its keys in GitLab (see `infrastructure/cicd-iam/README.md`).
8. **Renovate:** in each project, add the `RENOVATE_TOKEN` variable and a pipeline schedule with `RENOVATE=true`.

## 6. Usage

### Start an existing installation

Start the server in **EC2 → Instances**, then allow your network:

```bash
cd ansible-gitlab/terraform
IP=$(curl -4 -s https://checkip.amazonaws.com)
terraform init -backend-config=backend.hcl
terraform apply -var "allowed_cidrs=[\"${IP%.*}.0/24\"]"
```

GitLab needs about 5 minutes to start.

### Change the code

In a clone of the GitLab project:

```bash
git switch -c my-change
git commit -am "Describe the change"
git push -u origin my-change
```

1. Open a merge request to `main`. The pipeline must pass, and a teammate reviews and merges it.
2. The pipeline on `main` pushes the image and deploys to staging.
3. Test staging, then approve production.

Infrastructure changes follow the same path: plan, apply to staging, approval, apply to production.

## 7. Security

| Control | How |
|---|---|
| Protected `main` | no direct or force push; merge requests need a green pipeline and resolved discussions |
| Restricted deployments | deploy and apply jobs run only on protected `main`, on the protected runner |
| No credentials in code | masked and protected GitLab variables; application passwords in AWS Secrets Manager |
| Least privilege | a limited user for Terraform, separate users for image push and for each environment's deployment, one IAM role per service |
| Scanning | Snyk, Trivy (blocks fixable HIGH and CRITICAL), ECR basic scanning |
| Updates | Renovate opens merge requests that go through CI and review |
| Network | GitLab uses plain HTTP, so only the team's networks are allowed, never `0.0.0.0/0` |

## 8. Cost and teardown

The GitLab server and both environments cost credits while they run.

- **Destroy the environments:** run `destroy:production` and `destroy:staging` in the `infrastructure` pipeline. Database data and images are lost.
- **Stop GitLab:** stop the EC2 instance. Its data is kept, and the disk and IP still cost a little.
- **Delete everything:** `ansible-gitlab/scripts/down.sh` backs up GitLab, then destroys the environments and the server. It asks for confirmation.

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| GitLab times out | check that the instance is running and your network is allowed (section 6) |
| GitLab shows 502 | wait a few minutes while it starts |
| Instance type not eligible for Free Tier | use `m7i-flex.large` |
| Inspector is refused | set `enhanced_scanning = false` (basic scanning) |
| Load balancer creation is denied | the Terraform user needs `ec2:ValidateSecurityGroupQuotasForInterface` |
| `scan-dependencies` fails | check the `SNYK_TOKEN` variable, then read the report |
| A job stays pending | check that a runner with the job's tags is online |

## 10. Known limits

- GitLab has no HTTPS or domain name.
- The pipelines use long-lived access keys. Short-lived credentials (OIDC) would be better.
- GitLab CE has no required approvals, so the team rule is that authors don't merge their own requests.
- Infrastructure scanning (`tfsec`) and cost estimates (Infracost) are not included.