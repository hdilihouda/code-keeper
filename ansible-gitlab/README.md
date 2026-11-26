# ansible-gitlab

One Ansible playbook that installs and configures the team's GitLab and its
Runners: run it on a fresh Ubuntu host and you get a working GitLab with the
users, the `code-keeper` group and its five projects, the CI/CD settings and
two registered Docker runners. Running it again changes nothing
(it is idempotent), so it is also how the configuration is kept in shape.

## What it builds

```mermaid
flowchart LR
  op["Operator laptop<br/>ansible-playbook"] -- SSH --> host

  subgraph host["GitLab host (Ubuntu, EC2 or local)"]
    direction TB
    docker[("Docker Engine<br/>+ Compose")]
    gitlab["gitlab container<br/>GitLab CE :8929 (HTTP), :2224 (SSH)"]
    runner["gitlab-runner container"]
    docker --- gitlab
    docker --- runner
    runner -- "starts one container per job<br/>(Docker executor)" --> jobs["job containers"]
  end

  runner -- "polls for jobs" --> gitlab
  dev["Developers<br/>aymen, houda, reviewer"] -- "git push / merge requests" --> gitlab
  jobs -- "terraform, docker push" --> aws[("AWS<br/>staging / production")]
```

| Section (tag) | What the playbook does |
|---------------|------------------------|
| `docker` | Installs Docker Engine and the Compose plugin from Docker's apt repository (skipped when Docker already works), starts it at boot, lets the deploy user use it without sudo |
| `gitlab` | Writes `~/gitlab-docker/docker-compose.yml`, starts GitLab CE with persistent `config/`, `logs/`, `data/` volumes, waits until it answers |
| `users` | Disables public sign-up, creates the users `aymen`, `houda` (admins) and `reviewer`; generated passwords go to `~/gitlab-docker/user_passwords.txt` on the host (mode 0600), never to git |
| `projects` | Creates the private `code-keeper` group and its projects `ansible-gitlab`, `infrastructure`, `inventory-app`, `billing-app`, `api-gateway-app`; aymen and houda are Maintainers, reviewer is Developer; a merge request can only be merged when its pipeline passed and all discussions are resolved |
| `cicd` | Protects `main` on every project (nobody pushes to it, Maintainers merge, no force push), creates the `staging` and `production` environments, sets the group CI/CD variables (protected and masked) |
| `runners` | Starts the `gitlab-runner` container and registers two group runners with the Docker executor (below), up to 4 jobs at a time; a runner whose settings changed in the playbook is registered again |

### Runners

| Runner | Tags | Protected | Used by |
|--------|------|-----------|---------|
| `docker-build-runner` | `docker`, `build` | no | build, test, scan, plan jobs on any branch and merge request; **privileged**, for the applications' Docker-in-Docker jobs (image build, integration tests) |
| `docker-deploy-runner` | `deploy` | yes | apply / deploy / destroy jobs; only takes jobs on protected branches (`main`); not privileged |

Neither runner takes untagged jobs, so every job states where it runs, and a
deploy job can never run from an unprotected branch.

### CI/CD variables

Set on the `code-keeper` group, so every project's pipeline gets them.
**Protected** variables only reach pipelines on protected branches; **masked**
ones are hidden in job logs.

| Variable | Protected | Masked | Value comes from | Used by |
|----------|-----------|--------|------------------|---------|
| `AWS_ACCESS_KEY_ID` | yes | yes | `$AWS_ACCESS_KEY_ID` on the operator's machine | infrastructure, application deploys |
| `AWS_SECRET_ACCESS_KEY` | yes | yes | `$AWS_SECRET_ACCESS_KEY` | infrastructure, application deploys |
| `AWS_DEFAULT_REGION` | yes | no | `$AWS_DEFAULT_REGION`, default `eu-north-1` | all |
| `TF_VAR_alert_email` | yes | yes | `$TF_VAR_alert_email` | infrastructure (alarm emails) |
| `ECR_REGISTRY` | no | no | `$ECR_REGISTRY` (`<account>.dkr.ecr.<region>.amazonaws.com`) | applications (image names, also on merge requests) |
| `SNYK_TOKEN` | no | yes | `$SNYK_TOKEN` | applications' Snyk scans (also on merge requests) |

Values are read from the environment when the playbook runs; a variable that
is not exported is skipped and keeps its current value in GitLab. (On our
GitLab, `SNYK_TOKEN` was set once by hand as an instance variable, *Admin →
CI/CD → Variables*, masked: same effect, every project gets it.)

The application projects also get their own AWS keys as **project**
variables, which take precedence over the group's: least-privilege users
that can only push to ECR or deploy to one environment
(`infrastructure/cicd-iam`, set with `scripts/gitlab-hardening.sh`).

## Repository layout

