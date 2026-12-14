"""handler.py のユニットテスト。

anthropic / boto3 に依存しない部分（イベント整形・プロンプト構築・Slack ペイロード）を
検証する。実行は層ディレクトリで `python3 -m pytest tests/`。
"""

import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambda"))

import handler  # noqa: E402


HEALTH_EVENT = {
    "source": "aws.health",
    "detail-type": "AWS Health Event",
    "account": "123456789012",
    "region": "ap-northeast-1",
    "time": "2026-07-17T00:00:00Z",
    "detail": {
        "eventTypeCode": "AWS_EC2_INSTANCE_MAINTENANCE_SCHEDULED",
        "eventTypeCategory": "scheduledChange",
        "service": "EC2",
        "eventDescription": [{"latestDescription": "Maintenance is scheduled."}],
    },
}

CE_EVENT = {
    "source": "aws.ce",
    "detail-type": "Anomaly Detected",
    "account": "123456789012",
    "region": "us-east-1",
    "time": "2026-07-17T00:00:00Z",
    "detail": {
        "monitorName": "notifications-service-monitor",
        "dimensionValue": "Amazon EC2",
        "impact": {
            "totalImpact": 100,
            "totalActualSpend": 130,
            "totalExpectedSpend": 30,
        },
        "anomalyDetailsLink": "https://console.aws.amazon.com/cost-management/home",
    },
}


CLOUDWATCH_ALARM_EVENT = {
    "source": "aws.cloudwatch",
    "detail-type": "CloudWatch Alarm State Change",
    "account": "123456789012",
    "region": "ap-northeast-1",
    "time": "2026-07-17T00:00:00Z",
    "detail": {
        "alarmName": "notifications-dlq-messages-visible-p2",
        "state": {
            "value": "ALARM",
            "reason": (
                "Threshold Crossed: 1 datapoint [1.0] was greater than or equal "
                "to the threshold (1.0)."
            ),
            "timestamp": "2026-07-17T00:00:00.000+0000",
        },
        "previousState": {"value": "OK"},
        "configuration": {
            "metrics": [
                {
                    "id": "m1",
                    "metricStat": {
                        "metric": {
                            "namespace": "AWS/SQS",
                            "name": "ApproximateNumberOfMessagesVisible",
                            "dimensions": {"QueueName": "notifications-dlq"},
                        },
                        "period": 300,
                        "stat": "Maximum",
                    },
                }
            ]
        },
    },
}


class TestFormatEvent:
    def test_health(self):
        text = handler.format_event(HEALTH_EVENT)
        assert "aws.health" in text
        assert "AWS_EC2_INSTANCE_MAINTENANCE_SCHEDULED" in text
        assert "scheduledChange" in text
        assert "Maintenance is scheduled." in text

    def test_guardduty(self):
        event = {
            "source": "aws.guardduty",
            "detail-type": "GuardDuty Finding",
            "detail": {
                "title": "Suspicious activity",
                "severity": 8,
                "type": "Recon:EC2/PortProbeUnprotectedPort",
                "description": "A port probe was detected.",
            },
        }
        text = handler.format_event(event)
        assert "Suspicious activity" in text
        assert "8" in text
        assert "A port probe was detected." in text

    def test_securityhub(self):
        event = {
            "source": "aws.securityhub",
            "detail-type": "Security Hub Findings - Imported",
            "detail": {
                "findings": [
                    {
                        "Title": "S3 bucket is public",
                        "Severity": {"Label": "CRITICAL"},
                        "Description": "A bucket allows public access.",
                    }
                ]
            },
        }
        text = handler.format_event(event)
        assert "S3 bucket is public" in text
        assert "CRITICAL" in text

    def test_cost_anomaly(self):
        text = handler.format_event(CE_EVENT)
        assert "notifications-service-monitor" in text
        assert "Amazon EC2" in text
        assert "$100" in text
        assert "https://console.aws.amazon.com/cost-management/home" in text

    def test_cloudwatch_alarm(self):
        text = handler.format_event(CLOUDWATCH_ALARM_EVENT)
        assert "notifications-dlq-messages-visible-p2" in text
        assert "OK → ALARM" in text
        assert "対象キュー: notifications-dlq" in text
        assert "Threshold Crossed" in text

    def test_cloudwatch_alarm_without_queue_dimension(self):
        # SQS 以外のアラームでもキュー行が抜けるだけで整形できること
        event = json.loads(json.dumps(CLOUDWATCH_ALARM_EVENT))
        event["detail"]["configuration"]["metrics"][0]["metricStat"]["metric"][
            "dimensions"
        ] = {"FunctionName": "notifier"}
        text = handler.format_event(event)
        assert "notifications-dlq-messages-visible-p2" in text
        assert "対象キュー" not in text

    def test_unknown_source_falls_back_to_json(self):
        event = {"source": "aws.something", "detail": {"key": "value"}}
        text = handler.format_event(event)
        assert '"key"' in text
        assert '"value"' in text

    def test_long_description_is_truncated(self):
        event = dict(HEALTH_EVENT)
        event["detail"] = dict(HEALTH_EVENT["detail"])
        event["detail"]["eventDescription"] = [
            {"latestDescription": "x" * (handler.MAX_ORIGINAL_CHARS + 100)}
        ]
        text = handler.format_event(event)
        assert "...(以下省略)" in text


