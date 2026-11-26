# cicd-iam: least-privilege AWS users for the pipelines

| User | Used by | Can | Cannot |
|---|---|---|---|
| `cloud-design-ci-ecr-push` | `containerize` job | log in to ECR, push to `cloud-design/*` | pull, delete, touch ECS, S3, IAM... |
| `cloud-design-ci-deploy-staging` | `deploy-staging` job | describe/update services of the **staging** cluster, register task definitions, pass the staging task roles to ECS | touch the production cluster, ECR, any other service |
| `cloud-design-ci-deploy-production` | `deploy-production` job | same, for the **production** cluster | touch staging |

```bash
terraform init && terraform apply
aws iam create-access-key --user-name cloud-design-ci-ecr-push
aws iam create-access-key --user-name cloud-design-ci-deploy-staging
aws iam create-access-key --user-name cloud-design-ci-deploy-production
```

Put each key in GitLab as masked + protected variables (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`):
the push key with environment scope `*`, the deploy keys with environment scope `staging` / `production`
(`ansible-gitlab/scripts/gitlab-hardening.sh` does it). Rotate keys regularly; never commit them.
