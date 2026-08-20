# TechDerby AI infrastructure

This Terraform module deploys the permanent `ai.techderby.org` application in
`us-east-1`. It does not create DNS records because Cloudflare is authoritative for
`techderby.org`.

## Architecture

```text
Browser
  |
  v
Cloudflare DNS (DNS-only CNAME)
  |
  v
CloudFront + AWS WAF
  |-----------------------------|
  v                             v
private S3 website          HTTP API
                                |
                         presign/results Lambda
                                |
                    direct signed upload to S3
                                |
                         processor Lambda
                       /                  \
              Rekognition              Textract
                                          |
                                         SNS
                                          |
                                    collector Lambda
                                          |
                                        Bedrock
                                          |
                                      DynamoDB
```

## One-time prerequisites

1. Terraform 1.10 or newer and an authenticated AWS CLI.
2. An issued ACM certificate in `us-east-1` covering `ai.techderby.org`.
3. Access to the configured Bedrock model or inference profile in `us-east-1`.
   The default is `us.anthropic.claude-sonnet-4-6`. Before the first deployment,
   open Claude Sonnet 4.6 in the Amazon Bedrock model catalog, submit Anthropic's
   one-time use-case form for the account, and confirm a prompt succeeds in the
   Bedrock playground.
4. A Secrets Manager secret in `us-east-1` containing either the passcode as plain
   text or JSON such as `{"passcode":"replace-this"}`.
5. A manually created S3 bucket for Terraform state.

## Terraform state bucket settings

The configured backend bucket is `techderby-global`, which you created in `us-east-1`.

Use these settings:

- Region: `us-east-1`
- Object Ownership: Bucket owner enforced
- Block Public Access: all four settings enabled
- Versioning: enabled
- Default encryption: SSE-S3 is sufficient; SSE-KMS is optional
- Bucket key: enable only if using SSE-KMS
- Lifecycle: retain noncurrent state versions for at least 90 days; do not expire the
  current state object
- Access logging: optional

Terraform 1.10's S3 lockfile is enabled, so no DynamoDB lock table is required.
Do not store application uploads in this state bucket.

## Configure

Copy the examples without committing the populated files:

```powershell
Copy-Item backend.hcl.example backend.hcl
Copy-Item terraform.tfvars.example terraform.tfvars
```

Set the backend bucket name in `backend.hcl`, then set the certificate ARN, passcode
secret ARN, and budget email in `terraform.tfvars`.

## Deploy

```powershell
terraform init -backend-config=backend.hcl
terraform plan -out=techderby.tfplan
terraform apply techderby.tfplan
```

Terraform packages the Lambda source and uploads the website objects. No separate
manual web upload or `config.js` endpoint edit is required: the browser uses `/api`
through the same CloudFront hostname.

Confirm the SNS subscription email sent for operational alarms.

## Cloudflare DNS

After apply, run:

```powershell
terraform output -raw cloudfront_domain_name
```

Create this Cloudflare record:

| Setting | Value |
|---|---|
| Type | CNAME |
| Name | `ai` |
| Target | the `cloudfront_domain_name` output |
| Proxy status | DNS only (grey cloud) |
| TTL | Auto |

DNS-only is intentional: CloudFront owns the application TLS certificate, caching,
origin routing, and WAF attachment. Cloudflare still handles the authoritative DNS
zone and its records.

## WAF rollout

Managed protections and the upload rate rule initially run in Count mode so normal
event traffic can be observed without accidentally blocking attendees. Both
`/api/upload` and `/api/session` have separate rate rules. Review the WAF logs, then
enforce the rate rules:

```powershell
terraform apply -var-file=terraform.tfvars -var="waf_rate_limit_enforced=true"
```

When the managed-rule samples also look correct, enable their blocking actions:

```powershell
terraform apply -var-file=terraform.tfvars -var="waf_managed_rules_enforced=true"
```

The temporary passcode protects paid API operations from casual and automated use.
It is entered in the website, retained only in that browser tab's session storage,
and compared server-side with the Secrets Manager value. Rotate the secret after an
event or if it is shared more widely than intended.

## Limits and retention

- Uploads: 10 MiB maximum, enforced in the signed S3 form and checked again by Lambda
- JPEG, PNG, and PDF signatures are checked before a paid AI operation starts
- Documents and invoices: 20 pages maximum
- Uploads and job records: expire after 24 hours
- Result download links: 15 minutes
- Upload forms: 5 minutes

S3 lifecycle expiry is asynchronous and can occur after the exact 24-hour timestamp.
The DynamoDB TTL mechanism is also asynchronous. The website provides immediate
per-job deletion when a user wants the file removed sooner.

## Operations

Useful outputs:

```powershell
terraform output website_url
terraform output cloudfront_distribution_id
terraform output uploads_bucket
terraform output operations_topic_arn
terraform output waf_rate_limit_mode
```

CloudWatch alarms cover Lambda errors, throttles and p99 duration, API 5xx responses,
and the dead letter queue. AWS Budgets sends account-level notifications to
`budget_alert_email`.
The budget is intentionally account-level so it works immediately without waiting for
a user-defined cost-allocation tag to activate.

## Wikipedia enrichment

For a public-figure match, the processor sends only the recognised name to the
English Wikipedia MediaWiki REST search endpoint. It does not send the uploaded
image. The request uses a descriptive TechDerby user agent and a three-second timeout.
At most five matches are enriched per upload. Wikipedia failure is non-fatal: the
Rekognition result is still returned with an unavailable-context message.

The website links each description to its Wikipedia article and identifies Wikipedia
as the source. Review Wikimedia licensing and API usage requirements if this
integration is expanded beyond short event traffic.

## Deployment-day preflight

After making any source change, discard old saved plans and create a fresh one:

```powershell
terraform fmt -check -recursive
terraform validate
terraform plan -out=techderby.tfplan
terraform show techderby.tfplan
terraform apply techderby.tfplan
```

After a website release, clear the CloudFront cache so visitors receive the new
HTML, CSS, and JavaScript immediately:

```powershell
$distributionId = terraform output -raw cloudfront_distribution_id
aws cloudfront create-invalidation --distribution-id $distributionId --paths "/*"
```

Before inviting users:

1. Confirm the AWS Budget and operations-topic subscription emails.
2. Confirm Bedrock model access for `us.anthropic.claude-sonnet-4-6` by running a
   prompt in the Bedrock playground.
3. Create the DNS-only Cloudflare CNAME after apply and wait for CloudFront to deploy.
4. Test one small file in each of the four modes.
5. Delete one completed result and confirm the file link no longer works.
6. Keep WAF rules in Count mode for the first event, review logs, then enable blocking.

## Destroy

The application is intended to remain available until you deliberately destroy it:

```powershell
terraform destroy
```

The manually created Terraform state bucket and the Secrets Manager passcode secret
are deliberately outside this module and will remain. Empty and remove them separately
only when you no longer need their recovery history.
