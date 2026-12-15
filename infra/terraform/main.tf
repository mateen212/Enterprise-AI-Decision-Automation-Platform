locals {
  name              = "${var.project_name}-${var.environment}"
  container_name    = "enterprise-ai-api"
  storage_prefix    = "enterprise-ai"
  image             = var.container_image != "" ? var.container_image : "${aws_ecr_repository.app.repository_url}:not-yet-pushed"
  public_subnet_map = { for index, az in var.availability_zones : az => index }
  tags              = var.tags
}

resource "aws_vpc" "app" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = merge(local.tags, { Name = local.name })
}

resource "aws_internet_gateway" "app" {
  vpc_id = aws_vpc.app.id
  tags   = merge(local.tags, { Name = "${local.name}-igw" })
}

resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.app.id
  availability_zone       = var.availability_zones[count.index]
  cidr_block              = var.public_subnet_cidrs[count.index]
  map_public_ip_on_launch = true
  tags                    = merge(local.tags, { Name = "${local.name}-public-${count.index + 1}" })
}

resource "aws_subnet" "private" {
  count             = 2
  vpc_id            = aws_vpc.app.id
  availability_zone = var.availability_zones[count.index]
  cidr_block        = var.private_subnet_cidrs[count.index]
  tags              = merge(local.tags, { Name = "${local.name}-private-${count.index + 1}" })
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.app.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.app.id
  }
  tags = merge(local.tags, { Name = "${local.name}-public" })
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.app.id
  tags   = merge(local.tags, { Name = "${local.name}-private" })
}

resource "aws_route_table_association" "private" {
  count          = 2
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.app.id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.public.id, aws_route_table.private.id]
  tags              = merge(local.tags, { Name = "${local.name}-s3" })
}

resource "aws_security_group" "alb" {
  name        = "${local.name}-alb"
  description = "Public HTTPS ingress for the application load balancer."
  vpc_id      = aws_vpc.app.id
  tags        = merge(local.tags, { Name = "${local.name}-alb" })
}

resource "aws_security_group" "app" {
  name        = "${local.name}-app"
  description = "Fargate tasks accept traffic only from the ALB."
  vpc_id      = aws_vpc.app.id
  tags        = merge(local.tags, { Name = "${local.name}-app" })
}

resource "aws_security_group" "database" {
  name        = "${local.name}-database"
  description = "Private PostgreSQL ingress only from application tasks."
  vpc_id      = aws_vpc.app.id
  tags        = merge(local.tags, { Name = "${local.name}-database" })
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  security_group_id = aws_security_group.alb.id
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 80
  to_port           = 80
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  security_group_id = aws_security_group.alb.id
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "alb_to_app" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.app.id
  from_port                    = 8000
  to_port                      = 8000
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "app_from_alb" {
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.alb.id
  from_port                    = 8000
  to_port                      = 8000
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "app_to_https" {
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "TLS egress to ECR, Secrets Manager, CloudWatch, Bedrock, and configured providers."
}

resource "aws_vpc_security_group_egress_rule" "app_to_database" {
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.database.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "Application and one-off migration tasks connect only to the private RDS security group."
}

resource "aws_vpc_security_group_ingress_rule" "database_from_app" {
  security_group_id            = aws_security_group.database.id
  referenced_security_group_id = aws_security_group.app.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}

resource "aws_ecr_repository" "app" {
  name                 = "${local.name}/api"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration { encryption_type = "AES256" }
  tags = merge(local.tags, { Name = "${local.name}-ecr" })
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Retain recent release images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 20
      }
      action = { type = "expire" }
    }]
  })
}

