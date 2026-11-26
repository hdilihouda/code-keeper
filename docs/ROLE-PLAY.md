# Role play: questions and answers

You are the DevOps engineer presenting the solution. Answer in your own words; these are the points to cover.

## Pipeline design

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

## Zero downtime and reliability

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

## Testing and scanning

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

## Security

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

## Ansible, Terraform, GitLab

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

## Choices and alternatives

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
