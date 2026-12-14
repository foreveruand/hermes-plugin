"""Tests for explicitly maintained AIRSS reading preferences and feedback queries."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.fetcher import RSSFetcher
from plugins.airss.models import RSSArticle, RSSGroup, RSSSubscription
from plugins.airss.scheduler import RSSScheduler
from plugins.airss.tools import AirssToolHandlers, RSS_ARTICLES_SCHEMA, RSS_GROUP_SCHEMA, register_all_tools


def _handlers(db):
    fetcher = RSSFetcher()
    scheduler = RSSScheduler(None, db, fetcher, AIRSSConfig())
    return AirssToolHandlers(db, scheduler, fetcher)


@pytest.mark.asyncio
async def test_registered_reading_tools_return_json(tmp_path):
    class Context:
        def register_tool(self, name, handler, **kwargs):
            setattr(self, name, handler)

    db = Database(tmp_path / "registered.db")
    await db.init_db()
    try:
        ctx = Context()
        fetcher = RSSFetcher()
        register_all_tools(ctx, db, RSSScheduler(None, db, fetcher, AIRSSConfig()), fetcher)
        result = await ctx.rss_group({"action": "update", "group_id": 1, "preference": "教程"})
        assert json.loads(result)["reading"]["preference_version"] == 1
        result = await ctx.rss_articles({"feedback": "liked", "group_id": 1})
        assert json.loads(result)["articles"] == []
        result = await ctx.rss_articles({"feedback": "liked"})
        assert json.loads(result)["success"] is False
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_group_preference_update_is_atomic_versioned_and_preserves_other_settings(tmp_path):
    db_path = tmp_path / "reading_tools.db"
    db = Database(db_path)
    db_other = Database(db_path)
    await db.init_db()
    await db_other.init_db()
    handlers = _handlers(db)
    other_handlers = _handlers(db_other)

    group_id = await db.add_group(RSSGroup(name="Example group"))
    other_group_id = await db.add_group(RSSGroup(name="Other group"))
    key = f"reading_group:{group_id}"
    await db.set_board_config(
        key,
        json.dumps(
            {
                "preference": "old preference",
                "preference_version": 4,
                "batch_size": 40,
                "focus_min_score": 91,
                "other_dashboard_setting": "keep me",
            }
        ),
    )

    # Concurrent retries of the same preference must bump the version only once.
    preference_result, retry_result = await asyncio.gather(
        handlers.handle_rss_group(
            action="update", group_id=group_id, preference="  practical tutorials  "
        ),
        other_handlers.handle_rss_group(
            action="update", group_id=group_id, preference="practical tutorials"
        ),
    )
    assert preference_result["success"] is True
    assert retry_result["success"] is True

    stored = json.loads(await db.get_board_config(key))
    assert stored["preference"] == "practical tutorials"
    assert stored["preference_version"] == 5
    assert stored["batch_size"] == 40
    assert stored["focus_min_score"] == 91
    assert stored["other_dashboard_setting"] == "keep me"

    read_result = await handlers.handle_rss_group(action="get", group_id=group_id)
    assert read_result["success"] is True
    assert read_result["group"]["reading"]["preference"] == "practical tutorials"
    assert read_result["group"]["reading"]["preference_version"] == 5
    # Preference state is group-scoped and only explicit preference edits bump its version.
    other_result = await handlers.handle_rss_group(action="get", group_id=other_group_id)
    assert other_result["group"]["reading"]["preference"] == ""
    assert other_result["group"]["reading"]["preference_version"] == 0
    assert "preference" not in json.loads(
        (await db.get_board_config(f"reading_group:{other_group_id}")) or "{}"
    )

    cleared = await handlers.handle_rss_group(action="update", group_id=group_id, preference="")
    assert cleared["reading"]["preference"] == ""
    assert cleared["reading"]["preference_version"] == 6
    assert "preference" in RSS_GROUP_SCHEMA["parameters"]["properties"]

    await db.close()
    await db_other.close()


@pytest.mark.asyncio
async def test_feedback_queries_are_group_scoped_paginated_and_exclude_image_groups(tmp_path):
    db = Database(tmp_path / "feedback_tools.db")
    await db.init_db()
    handlers = _handlers(db)
    group_a = await db.add_group(RSSGroup(name="Group A"))
    group_b = await db.add_group(RSSGroup(name="Group B"))
    sub_a = await db.add_subscription(
        RSSSubscription(
            name="Source A", url="https://example.com/a.xml", source_group_id=group_a
        )
    )
    sub_b = await db.add_subscription(
        RSSSubscription(
            name="Source B", url="https://example.com/b.xml", source_group_id=group_b
        )
    )

    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    article_ids = []
    for index, title in enumerate(("Older liked", "Newer liked", "Disliked")):
        article_ids.append(
            await db.add_article(
                RSSArticle(
                    subscription_id=sub_a,
                    title=title,
                    guid=f"group-a-{index}",
                    link=f"https://example.com/a/{index}",
                    published_at=base.replace(day=index + 1),
                    fetched_at=base.replace(day=index + 1),
                )
            )
        )
    other_article_id = await db.add_article(
        RSSArticle(
            subscription_id=sub_b,
            title="Other group liked",
            guid="group-b-1",
            link="https://example.com/b/1",
            published_at=base,
            fetched_at=base,
        )
    )
    async with db._acquire() as conn:
        await conn.executemany(
            "INSERT INTO board_state (article_id, feedback) VALUES (?, ?)",
            [
                (article_ids[0], 1),
                (article_ids[1], 1),
                (article_ids[2], -1),
                (other_article_id, 1),
            ],
        )
        await conn.commit()

    page_one = await handlers.handle_rss_articles(
        group_id=group_a, feedback="liked", limit=1, offset=0
    )
    assert page_one["success"] is True
    assert page_one["group_id"] == group_a
    assert page_one["total"] == 2
    assert page_one["count"] == 1
    assert page_one["articles"][0]["title"] == "Newer liked"
    assert page_one["articles"][0]["feedback"] == "liked"
    assert page_one["next_offset"] == 1

    page_two = await handlers.handle_rss_articles(
        {"group_id": group_a, "feedback": "liked", "limit": 1, "offset": 1}
    )
    assert page_two["success"] is True
    assert page_two["articles"][0]["title"] == "Older liked"
    assert page_two["next_offset"] is None

    disliked = await handlers.handle_rss_articles(
        group_id=group_a, feedback="disliked"
    )
    assert disliked["count"] == 1
    assert disliked["articles"][0]["title"] == "Disliked"

    other_group = await handlers.handle_rss_articles(
        group_id=group_b, feedback="liked"
    )
    assert other_group["count"] == 1
    assert other_group["articles"][0]["title"] == "Other group liked"

    incomplete = await handlers.handle_rss_articles(group_id=group_a)
    assert incomplete["success"] is False
    assert "both required" in incomplete["error"]
    assert RSS_ARTICLES_SCHEMA["parameters"]["properties"]["feedback"]["enum"] == [
        "liked",
        "disliked",
    ]

    # 图片分组只决定阅读入口：反馈与个人兴趣偏好同样可查询和维护。
    await db.set_board_config(f"group_in_all:{group_a}", "0")
    image_feedback = await handlers.handle_rss_articles(
        group_id=group_a, feedback="liked"
    )
    assert image_feedback["success"] is True
    assert image_feedback["total"] == 2

    image_preference = await handlers.handle_rss_group(
        action="update", group_id=group_a, preference="images are supported"
    )
    assert image_preference["success"] is True
    assert image_preference["reading"]["preference"] == "images are supported"

    await db.close()


@pytest.mark.asyncio
async def test_feedback_pages_filter_unreviewed_feeds_and_keep_count_and_rows_in_one_snapshot(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "feedback_snapshot.db"
    db = Database(db_path)
    other_db = Database(db_path)
    await db.init_db()
    await other_db.init_db()
    handlers = _handlers(db)
    try:
        sub_id = await db.add_subscription(
            RSSSubscription(
                name="Filtered source",
                url="https://example.com/filtered.xml",
                ai_filter_enabled=True,
            )
        )
        article_ids = []
        for index in range(3):
            article_ids.append(
                await db.add_article(
                    RSSArticle(
                        subscription_id=sub_id,
                        title=f"Filtered article {index}",
                        guid=f"filtered-{index}",
                        link=f"https://example.com/filtered/{index}",
                    )
                )
            )
        async with db._acquire() as conn:
            await conn.execute(
                "UPDATE articles SET ai_filter_result = 0 WHERE id = ?",
                (article_ids[1],),
            )
            await conn.execute(
                "UPDATE articles SET ai_filter_result = 1 WHERE id = ?",
                (article_ids[2],),
            )
            await conn.executemany(
                "INSERT INTO board_state (article_id, feedback) VALUES (?, 1)",
                [(article_id,) for article_id in article_ids],
            )
            await conn.commit()

        # 显式反馈属于用户数据，不受历史 AI 过滤或评分过滤影响。
        filtered_page = await handlers.handle_rss_articles(
            group_id=1, feedback="liked"
        )
        assert filtered_page["total"] == 3
        assert {item["id"] for item in filtered_page["articles"]} == set(article_ids)

        another_passed = await db.add_article(
            RSSArticle(
                subscription_id=sub_id,
                title="Another passed article",
                guid="filtered-passed-extra",
                link="https://example.com/filtered/passed-extra",
            )
        )
        async with db._acquire() as conn:
            await conn.execute(
                "UPDATE articles SET ai_filter_result = 0 WHERE id = ?",
                (another_passed,),
            )
            await conn.execute(
                "INSERT INTO board_state (article_id, feedback) VALUES (?, 1)",
                (another_passed,),
            )
            await conn.commit()

        # Simulate another process removing feedback between the count and page
        # SELECTs. The page must still match the count from its read transaction.
        conn = await db._get_conn()
        execute_fetchall = conn.execute_fetchall
        injected = False

        async def update_after_count(sql, *args, **kwargs):
            nonlocal injected
            rows = await execute_fetchall(sql, *args, **kwargs)
            if not injected and sql.lstrip().upper().startswith("SELECT COUNT(*)"):
                injected = True
                async with other_db._acquire() as writer:
                    await writer.execute(
                        "UPDATE board_state SET feedback = 0 WHERE article_id = ?",
                        (article_ids[1],),
                    )
                    await writer.commit()
            return rows

        monkeypatch.setattr(conn, "execute_fetchall", update_after_count)
        snapshot = await handlers.handle_rss_articles(
            group_id=1, feedback="liked", limit=10
        )
        assert injected is True
        assert snapshot["total"] == 4
        assert snapshot["count"] == 4
        assert {item["id"] for item in snapshot["articles"]} == {
            *article_ids,
            another_passed,
        }
    finally:
        await db.close()
        await other_db.close()


@pytest.mark.asyncio
async def test_schema_triggers_recompute_event_first_seen_after_links_are_invalidated(tmp_path):
    db = Database(tmp_path / "reading_event_invalidation.db")
    await db.init_db()
    moved_group = await db.add_group(RSSGroup(name="Moved group"))
    subscriptions = []
    article_ids = []
    times = [datetime(2026, 2, day, tzinfo=timezone.utc) for day in range(1, 5)]
    for index, fetched_at in enumerate(times):
        sub_id = await db.add_subscription(
            RSSSubscription(
                name=f"Source {index}",
                url=f"https://example.com/source-{index}.xml",
            )
        )
        subscriptions.append(sub_id)
        article_ids.append(
            await db.add_article(
                RSSArticle(
                    subscription_id=sub_id,
                    title=f"Report {index}",
                    guid=f"event-report-{index}",
                    link=f"https://example.com/report/{index}",
                    fetched_at=fetched_at,
                    published_at=fetched_at,
                )
            )
        )

    async with db._acquire() as conn:
        await conn.executemany(
            "INSERT INTO board_state (article_id, feedback) VALUES (?, 1)",
            [(article_id,) for article_id in article_ids],
        )
        await conn.executemany(
            "INSERT INTO reading_scores (article_id, group_id, content_score, "
            "interest_score, total_score, level, reason, preference_version, "
            "batch_id, scored_at, version) "
            "VALUES (?, 1, 80, NULL, 80, 'A', '', 0, 'fixture', ?, 1)",
            [(article_id, fetched_at.isoformat()) for article_id, fetched_at in zip(article_ids, times)],
        )
        cursor = await conn.execute(
            "INSERT INTO reading_events (group_id, title, summary, score, "
            "summary_version, sources, first_seen_at, last_report_at, created_at) "
            "VALUES (1, 'Example event', 'Summary', 80, 1, '[]', ?, ?, ?)",
            (times[0].isoformat(), times[-1].isoformat(), times[-1].isoformat()),
        )
        event_id = cursor.lastrowid
        await conn.executemany(
            "INSERT INTO reading_event_reports (event_id, article_id, group_id, added_at) "
            "VALUES (?, ?, 1, ?)",
            [
                (event_id, article_id, fetched_at.isoformat())
                for article_id, fetched_at in zip(article_ids, times)
            ],
        )
        await conn.commit()

    async with db._acquire() as conn:
        # Dashboard updates subscriptions directly, so exercise the shared trigger.
        await conn.execute(
            "UPDATE subscriptions SET source_group_id = ? WHERE id = ?",
            (moved_group, subscriptions[0]),
        )
        await conn.commit()
        row = await conn.execute(
            "SELECT first_seen_at, last_report_at FROM reading_events WHERE id = ?",
            (event_id,),
        )
        assert tuple(await row.fetchone()) == (times[1].isoformat(), times[3].isoformat())
        feedback = await conn.execute(
            "SELECT feedback FROM board_state WHERE article_id = ?", (article_ids[0],)
        )
        assert (await feedback.fetchone())[0] == 0

        # A later duplicate invalidation must also shift the event boundary.
        await conn.execute(
            "UPDATE articles SET duplicate_of = ? WHERE id = ?",
            (article_ids[3], article_ids[1]),
        )
        await conn.commit()
        row = await conn.execute(
            "SELECT first_seen_at, last_report_at FROM reading_events WHERE id = ?",
            (event_id,),
        )
        assert tuple(await row.fetchone()) == (times[2].isoformat(), times[3].isoformat())

        # Hiding another source removes its report and again updates first_seen_at.
        await conn.execute(
            "UPDATE subscriptions SET visible_in_panel = 0 WHERE id = ?",
            (subscriptions[2],),
        )
        await conn.commit()
        row = await conn.execute(
            "SELECT first_seen_at, last_report_at FROM reading_events WHERE id = ?",
            (event_id,),
        )
        assert tuple(await row.fetchone()) == (times[3].isoformat(), times[3].isoformat())
        reports = await conn.execute(
            "SELECT article_id FROM reading_event_reports WHERE event_id = ?", (event_id,)
        )
        assert [row[0] for row in await reports.fetchall()] == [article_ids[3]]

    await db.close()


@pytest.mark.asyncio
async def test_focus_save_rebuilds_filtered_ids_and_recent_event_index_keeps_50(tmp_path):
    db = Database(tmp_path / "focus_save_filtered_ids.db")
    await db.init_db()
    try:
        sub_id = await db.add_subscription(
            RSSSubscription(name="Focus source", url="https://example.com/focus.xml")
        )
        now = datetime.now(timezone.utc)
        valid_id = await db.add_article(
            RSSArticle(
                subscription_id=sub_id,
                title="Valid report",
                guid="valid-report",
                link="https://example.com/focus/valid",
                fetched_at=now,
                published_at=now,
            )
        )
        unscored_id = await db.add_article(
            RSSArticle(
                subscription_id=sub_id,
                title="No longer scored",
                guid="unscored-report",
                link="https://example.com/focus/unscored",
                fetched_at=now,
                published_at=now,
            )
        )
        async with db._acquire() as conn:
            await conn.execute(
                "INSERT INTO reading_scores (article_id, group_id, content_score, "
                "interest_score, total_score, level, reason, preference_version, "
                "batch_id, scored_at, version) "
                "VALUES (?, 1, 90, NULL, 90, 'S', '', 0, 'fixture', ?, 1)",
                (valid_id, now.isoformat()),
            )
            await conn.commit()

        # The unscored ID is dropped by save_reading_focus validation. The
        # association query must bind only the surviving ID.
        assert await db.save_reading_focus(
            1,
            [
                {
                    "title": "Current event",
                    "summary": "Current summary",
                    "report_ids": [valid_id, unscored_id],
                    "progress": False,
                }
            ],
        ) == 1
        async with db._acquire() as conn:
            reports = await conn.execute_fetchall(
                "SELECT article_id FROM reading_event_reports"
            )
            assert [row[0] for row in reports] == [valid_id]
            await conn.executemany(
                "INSERT INTO reading_events (group_id, title, score, last_report_at, created_at) "
                "VALUES (1, ?, ?, ?, ?)",
                [
                    (f"Event {index}", index, now.isoformat(), now.isoformat())
                    for index in range(55)
                ],
            )
            await conn.commit()

        events = await db.reading_recent_events(
            1, since=(now - timedelta(hours=24)).isoformat()
        )
        assert len(events) == 50
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_group_strategy_tool_reports_configured_effective_and_source(tmp_path):
    db = Database(tmp_path / "strategy_tools.db")
    await db.init_db()
    handlers = _handlers(db)
    try:
        group_id = await db.add_group(RSSGroup(name="Strategy group"))
        await db.set_board_config("reading_score_prompt", "Global rules")
        await db.set_board_config("reading_filter_min_score", "40")
        await db.update_reading_group_strategy(
            group_id,
            {
                "score_prompt": "Group rules",
                "batch_size": 20,
                "max_wait_hours": 3,
                "min_batch": 2,
                "filter_min_score": 0,
            },
        )
        result = await handlers.handle_rss_group(action="get", group_id=group_id)
        assert result["success"] is True
        reading = result["group"]["reading"]
        assert reading["score_prompt"]["source"] == "group"
        assert reading["score_prompt"]["effective"] == "Group rules"
        assert reading["batch_size"] == {
            "configured": 20, "effective": 20, "source": "group"
        }
        assert reading["filter_min_score"] == {
            "configured": 0, "effective": 0, "source": "group"
        }
        assert result["group"]["summary"]["prompt_source"] == "default"

        reset = await handlers.handle_rss_group(
            action="update",
            group_id=group_id,
            reset=["score_prompt", "batch_size", "filter_min_score"],
        )
        assert reset["success"] is True
        after = await handlers.handle_rss_group(action="get", group_id=group_id)
        reading = after["group"]["reading"]
        assert reading["score_prompt"]["source"] == "global"
        assert reading["score_prompt"]["effective"] == "Global rules"
        assert reading["batch_size"]["source"] == "global"
        assert reading["filter_min_score"]["effective"] == 40
        assert reading["filter_min_score"]["source"] == "global"
        assert "score_prompt" in RSS_GROUP_SCHEMA["parameters"]["properties"]
        assert "filter_min_score" in RSS_GROUP_SCHEMA["parameters"]["properties"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_rss_articles_applies_dynamic_score_filter_and_lists_filtered(tmp_path):
    db = Database(tmp_path / "score_filter_tools.db")
    await db.init_db()
    handlers = _handlers(db)
    try:
        await db.set_board_config("reading_filter_min_score", "50")
        sub_id = await db.add_subscription(
            RSSSubscription(
                name="Score source",
                url="https://example.com/score.xml",
                ai_filter_enabled=True,
            )
        )
        article_ids = []
        for index, title in enumerate(("unscored", "low", "equal", "high", "historical")):
            article_ids.append(
                await db.add_article(
                    RSSArticle(
                        subscription_id=sub_id,
                        title=title,
                        guid=f"score-filter-{index}",
                        link=f"https://example.com/score/{index}",
                    )
                )
            )
        async with db._acquire() as conn:
            for article_id, score in (
                (article_ids[1], 30),
                (article_ids[2], 50),
                (article_ids[3], 80),
            ):
                await conn.execute(
                    "INSERT INTO reading_scores (article_id, group_id, content_score, "
                    "interest_score, total_score, level, reason, preference_version, "
                    "batch_id, scored_at, version) "
                    "VALUES (?, 1, ?, NULL, ?, 'A', 'reason', 0, 'fixture', ?, 1)",
                    (article_id, score, score, datetime.now(timezone.utc).isoformat()),
                )
            await conn.execute(
                "UPDATE articles SET ai_filter_result = 1 WHERE id = ?",
                (article_ids[4],),
            )
            await conn.commit()

        normal = await handlers.handle_rss_articles(limit=10)
        normal_ids = {item["id"] for item in normal["articles"]}
        assert normal_ids == {article_ids[0], article_ids[2], article_ids[3]}
        by_id = {item["id"]: item for item in normal["articles"]}
        assert by_id[article_ids[2]]["total_score"] == 50

        filtered = await handlers.handle_rss_articles(limit=10, filtered_only=True)
        filtered_by_id = {item["id"]: item for item in filtered["articles"]}
        assert set(filtered_by_id) == {article_ids[1], article_ids[4]}
        assert filtered_by_id[article_ids[1]]["filter_kind"] == "score"
        assert filtered_by_id[article_ids[1]]["filter_threshold"] == 50
        assert filtered_by_id[article_ids[4]]["filter_kind"] == "ai"

        # Turning the source filter off restores the low-score article immediately.
        async with db._acquire() as conn:
            await conn.execute(
                "UPDATE subscriptions SET ai_filter_enabled = 0 WHERE id = ?", (sub_id,)
            )
            await conn.commit()
        restored = await handlers.handle_rss_articles(limit=10)
        assert article_ids[1] in {item["id"] for item in restored["articles"]}
        assert article_ids[4] not in {item["id"] for item in restored["articles"]}
    finally:
        await db.close()
