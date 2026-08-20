terraform {
  required_version = ">= 1.10"

  backend "s3" {
    key          = "ai-techderby/production/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }

  required_providers {
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = var.project_name
      ManagedBy = "Terraform"
      Service   = "TechDerbyAI"
    }
  }
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

resource "random_id" "bucket_suffix" {
  byte_length = 4
}

resource "random_password" "origin_verify_token" {
  length  = 48
  special = false
}

locals {
  retention_seconds = var.retention_days * 24 * 60 * 60

  function_names = {
    presign   = "${var.project_name}-presign"
    processor = "${var.project_name}-processor"
    collector = "${var.project_name}-collector"
    results   = "${var.project_name}-results"
  }

  lambda_role_names = toset(keys(local.function_names))
}