```
deploy-gitlab.yml           the playbook (variables at the top)
backup-gitlab.yml           backs up a GitLab and copies the backup to the Ansible machine
tasks/register-runner.yml   creates and registers one runner (looped over the runners)
tasks/restore-backup.yml    restores a backup into a new GitLab (deploy-gitlab.yml -e gitlab_restore_backup=...)
inventory.ini               the GitLab host(s): local machine or EC2
ansible.cfg                 uses inventory.ini by default
requirements.txt            Ansible version for the control machine
.gitlab-ci.yml              syntax check and task list on every merge request and on main
renovate.json               Renovate configuration (dependency updates)
terraform/                  the AWS EC2 host (instance, security group, fixed IP) + generated inventory.ec2.ini
scripts/up.sh               builds everything: EC2 host, GitLab + runners (restores the latest backup on a new host), optionally both environments
scripts/down.sh             tears everything down: GitLab backup, production, staging, EC2 host
```

## Prerequisites

- **Control machine** (where you run Ansible): Python 3.10+, then
  ```
  python3 -m venv ~/ansible-venv
  ~/ansible-venv/bin/pip install -r requirements.txt
  ```
  Only `ansible.builtin` modules are used: no collection to install.
- **GitLab host**: Ubuntu 22.04 or 24.04, at least 8 GB RAM, Python 3, a
  user with sudo, TCP 8929 (web), 2224 (git over SSH) and 22 (Ansible) open
  to the team. On AWS, `terraform/` creates one (below).

## Usage

1. Choose the host in `inventory.ini`:
   ```ini
   [gitlab]
   gitlab-ec2 ansible_host=<public IP> ansible_user=ubuntu ansible_ssh_private_key_file=~/.ssh/<key>.pem
   ```
   For the machine you are on, use the `gitlab-local` line
   (`ansible_connection=local`). With rootless Podman instead of Docker, set
   `gitlab_runner_docker_sock` to the Podman socket, as that line does.

2. Export the CI/CD variable values (skip any you do not want to change):
   ```
   export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_DEFAULT_REGION=eu-north-1
   export TF_VAR_alert_email=you@example.com
   export ECR_REGISTRY=<account>.dkr.ecr.eu-north-1.amazonaws.com SNYK_TOKEN=...
   ```

3. Run it:
   ```
   ~/ansible-venv/bin/ansible-playbook deploy-gitlab.yml
   ```
   The first run takes 5-10 minutes (GitLab's first boot). It ends with the
   GitLab URL. Sign in as `root` with the password in
   `~/gitlab-docker/config/initial_root_password` on the host (GitLab deletes
   that file after 24 hours), or as a user from `~/gitlab-docker/user_passwords.txt`.

Run only one part with tags, for example `--tags runners` or `--tags cicd`.
Every value (users, projects, ports, runners, image) is a variable at the top
of `deploy-gitlab.yml`.

## Deploying on AWS EC2

`terraform/` creates the host; the playbook then installs everything on it
(real Docker, so the runners keep Docker-in-Docker).

| Resource | Value |
|----------|-------|
| Instance | Ubuntu 24.04, `t3.large` (2 vCPU, 8 GB) + 4 GB swap, 60 GB encrypted gp3 disk, IMDSv2 only |
| Address | Elastic IP: GitLab's URL never changes (`external_url` and every git remote use it) |
| Access | security group: ports 22, 8929, 2224 **only from `allowed_cidrs`** (default: the IP of the machine running terraform). GitLab is served over plain HTTP, so it is never opened to the whole internet |
| State | S3, key `gitlab/terraform.tfstate` (the pipeline user cannot read or write it) |

Cost: about $0.09/hour while it runs (instance, disk, IP); stop the instance
when it is not needed.

With an AWS administrator's credentials (the pipeline user cannot launch
instances, on purpose):

```
ssh-keygen -t ed25519 -N "" -f ~/.ssh/gitlab-ec2        # once: the key Ansible logs in with

cd terraform
terraform init -backend-config=backend.hcl
terraform apply -var 'allowed_cidrs=["<your IP>/32","<teammate IP>/32"]'
cd ..

export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...   # the pipeline user's key (GitLab variables)
export AWS_DEFAULT_REGION=eu-north-1 TF_VAR_alert_email=... ECR_REGISTRY=... SNYK_TOKEN=...
ansible-playbook -i inventory.ec2.ini deploy-gitlab.yml
```

`terraform apply` writes `inventory.ec2.ini` with the host's IP and key. The
first playbook run takes 10-15 minutes and ends with the GitLab URL; the
generated passwords are in `~/gitlab-docker/user_passwords.txt` on the host
(`ssh -i ~/.ssh/gitlab-ec2 ubuntu@<ip>`).

It is a new GitLab: push the repositories to it (`git remote set-url origin
http://<ip>:8929/code-keeper/<repository>.git`, then `git push --all`).
Nobody may push to `main` by default, so for this first push run the
playbook with `--tags cicd -e gitlab_protected_branch_push_level=40`, push,
then run `--tags cicd` again without it.