resource "aws_s3_bucket" "business_data" {
  bucket_prefix = "${local.name}-data-"
  force_destroy = false
  tags          = merge(local.tags, { Name = "${local.name}-data" })
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_public_access_block" "business_data" {
  bucket                  = aws_s3_bucket.business_data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "business_data" {
  bucket = aws_s3_bucket.business_data.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_versioning" "business_data" {
  bucket = aws_s3_bucket.business_data.id
  versioning_configuration { status = "Enabled" }
}

data "aws_iam_policy_document" "business_data_tls" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.business_data.arn,
      "${aws_s3_bucket.business_data.arn}/*",
    ]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "business_data_tls" {
  bucket = aws_s3_bucket.business_data.id
  policy = data.aws_iam_policy_document.business_data_tls.json
}

resource "aws_db_subnet_group" "app" {
  name       = "${local.name}-db"
  subnet_ids = aws_subnet.private[*].id
  tags       = merge(local.tags, { Name = "${local.name}-db" })
}

resource "aws_db_parameter_group" "app" {
  name   = "${local.name}-postgres17"
  family = "postgres17"
  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "immediate"
  }
  tags = merge(local.tags, { Name = "${local.name}-postgres17" })
}

resource "aws_db_instance" "app" {
  identifier                      = local.name
  engine                          = "postgres"
  engine_version                  = var.db_engine_version
  instance_class                  = var.db_instance_class
  allocated_storage               = var.db_allocated_storage_gib
  max_allocated_storage           = 100
  storage_type                    = "gp3"
  storage_encrypted               = true
  db_name                         = "enterprise_ai"
  username                        = "platform_migrator"
  manage_master_user_password     = true
  port                            = 5432
  db_subnet_group_name            = aws_db_subnet_group.app.name
  vpc_security_group_ids          = [aws_security_group.database.id]
  parameter_group_name            = aws_db_parameter_group.app.name
  publicly_accessible             = false
  multi_az                        = false
  backup_retention_period         = 7
  auto_minor_version_upgrade      = true
  deletion_protection             = true
  skip_final_snapshot             = false
  final_snapshot_identifier       = "${local.name}-final"
  copy_tags_to_snapshot           = true
  enabled_cloudwatch_logs_exports = ["postgresql", "upgrade"]

  lifecycle {
    prevent_destroy = true
  }
  tags = merge(local.tags, { Name = local.name })
}

resource "aws_secretsmanager_secret" "jwt" {
  name                    = "${local.name}/jwt-signing-key"
  recovery_window_in_days = 7
  tags                    = local.tags
}

resource "aws_secretsmanager_secret" "platform_bootstrap" {
  name                    = "${local.name}/platform-bootstrap-token"
  recovery_window_in_days = 7
  tags                    = local.tags
}

resource "aws_secretsmanager_secret" "runtime_database" {
  name                    = "${local.name}/runtime-database"
  recovery_window_in_days = 7
  tags                    = local.tags
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/ecs/${local.name}/api"
  retention_in_days = 30
  tags              = local.tags
}

data "aws_caller_identity" "current" {}

resource "aws_sns_topic" "operations" {
  name = "${local.name}-operations-alerts"
  tags = local.tags
}

data "aws_iam_policy_document" "operations_topic" {
  statement {
    sid       = "AllowCloudWatchAlarms"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.operations.arn]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "operations" {
  arn    = aws_sns_topic.operations.arn
  policy = data.aws_iam_policy_document.operations_topic.json
}

resource "aws_sns_topic_subscription" "operations_email" {
  topic_arn = aws_sns_topic.operations.arn
  protocol  = "email"
  endpoint  = var.budget_alert_email
}

resource "aws_ecs_cluster" "app" {
  name = local.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
  tags = local.tags
}

data "aws_iam_policy_document" "ecs_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume_role.json
  tags               = local.tags
}

resource "aws_iam_role_policy_attachment" "execution_managed" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "execution_secrets" {
  statement {
    actions = ["secretsmanager:GetSecretValue"]
    resources = [
      aws_secretsmanager_secret.jwt.arn,
      aws_secretsmanager_secret.platform_bootstrap.arn,
      aws_secretsmanager_secret.runtime_database.arn,
    ]
  }
}

