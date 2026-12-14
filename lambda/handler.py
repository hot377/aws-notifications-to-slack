"""AWS 通知イベントを Slack へ投稿し、Bedrock (Claude) の翻訳・要約をスレッドに返信する。

- 同じイベントの続報は DynamoDB に保存した第一報のスレッドへ返信する（失敗時は新規投稿に倒す）
- リトライなし・失敗は DLQ 退避の設定なので、第一報は重複しない
- boto3 / anthropic は関数内で import する（SDK なしでユニットテストするため）
"""

import json
import logging
import os
import time
import urllib.request

PROMPT_PATH = os.path.join(os.path.dirname(__file__), "prompt.md")
SLACK_API_URL = "https://slack.com/api/chat.postMessage"

# Slack 投稿に載せる原文の最大文字数（超過分は切り詰める）
MAX_ORIGINAL_CHARS = 3000
# Bedrock に渡すイベント JSON の最大文字数
MAX_EVENT_JSON_CHARS = 20000
# スレッド対応表の既定の保持日数（環境変数 THREAD_TTL_DAYS で上書き）
DEFAULT_THREAD_TTL_DAYS = 30

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_slack_token_cache = None
_threads_table_cache = None


def handler(event, context):
    key = thread_key(event)
    parent_ts = None
    # ALARM 遷移は毎回新しいスレッド（別件の障害が古いスレッドに繋がらないように）
    if key and not starts_new_thread(event):
        parent_ts = load_thread_ts(key)

    text = format_event(event)
    if not parent_ts:
        text = with_mention(text)
    posted_ts = post_to_slack(text, thread_ts=parent_ts)
    thread_ts = parent_ts or posted_ts
    if key and not parent_ts:
        save_thread_ts(key, thread_ts)

    # ここから先で失敗しても第一報は投稿済み（DLQ から再処理するときは重複に注意）
    summary = summarize(event)
    post_to_slack(summary, thread_ts=thread_ts)
    return {"ok": True, "ts": posted_ts, "thread_ts": thread_ts}


def with_mention(text):
    """環境変数 SLACK_MENTION_USER_ID が設定されていれば、先頭にユーザーメンションを付ける。"""
    user_id = os.environ.get("SLACK_MENTION_USER_ID")
    if not user_id:
        return text
    return f"<@{user_id}> {text}"


def thread_key(event):
    """続報を同じスレッドにまとめるためのキーを返す。取れないソースは None（常に新規投稿）。"""
    source = event.get("source")
    detail = event.get("detail") or {}

    if source == "aws.health":
        value = detail.get("eventArn")
    elif source == "aws.cloudwatch":
        value = detail.get("alarmName")
    elif source == "aws.guardduty":
        value = detail.get("id")
    elif source == "aws.ce":
        value = detail.get("anomalyId")
    else:
        value = None

    # ソース間でキーが衝突しないようにソース名を前置する
    return f"{source}#{value}" if value else None


def starts_new_thread(event):
    """既存スレッドを探さず、必ず新しいスレッドを始めるイベントか。"""
    if event.get("source") == "aws.cloudwatch":
        state = (event.get("detail") or {}).get("state") or {}
        return state.get("value") == "ALARM"
    return False


def load_thread_ts(key):
    """スレッド対応表から thread_ts を取得する。無い・失敗時は None（新規投稿に倒す）。"""
    table = _threads_table()
    if table is None:
        return None
    try:
        item = table.get_item(Key={"thread_key": key}).get("Item")
    except Exception:
        logger.exception("スレッド対応表の読み取りに失敗したため新規投稿する: %s", key)
        return None
    if not item:
        return None
    # TTL の削除は遅延するため、期限切れの項目はここで無視する
    if int(item.get("expires_at", 0)) <= int(time.time()):
        return None
    return item.get("thread_ts")


def save_thread_ts(key, thread_ts):
    """スレッド対応表に thread_ts を保存する。失敗しても通知は続ける。"""
    table = _threads_table()
    if table is None:
        return
    ttl_days = int(os.environ.get("THREAD_TTL_DAYS", DEFAULT_THREAD_TTL_DAYS))
    try:
        table.put_item(
            Item={
                "thread_key": key,
                "thread_ts": thread_ts,
                "expires_at": int(time.time()) + ttl_days * 86400,
            }
        )
    except Exception:
        logger.exception(
            "スレッド対応表への保存に失敗した（続報は新規投稿になる）: %s", key
        )


def _threads_table():
    """スレッド対応表の DynamoDB Table（未設定なら None。実行環境内でキャッシュ）。"""
    global _threads_table_cache
    table_name = os.environ.get("THREADS_TABLE")
    if not table_name:
        return None
    if _threads_table_cache is None:
        import boto3

        _threads_table_cache = boto3.resource("dynamodb").Table(table_name)
    return _threads_table_cache


