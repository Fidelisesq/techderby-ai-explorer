resource "aws_cloudwatch_log_group" "lambda" {
  for_each = local.function_names

  name              = "/aws/lambda/${each.value}"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/apigateway/${var.project_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_sqs_queue" "lambda_failures" {
  name                      = "${var.project_name}-lambda-failures"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

data "aws_iam_policy_document" "lambda_failures_queue" {
  statement {
    sid    = "DenyInsecureTransport"
    effect = "Deny"

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    actions   = ["sqs:*"]
    resources = [aws_sqs_queue.lambda_failures.arn]

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_sqs_queue_policy" "lambda_failures" {
  queue_url = aws_sqs_queue.lambda_failures.id
  policy    = data.aws_iam_policy_document.lambda_failures_queue.json
}

resource "aws_sns_topic" "textract_complete" {
  name              = "${var.project_name}-textract-complete"
  kms_master_key_id = "alias/aws/sns"
}

data "archive_file" "presign" {
  type        = "zip"
  source_dir  = "${path.module}/lambda_packages/presign"
  output_path = "${path.module}/presign.zip"
}

data "archive_file" "processor" {
  type        = "zip"
  source_dir  = "${path.module}/lambda_packages/processor"
  output_path = "${path.module}/processor.zip"
}

data "archive_file" "collector" {
  type        = "zip"
  source_dir  = "${path.module}/lambda_packages/collector"
  output_path = "${path.module}/collector.zip"
}

data "archive_file" "results" {
  type        = "zip"
  source_dir  = "${path.module}/lambda_packages/results"
  output_path = "${path.module}/results.zip"
}

resource "aws_lambda_function" "presign" {
  function_name = local.function_names.presign
  role          = aws_iam_role.lambda["presign"].arn
  runtime       = "python3.12"
  architectures = ["arm64"]
  handler       = "lambda_function.lambda_handler"
  timeout       = 15
  memory_size   = 256

  filename         = data.archive_file.presign.output_path
  source_code_hash = data.archive_file.presign.output_base64sha256

  reserved_concurrent_executions = var.api_reserved_concurrency

  tracing_config {
    mode = "Active"
  }

  environment {
    variables = {
      BUCKET_NAME         = aws_s3_bucket.uploads.id
      DYNAMODB_TABLE      = aws_dynamodb_table.results.name
      MAX_UPLOAD_BYTES    = tostring(var.max_upload_bytes)
      ORIGIN_VERIFY_TOKEN = random_password.origin_verify_token.result
      PASSCODE_SECRET_ARN = var.passcode_secret_arn
      RETENTION_SECONDS   = tostring(local.retention_seconds)
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy.presign,
  ]
}

resource "aws_lambda_function" "processor" {
  function_name = local.function_names.processor
  role          = aws_iam_role.lambda["processor"].arn
  runtime       = "python3.12"
  architectures = ["arm64"]
  handler       = "lambda_function.lambda_handler"
  timeout       = 120
  memory_size   = 512

  filename         = data.archive_file.processor.output_path
  source_code_hash = data.archive_file.processor.output_base64sha256

  reserved_concurrent_executions = var.processor_reserved_concurrency

  tracing_config {
    mode = "Active"
  }

  environment {
    variables = {
      DYNAMODB_TABLE     = aws_dynamodb_table.results.name
      MAX_UPLOAD_BYTES   = tostring(var.max_upload_bytes)
      MIN_CONFIDENCE     = tostring(var.rekognition_min_confidence)
      TEXTRACT_ROLE_ARN  = aws_iam_role.textract_publish.arn
      TEXTRACT_TOPIC_ARN = aws_sns_topic.textract_complete.arn
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy.processor,
  ]
}

resource "aws_lambda_function" "collector" {
  function_name = local.function_names.collector
  role          = aws_iam_role.lambda["collector"].arn
  runtime       = "python3.12"
  architectures = ["arm64"]
  handler       = "lambda_function.lambda_handler"
  timeout       = 300
  memory_size   = 512

  filename         = data.archive_file.collector.output_path
  source_code_hash = data.archive_file.collector.output_base64sha256

  reserved_concurrent_executions = var.collector_reserved_concurrency

  tracing_config {
    mode = "Active"
  }

  environment {
    variables = {
      BEDROCK_FALLBACK_MODEL_ID = var.bedrock_fallback_model_id
      BEDROCK_MODEL_ID          = var.bedrock_model_id
      DYNAMODB_TABLE            = aws_dynamodb_table.results.name
      MAX_BEDROCK_INPUT_CHARS   = "50000"
      MAX_PAGES                 = tostring(var.max_document_pages)
      TEXT_PREVIEW_CHARS        = "12000"
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy.collector,
  ]
}

resource "aws_lambda_function" "results" {
  function_name = local.function_names.results
  role          = aws_iam_role.lambda["results"].arn
  runtime       = "python3.12"
  architectures = ["arm64"]
  handler       = "lambda_function.lambda_handler"
  timeout       = 20
  memory_size   = 256

  filename         = data.archive_file.results.output_path
  source_code_hash = data.archive_file.results.output_base64sha256

  reserved_concurrent_executions = var.api_reserved_concurrency

  tracing_config {
    mode = "Active"
  }

  environment {
    variables = {
      BUCKET_NAME         = aws_s3_bucket.uploads.id
      DYNAMODB_TABLE      = aws_dynamodb_table.results.name
      ORIGIN_VERIFY_TOKEN = random_password.origin_verify_token.result
      PASSCODE_SECRET_ARN = var.passcode_secret_arn
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy.results,
  ]
}

resource "aws_lambda_permission" "s3_processor" {
  statement_id   = "AllowS3Invoke"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.processor.function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.uploads.arn
  source_account = data.aws_caller_identity.current.account_id
}

resource "aws_s3_bucket_notification" "uploads" {
  bucket = aws_s3_bucket.uploads.id

  lambda_function {
    lambda_function_arn = aws_lambda_function.processor.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "uploads/"
  }

  depends_on = [aws_lambda_permission.s3_processor]
}

resource "aws_lambda_permission" "sns_collector" {
  statement_id  = "AllowSNSInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.collector.function_name
  principal     = "sns.amazonaws.com"
  source_arn    = aws_sns_topic.textract_complete.arn
}

resource "aws_sns_topic_subscription" "collector" {
  topic_arn = aws_sns_topic.textract_complete.arn
  protocol  = "lambda"
  endpoint  = aws_lambda_function.collector.arn
}

resource "aws_lambda_function_event_invoke_config" "processor" {
  function_name                = aws_lambda_function.processor.function_name
  maximum_event_age_in_seconds = 3600
  maximum_retry_attempts       = 2

  destination_config {
    on_failure {
      destination = aws_sqs_queue.lambda_failures.arn
    }
  }
}

resource "aws_lambda_function_event_invoke_config" "collector" {
  function_name                = aws_lambda_function.collector.function_name
  maximum_event_age_in_seconds = 3600
  maximum_retry_attempts       = 2

  destination_config {
    on_failure {
      destination = aws_sqs_queue.lambda_failures.arn
    }
  }
}

resource "aws_apigatewayv2_api" "api" {
  name          = "${var.project_name}-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.api.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = 30
    throttling_rate_limit  = 10
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api.arn
    format = jsonencode({
      requestId        = "$context.requestId"
      httpMethod       = "$context.httpMethod"
      routeKey         = "$context.routeKey"
      status           = "$context.status"
      responseLength   = "$context.responseLength"
      integrationError = "$context.integrationErrorMessage"
    })
  }
}

resource "aws_apigatewayv2_integration" "presign" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.presign.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 15000
}

resource "aws_apigatewayv2_integration" "results" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.results.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 20000
}

resource "aws_apigatewayv2_route" "upload" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "POST /api/upload"
  target    = "integrations/${aws_apigatewayv2_integration.presign.id}"
}

resource "aws_apigatewayv2_route" "session" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "POST /api/session"
  target    = "integrations/${aws_apigatewayv2_integration.presign.id}"
}

resource "aws_apigatewayv2_route" "health" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "GET /api/health"
  target    = "integrations/${aws_apigatewayv2_integration.results.id}"
}

resource "aws_apigatewayv2_route" "result_get" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "GET /api/results/{jobId}"
  target    = "integrations/${aws_apigatewayv2_integration.results.id}"
}

resource "aws_apigatewayv2_route" "result_delete" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "DELETE /api/results/{jobId}"
  target    = "integrations/${aws_apigatewayv2_integration.results.id}"
}

resource "aws_lambda_permission" "api_presign" {
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.presign.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/*"
}

resource "aws_lambda_permission" "api_results" {
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.results.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/*"
}
