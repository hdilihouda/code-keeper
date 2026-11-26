# Least-privilege AWS identities for the application pipelines (Task 9).
#
#   ci-ecr-push           the `containerize` job: push images to ECR, nothing else
#   ci-deploy-<env>       the deploy jobs: update the ECS services of ONE environment, nothing else
#
# The infrastructure pipeline keeps its own user (gitlab-ci-terraform, see
# ../bootstrap): it needs to create resources, these users never do.
#
# No access keys are created here (they would end up in the Terraform state).
# Create them by hand and store them as masked + protected GitLab variables:
#   aws iam create-access-key --user-name cloud-design-ci-deploy-staging
# See README.md.

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  # The containerize job pushes the same image to staging's and production's
  # repositories (<project_name>/<image>).
  ecr_arns = [
    for project_name in values(var.environments) :
    "arn:aws:ecr:${var.aws_region}:${local.account_id}:repository/${project_name}/*"
  ]
}

# ---------------------------------------------------------------- ECR push ----
resource "aws_iam_user" "ecr_push" {
  name = "${var.name_prefix}-ci-ecr-push"
}

data "aws_iam_policy_document" "ecr_push" {
  # docker login: the token call has no resource-level permission.
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  # What `docker push` needs (BatchGetImage: it reads an existing manifest
  # before writing a tag). No GetDownloadUrlForLayer: it cannot pull layers.
  statement {
    sid = "PushImages"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:InitiateLayerUpload",
      "ecr:UploadLayerPart",
      "ecr:CompleteLayerUpload",
      "ecr:PutImage",
    ]
    resources = local.ecr_arns
  }
}

resource "aws_iam_user_policy" "ecr_push" {
  name   = "ecr-push"
  user   = aws_iam_user.ecr_push.name
  policy = data.aws_iam_policy_document.ecr_push.json
}

# ------------------------------------------------------------- ECS deploy ----
# What ci/ecs_deploy.py calls: DescribeServices, DescribeTaskDefinition,
# RegisterTaskDefinition, UpdateService.
resource "aws_iam_user" "deploy" {
  for_each = var.environments

  name = "${var.name_prefix}-ci-deploy-${each.key}"
}

data "aws_iam_policy_document" "deploy" {
  for_each = var.environments

  # Only this environment's cluster.
  statement {
    sid       = "UpdateAndWatchServices"
    actions   = ["ecs:DescribeServices", "ecs:UpdateService"]
    resources = ["arn:aws:ecs:${var.aws_region}:${local.account_id}:service/${each.value}-cluster/*"]
  }

  # ECS has no resource-level permissions for task definitions.
  statement {
    sid       = "TaskDefinitions"
    actions   = ["ecs:DescribeTaskDefinition", "ecs:RegisterTaskDefinition"]
    resources = ["*"]
  }

  # A new task definition revision names the task and execution roles, so
  # registering it needs iam:PassRole on them - and only on them, only to ECS.
  statement {
    sid     = "PassTaskRolesToEcs"
    actions = ["iam:PassRole"]
    resources = [
      "arn:aws:iam::${local.account_id}:role/${each.value}-*-execution",
      "arn:aws:iam::${local.account_id}:role/${each.value}-*-task",
    ]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_user_policy" "deploy" {
  for_each = var.environments

  name   = "ecs-deploy-${each.key}"
  user   = aws_iam_user.deploy[each.key].name
  policy = data.aws_iam_policy_document.deploy[each.key].json
}
