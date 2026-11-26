# Audit demo

About 25 minutes. Run through section 0 the day before and again one hour before the audit.

## 0. Before the audit (checklist)

- [ ] GitLab is up: `docker ps | grep gitlab` (if it is stopped: `docker start gitlab`, wait 2-3 minutes) and `http://<host>:8929` answers
- [ ] The runner is online: *Admin > CI/CD > Runners* shows a green dot
- [ ] Both team members and a reviewer can sign in; public sign-up is disabled
- [ ] The 4 projects exist (`inventory-app`, `billing-app`, `api-gateway-app`, `infrastructure`) and `main` is protected in each
- [ ] The CI/CD variables exist (masked/protected as in the README); `SNYK_TOKEN` works
- [ ] Staging **and** production are deployed and `curl -k https://<alb>/health` answers for both
- [ ] The last pipeline of every application is **green** (run one the day before; fix Snyk/Trivy findings now, not live)
- [ ] AWS: no leftover resources you do not need (cost), console open on ECS and ECR
- [ ] A small, visible change is ready (for example the `message` of the `/health` response, or a log line)
- [ ] Terminal ready with the repository checked out; browser tabs: GitLab, AWS ECS, the staging and production URLs

## 1. GitLab deployed with Ansible (5 min)

1. Show `ansible-gitlab/deploy-gitlab.yml` and explain it: Docker install, persistent directories, `docker-compose.yml` for GitLab CE, users, group and projects, protected branches, CI/CD variables, the two runners (`tasks/register-runner.yml`).
2. Run it live (it is idempotent, so on a running GitLab it reports no change). Check first that `ansible-gitlab/inventory.ini` points to the EC2 host, not the local line:
   ```bash
   cd ansible-gitlab && ansible-playbook -i inventory.ini deploy-gitlab.yml
   ```
3. In GitLab show: users (Aymen, Houda, reviewer), sign-up disabled, the projects, the runner.
4. **Say**: what is automated by Ansible and what is still manual (see README section 10) - be upfront.

## 2. The repositories and the pipelines (5 min)

1. One repository per application: show the layout (`src/`, `Dockerfile`, `tests/`, `.gitlab-ci.yml`, `ci/`).
2. Open `.gitlab-ci.yml` of one application and walk through the stages with the diagram in the README:
   build, test (unit + integration), scan (Snyk), containerize (build + Trivy), deploy-staging, approval, deploy-production.
3. Show the settings that secure it: protected `main`, merge request rules, *CI/CD > Variables* (masked / protected).
4. Show the infrastructure repository and its pipeline (init, validate, plan, apply staging, approval, apply production).

## 3. Live change: code -> staging -> approval -> production (10 min)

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

## 4. Security and automation (3 min)

- Trivy result in the `containerize` log; Snyk result in the `scan-*` jobs; ECR scan findings in the console.
- IAM: the pipelines use the `gitlab-ci-terraform` user (key in the GitLab group variables). Show its three scoped policies in `infrastructure/bootstrap/policies/`: only `cloud-design-*` resources, no IAM users or keys, no EC2, and its own permissions are out of its reach. Then show `terraform/houda/cicd-iam`: the next step, written but not applied yet, with one ECR-push user and one deploy user per environment.
- Renovate: show the schedule and a merge request it opened.
- Show that no secret is in any repository (`git grep -i secret`, `.env.example`).

## 5. If something goes wrong

| Problem | Do this |
|---|---|
| GitLab unreachable | `docker start gitlab`; wait; meanwhile show the files and the last green pipelines |
| Runner offline | `docker restart gitlab-runner`; check the token with `docker exec gitlab-runner gitlab-runner verify` |
| A job fails live | read the log aloud, explain the cause (the Troubleshooting table in the README); re-run if it is a flake |
| Deployment rolled back | good story: show the circuit breaker did its job, and read the task logs |
| AWS slow | show a previous successful deployment in the pipeline history and ECS *Deployments* tab |
