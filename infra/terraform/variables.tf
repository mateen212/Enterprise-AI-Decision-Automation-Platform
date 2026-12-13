variable "project_name" {
  type        = string
  description = "Short lowercase project identifier used in AWS resource names."
  default     = "enterprise-ai"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,20}$", var.project_name))
    error_message = "project_name must be 3-21 lowercase letters, digits, or hyphens and start with a letter."
  }
}

variable "environment" {
  type        = string
  description = "Deployment environment label."
  default     = "demo"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,15}$", var.environment))
    error_message = "environment must be a short lowercase name."
  }
}

variable "aws_region" {
  type        = string
  description = "AWS region that supports the selected RDS PostgreSQL and Bedrock model."
  default     = "us-east-1"
}

variable "availability_zones" {
  type        = list(string)
  description = "Two availability zones in aws_region; required for ALB and RDS subnet groups."
  default     = ["us-east-1a", "us-east-1b"]
  validation {
    condition     = length(var.availability_zones) == 2 && length(distinct(var.availability_zones)) == 2
    error_message = "Supply two distinct availability zones in the selected region."
  }
}

variable "public_subnet_cidrs" {
  type        = list(string)
  description = "CIDR ranges for public load-balancer and Fargate subnets."
  default     = ["10.42.0.0/24", "10.42.1.0/24"]
  validation {
    condition     = length(var.public_subnet_cidrs) == 2
    error_message = "Supply two public subnet CIDRs."
  }
}

variable "private_subnet_cidrs" {
  type        = list(string)
  description = "CIDR ranges for private RDS subnets. No NAT gateway is created."
  default     = ["10.42.10.0/24", "10.42.11.0/24"]
  validation {
    condition     = length(var.private_subnet_cidrs) == 2
    error_message = "Supply two private subnet CIDRs."
  }
}

variable "domain_name" {
  type        = string
  description = "Public application DNS name in the supplied Route 53 hosted zone."
}

variable "route53_zone_id" {
  type        = string
  description = "Existing Route 53 public hosted zone ID for domain_name."
}

variable "budget_alert_email" {
  type        = string
  description = "Email recipient for AWS Budget alerts."
  validation {
    condition     = can(regex("^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$", var.budget_alert_email))
    error_message = "budget_alert_email must be a valid email address."
  }
}

variable "monthly_budget_usd" {
  type        = number
  description = "Budget alert threshold. Alerts do not cap or stop spend."
  default     = 100
  validation {
    condition     = var.monthly_budget_usd >= 25
    error_message = "monthly_budget_usd must be at least 25."
  }
}

variable "db_instance_class" {
  type        = string
  description = "Single-AZ RDS class. Increase after load testing; burst CPU can incur additional credits."
  default     = "db.t4g.small"
}

variable "db_engine_version" {
  type        = string
  description = "RDS PostgreSQL 17 minor version available in aws_region. Confirm availability before apply."
  default     = "17.12"
}

variable "db_allocated_storage_gib" {
  type        = number
  description = "Encrypted gp3 storage size in GiB."
  default     = 20
  validation {
    condition     = var.db_allocated_storage_gib >= 20 && var.db_allocated_storage_gib <= 100
    error_message = "Demo storage must be 20-100 GiB."
  }
}

variable "container_image" {
  type        = string
  description = "Immutable ECR image URI including a release tag or digest. Set before enabling the ECS service."
  default     = ""
}

variable "desired_count" {
  type        = number
  description = "Start at zero during provisioning; set to one only after image, secrets, and migrations are ready."
  default     = 0
  validation {
    condition     = var.desired_count >= 0 && var.desired_count <= 2
    error_message = "desired_count must be 0, 1, or 2."
  }
}

variable "llm_provider" {
  type        = string
  description = "Use bedrock for AWS-hosted inference; ollama is only suitable for a separately reachable private service."
  default     = "bedrock"
  validation {
    condition     = contains(["bedrock", "ollama"], var.llm_provider)
    error_message = "llm_provider must be bedrock or ollama."
  }
}

variable "bedrock_model_id" {
  type        = string
  description = "Bedrock model ID or inference-profile ID selected for this account and region."
  default     = ""
}

variable "bedrock_invoke_model_arns" {
  type        = list(string)
  description = "Exact foundation-model and/or inference-profile ARNs allowed by the task role."
  default     = []
}

variable "tags" {
  type        = map(string)
  description = "Additional resource tags."
  default     = {}
}
