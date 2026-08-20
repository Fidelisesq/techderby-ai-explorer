# TechDerby AI Lab

`ai.techderby.org` is a browser-based AWS AI demonstration with four
user-selected workflows:

| Code | Website workflow | Main analysis services |
|---|---|---|
| `IMG` | Image analysis | Amazon Rekognition label detection |
| `FACW` | Public-figure recognition with Wikipedia context | Amazon Rekognition and the Wikipedia APIs |
| `PDF` | Document summary | Amazon Textract and Amazon Bedrock |
| `RCPT` | Receipt or invoice analysis | Amazon Textract and Amazon Bedrock |

`FACW` is the documentation shorthand for the public-figure workflow. It reports
a possible celebrity match and is not a general identity-verification service.

Visitors enter a temporary event passcode, choose a workflow, and drag or select
their file on the website. The browser uploads the file directly to private Amazon
S3 storage using a short-lived, constrained presigned form. The file does not pass
through API Gateway or Lambda during upload.

## Shared request and upload path

All four workflows use the same secure entry path before their analysis branches:

1. Cloudflare provides DNS for `ai.techderby.org` and directs the hostname to the
   Amazon CloudFront distribution.
2. AWS WAF inspects requests at CloudFront. CloudFront serves the static website
   from a private S3 website bucket through Origin Access Control.
3. The browser sends the temporary passcode to `POST /api/session`. CloudFront
   routes `/api/*` to the Amazon API Gateway HTTP API and adds a private origin
   verification header.
4. API Gateway invokes the presign Lambda. It compares the passcode with the value
   in AWS Secrets Manager; the passcode remains only in the browser session.
5. When a visitor selects a file, the browser calls `POST /api/upload` with the
   chosen mode, original filename, and content type.
6. The presign Lambda validates the request, creates a DynamoDB job in
   `waiting_upload`, and returns a presigned S3 POST that expires after five minutes.
7. The browser posts the file directly to the private uploads bucket. The S3 form
   enforces the expected content type and a maximum size of 10 MiB.
8. An S3 `ObjectCreated` notification invokes the processor Lambda. It claims the
   DynamoDB job idempotently, checks the object size and file signature, and then
   selects one of the four processing branches below.

The S3 object key has the form:

```text
uploads/{mode}/{jobId}.{validated-extension}
```

```mermaid
flowchart LR
    U["Visitor's browser"] --> DNS["Cloudflare DNS"]
    DNS --> CF["CloudFront + AWS WAF"]
    CF --> WS3["Private S3 website bucket"]
    U -->|"session, upload request, result polling"| CF
    CF --> API["API Gateway HTTP API"]
    API --> PRE["Presign Lambda"]
    PRE --> SEC["Secrets Manager"]
    PRE --> DDB["DynamoDB job record"]
    PRE -->|"presigned POST"| U
    U -->|"file upload"| S3["Private S3 uploads bucket"]
    S3 -->|"ObjectCreated"| PROC["Processor Lambda"]
    PROC --> IMG["IMG: Rekognition labels"]
    PROC --> FACW["FACW: Rekognition + Wikipedia"]
    PROC --> DOC["PDF / RCPT: Textract"]
    DOC --> SNS["SNS completion topic"]
    SNS --> COL["Collector Lambda"]
    COL --> BR["Bedrock summary"]
    IMG --> DDB
    FACW --> DDB
    COL --> DDB
```

## `IMG` — image analysis

Accepted input: JPEG or PNG.

1. The processor Lambda passes an S3 object reference—not the image bytes from the
   browser—to Amazon Rekognition `DetectLabels`.
2. Rekognition reads the private object using the Lambda/service permissions and
   returns labels, confidence scores, and label categories.
3. The processor keeps up to 30 labels at or above the configured minimum confidence
   and writes the structured result to the DynamoDB job.
4. The job becomes `complete`, or `no_content` when no qualifying labels are found.
5. The browser obtains the result through the common polling path and renders the
   label cards and confidence indicators.

Data path:

```text
Browser -> uploads S3 -> processor Lambda -> Rekognition DetectLabels
        -> processor Lambda -> DynamoDB -> results Lambda -> browser
```

