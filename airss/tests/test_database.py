"""Unit tests for Database."""

import pytest
from datetime import datetime, timezone, timedelta
from plugins.airss.database import Database
from plugins.airss.models import RSSSubscription, RSSArticle, RSSGroup, Subscriber


@pytest.mark.asyncio
async def test_database_init_and_crud(tmp_path):
    db_file = tmp_path / "test_rss.db"
    db = Database(db_file)
    await db.init_db()

    # 1. Default group exists
    group = await db.get_group(1)
    assert group is not None
    assert group.name == "默认分组"

    # 2. Add Subscription
    sub = RSSSubscription(
        name="TechNews",
        url="https://example.com/feed.xml",
        interval=10,
        source_group_id=1,
    )
    sub_id = await db.add_subscription(sub)
    assert sub_id > 0

    fetched_sub = await db.get_subscription(sub_id)
    assert fetched_sub is not None
    assert fetched_sub.name == "TechNews"
    assert fetched_sub.interval == 10

    # 3. Add Article
    art = RSSArticle(
        subscription_id=sub_id,
        title="AI Breakthrough",
        content="New model announced today.",
        link="https://example.com/art1",
        guid="art1",
        published_at=datetime.now(timezone.utc),
    )
    art_id = await db.add_article(art)
    assert art_id is not None
    assert art_id > 0

    # Duplicate article returns None
    dup_id = await db.add_article(art)
    assert dup_id is None

    # Check unsent articles
    unsent = await db.get_unsent_articles(sub_id)
    assert len(unsent) == 1
    assert unsent[0].title == "AI Breakthrough"

    # 4. Subscriber operations
    subscriber = Subscriber(
        subscription_id=sub_id,
        umo="telegram:123456",
        personal_config={"only_title": True},
    )
    sub_rec_id = await db.add_subscriber(subscriber)
    assert sub_rec_id is not None

    # New subscriber has existing articles marked as sent
    sub_unsent = await db.get_unsent_articles_for_subscriber(sub_id, sub_rec_id)
    assert len(sub_unsent) == 0

    # Add a new article after subscriber joined
    art2 = RSSArticle(
        subscription_id=sub_id,
        title="Second Article",
        content="Details...",
        link="https://example.com/art2",
        guid="art2",
    )
    art2_id = await db.add_article(art2)
    assert art2_id is not None

    sub_unsent2 = await db.get_unsent_articles_for_subscriber(sub_id, sub_rec_id)
    assert len(sub_unsent2) == 1
    assert sub_unsent2[0].id == art2_id

    # Mark sent to subscriber
    await db.mark_articles_sent_to_subscriber(sub_rec_id, [art2_id])
    sub_unsent3 = await db.get_unsent_articles_for_subscriber(sub_id, sub_rec_id)
    assert len(sub_unsent3) == 0

    # 5. Cleanup old articles
    deleted = await db.cleanup_old_articles(retention_days=10)
    assert deleted == 0

    await db.close()


@pytest.mark.asyncio
async def test_cross_subscription_duplicate_lookup(tmp_path):
    db = Database(tmp_path / "dedupe.db")
    await db.init_db()

    sub1 = RSSSubscription(name="mirror-a", url="https://a.example.com/feed.xml")
    sub2 = RSSSubscription(name="mirror-b", url="https://b.example.com/feed.xml")
    sub1.id = await db.add_subscription(sub1)
    sub2.id = await db.add_subscription(sub2)
    assert sub1.id and sub2.id

    first = RSSArticle(
        subscription_id=sub1.id,
        title="同一篇文章：标题",
        content="body",
        link="https://mirror.example.com/post/1?x=1",
        guid="g1",
        published_at=datetime(2026, 11, 9, 15, 0, tzinfo=timezone.utc),
    )
    first_id = await db.add_article(first)
    assert first_id

    # 同链接（scheme、www、末尾斜杠、fragment 不同）命中
    by_link = RSSArticle(
        subscription_id=sub2.id,
        title="完全不同的标题",
        link="http://www.mirror.example.com/post/1/?x=1#frag",
        guid="g2",
        published_at=datetime(2026, 11, 9, 15, 0, tzinfo=timezone.utc),
    )
    assert await db.find_duplicate_article(by_link) == first_id

    # 同归一化标题 + 同发布日期命中（链接不同）
    by_title = RSSArticle(
        subscription_id=sub2.id,
        title="同一篇文章: 标题",
        link="https://other.example.com/post/9",
        guid="g3",
        published_at=datetime(2026, 11, 9, 23, 0, tzinfo=timezone.utc),
    )
    assert await db.find_duplicate_article(by_title) == first_id

    # 同一订阅内不互相判重
    same_sub = RSSArticle(
        subscription_id=sub1.id,
        title="同一篇文章：标题",
        link="https://mirror.example.com/post/2",
        guid="g4",
        published_at=datetime(2026, 11, 9, 15, 0, tzinfo=timezone.utc),
    )
    assert await db.find_duplicate_article(same_sub) is None

    # 标记为重复的文章不进入列表 / 未发 / AI 补跑
    marked = RSSArticle(
        subscription_id=sub2.id,
        title="重复文章",
        link="https://mirror.example.com/post/3",
        guid="g5",
        duplicate_of=first_id,
    )
    assert await db.add_article(marked)
    assert await db.get_recent_articles(sub2.id) == []
    assert await db.get_unsent_articles(sub2.id) == []
    assert await db.get_unchecked_articles(sub2.id) == []

    # 命中已标记的重复时，沿 duplicate_of 归到最早的保留文章
    sub3 = RSSSubscription(name="mirror-c", url="https://c.example.com/feed.xml")
    sub3.id = await db.add_subscription(sub3)
    transitive = RSSArticle(
        subscription_id=sub3.id,
        title="只有链接相同",
        link="https://mirror.example.com/post/3",
        guid="g6",
        published_at=datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc),
    )
    assert await db.find_duplicate_article(transitive) == first_id

    # 可见订阅不跟隐藏订阅判重；隐藏订阅可以和任意订阅判重
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET visible_in_panel = 0 WHERE id = ?", (sub1.id,)
        )
        await conn.commit()
    assert await db.find_duplicate_article(by_link, incoming_visible=True) is None
    assert await db.find_duplicate_article(by_link, incoming_visible=False) == first_id

    await db.close()


