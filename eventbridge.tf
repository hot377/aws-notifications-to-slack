locals {
  event_rules = {
    health = {
      description = "AWS Health のイベントを通知する"
      pattern = {
        source = ["aws.health"]
      }
    }

    guardduty = {
      description = "GuardDuty の重大度 MEDIUM 以上の Finding を通知する"
      pattern = {
        source        = ["aws.guardduty"]
        "detail-type" = ["GuardDuty Finding"]
        detail = {
          severity = [{ numeric = [">=", 4] }]
        }
      }
    }

    securityhub = {
      description = "Security Hub の CRITICAL/HIGH の新規 Finding を通知する"
      pattern = {
        source        = ["aws.securityhub"]
        "detail-type" = ["Security Hub Findings - Imported"]
        detail = {
          findings = {
            Severity    = { Label = ["CRITICAL", "HIGH"] }
            Workflow    = { Status = ["NEW"] }
            RecordState = ["ACTIVE"]
          }
        }
      }
    }

    # 購読の threshold_expression は SNS 宛にしか効かず、EventBridge には全件届くためここで絞る
    cost = {
      description = "Cost Anomaly Detection の異常検知（影響額 ${var.cost_anomaly_threshold_usd} USD 以上）を通知する"
      pattern = {
        source        = ["aws.ce"]
        "detail-type" = ["Anomaly Detected"]
        detail = {
          impact = {
            totalImpact = [{ numeric = [">=", var.cost_anomaly_threshold_usd] }]
          }
        }
      }
    }

    # ALARM 遷移と、ALARM からの解消（OK）のみ。作成直後の INSUFFICIENT_DATA → OK は除外
    dlq_alarm = {
      description = "DLQ 滞留アラームの ALARM 遷移と解消（ALARM から OK）を通知する"
      pattern = {
        source        = ["aws.cloudwatch"]
        "detail-type" = ["CloudWatch Alarm State Change"]
        detail = {
          alarmName = [module.dlq_alarm.alarm_name]
          "$or" = [
            { state = { value = ["ALARM"] } },
            {
              state         = { value = ["OK"] }
              previousState = { value = ["ALARM"] }
            },
          ]
        }
      }
    }
  }
}

resource "aws_cloudwatch_event_rule" "notify" {
  for_each = local.event_rules

  name          = "${var.name_prefix}-${each.key}"
  description   = each.value.description
  event_pattern = jsonencode(each.value.pattern)
}

resource "aws_cloudwatch_event_target" "notify" {
  for_each = local.event_rules

  rule = aws_cloudwatch_event_rule.notify[each.key].name
  arn  = aws_lambda_function.notifier.arn
}

resource "aws_lambda_permission" "notify" {
  for_each = local.event_rules

  statement_id  = "AllowEventBridge-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.notifier.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.notify[each.key].arn
}

# us-east-1 → var.region への転送（ルールのターゲットは同一リージョンの Lambda しか指定できないため）

resource "aws_cloudwatch_event_rule" "global_forward" {
  provider = aws.us_east_1

  name          = "${var.name_prefix}-forward-to-${var.region}"
  description   = "us-east-1 にのみ配信される通知イベントを ${var.region} へ転送する"
  event_pattern = jsonencode({ source = ["aws.health", "aws.ce"] })
}

resource "aws_cloudwatch_event_target" "global_forward" {
  provider = aws.us_east_1

  rule     = aws_cloudwatch_event_rule.global_forward.name
  arn      = "arn:${local.partition}:events:${var.region}:${local.account_id}:event-bus/default"
  role_arn = aws_iam_role.event_forward.arn
}

data "aws_iam_policy_document" "events_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "event_forward" {
  name               = "${var.name_prefix}-event-forward"
  description        = "Allows EventBridge to forward events from us-east-1 to the default bus in ${var.region}"
  assume_role_policy = data.aws_iam_policy_document.events_assume.json
}

data "aws_iam_policy_document" "event_forward" {
  statement {
    effect    = "Allow"
    actions   = ["events:PutEvents"]
    resources = ["arn:${local.partition}:events:${var.region}:${local.account_id}:event-bus/default"]
  }
}

resource "aws_iam_role_policy" "event_forward" {
  name   = "${var.name_prefix}-event-forward"
  role   = aws_iam_role.event_forward.id
  policy = data.aws_iam_policy_document.event_forward.json
}
