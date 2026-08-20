variable "aws_region" {
  description = "AWS Region for the application resources."
  type        = string
  default     = "us-east-1"

  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "This stack currently requires us-east-1."
  }
}

variable "project_name" {
  description = "Prefix used for resource names and tags."
  type        = string
  default     = "techderby-ai"
}

variable "domain_name" {
  description = "Public hostname for the application."
  type        = string
  default     = "ai.techderby.org"
}

variable "certificate_arn" {
  description = "ARN of an issued ACM certificate in us-east-1 covering the domain."
  type        = string

  validation {
    condition     = startswith(var.certificate_arn, "arn:aws:acm:us-east-1:")
    error_message = "certificate_arn must be an ACM certificate ARN from us-east-1."
  }
}

variable "passcode_secret_arn" {
  description = "Secrets Manager ARN containing either the passcode string or {\"passcode\":\"...\"}."
  type        = string
  sensitive   = true

  validation {
    condition     = startswith(var.passcode_secret_arn, "arn:aws:secretsmanager:us-east-1:")
    error_message = "passcode_secret_arn must reference Secrets Manager in us-east-1."
  }
}

variable "budget_alert_email" {
  description = "Email address that receives AWS Budget notifications."
  type        = string
}

variable "bedrock_model_id" {
  description = "Bedrock geographic inference profile ID used for summaries."
  type        = string
  default     = "us.anthropic.claude-sonnet-4-6"
}

variable "bedrock_fallback_model_id" {
  description = "Bedrock model used when the preferred summary model is unavailable or access is not enabled."
  type        = string
  default     = "amazon.nova-pro-v1:0"
}

variable "max_upload_bytes" {
  description = "Maximum accepted upload size. Defaults to 10 MiB."
  type        = number
  default     = 10485760

  validation {
    condition     = var.max_upload_bytes > 0 && var.max_upload_bytes <= 10485760
    error_message = "max_upload_bytes must be between 1 byte and 10 MiB."
  }
}

variable "max_document_pages" {
  description = "Maximum number of PDF or invoice pages processed."
  type        = number
  default     = 20

  validation {
    condition     = var.max_document_pages >= 1 && var.max_document_pages <= 20
    error_message = "max_document_pages must be between 1 and 20."
  }
}

variable "retention_days" {
  description = "Retention period for uploaded files and result records."
  type        = number
  default     = 1

  validation {
    condition     = var.retention_days == 1
    error_message = "The agreed TechDerby retention period is 1 day."
  }
}

variable "rekognition_min_confidence" {
  description = "Minimum confidence percentage for labels and celebrity matches."
  type        = number
  default     = 70

  validation {
    condition     = var.rekognition_min_confidence >= 50 && var.rekognition_min_confidence <= 100
    error_message = "rekognition_min_confidence must be between 50 and 100."
  }
}

variable "log_retention_days" {
  description = "CloudWatch log retention period."
  type        = number
  default     = 14
}

variable "processor_reserved_concurrency" {
  description = "Reserved processor concurrency. Use -1 for the shared unreserved pool."
  type        = number
  default     = -1

  validation {
    condition     = var.processor_reserved_concurrency == -1 || var.processor_reserved_concurrency >= 1
    error_message = "processor_reserved_concurrency must be -1 or at least 1."
  }
}

variable "collector_reserved_concurrency" {
  description = "Reserved collector concurrency. Use -1 for the shared unreserved pool."
  type        = number
  default     = -1

  validation {
    condition     = var.collector_reserved_concurrency == -1 || var.collector_reserved_concurrency >= 1
    error_message = "collector_reserved_concurrency must be -1 or at least 1."
  }
}

variable "api_reserved_concurrency" {
  description = "Reserved concurrency for each API Lambda. Use -1 for the shared unreserved pool."
  type        = number
  default     = -1

  validation {
    condition     = var.api_reserved_concurrency == -1 || var.api_reserved_concurrency >= 1
    error_message = "api_reserved_concurrency must be -1 or at least 1."
  }
}

variable "waf_upload_limit" {
  description = "Requests allowed per viewer IP in a five-minute window for /api/upload."
  type        = number
  default     = 300

  validation {
    condition     = var.waf_upload_limit >= 10
    error_message = "AWS WAF rate limits must be at least 10 requests."
  }
}

variable "waf_session_limit" {
  description = "Passcode checks allowed per viewer IP in a five-minute window."
  type        = number
  default     = 100

  validation {
    condition     = var.waf_session_limit >= 10
    error_message = "AWS WAF rate limits must be at least 10 requests."
  }
}

variable "waf_rate_limit_enforced" {
  description = "Set true after reviewing WAF Count-mode traffic to block over-limit requests."
  type        = bool
  default     = false
}

variable "waf_managed_rules_enforced" {
  description = "Set true after reviewing AWS managed-rule Count-mode traffic."
  type        = bool
  default     = false
}

variable "monthly_budget_usd" {
  description = "Account-level monthly AWS cost budget used as a reliable safety alert."
  type        = number
  default     = 20
}

variable "cloudfront_price_class" {
  description = "CloudFront edge-location price class."
  type        = string
  default     = "PriceClass_100"
}