class TestBuildPrompt:
    def test_contains_prompt_and_event_json(self):
        prompt = handler.build_prompt(HEALTH_EVENT)
        # prompt.md の内容が先頭に来る
        assert "日本語訳" in prompt
        assert "推奨対応" in prompt
        # イベント JSON が後続する
        assert "AWS_EC2_INSTANCE_MAINTENANCE_SCHEDULED" in prompt

    def test_large_event_is_truncated(self):
        event = {"source": "aws.health", "detail": {"big": "x" * 50000}}
        prompt = handler.build_prompt(event)
        assert len(prompt) < 25000


class TestPostToSlack:
    @pytest.fixture(autouse=True)
    def env(self, monkeypatch):
        monkeypatch.setenv("SLACK_CHANNEL_ID", "C0123456789")
        monkeypatch.setattr(handler, "_slack_token_cache", "xoxb-test")

    def _fake_urlopen(self, captured):
        class FakeResponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake(request, timeout=None):
            captured["request"] = request
            captured["payload"] = json.loads(request.data)
            return FakeResponse(json.dumps({"ok": True, "ts": "123.456"}).encode())

        return fake

    def test_first_post(self, monkeypatch):
        captured = {}
        monkeypatch.setattr(
            handler.urllib.request, "urlopen", self._fake_urlopen(captured)
        )
        ts = handler.post_to_slack("hello")
        assert ts == "123.456"
        assert captured["payload"]["channel"] == "C0123456789"
        assert captured["payload"]["text"] == "hello"
        assert "thread_ts" not in captured["payload"]
        assert captured["request"].headers["Authorization"] == "Bearer xoxb-test"

    def test_thread_reply(self, monkeypatch):
        captured = {}
        monkeypatch.setattr(
            handler.urllib.request, "urlopen", self._fake_urlopen(captured)
        )
        handler.post_to_slack("summary", thread_ts="123.456")
        assert captured["payload"]["thread_ts"] == "123.456"

    def test_slack_error_raises(self, monkeypatch):
        class FakeResponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        monkeypatch.setattr(
            handler.urllib.request,
            "urlopen",
            lambda request, timeout=None: FakeResponse(
                json.dumps({"ok": False, "error": "channel_not_found"}).encode()
            ),
        )
        with pytest.raises(RuntimeError, match="channel_not_found"):
            handler.post_to_slack("hello")

    def test_thread_reply_is_not_broadcast(self, monkeypatch):
        # 続報（解消報を含む）はスレッド内だけに返信し、チャネルには表示しない
        captured = {}
        monkeypatch.setattr(
            handler.urllib.request, "urlopen", self._fake_urlopen(captured)
        )
        handler.post_to_slack("resolved", thread_ts="123.456")
        assert "reply_broadcast" not in captured["payload"]


def _with_detail(event, **detail):
    """サンプルイベントの detail を一部上書きしたコピーを返す。"""
    copied = json.loads(json.dumps(event))
    copied["detail"].update(detail)
    return copied


HEALTH_ARN = (
    "arn:aws:health:ap-northeast-1::event/CONNECT/AWS_CONNECT_OPERATIONAL_ISSUE/abc"
)