resource "aws_iam_role_policy" "execution_secrets" {
  name   = "${local.name}-read-runtime-secrets"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution_secrets.json
}

resource "aws_iam_role" "migration_execution" {
  name               = "${local.name}-migration-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume_role.json
  tags               = local.tags
}

resource "aws_iam_role_policy_attachment" "migration_execution_managed" {
  role       = aws_iam_role.migration_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "migration_execution_secrets" {
  statement {
    actions = ["secretsmanager:GetSecretValue"]
    resources = [
      aws_secretsmanager_secret.jwt.arn,
      aws_secretsmanager_secret.runtime_database.arn,
      aws_db_instance.app.master_user_secret[0].secret_arn,
    ]
  }
}

resource "aws_iam_role_policy" "migration_execution_secrets" {
  name   = "${local.name}-read-migration-secrets"
  role   = aws_iam_role.migration_execution.id
  policy = data.aws_iam_policy_document.migration_execution_secrets.json
}

resource "aws_iam_role" "task" {
  name               = "${local.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume_role.json
  tags               = local.tags
}

resource "aws_iam_role" "migration_task" {
  name               = "${local.name}-migration-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume_role.json
  tags               = local.tags
}

resource "aws_iam_role_policy" "task_access" {
  name = "${local.name}-tenant-object-access"
  role = aws_iam_role.task.id
  policy = templatefile("${path.module}/policies/tenant-object-storage.json.tftpl", {
    bucket_arn = aws_s3_bucket.business_data.arn
    prefix     = local.storage_prefix
  })
}

resource "aws_iam_role_policy" "bedrock_invoke" {
  count = var.llm_provider == "bedrock" ? 1 : 0
  name  = "${local.name}-bedrock-model-invoke"
  role  = aws_iam_role.task.id
  policy = templatefile("${path.module}/policies/bedrock-invoke.json.tftpl", {
    model_arns = var.bedrock_invoke_model_arns
  })
}

resource "aws_ecs_task_definition" "app" {
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "512"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  volume { name = "tmp" }
  container_definitions = jsonencode([{
    name                   = local.container_name
    image                  = local.image
    essential              = true
    user                   = "10001"
    readonlyRootFilesystem = true
    mountPoints            = [{ sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }]
    portMappings           = [{ containerPort = 8000, hostPort = 8000, protocol = "tcp" }]
    environment = [
      { name = "ENVIRONMENT", value = "production" },
      { name = "DATABASE_HOST", value = aws_db_instance.app.address },
      { name = "DATABASE_PORT", value = "5432" },
      { name = "DATABASE_NAME", value = "enterprise_ai" },
      { name = "DATABASE_SSLMODE", value = "verify-full" },
      { name = "DATABASE_SSLROOTCERT", value = "/app/certs/rds-global-bundle.pem" },
      { name = "ALLOW_TENANT_REGISTRATION", value = "false" },
      { name = "KNOWLEDGE_STORAGE_BACKEND", value = "s3" },
      { name = "KNOWLEDGE_S3_BUCKET", value = aws_s3_bucket.business_data.bucket },
      { name = "KNOWLEDGE_S3_PREFIX", value = local.storage_prefix },
      { name = "KNOWLEDGE_S3_REGION", value = var.aws_region },
      { name = "MODEL_ARTIFACT_BACKEND", value = "s3" },
      { name = "MODEL_ARTIFACT_S3_BUCKET", value = aws_s3_bucket.business_data.bucket },
      { name = "MODEL_ARTIFACT_S3_PREFIX", value = local.storage_prefix },
      { name = "MODEL_ARTIFACT_S3_REGION", value = var.aws_region },
      { name = "EMBEDDING_MODEL_NAME", value = "sentence-transformers/all-MiniLM-L6-v2" },
      { name = "EMBEDDING_CACHE_DIR", value = "/app/models/artifacts/huggingface" },
      { name = "EMBEDDING_LOCAL_FILES_ONLY", value = "true" },
      { name = "LLM_PROVIDER", value = var.llm_provider },
      { name = "BEDROCK_MODEL_ID", value = var.bedrock_model_id },
      { name = "BEDROCK_REGION", value = var.aws_region },
    ]
    secrets = [
      { name = "DATABASE_USERNAME", valueFrom = "${aws_secretsmanager_secret.runtime_database.arn}:username::" },
      { name = "DATABASE_PASSWORD", valueFrom = "${aws_secretsmanager_secret.runtime_database.arn}:password::" },
      { name = "JWT_SECRET_KEY", valueFrom = aws_secretsmanager_secret.jwt.arn },
      { name = "PLATFORM_BOOTSTRAP_TOKEN", valueFrom = aws_secretsmanager_secret.platform_bootstrap.arn },
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.api.name
        awslogs-region        = var.aws_region
        awslogs-stream-prefix = "api"
      }
    }
    healthCheck = {
      command     = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)\""]
      interval    = 20
      timeout     = 5
      retries     = 3
      startPeriod = 60
    }
  }])

  lifecycle {
    precondition {
      condition     = var.llm_provider != "bedrock" || (var.bedrock_model_id != "" && length(var.bedrock_invoke_model_arns) > 0)
      error_message = "For Bedrock, set a model ID and one or more exact IAM resource ARNs."
    }
  }
  tags = local.tags
}

