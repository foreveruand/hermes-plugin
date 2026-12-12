"""Regression tests for cumulative AIRSS AI batch review."""

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from plugins.airss.batch import AIBatchReviewService
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.filter import AIFilterService
from plugins.airss.models import RSSArticle, RSSSubscription, Subscriber


async def _active_batch(tmp_path, size=2, *, name="batch"):
    db = Database(tmp_path / f"{name}.db")
    await db.init_db()
    await db.set_board_config("ai_filter_batch_size", str(size))
    subscription_id = await db.add_subscription(
        RSSSubscription(
            name=name,
            url=f"https://example.com/{name}.xml",
            ai_filter_enabled=True,
            ai_filter_batch_enabled=True,
        )
    )
    return db, subscription_id


def _article(subscription_id, key, title=None, *, fetched_at=None):
    return RSSArticle(
        subscription_id=subscription_id,
        title=title if title is not None else f"Fictitious story {key}",
        guid=key,
        link=f"https://example.com/{key}",
        fetched_at=fetched_at or datetime.now(timezone.utc),
    )


def _current_payload(prompt):
    current = prompt.split("当前文章：", 1)[1].split("\n已有文章：", 1)[0]
    return json.loads(current)


def _review_stack(db, config=None, response=None):
    calls = []

    async def llm(prompt, system_prompt=""):
        payload = _current_payload(prompt)
        calls.append([item["id"] for item in payload])
        if response:
            return response(payload)
        return json.dumps(
            [{"id": item["id"], "duplicate": False} for item in payload]
        )

    filter_service = AIFilterService(
        db, config or AIRSSConfig(), llm_caller=llm
    )
    return AIBatchReviewService(db, filter_service), calls


async def _stored_state(db, article_id):
    async with db._acquire() as conn:
        row = await (
            await conn.execute(
                "SELECT ai_filter_result, ai_filter_checked_at, ai_filter_batch_state "
                "FROM articles WHERE id = ?",
                (article_id,),
            )
        ).fetchone()
    return row


@pytest.mark.asyncio
async def test_accumulates_across_fetches_and_processes_multiple_batches(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=2)
    review, calls = _review_stack(db)

    articles = [_article(sub_id, f"story-{i}") for i in range(1, 5)]
    articles[0].id = await db.add_article(articles[0])
    assert await review.process_subscription(sub_id) == []
    assert calls == []

    articles[1].id = await db.add_article(articles[1])
    articles[2].id = await db.add_article(articles[2])
    first_release = await review.process_subscription(sub_id)
    assert first_release == [articles[0].id, articles[1].id]
    assert calls == [[articles[0].id, articles[1].id]]
    assert (await _stored_state(db, articles[2].id))["ai_filter_batch_state"] == 1

    articles[3].id = await db.add_article(articles[3])
    second_release = await review.process_subscription(sub_id)
    assert second_release == [articles[2].id, articles[3].id]
    assert calls[-1] == [articles[2].id, articles[3].id]
    await db.close()


@pytest.mark.asyncio
async def test_legacy_articles_stay_visible_and_ordinary_filter_skips_pending(tmp_path):
    db = Database(tmp_path / "legacy.db")
    await db.init_db()
    sub_id = await db.add_subscription(
        RSSSubscription(name="legacy", url="https://example.com/legacy.xml")
    )
    legacy = _article(sub_id, "legacy", "Legacy visible story")
    legacy.id = await db.add_article(legacy)
    await db.set_board_config("ai_filter_batch_size", "2")
    sub = await db.get_subscription(sub_id)
    sub.ai_filter_enabled = True
    sub.ai_filter_batch_enabled = True
    await db.update_subscription(sub)

    pending = _article(sub_id, "pending", "Pending hidden story")
    pending.id = await db.add_article(pending)
    deterministic_duplicate = _article(
        sub_id, "deterministic-duplicate", "Duplicate hidden by link"
    )
    deterministic_duplicate.duplicate_of = legacy.id
    deterministic_duplicate.id = await db.add_article(deterministic_duplicate)
    assert (await _stored_state(db, legacy.id))["ai_filter_batch_state"] == 0
    assert (await _stored_state(db, pending.id))["ai_filter_batch_state"] == 1
    assert (
        await _stored_state(db, deterministic_duplicate.id)
    )["ai_filter_batch_state"] == 0
    assert {item.id for item in await db.get_recent_articles(sub_id)} == {legacy.id}
    assert {item.id for item in await db.get_unsent_articles(sub_id)} == {legacy.id}
    candidates = await db.get_subscription_ai_filter_candidates(
        sub_id, exclude_article_ids=[], limit=10
    )
    assert [article_id for article_id, _title in candidates] == [legacy.id]
    unchecked_ids = {item.id for item in await db.get_unchecked_articles(sub_id)}
    assert legacy.id in unchecked_ids
    assert pending.id not in unchecked_ids

    normal_calls = []

    async def normal_llm(prompt, system_prompt=""):
        normal_calls.append(prompt)
        return "[]"

    ordinary = AIFilterService(db, AIRSSConfig(), llm_caller=normal_llm)
    # The model object is deliberately stale (its default state is 0).
    assert await ordinary.filter_duplicate_articles([pending]) == set()
    assert normal_calls == []

    review, _calls = _review_stack(db)
    assert await review.process_subscription(sub_id) == []  # incomplete batch
    await db.close()


