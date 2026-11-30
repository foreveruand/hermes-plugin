"""Tests for article cleanup: fetched-at basis and per-subscription keep floor."""

from datetime import datetime, timedelta, timezone

import pytest

from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.models import RSSArticle, RSSSubscription


async def _sub(db, name, url, group_id=1):
    return await db.add_subscription(
        RSSSubscription(name=name, url=url, source_group_id=group_id)
    )


async def _art(db, sub_id, title, fetched_at, published_at=None, guid=None):
    return await db.add_article(
        RSSArticle(
            subscription_id=sub_id,
            title=title,
            guid=guid or title,
            link=f"https://example.com/{guid or title}",
            fetched_at=fetched_at,
            published_at=published_at,
        )
    )


@pytest.mark.asyncio
async def test_old_published_but_recently_fetched_is_kept(tmp_path):
    """去年发布的视频今天才抓到：按抓取时间算，不清理。"""
    db = Database(tmp_path / "c1.db")
    await db.init_db()
    sub = await _sub(db, "YouTube", "https://example.com/yt.xml")
    now = datetime.now(timezone.utc)
    art_id = await _art(
        db, sub, "old video", now, published_at=now - timedelta(days=400)
    )
    deleted = await db.cleanup_old_articles(30, 0)
    assert deleted == 0
    assert await db.get_recent_articles(subscription_id=sub, limit=10)
    await db.close()


@pytest.mark.asyncio
async def test_cleanup_requires_time_and_count(tmp_path):
    db = Database(tmp_path / "c2.db")
    await db.init_db()
    sub = await _sub(db, "A", "https://example.com/a.xml")
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=40)
    ids = []
    for i in range(3):
        ids.append(await _art(db, sub, f"old-{i}", old - timedelta(hours=i)))
    ids.append(await _art(db, sub, "new-1", now - timedelta(hours=1)))
    ids.append(await _art(db, sub, "new-2", now))

    # 给一篇将被删除的文章补一条面板状态，验证附属行一起清理
    import sqlite3

    conn = sqlite3.connect(db.db_path)
    conn.execute(
        "INSERT INTO board_state (article_id, read_at, feedback, starred) "
        "VALUES (?, '2026-01-01T00:00:00+00:00', 0, 0)",
        (ids[2],),
    )
    conn.commit()
    conn.close()

    # 保留最近 3 篇：只删超过 3 篇且超时的 2 篇（最老的两篇）
    deleted = await db.cleanup_old_articles(30, 3)
    assert deleted == 2
    remaining = await db.get_recent_articles(subscription_id=sub, limit=10)
    assert sorted(a.title for a in remaining) == ["new-1", "new-2", "old-0"]

    conn = sqlite3.connect(db.db_path)
    orphan = conn.execute(
        "SELECT COUNT(*) FROM board_state WHERE article_id = ?", (ids[2],)
    ).fetchone()[0]
    conn.close()
    assert orphan == 0
    await db.close()


@pytest.mark.asyncio
async def test_keep_floor_zero_deletes_by_time_only(tmp_path):
    db = Database(tmp_path / "c3.db")
    await db.init_db()
    sub = await _sub(db, "A", "https://example.com/a.xml")
    now = datetime.now(timezone.utc)
    for i in range(3):
        await _art(db, sub, f"old-{i}", now - timedelta(days=40 + i))
    await _art(db, sub, "fresh", now)

    deleted = await db.cleanup_old_articles(30, 0)
    assert deleted == 3
    remaining = await db.get_recent_articles(subscription_id=sub, limit=10)
    assert [a.title for a in remaining] == ["fresh"]
    await db.close()