class TestThreadKey:
    def test_health_uses_event_arn(self):
        event = _with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN)
        assert handler.thread_key(event) == f"aws.health#{HEALTH_ARN}"

    def test_cloudwatch_uses_alarm_name(self):
        assert (
            handler.thread_key(CLOUDWATCH_ALARM_EVENT)
            == "aws.cloudwatch#notifications-dlq-messages-visible-p2"
        )

    def test_guardduty_uses_finding_id(self):
        event = {"source": "aws.guardduty", "detail": {"id": "finding-1"}}
        assert handler.thread_key(event) == "aws.guardduty#finding-1"

    def test_cost_anomaly_uses_anomaly_id(self):
        event = _with_detail(CE_EVENT, anomalyId="anomaly-1")
        assert handler.thread_key(event) == "aws.ce#anomaly-1"

    def test_missing_key_returns_none(self):
        # キー項目が無いイベント（HEALTH_EVENT は eventArn を持たない）は新規投稿
        assert handler.thread_key(HEALTH_EVENT) is None

    def test_unknown_source_returns_none(self):
        event = {"source": "aws.securityhub", "detail": {"findings": [{"Id": "x"}]}}
        assert handler.thread_key(event) is None


class TestThreadRules:
    def test_alarm_starts_new_thread(self):
        assert handler.starts_new_thread(CLOUDWATCH_ALARM_EVENT)

    def test_alarm_ok_does_not_start_new_thread(self):
        event = _with_detail(
            CLOUDWATCH_ALARM_EVENT,
            state={"value": "OK"},
            previousState={"value": "ALARM"},
        )
        assert not handler.starts_new_thread(event)

    def test_health_does_not_start_new_thread(self):
        assert not handler.starts_new_thread(HEALTH_EVENT)


class FakeTable:
    """DynamoDB Table の get_item / put_item だけを模倣する。"""

    def __init__(self, fail=False):
        self.items = {}
        self.fail = fail

    def get_item(self, Key):
        if self.fail:
            raise RuntimeError("dynamodb unavailable")
        item = self.items.get(Key["thread_key"])
        return {"Item": item} if item else {}

    def put_item(self, Item):
        if self.fail:
            raise RuntimeError("dynamodb unavailable")
        self.items[Item["thread_key"]] = Item


class TestHandlerThreading:
    @pytest.fixture
    def env(self, monkeypatch):
        monkeypatch.setenv("THREADS_TABLE", "notifications-threads")
        monkeypatch.setenv("THREAD_TTL_DAYS", "30")
        table = FakeTable()
        monkeypatch.setattr(handler, "_threads_table_cache", table)
        monkeypatch.setattr(handler, "summarize", lambda event: "要約")

        posts = []

        def fake_post(text, thread_ts=None):
            posts.append({"text": text, "thread_ts": thread_ts})
            return f"{len(posts)}.000"

        monkeypatch.setattr(handler, "post_to_slack", fake_post)
        return table, posts

    def test_same_event_arn_goes_to_same_thread(self, env):
        table, posts = env
        first = _with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN, statusCode="open")
        followup = _with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN, statusCode="closed")

        result1 = handler.handler(first, None)
        result2 = handler.handler(followup, None)

        # 第一報は新規投稿 + 要約をそのスレッドへ
        assert posts[0]["thread_ts"] is None
        assert posts[1]["thread_ts"] == result1["ts"]
        # 続報（解消報）は第一報のスレッドへ返信する
        assert posts[2]["thread_ts"] == result1["ts"]
        # 続報の要約も同じスレッドへ
        assert posts[3]["thread_ts"] == result1["ts"]
        assert result2["thread_ts"] == result1["ts"]
        # 対応表は第一報の ts のまま（続報で上書きしない）
        assert table.items[f"aws.health#{HEALTH_ARN}"]["thread_ts"] == result1["ts"]

    def test_ttl_is_saved(self, env):
        table, _ = env
        before = int(handler.time.time())
        handler.handler(_with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN), None)
        expires_at = table.items[f"aws.health#{HEALTH_ARN}"]["expires_at"]
        assert before + 30 * 86400 <= expires_at <= before + 30 * 86400 + 5

    def test_expired_item_is_ignored(self, env):
        table, posts = env
        table.items[f"aws.health#{HEALTH_ARN}"] = {
            "thread_key": f"aws.health#{HEALTH_ARN}",
            "thread_ts": "old.000",
            "expires_at": int(handler.time.time()) - 1,
        }
        handler.handler(_with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN), None)
        assert posts[0]["thread_ts"] is None

    def test_alarm_then_ok_then_new_alarm(self, env):
        _, posts = env
        ok = _with_detail(
            CLOUDWATCH_ALARM_EVENT,
            state={"value": "OK"},
            previousState={"value": "ALARM"},
        )

        alarm1 = handler.handler(CLOUDWATCH_ALARM_EVENT, None)
        resolved = handler.handler(ok, None)
        alarm2 = handler.handler(CLOUDWATCH_ALARM_EVENT, None)

        # OK は ALARM のスレッドへ返信する
        assert resolved["thread_ts"] == alarm1["ts"]
        assert posts[2]["thread_ts"] == alarm1["ts"]
        # 次の ALARM は古いスレッドに繋がらず新しいスレッドになる
        assert posts[4]["thread_ts"] is None
        assert alarm2["thread_ts"] == alarm2["ts"] != alarm1["ts"]

    def test_event_without_key_is_not_saved(self, env):
        table, posts = env
        handler.handler(HEALTH_EVENT, None)
        handler.handler(HEALTH_EVENT, None)
        assert table.items == {}
        assert posts[2]["thread_ts"] is None

    def test_table_failure_falls_back_to_new_post(self, env, monkeypatch):
        _, posts = env
        monkeypatch.setattr(handler, "_threads_table_cache", FakeTable(fail=True))
        result = handler.handler(_with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN), None)
        # 読み書きに失敗しても第一報と要約は投稿される
        assert posts[0]["thread_ts"] is None
        assert posts[1]["thread_ts"] == result["ts"]

    def test_no_table_configured(self, env, monkeypatch):
        _, posts = env
        monkeypatch.delenv("THREADS_TABLE")
        handler.handler(_with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN), None)
        handler.handler(_with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN), None)
        assert posts[2]["thread_ts"] is None


