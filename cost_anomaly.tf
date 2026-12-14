# SERVICE ディメンションのモニターはアカウントに1つしか作れない。
# 既定モニター（Default-Services-Monitor）がある場合は import して使う。
resource "aws_ce_anomaly_monitor" "services" {
  name              = "${var.name_prefix}-service-monitor"
  monitor_type      = "DIMENSIONAL"
  monitor_dimension = "SERVICE"
}

# IMMEDIATE 購読には SNS サブスクライバーが必須なため作成する（購読者は置かない。通知の本経路は EventBridge）
resource "aws_sns_topic" "cost_anomaly" {
  name = "${var.name_prefix}-cost-anomaly"
}

data "aws_iam_policy_document" "cost_anomaly_topic" {
  statement {
    sid     = "AllowCostAlertsPublish"
    effect  = "Allow"
    actions = ["sns:Publish"]

    principals {
      type        = "Service"
      identifiers = ["costalerts.amazonaws.com"]
    }

    resources = [aws_sns_topic.cost_anomaly.arn]

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "cost_anomaly" {
  arn    = aws_sns_topic.cost_anomaly.arn
  policy = data.aws_iam_policy_document.cost_anomaly_topic.json
}

resource "aws_ce_anomaly_subscription" "immediate" {
  name      = "${var.name_prefix}-immediate"
  frequency = "IMMEDIATE"

  monitor_arn_list = [aws_ce_anomaly_monitor.services.arn]

  subscriber {
    type    = "SNS"
    address = aws_sns_topic.cost_anomaly.arn
  }

  threshold_expression {
    dimension {
      key           = "ANOMALY_TOTAL_IMPACT_ABSOLUTE"
      match_options = ["GREATER_THAN_OR_EQUAL"]
      values        = [tostring(var.cost_anomaly_threshold_usd)]
    }
  }

  depends_on = [aws_sns_topic_policy.cost_anomaly]
}
