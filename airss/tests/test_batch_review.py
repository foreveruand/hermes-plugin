"""Migration regressions for the removed cumulative AI batch review."""

from datetime import datetime, timezone

import pytest

from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.models import RSSArticle, RSSGroup, RSSSubscription
from plugins.airss.reading import ReadingService


@pytest.mark.asyncio
async def test_legacy_pending_batch_and_drains_are_released_idempotently(tmp_path):
    path = tmp_path / "legacy_batch.db"
    first = Database(path)
    await first.init_db()
    sub_id = await first.add_subscription(
        RSSSubscription(
            name="Legacy",
            url="https://example.com/legacy.xml",
            ai_filter_enabled=True,
        )
    )
    pending = await first.add_article(
        RSSArticle(subscription_id=sub_id, title="pending", guid="pending", link="https://example.com/pending")
    )
    filtered = await first.add_article(
        RSSArticle(subscription_id=sub_id, title="filtered", guid="filtered", link="https://example.com/filtered")
    )
    async with first._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET ai_filter_batch_enabled = 1, "
            "ai_filter_prompt = 'legacy prompt', ai_filter_ref_count = 9, "
            "ai_filter_drain_through_id = ?, ai_filter_drain_batch_size = 4 WHERE id = ?",
            (pending, sub_id),
        )
        await conn.execute(
            "UPDATE articles SET ai_filter_batch_state = 1 WHERE id = ?", (pending,)
        )
        await conn.execute(
            "UPDATE articles SET ai_filter_batch_state = 2, ai_filter_result = 1 "
            "WHERE id = ?", (filtered,)
        )
        await conn.execute(
            "INSERT INTO reading_scores (article_id, group_id, content_score, "
            "interest_score, total_score, level, reason, preference_version, "
            "batch_id, scored_at, version) "
            "VALUES (?, 1, 77, NULL, 77, 'A', 'kept', 2, 'fixture', ?, 1)",
            (pending, datetime.now(timezone.utc).isoformat()),
        )
        # Force the one-shot migration to run again in the next instance.
        await conn.execute(
            "DELETE FROM board_config WHERE key = 'airss_schema_version'"
        )
        await conn.commit()
    await first.close()

    for attempt in range(2):
        db = Database(path)
        await db.init_db()
        if attempt == 0:
            async with db._acquire() as conn:
                await conn.execute(
                    "UPDATE subscriptions SET exclude_from_focus = 1 WHERE id = ?",
                    (sub_id,),
                )
                await conn.commit()
        async with db._acquire() as conn:
            sub = await (await conn.execute(
                "SELECT ai_filter_batch_enabled, ai_filter_drain_through_id, "
                "ai_filter_drain_batch_size FROM subscriptions WHERE id = ?",
                (sub_id,),
            )).fetchone()
            states = {
                row[0]: row[1]
                for row in await (await conn.execute(
                    "SELECT id, ai_filter_batch_state FROM articles"
                )).fetchall()
            }
            table = await (await conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='ai_filter_previous_drains'"
            )).fetchone()
            trigger = await (await conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' "
                "AND name IN ('airss_capture_drain', 'airss_clear_previous_drains')"
            )).fetchone()
            # Deprecated columns stay for history, but the filter result survives.
            result = await (await conn.execute(
                "SELECT ai_filter_result FROM articles WHERE id = ?", (filtered,)
            )).fetchone()
            score = await (await conn.execute(
                "SELECT total_score, preference_version, reason FROM reading_scores "
                "WHERE article_id = ?", (pending,)
            )).fetchone()
        assert tuple(sub) == (0, None, None)
        assert states[pending] == 0
        assert states[filtered] == 2
        assert result[0] == 1
        assert tuple(score) == (77, 2, "kept")
        excluded = await (await conn.execute(
            "SELECT exclude_from_focus FROM subscriptions WHERE id = ?", (sub_id,)
        )).fetchone()
        assert excluded[0] == 1
        assert table is None
        assert trigger is None
        await db.close()


