variable "region" {
  type        = string
  description = "リソースを作成するリージョン"
  default     = "ap-northeast-1"
}

variable "name_prefix" {
  type        = string
  description = "この構成で作成するリソース名のプレフィックス"
  default     = "notifications"
}

variable "slack_channel_id" {
  type        = string
  description = "通知先 Slack チャネルの ID（C で始まる。チャネル名ではない）"
}

variable "slack_bot_token_parameter" {
  type        = string
  description = "Slack Bot Token（xoxb-）を格納した SSM SecureString パラメータ名（Terraform 管理外。README 参照）"
  default     = "/notifications/slack-bot-token"
}

variable "slack_mention_user_id" {
  type        = string
  description = "第一報でメンションする Slack メンバー ID（U で始まる）。空文字ならメンションしない"
  default     = ""
}

variable "bedrock_model_id" {
  type        = string
  description = "翻訳・要約に使う Bedrock の推論プロファイル ID"
  default     = "jp.anthropic.claude-sonnet-4-6"
}

variable "bedrock_region" {
  type        = string
  description = "Bedrock を呼び出すリージョン"
  default     = "ap-northeast-1"
}

variable "lambda_timeout" {
  type        = number
  description = "Lambda のタイムアウト秒数（Bedrock の応答待ちを含む）"
  default     = 180
}

variable "thread_ttl_days" {
  type        = number
  description = "続報を同じ Slack スレッドにまとめる期間（日）"
  default     = 30
}

variable "cost_anomaly_threshold_usd" {
  type        = number
  description = "Cost Anomaly Detection の即時アラートを発火させる影響額（USD）のしきい値"
  default     = 10
}

variable "tags" {
  type        = map(string)
  description = "全リソースに付与する追加タグ（例: { Env = \"dev\", Owner = \"your-name\" }）"
  default     = {}
}
