output "ecr_repository_url" {
  description = "Build and push the immutable production image to this ECR repository."
  value       = aws_ecr_repository.app.repository_url
}

output "container_image_placeholder" {
  description = "Temporary task image until a user builds and pushes a production image."
  value       = local.image
}

output "ecs_cluster_name" {
  value       = aws_ecs_cluster.app.name
  description = "ECS cluster for the web and one-off migration tasks."
}

output "public_subnet_ids" {
  value       = aws_subnet.public[*].id
  description = "Public subnets used by the ALB and outbound-capable Fargate tasks."
}

output "application_security_group_id" {
  value       = aws_security_group.app.id
  description = "Security group for API and one-off migration tasks."
}

output "ecs_service_name" {
  value       = aws_ecs_service.app.name
  description = "ECS service; desired count initially defaults to zero."
}

output "ecs_task_definition_arn" {
  value       = aws_ecs_task_definition.app.arn
  description = "Web task definition."
}

output "migration_task_definition_arn" {
  value       = aws_ecs_task_definition.migrate.arn
  description = "One-off task that runs Alembic then grants the restricted runtime database role."
}

output "application_url" {
  value       = "https://${var.domain_name}"
  description = "HTTPS application URL after the ECS service is started."
}

output "load_balancer_dns_name" {
  value       = aws_lb.app.dns_name
  description = "ALB DNS target for diagnostics."
}

output "rds_endpoint" {
  value       = aws_db_instance.app.address
  description = "Private RDS hostname; no password is exposed."
}

output "business_storage_bucket" {
  value       = aws_s3_bucket.business_data.bucket
  description = "Private versioned S3 bucket for tenant documents and trained model artifacts."
}

output "jwt_secret_arn" {
  value       = aws_secretsmanager_secret.jwt.arn
  description = "Set a generated 64-hex JWT signing secret before starting ECS tasks."
}

output "platform_bootstrap_secret_arn" {
  value       = aws_secretsmanager_secret.platform_bootstrap.arn
  description = "Set the private one-time bootstrap token before starting ECS tasks."
}

output "runtime_database_secret_arn" {
  value       = aws_secretsmanager_secret.runtime_database.arn
  description = "Set JSON username/password keys for the least-privilege enterprise_ai_app role."
}

output "rds_migration_secret_arn" {
  value       = aws_db_instance.app.master_user_secret[0].secret_arn
  description = "RDS-managed migration/admin secret ARN; the password is not output."
}