Services involved: Cloudflare DNS, CloudFront, AWS WAF, Amazon S3, API Gateway,
AWS Lambda, AWS Secrets Manager, Amazon Rekognition, Amazon DynamoDB, and Amazon
CloudWatch.

## `FACW` — public-figure recognition with Wikipedia context

Accepted input: JPEG or PNG.

1. The processor Lambda sends the uploaded S3 object reference to Amazon Rekognition
   `RecognizeCelebrities`.
2. Rekognition returns possible public-figure matches, match confidence, reference
   URLs, and the number of unrecognised faces. The application keeps up to five
   matches at or above the configured confidence threshold.
3. For each retained match, the Lambda sends only the recognised name to the English
   Wikipedia search API. The uploaded photograph is never sent to Wikipedia.
4. The matched Wikipedia page title is sent to the Wikipedia summary API. The
   returned description, article summary, title, and link are added to the result.
5. The enriched result is written to DynamoDB and displayed on the TechDerby page.
   The external article link remains available as an optional source link.
6. If Wikipedia is unavailable, Rekognition results can still complete with a clear
   enrichment status instead of failing the whole job.

Data path:

```text
Browser -> uploads S3 -> processor Lambda -> Rekognition RecognizeCelebrities
                                      |-> recognised name only -> Wikipedia APIs
                                      -> DynamoDB -> results Lambda -> browser
```

Services involved: Cloudflare DNS, CloudFront, AWS WAF, Amazon S3, API Gateway,
AWS Lambda, AWS Secrets Manager, Amazon Rekognition, Amazon DynamoDB, Amazon
CloudWatch, and the external Wikipedia search and summary APIs.

The displayed match is a similarity result, not proof of identity, and must not be
used for consequential decisions.

## `PDF` — document summary

Accepted input: PDF, up to 10 MiB and 20 pages.

1. After validating the uploaded PDF, the processor Lambda calls Amazon Textract
   `StartDocumentTextDetection` with the S3 object location, a unique request token,
   and the job id as a tag.
2. This is asynchronous. Textract reads the document from S3 while the website keeps
   polling the job and showing the current DynamoDB stage.
3. When Textract finishes, it publishes the job id and completion status to the
   encrypted `techderby-ai-textract-complete` Amazon SNS topic.
4. SNS invokes the collector Lambda. The collector locates the DynamoDB job by its
   Textract job id and claims collection idempotently so a duplicate notification
   cannot produce duplicate work.
5. The collector calls `GetDocumentTextDetection`, follows every pagination token,
   assembles the detected lines, and verifies the 20-page limit.
6. The collector sends extracted text—not the original PDF—to Amazon Bedrock. The
   configured model produces a plain-English overview and up to five key points.
7. The summary, page count, character count, an extracted-text preview, and status
   are stored in DynamoDB. If Bedrock is temporarily unavailable, the extracted text
   can still be returned with `summaryStatus: unavailable`.

Data path:

```text
Browser -> uploads S3 -> processor Lambda -> Textract async job
        -> SNS completion topic -> collector Lambda -> Textract result pages
        -> extracted text -> Bedrock -> DynamoDB -> results Lambda -> browser
```

Services involved: Cloudflare DNS, CloudFront, AWS WAF, Amazon S3, API Gateway,
AWS Lambda, AWS Secrets Manager, Amazon Textract, Amazon SNS, Amazon Bedrock,
Amazon DynamoDB, Amazon CloudWatch, and Amazon SQS as the failed-event destination.

## `RCPT` — receipt or invoice analysis

Accepted input: JPEG, PNG, or PDF, up to 10 MiB and 20 pages.

1. The processor Lambda calls Amazon Textract `StartExpenseAnalysis` with the private
   S3 object location and SNS completion channel.
2. Textract asynchronously extracts expense documents, including summary fields and
   line-item groups, and then publishes the completion notification to SNS.
3. SNS invokes the collector Lambda. The collector retrieves all result pages with
   `GetExpenseAnalysis`, cleans extracted values, and masks long payment-card-like
   numbers to their last four digits.
