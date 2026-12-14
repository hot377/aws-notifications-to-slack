# aws-notifications-to-slack

[English](README.md) | 日本語

AWS の重要通知を Slack に投稿し、Amazon Bedrock（Claude）による日本語訳・推奨対応を同じスレッドに返信する Terraform 構成です。

```
EventBridge ─→ Lambda ─┬→ Slack（原文を投稿）
                       ├→ Bedrock（日本語訳・要約）→ Slack（スレッドに返信）
                       └→ 失敗時は SQS DLQ → CloudWatch アラーム → Slack
```

- 同じイベントの続報・解消報は、DynamoDB で第一報のスレッドにまとめる
- 第一報の重複を防ぐため、Lambda はリトライせず DLQ に退避する
- us-east-1 にしか届かないイベントは ap-northeast-1 へ転送して処理する

## 通知対象

| 通知 | 条件 |
| --- | --- |
| AWS Health | すべて |
| Cost Anomaly Detection | 影響額が `cost_anomaly_threshold_usd`（既定 10 USD）以上 |
| GuardDuty | 重大度 MEDIUM 以上 |
| Security Hub | CRITICAL / HIGH の新規 Finding |

> [!NOTE]
> GuardDuty / Security Hub は、各サービスを有効化している場合のみ通知されます（有効化はこの構成に含みません）。

## セットアップ

1. **Slack App を作成**し、Bot Token Scopes に `chat:write` を追加してインストール。Bot を通知先チャネルに招待する
2. **Bot Token を SSM に登録**（Terraform 管理外）

   ```bash
   read -s SLACK_BOT_TOKEN
   aws ssm put-parameter --name /notifications/slack-bot-token \
     --type SecureString --value "$SLACK_BOT_TOKEN" --region ap-northeast-1
   unset SLACK_BOT_TOKEN
   ```

3. **Bedrock で Anthropic モデルを利用可能にする**（利用用途フォームの提出が必要）
4. **デプロイ**（Terraform 1.11 以上、`python3` / pip / `zip` が必要）

   ```bash
   cp backend.hcl.example backend.hcl
   cp terraform.tfvars.example terraform.tfvars
   terraform init -backend-config=backend.hcl
   terraform apply
   ```

変数の一覧は [variables.tf](variables.tf)、翻訳・要約のプロンプトは [lambda/prompt.md](lambda/prompt.md) を参照してください。

## テスト

```bash
python3 -m pytest tests/
```

## 運用

DLQ に滞留すると Slack に通知されます。Lambda のログで原因を確認し、必要なら Lambda コンソールから再実行してください（第一報が投稿済みなら重複に注意）。

## ライセンス

[MIT](LICENSE)