@pytest.mark.asyncio
async def test_titleless_pending_does_not_block_a_valid_complete_batch(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=2)
    review, calls = _review_stack(db)
    no_title = _article(sub_id, "no-title", "   ")
    first = _article(sub_id, "valid-1")
    second = _article(sub_id, "valid-2")
    no_title.id = await db.add_article(no_title)
    first.id = await db.add_article(first)
    second.id = await db.add_article(second)

    assert await review.process_subscription(sub_id) == [first.id, second.id]
    assert calls == [[first.id, second.id]]
    assert (await _stored_state(db, no_title.id))["ai_filter_batch_state"] == 1
    assert all(item.id != no_title.id for item in await db.get_recent_articles(sub_id))
    await db.close()


@pytest.mark.asyncio
async def test_exact_title_duplicate_is_reviewed_deterministically(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=2)
    first = _article(sub_id, "exact-1", "Same fictitious title")
    second = _article(sub_id, "exact-2", "  SAME fictitious title  ")
    first.id = await db.add_article(first)
    second.id = await db.add_article(second)
    review, calls = _review_stack(db)

    assert await review.process_subscription(sub_id) == [first.id, second.id]
    assert calls == [[first.id]]
    assert (await _stored_state(db, first.id))["ai_filter_result"] == 0
    assert (await _stored_state(db, second.id))["ai_filter_result"] == 1
    await db.close()


@pytest.mark.asyncio
async def test_strict_incomplete_output_fails_closed_and_backs_off(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=2)

    def incomplete(payload):
        return json.dumps([{"id": payload[0]["id"], "duplicate": False}])

    review, calls = _review_stack(db, response=incomplete)
    items = [_article(sub_id, f"incomplete-{i}") for i in range(2)]
    for item in items:
        item.id = await db.add_article(item)

    assert await review.process_subscription(sub_id) == []
    for item in items:
        row = await _stored_state(db, item.id)
        assert row["ai_filter_batch_state"] == 1
        assert row["ai_filter_result"] is None
        assert row["ai_filter_checked_at"] is not None  # durable retry delay

    assert await review.process_subscription(sub_id) == []
    assert len(calls) == 1
    await db.record_batch_review_failure(
        [item.id for item in items], attempted_at=datetime.now(timezone.utc) - timedelta(minutes=2)
    )
    retry, retries = _review_stack(db)
    assert await retry.process_subscription(sub_id) == [item.id for item in items]
    assert retries == calls
    await db.close()


@pytest.mark.asyncio
async def test_strict_single_article_bypasses_ordinary_no_candidate_shortcut(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=1)
    review, calls = _review_stack(db)
    item = _article(sub_id, "single")
    item.id = await db.add_article(item)

    assert await review.process_subscription(sub_id) == [item.id]
    assert calls == [[item.id]]
    await db.close()


