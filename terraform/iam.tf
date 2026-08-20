data "aws_iam_policy_document" "lambda_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  for_each = local.lambda_role_names

  name               = "${var.project_name}-${each.key}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

data "aws_iam_policy_document" "presign" {
  statement {
    sid       = "WriteUploads"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.uploads.arn}/uploads/*"]
  }

  statement {
    sid       = "CreateJobs"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem"]
    resources = [aws_dynamodb_table.results.arn]
  }

  statement {
    sid       = "ReadPasscode"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [var.passcode_secret_arn]
  }

  statement {
    sid       = "WriteFunctionLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda["presign"].arn}:*"]
  }

  statement {
    sid       = "WriteTraces"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "presign" {
  name   = "${var.project_name}-presign-policy"
  role   = aws_iam_role.lambda["presign"].id
  policy = data.aws_iam_policy_document.presign.json
}

data "aws_iam_policy_document" "processor" {
  statement {
    sid       = "ReadUploads"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.uploads.arn}/uploads/*"]
  }

  statement {
    sid    = "RunRekognition"
    effect = "Allow"
    actions = [
      "rekognition:DetectLabels",
      "rekognition:RecognizeCelebrities",
    ]
    resources = ["*"]
  }

  statement {
    sid    = "StartTextract"
    effect = "Allow"
    actions = [
      "textract:StartDocumentTextDetection",
      "textract:StartExpenseAnalysis",
    ]
    resources = ["*"]
  }

  statement {
    sid       = "PassTextractNotificationRole"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.textract_publish.arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["textract.amazonaws.com"]
    }
  }

  statement {
    sid    = "UpdateJobs"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
    ]
    resources = [aws_dynamodb_table.results.arn]
  }

  statement {
    sid       = "SendAsyncFailures"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.lambda_failures.arn]
  }

  statement {
    sid       = "WriteFunctionLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda["processor"].arn}:*"]
  }

  statement {
    sid       = "WriteTraces"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "processor" {
  name   = "${var.project_name}-processor-policy"
  role   = aws_iam_role.lambda["processor"].id
  policy = data.aws_iam_policy_document.processor.json
}

data "aws_iam_policy_document" "collector" {
  statement {
    sid    = "ReadTextractResults"
    effect = "Allow"
    actions = [
      "textract:GetDocumentTextDetection",
      "textract:GetExpenseAnalysis",
    ]
    resources = ["*"]
  }

  statement {
    sid    = "FindAndUpdateJobs"
    effect = "Allow"
    actions = [
      "dynamodb:Query",
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
    ]
    resources = [
      aws_dynamodb_table.results.arn,
      "${aws_dynamodb_table.results.arn}/index/textractJobId-index",
    ]
  }

  statement {
    sid    = "InvokeSummaryProfile"
    effect = "Allow"
    actions = [
      "bedrock:GetInferenceProfile",
      "bedrock:InvokeModel",
    ]
    resources = [
      "arn:${data.aws_partition.current.partition}:bedrock:${var.aws_region}:${data.aws_caller_identity.current.account_id}:inference-profile/${var.bedrock_model_id}",
    ]
  }

  statement {
    sid       = "InvokeSummaryModelThroughProfile"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel"]
    resources = ["arn:${data.aws_partition.current.partition}:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6"]

    condition {
      test     = "StringEquals"
      variable = "bedrock:InferenceProfileArn"
      values = [
        "arn:${data.aws_partition.current.partition}:bedrock:${var.aws_region}:${data.aws_caller_identity.current.account_id}:inference-profile/${var.bedrock_model_id}",
      ]
    }
  }

  statement {
    sid     = "InvokeSummaryFallbackModel"
    effect  = "Allow"
    actions = ["bedrock:InvokeModel"]
    resources = [
      "arn:${data.aws_partition.current.partition}:bedrock:${var.aws_region}::foundation-model/${var.bedrock_fallback_model_id}",
    ]
  }

  statement {
    sid       = "SendAsyncFailures"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.lambda_failures.arn]
  }

  statement {
    sid       = "WriteFunctionLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda["collector"].arn}:*"]
  }

  statement {
    sid       = "WriteTraces"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "collector" {
  name   = "${var.project_name}-collector-policy"
  role   = aws_iam_role.lambda["collector"].id
  policy = data.aws_iam_policy_document.collector.json
}

data "aws_iam_policy_document" "results" {
  statement {
    sid    = "ManageUploadedObjects"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
    ]
    resources = ["${aws_s3_bucket.uploads.arn}/uploads/*"]
  }

  statement {
    sid       = "ListUploadedObjectVersions"
    effect    = "Allow"
    actions   = ["s3:ListBucket", "s3:ListBucketVersions"]
    resources = [aws_s3_bucket.uploads.arn]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["uploads/*"]
    }
  }

  statement {
    sid    = "ReadAndDeleteJobs"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:DeleteItem",
    ]
    resources = [aws_dynamodb_table.results.arn]
  }

  statement {
    sid       = "ReadPasscode"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [var.passcode_secret_arn]
  }

  statement {
    sid       = "WriteFunctionLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda["results"].arn}:*"]
  }

  statement {
    sid       = "WriteTraces"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "results" {
  name   = "${var.project_name}-results-policy"
  role   = aws_iam_role.lambda["results"].id
  policy = data.aws_iam_policy_document.results.json
}

data "aws_iam_policy_document" "textract_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["textract.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "textract_publish" {
  name               = "${var.project_name}-textract-publish-role"
  assume_role_policy = data.aws_iam_policy_document.textract_assume_role.json
}

data "aws_iam_policy_document" "textract_publish" {
  statement {
    sid       = "PublishCompletion"
    effect    = "Allow"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.textract_complete.arn]
  }
}

resource "aws_iam_role_policy" "textract_publish" {
  name   = "${var.project_name}-textract-publish-policy"
  role   = aws_iam_role.textract_publish.id
  policy = data.aws_iam_policy_document.textract_publish.json
}