4. The structured summary fields and line items are sent to Amazon Bedrock—not the
   original receipt or invoice. Bedrock produces a short explanation using only the
   extracted facts and is instructed not to repeat account or card numbers.
5. DynamoDB stores the structured fields, line items, page count, summary, and final
   status. If Bedrock is unavailable, the Textract fields and line items still remain
   usable and the UI reports that only the AI summary is unavailable.

Data path:

```text
Browser -> uploads S3 -> processor Lambda -> Textract expense job
        -> SNS completion topic -> collector Lambda -> Textract expense pages
        -> cleaned fields and line items -> Bedrock
        -> DynamoDB -> results Lambda -> browser
```

Services involved: Cloudflare DNS, CloudFront, AWS WAF, Amazon S3, API Gateway,
AWS Lambda, AWS Secrets Manager, Amazon Textract, Amazon SNS, Amazon Bedrock,
Amazon DynamoDB, Amazon CloudWatch, and Amazon SQS as the failed-event destination.

## Result retrieval and deletion

The browser polls `GET /api/results/{jobId}` through CloudFront and API Gateway.
The results Lambda reads the DynamoDB record and returns only the public job fields.
While a file still exists, it can also return a 15-minute presigned S3 download URL
for the **View uploaded file** action.

Selecting **Delete file and result** calls `DELETE /api/results/{jobId}`. The results
Lambda deletes every current/non-current version of that upload from S3 and deletes
the DynamoDB record.

Automatic retention is also configured:

- Each job receives an `expiresAt` value 24 hours after creation. DynamoDB TTL removes
  the result record asynchronously after that time.
- The uploads bucket lifecycle expires current and non-current object versions after
  one day. S3 lifecycle execution can occur later than the displayed scheduled time.
- CloudFront access logs expire after 30 days; application, API, and WAF log retention
  is configured separately in Terraform.

## Reliability and operational services

- S3 events, SNS delivery, and asynchronous Lambda invocation can be delivered more
  than once. Conditional DynamoDB updates make processor and collector work
  idempotent.
- Processor and collector asynchronous failures are retried up to two times. Events
  that still fail are sent to the encrypted `techderby-ai-lambda-failures` SQS queue
  for investigation. SQS is not in the normal successful PDF/RCPT processing path.
- Amazon CloudWatch stores structured Lambda/API/WAF logs, metrics, alarms, and the
  operational dashboard. AWS X-Ray tracing is enabled for the Lambda functions.
- The Bedrock primary and fallback model identifiers are Terraform variables. A
  fallback is attempted for supported model-access or availability errors.
- An SNS operations topic delivers CloudWatch alarm notifications to the separately
  confirmed email subscription. It is distinct from the internal Textract completion
  topic.

## Current implementation

- Responsive, keyboard-operable front end in [`website/`](website/)
- Four Python 3.12 Lambda handlers in
  [`terraform/lambda_packages/`](terraform/lambda_packages/)
- Terraform for CloudFront, WAF, API Gateway, Lambda, S3, DynamoDB, SNS, SQS,
  Rekognition, Textract, Bedrock permissions, CloudWatch alarms, and an AWS Budget
- 10 MiB upload cap, 20-page document cap, and 24-hour S3/DynamoDB expiry
- Immediate per-job deletion from the website
- Browser-session validation, upload progress, cancellation, automatic job recovery,
  accessible result views, copy, and JSON download actions
- Duplicate-event protection and file-signature checks before paid processing begins
- Cloudflare remains authoritative for `techderby.org`; Terraform outputs the
  CloudFront target used by its DNS record

## Deploy

Follow [`terraform/README.md`](terraform/README.md). It includes the manual backend
bucket settings, passcode secret, ACM certificate, Bedrock access, Terraform, and
Cloudflare steps.

## Repository map

| Path | Purpose |
|---|---|
| `website/` | Static site delivered by CloudFront |
| `terraform/` | Production AWS infrastructure and Lambda packages |
| `tests/` | Lambda helper tests and the optional browser smoke test |