@pytest.mark.asyncio
async def test_disabling_filter_captures_and_drains_partial_batch(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=3)
    items = [_article(sub_id, f"drain-{i}") for i in range(2)]
    for item in items:
        item.id = await db.add_article(item)
    sub = await db.get_subscription(sub_id)
    sub.ai_filter_enabled = False
    sub.ai_filter_batch_enabled = False
    await db.update_subscription(sub)

    persisted = await db.get_subscription(sub_id)
    assert persisted.ai_filter_drain_through_id == items[-1].id
    assert persisted.ai_filter_drain_batch_size == 3
    review, calls = _review_stack(db)
    assert await review.process_subscription(sub_id) == [item.id for item in items]
    assert calls == [[item.id for item in items]]
    persisted = await db.get_subscription(sub_id)
    assert persisted.ai_filter_drain_through_id is None
    assert persisted.ai_filter_drain_batch_size is None
    await db.close()


@pytest.mark.asyncio
async def test_tool_config_entrypoint_validates_and_captures_drain(tmp_path):
    db = Database(tmp_path / "global-config.db")
    await db.init_db()
    sub_id = await db.add_subscription(
        RSSSubscription(name="tool-config", url="https://example.com/tool-config.xml")
    )
    await db.update_subscription_global_config(sub_id, "ai_filter_enabled", True)
    with pytest.raises(ValueError, match="positive global ai_filter_batch_size"):
        await db.update_subscription_global_config(
            sub_id, "ai_filter_batch_enabled", True
        )

    await db.set_board_config("ai_filter_batch_size", "2")
    await db.update_subscription_global_config(
        sub_id, "ai_filter_batch_enabled", True
    )
    first = _article(sub_id, "tool-pending-1")
    second = _article(sub_id, "tool-pending-2")
    first.id = await db.add_article(first)
    second.id = await db.add_article(second)

    # Changing either half of active mode captures the same persisted drain.
    await db.update_subscription_global_config(
        sub_id, "ai_filter_enabled", False
    )
    persisted = await db.get_subscription(sub_id)
    assert persisted.ai_filter_drain_through_id == second.id
    assert persisted.ai_filter_drain_batch_size == 2

    await db.set_board_config("ai_filter_batch_size", "0")
    with pytest.raises(ValueError, match="positive global ai_filter_batch_size"):
        await db.update_subscription_global_config(
            sub_id, "ai_filter_enabled", True
        )
    # Failed activation rolls back, and the existing drain is not lost.
    persisted = await db.get_subscription(sub_id)
    assert persisted.ai_filter_enabled is False
    assert persisted.ai_filter_drain_through_id == second.id
    await db.close()


@pytest.mark.asyncio
async def test_reenable_preserves_drain_cutoff_and_uses_captured_then_current_size(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=2)
    old = [_article(sub_id, f"old-{i}") for i in range(2)]
    for item in old:
        item.id = await db.add_article(item)
    sub = await db.get_subscription(sub_id)
    sub.ai_filter_enabled = False
    await db.update_subscription(sub)
    captured_cutoff = (await db.get_subscription(sub_id)).ai_filter_drain_through_id

    # Re-enabling cannot clear or extend the existing drain.
    sub = await db.get_subscription(sub_id)
    sub.ai_filter_enabled = True
    sub.ai_filter_batch_enabled = True
    await db.update_subscription(sub)
    await db.set_board_config("ai_filter_batch_size", "1")
    new_item = _article(sub_id, "new-after-reenable")
    new_item.id = await db.add_article(new_item)

    review, calls = _review_stack(db)
    assert await review.process_subscription(sub_id) == [old[0].id, old[1].id, new_item.id]
    assert calls == [[old[0].id, old[1].id], [new_item.id]]
    assert captured_cutoff == old[-1].id
    await db.close()


@pytest.mark.asyncio
async def test_drain_state_survives_database_restart(tmp_path):
    path = tmp_path / "restart.db"
    db = Database(path)
    await db.init_db()
    await db.set_board_config("ai_filter_batch_size", "2")
    sub_id = await db.add_subscription(
        RSSSubscription(
            name="restart",
            url="https://example.com/restart.xml",
            ai_filter_enabled=True,
            ai_filter_batch_enabled=True,
        )
    )
    item = _article(sub_id, "restart-item")
    item.id = await db.add_article(item)
    sub = await db.get_subscription(sub_id)
    sub.ai_filter_enabled = False
    await db.update_subscription(sub)
    await db.close()

    reopened = Database(path)
    await reopened.init_db()
    review, _calls = _review_stack(reopened)
    assert await review.process_subscription(sub_id) == [item.id]
    assert (await reopened.get_subscription(sub_id)).ai_filter_drain_through_id is None
    await reopened.close()


