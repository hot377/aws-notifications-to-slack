# anthropic SDK を同梱するため apply 時に scripts/build.sh でビルドする（archive_file では依存順序を表せない）

locals {
  lambda_src_dir  = "${path.module}/lambda"
  lambda_zip_path = "${path.module}/dist/lambda.zip"

  # __pycache__ は除外（テスト実行で偽の差分が出るため）
  lambda_src_hash = sha256(join("", [
    for f in sort(fileset(local.lambda_src_dir, "**")) : filesha256("${local.lambda_src_dir}/${f}")
    if !strcontains(f, "__pycache__")
  ]))

  function_name = "${var.name_prefix}-to-slack"
}

resource "terraform_data" "lambda_build" {
  triggers_replace = local.lambda_src_hash
  input            = local.lambda_src_hash

  provisioner "local-exec" {
    command = "${path.module}/scripts/build.sh"
  }
}

resource "aws_lambda_function" "notifier" {
  function_name = local.function_name
  description   = "Post AWS notifications to Slack with AI translation and summary in thread"

  filename = local.lambda_zip_path
  # zip ではなくソースのハッシュを使う（ビルド前でも plan できるように）
  source_code_hash = terraform_data.lambda_build.output

  runtime       = "python3.13"
  architectures = ["arm64"] # build.sh の wheel 取得プラットフォームと揃えること
  handler       = "handler.handler"
  timeout       = var.lambda_timeout
  memory_size   = 256

  role = aws_iam_role.lambda.arn

  environment {
    variables = {
      SLACK_CHANNEL_ID      = var.slack_channel_id
      SLACK_TOKEN_PARAMETER = var.slack_bot_token_parameter
      SLACK_MENTION_USER_ID = var.slack_mention_user_id
      BEDROCK_MODEL_ID      = var.bedrock_model_id
      BEDROCK_REGION        = var.bedrock_region
      THREADS_TABLE         = aws_dynamodb_table.threads.name
      THREAD_TTL_DAYS       = tostring(var.thread_ttl_days)
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda]
}

# リトライすると第一報が重複投稿されるため、リトライせず DLQ へ退避する
resource "aws_lambda_function_event_invoke_config" "notifier" {
  function_name = aws_lambda_function.notifier.function_name

  maximum_retry_attempts = 0

  destination_config {
    on_failure {
      destination = aws_sqs_queue.dlq.arn
    }
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${local.function_name}"
  retention_in_days = 30
}

resource "aws_sqs_queue" "dlq" {
  name                      = "${var.name_prefix}-dlq"
  message_retention_seconds = 1209600 # 14日（SQS の最大値）
}

data "aws_iam_policy_document" "lambda_assume" {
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
  name = "${var.name_prefix}-lambda"
  # IAM の description はマルチバイト不可
  description        = "Execution role for the notifications-to-slack Lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "lambda" {
  statement {
    sid    = "Logs"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["${aws_cloudwatch_log_group.lambda.arn}:*"]
  }

  statement {
    sid       = "ReadSlackToken"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = ["arn:${local.partition}:ssm:${var.region}:${local.account_id}:parameter${var.slack_bot_token_parameter}"]
  }

  # 推論プロファイル経由の呼び出しは、プロファイルと foundation-model の両方への許可が必要
  statement {
    sid    = "InvokeBedrock"
    effect = "Allow"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
    ]
    resources = [
      "arn:${local.partition}:bedrock:*::foundation-model/anthropic.*",
      "arn:${local.partition}:bedrock:*:${local.account_id}:inference-profile/*",
    ]
  }

  statement {
    sid    = "ThreadTable"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
    ]
    resources = [aws_dynamodb_table.threads.arn]
  }

  statement {
    sid       = "SendToDlq"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.dlq.arn]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "${var.name_prefix}-lambda"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}
