"""Tests for the AI request log (storage, truncation, cleanup, filter writes)."""

from datetime import datetime, timedelta, timezone

import pytest

from plugins.airss.ailog import MAX_FIELD_CHARS, TRUNCATION_MARK, truncate_field
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.filter import AIFilterService
from plugins.airss.models import RSSArticle, RSSSubscription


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
async def test_filter_writes_one_log_per_batch(tmp_path):
    import json

    db, sub_id, art = await _seed(tmp_path)
    await db.set_board_config("ai_filter_batch_size", "1")

    class Facade:
        async def acomplete(self, **kwargs):
            payload = kwargs["messages"][-1]["content"]
            current = json.loads(payload.split("当前文章：", 1)[1].split("\n已有文章：", 1)[0])
            return json.dumps([{"id": x["id"], "duplicate": True} for x in current])

    service = AIFilterService(db, AIRSSConfig(), llm_facade=Facade())
    duplicates = await service.filter_duplicate_articles(
        [art], group_id=1, subscription_id=sub_id
    )
    assert duplicates == {art.id}

    items, total = await db.list_ai_request_logs()
    assert total == 1
    row = items[0]
    assert row["kind"] == "filter"
    assert row["status"] == "ok"
    assert row["article_count"] == 1
    assert row["duplicate_count"] == 1
    assert row["subscription_id"] == sub_id

    detail = await db.get_ai_request_log(row["id"])
    assert detail is not None
    assert "当前文章：" in detail["prompt"]
    assert "duplicate" in detail["output"]
    await db.close()


@pytest.mark.asyncio
async def test_logging_can_be_disabled(tmp_path):
    import json

    db, sub_id, art = await _seed(tmp_path, "off.db")
    await db.set_board_config("ai_log_enabled", "0")

    async def caller(prompt, system_prompt=""):
        return json.dumps([{"id": art.id, "duplicate": False}])

    service = AIFilterService(db, AIRSSConfig(), llm_caller=caller)
    await service.filter_duplicate_articles([art], group_id=1, subscription_id=sub_id)

    _, total = await db.list_ai_request_logs()
    assert total == 0
    await db.close()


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
async def test_services_route_through_hermes_aux_tasks(tmp_path):
    """思考等级等策略交给 Hermes auxiliary.<task>，插件只传 task 名。"""
    import json
    from plugins.airss.digest import DigestService

    db, sub_id, art = await _seed(tmp_path, "aux.db")

    class FilterFacade:
        def __init__(self):
            self.kw = None

        async def acomplete(self, **kwargs):
            self.kw = kwargs
            return json.dumps([{"id": art.id, "duplicate": False}])

    ff = FilterFacade()
    filter_svc = AIFilterService(
        db, AIRSSConfig(), llm_facade=ff, aux_task="airss_filter"
    )
    await filter_svc.filter_duplicate_articles([art], group_id=1, subscription_id=sub_id)
    assert ff.kw["task"] == "airss_filter"

    class SummaryFacade:
        def __init__(self):
            self.kw = None

        async def acomplete(self, **kwargs):
            self.kw = kwargs
            return "# 标题\n\n## 小节\n- 示例要点。"

    sf = SummaryFacade()
    digest_svc = DigestService(
        db, AIRSSConfig(), llm_facade=sf, aux_task="airss_summary"
    )
    await digest_svc.generate_digest(
        [RSSArticle(subscription_id=sub_id, title="示例", content="正文",
                    link="https://example.com/x", guid="x")],
        group_id=1,
    )
    assert sf.kw["task"] == "airss_summary"
    await db.close()