@pytest.mark.asyncio
async def test_overlapping_drains_keep_their_own_limits_and_do_not_take_the_live_tail(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=2)
    try:
        for invalid in ("0", None, "-1"):
            with pytest.raises(ValueError, match="positive global"):
                await db.set_board_config("ai_filter_batch_size", invalid)
            assert await db.get_board_config("ai_filter_batch_size") == "2"

        for i in range(3):
            await db.add_article(_article(sub_id, f"early-{i}"))
        await db.update_subscription_global_config(sub_id, "ai_filter_batch_enabled", False)
        await db.set_board_config("ai_filter_batch_size", "4")
        await db.update_subscription_global_config(sub_id, "ai_filter_batch_enabled", True)
        for i in range(3):
            await db.add_article(_article(sub_id, f"late-{i}"))
        await db.update_subscription_global_config(sub_id, "ai_filter_enabled", False)
        await db.update_subscription_global_config(sub_id, "ai_filter_enabled", True)
        tail = await db.add_article(_article(sub_id, "tail"))
        review, calls = _review_stack(db)
        assert await review.process_subscription(sub_id) == [1, 2, 3, 4, 5, 6]
        assert calls == [[1, 2], [3], [4, 5, 6]]
        assert (await _stored_state(db, tail))["ai_filter_batch_state"] == 1
        assert await db.previous_drains(sub_id) == []
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mixed_cache_does_not_refresh_release_time_or_expose_rejected_digest_items(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=2)
    try:
        first = _article(sub_id, "first")
        first.id = await db.add_article(first)
        await db.add_article(_article(sub_id, "second"))
        review, _ = _review_stack(db, response=lambda items: json.dumps([
            {"id": item["id"], "duplicate": item["id"] == first.id} for item in items
        ]))
        await review.process_subscription(sub_id)
        before = (await _stored_state(db, first.id))["ai_filter_checked_at"]
        await db.update_subscription_global_config(sub_id, "ai_filter_batch_enabled", False)
        ordinary = _article(sub_id, "ordinary")
        ordinary.id = await db.add_article(ordinary)
        await review.filter_service.filter_duplicate_articles([first, ordinary])
        assert (await _stored_state(db, first.id))["ai_filter_checked_at"] == before
        assert {a.id for a in await db.get_recent_articles(sub_id, for_digest=True)} == {2, 3}
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_pending_and_recently_released_items_follow_release_retention(tmp_path):
    db, sub_id = await _active_batch(tmp_path, size=1)
    subscriber_id = await db.add_subscriber(
        Subscriber(subscription_id=sub_id, umo="telegram:example-user")
    )
    old_time = datetime.now(timezone.utc) - timedelta(days=40)
    pending = _article(sub_id, "old-pending", fetched_at=old_time)
    pending.id = await db.add_article(pending)
    assert await db.cleanup_old_articles(retention_days=30, keep_min_articles=0) == 0
    assert len(
        await db.get_unsent_articles_for_subscriber(
            sub_id, subscriber_id, recent_days=1
        )
    ) == 0

    review, _calls = _review_stack(db)
    assert await review.process_subscription(sub_id) == [pending.id]
    recent_unsent = await db.get_unsent_articles_for_subscriber(
        sub_id, subscriber_id, recent_days=1
    )
    assert [item.id for item in recent_unsent] == [pending.id]
    assert await db.cleanup_old_articles(retention_days=30, keep_min_articles=0) == 0

    async with db._acquire() as conn:
        old_checked = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
        await conn.execute(
            "UPDATE articles SET ai_filter_checked_at = ? WHERE id = ?",
            (old_checked, pending.id),
        )
        await conn.commit()
    assert await db.cleanup_old_articles(retention_days=30, keep_min_articles=0) == 1
    await db.close()


