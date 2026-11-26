output "ecr_push_user" {
  description = "IAM user for the containerize job"
  value       = aws_iam_user.ecr_push.name
}

output "deploy_users" {
  description = "IAM user for the deploy jobs, per environment"
  value       = { for env, user in aws_iam_user.deploy : env => user.name }
}
