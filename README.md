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
**http://16.192.251.129:8929/code-keeper**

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
| [`ansible-gitlab`](http://16.192.251.129:8929/code-keeper/ansible-gitlab) | `deploy-gitlab.yml` (Docker, GitLab CE, users, group and projects, protected branches, environments, CI/CD variables, the two runners), backup/restore, the EC2 host in `terraform/`, `scripts/up.sh` and `scripts/down.sh` | validate: syntax check, task list, `terraform validate` |
| [`infrastructure`](http://16.192.251.129:8929/code-keeper/infrastructure) | six Terraform modules (networking, databases, ecr, messaging, monitoring, platform), `environments/staging` and `environments/production`, `bootstrap/` and `cicd-iam/` (least-privilege IAM), the RabbitMQ image | Init → Validate → Plan → Apply staging → Approval → Apply production, plus a manual Destroy |
| [`inventory-app`](http://16.192.251.129:8929/code-keeper/inventory-app) | Flask REST API + PostgreSQL, `Dockerfile`, unit and integration tests | CI + CD (below) |
| [`billing-app`](http://16.192.251.129:8929/code-keeper/billing-app) | RabbitMQ consumer + PostgreSQL, same layout | CI + CD |
| [`api-gateway-app`](http://16.192.251.129:8929/code-keeper/api-gateway-app) | gateway (JWT, proxy, publisher), same layout, OpenAPI, Postman, k6 load test | CI + CD |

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
   every discussion resolved, and the other team member reviews and merges it
   (nobody can push to `main` directly).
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
| Protected `main` | nobody pushes to it (push: No one), no force push; every change is a merge request that needs a green pipeline and resolved discussions, merged by a Maintainer; the reviewer account is a Developer and cannot merge. Team rule: the author never merges their own merge request (GitLab CE has no required approvals) |
| Deploys only from protected branches | deploy, apply and approval jobs run only on the protected default branch; the deploy runner only takes jobs from protected branches; merge request pipelines have no deploy job |
| No credentials in code | AWS keys (masked + protected), `SNYK_TOKEN` (masked), `ECR_REGISTRY` are GitLab CI/CD variables; database, RabbitMQ and Cognito passwords are generated by Terraform into AWS Secrets Manager and injected by ECS; `.env` files are ignored |
| Least privilege | infrastructure pipeline: `gitlab-ci-terraform`, limited by `infrastructure/bootstrap/` to the project's resources, no IAM users or keys, no EC2, cannot change its own permissions. Application pipelines: their own users from `infrastructure/cicd-iam/` as project variables (ECR push only; ECS update of one environment only). One IAM role per service in ECS. GitLab: only the users who need it are Maintainers |
| Image scanning | Trivy blocks fixable HIGH/CRITICAL vulnerabilities before the push; ECR scans every pushed image |
| Dependency updates | Renovate, from a pipeline schedule in each repository, opens merge requests for libraries, base images, CI tools, Terraform providers and GitLab itself, plus security updates from the OSV database; they go through the normal CI and review |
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
| GitLab deployed with Ansible | done: GitLab CE 19.6.1 on AWS EC2 (`http://16.192.251.129:8929`), with the users, public sign-up disabled, the `code-keeper` group and its 5 projects, protected `main`, the CI/CD variables and the two runners (build and protected deploy), all from `ansible-gitlab/deploy-gitlab.yml`; backup and restore with `backup-gitlab.yml` |
| Three application repositories with Dockerfile, unit and integration tests | done (inventory 51+10 tests, billing 24+5, gateway 65+10) |
| CI + CD pipelines of the applications | done and run end to end on our runners: the last `main` pipeline of each application is green on all 7 stages (build, test, scan, containerize, deploy-staging, approval, deploy-production) |
| `infrastructure` repository and its pipeline | done: staging and production from the same modules, one remote state each; the last `main` pipeline is green from init to apply-production |
| Trivy, Snyk, protected-branch rules | done: Snyk (dependencies) and Trivy (image, fixable HIGH/CRITICAL) run in every pipeline and block it; Snyk Code (SAST) reports without blocking (`allow_failure`, shown as a warning) and its findings are fixed through merge requests; deploy and apply jobs run only on protected `main` with the protected deploy runner. The playbook now sets push on `main` to No one: run it once with `--tags cicd` to apply that to the running GitLab |
| Renovate | done: configured in each repository (`renovate.json`, `renovate` job), with the `RENOVATE_TOKEN` variable and a pipeline schedule (`RENOVATE=true`) in each project; it opens merge requests that go through CI and review |
| Least privilege | the infrastructure pipeline uses `gitlab-ci-terraform`, limited by the three policies in `infrastructure/bootstrap/` (only `cloud-design-*` resources, no IAM users or keys, no EC2). For the application pipelines, `infrastructure/cicd-iam/` (an ECR-push-only user and one ECS-deploy-only user per environment) is written and matches the environments' names; to do: apply it and put its keys in the three application projects with `gitlab-hardening.sh`. Until then the application pipelines also use the `gitlab-ci-terraform` key |
| `gitlab-hardening.sh` | tested in dry-run only; it is how the `cicd-iam` keys go into the application projects (the branch and merge request settings it also sets are the playbook's) |
| Terraform drift | the CD changes the task definition outside Terraform (see section 9) |

## Appendix A: Audit demo

About 30 minutes. Run through section 0 the day before and again one hour before the audit.

### 0. Before the audit (checklist)

- [ ] GitLab answers at `http://16.192.251.129:8929`; on the host (`ssh -i ~/.ssh/gitlab-ec2 ubuntu@16.192.251.129`) `docker ps` shows `gitlab` and `gitlab-runner`
- [ ] Both runners are online: *code-keeper → Build → Runners* shows `docker-build-runner` and `docker-deploy-runner` with a green dot
- [ ] Both team members and the reviewer can sign in; public sign-up is disabled
- [ ] The 5 projects exist (`ansible-gitlab`, `infrastructure`, `inventory-app`, `billing-app`, `api-gateway-app`) and `main` is protected in each (push: No one, merge: Maintainers)
- [ ] Nothing outside the group: *Your work → Projects → Inactive* is empty
- [ ] The CI/CD variables exist (masked / protected as in section 7) and `SNYK_TOKEN` works
- [ ] Each project has a Renovate pipeline schedule, and Renovate has opened at least one merge request
- [ ] Staging and production are deployed: `curl -k <app_url>/health` answers for both. `app_url` is in the log of the last `apply:<env>` job that changed something, or `infrastructure/scripts/tf.sh <env> platform output -raw app_url`
- [ ] The last `main` pipeline of every project is green (run one the day before; fix Snyk/Trivy findings now, not live)
- [ ] On the laptop used for the demo: `ansible-gitlab/inventory.ec2.ini` exists (written by `scripts/up.sh` or `terraform apply` in `ansible-gitlab/terraform/`) and its IP is allowed in the security group
- [ ] The two demo changes of section 3 are ready on local branches, not pushed yet
- [ ] AWS: no leftover resources you do not need (cost), console open on ECS, ECR and CloudWatch
- [ ] Browser tabs: GitLab, AWS ECS, the staging and production URLs; a terminal in each repository

### 1. GitLab and the runners, deployed with Ansible (5 min)

The audit asks to see `ansible-playbook --list-tasks` and `systemctl status`.

1. What the playbook does, by tag (docker, gitlab, restore, users, projects, cicd, runners):
   ```bash
   cd ansible-gitlab
   ansible-playbook -i inventory.ec2.ini --list-tasks deploy-gitlab.yml
   ```
2. Run it live on the running GitLab. It is idempotent, so it ends with `changed=0`.
   Use `inventory.ec2.ini`, not `inventory.ini`: that one points at the local machine.
   ```bash
   ansible-playbook -i inventory.ec2.ini deploy-gitlab.yml
   ```
3. On the GitLab host:
   ```bash
   ssh -i ~/.ssh/gitlab-ec2 ubuntu@16.192.251.129
   systemctl status docker --no-pager              # installed, enabled at boot, running
   docker ps                                       # gitlab and gitlab-runner containers, healthy
   docker exec gitlab gitlab-ctl status            # GitLab's own services
   docker exec gitlab-runner gitlab-runner verify  # both runners registered and reaching GitLab
   ```
   Avoid `gitlab-runner list` in front of others: it prints the runner tokens.
4. In GitLab: the users (aymen, houda, reviewer), sign-up disabled, the group and its 5 projects,
   *Build → Runners* with both runners, and on any job page the runner that ran it.

### 2. The repositories and the pipelines (5 min)

1. One repository per application: show the layout (`src/`, `Dockerfile`, `tests/`, `.gitlab-ci.yml`, `ci/`).
2. Open `.gitlab-ci.yml` of one application and walk through the stages with the diagram in section 2:
   build, test (unit + integration), scan (Snyk), containerize (build + Trivy + push), deploy-staging, approval, deploy-production.
3. Show what secures it: *Settings → Repository → Protected branches* (push: No one, merge: Maintainers),
   *Settings → Merge requests* (pipeline must succeed, discussions resolved), *Settings → CI/CD → Variables*
   (masked, protected, environment scope).
4. Show the infrastructure repository and its last pipeline: init, validate, plan (open the plan artifact),
   apply staging, approval, apply production.

### 3. Live changes: application and infrastructure (12 min)

One of you pushes, the other reviews and merges: nobody merges their own merge request.

**Application change** (`api-gateway-app`):

1. A visible change: add `"version": "2"` to the `/health` response in `src/app/routes.py`, and to the
   expected body in both tests named `test_health_needs_no_token` (`tests/unit/test_app_factory.py` and
   `tests/integration/test_gateway.py`).
   ```bash
   git switch -c demo-health
   git commit -am "Add a version to /health" && git push -u origin demo-health
   ```
2. Open the merge request. CI runs (build, test, scan, containerize) and there is **no deploy job**:
   not the protected branch, and the AWS keys are not even given to it.
3. Optional: show a failing case prepared on another branch (a unit test expecting a wrong value): the
   pipeline is red and the merge button stays disabled.
4. The other person reviews, comments, resolves and merges. Say why a Developer (the reviewer account)
   cannot merge and why nobody can push to `main`.
5. The pipeline on `main`: the image is pushed to ECR (`:<sha>` and `:latest`), **deploy-staging** starts by
   itself. In a second terminal:
   ```bash
   while true; do curl -sk https://<staging>/health; echo; sleep 1; done
   ```
   The answer switches to the new version without one failed request; in ECS a new task starts next to the
   old one, and the old one stops only once the new one is healthy (rolling update).
6. Check staging, then play **approve-production** (Maintainers only), watch **deploy-production**, and
   check production the same way.

**Infrastructure change** (`infrastructure`):

1. A small change that applies in seconds: `app_5xx_threshold = 10` → `15` in
   `environments/staging/monitoring.tfvars` and `environments/production/monitoring.tfvars`.
2. Merge request: only init and validate run (no AWS access outside `main`).
3. After the merge: the plan artifact shows the alarm changing, **apply:staging** applies it,
   **approve:production** waits for a Maintainer, then **apply:production**. Show the new threshold in
   CloudWatch → Alarms.

### 4. Security and automation (3 min)

- Trivy result in the `containerize` log; Snyk results in the `scan-*` jobs; ECR scan findings in the console.
- IAM: the infrastructure pipeline's user `gitlab-ci-terraform` and its three scoped policies in
  `infrastructure/bootstrap/policies/` (only `cloud-design-*` resources, no IAM users or keys, no EC2, cannot
  change its own permissions). The application pipelines' users in `infrastructure/cicd-iam/` (push to ECR
  only, or deploy to one environment only), stored as project variables with an environment scope.
- Renovate: the pipeline schedule and a merge request it opened.
- No secret in any repository: `git grep -n -i -E 'password|secret' -- '*.py' '*.tf' '*.yml'` shows only variable
  names and Secrets Manager references; `.env.example` holds no real value.

### 5. If something goes wrong

| Problem | Do this |
|---|---|
| GitLab unreachable | your IP may have changed: `scripts/up.sh` (admin key exported) adds it to the security group. Otherwise SSH in and `docker start gitlab`; meanwhile show the files and the last green pipelines |
| A runner offline | `docker restart gitlab-runner`; check with `docker exec gitlab-runner gitlab-runner verify` |
| A job fails live | read the log aloud, explain the cause (the Troubleshooting table, section 9); re-run if it is a flake |
| Deployment rolled back | good story: the circuit breaker did its job; read the task logs in ECS |
| AWS slow | show a previous successful deployment in the pipeline history and the ECS *Deployments* tab |

## Appendix B: Role play questions and answers

You are the DevOps engineer presenting the solution. Answer in your own words; these are the points to cover.

### The audit's questions

**What is DevOps, and what does it bring to the software development lifecycle?**
A way of working where the people who build the software and the people who run it share one process and one set
of tools, from the commit to production, with every repeatable step automated. It brings small, frequent releases,
fast feedback, fewer manual errors and quick recovery. Here, one merge builds, tests, scans and deploys a service
to staging in under 10 minutes, and production is one click away.

**How do DevOps principles improve collaboration between development and operations?**
Everything is shared and visible: the application code, the pipelines, the infrastructure (Terraform) and even the
GitLab server (Ansible) are in Git and change through merge requests that both sides review. Developers see their
deployment and its alarms; operations see every change before it ships. In our team Aymen owned GitLab and the
infrastructure, Houda the applications and their pipelines, and each reviews the other's merge requests.

**What are some common DevOps practices, and how did you use them?**
Version control for everything (5 repositories); continuous integration on every push and merge request;
continuous delivery (automatic to staging, approval for production); infrastructure as code (Terraform, Ansible);
security in the pipeline (Snyk, Trivy, protected variables); monitoring and alerting (CloudWatch alarms, dashboard,
email); small reviewed changes; automated dependency updates (Renovate).

**How does automation help, and what tools did you use for each stage?**
Automation makes every run the same, fast and logged, and nobody forgets a step.

| Stage | Tool |
|---|---|
| GitLab server and runners | Ansible (`deploy-gitlab.yml`), Terraform for the EC2 host, `up.sh` / `down.sh` |
| Cloud infrastructure | Terraform, applied by the infrastructure pipeline |
| Build and test | GitLab CI, pytest, Docker Compose (real PostgreSQL and RabbitMQ) |
| Scan | Snyk (dependencies and code), Trivy (image), ECR scanning |
| Package | Docker, Amazon ECR |
| Deploy | `ci/ecs_deploy.py` (ECS rolling update with automatic rollback) |
| Updates | Renovate |
| Monitoring | CloudWatch alarms and dashboard, SNS email |

**What is the role of CI/CD, and how does it improve quality and speed? What did it automate here?**
CI catches problems minutes after a push and before the merge: the build, unit tests, integration tests against
real services and the scans must pass, or the merge request cannot be merged. CD makes a release routine: the exact
image that was tested goes to staging, then, after approval, to production, with zero downtime and automatic
rollback. Quality: nothing reaches `main` without a green pipeline. Speed: from merge to staging in under 10
minutes, without anyone typing a command.

**What is infrastructure as code, why does it matter, and how did you do it with Terraform?**
The infrastructure is described in files, versioned, reviewed and applied by a tool: the same code always gives the
same result, every change has a history and a review, and the whole setup can be rebuilt (`down.sh`, `up.sh`).
With Terraform: six modules (networking, databases, ecr, messaging, platform, monitoring); the same code for both
environments, which differ only by `environments/<env>/*.tfvars` (names and network ranges); one remote state per
environment and module in S3 with locking; `scripts/ci.sh` applies the modules in dependency order; the pipeline
runs init, validate, plan (kept as an artifact), apply to staging, approval, apply to production. The GitLab host
itself is Terraform too (`ansible-gitlab/terraform`).

**How do DevOps practices improve security, and what did you do at each stage?**
Security checks run on every change instead of once before a release ("shift left").
- Code and dependencies: Snyk Open Source blocks on HIGH, Snyk Code reports code issues.
- Image: Trivy blocks fixable HIGH/CRITICAL vulnerabilities before the push; ECR scans every pushed image.
- Who can change what: nobody pushes to `main`; merges need a green pipeline, resolved discussions and a Maintainer;
  deploy jobs run only on protected `main` and on the protected deploy runner.
- Secrets: masked and protected GitLab variables; application passwords in AWS Secrets Manager, injected by ECS.
- Least privilege: one narrow AWS user per job type; one IAM role per service.
- Runtime: private subnets, security groups that only allow the next hop (load balancer → gateway → services →
  database), a Cognito JWT on every `/api` route, HTTPS on the load balancer, non-root containers.
- Updates: Renovate merge requests, including security updates.

**What challenges did you face, and how did you overcome them?**
- Building images and running integration tests in CI needs Docker-in-Docker, so a privileged runner: we kept it
  for the build jobs only and gave deploys a separate, protected, unprivileged runner.
- Two gunicorn workers created the database tables at the same time: a PostgreSQL advisory lock fixed it.
- Terraform modules read each other's state, so on a new environment some cannot be planned yet: `scripts/ci.sh`
  defers them and plans them during apply, in dependency order.
- Terraform and the CD both touch the ECS task definition: Terraform ignores `task_definition` and `desired_count`,
  so it never rolls a deployment back.
- Moving GitLab from a laptop to EC2 without losing history: a backup and restore with Ansible, with the GitLab
  version pinned (a backup only restores into the same version).
- AWS account limits: the Allowed AMIs setting, free-tier instance types, and a policy that blocks Inspector (so we
  use ECR basic scanning).

**How can DevOps practices optimize resource usage and reduce costs in the cloud?**
- Run only when needed: because everything is code, `down.sh` destroys the environments and the GitLab host
  (keeping a backup) and `up.sh` rebuilds them in one command.
- Auto-scaling: each service runs 1 to 4 Fargate tasks depending on CPU and requests (tested with k6), and scales
  back in when traffic drops.
- Fargate: no idle servers to pay for or patch; task sizes are variables per environment, so staging could run
  smaller than production.
- ECR keeps only the last images (lifecycle policy); logs are kept 7 to 14 days.
- Monitoring shows what is used; with more time, Infracost would show the cost of each infrastructure change in its
  merge request.

**What are GitLab and the GitLab Runners for, and how do they help?**
GitLab is one place for the code, merge requests and reviews, the pipelines, the environments and their deployment
history, and the CI/CD variables. We host it ourselves, deployed by Ansible. Runners are the workers that run the
jobs; ours use the Docker executor, so each job starts in a fresh container (clean and reproducible). Two runners
with tags separate the duties: `docker-build-runner` (privileged, any branch) builds and tests;
`docker-deploy-runner` (protected) only takes jobs from protected branches, so only reviewed code can deploy.

**What are the advantages of Ansible here, and how did it help deploy GitLab and the runners?**
Agentless (only SSH), readable, idempotent: running the playbook again changes nothing when everything is in
place (`changed=0`). One command installs Docker and GitLab CE, creates the users, the group and the projects,
protects `main`, creates the environments and the variables, and registers both runners; tags run one part only.
It also restores a backup on a new host, which is how we moved GitLab to AWS. The playbook documents exactly how
the server is configured.

**Explain the CI pipeline of each repository.**
- Applications (the same in all three): **build** (install the dependencies, compile, package a `tar.gz`
  artifact) → **test** (unit tests with coverage; integration tests with Docker Compose: the real image, PostgreSQL,
  RabbitMQ) → **scan** (Snyk dependencies, blocks on HIGH; Snyk Code) → **containerize** (`docker build`, Trivy,
  push `:<sha>` and `:latest` to ECR on `main` only). On every push and merge request; one pipeline per merge
  request (`workflow:rules`).
- `infrastructure`: init and validate (`fmt -check`, `validate`) on every merge request; plan of both environments
  on `main`.
- `ansible-gitlab`: syntax check, `--list-tasks`, `terraform validate` of the EC2 host.

**Explain the CD pipeline of each repository.**
- Applications: only on protected `main`, after CI is green. **deploy-staging** (automatic): `ci/ecs_deploy.py`
  registers a new task definition revision with the new image and updates the service (minimum 100 % healthy,
  maximum 200 %, circuit breaker with rollback), then waits until ECS reports the deployment COMPLETED.
  **approve-production**: manual, Maintainers only. **deploy-production**: the same image, the same way.
  `resource_group` makes deployments to one environment wait for each other.
- `infrastructure`: **apply:staging** (the saved plan) and the RabbitMQ image → **approve:production** (manual) →
  **apply:production**; manual **destroy** jobs per environment.
- `ansible-gitlab`: no CD on purpose: the playbook installs the GitLab that runs the pipelines, so an operator runs
  it (a pipeline should not redeploy the server it runs on).

### Deeper questions

#### Pipeline design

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

#### Zero downtime and reliability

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

#### Testing and scanning

**What is the difference between your unit and integration tests?**
Unit tests run without any service (mocked database/RabbitMQ/AWS) and take under a second. Integration tests start the
real image with a real PostgreSQL and RabbitMQ (Docker Compose) and test through HTTP and the queue.

**What do the scans cover, and why several?**
Snyk: vulnerable dependencies (SCA) and our own code (SAST). Trivy: the finished image (OS packages + libraries), before
it is pushed. ECR: a scan of every pushed image. Each looks at a different layer; a vulnerability published after the
push is caught by Renovate's security updates and the next pipeline.

**Does a vulnerability always fail the pipeline?**
Dependencies: high severity and above. Image: fixable HIGH/CRITICAL (`--ignore-unfixed`, because you cannot fix what has
no patch). Snyk Code only reports (`allow_failure`): its findings are fixed through merge requests.

**Why scan before pushing?**
So a vulnerable image never reaches the registry where something could deploy it.

**Why Snyk and not SonarQube?**
SonarQube is a server to run and maintain and focuses on code quality; Snyk is hosted, strong on dependencies, and quick to
add. We chose Snyk for time and coverage; SonarQube could be added for quality gates.

#### Security

**How are the secrets handled?**
Not in the code. CI credentials are masked (hidden in logs) and protected (only on protected branches) GitLab variables.
Application secrets (database passwords, RabbitMQ, the Cognito test user) live in AWS Secrets Manager and are injected
into containers by ECS; each service's execution role can read only its own secrets.

**Explain least privilege here.**
Two levels. The infrastructure pipeline needs to create resources: its user `gitlab-ci-terraform` is limited by three
policies (`infrastructure/bootstrap/`) to `cloud-design-*` resources, cannot create IAM users or keys or launch EC2,
and cannot change its own permissions (its state is out of reach). The application pipelines only push an image and
update a service: one user can only push to our ECR repositories, and one user per environment can only update the
services of its own cluster, register task definitions and pass that environment's task roles to ECS
(`infrastructure/cicd-iam/`). Staging credentials cannot touch production. In GitLab, the reviewer is a Developer
and cannot merge or deploy.

**Why is `RegisterTaskDefinition` allowed on `*`?**
ECS does not support resource-level permissions for it. `iam:PassRole` is what limits what a new revision can do, and it
is restricted to our task roles and to `ecs-tasks.amazonaws.com`.

**How do you protect the main branch? Is that enough for "reviewed"?**
Nobody can push to `main`, nobody can force-push, only Maintainers merge, the pipeline must be green and every
discussion resolved. GitLab CE has no required approvals (a Premium feature), so our rule is that the author never
merges their own merge request; with Premium I would require one approval and add CODEOWNERS.

**What stops a developer from adding a deploy step in their branch?**
The `.gitlab-ci.yml` is code, so it goes through review. Even if someone changes it, the AWS keys are protected variables:
a pipeline on an unprotected branch does not receive them, and the deploy runner does not take its jobs.

**How do you keep dependencies and tools updated?**
Renovate runs from a pipeline schedule in each repository and opens grouped merge requests (Python packages, base
images, CI tool images, Terraform providers, GitLab and the runner). Security updates come from the OSV database and
are labelled `security`. They all run through the normal CI and review. Versions are pinned, so nothing changes
without a merge request.

**What would you do if a key leaked?**
Deactivate the key in IAM, create a new one, update the variable, check CloudTrail for what it did; least privilege limits
the damage. Rotate regularly.

#### Ansible, Terraform, GitLab

**Why Ansible for GitLab?**
Repeatable and idempotent: running the playbook again changes nothing if the state is right, and rebuilding GitLab is one
command. It documents how the server is configured.

**What does the playbook do, and what is not automated?**
It installs Docker, starts GitLab CE with persistent volumes, creates the users, the group and its projects with the
merge request rules, protects `main`, creates the environments and the group variables, and registers both runners; it
can also restore a backup. Not automated: TLS and a real hostname (GitLab is plain HTTP, reachable only from the team's
IPs), the Renovate tokens and schedules (set by hand in each project), and the per-project least-privilege keys (`gitlab-hardening.sh` does those
through the API).

**Why Terraform and how do you keep staging and production similar?**
Same code, different variables (the name prefix and the network ranges) and one remote state per environment, so they
cannot drift apart in design while staying independent. Terraform shows a plan before any change.

**Terraform and the CD both change the task definition. Is that a problem?**
It would be: a later `terraform apply` could move a service back to the image Terraform knows. So the service resource
ignores `task_definition` and `desired_count`: Terraform owns the infrastructure, the pipeline owns the running version,
and auto-scaling owns the task count. The deploy script starts from the newest task definition revision, so a
configuration change made by Terraform is picked up at the next deployment.

**What is the runner's executor and why privileged?**
Docker executor: each job runs in a fresh container. The build runner is privileged because Docker-in-Docker needs it
(building images, the Compose integration tests). The deploy runner is not privileged and only takes jobs from
protected branches, so the privileged runner never holds deploy jobs.

#### Choices and alternatives

**Why ECS Fargate and not Kubernetes?**
Fewer moving parts and nothing to patch for four services. Kubernetes brings flexibility we do not need yet.

**What would you improve with more time?**
Short-lived credentials instead of access keys (GitLab OIDC tokens assuming an AWS role); GitLab on HTTPS with a real
hostname; required approvals and CODEOWNERS (GitLab Premium); `tfsec`/`trivy config` and Infracost in the
infrastructure pipeline; smoke or DAST tests after the staging deployment; blue/green for production; notifications on
failure; pipeline metrics.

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
- [x] Deploy GitLab on the cloud (AWS EC2) with the playbook and make it
      reachable by both team members
- [ ] Be able to run the deployment live during the audit (Appendix A, section 1)

#### Task 2: GitLab Runners

- [x] Add the Runner installation and registration to the Ansible playbook
- [x] Use the Docker executor, with tags so that each job runs on the right
      runner
- [x] Use a protected runner for the deploy jobs, so that it only runs on
      protected branches
- [x] Check that every pipeline runs on our own Runners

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
- [ ] Bonus: run `tfsec` (or `trivy config`) in the pipeline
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
- [x] Check the whole flow: a code change → rebuild → staging → approval →
      production

#### Task 9: Application security

- [ ] Protect the `main` branch: merges only through a reviewed merge request
      (the playbook now sets push "No one": see "Before the audit")
- [x] Only allow the deploy jobs to run on protected branches
- [x] Keep no credentials in the code: use masked and protected GitLab
      variables
- [ ] Give the deploy account the least privilege it needs (ECR and ECS only):
      `infrastructure/cicd-iam` is ready, see "Before the audit"
- [x] Keep dependencies and tools up to date automatically (Renovate or
      Dependabot): configured in every repository, with its token and a
      weekly pipeline schedule on GitLab
- [x] Scan the Docker images (Trivy)

#### Task 10: Documentation and audit

- [x] Write the final `README.md`: prerequisites, configuration, setup, usage
- [x] Explain the pipeline design and the tools used, with diagrams
- [x] Prepare the audit demo: GitLab with Ansible, the pipelines, and a
      deployment to staging and then production
- [x] Prepare the role play questions and answers

---

### Before the audit (on GitLab and AWS)

- [ ] Apply `infrastructure/cicd-iam` with the administrator key, create its three
      access keys and put them in the three application projects with
      `ansible-gitlab/scripts/gitlab-hardening.sh` (see `infrastructure/cicd-iam/README.md`);
      then run each application's pipeline on `main` once
- [ ] Run `ansible-playbook -i inventory.ec2.ini deploy-gitlab.yml --tags cicd` once:
      `main` becomes push "No one" in all five projects
- [x] Renovate in each project: a project access token (role Developer, scopes `api` and
      `write_repository`) as the masked variable `RENOVATE_TOKEN`, a pipeline schedule on
      `main` with the variable `RENOVATE=true` (for example `0 5 * * 1`), then ▶ once
- [ ] Delete the leftover projects `root/code-keeper` and `root/code-keeper-deletion_scheduled-1`
- [ ] Bring these repository changes into the GitLab projects through merge requests,
      each one merged by the other person
- [ ] Optional: two-factor authentication for aymen, houda and reviewer

### Together

- [ ] Rehearse Appendix A end to end
- [ ] Both understand the whole project, not only our own tasks (Appendix B)
- [ ] Destroy unused resources to keep AWS costs down

`FIGHTING AND BE HAPPY`
