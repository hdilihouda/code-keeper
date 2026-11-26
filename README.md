# Code-Keeper

A complete CI/CD pipeline for the `crud-master` microservices (movie inventory + order billing), on top of the
[`cloud-design`](CLOUD-DESIGN.md) AWS infrastructure. A code change is built, tested, scanned, containerized and
deployed to **staging**, then to **production** after a manual approval, with no downtime.

## Contents

1. [Architecture](#1-architecture)
2. [Repositories](#2-repositories)
3. [Tools and why we chose them](#3-tools-and-why-we-chose-them)
4. [Pipeline design](#4-pipeline-design)
5. [Prerequisites](#5-prerequisites)
6. [Setup](#6-setup)
7. [Usage](#7-usage)
8. [Security](#8-security)
9. [Troubleshooting](#9-troubleshooting)
10. [Status and known limits](#10-status-and-known-limits)
11. [Moving GitLab from a laptop to AWS EC2](#11-moving-gitlab-from-a-laptop-to-aws-ec2)

---

## 1. Architecture

```mermaid
flowchart LR
    dev(["Developer"]) -->|merge request| gl

    subgraph GitLab["Self-hosted GitLab (deployed with Ansible)"]
        gl["Projects + protected main"] --> runner["GitLab Runner<br/>Docker executor"]
    end

    runner -->|push image| ecr[("Amazon ECR")]
    runner -->|"register task definition<br/>+ rolling update"| stg
    runner -->|"after manual approval"| prod

    subgraph AWS["AWS"]
        subgraph stg["Staging: ECS cluster"]
            s1["api-gateway"] --> s2["inventory"]
            s1 --> s3["RabbitMQ"] --> s4["billing"]
        end
        subgraph prod["Production: ECS cluster"]
            p1["api-gateway"] --> p2["inventory"]
            p1 --> p3["RabbitMQ"] --> p4["billing"]
        end
        ecr -.->|image pull| stg
        ecr -.->|image pull| prod
    end
```

Runtime view (one environment): clients sign in with Cognito and call the **api-gateway** over HTTPS (ALB). The gateway
validates the JWT, forwards `/api/movies` to **inventory** (PostgreSQL on RDS) and publishes `/api/billing` orders to
**RabbitMQ**, from which **billing** consumes them and writes to its own PostgreSQL. See [CLOUD-DESIGN.md](CLOUD-DESIGN.md).

## 2. Repositories

The subject asks for one repository per application, and an independent one for the infrastructure.

| Repository | Content | Pipeline |
|---|---|---|
| `inventory-app` | Flask API, `Dockerfile`, unit + integration tests, `ci/` | CI (build, test, scan, containerize) + CD (staging, approval, production) + Renovate |
| `billing-app` | RabbitMQ consumer, same layout | same |
| `api-gateway-app` | gateway (JWT, proxy, publisher), same layout | same |
| `infrastructure` | Terraform (`terraform/`) | Init, Validate, Plan, Apply staging, Approval, Apply production (see [status](#10-status-and-known-limits)) |
| `code-keeper` (this repo) | documentation, Ansible playbook, helper scripts, Terraform source | none |

```
code-keeper/
├── ansible/                 deploy GitLab with Ansible
├── scripts/
│   ├── gitlab-hardening.sh  branch protection, merge rules, masked/protected variables (GitLab API)
│   ├── deploy.sh ...        first-time deployment of the whole AWS stack
├── terraform/
│   ├── aymen/               networking, databases, messaging, monitoring
│   └── houda/               ecr, platform (ECS, ALB, Cognito), cicd-iam (least-privilege CI users)
├── docs/AUDIT.md, docs/ROLE-PLAY.md
└── <app>/                   each application as it is in its own repository
```

Each application repository has the same layout:

```
src/ (code + requirements)   Dockerfile   .gitlab-ci.yml   renovate.json
tests/unit/                  tests/integration/ (+ Dockerfile)   docker-compose.test.yml
ci/ecs_deploy.py             zero-downtime ECS deploy script (+ requirements.txt)
```

## 3. Tools and why we chose them

| Need | Tool | Why |
|---|---|---|
| Source control + CI/CD | **GitLab CE** (self-hosted) | the subject asks for GitLab CI; protected branches/variables, environments, merge requests |
| Provision GitLab | **Ansible** | idempotent, declarative, no agent (`ansible/deploy-gitlab.yml`) |
| Run jobs | **GitLab Runner**, Docker executor | isolated, reproducible job environments; privileged only for Docker-in-Docker |
| Infrastructure | **Terraform** | the whole AWS stack as code, one state per environment (S3 backend) |
| Runtime | **Amazon ECS Fargate** | no servers to patch; rolling updates, health checks and circuit breaker built in |
| Image registry | **Amazon ECR** | private registry next to ECS, IAM-controlled, scanning |
| Tests | **pytest**, **Docker Compose** | unit tests with no services; integration tests with a real PostgreSQL and RabbitMQ |
| Code + dependency scan | **Snyk** | vulnerable dependencies and SAST in one tool, no server to run |
| Image scan | **Trivy** (+ ECR/Inspector) | scans OS packages and libraries before the image reaches the registry |
| Dependency updates | **Renovate** | works on self-hosted GitLab (Dependabot does not) |
| Secrets | GitLab CI/CD variables (masked + protected) | never in the code; protected = only on protected branches |

## 4. Pipeline design

### 4.1 Application pipeline (every application repository)

```mermaid
flowchart LR
    push(["push / merge request"]) --> build
    subgraph CI
        build["build<br/>install, compile, package"] --> test
        test["test<br/>unit-tests · integration-tests"] --> scan
        scan["scan<br/>Snyk dependencies · Snyk code"] --> cont
        cont["containerize<br/>docker build · Trivy scan"]
    end
    cont -->|"protected default branch only"| ecr["push to ECR<br/>:sha and :latest"]
    subgraph CD["CD (protected default branch)"]
        ecr --> ds["deploy-staging"] --> ap{{"approve-production<br/>manual"}} --> dp["deploy-production"]
    end
```

* **Triggers**: every push and every merge request (`workflow:rules`; a branch with an open merge request only runs
  the merge-request pipeline, so nothing runs twice).
* **CI** runs everywhere. **Pushing the image and deploying** only happen on the protected default branch
  (`$CI_COMMIT_REF_PROTECTED == "true"`).
* **CD starts by itself** when CI is green (later stages of the same pipeline). Only the production step waits for a human.
* **`resource_group`** per environment: two pipelines never deploy to the same environment at once.

### 4.2 How a deployment works (zero downtime)

```mermaid
sequenceDiagram
    participant J as deploy job (ci/ecs_deploy.py)
    participant E as ECS service
    participant LB as Load balancer / health checks
    J->>E: describe service, read current task definition
    J->>E: register new revision (only the image changes)
    J->>E: update service (min healthy 100 %, max 200 %)
    E->>E: start NEW tasks next to the old ones
    E->>LB: new tasks must pass container + ALB health checks
    LB-->>E: healthy
    E->>E: stop OLD tasks (connections drained)
    J->>E: poll rolloutState
    alt COMPLETED
        J-->>J: job succeeds
    else FAILED (circuit breaker)
        E->>E: roll back to the previous revision
        J-->>J: job fails
    end
```

The image is identified by the commit (`:<short-sha>`), so every deployment is traceable and a rollback is a
re-deployment of an older tag.

### 4.3 Infrastructure pipeline

```mermaid
flowchart LR
    init --> validate --> plan --> as["apply-staging"] --> ap{{"approval<br/>manual"}} --> ap2["apply-production"]
```

Init (providers + S3 backend), Validate (`fmt -check`, `validate`), Plan (plan kept as an artifact), Apply to staging,
manual approval, Apply to production, and a manual `destroy`. The two environments use the same Terraform with a
different `project_name` and their own state file.

## 5. Prerequisites

| Tool | Version | Used for |
|---|---|---|
| Docker (or Podman with `docker` alias) + Compose v2 | 24+ | GitLab, runner, integration tests |
| Ansible | 2.15+ | deploy GitLab |
| Terraform | >= 1.11 | AWS infrastructure |
| AWS CLI v2 + an AWS account | | access keys for the first deployment |
| Python | 3.12 | run the unit tests locally |
| A Snyk account (free) | | `SNYK_TOKEN` |

A machine for GitLab with about 4 GB of RAM free and ports 8929 (HTTP), 2224 (SSH) open.

## 6. Setup

### 6.1 Deploy GitLab with Ansible

```bash
ansible-playbook -i ansible/inventory.ini ansible/deploy-gitlab.yml
docker logs -f gitlab          # wait until it says "gitlab Reconfigured!" (a few minutes)
docker exec gitlab grep 'Password:' /etc/gitlab/initial_root_password      # first root password
```

Open `http://<host>:8929`, sign in as `root`, change the password, disable public sign-up
(Admin > Settings > General > Sign-up restrictions) and create the users (Aymen, Houda, reviewer).
Then create the projects `inventory-app`, `billing-app`, `api-gateway-app`, `infrastructure`.

### 6.2 Register a runner

Create a runner in *Admin > CI/CD > Runners > New instance runner* (tags `docker`), then:

```bash
docker run -d --name gitlab-runner --restart always \
  -v /var/run/docker.sock:/var/run/docker.sock -v gitlab-runner-config:/etc/gitlab-runner \
  gitlab/gitlab-runner:latest
docker exec gitlab-runner gitlab-runner register --non-interactive \
  --url http://<host>:8929 --token <runner-token> \
  --executor docker --docker-image docker:27 --docker-privileged
```

`--docker-privileged` is required for the `docker:27-dind` service used to build images and run the integration tests.

### 6.3 Create the AWS identities for the pipelines (least privilege)

```bash
cd terraform/houda/cicd-iam && terraform init && terraform apply
aws iam create-access-key --user-name cloud-design-ci-ecr-push
aws iam create-access-key --user-name cloud-design-ci-deploy-staging
aws iam create-access-key --user-name cloud-design-ci-deploy-production
```

Details and the exact permissions: [terraform/houda/cicd-iam/README.md](terraform/houda/cicd-iam/README.md).

### 6.4 Deploy the staging and production infrastructure

Follow [CLOUD-DESIGN.md section 5](CLOUD-DESIGN.md#5-commands) once per environment, with a different `project_name`
(`cloud-design-staging`, `cloud-design-production`) so that clusters, roles and state files do not collide.

### 6.5 Push the repositories

```bash
cd inventory-app
git remote add gitlab http://<host>:8929/root/inventory-app.git
git push -u gitlab main            # the same for billing-app and api-gateway-app
```

### 6.6 Apply the security settings and variables

```bash
export GITLAB_URL=http://<host>:8929
export GITLAB_TOKEN=<personal access token with api scope>     # never commit it
export ECR_REGISTRY=<account>.dkr.ecr.<region>.amazonaws.com
export SNYK_TOKEN=...  RENOVATE_TOKEN=...
export PUSH_KEY_ID=...  PUSH_KEY_SECRET=...
export STAGING_KEY_ID=...  STAGING_KEY_SECRET=...  STAGING_CLUSTER=cloud-design-staging-cluster
export PRODUCTION_KEY_ID=...  PRODUCTION_KEY_SECRET=...  PRODUCTION_CLUSTER=cloud-design-production-cluster
DRY_RUN=1 scripts/gitlab-hardening.sh      # preview
scripts/gitlab-hardening.sh                # apply
```

This protects `main`, sets the merge-request rules and creates every CI/CD variable as masked and/or protected.
The variables are also listed in each application's README.

### 6.7 Schedule Renovate

In each application project: *Build > Pipeline schedules > New schedule*, for example every night, with the variable
`RENOVATE=true`.

## 7. Usage

**Ship a change**

```bash
git switch -c fix-title-search
# ... edit the code and tests ...
git push -u gitlab fix-title-search        # CI runs on the branch
```

1. Open a merge request. CI (build, test, scan, image build + Trivy) runs; nothing is pushed or deployed.
2. A reviewer reads the change, resolves the discussions and merges (only Maintainers can; the pipeline must be green).
3. The pipeline on `main` pushes the image to ECR and **deploys to staging** by itself.
4. Check staging (`/health`, the Postman collection in `api-gateway-app/postman/`).
5. In the pipeline, a Maintainer plays **approve-production**; the **deploy-production** job rolls the change out.

**Run the tests locally**

```bash
cd inventory-app
python -m venv .venv && . .venv/bin/activate && pip install -r tests/requirements.txt
pytest tests/unit
docker compose -f docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from integration-tests
docker compose -f docker-compose.test.yml down -v
```

**Roll back**: re-run the `deploy-production` job of an older green pipeline (it deploys that commit's image), or
let ECS do it: a failing rollout is rolled back automatically.

## 8. Security

| Guideline | Implementation |
|---|---|
| Restrict triggers to protected branches | `main` is protected (no direct push, Maintainers merge, no force-push). Push to ECR and all deploy jobs require `$CI_COMMIT_REF_PROTECTED == "true"` |
| Separate credentials from code | no secret in any repository (`.env`, `*.tfvars` are ignored; `.env.example` has placeholders). AWS keys, Snyk and Renovate tokens are masked CI/CD variables; AWS keys are also *protected*. Application secrets live in AWS Secrets Manager and reach containers as ECS `secrets` |
| Least privilege | three dedicated IAM users: ECR push only, and one deploy user per environment that can only update that environment's ECS services (and pass its task roles to ECS). Containers run as a non-root user; ECS task roles can read only their own secrets |
| Update dependencies and tools | Renovate merge requests (Python packages, Docker base images, CI tool images); Snyk blocks high-severity dependencies; Trivy blocks fixable HIGH/CRITICAL image vulnerabilities; ECR/Inspector re-scans pushed images continuously |
| Review before production | merge request review + a manual `approve-production` gate |

GitLab CE does not include *required approvals* or *protected environments* (Premium). Here the review is enforced
by letting only Maintainers merge into the protected `main`, and the approval job is a manual job on the protected
branch, which only users allowed to push or merge to `main` can play.

## 9. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `containerize` fails: `Cannot connect to the Docker daemon` | the runner is not privileged: register it with `--docker-privileged` |
| `scan-dependencies` fails: `SNYK_TOKEN is not set` | create the variable (masked, not protected) |
| `containerize` fails at Trivy | the image has a fixable HIGH/CRITICAL vulnerability: update the base image or the dependency (Renovate usually already opened a merge request) |
| Deploy job: `AccessDenied` on `RegisterTaskDefinition`/`PassRole` | the IAM user is for the wrong environment, or the cluster/role names differ from `terraform/houda/cicd-iam/variables.tf` |
| Deploy job: `rolloutState FAILED` | the new tasks failed their health check and ECS rolled back: read the task logs in CloudWatch (`/ecs/<project>`) |
| Deploy jobs do not appear in the pipeline | not the protected default branch, or the pipeline was created by a merge request / schedule |
| After `terraform apply`, the service runs an older image | Terraform owns the task definition: it moves the service back to the `:latest` image. Re-run the deploy job, or pass `-var image_tag=<sha>` |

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
| Terraform drift | the CD changes the task definition outside Terraform (see Troubleshooting) |

## 11. Moving GitLab from a laptop to AWS EC2

How we moved our GitLab from Aymen's laptop (`http://10.1.15.3:8929`) to an
AWS EC2 server (`http://16.192.0.143:8929`), keeping every project, merge
request, pipeline, CI/CD variable and user password. Follow it in order; each
step says what it does and why.

```
BEFORE                                     AFTER
Aymen's laptop  10.1.15.3:8929     ──►     AWS EC2  16.192.0.143:8929
 - down when the laptop is off              - runs all the time
 - only reachable on the school network     - fixed public IP (Elastic IP)
 - runners on the laptop                    - firewall: the team's IPs only
                                            - 2 runners on the server
```

### 11.1 Overview

| Part | Tool | Result |
|------|------|--------|
| Back up the old GitLab | `backup-gitlab.yml` (on the laptop) | `<id>_<date>_19.6.1_gitlab_backup.tar` + `gitlab-secrets.json` |
| Create the server | Terraform (`terraform/` (in the `ansible-gitlab` repository)) | key pair, security group, EC2 instance, Elastic IP, `inventory.ec2.ini` |
| Install GitLab and restore | Ansible (`deploy-gitlab.yml`) | GitLab 19.6.1, the backup restored, users, group variables, 2 runners |
| Switch the repositories | `git remote set-url` | every clone points to the new URL |

The backup and the new GitLab **must be the same version** (19.6.1, pinned in
`deploy-gitlab.yml`). A backup cannot be restored into a newer or older GitLab.

### 11.2 Prerequisites

On the machine that runs Terraform and Ansible:

| Tool | Check | Install |
|------|-------|---------|
| Terraform >= 1.11 | `terraform version` | binary from releases.hashicorp.com, checksum verified, in `~/.local/bin` |
| Python 3 + Ansible | `~/ansible-venv/bin/ansible-playbook --version` | `python3 -m venv ~/ansible-venv && ~/ansible-venv/bin/pip install -r requirements.txt` |
| SSH key for the server | `ls ~/.ssh/gitlab-ec2*` | `ssh-keygen -t ed25519 -N "" -f ~/.ssh/gitlab-ec2` |

Credentials (never in a file that is committed, never in a chat):

| What | Used by | Notes |
|------|---------|-------|
| AWS **administrator** key | Terraform | the pipeline user cannot create EC2 instances |
| AWS **pipeline user** key (`gitlab-ci-terraform`) | Ansible, stored as a GitLab group variable | least privilege; never the administrator key |
| Snyk token, alert email | Ansible, stored as group variables | the alert email receives the CloudWatch alarms |

Load them in the terminal with prompts, so they are not shown or saved in the
shell history, and remove any quotes pasted with them:

```bash
read -r  "AWS_ACCESS_KEY_ID?Access key ID: "
read -rs "AWS_SECRET_ACCESS_KEY?Secret access key: "; echo
AWS_ACCESS_KEY_ID=${AWS_ACCESS_KEY_ID//[\"\' ]/}
AWS_SECRET_ACCESS_KEY=${AWS_SECRET_ACCESS_KEY//[\"\' ]/}
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION=eu-north-1
echo "ID ${AWS_ACCESS_KEY_ID[1,4]} len ${#AWS_ACCESS_KEY_ID} / secret len ${#AWS_SECRET_ACCESS_KEY}"   # AKIA, 20, 40
```

### 11.3 Back up the old GitLab

On the old host (Aymen's laptop), run `backup-gitlab.yml`. It produces two files:

| File | Contains |
|------|----------|
| `<id>_<date>_19.6.1_gitlab_backup.tar` | database, repositories, uploads, CI data |
| `gitlab-secrets.json` | keys that decrypt the CI/CD variables, runner tokens and two-factor secrets |

Both are secret. Send them **privately** (a direct message), never through git
or a shared channel. On the receiving laptop: `chmod 600 gitlab-secrets.json`.

### 11.4 Create the server with Terraform

What `terraform/` creates:

| Resource | Value |
|----------|-------|
| `aws_key_pair` | the public key `~/.ssh/gitlab-ec2.pub` |
| `aws_security_group` | ports 22 (SSH), 8929 (web), 2224 (git over SSH) **only from `allowed_cidrs`**; all outbound |
| `aws_instance` | Ubuntu 24.04, `m7i-flex.large` (2 vCPU, 8 GB) + 4 GB swap, 60 GB encrypted gp3, IMDSv2 only |
| `aws_eip` | fixed public IP: the GitLab URL never changes |
| `local_file` | `inventory.ec2.ini` for Ansible |

With the **administrator** key loaded (section 11.2):

```bash
cd terraform
terraform init -backend-config=backend.hcl
terraform plan  -var 'allowed_cidrs=["154.144.252.168/30","16.192.0.143/32"]' -var 'instance_type=m7i-flex.large'
terraform apply -var 'allowed_cidrs=["154.144.252.168/30","16.192.0.143/32"]' -var 'instance_type=m7i-flex.large'
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
cd ..
```

- Read the plan before `apply`: the first time it is `5 to add, 0 to change, 0 to destroy`.
- `154.144.252.168/30`: the school network, which goes out through several
  public IPs (.168, .169, .170).
- `16.192.0.143/32`: the server's own Elastic IP. The runners reach GitLab
  through its public URL, so the server must be allowed to call itself.
- Always pass the same `-var` values, or Terraform tries to change them back.

Check SSH after about one minute (first boot):

```bash
ssh -i ~/.ssh/gitlab-ec2 ubuntu@16.192.0.143 true
```

### 11.5 Install GitLab and restore the backup with Ansible

In a terminal with the **pipeline user** key, the Snyk token and the alert
email loaded (section 11.2; **not** the administrator key, because whatever is in
the terminal is stored in GitLab):

```bash
read -rs "SNYK_TOKEN?Snyk token: "; echo
read -r  "TF_VAR_alert_email?Alert email: "
export SNYK_TOKEN TF_VAR_alert_email ECR_REGISTRY=008041477168.dkr.ecr.eu-north-1.amazonaws.com

~/ansible-venv/bin/ansible-playbook -i inventory.ec2.ini deploy-gitlab.yml \
  -e gitlab_restore_backup=$HOME/Downloads/<id>_<date>_19.6.1_gitlab_backup.tar \
  -e gitlab_restore_secrets=$HOME/Downloads/gitlab-secrets.json
```

What the playbook does, in order:

1. Installs Docker and Docker Compose.
2. Starts GitLab CE **19.6.1** (Docker Compose) and waits until it answers.
3. **Restore** (`tasks/restore-backup.yml`): checks both files exist and that
   the backup version matches the running GitLab, copies them to the server,
   puts `gitlab-secrets.json` in place, stops the services that write to the
   database, runs `gitlab-backup restore`, restarts GitLab, deletes the copies
   and leaves a marker so the same backup is never restored twice.
4. Creates the missing users, the `code-keeper` group and its projects (the
   restored ones are left untouched), protects `main`, creates the
   `staging` and `production` environments.
5. Sets the group CI/CD variables from the terminal's environment
   (AWS keys: masked + protected).
6. Registers the two runners for the new URL:
   `docker-build-runner` (tags `docker,build`, privileged for Docker-in-Docker)
   and `docker-deploy-runner` (tag `deploy`, protected branches only).

The first run takes 15 to 20 minutes (GitLab's first boot and the restore) and
ends with `GitLab is up at http://16.192.0.143:8929`. Users sign in with their
**old** passwords.

Then run the playbook a second time **without** the restore options. The
recap must show `changed=0` (idempotent).

### 11.6 Point the local repositories to the new GitLab

In each clone (`inventory-app`, `billing-app`, `api-gateway-app`, `infrastructure`, `ansible-gitlab`):

```bash
git remote -v                       # find the remote that points to 10.1.15.3
git remote set-url origin http://16.192.0.143:8929/code-keeper/<repository>.git
git fetch origin
git status                          # push any commit made after the backup
```

Git asks for the GitLab username and password on the first fetch or push.

### 11.7 Check the result

```bash
ansible-playbook -i inventory.ec2.ini --list-tasks deploy-gitlab.yml

ssh -i ~/.ssh/gitlab-ec2 ubuntu@16.192.0.143
  systemctl status docker --no-pager
  docker compose -f ~/gitlab-docker/docker-compose.yml ps
  docker exec gitlab-runner gitlab-runner verify      # both runners "is valid"
```

Do **not** run `gitlab-runner list`: it prints the runner tokens.

In the browser:

- `http://16.192.0.143:8929` loads and the old passwords work.
- Group `code-keeper`: the 5 projects with all their branches, merge requests and pipelines.
- Group `code-keeper` > Build > Runners: both runners online.
- Group `code-keeper` > Settings > CI/CD > Variables: the variables are there.

### 11.8 Problems we hit and how we fixed them

| Symptom | Cause | Fix |
|---------|-------|-----|
| `InvalidClientTokenId` | the example text, then quotes pasted with the real keys | the `read` prompts and the quote removal in section 11.2 |
| `Your query returned no results` for `data.aws_ami.ubuntu` | 1. the account's EC2 **Allowed AMIs** setting only allowed Amazon images<br>2. in this account the Ubuntu 24.04 image is owned by `099720109477`, not `099720108477` | 1. EC2 > Settings > Allowed AMIs: criteria `{"ImageCriteria":[{"ImageProviders":["amazon","099720108477"]}]}`<br>2. `owners = ["099720109477"]` in `terraform/main.tf` |
| `The specified instance type is not eligible for Free Tier` | the account is on the AWS free plan, which refuses `t3.large` | `-var 'instance_type=m7i-flex.large'`: same 8 GB of memory, free-plan eligible |
| SSH or Ansible `Connection timed out`, but only sometimes | the school network uses 3 public IPs and the firewall allowed only one | `allowed_cidrs` = `154.144.252.168/30` |
| `Register the runner with the Docker executor` fails (output hidden) | the runner calls GitLab's public URL; that traffic comes back through the firewall, which did not allow the server itself | add the Elastic IP `16.192.0.143/32` to `allowed_cidrs` |
| Second run: `Operation not permitted: .../gitlab-docker/config` | the task forced `mode: "0755"` on a folder GitLab had taken over (root, 0775) | remove `mode` from "Create GitLab persistent directories" |
| Backup 19.6.1 but the server runs 19.6.2 | the first run used `gitlab/gitlab-ce:latest` | pin `19.6.1-ce.0`; wipe the new, still empty server (`docker compose down`, remove `config data logs runner`) and run again with the restore |
| `http://16.192.0.143:8929` "refused to connect" | GitLab not installed yet | normal before the playbook has run |

All three fixes are now in `ansible-gitlab`: the `owners` fix and the security
group rule for the Elastic IP itself in `terraform/main.tf` (so
`16.192.0.143/32` no longer has to be passed by hand), and the `mode` removal
in `deploy-gitlab.yml` (so the playbook can run again on a running GitLab).

### 11.9 Security rules

- Never commit or print secrets: AWS keys, tokens, passwords, `gitlab-secrets.json`, the backup.
- Never open the security group to `0.0.0.0/0`: GitLab is served over plain HTTP.
- The pipeline user (`gitlab-ci-terraform`) never gets `AdministratorAccess`;
  the administrator key is only used for Terraform, then `unset`.
- Generated passwords: `~/gitlab-docker/user_passwords.txt` on the server
  (root's in `~/gitlab-docker/config/initial_root_password`, deleted by GitLab
  after 24 hours). After a restore, the old passwords apply.

### 11.10 Cost and clean-up

- About **$0.10/hour** while the instance runs (instance, disk, IP), taken
  from the free-plan credits. Stop the instance when it is not needed.
- To remove everything: `terraform destroy` in `terraform/` with the same
  `-var` values. This deletes the server and its data: back it up first.
