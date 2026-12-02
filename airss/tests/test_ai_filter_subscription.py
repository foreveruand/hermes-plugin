"""Tests for the subscription-level AI filter and subscription-scoped references."""

import pytest

from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.filter import AIFilterService
from plugins.airss.models import (
    GLOBAL_CONFIGURABLE_FIELDS,
    RSSArticle,
    RSSSubscription,
    Subscriber,
)
from plugins.airss.scheduler import RSSScheduler


async def _add_sub(db, name, url, group_id):
    return await db.add_subscription(
        RSSSubscription(name=name, url=url, source_group_id=group_id)
    )


@pytest.mark.asyncio
async def test_subscription_candidates_do_not_cross_sources(tmp_path):
    db = Database(tmp_path / "scope.db")
    await db.init_db()
    sub_a = await _add_sub(db, "A", "https://example.com/a.xml", 1)
    sub_b = await _add_sub(db, "B", "https://example.com/b.xml", 1)

    await db.add_article(
        RSSArticle(subscription_id=sub_b, title="Other source story", guid="b1",
                   link="https://example.com/b1")
    )
    mine = await db.add_article(
        RSSArticle(subscription_id=sub_a, title="Same source story", guid="a1",
                   link="https://example.com/a1")
    )
    assert mine

    candidates = await db.get_subscription_ai_filter_candidates(
        sub_a, exclude_article_ids=[], limit=50
    )
    assert [title for _id, title in candidates] == ["Same source story"]

    candidates_b = await db.get_subscription_ai_filter_candidates(
        sub_b, exclude_article_ids=[], limit=50
    )
    assert [title for _id, title in candidates_b] == ["Other source story"]
    await db.close()


@pytest.mark.asyncio
async def test_filter_reports_duplicate_from_same_subscription(tmp_path):
    db = Database(tmp_path / "dup.db")
    await db.init_db()
    sub = await _add_sub(db, "A", "https://example.com/a.xml", 1)

    existing_id = await db.add_article(
        RSSArticle(subscription_id=sub, title="Breaking: same event", guid="e1",
                   link="https://example.com/e1")
    )
    target = RSSArticle(id=999, subscription_id=sub, title="Breaking again",
                        guid="t1", link="https://example.com/t1")
    real_id = await db.add_article(target)
    target.id = real_id

    async def mock_llm(prompt: str, system_prompt: str = "") -> str:
        return '[{"id": %d, "duplicate": true}]' % real_id

    service = AIFilterService(db, AIRSSConfig(), llm_caller=mock_llm)
    duplicates = await service.filter_duplicate_articles(
        [target], group_id=1, subscription_id=sub,
        subscription_prompt="只看科技新闻", ref_count=5,
    )
    assert duplicates == {real_id}
    # 参考文章来自同订阅源
    assert existing_id != real_id
    await db.close()


@pytest.mark.asyncio
async def test_filter_reference_set_is_subscription_scoped(tmp_path):
    """同分组但不同订阅源的文章不能进入参考集。"""
    db = Database(tmp_path / "scoped.db")
    await db.init_db()
    sub_a = await _add_sub(db, "A", "https://example.com/a.xml", 1)
    sub_b = await _add_sub(db, "B", "https://example.com/b.xml", 1)

    await db.add_article(
        RSSArticle(subscription_id=sub_b, title="Cross source headline", guid="b1",
                   link="https://example.com/b1")
    )
    await db.add_article(
        RSSArticle(subscription_id=sub_a, title="Same source reference", guid="a1",
                   link="https://example.com/a1")
    )
    target = RSSArticle(
        subscription_id=sub_a, title="New story", guid="a2",
        link="https://example.com/a2",
    )
    target.id = await db.add_article(target)

    prompts = []

    async def mock_llm(prompt: str, system_prompt: str = "") -> str:
        prompts.append(prompt)
        return '[{"id": %d, "duplicate": false}]' % target.id

    service = AIFilterService(db, AIRSSConfig(), llm_caller=mock_llm)
    duplicates = await service.filter_duplicate_articles(
        [target], group_id=1, subscription_id=sub_a
    )

    assert duplicates == set()
    assert len(prompts) == 1
    references = prompts[0].split("已有文章：", 1)[1]
    assert "Same source reference" in references
    assert "Cross source headline" not in references
    await db.close()


