output "lambda_function_name" {
  value       = aws_lambda_function.notifier.function_name
  description = "通知処理 Lambda の関数名"
}

output "dlq_url" {
  value       = aws_sqs_queue.dlq.url
  description = "処理に失敗したイベントの退避先（DLQ）の URL"
}

output "cost_anomaly_topic_arn" {
  value       = aws_sns_topic.cost_anomaly.arn
  description = "Cost Anomaly Detection の即時アラート購読に使う SNS トピックの ARN"
}
