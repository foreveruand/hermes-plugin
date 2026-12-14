"""Subscription-level AI switches now drive local score filtering only."""

from datetime import datetime, timezone

import pytest

from plugins.airss.database import Database
from plugins.airss.models import RSSArticle, RSSSubscription


async def _seed(tmp_path, *, ai_filter_enabled=True):
    db = Database(tmp_path / "score_filter.db")
    await db.init_db()
    sub_id = await db.add_subscription(
        RSSSubscription(
            name="Example",
            url="https://example.com/feed.xml",
            ai_filter_enabled=ai_filter_enabled,
        )
    )
    ids = {}
    for title, score in (("unscored", None), ("low", 30), ("equal", 40), ("high", 80)):
        article_id = await db.add_article(
            RSSArticle(
                subscription_id=sub_id,
                title=title,
                link=f"https://example.com/{title}",
                fetched_at=datetime.now(timezone.utc),
            )
        )
        ids[title] = article_id
        if score is not None:
            async with db._acquire() as conn:
                await conn.execute(
                    "INSERT INTO reading_scores (article_id, group_id, content_score, "
                    "interest_score, total_score, level, reason, preference_version, "
                    "batch_id, scored_at, version) "
                    "VALUES (?, 1, ?, NULL, ?, 'A', 'reason', 0, 'fixture', ?, 1)",
                    (article_id, score, score, datetime.now(timezone.utc).isoformat()),
                )
                await conn.commit()
    return db, sub_id, ids


@pytest.mark.asyncio
async def test_ai_filter_switch_and_threshold_apply_to_existing_scores_immediately(tmp_path):
    db, sub_id, ids = await _seed(tmp_path)
    try:
        async def titles():
            return {article.title for article in await db.get_recent_articles(limit=20)}

        # Default threshold 0 shows every scored article.
        assert await titles() == {"unscored", "low", "equal", "high"}

        await db.set_board_config("reading_filter_min_score", "40")
        assert await titles() == {"unscored", "equal", "high"}

        await db.set_board_config("reading_filter_min_score", "30")
        assert await titles() == {"unscored", "low", "equal", "high"}

        await db.set_board_config("reading_filter_min_score", "41")
        assert await titles() == {"unscored", "high"}

        # A group override of 0 is explicit: it must not inherit global 41.
        await db.update_reading_group_strategy(1, {"filter_min_score": 0})
        assert await titles() == {"unscored", "low", "equal", "high"}

        # The switch remains independent from scoring and delivery.
        sub = await db.get_subscription(sub_id)
        sub.ai_filter_enabled = False
        await db.update_subscription(sub)
        await db.update_reading_group_strategy(1, {"filter_min_score": 60})
        assert await titles() == {"unscored", "low", "equal", "high"}
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_historical_ai_filter_results_are_kept_but_not_regenerated(tmp_path):
    db, sub_id, ids = await _seed(tmp_path)
    try:
        async with db._acquire() as conn:
            await conn.execute(
                "UPDATE articles SET ai_filter_result = 1 WHERE id = ?", (ids["low"],)
            )
            await conn.commit()
        titles = {article.title for article in await db.get_recent_articles(limit=20)}
        assert "low" not in titles
        # Feedback/delivery history is not rewritten by the filter switch.
        async with db._acquire() as conn:
            row = await conn.execute(
                "SELECT ai_filter_result FROM articles WHERE id = ?", (ids["low"],)
            )
            assert (await row.fetchone())[0] == 1
            columns = {
                row[1] for row in await (await conn.execute("PRAGMA table_info(articles)")).fetchall()
            }
        assert "ai_filter_result" in columns
        assert "ai_filter_batch_state" in columns
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_exclude_from_focus_defaults_to_false_for_new_and_existing_sources(tmp_path):
    db = Database(tmp_path / "exclude.sqlite")
    await db.init_db()
    try:
        first = await db.add_subscription(
            RSSSubscription(name="First", url="https://example.com/1.xml")
        )
        second = RSSSubscription(name="Second", url="https://example.com/2.xml")
        second.exclude_from_focus = True
        second_id = await db.add_subscription(second)
        assert (await db.get_subscription(first)).exclude_from_focus is False
        assert (await db.get_subscription(second_id)).exclude_from_focus is True
        await db.update_subscription_global_config(second_id, "exclude_from_focus", False)
        assert (await db.get_subscription(second_id)).exclude_from_focus is False
    finally:
        await db.close()
