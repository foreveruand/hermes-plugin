"""Unit tests for RSSScheduler."""

import json

import pytest
from datetime import datetime
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.delivery import MessageDelivery
from plugins.airss.digest import DigestService
from plugins.airss.fetcher import FetchResult, RSSFetcher
from plugins.airss.models import RSSArticle, RSSGroup, RSSSubscription, Subscriber
from plugins.airss.scheduler import RSSScheduler, is_schedule_due, match_cron_field


def test_cron_matching():
    assert match_cron_field("*", 15, 0, 59) is True
    assert match_cron_field("*/5", 15, 0, 59) is True
    assert match_cron_field("*/5", 14, 0, 59) is False
    assert match_cron_field("10-20", 15, 0, 59) is True
    assert match_cron_field("10-20", 25, 0, 59) is False
    assert match_cron_field("1,5,15", 15, 0, 59) is True

    dt = datetime(2026, 10, 5, 9, 30)
    assert is_schedule_due("09:30", dt) is True
    assert is_schedule_due("09:31", dt) is False
    assert is_schedule_due("30 9 * * *", dt) is True
    assert is_schedule_due("31 9 * * *", dt) is False


@pytest.mark.asyncio
async def test_scheduler_fetch_and_delivery(tmp_path):
    db = Database(tmp_path / "test_sched.db")
    await db.init_db()

    config = AIRSSConfig()

    class MockFetcher(RSSFetcher):
        async def fetch_feed(self, url, **kwargs):
            return FetchResult(
                success=True,
                articles=[
                    RSSArticle(
                        title="Important News",
                        link="https://example.com/news1",
                        guid="g1",
                        content="Some news body",
                    )
                ],
            )

    fetcher = MockFetcher()
    delivered_messages = []

    async def mock_sender(umo, text):
        delivered_messages.append((umo, text))
        return True

    delivery = MessageDelivery(platform_sender=mock_sender)
    scheduler = RSSScheduler(None, db, fetcher, config, delivery=delivery)

    # Add a subscription
    sub = RSSSubscription(
        name="DailyFeed",
        url="https://example.com/rss.xml",
        interval=5,
        source_group_id=1,
    )
    sub_id = await db.add_subscription(sub)
    sub.id = sub_id

    # Add a subscriber
    subscriber = Subscriber(
        subscription_id=sub_id,
        umo="mock_platform:user_1",
        personal_config={"only_title": True},
    )
    await db.add_subscriber(subscriber)

    # Trigger fetch
    new_count = await scheduler.fetch_subscription(sub)
    assert new_count == 1
    assert len(delivered_messages) == 1
    umo, text = delivered_messages[0]
    assert umo == "mock_platform:user_1"
    assert "Important News" in text

    # Fetching again without new articles returns 0 and does not re-deliver
    new_count_2 = await scheduler.fetch_subscription(sub)
    assert new_count_2 == 0
    assert len(delivered_messages) == 1

    await db.close()


def test_gateway_process_detection(tmp_path, monkeypatch):
    import os

    from plugins.airss import _is_gateway_process
    from plugins.airss.process_lock import ProcessLock

    assert _is_gateway_process(tmp_path) is False

    lock = tmp_path / "gateway.lock"
    lock.write_text("not json", encoding="utf-8")
    assert _is_gateway_process(tmp_path) is False

    lock.write_text(json.dumps({"pid": os.getpid(), "kind": "hermes-gateway"}), encoding="utf-8")
    assert _is_gateway_process(tmp_path) is False
    guard = ProcessLock(lock, offset=1024 * 1024 if os.name == "nt" else 0)
    assert guard.try_acquire()
    assert _is_gateway_process(tmp_path) is True

    lock.write_text(json.dumps({"pid": os.getppid(), "kind": "hermes-gateway"}), encoding="utf-8")
    monkeypatch.delenv("HERMES_PLUGIN_HOST_PROCESS", raising=False)
    assert _is_gateway_process(tmp_path) is False
    monkeypatch.setenv("HERMES_PLUGIN_HOST_PROCESS", "1")
    assert _is_gateway_process(tmp_path) is True

    lock.write_text(json.dumps({"pid": 2147483647, "kind": "hermes-gateway"}), encoding="utf-8")
    assert _is_gateway_process(tmp_path) is False

    lock.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    assert _is_gateway_process(tmp_path) is False
    guard.release()