@pytest.mark.asyncio
async def test_scheduler_gates_on_subscription_switch(tmp_path):
    db = Database(tmp_path / "gate.db")
    await db.init_db()
    sub_id = await _add_sub(db, "A", "https://example.com/a.xml", 1)
    sub = await db.get_subscription(sub_id)
    assert sub is not None
    sub.ai_filter_enabled = True
    sub.ai_filter_ref_count = 3
    await db.update_subscription(sub)

    reloaded = await db.get_subscription(sub_id)
    assert reloaded is not None
    assert reloaded.ai_filter_enabled is True
    assert reloaded.ai_filter_ref_count == 3

    # 未开启过滤的订阅不进入 AI 过滤分支
    sub.ai_filter_enabled = False
    await db.update_subscription(sub)

    class _FakeFilter:
        def __init__(self):
            self.calls = 0

        async def filter_duplicate_articles(self, *args, **kwargs):
            self.calls += 1
            return set()

    fake = _FakeFilter()
    scheduler = RSSScheduler(None, db, None, AIRSSConfig(), filter_service=fake)
    art = RSSArticle(id=1, subscription_id=sub_id, title="t", guid="g",
                     link="https://example.com/g")
    subscriber = Subscriber(id=1, subscription_id=sub_id, umo="telegram:1")
    kept, skipped = await scheduler.filter_articles_for_subscriber([art], subscriber, sub)
    assert kept == [art]
    assert skipped == []
    assert fake.calls == 0

    sub.ai_filter_enabled = True
    await scheduler.filter_articles_for_subscriber([art], subscriber, sub)
    assert fake.calls == 1
    await db.close()


def test_ai_filter_fields_are_globally_configurable():
    assert "ai_filter_enabled" in GLOBAL_CONFIGURABLE_FIELDS
    assert "ai_filter_prompt" in GLOBAL_CONFIGURABLE_FIELDS
    assert "ai_filter_ref_count" in GLOBAL_CONFIGURABLE_FIELDS


@pytest.mark.asyncio
async def test_batch_chunks_share_one_reference_set(tmp_path):
    """批量设置：每批一次请求；同批/跨批文章互不作为参考，避免互相屏蔽。"""
    import json

    db = Database(tmp_path / "batch.db")
    await db.init_db()
    sub_id = await _add_sub(db, "A", "https://example.com/a.xml", 1)
    await db.add_article(
        RSSArticle(subscription_id=sub_id, title="Reference article", guid="r",
                   link="https://example.com/r")
    )

    a = RSSArticle(subscription_id=sub_id, title="Story A", guid="a", link="https://example.com/a")
    b = RSSArticle(subscription_id=sub_id, title="Story B", guid="b", link="https://example.com/b")
    a.id = await db.add_article(a)
    b.id = await db.add_article(b)

    await db.set_board_config("ai_filter_batch_size", "1")

    calls = []

    class Facade:
        async def acomplete(self, **kwargs):
            calls.append(kwargs["messages"][-1]["content"])
            # 从提示词里解析当前文章 id，逐篇返回不重复
            payload = kwargs["messages"][-1]["content"]
            current = json.loads(payload.split("当前文章：", 1)[1].split("\n已有文章：", 1)[0])
            return json.dumps([{"id": item["id"], "duplicate": False} for item in current])

    service = AIFilterService(db, AIRSSConfig(), llm_facade=Facade())
    duplicates = await service.filter_duplicate_articles([a, b], group_id=1, subscription_id=sub_id)

    assert duplicates == set()
    assert len(calls) == 2
    for prompt in calls:
        # 两篇文章互为同批，任何一次请求都不能把对方当参考
        refs = prompt.split("已有文章：", 1)[1]
        assert "Story A" not in refs
        assert "Story B" not in refs
        assert "Reference article" in refs
    await db.close()