def format_event(event):
    """イベント原文を Slack の第一報テキスト（mrkdwn）に整形する。"""
    source = event.get("source", "unknown")
    detail = event.get("detail") or {}

    lines = [
        f"*AWS通知* `{source}` / {event.get('detail-type', '-')}",
        f"アカウント: {event.get('account', '-')} / リージョン: {event.get('region', '-')}"
        f" / 時刻: {event.get('time', '-')}",
    ]

    if source == "aws.health":
        lines.append(
            f"イベント: {detail.get('eventTypeCode', '-')}"
            f" ({detail.get('eventTypeCategory', '-')})"
            f" / サービス: {detail.get('service', '-')}"
            f" / ステータス: {detail.get('statusCode', '-')}"
        )
        descriptions = detail.get("eventDescription") or []
        if descriptions:
            lines.append(_truncate(descriptions[0].get("latestDescription", "")))
    elif source == "aws.guardduty":
        lines.append(
            f"Finding: {detail.get('title', '-')}"
            f" / 重大度: {detail.get('severity', '-')}"
            f" / タイプ: {detail.get('type', '-')}"
        )
        if detail.get("description"):
            lines.append(_truncate(detail["description"]))
    elif source == "aws.securityhub":
        findings = detail.get("findings") or [{}]
        first = findings[0]
        severity = (first.get("Severity") or {}).get("Label", "-")
        lines.append(f"Finding: {first.get('Title', '-')} / 重大度: {severity}")
        if first.get("Description"):
            lines.append(_truncate(first["Description"]))
    elif source == "aws.cloudwatch":
        state = detail.get("state") or {}
        previous = detail.get("previousState") or {}
        lines.append(
            f"アラーム: {detail.get('alarmName', '-')}"
            f" / 状態: {previous.get('value', '-')} → {state.get('value', '-')}"
        )
        queue_name = _alarm_queue_name(detail)
        if queue_name:
            lines.append(f"対象キュー: {queue_name}")
        if state.get("reason"):
            lines.append(_truncate(state["reason"]))
    elif source == "aws.ce":
        impact = detail.get("impact") or {}
        lines.append(
            f"コスト異常検知: {detail.get('monitorName', '-')}"
            f" / 対象: {detail.get('dimensionValue', '-')}"
        )
        lines.append(
            f"影響額: ${impact.get('totalImpact', '-')}"
            f" (実際 ${impact.get('totalActualSpend', '-')}"
            f" / 想定 ${impact.get('totalExpectedSpend', '-')})"
        )
        if detail.get("anomalyDetailsLink"):
            lines.append(detail["anomalyDetailsLink"])
    else:
        # 未知のソースはそのまま JSON を載せる（AI 要約はスレッドで補完される）
        lines.append(_truncate(json.dumps(detail, ensure_ascii=False)))

    return "\n".join(lines)


def _alarm_queue_name(detail):
    """アラームイベントの metrics 定義から対象 SQS キュー名を取り出す。"""
    metrics = (detail.get("configuration") or {}).get("metrics") or []
    for metric in metrics:
        metric_def = (metric.get("metricStat") or {}).get("metric") or {}
        queue_name = (metric_def.get("dimensions") or {}).get("QueueName")
        if queue_name:
            return queue_name
    return None


def build_prompt(event):
    """prompt.md のプロンプトにイベント JSON を連結して Bedrock への入力を作る。"""
    with open(PROMPT_PATH, encoding="utf-8") as f:
        prompt = f.read().strip()
    event_json = json.dumps(event, ensure_ascii=False, indent=2)
    return f"{prompt}\n\n---\n\n{_truncate(event_json, MAX_EVENT_JSON_CHARS)}"


def summarize(event):
    """Bedrock の Claude でイベントの日本語訳・要約を生成する。"""
    from anthropic import AnthropicBedrock

    client = AnthropicBedrock(
        aws_region=os.environ.get("BEDROCK_REGION", "ap-northeast-1")
    )
    response = client.messages.create(
        model=os.environ.get("BEDROCK_MODEL_ID", "jp.anthropic.claude-sonnet-4-6"),
        max_tokens=2048,
        messages=[{"role": "user", "content": build_prompt(event)}],
    )
    return "".join(block.text for block in response.content if block.type == "text")


def post_to_slack(text, thread_ts=None):
    """chat.postMessage で投稿し、投稿したメッセージの ts を返す。"""
    payload = {
        "channel": os.environ["SLACK_CHANNEL_ID"],
        "text": text,
        "unfurl_links": False,
    }
    if thread_ts:
        payload["thread_ts"] = thread_ts

    request = urllib.request.Request(
        SLACK_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {_slack_token()}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        body = json.loads(response.read())
    if not body.get("ok"):
        raise RuntimeError(f"Slack API error: {body.get('error')}")
    return body["ts"]


def _slack_token():
    """SSM SecureString から Bot Token を取得する（実行環境内でキャッシュ）。"""
    global _slack_token_cache
    if _slack_token_cache is None:
        import boto3

        ssm = boto3.client("ssm")
        _slack_token_cache = ssm.get_parameter(
            Name=os.environ["SLACK_TOKEN_PARAMETER"], WithDecryption=True
        )["Parameter"]["Value"]
    return _slack_token_cache


def _truncate(text, limit=MAX_ORIGINAL_CHARS):
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...(以下省略)"