@pytest.mark.asyncio
async def test_image_group_change_no_longer_clears_reading_queue_or_feedback(tmp_path):
    path = tmp_path / "legacy_image.db"
    db = Database(path)
    await db.init_db()
    group_id = await db.add_group(RSSGroup(name="图片"))
    sub_id = await db.add_subscription(
        RSSSubscription(name="Image", url="https://example.com/image.xml", source_group_id=group_id)
    )
    article_id = await db.add_article(
        RSSArticle(subscription_id=sub_id, title="image", guid="image", link="https://example.com/image")
    )
    async with db._acquire() as conn:
        await conn.execute(
            "INSERT INTO reading_queue(article_id, subscription_id, group_id, eligible_at) "
            "VALUES (?, ?, ?, ?)",
            (article_id, sub_id, group_id, datetime.now(timezone.utc).isoformat()),
        )
        await conn.execute(
            "INSERT INTO board_state (article_id, feedback) VALUES (?, 1)", (article_id,)
        )
        await conn.commit()
    await db.set_board_config(f"group_in_all:{group_id}", "0")
    async with db._acquire() as conn:
        queue = await (await conn.execute("SELECT * FROM reading_queue")).fetchall()
        feedback = await (await conn.execute(
            "SELECT feedback FROM board_state WHERE article_id = ?", (article_id,)
        )).fetchone()
    assert len(queue) == 1
    assert feedback[0] == 1
    await db.close()


@pytest.mark.asyncio
async def test_scoring_and_focus_no_longer_depend_on_ai_filter_or_image_groups(tmp_path):
    db = Database(tmp_path / "reading_modes.db")
    await db.init_db()
    group_id = await db.add_group(RSSGroup(name="图片"))
    await db.set_board_config(f"group_in_all:{group_id}", "0")
    sub_id = await db.add_subscription(
        RSSSubscription(
            name="Image/Filter source",
            url="https://example.com/mixed.xml",
            source_group_id=group_id,
            ai_filter_enabled=True,
        )
    )
    article_id = await db.add_article(
        RSSArticle(
            subscription_id=sub_id,
            title="candidate",
            guid="candidate",
            link="https://example.com/candidate",
            fetched_at=datetime.now(timezone.utc),
        )
    )
    service = ReadingService(db, AIRSSConfig(reading_config={"batch_size": 1, "min_batch": 1}))
    await service.enable()
    assert await service.enqueue() == 1
    # Image group + AI-filter source still gets scored.
    async with db._acquire() as conn:
        queued = await conn.execute_fetchall("SELECT article_id FROM reading_queue")
    assert article_id in {row[0] for row in queued}
    await db.close()


@pytest.mark.asyncio
async def test_existing_reading_events_table_gains_summary_source_column(tmp_path):
    import sqlite3

    path = tmp_path / "old_reading_events.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE reading_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            summary TEXT DEFAULT '',
            score INTEGER DEFAULT 0,
            summary_version INTEGER NOT NULL DEFAULT 0,
            sources TEXT DEFAULT '',
            first_seen_at TEXT,
            last_report_at TEXT,
            summary_at TEXT,
            created_at TEXT NOT NULL
        );
        INSERT INTO reading_events (group_id, title, summary, created_at)
        VALUES (1, 'old event', 'old summary', '2026-01-01T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()

    db = Database(path)
    await db.init_db()
    try:
        async with db._acquire() as conn:
            info = await conn.execute_fetchall("PRAGMA table_info('reading_events')")
            row = await conn.execute_fetchall(
                "SELECT title, summary, summary_report_ids FROM reading_events WHERE id = 1"
            )
        assert "summary_report_ids" in {column[1] for column in info}
        assert tuple(row[0]) == ("old event", "old summary", "[]")
    finally:
        await db.close()
