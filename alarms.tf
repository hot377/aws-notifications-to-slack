# DLQ 滞留アラーム。通知は eventbridge.tf の dlq_alarm ルール経由（alarm_actions は使わない）
module "dlq_alarm" {
  source = "./modules/sqs_queue_alarm"

  queue_name = aws_sqs_queue.dlq.name
  priority   = "P2"
}
