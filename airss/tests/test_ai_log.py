"""Tests for the AI request log (storage, truncation, cleanup, model routing)."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from plugins.airss.ailog import MAX_FIELD_CHARS, TRUNCATION_MARK, truncate_field
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.models import RSSArticle, RSSSubscription
from plugins.airss.reading import ReadingService


def test_truncate_field_marks_cut():
    text, cut = truncate_field("x" * (MAX_FIELD_CHARS + 10))
    assert cut is True
    assert text.endswith(TRUNCATION_MARK.strip())
    assert len(text) <= MAX_FIELD_CHARS
    same, cut2 = truncate_field("short")
    assert same == "short" and cut2 is False


async def _seed(tmp_path, name="log.db"):
    db = Database(tmp_path / name)
    await db.init_db()
    sub_id = await db.add_subscription(
        RSSSubscription(name="A", url="https://example.com/a.xml", source_group_id=1)
    )
    await db.add_article(
        RSSArticle(subscription_id=sub_id, title="Reference", guid="r",
                   link="https://example.com/r")
    )
    art = RSSArticle(subscription_id=sub_id, title="New story", guid="n",
                     link="https://example.com/n")
    art.id = await db.add_article(art)
    return db, sub_id, art


@pytest.mark.asyncio
async def test_log_cleanup_by_days_and_count(tmp_path):
    db = Database(tmp_path / "clean.db")
    await db.init_db()
    now = datetime.now(timezone.utc)
    for i in range(4):
        await db.add_ai_request_log(
            kind="filter", created_at=(now - timedelta(days=10)).isoformat(),
            model="old", prompt=f"old-{i}",
        )
    for i in range(4):
        await db.add_ai_request_log(
            kind="summary", created_at=(now - timedelta(minutes=i)).isoformat(),
            model="new", prompt=f"new-{i}",
        )

    deleted = await db.cleanup_ai_request_logs(7, 3)
    assert deleted >= 5  # 4 条过期 + 至少 1 条超出条数上限
    items, total = await db.list_ai_request_logs()
    assert total == 3
    assert all(item["model"] == "new" for item in items)
    await db.close()


@pytest.mark.asyncio
async def test_digest_writes_summary_log(tmp_path):
    from plugins.airss.digest import DigestService

    db = Database(tmp_path / "digest.db")
    await db.init_db()

    async def caller(prompt, system_prompt="", max_tokens=0):
        return "# 今日要闻\n\n## 小节\n- 示例要点，包含**关键数字**。"

    service = DigestService(db, AIRSSConfig(), llm_caller=caller)
    articles = [
        RSSArticle(
            subscription_id=1,
            title="示例文章",
            content="示例正文内容",
            link="https://example.com/a",
            guid="d1",
        )
    ]
    await service.generate_digest(articles, group_id=1)

    items, total = await db.list_ai_request_logs(kind="summary")
    assert total == 1
    row = items[0]
    assert row["status"] == "ok"
    assert row["group_id"] == 1
    detail = await db.get_ai_request_log(row["id"])
    assert "示例文章" in detail["prompt"]
    assert "今日要闻" in detail["output"]
    assert detail["system_prompt"]
    await db.close()


@pytest.mark.asyncio
async def test_scoring_logs_reading_task_and_focus_logs_summary_task(tmp_path):
    db, sub_id, art = await _seed(tmp_path, "routing.db")
    await db.update_subscription_global_config(sub_id, "ai_filter_enabled", True)

    class Facade:
        def __init__(self):
            self.kw = []

        async def acomplete(self, **kwargs):
            self.kw.append(kwargs)
            prompt = kwargs["messages"][-1]["content"]
            if kwargs["task"] == "airss_reading":
                marker = "文章（id 必须原样返回）：\n"
                articles = json.loads(prompt.split(marker, 1)[1].split("\n\n只返回 JSON：", 1)[0])
                return json.dumps({"scores": [
                    {"id": item["id"], "content": 90, "reason": "ok"}
                    for item in articles
                ]})
            return json.dumps({"events": []})

    facade = Facade()
    service = ReadingService(
        db,
        AIRSSConfig(reading_config={"batch_size": 1, "min_batch": 1}),
        llm_facade=facade,
        aux_task="airss_reading",
        summary_aux_task="airss_summary",
    )
    await service.enable()
    await service.enqueue()
    assert await service.score_batch(1, await service.settings(1), owner="log-worker") == 1
    assert facade.kw[0]["task"] == "airss_reading"
    items, total = await db.list_ai_request_logs(kind="reading_score")
    assert total == 1
    assert items[0]["article_count"] == 1

    # Focus aggregation uses the summary auxiliary slot.
    await service.refresh_focus(1, await service.settings(1))
    assert facade.kw[1]["task"] == "airss_summary"
    items, total = await db.list_ai_request_logs(kind="reading_focus")
    assert total == 1
    detail = await db.get_ai_request_log(items[0]["id"])
    assert detail["group_id"] == 1
    await db.close()
