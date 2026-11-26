variable "aws_region" {
  description = "AWS region of the ECR repositories and ECS clusters"
  type        = string
  default     = "eu-north-1"
}

variable "ecr_repository_prefix" {
  description = "ECR repositories the pipelines may push to: <prefix>/<image> (see terraform/houda/ecr)"
  type        = string
  default     = "cloud-design"
}

variable "environments" {
  description = <<-EOT
    One deploy user is created per environment. The value is that environment's
    project_name: its cluster is <project_name>-cluster and its task roles are
    named <project_name>-<service>-execution / -task (see terraform/houda/platform).
  EOT
  type        = map(string)
  default = {
    staging    = "cloud-design-staging"
    production = "cloud-design-production"
  }
}
