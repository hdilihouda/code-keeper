# Least-privilege permissions for the GitLab pipeline's IAM user.
#
# The pipeline only gets what the six modules need, split in three managed
# policies (a managed policy is limited to 6144 characters). Where AWS allows
# it, actions are limited to resources named <name_prefix>-* in this account
# and region. The states it can touch are staging/* and production/* only.

data "aws_caller_identity" "current" {}

locals {
  policy_vars = {
    account_id   = data.aws_caller_identity.current.account_id
    region       = var.aws_region
    prefix       = var.name_prefix
    state_bucket = var.state_bucket
  }
  policies = {
    network-compute     = "VPC, load balancer, ECS, auto-scaling, EFS, service discovery"
    data-security       = "RDS, Secrets Manager, IAM roles of the stack, Cognito, ACM, ECR, Inspector"
    observability-state = "Terraform state, CloudWatch logs, alarms and dashboards, SNS"
  }
}

resource "aws_iam_policy" "ci" {
  for_each = local.policies

  name        = "gitlab-ci-terraform-${each.key}"
  description = "GitLab infrastructure pipeline: ${each.value}"
  policy      = jsonencode(jsondecode(templatefile("${path.module}/policies/${each.key}.json.tftpl", local.policy_vars)))
}

data "aws_iam_user" "ci" {
  user_name = var.ci_user_name
}

# Exclusive: after apply the user has exactly these policies. Anything else
# attached to it (AdministratorAccess from the first setup) is detached.
resource "aws_iam_user_policy_attachments_exclusive" "ci" {
  user_name   = data.aws_iam_user.ci.user_name
  policy_arns = [for p in aws_iam_policy.ci : p.arn]
}