resource "aws_ecs_task_definition" "migrate" {
  family                   = "${local.name}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "512"
  memory                   = "2048"
  task_role_arn            = aws_iam_role.migration_task.arn
  volume { name = "tmp" }
  execution_role_arn = aws_iam_role.migration_execution.arn
  container_definitions = jsonencode([{
    name                   = "migrate-and-provision-role"
    image                  = local.image
    essential              = true
    user                   = "10001"
    readonlyRootFilesystem = true
    mountPoints            = [{ sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }]
    command                = ["python", "-m", "backend.app.scripts.migrate_and_provision_runtime_role"]
    environment = [
      { name = "ENVIRONMENT", value = "production" },
      { name = "DATABASE_HOST", value = aws_db_instance.app.address },
      { name = "DATABASE_PORT", value = "5432" },
      { name = "DATABASE_NAME", value = "enterprise_ai" },
      { name = "DATABASE_SSLMODE", value = "verify-full" },
      { name = "DATABASE_SSLROOTCERT", value = "/app/certs/rds-global-bundle.pem" },
      { name = "KNOWLEDGE_STORAGE_BACKEND", value = "s3" },
      { name = "KNOWLEDGE_S3_BUCKET", value = aws_s3_bucket.business_data.bucket },
      { name = "KNOWLEDGE_S3_PREFIX", value = local.storage_prefix },
      { name = "KNOWLEDGE_S3_REGION", value = var.aws_region },
      { name = "MODEL_ARTIFACT_BACKEND", value = "s3" },
      { name = "MODEL_ARTIFACT_S3_BUCKET", value = aws_s3_bucket.business_data.bucket },
      { name = "MODEL_ARTIFACT_S3_PREFIX", value = local.storage_prefix },
      { name = "MODEL_ARTIFACT_S3_REGION", value = var.aws_region },
      { name = "EMBEDDING_MODEL_NAME", value = "sentence-transformers/all-MiniLM-L6-v2" },
      { name = "EMBEDDING_CACHE_DIR", value = "/app/models/artifacts/huggingface" },
      { name = "EMBEDDING_LOCAL_FILES_ONLY", value = "true" },
    ]
    secrets = [
      { name = "DATABASE_USERNAME", valueFrom = "${aws_db_instance.app.master_user_secret[0].secret_arn}:username::" },
      { name = "DATABASE_PASSWORD", valueFrom = "${aws_db_instance.app.master_user_secret[0].secret_arn}:password::" },
      { name = "DATABASE_RUNTIME_PASSWORD", valueFrom = "${aws_secretsmanager_secret.runtime_database.arn}:password::" },
      { name = "JWT_SECRET_KEY", valueFrom = aws_secretsmanager_secret.jwt.arn },
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.api.name
        awslogs-region        = var.aws_region
        awslogs-stream-prefix = "migration"
      }
    }
  }])
  tags = local.tags
}

