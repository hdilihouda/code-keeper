# Code-Keeper

A complete CI/CD platform for the `crud-master` microservices (a movie
catalogue and a billing service behind an API gateway), deployed to two AWS
environments, **staging** and **production**, with security, automation and
reliability at every step.

- **GitLab** runs on AWS EC2, deployed with **Ansible** (`ansible-gitlab/`).
- The **infrastructure** (VPC, ECS Fargate, RDS, RabbitMQ, monitoring) is
  **Terraform**, applied by its own pipeline (`infrastructure/`).
- Each **application** has its own repository and CI/CD pipeline: build, test,
  scan, containerize, deploy to staging, manual approval, zero-downtime deploy
  to production (`inventory-app/`, `billing-app/`, `api-gateway-app/`).

This repository gathers the five GitLab repositories in one place for reading
and review. The pipelines run in GitLab:
**http://16.192.0.143:8929/code-keeper**

## Contents

1. [Architecture](#1-architecture)
2. [Repositories and pipelines](#2-repositories-and-pipelines)
3. [Tools and why we chose them](#3-tools-and-why-we-chose-them)
4. [Prerequisites](#4-prerequisites)
5. [Setup: `up.sh`](#5-setup-upsh)
6. [Usage](#6-usage)
7. [Security](#7-security)
8. [Cost and teardown: `down.sh`](#8-cost-and-teardown-downsh)
9. [Troubleshooting](#9-troubleshooting)
10. [Status and known limits](#10-status-and-known-limits)
- [Appendix A: Audit demo](#appendix-a-audit-demo)
- [Appendix B: Role play questions and answers](#appendix-b-role-play-questions-and-answers)
- [Appendix C: Task list](#appendix-c-task-list)

## 1. Architecture

```mermaid
flowchart LR
  dev["Developer<br/>(Aymen, Houda)"] -->|git push / merge request| gl

  subgraph ec2["AWS EC2 (deployed with Ansible)"]
    gl["GitLab CE 19.6.1<br/>group code-keeper, protected main"]
    rb["docker-build-runner<br/>tags docker, build (DinD)"]
    rd["docker-deploy-runner<br/>tag deploy, protected branches only"]
    gl --> rb
    gl --> rd
  end

  rb -->|build, test, scan,<br/>push image| ecr[("Amazon ECR")]
  rd -->|terraform apply,<br/>ECS rolling update| aws

  subgraph aws["AWS, two identical environments"]
    subgraph stg["staging (VPC 10.10.0.0/16)"]
      s_alb["ALB"] --> s_gw["api-gateway"] --> s_inv["inventory"]
      s_gw --> s_mq["RabbitMQ"] --> s_bill["billing"]
      s_inv --> s_db[("RDS PostgreSQL")]
      s_bill --> s_db
    end
    subgraph prd["production (VPC 10.20.0.0/16)"]
      p_alb["ALB"] --> p_gw["api-gateway"] --> p_inv["inventory"]
      p_gw --> p_mq["RabbitMQ"] --> p_bill["billing"]
      p_inv --> p_db[("RDS PostgreSQL")]
      p_bill --> p_db
    end
  end
  ecr -.->|image pull| stg
  ecr -.->|image pull| prd
```

- Users call the **API gateway** through an Application Load Balancer with a
  Cognito JWT. The gateway proxies `/api/movies` to **inventory-app** and
  publishes `/api/billing` orders to **RabbitMQ**, consumed by **billing-app**.
- Every service runs on **ECS Fargate** in private subnets, with auto-scaling,
  health checks and CloudWatch alarms. The full per-environment diagram is in
  `infrastructure/README.md`.

## 2. Repositories and pipelines

| Repository (GitLab) | Content | Pipeline |
|---|---|---|
| [`ansible-gitlab`](http://16.192.0.143:8929/code-keeper/ansible-gitlab) | `deploy-gitlab.yml` (Docker, GitLab CE, users, group and projects, protected branches, environments, CI/CD variables, the two runners), backup/restore, the EC2 host in `terraform/`, `scripts/up.sh` and `scripts/down.sh` | validate: syntax check, task list, `terraform validate` |
| [`infrastructure`](http://16.192.0.143:8929/code-keeper/infrastructure) | six Terraform modules (networking, databases, ecr, messaging, monitoring, platform), `environments/staging` and `environments/production`, `bootstrap/` and `cicd-iam/` (least-privilege IAM), the RabbitMQ image | Init → Validate → Plan → Apply staging → Approval → Apply production, plus a manual Destroy |
| [`inventory-app`](http://16.192.0.143:8929/code-keeper/inventory-app) | Flask REST API + PostgreSQL, `Dockerfile`, unit and integration tests | CI + CD (below) |
| [`billing-app`](http://16.192.0.143:8929/code-keeper/billing-app) | RabbitMQ consumer + PostgreSQL, same layout | CI + CD |
| [`api-gateway-app`](http://16.192.0.143:8929/code-keeper/api-gateway-app) | gateway (JWT, proxy, publisher), same layout, OpenAPI, Postman, k6 load test | CI + CD |

### Application pipeline (each application repository)

```mermaid
flowchart LR
  subgraph ci["CI: every push and merge request"]
    b["build<br/>package"] --> t["test<br/>unit + integration<br/>(PostgreSQL, RabbitMQ)"]
    t --> s["scan<br/>Snyk deps + code"]
    s --> c["containerize<br/>docker build, Trivy,<br/>push to ECR (main only)"]
  end
  subgraph cd["CD: protected main only, after CI succeeds"]
    ds["deploy-staging<br/>automatic"] --> ap["approve-production<br/>manual ▶"]
    ap --> dp["deploy-production<br/>rolling update"]
  end
  c --> ds
```

| Stage | Job | What it does |
|---|---|---|
| build | `build` | installs the dependencies, byte-compiles, packages `dist/*.tar.gz` |
| test | `unit-tests`, `integration-tests` | pytest unit tests with coverage; integration tests against real PostgreSQL / RabbitMQ with `docker-compose.test.yml` (Docker-in-Docker) |
| scan | `scan-dependencies`, `scan-code` | Snyk Open Source (blocks on HIGH) and Snyk Code (reported) |
| containerize | `containerize` | builds the image, **Trivy** scan (blocks on fixable HIGH/CRITICAL), pushes `:<sha>` and `:latest` to ECR on `main` only |
| deploy-staging | `deploy-staging` | rolling update of the ECS service in staging |
| approval | `approve-production` | manual gate, maintainers only |
| deploy-production | `deploy-production` | rolling update in production |

**Zero downtime**: `ci/ecs_deploy.py` registers a new task definition with
the new image and updates the service with `minimumHealthyPercent=100` and
`maximumPercent=200`. New tasks must pass their health checks before the old
ones stop; the ECS circuit breaker rolls back automatically, and the job
fails if it did.

### Infrastructure pipeline

```mermaid
flowchart LR
  i["init"] --> v["validate<br/>fmt + validate"] --> p["plan<br/>artifact"] --> as["apply-staging"]
  as --> a["approval<br/>manual"] --> apr["apply-production"]
  d["destroy<br/>manual"]
```

One remote state per environment and module in S3 (`staging/*`,
`production/*`), with locking. No credentials in the Terraform files.

## 3. Tools and why we chose them

| Tool | Used for | Why |
|---|---|---|
| GitLab CE (self-hosted) | repositories, merge requests, CI/CD, environments | required by the project; one place for code, review and pipelines |
| Ansible | deploying GitLab and its runners | repeatable and idempotent; the same playbook works on a laptop or on EC2 |
| Terraform | the EC2 host and both AWS environments | declarative, plan before apply, remote state |
| Docker / Docker Compose | GitLab, the runners, the application images, the integration tests | same image from laptop to production |
| GitLab Runner (Docker executor) | running the jobs | tags route each job to the right runner; the deploy runner is protected |
| AWS ECS Fargate, ECR, RDS, ALB | running the services | managed, auto-scaled, no servers to patch |
| pytest, docker-compose | unit and integration tests | integration tests use real PostgreSQL and RabbitMQ |
| Snyk | dependency and code scanning | free tier, clear reports, blocks on HIGH |
| Trivy | image scanning | scans OS packages and libraries inside the image before it is pushed |
| Renovate | dependency updates | opens one merge request per update; updates go through CI and review |

## 4. Prerequisites

- An AWS account (`eu-north-1`) and two identities:
  - an **administrator** key, only for Terraform on a laptop (`up.sh`, `down.sh`);
  - the **pipeline user** `gitlab-ci-terraform`, least privilege
    (`infrastructure/bootstrap/`), whose key is a masked + protected GitLab
    variable.
- On the laptop: Terraform >= 1.11, Python 3, ansible-core in
  `~/ansible-venv` (`pip install -r ansible-gitlab/requirements.txt`), and an
  SSH key: `ssh-keygen -t ed25519 -N "" -f ~/.ssh/gitlab-ec2`.
- A Snyk account (token) and an email address for the CloudWatch alarms.
- The account's EC2 **Allowed AMIs** setting must allow the Ubuntu images
  (see [Troubleshooting](#9-troubleshooting)).

## 5. Setup: `up.sh`

Everything is built by one script, from `ansible-gitlab/`:

```bash
cd ansible-gitlab
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...   # administrator, from your terminal, never a file
export TF_VAR_alert_email=... SNYK_TOKEN=...
scripts/up.sh            # EC2 host + GitLab + runners (restores the latest backup from ~/gitlab-backups)
scripts/up.sh --infra    # ... + staging and production
```

What it does:

1. **Terraform** (`ansible-gitlab/terraform/`): key pair, security group
   (ports 22, 8929, 2224 only from the team's IPs), EC2 instance
   (Ubuntu 24.04, 8 GB, 60 GB encrypted disk, IMDSv2), Elastic IP, and the
   Ansible inventory `inventory.ec2.ini`.
2. **Ansible** (`deploy-gitlab.yml`): Docker, GitLab CE 19.6.1, the users
   (aymen, houda, reviewer), public sign-up disabled, the `code-keeper` group
   and its five projects, protected `main`, the `staging` and `production`
   environments, the group CI/CD variables, the two runners. A backup made by
   `backup-gitlab.yml` is restored on a new host, so projects, merge
   requests, pipelines, variables and passwords come back.
3. With `--infra`: both environments with the infrastructure Terraform.

It is safe to run again: it only creates what is missing.

## 6. Usage

```bash
git switch -c my-change
# ... edit the code and the tests ...
git push -u origin my-change     # the CI runs on the branch
```

1. Open a merge request to `main`: the CI runs again; it must be green and
   reviewed before merging (`main` is protected).
2. After the merge, the pipeline on `main` builds the image, scans it, pushes
   it to ECR and **deploys to staging** automatically.
3. Check staging (Postman collection or `api-gateway-app/load-test`), then a
   maintainer clicks **▶ approve-production**.
4. **deploy-production** rolls the new version out with zero downtime.

Infrastructure changes follow the same path in `infrastructure`: plan as an
artifact, apply to staging, approval, apply to production.

## 7. Security

| Control | How |
|---|---|
| Protected `main` | no direct push; merges only through a merge request with a green pipeline |
| Deploys only from protected branches | deploy and approval jobs run only on the protected default branch; the deploy runner only takes protected jobs |
| No credentials in code | AWS keys, `SNYK_TOKEN`, `ECR_REGISTRY` are GitLab CI/CD variables (masked, and protected for the AWS keys); `.env` files are ignored |
| Least privilege | `infrastructure/bootstrap/`: the pipeline user can only manage the project's resources and cannot change its own permissions; `infrastructure/cicd-iam/`: stricter per-job users (ECR push only, ECS update of one environment only) |
| Image scanning | Trivy blocks fixable HIGH/CRITICAL vulnerabilities before the push; ECR keeps scanning |
| Dependency updates | Renovate opens merge requests for libraries, base images and CI tools |
| GitLab exposure | plain HTTP, so the security group only allows the team's IPs, never `0.0.0.0/0` |
| Containers | non-root users, multi-stage images, health checks |

## 8. Cost and teardown: `down.sh`

The setup costs money while it runs (EC2 about $0.10/hour, plus the two
environments: NAT gateways, ALBs, RDS, Fargate). Tear it down when not in use:

```bash
cd ansible-gitlab
scripts/down.sh                 # backup GitLab, destroy production, staging, then the GitLab host
scripts/down.sh --keep-gitlab   # only the environments
scripts/down.sh --keep-infra    # only GitLab (backup + host)
```

It asks you to type `destroy` first and backs GitLab up to `~/gitlab-backups`,
which `up.sh` restores. Kept: the S3 state bucket, the IAM users, the backups.
Lost: the databases' data and the ECR images (the pipelines rebuild them).

## 9. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Terraform `InvalidClientTokenId` | quotes or spaces pasted with the AWS key | paste the key without quotes; check the ID is 20 characters, the secret 40 |
| `Your query returned no results` for the Ubuntu AMI | the account's EC2 **Allowed AMIs** only allows Amazon images, or the image owner differs in this account | EC2 > Settings > Allowed AMIs: allow `amazon` and Canonical; in this account the Ubuntu 24.04 image is owned by `099720109477` |
| `instance type is not eligible for Free Tier` | AWS free plan | `-var 'instance_type=m7i-flex.large'` (same 8 GB) or upgrade the account |
| SSH or Ansible times out only sometimes | the network leaves through several public IPs | allow the whole block (for example a `/30`) in `allowed_cidrs` |
| Runner registration fails | the runner calls GitLab's public URL and the security group blocks the server itself | allow the Elastic IP itself in the security group |
| Restore refused: version mismatch | the backup only restores into the same GitLab version | keep `gitlab_image` pinned to the backup's version |
| Integration tests: `Worker failed to boot` | two gunicorn workers create the tables at the same time | tables created under a PostgreSQL advisory lock (inventory-app) |
| Pipeline stops at `scan-dependencies` | `SNYK_TOKEN` missing | add it as a masked CI/CD variable |
| A job stays *pending* | no online runner with the job's tags | GitLab > Admin > Runners: both runners online, tags match |
| Terraform plan shows the services' task definition or task count changing | the application pipelines register new task definitions and auto-scaling changes the count, outside Terraform | expected: `modules/platform/services.tf` ignores `task_definition` and `desired_count`, so Terraform never rolls a deployment back |

## 10. Status and known limits

What is done, and the limits we know about.

| Area | Status |
|---|---|
| GitLab deployed with Ansible | done: GitLab CE 19.6.1 on AWS EC2 (`http://16.192.0.143:8929`), with the users, public sign-up disabled, the `code-keeper` group and its 5 projects, protected `main`, the CI/CD variables and the two runners (build and protected deploy), all from `ansible-gitlab/deploy-gitlab.yml`; backup and restore with `backup-gitlab.yml` |
| Three application repositories with Dockerfile, unit and integration tests | done (inventory 51+10 tests, billing 24+5, gateway 65+10) |
| CI + CD pipelines of the applications | done and run end to end on our runners: the last `main` pipeline of each application is green on all 7 stages (build, test, scan, containerize, deploy-staging, approval, deploy-production) |
| `infrastructure` repository and its pipeline | done: staging and production from the same modules, one remote state each; the last `main` pipeline is green from init to apply-production |
| Trivy, Snyk, Renovate, protected-branch rules | done: Snyk (dependencies) and Trivy (image, fixable HIGH/CRITICAL) run in every pipeline and block it; Snyk Code (SAST) reports without blocking (`allow_failure`, shown as a warning) and its findings are fixed through merge requests; Renovate is in each repository; deploy and apply jobs run only on protected `main` with the protected deploy runner |
| Least privilege | the pipelines use `gitlab-ci-terraform`, limited by the three policies in `infrastructure/bootstrap/` (only `cloud-design-*` resources, no IAM users or keys, no EC2). Next step, written but not applied: `cicd-iam`, with an ECR-push-only user and one ECS-deploy-only user per environment for the application pipelines |
| `gitlab-hardening.sh` | tested in dry-run only; the same settings are applied by the Ansible playbook |
| Terraform drift | the CD changes the task definition outside Terraform (see section 9) |

## Appendix A: Audit demo

About 25 minutes. Run through section 0 the day before and again one hour before the audit.

### 0. Before the audit (checklist)

- [ ] GitLab is up: `docker ps | grep gitlab` (if it is stopped: `docker start gitlab`, wait 2-3 minutes) and `http://<host>:8929` answers
- [ ] The runner is online: *Admin > CI/CD > Runners* shows a green dot
- [ ] Both team members and a reviewer can sign in; public sign-up is disabled
- [ ] The 4 projects exist (`inventory-app`, `billing-app`, `api-gateway-app`, `infrastructure`) and `main` is protected in each
- [ ] The CI/CD variables exist (masked/protected as in section 7); `SNYK_TOKEN` works
- [ ] Staging **and** production are deployed and `curl -k https://<alb>/health` answers for both
- [ ] The last pipeline of every application is **green** (run one the day before; fix Snyk/Trivy findings now, not live)
- [ ] AWS: no leftover resources you do not need (cost), console open on ECS and ECR
- [ ] A small, visible change is ready (for example the `message` of the `/health` response, or a log line)
- [ ] Terminal ready with the repository checked out; browser tabs: GitLab, AWS ECS, the staging and production URLs

### 1. GitLab deployed with Ansible (5 min)

1. Show `ansible-gitlab/deploy-gitlab.yml` and explain it: Docker install, persistent directories, `docker-compose.yml` for GitLab CE, users, group and projects, protected branches, CI/CD variables, the two runners (`tasks/register-runner.yml`).
2. Run it live (it is idempotent, so on a running GitLab it reports no change). Check first that `ansible-gitlab/inventory.ini` points to the EC2 host, not the local line:
   ```bash
   cd ansible-gitlab && ansible-playbook -i inventory.ini deploy-gitlab.yml
   ```
3. In GitLab show: users (Aymen, Houda, reviewer), sign-up disabled, the projects, the runner.
4. **Say**: what is automated by Ansible and what is still manual (see section 10) - be upfront.

### 2. The repositories and the pipelines (5 min)

1. One repository per application: show the layout (`src/`, `Dockerfile`, `tests/`, `.gitlab-ci.yml`, `ci/`).
2. Open `.gitlab-ci.yml` of one application and walk through the stages with the diagram in section 2:
   build, test (unit + integration), scan (Snyk), containerize (build + Trivy), deploy-staging, approval, deploy-production.
3. Show the settings that secure it: protected `main`, merge request rules, *CI/CD > Variables* (masked / protected).
4. Show the infrastructure repository and its pipeline (init, validate, plan, apply staging, approval, apply production).

### 3. Live change: code -> staging -> approval -> production (10 min)

1. Create a branch, make the small change, push it:
   ```bash
   git switch -c demo-change && echo '# demo' >> README.md && git commit -am "demo change" && git push -u gitlab demo-change
   ```
2. Open the merge request. Show that CI runs (build, test, scan, containerize) and that **there is no deploy job** (not the protected branch).
3. Show a failing case if you prepared one (a failing test or a vulnerable dependency blocks the merge).
4. As the reviewer: resolve discussions, merge. Say why a Developer cannot merge or push to `main`.
5. Show the pipeline on `main`: image pushed to ECR (`:sha` + `:latest`), **deploy-staging** starts by itself.
6. While it deploys, show in ECS: a second task starting next to the old one, then the old one stopping
   (rolling update: no downtime). In a second terminal: `while true; do curl -sk https://<staging>/health; sleep 1; done` shows no failed request.
7. Check the change on staging. Play **approve-production** (explain who can), watch **deploy-production**, check production.

### 4. Security and automation (3 min)

- Trivy result in the `containerize` log; Snyk result in the `scan-*` jobs; ECR scan findings in the console.
- IAM: the pipelines use the `gitlab-ci-terraform` user (key in the GitLab group variables). Show its three scoped policies in `infrastructure/bootstrap/policies/`: only `cloud-design-*` resources, no IAM users or keys, no EC2, and its own permissions are out of its reach. Then show `terraform/houda/cicd-iam`: the next step, written but not applied yet, with one ECR-push user and one deploy user per environment.
- Renovate: show the schedule and a merge request it opened.
- Show that no secret is in any repository (`git grep -i secret`, `.env.example`).

### 5. If something goes wrong

| Problem | Do this |
|---|---|
| GitLab unreachable | `docker start gitlab`; wait; meanwhile show the files and the last green pipelines |
| Runner offline | `docker restart gitlab-runner`; check the token with `docker exec gitlab-runner gitlab-runner verify` |
| A job fails live | read the log aloud, explain the cause (the Troubleshooting table, section 9); re-run if it is a flake |
| Deployment rolled back | good story: show the circuit breaker did its job, and read the task logs |
| AWS slow | show a previous successful deployment in the pipeline history and ECS *Deployments* tab |

## Appendix B: Role play questions and answers

You are the DevOps engineer presenting the solution. Answer in your own words; these are the points to cover.

### Pipeline design

**Why one pipeline with CI and CD stages and not two pipelines?**
One pipeline per commit keeps the whole story in one place: the exact commit that was tested is the one that is
containerized and deployed, and "CD after CI succeeds" is just stage order. Production is protected by a manual gate.

**What is the difference between continuous delivery and continuous deployment? Which one is this?**
Delivery: every change is releasable, a human decides when. Deployment: every change goes live automatically.
Staging is continuous deployment, production is continuous delivery (manual approval).

**Why is the image tagged with the commit SHA?**
It is immutable and traceable: you know what runs where, and a rollback is deploying an older tag. `:latest` is also
pushed, only because Terraform's task definition points at it.

**What triggers the pipeline? How do you avoid duplicate runs?**
Every push and merge request. `workflow:rules` runs the merge-request pipeline and skips the branch pipeline when a
merge request is open.

**Why do the CI jobs run on every branch but the deploy jobs do not?**
Feedback on every change is cheap and safe. Pushing images and deploying are privileged: they require the protected
default branch, and the credentials are protected variables, so other branches cannot even read them.

**How do you prevent two deployments at the same time?**
`resource_group` per environment serializes the jobs.

### Zero downtime and reliability

**How do you get zero downtime?**
ECS rolling update with `minimumHealthyPercent=100` and `maximumPercent=200`: new tasks start next to the old ones;
the old ones stop only when the new ones pass the container and load-balancer health checks; the ALB drains connections.

**What if the new version is broken?**
The new tasks never become healthy; the deployment circuit breaker marks it FAILED and rolls back to the previous task
definition; the old tasks were never stopped, so users see nothing. The deploy job fails and shows why.

**What about the billing service, which has no load balancer?**
It is a queue consumer. Rolling update still applies (new consumer starts before the old stops); messages that were not
acknowledged go back to the queue, and RabbitMQ stores messages durably, so no order is lost.

**Blue/green or canary instead?**
Possible with CodeDeploy. Rolling is simpler and enough here: stateless services, health checks, instant automatic
rollback. Blue/green would add faster switch-back and traffic shifting at the price of more infrastructure.

**How do you roll back manually?**
Re-run the `deploy-production` job of an older green pipeline: it deploys that commit's image.

### Testing and scanning

**What is the difference between your unit and integration tests?**
Unit tests run without any service (mocked database/RabbitMQ/AWS) and take under a second. Integration tests start the
real image with a real PostgreSQL and RabbitMQ (Docker Compose) and test through HTTP and the queue.

**What do the scans cover, and why several?**
Snyk: vulnerable dependencies (SCA) and our own code (SAST). Trivy: the finished image (OS packages + libraries), before
it is pushed. ECR/Inspector: continuous re-scan of what is stored. Each looks at a different layer; a vulnerability can
appear after the push, which only the continuous scan catches.

**Does a vulnerability always fail the pipeline?**
Dependencies: high severity and above. Image: fixable HIGH/CRITICAL (`--ignore-unfixed`, because you cannot fix what has
no patch). Snyk Code only reports, because it needs organisation-level enablement.

**Why scan before pushing?**
So a vulnerable image never reaches the registry where something could deploy it.

### Security

**How are the secrets handled?**
Not in the code. CI credentials are masked (hidden in logs) and protected (only on protected branches) GitLab variables.
Application secrets (DB passwords, RabbitMQ) live in AWS Secrets Manager and are injected into containers by ECS; each
service's execution role can read only its own secrets.

**Explain least privilege here.**
Three IAM users: one can only push to our ECR repositories; one per environment can only describe/update the ECS services
of its own cluster, register task definitions and pass that environment's task roles to ECS. Staging credentials cannot
touch production. Compromising the CI credentials does not give access to the databases, the network or IAM.

**Why is `RegisterTaskDefinition` allowed on `*`?**
ECS does not support resource-level permissions for it. `iam:PassRole` is what limits what a new revision can do, and it
is restricted to our task roles and to `ecs-tasks.amazonaws.com`.

**How do you protect the main branch? Is that enough for "reviewed"?**
No direct push, no force-push, only Maintainers merge, the pipeline must be green, discussions resolved. On GitLab CE
there are no required approvals (Premium), so the reviewer is the Maintainer who merges; with Premium I would require
approvals and CODEOWNERS.

**What stops a developer from adding a deploy step in their branch?**
The `.gitlab-ci.yml` is code, so it goes through review. Even if someone changes it, the AWS keys are protected variables:
a pipeline on an unprotected branch does not receive them.

**How do you keep dependencies and tools updated?**
Renovate on a schedule opens grouped merge requests (Python packages, base images, CI tool images). They run through the
normal CI and review. Security updates are raised immediately.

**What would you do if a key leaked?**
Deactivate the key in IAM, create a new one, update the variable, check CloudTrail for what it did; least privilege limits
the damage. Rotate regularly.

### Ansible, Terraform, GitLab

**Why Ansible for GitLab?**
Repeatable and idempotent: running the playbook again changes nothing if the state is right, and rebuilding GitLab is one
command. It documents how the server is configured.

**What does the playbook do, and what is missing?**
It creates the persistent directories, writes the Compose file and starts GitLab CE. Not yet automated: runner
installation, users/projects/settings (we use the API script and the UI), TLS and a public hostname.

**Why Terraform and how do you keep staging and production similar?**
Same code, different variables (`project_name`) and one remote state per environment, so they cannot drift apart in design
while staying independent. Terraform shows a plan before any change.

**Terraform and the CD both change the task definition. Is that a problem?**
Yes, a known trade-off: Terraform owns the infrastructure, the pipeline owns the running version. A later `terraform apply`
can move a service back to the image Terraform references. Mitigation: pass the image tag as a variable, or ignore
`task_definition` changes in the service resource.

**What is the runner's executor and why privileged?**
Docker executor: each job runs in a fresh container. Privileged is needed for Docker-in-Docker (building images and running
the Compose tests). The risk is accepted because the runner is ours and only trusted code runs on it; deploy jobs should
use a protected, tagged runner.

### Choices and alternatives

**Why ECS Fargate and not Kubernetes?**
Fewer moving parts and nothing to patch for four services. Kubernetes (`cloud-kube`) brings flexibility we do not need yet.

**SonarQube vs Snyk?**
SonarQube is a server to run and maintain and focuses on code quality; Snyk is hosted, strong on dependencies, and quick to
add. We chose Snyk for time and coverage; SonarQube could be added for quality gates.

**What would you improve with more time?**
Run the whole flow with real credentials and measure it; protected runner and tags; GitLab on HTTPS with a real hostname;
the infrastructure pipeline with `tfsec` and Infracost; DAST/smoke tests after the staging deployment; notifications
(Slack/email) on failure; pipeline metrics (duration, failure rate).

**How do you measure the pipeline?**
Job and pipeline duration in GitLab, failure rate per stage, deployment frequency and time from merge to production
(DORA metrics). Speed-ups already in place: pip cache, `interruptible` jobs, parallel jobs inside a stage.

## Appendix C: Task list

### Aymen's tasks

#### Task 1: Deploy GitLab with Ansible

- [x] Write an Ansible playbook that installs GitLab and all its dependencies
- [x] Configure user authentication: create the users (Aymen, Houda,
      reviewer) and disable public sign-up
- [x] Configure the project settings: group, the 5 projects, merge requests
      and code reviews
- [x] Configure the CI/CD settings: protected variables, protected branches,
      environments
- [ ] Deploy GitLab on the cloud (AWS EC2) with the playbook and make it
      reachable by both team members
- [ ] Be able to run the deployment live during the audit

#### Task 2: GitLab Runners

- [x] Add the Runner installation and registration to the Ansible playbook
- [x] Use the Docker executor, with tags so that each job runs on the right
      runner
- [x] Use a protected runner for the deploy jobs, so that it only runs on
      protected branches
- [ ] Check that every pipeline runs on our own Runners

#### Task 3: Two Terraform environments (staging and production)

- [x] Move the `cloud-design` Terraform code into the independent
      `infrastructure` repository
- [x] Create the `staging` and `production` environments with the same
      design, resources and services
- [x] Store the Terraform state remotely, with one state per environment
- [x] Take no credentials from the Terraform files: everything comes from
      variables or secrets

#### Task 4: Infrastructure pipeline

- [x] `Init`: initialize the working directory, download the providers and
      set up the backend
- [x] `Validate`: run `terraform fmt -check` and `terraform validate`
- [x] `Plan`: create the execution plan and keep it as an artifact so it can
      be reviewed
- [x] `Apply to Staging`: create, update or delete the staging resources
- [x] `Approval`: add a manual approval step before production
- [x] `Apply to Production`: create, update or delete the production
      resources
- [x] Add a manual `destroy` job to delete an environment

#### Task 5: Infrastructure security and bonus

- [x] Only run the pipeline's apply jobs on protected branches
- [x] Give the pipeline's AWS account the least privilege it needs
- [x] Store all credentials as masked and protected GitLab variables
- [ ] Bonus: run `tfsec` in the pipeline
- [ ] Bonus: run `Infracost` to estimate the cost of each change
- [ ] Bonus: use `Terragrunt` to manage the environments

---

### Houda's tasks

#### Task 6: Application repositories

- [x] Create the 3 repositories: `inventory-app`, `billing-app`,
      `api-gateway-app`
- [x] Put the source code and the Dockerfile of each application in its own
      repository
- [x] Write unit tests for each application
- [x] Write integration tests (with the database and RabbitMQ)

#### Task 7: CI pipeline (in every repository)

- [x] Trigger it on every push and every merge request
- [x] `Build`: build and package the application
- [x] `Test`: run the unit and integration tests
- [x] `Scan`: scan the code and the dependencies (SonarQube or Snyk)
- [x] `Containerization`: build the Docker image and push it to the registry
      (AWS ECR)

#### Task 8: CD pipeline (in every repository)

- [x] Trigger it automatically after the CI succeeds
- [x] `Deploy to Staging`: deploy the new version to staging
- [x] `Approval`: add a manual approval before production
- [x] `Deploy to Production`: deploy with zero downtime (rolling update and
      health checks)
- [ ] Check the whole flow: a code change → rebuild → staging → approval →
      production

#### Task 9: Application security

- [x] Protect the `main` branch: merges only through a reviewed merge request
- [x] Only allow the deploy jobs to run on protected branches
- [x] Keep no credentials in the code: use masked and protected GitLab
      variables
- [ ] Give the deploy account the least privilege it needs (ECR and ECS only)
- [x] Keep dependencies and tools up to date automatically (Renovate or
      Dependabot)
- [x] Scan the Docker images (Trivy)

#### Task 10: Documentation and audit

- [x] Write the final `README.md`: prerequisites, configuration, setup, usage
- [x] Explain the pipeline design and the tools used, with diagrams
- [x] Prepare the audit demo: GitLab with Ansible, the pipelines, and a
      deployment to staging and then production
- [x] Prepare the role play questions and answers

---

### Together

- [ ] Check that everything works end to end before the audit
- [ ] Both understand the whole project, not only our own tasks
- [ ] Destroy unused resources to keep AWS costs down

`FIGHTING AND BE HAPPY`