@pytest.mark.asyncio
async def test_fetch_filters_even_without_subscribers(tmp_path):
    """订阅源级过滤在抓取后执行，不再依赖推送接收端。"""
    from plugins.airss.fetcher import FetchResult

    db = Database(tmp_path / "fetch.db")
    await db.init_db()
    sub_id = await _add_sub(db, "A", "https://example.com/a.xml", 1)
    sub = await db.get_subscription(sub_id)
    sub.ai_filter_enabled = True
    await db.update_subscription(sub)

    for i in range(3):
        await db.add_article(
            RSSArticle(subscription_id=sub_id, title=f"old-{i}", guid=f"o{i}",
                       link=f"https://example.com/o{i}")
        )

    class Fetcher:
        async def fetch_feed(self, **kwargs):
            return FetchResult(
                success=True,
                articles=[RSSArticle(title="new", guid="n", link="https://example.com/n")],
            )

    class FakeFilter:
        def __init__(self):
            self.calls = []

        async def filter_duplicate_articles(self, articles, **kwargs):
            self.calls.append(([a.title for a in articles], kwargs))
            return set()

    fake = FakeFilter()
    scheduler = RSSScheduler(None, db, Fetcher(), AIRSSConfig(), filter_service=fake)
    await scheduler.fetch_subscription(sub)

    assert len(fake.calls) == 1
    titles, kwargs = fake.calls[0]
    assert "new" in titles
    assert "old-0" in titles  # 积压文章会补跑
    assert kwargs["subscription_id"] == sub_id
    await db.close()


@pytest.mark.asyncio
async def test_fetch_backfill_is_bounded(tmp_path):
    from plugins.airss.fetcher import FetchResult

    db = Database(tmp_path / "bounded.db")
    await db.init_db()
    sub_id = await _add_sub(db, "A", "https://example.com/a.xml", 1)
    sub = await db.get_subscription(sub_id)
    sub.ai_filter_enabled = True
    await db.update_subscription(sub)
    for i in range(5):
        await db.add_article(
            RSSArticle(subscription_id=sub_id, title=f"old-{i}", guid=f"o{i}",
                       link=f"https://example.com/o{i}")
        )

    class Fetcher:
        async def fetch_feed(self, **kwargs):
            return FetchResult(success=True, articles=[])

    class FakeFilter:
        def __init__(self):
            self.calls = []

        async def filter_duplicate_articles(self, articles, **kwargs):
            self.calls.append([a.title for a in articles])
            return set()

    config = AIRSSConfig()
    config.ai_config["ai_filter_backfill_limit"] = 2
    fake = FakeFilter()
    scheduler = RSSScheduler(None, db, Fetcher(), config, filter_service=fake)
    await scheduler.fetch_subscription(sub)
    assert len(fake.calls) == 1
    assert len(fake.calls[0]) == 2
    await db.close()


@pytest.mark.asyncio
async def test_filter_route_comes_from_hermes_aux_task(tmp_path, monkeypatch):
    """模型/路由不再读插件设置，改为 Hermes auxiliary.airss_filter。"""
    from plugins.airss import filter as filter_mod

    db = Database(tmp_path / "route.db")
    await db.init_db()
    service = AIFilterService(db, AIRSSConfig())

    monkeypatch.setattr(
        filter_mod,
        "_aux_task_route",
        lambda task: {
            "provider": "typesafe-jev",
            "model": "jev-latest",
            "base_url": "https://api.typesafe.ai/v1",
        },
    )
    settings = await service._effective_settings()
    assert settings["model_type"] == "jev"
    assert settings["model"] == "jev-latest"
    assert settings["base_url"] == "https://api.typesafe.ai/v1"

    monkeypatch.setattr(
        filter_mod,
        "_aux_task_route",
        lambda task: {"provider": "auto", "model": "", "base_url": ""},
    )
    settings = await service._effective_settings()
    assert settings["model_type"] == "generative"
    assert settings["model"] == ""
    await db.close()
