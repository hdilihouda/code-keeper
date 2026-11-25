# Set in environments/<env>/common.tfvars
variable "environment" {
  description = "Environment name: staging or production (tags, state keys)"
  type        = string

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be staging or production."
  }
}

variable "state_bucket" {
  description = "S3 bucket holding the Terraform states (read by terraform_remote_state)"
  type        = string
}

variable "state_region" {
  description = "Region of the state bucket"
  type        = string
}