To remove it: `terraform destroy` in `terraform/`.

## Checking a deployment

```
ansible-playbook --list-tasks deploy-gitlab.yml     # what the playbook does, by tag
ansible-playbook --list-tags deploy-gitlab.yml
ansible-playbook deploy-gitlab.yml                  # second run: changed=0
```

On the GitLab host:

```
systemctl status docker                              # Docker installed, enabled and running
docker compose -f ~/gitlab-docker/docker-compose.yml ps
docker exec gitlab gitlab-ctl status                 # GitLab's own services inside the container
docker exec gitlab-runner gitlab-runner verify       # both runners registered and able to reach GitLab
# (avoid `gitlab-runner list` in front of others: it prints the runner tokens)
```

In GitLab: **code-keeper → Build → Runners** shows both runners online, and
each job page shows which runner ran it.

## Security

- Public sign-up is off; only the users above exist.
- `main` is protected on every project: nobody pushes to it directly
  (`gitlab_protected_branch_push_level: 0`), every change arrives through a
  merge request that needs a green pipeline and resolved discussions, and
  only Maintainers merge.
- Credentials are never in this repository: user passwords are generated on
  the host, CI/CD secrets come from the operator's environment and are stored
  in GitLab as protected, masked variables, runner tokens are hidden from the
  Ansible output.
- Deploy jobs only run on the protected runner, which only takes jobs from
  protected branches.
- The pipeline's AWS user has least-privilege permissions (see the
  `infrastructure` repository, `bootstrap/`).

## Keeping dependencies up to date

- **Renovate** (`renovate.json`, `renovate` job) proposes merge requests for
  new `ansible-core` versions (`requirements.txt`) and the CI image; each goes
  through the pipeline's checks and review. Setup: a project access token
  (`api`, `write_repository`) as the masked variable `RENOVATE_TOKEN`, then a
  pipeline schedule on `main` with `RENOVATE=true`.
- Versions are pinned (`requirements.txt`), so nothing changes unreviewed.

## Build it all, tear it all down

Two scripts drive the steps above, with an AWS administrator's credentials
exported (the pipeline user cannot create or delete EC2 instances):

```
scripts/up.sh            # EC2 host + GitLab + runners
scripts/up.sh --infra    # ... + staging and production (export TF_VAR_alert_email)
scripts/down.sh          # backup GitLab, destroy production, staging and the host
scripts/down.sh --keep-gitlab   # only the environments (the most expensive part)
```

`up.sh` only creates what is missing, so it is safe to run again. It adds the
current machine's IP to the networks allowed to reach GitLab (plus
`ALLOWED_CIDRS="a.b.c.d/32,..."`), never removes one. It restores the latest
backup from `~/gitlab-backups` only on a new host, never over a running
GitLab. A host created by someone else needs their SSH key in
`~/.ssh/gitlab-ec2`.

`down.sh` asks you to type `destroy`. It keeps the S3 state bucket, the IAM
users and `~/gitlab-backups`; the databases' data and the images are lost
(the pipelines rebuild the images).

## Moving GitLab to another host

A new GitLab starts empty. To keep everything (repositories, users and their
passwords, merge requests, pipelines and job logs, CI/CD variables), back up
the old one and restore it on the new one, both with Ansible:

```
# 1. on the old host: backup + gitlab-secrets.json copied to ~/gitlab-backups (mode 0600)
ansible-playbook backup-gitlab.yml

# 2. on the new host (here EC2, created by terraform/): install, restore, configure
ansible-playbook -i inventory.ec2.ini deploy-gitlab.yml \
  -e gitlab_restore_backup=~/gitlab-backups/<timestamp>_<date>_19.6.1_gitlab_backup.tar \
  -e gitlab_restore_secrets=~/gitlab-backups/gitlab-secrets.json
```

The restore runs right after GitLab is up and before the configuration tasks,
which then run over the restored data (the runners are registered again for
the new host). It checks that the backup comes from the same GitLab version
as `gitlab_image`, and runs once per backup (a `restored-<backup>` marker is
left in `~/gitlab-docker`). Do not push to the old GitLab after the backup,
then point the git remotes to the new one:
`git remote set-url origin http://<new host>:8929/code-keeper/<repository>.git`.

`gitlab-secrets.json` decrypts the CI/CD variables: keep it, and the backup,
out of git and readable only by you.

## Updating GitLab and the runner

The versions are pinned in `deploy-gitlab.yml` (`gitlab_image`,
`gitlab_runner_image`): a backup only restores into the same version, and an
upgrade is a reviewed change. Renovate proposes each new GitLab and Runner
version as a merge request (one minor version at a time). To upgrade: back up
(`ansible-playbook backup-gitlab.yml`), merge the version change, run the
playbook again. Follow GitLab's upgrade path when jumping versions.
