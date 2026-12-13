# Values shared by every module of the staging environment.
environment  = "staging"
project_name = "cloud-design-stg" # name prefix of every resource; max 17 characters (ALB target group name limit)
aws_region   = "eu-north-1"

state_bucket = "code-keeper-tfstate-462803287743"
state_region = "eu-north-1"
