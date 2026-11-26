output "public_ip" {
  description = "GitLab host's fixed public IP"
  value       = aws_eip.gitlab.public_ip
}

output "gitlab_url" {
  description = "GitLab, once the playbook has run"
  value       = "http://${aws_eip.gitlab.public_ip}:8929"
}

output "ssh" {
  description = "Log in to the host"
  value       = "ssh -i ${var.private_key_path} ubuntu@${aws_eip.gitlab.public_ip}"
}

output "allowed_cidrs" {
  description = "Networks that can reach the host"
  value       = local.allowed_cidrs
}
