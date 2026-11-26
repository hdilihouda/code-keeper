# api-gateway-app

Public gateway: validates Cognito JWTs, proxies `/api/movies` to inventory-app and publishes `/api/billing` orders to RabbitMQ.

## Layout

- `src/` application code and `requirements.txt`
- `Dockerfile` multi-stage image (non-root user)
- `tests/unit/` unit tests (no external services)
- `tests/integration/` integration tests, run with `docker-compose.test.yml`
- `.env.example` required environment variables

## Run the tests

Unit tests:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r tests/requirements.txt
pytest tests/unit
```

Integration tests (RabbitMQ, with fake Cognito JWKS and fake inventory served by the test runner):

```bash
docker compose -f docker-compose.test.yml up --build \
    --abort-on-container-exit --exit-code-from integration-tests
docker compose -f docker-compose.test.yml down -v
```

## CI/CD pipeline (`.gitlab-ci.yml`)

```mermaid
flowchart LR
    subgraph CI["CI: every push and merge request"]
        B[build] --> T["test<br/>unit + integration"] --> S["scan<br/>Snyk deps + code"] --> C["containerize<br/>build + Trivy scan"]
    end
    subgraph CD["CD: protected default branch only"]
        P["push image to ECR<br/>:sha and :latest"] --> DS[deploy-staging] --> A{"approve-production<br/>manual"} --> DP[deploy-production]
    end
    C --> P
```

| Stage | Job | What it does | When |
|---|---|---|---|
| build | `build` | installs dependencies, byte-compiles the code, packages `dist/*.tar.gz` | every push and merge request |
| test | `unit-tests`, `integration-tests` | pytest unit tests; integration tests with `docker-compose.test.yml` (real database / RabbitMQ) | every push and merge request |
| scan | `scan-dependencies`, `scan-code` | Snyk on `src/requirements.txt` (blocks on high severity) and Snyk Code (reported only) | every push and merge request |
| containerize | `containerize` | builds the Docker image, **scans it with Trivy** (fails on fixable HIGH/CRITICAL), then pushes `:<short-sha>` and `:latest` to ECR | image built and scanned everywhere, **pushed only on the protected default branch** |
| deploy-staging | `deploy-staging` | rolling update of ECS service `api-gateway-service` in the staging cluster | protected default branch, automatically after CI succeeds |
| approval | `approve-production` | manual gate: a Maintainer clicks *play* | protected default branch |
| deploy-production | `deploy-production` | same rolling update in the production cluster | after approval |
| (schedule) | `renovate` | opens merge requests that update dependencies and tools | pipeline schedule with `RENOVATE=true` |

Deployment (`ci/ecs_deploy.py`) registers a new task definition revision with the new image and updates the service with
`minimumHealthyPercent=100` / `maximumPercent=200`: new tasks must pass their container and load-balancer health checks
before the old ones stop, and the deployment circuit breaker rolls back automatically if they do not. The job fails if
ECS rolled the deployment back.

## Security

| Rule | How it is enforced |
|---|---|
| `main` only changes through a reviewed merge request | `main` is protected (nobody pushes, Maintainers merge); merge needs a green pipeline and resolved discussions (set by the `ansible-gitlab` playbook) |
| Deploy jobs only run on protected branches | `rules:` in `.gitlab-ci.yml` require `$CI_COMMIT_REF_PROTECTED == "true"` on the default branch after a push or a Maintainer's "Run pipeline"; AWS keys are *protected* variables, so no other branch can even read them |
| No credentials in the code | only `.env.example` with placeholders is committed; everything else is a masked (and protected) CI/CD variable |
| Least privilege | the pipeline's IAM user only has the permissions the stack needs (ECR push to `cloud-design-*` repositories, ECS deploys, roles `cloud-design-*` passed to ECS tasks only): `infrastructure/bootstrap` |
| Up-to-date dependencies | Renovate (`renovate.json` + the scheduled `renovate` job) |
| Image scanning | Trivy in `containerize` before the push; ECR/Inspector keeps scanning pushed images |

### CI/CD variables

Set once on the `code-keeper` group by the `ansible-gitlab` playbook, so every
application gets them:

| Variable | Masked | Protected | Notes |
|---|---|---|---|
| `ECR_REGISTRY` | no | no | `<account>.dkr.ecr.<region>.amazonaws.com` (needed to name the image, also on merge requests) |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | yes | yes | the pipeline's least-privilege IAM user (`infrastructure/bootstrap`); protected, so only `main` pipelines get them |
| `AWS_DEFAULT_REGION` | no | yes | `eu-north-1` |
| `SNYK_TOKEN` | yes | no | not protected: the scans also run on merge requests |

In this file: the ECS cluster and the ECR repository of each environment
(`cloud-design-stg-cluster` / `cloud-design-stg/api-gateway-app` for staging,
`cloud-design-prd-cluster` / `cloud-design-prd/api-gateway-app` for production).
`containerize` pushes the same image to both repositories, so production runs
exactly what was tested in staging.

`RENOVATE_TOKEN` (project variable, masked): a project access token with `api`
and `write_repository`, only needed by the scheduled `renovate` job.

Runners: CI jobs run on the group's `docker-build-runner` (tags `docker`,
`build`, privileged for Docker-in-Docker); `deploy-staging`,
`approve-production` and `deploy-production` run on the protected
`docker-deploy-runner` (tag `deploy`), which only takes jobs from protected
branches.