@pytest.mark.asyncio
async def test_manual_fetch_request_runs_once(tmp_path):
    """面板写的「更新全部」请求只被 scheduler 取走一次并写回结果。"""
    db = Database(tmp_path / "test_manual.db")
    await db.init_db()
    config = AIRSSConfig()

    class MockFetcher(RSSFetcher):
        async def fetch_feed(self, url, **kwargs):
            return FetchResult(
                success=True,
                articles=[
                    RSSArticle(
                        title="Manual Fetch",
                        link="https://example.com/manual",
                        guid="manual-1",
                        content="body",
                    )
                ],
            )

    scheduler = RSSScheduler(None, db, MockFetcher(), config)
    sub = RSSSubscription(
        name="ManualFeed",
        url="https://example.com/manual.xml",
        interval=5,
        source_group_id=1,
    )
    sub_id = await db.add_subscription(sub)
    sub.id = sub_id

    await db.set_board_config(
        "manual_fetch_request",
        json.dumps({"requested_at": "2026-11-30T00:00:00+00:00"}),
    )
    ref = scheduler.jobs.board_fetch(legacy_only=True)
    await scheduler._handle_jobs()

    assert json.loads(await db.get_board_config("manual_fetch_status")) == ref
    status = scheduler.jobs.get(ref["job_id"])
    assert status["state"] == "done"
    assert ref["requested_at"] == "2026-11-30T00:00:00+00:00"
    assert len(status["result"]["subscriptions"]) == 1
    assert status["result"]["total_new_articles"] == 1
    assert status["result"]["failed"] == 0
    assert await db.get_board_config("manual_fetch_request") is None

    assert scheduler.jobs.board_fetch(legacy_only=True) is None
    await scheduler._handle_jobs()
    assert scheduler.jobs.get(ref["job_id"]) == status

    await db.close()


@pytest.mark.asyncio
async def test_cross_subscription_duplicate_marked_not_delivered_or_filtered(tmp_path):
    db = Database(tmp_path / "dedupe_sched.db")
    await db.init_db()
    config = AIRSSConfig()

    class MockFetcher(RSSFetcher):
        async def fetch_feed(self, url, **kwargs):
            return FetchResult(
                success=True,
                articles=[
                    RSSArticle(
                        title="Same Topic",
                        link="https://example.com/same-post",
                        guid="same-guid",
                        content="Same body",
                    )
                ],
            )

    delivered = []

    async def mock_sender(umo, text):
        delivered.append((umo, text))
        return True

    class FakeFilter:
        def __init__(self):
            self.calls = []

        async def filter_duplicate_articles(self, articles, **kwargs):
            self.calls.append([a.title for a in articles])
            return set()

    fake_filter = FakeFilter()
    scheduler = RSSScheduler(
        None,
        db,
        MockFetcher(),
        config,
        delivery=MessageDelivery(platform_sender=mock_sender),
        filter_service=fake_filter,
    )

    sub1 = RSSSubscription(name="src-a", url="https://a.example.com/rss.xml", interval=5)
    sub2 = RSSSubscription(name="src-b", url="https://b.example.com/rss.xml", interval=5)
    sub1.id = await db.add_subscription(sub1)
    sub2.id = await db.add_subscription(sub2)
    sub2.ai_filter_enabled = True
    await db.update_subscription(sub2)

    sub1_subscriber = Subscriber(subscription_id=sub1.id, umo="mock:user1", personal_config={})
    await db.add_subscriber(sub1_subscriber)
    subscriber = Subscriber(subscription_id=sub2.id, umo="mock:user2", personal_config={})
    subscriber_id = await db.add_subscriber(subscriber)

    assert await scheduler.fetch_subscription(sub1) == 1
    # 第二次抓取命中跨订阅重复：不算新文章、不推送、不进 AI。
    assert await scheduler.fetch_subscription(sub2) == 0
    assert len(delivered) == 1
    assert fake_filter.calls == []

    async with db._acquire() as conn:
        rows = await (await conn.execute(
            "SELECT id, duplicate_of FROM articles ORDER BY id"
        )).fetchall()
    assert len(rows) == 2
    assert rows[0]["duplicate_of"] is None
    assert rows[1]["duplicate_of"] == rows[0]["id"]

    unsent = await db.get_unsent_articles_for_subscriber(sub2.id, subscriber_id)
    assert unsent == []

    await db.close()


@pytest.mark.asyncio
async def test_group_digest_skips_duplicate_articles(tmp_path):
    db = Database(tmp_path / "dedupe_digest.db")
    await db.init_db()
    config = AIRSSConfig()

    class MockFetcher(RSSFetcher):
        async def fetch_feed(self, url, **kwargs):
            return FetchResult(
                success=True,
                articles=[
                    RSSArticle(
                        title="Digest Topic",
                        link="https://example.com/digest-post",
                        guid="digest-guid",
                        content="body",
                    )
                ],
            )

    scheduler = RSSScheduler(None, db, MockFetcher(), config, delivery=MessageDelivery(
        platform_sender=lambda umo, text: None
    ))

    group = RSSGroup(name="digest", schedules=["08:00"])
    group_id = await db.add_group(group)
    sub1 = RSSSubscription(name="a", url="https://a.example.com/rss.xml", interval=5,
                           source_group_id=group_id, ai_summary_enabled=True)
    sub2 = RSSSubscription(name="b", url="https://b.example.com/rss.xml", interval=5,
                           source_group_id=group_id, ai_summary_enabled=True)
    sub1.id = await db.add_subscription(sub1)
    sub2.id = await db.add_subscription(sub2)
    for sub in (sub1, sub2):
        await db.add_subscriber(Subscriber(subscription_id=sub.id, umo="mock:digest", personal_config={}))

    await scheduler.fetch_subscription(sub1)
    await scheduler.fetch_subscription(sub2)

    targets = await scheduler._collect_digest_targets([sub1, sub2], 0)
    assert len(targets) == 1
    target = next(iter(targets.values()))
    assert len(target["articles"]) == 1
    assert target["articles"][0].title == "Digest Topic"

    await db.close()
