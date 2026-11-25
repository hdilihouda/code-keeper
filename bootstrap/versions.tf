terraform {
  required_version = ">= 1.11.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.90"
    }
  }

  # Same bucket as the environments, under bootstrap/: the pipeline user can
  # only read and write staging/* and production/*, so it cannot change its
  # own permissions. Run with an administrator's credentials:
  #   terraform init -backend-config=../environments/production/backend.hcl \
  #                  -backend-config=key=bootstrap/terraform.tfstate
  backend "s3" {}
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      ManagedBy = "terraform"
      Purpose   = "gitlab-ci"
    }
  }
}
