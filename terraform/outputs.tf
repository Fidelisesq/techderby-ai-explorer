output "website_url" {
  description = "Public URL for the TechDerby AI application."
  value       = "https://${var.domain_name}"
}

output "cloudfront_domain_name" {
  description = "Create a DNS-only Cloudflare CNAME for the app hostname pointing here."
  value       = aws_cloudfront_distribution.website.domain_name
}

output "cloudfront_distribution_id" {
  description = "CloudFront distribution ID."
  value       = aws_cloudfront_distribution.website.id
}

output "api_origin_endpoint" {
  description = "Direct API Gateway origin. Browser traffic must use /api through CloudFront."
  value       = aws_apigatewayv2_api.api.api_endpoint
}

output "uploads_bucket" {
  description = "Private bucket holding user uploads for one day."
  value       = aws_s3_bucket.uploads.id
}

output "website_bucket" {
  description = "Private CloudFront website origin."
  value       = aws_s3_bucket.website.id
}

output "results_table" {
  description = "DynamoDB table holding job state and results."
  value       = aws_dynamodb_table.results.name
}

output "textract_topic_arn" {
  description = "SNS topic receiving asynchronous Textract completion events."
  value       = aws_sns_topic.textract_complete.arn
}

output "waf_web_acl_arn" {
  description = "CloudFront-scoped AWS WAF web ACL."
  value       = aws_wafv2_web_acl.website.arn
}

output "waf_rate_limit_mode" {
  description = "Count during tuning, Block after waf_rate_limit_enforced is true."
  value       = var.waf_rate_limit_enforced ? "Block" : "Count"
}

output "waf_managed_rule_mode" {
  description = "Count during tuning, Block after waf_managed_rules_enforced is true."
  value       = var.waf_managed_rules_enforced ? "Block" : "Count"
}

output "operations_topic_arn" {
  description = "SNS topic used by operational alarms."
  value       = aws_sns_topic.operations.arn
}
