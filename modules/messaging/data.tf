# Reads the outputs (subnet ids, rabbitmq security group id) from the
# networking module's state file, same wiring pattern as the databases module.
data "terraform_remote_state" "networking" {
  backend = "s3"

  config = {
    bucket = var.state_bucket
    key    = "${var.environment}/networking/terraform.tfstate"
    region = var.state_region
  }
}

# The rabbit-queue image comes from the ecr module of the same environment.
data "terraform_remote_state" "ecr" {
  backend = "s3"

  config = {
    bucket = var.state_bucket
    key    = "${var.environment}/ecr/terraform.tfstate"
    region = var.state_region
  }
}

locals {
  container_image            = coalesce(var.container_image, data.terraform_remote_state.ecr.outputs.rabbit_queue_image)
  private_subnet_ids         = data.terraform_remote_state.networking.outputs.private_subnet_ids
  vpc_id                     = data.terraform_remote_state.networking.outputs.vpc_id
  rabbitmq_security_group_id = data.terraform_remote_state.networking.outputs.rabbitmq_security_group_id
}