resource "aws_lb" "app" {
  name                       = substr(local.name, 0, 28)
  internal                   = false
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb.id]
  subnets                    = aws_subnet.public[*].id
  enable_deletion_protection = true
  tags                       = local.tags
}

resource "aws_lb_target_group" "app" {
  name        = substr("${local.name}-api", 0, 32)
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.app.id
  health_check {
    enabled             = true
    path                = "/health/ready"
    protocol            = "HTTP"
    matcher             = "200"
    interval            = 30
    healthy_threshold   = 2
    unhealthy_threshold = 3
    timeout             = 5
  }
  tags = local.tags
}

resource "aws_acm_certificate" "app" {
  domain_name       = var.domain_name
  validation_method = "DNS"
  lifecycle { create_before_destroy = true }
  tags = local.tags
}

resource "aws_route53_record" "cert_validation" {
  for_each = {
    for option in aws_acm_certificate.app.domain_validation_options : option.domain_name => {
      name   = option.resource_record_name
      record = option.resource_record_value
      type   = option.resource_record_type
    }
  }
  zone_id         = var.route53_zone_id
  name            = each.value.name
  type            = each.value.type
  records         = [each.value.record]
  ttl             = 60
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "app" {
  certificate_arn         = aws_acm_certificate.app.arn
  validation_record_fqdns = [for record in aws_route53_record.cert_validation : record.fqdn]
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.app.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type = "redirect"
    redirect {
      port        = "443"
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.app.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = aws_acm_certificate_validation.app.certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
}

resource "aws_route53_record" "app" {
  zone_id = var.route53_zone_id
  name    = var.domain_name
  type    = "A"
  alias {
    name                   = aws_lb.app.dns_name
    zone_id                = aws_lb.app.zone_id
    evaluate_target_health = true
  }
}

resource "aws_ecs_service" "app" {
  name                               = local.name
  cluster                            = aws_ecs_cluster.app.id
  task_definition                    = aws_ecs_task_definition.app.arn
  desired_count                      = var.desired_count
  launch_type                        = "FARGATE"
  platform_version                   = "LATEST"
  enable_execute_command             = false
  health_check_grace_period_seconds  = 120
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.app.id]
    assign_public_ip = true
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.app.arn
    container_name   = local.container_name
    container_port   = 8000
  }
  depends_on = [aws_lb_listener.https, aws_iam_role_policy.execution_secrets]
  tags       = local.tags
}

resource "aws_cloudwatch_metric_alarm" "app_cpu" {
  alarm_name          = "${local.name}-ecs-cpu-high"
  alarm_description   = "Fargate average CPU exceeds 80 percent for 10 minutes."
  namespace           = "AWS/ECS"
  metric_name         = "CPUUtilization"
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  dimensions          = { ClusterName = aws_ecs_cluster.app.name, ServiceName = aws_ecs_service.app.name }
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.operations.arn]
  tags                = local.tags
}

resource "aws_cloudwatch_metric_alarm" "database_cpu" {
  alarm_name          = "${local.name}-rds-cpu-high"
  alarm_description   = "RDS average CPU exceeds 80 percent for 10 minutes."
  namespace           = "AWS/RDS"
  metric_name         = "CPUUtilization"
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.app.id }
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.operations.arn]
  tags                = local.tags
}

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly-spend"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_alert_email]
  }
  tags = local.tags
}

check "bedrock_iam_scope" {
  assert {
    condition     = var.llm_provider != "bedrock" || (var.bedrock_model_id != "" && length(var.bedrock_invoke_model_arns) > 0)
    error_message = "Bedrock requires an exact model ID and scoped invoke-model ARN list."
  }
}
