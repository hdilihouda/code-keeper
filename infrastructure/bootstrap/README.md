# bootstrap: least-privilege permissions for the pipeline

Gives the GitLab pipeline's IAM user (`gitlab-ci-terraform`, whose key is in
the GitLab group variables) only the permissions the six modules need, and
removes everything else from it (such as `AdministratorAccess` from the first
setup).

It is **not** run by the pipeline: an administrator runs it once from a
laptop, and again whenever a module starts using a new AWS service. Its state
is in the same bucket under `bootstrap/`, which the pipeline user cannot read
or write, so the pipeline cannot change its own permissions.

## What the user can do

| Policy | Covers |
|--------|--------|
| `gitlab-ci-terraform-network-compute` | VPC networking (in the stack's region only), load balancers named `cloud-design-*`, ECS, auto-scaling, EFS, service discovery and its private Route 53 zone |
| `gitlab-ci-terraform-data-security` | RDS instances and subnet groups named `cloud-design-*`, secrets `cloud-design-*`, IAM roles `cloud-design-*` (only `AmazonECSTaskExecutionRolePolicy` can be attached, roles can only be passed to ECS tasks), Cognito, ACM, ECR repositories `cloud-design-*`, Inspector, KMS only through those services |
| `gitlab-ci-terraform-observability-state` | the state files `staging/*` and `production/*`, log groups `/ecs/cloud-design-*`, CloudWatch alarms and dashboards, SNS topics `cloud-design-*` |

It cannot create IAM users, policies or access keys, attach any other managed
policy, touch other S3 buckets, or launch EC2 instances.

The application pipelines only push images and update ECS services: they get
their own, narrower users from `../cicd-iam` (project variables, which take
precedence over this group key).

## Run it

With an administrator's credentials (not the pipeline's key):

```
cd bootstrap
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...   # admin
terraform init -backend-config=../environments/production/backend.hcl \
               -backend-config=key=bootstrap/terraform.tfstate
terraform plan
terraform apply
```

Then run the infrastructure pipeline (a plan of both environments is enough
to check the read permissions; an apply checks the rest). If a job fails with
`AccessDenied` / `UnauthorizedOperation`, the error names the missing action:
add it to the matching file in `policies/` and apply again.

## Rolling back

Attach `AdministratorAccess` to the user again in the IAM console (or
`terraform destroy` here, then attach it), and the pipeline works as before.
