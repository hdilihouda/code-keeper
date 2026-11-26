# cicd-iam: least-privilege AWS users for the application pipelines

The infrastructure pipeline needs to create resources, so it has its own,
broader user (`gitlab-ci-terraform`, see `../bootstrap`). The application
pipelines only push an image and update a service, so they get these three
users instead:

| User | Used by | Can | Cannot |
|---|---|---|---|
| `cloud-design-ci-ecr-push` | `containerize` job | log in to ECR, push to `cloud-design-stg/*` and `cloud-design-prd/*` | pull layers, delete images, touch ECS, S3, IAM... |
| `cloud-design-ci-deploy-staging` | `deploy-staging` job | describe/update the services of the **staging** cluster (`cloud-design-stg-cluster`), register task definitions, pass the staging task roles to ECS | touch the production cluster, ECR, any other service |
| `cloud-design-ci-deploy-production` | `deploy-production` job | same, for the **production** cluster (`cloud-design-prd-cluster`) | touch staging |

The names come from each environment's `project_name`
(`environments/<env>/common.tfvars`), in the `environments` variable.

## Apply it

Not run by the pipeline: an administrator runs it once from a laptop (the
pipeline user cannot create IAM users, on purpose). Its state is in the
state bucket under `cicd-iam/`, which the pipeline user cannot read or write.

```bash
cd infrastructure/cicd-iam
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...   # administrator, never the pipeline key
terraform init
terraform apply

aws iam create-access-key --user-name cloud-design-ci-ecr-push
aws iam create-access-key --user-name cloud-design-ci-deploy-staging
aws iam create-access-key --user-name cloud-design-ci-deploy-production
```

## Put the keys in GitLab

In each application project (`inventory-app`, `billing-app`,
`api-gateway-app`), as **project** variables `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`, masked and protected:

| Key | Environment scope | Reaches |
|---|---|---|
| ci-ecr-push | `*` | `containerize` (and any other job on `main` without an environment) |
| ci-deploy-staging | `staging` | `deploy-staging` |
| ci-deploy-production | `production` | `deploy-production` |

Project variables take precedence over the group's, so the application jobs
stop receiving the `gitlab-ci-terraform` key; the most specific environment
scope wins inside the project. `ansible-gitlab/scripts/gitlab-hardening.sh`
sets all of this through the API:

```bash
GITLAB_URL=http://<gitlab>:8929 GITLAB_TOKEN=<api token> \
PUSH_KEY_ID=... PUSH_KEY_SECRET=... \
STAGING_KEY_ID=... STAGING_KEY_SECRET=... \
PRODUCTION_KEY_ID=... PRODUCTION_KEY_SECRET=... \
ansible-gitlab/scripts/gitlab-hardening.sh       # DRY_RUN=1 first to see what it does
```

Then run each application's pipeline on `main` once: `containerize`,
`deploy-staging` and `deploy-production` must stay green with the new keys.
Rotate the keys regularly and never commit them.
