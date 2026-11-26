output "policy_arns" {
  description = "Managed policies attached to the pipeline user"
  value       = { for k, p in aws_iam_policy.ci : k => p.arn }
}

output "ci_user_arn" {
  description = "The pipeline user"
  value       = data.aws_iam_user.ci.arn
}