class TestMention:
    def test_with_mention(self, monkeypatch):
        monkeypatch.setenv("SLACK_MENTION_USER_ID", "U0123456789")
        assert handler.with_mention("本文") == "<@U0123456789> 本文"

    def test_without_mention_user(self, monkeypatch):
        monkeypatch.delenv("SLACK_MENTION_USER_ID", raising=False)
        assert handler.with_mention("本文") == "本文"

    def test_empty_mention_user(self, monkeypatch):
        # tfvars 既定の空文字はメンションしない
        monkeypatch.setenv("SLACK_MENTION_USER_ID", "")
        assert handler.with_mention("本文") == "本文"


class TestHandlerMention(TestHandlerThreading):
    """第一報だけにメンションが付き、続報・要約には付かないこと。"""

    @pytest.fixture(autouse=True)
    def mention_env(self, monkeypatch):
        # 親クラスの env（スレッド対応表・投稿の差し替え）に加えてメンションを設定する。
        # 親クラスのスレッド化テストもメンションありの状態で再実行される
        monkeypatch.setenv("SLACK_MENTION_USER_ID", "U0123456789")

    def test_only_first_report_mentions(self, env):
        _, posts = env
        handler.handler(
            _with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN, statusCode="open"), None
        )
        handler.handler(
            _with_detail(HEALTH_EVENT, eventArn=HEALTH_ARN, statusCode="closed"), None
        )

        mention = "<@U0123456789>"
        # 第一報
        assert posts[0]["text"].startswith(mention)
        # 第一報の要約・続報・続報の要約には付けない
        assert all(mention not in p["text"] for p in posts[1:])

    def test_each_alarm_mentions(self, env):
        # ALARM 遷移は毎回新しいスレッドなので毎回メンションし、OK（解消）ではしない
        _, posts = env
        ok = _with_detail(
            CLOUDWATCH_ALARM_EVENT,
            state={"value": "OK"},
            previousState={"value": "ALARM"},
        )
        handler.handler(CLOUDWATCH_ALARM_EVENT, None)
        handler.handler(ok, None)
        handler.handler(CLOUDWATCH_ALARM_EVENT, None)

        mention = "<@U0123456789>"
        assert posts[0]["text"].startswith(mention)
        assert mention not in posts[2]["text"]
        assert posts[4]["text"].startswith(mention)