@pytest.mark.asyncio
async def test_parallel_ordinary_filter_calls_share_process_lock_and_cache(tmp_path):
    db = Database(tmp_path / "filter-lock.db")
    await db.init_db()
    sub_id = await db.add_subscription(
        RSSSubscription(name="lock", url="https://example.com/lock.xml")
    )
    await db.add_article(_article(sub_id, "reference", "Reference title"))
    target = _article(sub_id, "target", "Target title")
    target.id = await db.add_article(target)
    second_db = Database(db.db_path)
    await second_db.init_db()
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def blocking_llm(prompt, system_prompt=""):
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return json.dumps([{"id": target.id, "duplicate": False}])

    first = AIFilterService(db, AIRSSConfig(), llm_caller=blocking_llm)
    second = AIFilterService(second_db, AIRSSConfig(), llm_caller=blocking_llm)
    task_one = asyncio.create_task(
        first.filter_duplicate_articles([target], subscription_prompt="review")
    )
    await entered.wait()
    task_two = asyncio.create_task(
        second.filter_duplicate_articles([target], subscription_prompt="review")
    )
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.gather(task_one, task_two)
    assert calls == 1
    await db.close()
    await second_db.close()


@pytest.mark.asyncio
async def test_fetch_state_update_does_not_overwrite_user_stop_or_filter_config(tmp_path):
    db = Database(tmp_path / "fetch-state.db")
    await db.init_db()
    sub_id = await db.add_subscription(
        RSSSubscription(name="fetch-state", url="https://example.com/state.xml")
    )
    stale = await db.get_subscription(sub_id)
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET stop = 1, ai_filter_enabled = 1, "
            "ai_filter_batch_enabled = 1 WHERE id = ?",
            (sub_id,),
        )
        await conn.commit()
    stale.stop = False
    stale.error_count = 2
    stale.last_fetch = datetime.now(timezone.utc)
    await db.update_subscription_fetch_state(stale)

    current = await db.get_subscription(sub_id)
    assert current.stop is True
    assert current.ai_filter_enabled is True
    assert current.ai_filter_batch_enabled is True
    assert current.error_count == 2

    # Only an explicit threshold decision may set stop; false never resumes it.
    current.stop = False
    await db.update_subscription_fetch_state(current, pause_for_errors=True)
    assert (await db.get_subscription(sub_id)).stop is True
    await db.close()


@pytest.mark.asyncio
async def test_batch_schema_migration_is_safe_across_database_processes(tmp_path):
    path = tmp_path / "concurrent-migration.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE subscriptions (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            url TEXT NOT NULL UNIQUE
        );
        CREATE TABLE articles (
            id INTEGER PRIMARY KEY,
            subscription_id INTEGER NOT NULL,
            title TEXT,
            link TEXT,
            published_at TEXT,
            fetched_at TEXT
        );
        INSERT INTO subscriptions (id, name, url)
            VALUES (1, 'migration-fixture', 'https://example.com/migration.xml');
        INSERT INTO articles
            (id, subscription_id, title, link, fetched_at)
            VALUES (1, 1, 'Fictitious legacy title', 'https://example.com/legacy',
                    '2026-12-01T00:00:00+00:00');
        """
    )
    conn.close()

    first = Database(path)
    second = Database(path)
    await asyncio.gather(first.init_db(), second.init_db())
    async with first._acquire() as migrated:
        sub_columns = {
            row[1]
            for row in await (await migrated.execute("PRAGMA table_info(subscriptions)")).fetchall()
        }
        article_columns = {
            row[1]
            for row in await (await migrated.execute("PRAGMA table_info(articles)")).fetchall()
        }
        row = await (
            await migrated.execute(
                "SELECT ai_filter_batch_enabled, ai_filter_drain_through_id, "
                "ai_filter_drain_batch_size FROM subscriptions WHERE id = 1"
            )
        ).fetchone()
    assert {
        "ai_filter_batch_enabled",
        "ai_filter_drain_through_id",
        "ai_filter_drain_batch_size",
    } <= sub_columns
    assert "ai_filter_batch_state" in article_columns
    assert tuple(row) == (0, None, None)
    assert not (await first.get_subscription(1)).ai_filter_batch_enabled
    assert [a.id for a in await second.get_recent_articles(1)] == [1]
    await first.close()
    await second.close()