@pytest.mark.asyncio
async def test_init_db_backfills_dedupe_keys_for_old_articles(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT NOT NULL UNIQUE,
            interval INTEGER DEFAULT 5,
            source_group_id INTEGER DEFAULT 1,
            cookies TEXT,
            black_keyword TEXT,
            content_to_remove TEXT,
            max_image_number INTEGER DEFAULT 0,
            ai_summary_enabled INTEGER DEFAULT 0,
            enable_proxy INTEGER DEFAULT 0,
            stop INTEGER DEFAULT 0,
            error_count INTEGER DEFAULT 0,
            last_fetch TEXT,
            etag TEXT,
            last_modified TEXT,
            visible_in_panel INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscription_id INTEGER NOT NULL,
            title TEXT,
            content TEXT,
            link TEXT,
            guid TEXT,
            author TEXT,
            published_at TEXT,
            fetched_at TEXT,
            is_sent INTEGER DEFAULT 0,
            image_urls TEXT,
            content_hash TEXT,
            ai_filter_result INTEGER,
            ai_filter_checked_at TEXT
        );
        INSERT INTO subscriptions (id, name, url) VALUES (1, 'old', 'https://old.example.com/feed.xml');
        INSERT INTO articles
            (subscription_id, title, link, guid, published_at, fetched_at)
            VALUES (1, '旧文章：标题', 'https://old.example.com/a/', 'g1',
                    '2026-11-09T15:00:00+00:00', '2026-11-09T16:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()

    db = Database(path)
    await db.init_db()
    async with db._acquire() as conn:
        row = (await (await conn.execute(
            "SELECT link_key, title_key, date_key, duplicate_of FROM articles WHERE id = 1"
        )).fetchone())
    assert row["link_key"] == "old.example.com/a"
    assert row["title_key"] == "旧文章标题"
    assert row["date_key"] == "2026-11-09"
    assert row["duplicate_of"] is None
    await db.close()


@pytest.mark.asyncio
async def test_delete_and_cleanup_promote_orphan_duplicates(tmp_path):
    db = Database(tmp_path / "orphan.db")
    await db.init_db()

    sub1 = RSSSubscription(name="a", url="https://a.example.com/feed.xml")
    sub2 = RSSSubscription(name="b", url="https://b.example.com/feed.xml")
    sub1.id = await db.add_subscription(sub1)
    sub2.id = await db.add_subscription(sub2)

    canonical = RSSArticle(
        subscription_id=sub1.id, title="canonical", link="https://example.com/1",
        guid="c1", fetched_at=datetime.now(timezone.utc) - timedelta(days=3),
    )
    canonical_id = await db.add_article(canonical)
    duplicate = RSSArticle(
        subscription_id=sub2.id, title="duplicate", link="https://example.com/2",
        guid="c2", duplicate_of=canonical_id,
    )
    duplicate_id = await db.add_article(duplicate)

    # 删除保留文章所在的订阅后，重复文章要回到列表
    await db.delete_subscription(sub1.id)
    async with db._acquire() as conn:
        row = await (await conn.execute(
            "SELECT duplicate_of FROM articles WHERE id = ?", (duplicate_id,)
        )).fetchone()
    assert row["duplicate_of"] is None

    # 清理掉保留文章后同样提升
    canonical2 = RSSArticle(
        subscription_id=sub2.id, title="canonical2", link="https://example.com/3",
        guid="c3", fetched_at=datetime.now(timezone.utc) - timedelta(days=3),
    )
    canonical2_id = await db.add_article(canonical2)
    duplicate2 = RSSArticle(
        subscription_id=sub2.id, title="duplicate2", link="https://example.com/4",
        guid="c4", duplicate_of=canonical2_id,
    )
    duplicate2_id = await db.add_article(duplicate2)
    await db.cleanup_old_articles(retention_days=1, keep_min_articles=0)
    async with db._acquire() as conn:
        row = await (await conn.execute(
            "SELECT duplicate_of FROM articles WHERE id = ?", (duplicate2_id,)
        )).fetchone()
    assert row is not None and row["duplicate_of"] is None

    await db.close()
