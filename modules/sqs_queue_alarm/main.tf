# SQS キューの滞留アラーム。名前は <キュー名>-messages-visible-<優先度>
# 通知は alarm_actions ではなく、呼び出し側で状態変化イベントを拾う

resource "aws_cloudwatch_metric_alarm" "messages_visible" {
  alarm_name        = "${var.queue_name}-messages-visible-${lower(var.priority)}"
  alarm_description = "${var.queue_name} にメッセージが滞留しています"

  namespace   = "AWS/SQS"
  metric_name = "ApproximateNumberOfMessagesVisible"
  dimensions = {
    QueueName = var.queue_name
  }

  statistic           = "Maximum"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  period              = 300
  evaluation_periods  = 1

  # メトリクスが欠落してもキューが空なだけなので ALARM にしない
  treat_missing_data = "notBreaching"

}
