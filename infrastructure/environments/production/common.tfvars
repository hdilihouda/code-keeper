# Values shared by every module of the production environment.
environment  = "production"
project_name = "cloud-design-prd" # name prefix of every resource; max 17 characters (ALB target group name limit)
aws_region   = "eu-north-1"

state_bucket = "cloud-design-tfstate-008041477168"
state_region = "eu-north-1"
