output "inventory_db_endpoint" {
  description = "Connection endpoint (host:port) of the server holding the inventory database"
  value       = aws_db_instance.main.endpoint
}

output "billing_db_endpoint" {
  description = "Connection endpoint (host:port) of the server holding the billing database (the same server)"
  value       = aws_db_instance.main.endpoint
}

output "inventory_db_secret_arn" {
  description = "Secrets Manager ARN holding the inventory-db username/password/dbname"
  value       = aws_secretsmanager_secret.inventory_db.arn
}

output "billing_db_secret_arn" {
  description = "Secrets Manager ARN holding the billing-db username/password/dbname"
  value       = aws_secretsmanager_secret.billing_db.arn
}

output "inventory_db_identifier" {
  description = "RDS instance identifier for inventory-db (needed for CloudWatch alarm dimensions)"
  # NOT .id - that returns AWS's internal DbiResourceId (e.g. "db-XYZ...").
  # CloudWatch's DBInstanceIdentifier dimension needs the human-readable
  # identifier instead, confirmed via `aws rds describe-db-instances`.
  value = aws_db_instance.main.identifier
}

output "billing_db_identifier" {
  description = "RDS instance identifier of the server holding billing-db (the same server)"
  value       = aws_db_instance.main.identifier
}

output "db_identifier" {
  description = "RDS instance identifier of the environment's PostgreSQL server (CloudWatch alarm dimensions)"
  value       = aws_db_instance.main.identifier
}
