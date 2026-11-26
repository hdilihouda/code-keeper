variable "aws_region" {
  description = "Region the stack is deployed in (the permissions are limited to it where AWS allows)"
  type        = string
  default     = "eu-north-1"
}

variable "ci_user_name" {
  description = "Existing IAM user whose access key is in GitLab (AWS_ACCESS_KEY_ID)"
  type        = string
  default     = "gitlab-ci-terraform"
}

variable "name_prefix" {
  description = "Prefix shared by every environment's project_name (cloud-design-stg, cloud-design-prd): the user can only manage IAM roles, secrets, repositories, logs, topics, databases and load balancers whose name starts with it"
  type        = string
  default     = "cloud-design"
}

variable "state_bucket" {
  description = "S3 bucket holding the environments' Terraform states"
  type        = string
  default     = "cloud-design-tfstate-008041477168"
}
