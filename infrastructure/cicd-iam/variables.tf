variable "aws_region" {
  description = "AWS region of the ECR repositories and ECS clusters"
  type        = string
  default     = "eu-north-1"
}

variable "name_prefix" {
  description = "Prefix of the IAM user names: <prefix>-ci-ecr-push, <prefix>-ci-deploy-<environment>"
  type        = string
  default     = "cloud-design"
}

variable "environments" {
  description = <<-EOT
    One deploy user is created per environment. The value is that environment's
    project_name (environments/<env>/common.tfvars), the prefix of all its
    resources: the cluster <project_name>-cluster and the task roles
    <project_name>-<service>-execution / -task (modules/platform), and the ECR
    repositories <project_name>/<image> (modules/ecr).
  EOT
  type        = map(string)
  default = {
    staging    = "cloud-design-stg"
    production = "cloud-design-prd"
  }
}
