# 続報を同じ Slack スレッドにまとめるための thread_key → thread_ts の対応表（TTL で自動削除）
resource "aws_dynamodb_table" "threads" {
  name         = "${var.name_prefix}-threads"
  billing_mode = "PAY_PER_REQUEST"

  hash_key = "thread_key"

  attribute {
    name = "thread_key"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
}
