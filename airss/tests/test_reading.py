"""Integration tests for AIRSS background reading with an asynchronous fake model."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections import deque
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from plugins.airss import reading
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.models import RSSArticle, RSSGroup, RSSSubscription, Subscriber
from plugins.airss.reading import ReadingService, ReadingSettings


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _prompt_json(prompt: str, section: str) -> object:
    block = prompt.split(section, 1)[1].split("\n\n只返回 JSON：", 1)[0]
    return json.loads(block)


class AsyncFakeModel:
    """Small model double that follows the JSON contracts used by ReadingService."""

    def __init__(self, *, content_score: int = 20, interest_score: int = 80):
        self.content_score = content_score
        self.interest_score = interest_score
        self.calls: list[dict[str, str]] = []
        self.score_replies: deque[object] = deque()
        self.focus_replies: deque[object] = deque()
        self.summary_replies: deque[object] = deque()
        self.score_gate: tuple[asyncio.Event, asyncio.Event] | None = None
        self.focus_gate: tuple[asyncio.Event, asyncio.Event] | None = None
        self.summary_gate: tuple[asyncio.Event, asyncio.Event] | None = None

    async def __call__(self, *, prompt: str, system_prompt: str) -> str:
        self.calls.append({"prompt": prompt, "system": system_prompt})
        if system_prompt == reading.SCORE_SYSTEM_PROMPT:
            if self.score_gate is not None:
                entered, release = self.score_gate
                self.score_gate = None
                entered.set()
                await release.wait()
            if self.score_replies:
                reply = self.score_replies.popleft()
                if isinstance(reply, BaseException):
                    raise reply
                if reply is not None:
                    return str(reply)
            articles = _prompt_json(prompt, "文章（id 必须原样返回）：\n")
            has_preference = "个人兴趣偏好：\n" in prompt
            scores = []
            for article in articles:
                item = {"id": article["id"], "content": self.content_score}
                if has_preference:
                    item["interest"] = self.interest_score
                scores.append(item)
            return json.dumps({"scores": scores}, ensure_ascii=False)

        if prompt.startswith("把候选报道"):
            if self.focus_gate is not None:
                entered, release = self.focus_gate
                self.focus_gate = None
                entered.set()
                await release.wait()
            if self.focus_replies:
                reply = self.focus_replies.popleft()
                if isinstance(reply, BaseException):
                    raise reply
                return str(reply)
            return json.dumps({"events": []}, ensure_ascii=False)

        if self.summary_gate is not None:
            entered, release = self.summary_gate
            self.summary_gate = None
            entered.set()
            await release.wait()
        if self.summary_replies:
            reply = self.summary_replies.popleft()
            if isinstance(reply, BaseException):
                raise reply
            return str(reply)
        return json.dumps({"summaries": []}, ensure_ascii=False)

    def calls_for(self, prompt_kind: str) -> list[dict[str, str]]:
        if prompt_kind == "score":
            return [c for c in self.calls if c["system"] == reading.SCORE_SYSTEM_PROMPT]
        if prompt_kind == "focus":
            return [c for c in self.calls if c["prompt"].startswith("把候选报道")]
        if prompt_kind == "summary":
            return [c for c in self.calls if c["prompt"].startswith("为下列事件")]
        raise AssertionError(f"unknown prompt kind: {prompt_kind}")


@pytest_asyncio.fixture
async def db(tmp_path):
    database = Database(tmp_path / "reading.db")
    await database.init_db()
    yield database
    await database.close()


def _service(database: Database, fake: AsyncFakeModel, **reading_config) -> ReadingService:
    return ReadingService(
        database,
        AIRSSConfig(reading_config=reading_config),
        llm_caller=fake,
    )


async def _feed(
    database: Database,
    name: str,
    *,
    group_id: int = 1,
    ai_filter_enabled: bool = True,
    visible: bool = True,
) -> int:
    feed_id = await database.add_subscription(
        RSSSubscription(
            name=name,
            url=f"https://example.com/{name}/feed.xml",
            source_group_id=group_id,
            ai_filter_enabled=ai_filter_enabled,
        )
    )
    if not visible:
        async with database._acquire() as conn:
            await conn.execute(
                "UPDATE subscriptions SET visible_in_panel = 0 WHERE id = ?", (feed_id,)
            )
            await conn.commit()
    return feed_id


async def _article(
    database: Database,
    subscription_id: int,
    token: str,
    fetched_at: datetime,
    *,
    content: str = "正文 " + "x" * 1500,
    published_at: datetime | None = None,
    duplicate_of: int | None = None,
) -> int:
    article_id = await database.add_article(
        RSSArticle(
            subscription_id=subscription_id,
            title=f"测试标题 {token}",
            content=content,
            link=f"https://example.com/article/{token}",
            guid=token,
            fetched_at=fetched_at,
            published_at=published_at or fetched_at,
            duplicate_of=duplicate_of,
        )
    )
    assert article_id is not None
    return article_id


async def _mark_read(database: Database, article_id: int, when: datetime) -> None:
    async with database._acquire() as conn:
        await conn.execute(
            "INSERT INTO board_state (article_id, read_at, feedback) VALUES (?, ?, 0) "
            "ON CONFLICT(article_id) DO UPDATE SET read_at = excluded.read_at",
            (article_id, _iso(when)),
        )
        await conn.commit()


async def _set_group_config(database: Database, group_id: int, **values) -> None:
    await database.set_board_config(
        f"reading_group:{group_id}", json.dumps(values, ensure_ascii=False)
    )


async def _queue_rows(database: Database) -> list[tuple]:
    async with database._acquire() as conn:
        return await conn.execute_fetchall(
            "SELECT article_id, group_id, state, attempts, next_attempt_at "
            "FROM reading_queue ORDER BY article_id"
        )


async def _score_row(database: Database, article_id: int) -> tuple | None:
    async with database._acquire() as conn:
        cursor = await conn.execute(
            "SELECT group_id, content_score, interest_score, total_score, "
            "preference_version FROM reading_scores WHERE article_id = ?",
            (article_id,),
        )
        return await cursor.fetchone()


async def _insert_score(
    database: Database, article_id: int, *, group_id: int = 1, score: int = 95, now: datetime
) -> None:
    async with database._acquire() as conn:
        await conn.execute(
            "INSERT INTO reading_scores (article_id, group_id, content_score, "
            "interest_score, total_score, level, reason, preference_version, "
            "batch_id, scored_at, version) VALUES (?, ?, ?, NULL, ?, 'S', '', 0, ?, ?, 1)",
            (article_id, group_id, score, score, "fixture", _iso(now)),
        )
        await conn.commit()


def _events_reply(events: list[dict]) -> str:
    return json.dumps({"events": events}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_old_database_migration_and_first_enable_boundary_are_idempotent(
    tmp_path, monkeypatch
):
    now = datetime.now(timezone.utc)
    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    connection.executescript(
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
        VALUES (1, 'legacy', 'https://example.com/legacy/feed.xml');
        """
    )
    connection.execute(
        "INSERT INTO articles (id, subscription_id, title, link, published_at, fetched_at) "
        "VALUES (?, 1, ?, ?, ?, ?)",
        (
            101,
            "旧库内的近期文章",
            "https://example.com/legacy/recent",
            _iso(now - timedelta(hours=2)),
            _iso(now - timedelta(hours=2)),
        ),
    )
    connection.execute(
        "INSERT INTO articles (id, subscription_id, title, link, published_at, fetched_at) "
        "VALUES (?, 1, ?, ?, ?, ?)",
        (
            102,
            "旧库内的过期文章",
            "https://example.com/legacy/old",
            _iso(now - timedelta(hours=26)),
            _iso(now - timedelta(hours=26)),
        ),
    )
    connection.commit()
    connection.close()

    clock = [now]
    monkeypatch.setattr(reading, "_now", lambda: clock[0])
    database = Database(path)
    await database.init_db()
    await database.close()
    # Opening the same legacy file in a fresh Database instance exercises repeat migration.
    database = Database(path)
    await database.init_db()
    fake = AsyncFakeModel(content_score=20)
    service = _service(database, fake, first_enable_lookback_hours=24)
    await database.update_subscription_global_config(1, "ai_filter_enabled", True)

    first = await service.enable()
    assert first["enabled"] is True
    assert first["candidate_since"] == _iso(now - timedelta(hours=24))
    assert await service.enqueue() == 1
    assert await service.enqueue() == 0
    assert [row[0] for row in await _queue_rows(database)] == [101]

    await service.disable()
    clock[0] = now + timedelta(hours=1)
    reenabled = await service.enable()
    assert reenabled["first_enabled_at"] == first["first_enabled_at"]
    assert reenabled["candidate_since"] == first["candidate_since"]

    async with database._acquire() as conn:
        names = {
            row[0]
            for row in await conn.execute_fetchall(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert {"reading_queue", "reading_scores", "reading_events", "reading_event_reports"} <= names
    await database.close()


@pytest.mark.asyncio
async def test_background_batch_triggers_at_full_size_wait_and_low_frequency_override(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=20)
    service = _service(
        db,
        fake,
        batch_size=100,
        max_wait_hours=6,
        min_batch=10,
        focus_min_score=80,
    )
    feed_id = await _feed(db, "thresholds")
    await _article(db, feed_id, "before-enable", now)
    assert await service.run_pending(owner="gateway-a") == 0
    assert await _queue_rows(db) == []
    assert fake.calls_for("score") == []
    await service.enable()

    for index in range(98):
        await _article(db, feed_id, f"full-{index}", now)
    assert await service.run_pending(owner="gateway-a") == 0
    assert fake.calls_for("score") == []

    await _article(db, feed_id, "full-99", now)
    assert await service.run_pending(owner="gateway-a") == 100
    assert len(fake.calls_for("score")) == 1

    # A long wait does not bypass the minimum; 9 aged candidates still wait.
    for index in range(9):
        await _article(db, feed_id, f"min-{index}", now - timedelta(hours=7))
    assert await service.run_pending(owner="gateway-a") == 0
    assert len(fake.calls_for("score")) == 1

    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE reading_queue SET eligible_at = ? WHERE group_id = 1 AND state = 'pending'",
            (_iso(now - timedelta(hours=5)),),
        )
        await conn.commit()
    await _article(db, feed_id, "min-9", now - timedelta(hours=5))
    assert await service.run_pending(owner="gateway-a") == 0
    assert len(fake.calls_for("score")) == 1

    # Once all ten have waited past six hours, the partial batch runs.
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE reading_queue SET eligible_at = ? WHERE group_id = 1 AND state = 'pending'",
            (_iso(now - timedelta(hours=7)),),
        )
        await conn.commit()
    assert await service.run_pending(owner="gateway-a") == 10
    assert len(fake.calls_for("score")) == 2

    low_frequency_group = await db.add_group(RSSGroup(name="低频组"))
    await _set_group_config(
        db,
        low_frequency_group,
        batch_size=10,
        max_wait_hours=6,
        min_batch=2,
    )
    low_frequency_feed = await _feed(db, "low-frequency", group_id=low_frequency_group)
    await _article(db, low_frequency_feed, "low-1", now - timedelta(hours=7))
    await _article(db, low_frequency_feed, "low-2", now - timedelta(hours=7))
    # 等待从获得候选资格开始，而非从旧文章抓取时开始。
    assert await service.run_pending(owner="gateway-a") == 0
    monkeypatch.setattr(reading, "_now", lambda: now + timedelta(hours=6))
    assert await service.run_pending(owner="gateway-a") == 2
    assert len(fake.calls_for("score")) == 3


@pytest.mark.asyncio
async def test_filter_visibility_duplicate_image_and_delayed_release_gate_candidates(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=30)
    service = _service(db, fake, batch_size=2, min_batch=1)
    await service.enable()

    image_group = await db.add_group(RSSGroup(name="图片来源"))
    await db.set_board_config(f"group_in_all:{image_group}", "0")
    plain_feed = await _feed(db, "plain")
    disabled_feed = await _feed(db, "filter-disabled", ai_filter_enabled=False)
    filtered_feed = await _feed(db, "filtered", ai_filter_enabled=True)
    hidden_feed = await _feed(db, "hidden", visible=False)
    image_feed = await _feed(db, "image-only", group_id=image_group)
    sent_feed = await _feed(db, "already-sent")
    sent_subscriber = await db.add_subscriber(
        Subscriber(subscription_id=sent_feed, umo="telegram:fixture")
    )
    assert sent_subscriber is not None

    plain = await _article(db, plain_feed, "plain", now)
    disabled = await _article(db, disabled_feed, "filter-disabled", now)
    waiting_filter = await _article(db, filtered_feed, "filter-wait", now)
    passed_filter = await _article(db, filtered_feed, "filter-pass", now)
    rejected_filter = await _article(db, filtered_feed, "filter-reject", now)
    hidden = await _article(db, hidden_feed, "hidden", now)
    image = await _article(db, image_feed, "image", now)
    duplicate = await _article(db, plain_feed, "duplicate", now, duplicate_of=plain)
    read = await _article(db, plain_feed, "read", now)
    sent = await _article(db, sent_feed, "sent", now)
    batch_pending = await _article(db, plain_feed, "batch-pending", now)
    await db.mark_articles_sent_to_subscriber(sent_subscriber, [sent])
    await _mark_read(db, read, now)

    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE articles SET ai_filter_result = 0 WHERE id = ?", (passed_filter,)
        )
        await conn.execute(
            "UPDATE articles SET ai_filter_result = 1 WHERE id = ?", (rejected_filter,)
        )
        await conn.execute(
            "UPDATE articles SET ai_filter_batch_state = 1 WHERE id = ?", (batch_pending,)
        )
        await conn.commit()

    assert await service.enqueue() == 5
    queued = {row[0] for row in await _queue_rows(db)}
    # 评分不再等待旧 AI 过滤结果，也不排除图片分组或批次待审文章。
    assert queued == {plain, waiting_filter, passed_filter, image, batch_pending}
    ineligible = {
        disabled,
        rejected_filter,
        hidden,
        duplicate,
        read,
        sent,
    }
    assert not (ineligible & queued)

    # 历史明确过滤的文章会退出队列；恢复放行后可再次进入。
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE articles SET ai_filter_result = 1 WHERE id = ?", (passed_filter,)
        )
        await conn.commit()
    assert await service.enqueue() == 0
    assert {row[0] for row in await _queue_rows(db)} == {
        plain, waiting_filter, image, batch_pending
    }
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE articles SET ai_filter_result = 0 WHERE id = ?", (passed_filter,)
        )
        await conn.commit()
    assert await service.enqueue() == 1

    assert await service.score_batch(1, await service.settings(1), owner="worker") == 2
    scored_call = fake.calls_for("score")[0]["prompt"]
    payload = _prompt_json(scored_call, "文章（id 必须原样返回）：\n")
    assert len(payload) == 2
    assert {item["id"] for item in payload}.issubset(queued)


@pytest.mark.asyncio
async def test_scoring_respects_filter_switch_for_queued_and_inflight_articles(db):
    now = datetime.now(timezone.utc)
    fake = AsyncFakeModel(content_score=55)
    service = _service(db, fake, batch_size=1, min_batch=1)
    await service.enable()
    feed_id = await _feed(db, "filter-switch", ai_filter_enabled=False)
    article_id = await _article(db, feed_id, "filter-switch-article", now)

    assert await service.enqueue() == 0
    await db.update_subscription_global_config(feed_id, "ai_filter_enabled", True)
    assert await service.enqueue() == 1
    await db.update_subscription_global_config(feed_id, "ai_filter_enabled", False)
    assert await service.score_batch(1, await service.settings(1), owner="worker") == 0
    assert not fake.calls_for("score")
    await service.enqueue()
    assert not await _queue_rows(db)

    await db.update_subscription_global_config(feed_id, "ai_filter_enabled", True)
    assert await service.enqueue() == 1
    entered, release = asyncio.Event(), asyncio.Event()
    fake.score_gate = (entered, release)
    request = asyncio.create_task(
        service.score_batch(1, await service.settings(1), owner="worker")
    )
    await asyncio.wait_for(entered.wait(), timeout=3)
    await db.update_subscription_global_config(feed_id, "ai_filter_enabled", False)
    release.set()
    assert await request == 0
    assert await _score_row(db, article_id) is None
    await db.update_subscription_global_config(feed_id, "ai_filter_enabled", True)
    assert await service.enqueue() == 1


@pytest.mark.asyncio
async def test_claim_rechecks_read_and_delivery_and_concurrent_workers_do_not_duplicate(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=55)
    entered, release = asyncio.Event(), asyncio.Event()
    fake.score_gate = (entered, release)
    service = _service(db, fake, batch_size=1, min_batch=1)
    await service.enable()
    feed_id = await _feed(db, "claim-race")
    subscriber_id = await db.add_subscriber(
        Subscriber(subscription_id=feed_id, umo="telegram:claim-fixture")
    )
    assert subscriber_id is not None

    read_before_call = await _article(db, feed_id, "read-before-call", now)
    sent_before_call = await _article(db, feed_id, "sent-before-call", now)
    read_during_call = await _article(db, feed_id, "read-during-call", now)
    still_unread = await _article(db, feed_id, "still-unread", now)
    assert await service.enqueue() == 4
    await _mark_read(db, read_before_call, now)
    await db.mark_articles_sent_to_subscriber(subscriber_id, [sent_before_call])

    settings = ReadingSettings(batch_size=2, min_batch=1)
    first = asyncio.create_task(
        service.score_batch(1, settings, owner="worker-one")
    )
    await asyncio.wait_for(entered.wait(), timeout=3)
    await _mark_read(db, read_during_call, now)

    # A second worker sees the atomic claim and cannot issue a duplicate request.
    second = await service.score_batch(1, settings, owner="worker-two")
    assert second == 0
    assert len(fake.calls_for("score")) == 1
    release.set()
    assert await first == 1

    prompt = fake.calls_for("score")[0]["prompt"]
    model_ids = {
        item["id"]
        for item in _prompt_json(prompt, "文章（id 必须原样返回）：\n")
    }
    assert model_ids == {read_during_call, still_unread}
    assert await _score_row(db, read_before_call) is None
    assert await _score_row(db, sent_before_call) is None
    assert await _score_row(db, read_during_call) is None
    assert await _score_row(db, still_unread) is not None
    async with db._acquire() as conn:
        row = await conn.execute(
            "SELECT read_at FROM board_state WHERE article_id = ?", (read_during_call,)
        )
        assert (await row.fetchone())[0] == _iso(now)


@pytest.mark.asyncio
async def test_failed_model_call_backs_off_then_retries_without_duplicate_score(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=44)
    fake.score_replies.append(RuntimeError("temporary model failure"))
    service = _service(db, fake, batch_size=1, min_batch=1, retry_backoff_minutes=5, max_attempts=2)
    await service.enable()
    feed_id = await _feed(db, "retry")
    article_id = await _article(db, feed_id, "retry-1", now)
    await service.enqueue()
    settings = await service.settings(1)

    assert await service.score_batch(1, settings, owner="retry-worker") == 0
    queue = await _queue_rows(db)
    assert len(queue) == 1
    assert queue[0][0] == article_id
    assert queue[0][2] == "pending"
    assert queue[0][3] == 1
    assert queue[0][4] is not None
    assert await service.score_batch(1, settings, owner="retry-worker") == 0
    assert len(fake.calls_for("score")) == 1

    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE reading_queue SET next_attempt_at = ? WHERE article_id = ?",
            (_iso(now - timedelta(seconds=1)), article_id),
        )
        await conn.commit()
    assert await service.score_batch(1, settings, owner="retry-worker") == 1
    assert len(fake.calls_for("score")) == 2
    assert await _score_row(db, article_id) is not None
    assert (await _queue_rows(db))[0][2] == "done"


@pytest.mark.asyncio
async def test_unavailable_model_defers_queue_without_repeating_each_worker_tick(db, monkeypatch):
    now = datetime.now(timezone.utc)
    clock = [now]
    monkeypatch.setattr(reading, "_now", lambda: clock[0])
    fake = AsyncFakeModel(content_score=95)
    fake.score_replies.append(RuntimeError("No model configured for reading"))
    service = _service(
        db,
        fake,
        batch_size=1,
        min_batch=1,
        focus_min_score=80,
        focus_interval_minutes=30,
    )
    await service.enable()
    feed_id = await _feed(db, "unavailable")
    article_id = await _article(db, feed_id, "unavailable-1", now)

    assert await service.run_pending(owner="unavailable-worker") == 0
    queue = await _queue_rows(db)
    assert len(queue) == 1
    assert queue[0][0] == article_id
    assert queue[0][2] == "pending"
    assert queue[0][3] == 0
    assert queue[0][4] == _iso(now + timedelta(minutes=10))
    assert await db.get_board_config(reading.MODEL_STATE_KEY) == "unavailable"
    assert len(fake.calls_for("score")) == 1
    # An unavailable score route must not trigger a second focus request in the
    # same scheduler tick, nor a retry before its backoff expires.
    assert fake.calls_for("focus") == []

    clock[0] = now + timedelta(minutes=1)
    assert await service.run_pending(owner="unavailable-worker") == 0
    assert len(fake.calls_for("score")) == 1
    assert fake.calls_for("focus") == []

    clock[0] = now + timedelta(minutes=11)
    assert await service.run_pending(owner="unavailable-worker") == 1
    assert await _score_row(db, article_id) is not None
    assert (await _queue_rows(db))[0][2] == "done"
    assert await db.get_board_config(reading.MODEL_STATE_KEY) == "ok"


@pytest.mark.asyncio
async def test_weighted_scores_and_group_preference_version_only_affect_future_batches(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=60, interest_score=100)
    service = _service(db, fake, batch_size=1, min_batch=1)
    await service.enable()
    second_group = await db.add_group(RSSGroup(name="第二组"))
    await _set_group_config(db, 1, preference="偏好甲", preference_version=3)
    first_feed = await _feed(db, "preference-a", group_id=1)
    second_feed = await _feed(db, "preference-b", group_id=second_group)
    first_article = await _article(db, first_feed, "pref-a-1", now)
    second_article = await _article(db, second_feed, "pref-b-1", now)
    await service.enqueue()

    assert await service.score_batch(1, await service.settings(1), owner="pref-worker") == 1
    assert await service.score_batch(
        second_group, await service.settings(second_group), owner="pref-worker"
    ) == 1
    first_score = await _score_row(db, first_article)
    second_score = await _score_row(db, second_article)
    assert tuple(first_score) == (1, 60, 100, 72, 3)
    assert tuple(second_score) == (second_group, 60, None, 60, 0)
    assert "偏好甲" in fake.calls_for("score")[0]["prompt"]
    assert "本组没有设置偏好" in fake.calls_for("score")[1]["prompt"]

    await _set_group_config(db, 1, preference="偏好乙", preference_version=4)
    next_article = await _article(db, first_feed, "pref-a-2", now + timedelta(seconds=1))
    await service.enqueue()
    assert await service.score_batch(1, await service.settings(1), owner="pref-worker") == 1
    assert tuple(await _score_row(db, first_article)) == (1, 60, 100, 72, 3)
    assert tuple(await _score_row(db, next_article)) == (1, 60, 100, 72, 4)
    assert "偏好乙" in fake.calls_for("score")[2]["prompt"]


@pytest.mark.asyncio
async def test_missing_interest_with_group_preference_is_incomplete_and_not_saved(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    service = _service(db, fake, batch_size=1, min_batch=1)
    await service.enable()
    await _set_group_config(db, 1, preference="偏好测试", preference_version=2)
    feed_id = await _feed(db, "incomplete-preference-score")
    article_id = await _article(db, feed_id, "missing-interest", now)
    await service.enqueue()
    fake.score_replies.append(
        json.dumps({"scores": [{"id": article_id, "content": 90}]})
    )

    assert await service.score_batch(1, await service.settings(1), owner="pref-worker") == 0
    assert await _score_row(db, article_id) is None
    queue = await _queue_rows(db)
    assert len(queue) == 1
    assert queue[0][2] == "pending"
    assert queue[0][3] == 1
    assert "设置本组偏好时必填" in fake.calls_for("score")[0]["prompt"]


@pytest.mark.asyncio
async def test_unavailable_focus_model_is_suppressed_until_retry_time(db, monkeypatch):
    now = datetime.now(timezone.utc)
    clock = [now]
    monkeypatch.setattr(reading, "_now", lambda: clock[0])
    fake = AsyncFakeModel(content_score=95)
    service = _service(db, fake, batch_size=1, min_batch=1, focus_min_score=80)
    await service.enable()
    feed_id = await _feed(db, "unavailable-focus")
    article_id = await _article(db, feed_id, "focus-source", now)
    await service.enqueue()
    assert await service.score_batch(1, await service.settings(1), owner="focus-worker") == 1

    fake.focus_replies.append(RuntimeError("No LLM provider configured for task=airss_reading"))
    assert await service.refresh_focus(1, await service.settings(1)) == 0
    assert await db.get_board_config(reading.MODEL_STATE_KEY) == "unavailable"
    retry_at = await db.get_board_config(reading.MODEL_RETRY_KEY)
    assert retry_at == _iso(now + timedelta(minutes=10))
    assert len(fake.calls_for("focus")) == 1

    clock[0] = now + timedelta(minutes=1)
    assert await service.run_pending(owner="focus-worker") == 0
    assert len(fake.calls_for("focus")) == 1
    assert await _score_row(db, article_id) is not None


@pytest.mark.asyncio
async def test_unavailable_summary_refinement_saves_focus_without_losing_fallback(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=95)
    service = _service(db, fake, batch_size=1, min_batch=1, focus_min_score=80)
    await service.enable()
    feed_id = await _feed(db, "unavailable-summary")
    article_id = await _article(db, feed_id, "summary-source", now)
    await service.enqueue()
    assert await service.score_batch(1, await service.settings(1), owner="summary-worker") == 1
    fake.focus_replies.append(
        _events_reply(
            [
                {
                    "id": None,
                    "title": "可用焦点",
                    "summary": "基于标题的初始概况",
                    "value": 95,
                    "report_ids": [article_id],
                    "progress": False,
                }
            ]
        )
    )
    fake.summary_replies.append(RuntimeError("No model configured for reading"))

    assert await service.refresh_focus(1, await service.settings(1)) == 1
    events = await db.reading_focus([1], since=_iso(now - timedelta(hours=24)))
    assert len(events) == 1
    assert events[0]["summary"] == "基于标题的初始概况"
    assert events[0]["report_ids"] == [article_id]
    assert await db.get_board_config(reading.MODEL_STATE_KEY) == "unavailable"
    assert await db.get_board_config(reading.MODEL_RETRY_KEY) == _iso(
        now + timedelta(minutes=10)
    )


@pytest.mark.asyncio
async def test_focus_body_budget_accounts_for_previous_batches(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    service = _service(db, fake, focus_max_events=1)
    await service.enable()
    settings = await service.settings(1)
    feed_id = await _feed(db, "ranking")
    for index, score in enumerate((95, 81, 99)):
        article_id = await _article(db, feed_id, str(index), now + timedelta(seconds=index))
        await _insert_score(db, article_id, score=score, now=now)
        fake.focus_replies.append(_events_reply([{
            "id": None, "title": f"事件{index}", "summary": "标题概况",
            "value": 100, "report_ids": [article_id], "progress": False,
        }]))
        assert await service.refresh_focus(1, settings) == 1
    summaries = fake.calls_for("summary")
    assert len(summaries) == 2
    assert "事件0" in summaries[0]["prompt"]
    assert "事件2" in summaries[1]["prompt"]
    assert await service.refresh_focus(1, settings) == 0
    assert len(fake.calls_for("focus")) == 3


@pytest.mark.asyncio
async def test_focus_increment_body_budget_rolling_window_and_unread_reports(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=95)
    service = _service(db, fake, batch_size=1, min_batch=1)
    await service.enable()
    feed_id = await _feed(db, "focus")

    launch_ids = [
        await _article(db, feed_id, f"launch-{index}", now, content="L" * 1500)
        for index in range(3)
    ]
    maintenance_id = await _article(db, feed_id, "maintenance", now, content="M" * 1500)
    old_id = await _article(
        db, feed_id, "outside-window", now - timedelta(hours=25), content="OLD" * 600
    )
    await service.enqueue()
    settings = ReadingSettings(
        batch_size=4, min_batch=1,
        focus_min_score=80,
        focus_max_events=2,
        focus_max_reports=2,
        focus_report_chars=20,
    )
    assert await service.score_batch(1, settings, owner="focus-worker") == 4
    settings.batch_size = 1
    await _insert_score(db, old_id, score=100, now=now)

    fake.focus_replies.append(
        _events_reply(
            [
                {
                    "id": None,
                    "title": "启动事件",
                    "summary": "",
                    "value": 95,
                    "report_ids": launch_ids,
                    "progress": False,
                },
                {
                    "id": None,
                    "title": "维护事件",
                    "summary": "",
                    "value": 95,
                    "report_ids": [maintenance_id],
                    "progress": False,
                },
            ]
        )
    )
    fake.summary_replies.append(
        json.dumps(
            {
                "summaries": [
                    {"event_id": -launch_ids[0], "summary": "启动事件初始概况"},
                    {"event_id": -maintenance_id, "summary": "维护事件初始概况"},
                ]
            },
            ensure_ascii=False,
        )
    )
    assert await service.refresh_focus(1, settings) == 2

    focus_prompt = fake.calls_for("focus")[0]["prompt"]
    focus_candidates = _prompt_json(focus_prompt, "候选报道：\n")
    assert old_id not in {item["id"] for item in focus_candidates}
    assert "最多 2 个事件" in focus_prompt
    assert "复用该事件 id" in focus_prompt
    assert "新进展不要另建成新事件" in focus_prompt

    summary_prompt = fake.calls_for("summary")[0]["prompt"]
    summary_payload = _prompt_json(summary_prompt, "事件与正文摘录：\n")
    assert len(summary_payload) == 2
    assert sorted(len(event["reports"]) for event in summary_payload) == [1, 2]
    sent_bodies = [
        report["content"]
        for event in summary_payload
        for report in event["reports"]
    ]
    assert len(sent_bodies) == 3  # Two reports for one event, one for the other.
    assert all(len(body) <= 20 for body in sent_bodies)

    first_focus = await db.reading_focus([1], since=_iso(now - timedelta(hours=24)))
    launch_event = next(event for event in first_focus if event["title"] == "启动事件")
    assert len(launch_event["reports"]) == 3
    assert launch_event["unread_count"] == 3
    original_summary = launch_event["summary"]
    assert original_summary == "启动事件初始概况"
    launch_event_id = launch_event["id"]
    for article_id in launch_ids:
        await _mark_read(db, article_id, now)

    # A later batch appends a new article to the existing event without rewriting
    # a non-progress summary; previously read reports stay read and the new one unread.
    added_id = await _article(db, feed_id, "launch-increment", now + timedelta(seconds=1))
    await service.enqueue()
    assert await service.score_batch(1, settings, owner="focus-worker") == 1
    fake.focus_replies.append(
        _events_reply(
            [
                {
                    "id": launch_event_id,
                    "title": "启动事件",
                    "summary": "不能覆盖已有概况",
                    "value": 95,
                    "report_ids": [added_id],
                    "progress": False,
                }
            ]
        )
    )
    summaries_before_increment = len(fake.calls_for("summary"))
    assert await service.refresh_focus(1, settings) == 1
    after_increment = await db.reading_focus([1], since=_iso(now - timedelta(hours=24)))
    launch_after_increment = next(
        event for event in after_increment if event["id"] == launch_event_id
    )
    assert set(launch_after_increment["report_ids"]) == {*launch_ids, added_id}
    assert launch_after_increment["unread_count"] == 1
    assert launch_after_increment["summary"] == original_summary
    assert launch_after_increment["summary_version"] == 1
    assert len(fake.calls_for("summary")) == summaries_before_increment

    # An explicit progress flag is the only incremental path that spends body
    # tokens to refresh the existing event's summary.
    progress_id = await _article(db, feed_id, "launch-progress", now + timedelta(seconds=2))
    await service.enqueue()
    assert await service.score_batch(1, settings, owner="focus-worker") == 1
    fake.focus_replies.append(
        _events_reply(
            [
                {
                    "id": launch_event_id,
                    "title": "启动事件",
                    "summary": "",
                    "value": 95,
                    "report_ids": [progress_id],
                    "progress": True,
                }
            ]
        )
    )
    fake.summary_replies.append(
        json.dumps(
            {"summaries": [{"event_id": launch_event_id, "summary": "启动事件进展概况"}]},
            ensure_ascii=False,
        )
    )
    assert await service.refresh_focus(1, settings) == 1
    final_focus = await db.reading_focus([1], since=_iso(now - timedelta(hours=24)))
    final_launch = next(event for event in final_focus if event["id"] == launch_event_id)
    assert final_launch["summary"] == "启动事件进展概况"
    assert final_launch["summary_version"] == 2
    assert final_launch["unread_count"] == 2


@pytest.mark.asyncio
async def test_moving_subscription_invalidates_old_scores_and_event_links(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=80, interest_score=90)
    service = _service(db, fake, batch_size=1, min_batch=1)
    await service.enable()
    second_group = await db.add_group(RSSGroup(name="目标组"))
    await _set_group_config(db, 1, preference="旧组偏好", preference_version=7)
    feed_id = await _feed(db, "move-me", group_id=1)
    article_id = await _article(db, feed_id, "move-article", now)
    await service.enqueue()
    assert await service.score_batch(1, await service.settings(1), owner="move-worker") == 1

    fake.focus_replies.append(
        _events_reply(
            [
                {
                    "id": None,
                    "title": "旧组事件",
                    "summary": "旧组概况",
                    "value": 85,
                    "report_ids": [article_id],
                    "progress": False,
                }
            ]
        )
    )
    assert await service.refresh_focus(1, await service.settings(1)) == 1
    assert await _score_row(db, article_id) is not None

    subscription = await db.get_subscription(feed_id)
    assert subscription is not None
    subscription.source_group_id = second_group
    await db.update_subscription(subscription)

    assert await _score_row(db, article_id) is None
    assert await db.reading_focus([1], since=_iso(now - timedelta(hours=24))) == []
    assert (await service.settings(second_group)).preference == ""
    assert await service.enqueue() == 1
    assert await service.score_batch(
        second_group, await service.settings(second_group), owner="move-worker"
    ) == 1
    moved_score = await _score_row(db, article_id)
    assert tuple(moved_score) == (second_group, 80, None, 80, 0)


@pytest.mark.asyncio
async def test_score_prompt_and_filter_threshold_inheritance(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=70)
    service = _service(db, fake, batch_size=100, min_batch=10)
    second_group = await db.add_group(RSSGroup(name="分组乙"))
    await db.set_board_config("reading_score_prompt", "全局评分标准")

    inherited = await service.settings(second_group)
    assert inherited.score_prompt_source == "global"
    assert inherited.score_prompt == "全局评分标准"
    assert inherited.score_prompt != reading.DEFAULT_SCORE_PROMPT

    await db.update_reading_group_strategy(
        second_group,
        {
            "score_prompt": "分组评分标准",
            "batch_size": 10,
            "max_wait_hours": 2,
            "min_batch": 1,
            "filter_min_score": 0,
        },
    )
    overridden = await service.settings(second_group)
    assert overridden.score_prompt_source == "group"
    assert overridden.score_prompt == "分组评分标准"
    assert (overridden.batch_size, overridden.max_wait_hours, overridden.min_batch) == (10, 2, 1)

    # 0 is an explicit group threshold, not inheritance from global 40.
    await db.set_board_config("reading_filter_min_score", "40")
    overridden = await service.settings(second_group)
    assert overridden.filter_min_score == 0
    assert overridden.filter_min_source == "group"
    assert (await service.settings(1)).filter_min_score == 40

    # Restoring the group override falls back to the global threshold.
    await db.update_reading_group_strategy(second_group, {"filter_min_score": None})
    restored = await service.settings(second_group)
    assert restored.filter_min_score == 40
    assert restored.filter_min_source == "global"

    # Clearing both levels returns to the built-in prompt.
    await db.update_reading_group_strategy(second_group, {"score_prompt": None})
    await db.set_board_config("reading_score_prompt", None)
    defaulted = await service.settings(second_group)
    assert defaulted.score_prompt_source == "default"
    assert defaulted.score_prompt == reading.DEFAULT_SCORE_PROMPT


@pytest.mark.asyncio
async def test_raising_focus_threshold_removes_low_scored_reports(db):
    now = datetime.now(timezone.utc)
    feed_id = await _feed(db, "focus-threshold")
    high = await _article(db, feed_id, "high-value", now)
    low = await _article(db, feed_id, "lower-value", now)
    await _insert_score(db, high, score=95, now=now)
    await _insert_score(db, low, score=85, now=now)
    assert await db.save_reading_focus(1, [{
        "title": "事件",
        "summary": "包含两篇报道",
        "report_ids": [high, low],
        "summary_report_ids": [high, low],
        "progress": False,
    }], min_score=80) == 1

    events = await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)), focus_min_score=90
    )
    assert len(events) == 1
    assert events[0]["report_ids"] == [high]
    assert events[0]["summary"] == ""
    assert events[0]["summary_stale"] is True


@pytest.mark.asyncio
async def test_excluding_focus_removes_reports_and_invalidates_summary(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=95)
    service = _service(db, fake, batch_size=1, min_batch=1, focus_min_score=80)
    await service.enable()
    first_feed = await _feed(db, "focus-a")
    second_feed = await _feed(db, "focus-b")
    first = await _article(db, first_feed, "focus-a-1", now)
    second = await _article(db, second_feed, "focus-b-1", now)
    await _insert_score(db, first, score=95, now=now)
    await _insert_score(db, second, score=90, now=now)

    assert await db.save_reading_focus(
        1,
        [{
            "title": "混合来源事件",
            "summary": "包含两个来源的概况",
            "report_ids": [first, second],
            "progress": False,
            "summary_report_ids": [first, second],
        }],
        filter_min_score=0,
        min_score=80,
    ) == 1
    snapshot = await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)),
        filter_min_scores={1: 0}, focus_min_score=80,
    )
    assert len(snapshot) == 1
    assert set(snapshot[0]["report_ids"]) == {first, second}

    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET exclude_from_focus = 1 WHERE id = ?", (first_feed,)
        )
        await conn.commit()
    mixed = await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)),
        filter_min_scores={1: 0}, focus_min_score=80,
    )
    assert len(mixed) == 1
    assert mixed[0]["report_ids"] == [second]
    # The old summary included the excluded report and must not be shown until
    # the next focus refresh regenerates it from the remaining report.
    assert mixed[0]["summary"] == ""
    assert mixed[0]["summary_stale"] is True

    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET exclude_from_focus = 1 WHERE id = ?", (second_feed,)
        )
        await conn.commit()
    assert await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)),
        filter_min_scores={1: 0}, focus_min_score=80,
    ) == []

    # Re-enabling exclusion makes the still-scored article a focus candidate again.
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET exclude_from_focus = 0 WHERE id = ?", (first_feed,)
        )
        await conn.commit()
    candidates = await db.reading_focus_candidates(
        1, since=_iso(now - timedelta(hours=24)), min_score=80,
        filter_min_score=0, limit=10,
    )
    assert first in {item["id"] for item in candidates}


@pytest.mark.asyncio
async def test_excluded_stale_event_is_not_sent_to_focus_model(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    service = _service(db, fake, focus_min_score=80)
    await service.enable()
    excluded_feed = await _feed(db, "excluded-event-source")
    active_feed = await _feed(db, "active-focus-candidate")
    excluded_article = await _article(db, excluded_feed, "excluded-old-event", now)
    active_article = await _article(db, active_feed, "active-old-event", now)
    candidate = await _article(db, active_feed, "active-new-event", now)
    await _insert_score(db, excluded_article, score=95, now=now)
    await _insert_score(db, active_article, score=90, now=now)
    await _insert_score(db, candidate, score=90, now=now)
    assert await db.save_reading_focus(
        1,
        [{
            "title": "排除来源旧事件标题",
            "summary": "排除来源旧事件概况",
            "report_ids": [excluded_article, active_article],
            "summary_report_ids": [excluded_article, active_article],
            "progress": False,
        }],
    ) == 1
    await db.update_subscription_global_config(excluded_feed, "exclude_from_focus", True)

    fake.focus_replies.append(_events_reply([]))
    assert await service.refresh_focus(1, await service.settings(1)) == 0
    prompt = fake.calls_for("focus")[0]["prompt"]
    existing_block = prompt.split("已有事件：\n", 1)[1].split(
        "\n\n候选报道：\n", 1
    )[0]
    existing = json.loads(existing_block)
    assert existing == []
    assert "排除来源旧事件标题" not in prompt
    assert "排除来源旧事件概况" not in prompt
    assert all(
        "排除来源旧事件标题" not in call["prompt"]
        and "排除来源旧事件概况" not in call["prompt"]
        for call in fake.calls
    )
    candidates = _prompt_json(prompt, "候选报道：\n")
    assert [item["id"] for item in candidates] == [candidate]


@pytest.mark.asyncio
async def test_focus_request_drops_results_if_candidate_is_excluded_in_flight(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    entered, release = asyncio.Event(), asyncio.Event()
    fake.focus_gate = (entered, release)
    service = _service(db, fake, focus_min_score=80)
    await service.enable()
    first_feed = await _feed(db, "focus-race-a")
    second_feed = await _feed(db, "focus-race-b")
    first = await _article(db, first_feed, "focus-race-a-1", now)
    second = await _article(db, second_feed, "focus-race-b-1", now)
    await _insert_score(db, first, score=95, now=now)
    await _insert_score(db, second, score=90, now=now)
    fake.focus_replies.append(
        _events_reply(
            [{
                "id": None,
                "title": "并发失效事件",
                "summary": "引用请求期间被排除的来源",
                "value": 95,
                "report_ids": [first, second],
                "progress": False,
            }]
        )
    )

    request = asyncio.create_task(service.refresh_focus(1, await service.settings(1)))
    await asyncio.wait_for(entered.wait(), timeout=3)
    await db.update_subscription_global_config(first_feed, "exclude_from_focus", True)
    release.set()

    assert await request == 0
    assert await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)), focus_min_score=80
    ) == []
    async with db._acquire() as conn:
        assert await conn.execute_fetchall("SELECT id FROM reading_events") == []
        assert await conn.execute_fetchall("SELECT event_id FROM reading_event_reports") == []


@pytest.mark.asyncio
async def test_focus_request_drops_reply_when_existing_event_cache_changes_in_flight(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    entered, release = asyncio.Event(), asyncio.Event()
    fake.focus_gate = (entered, release)
    service = _service(db, fake, focus_min_score=80)
    await service.enable()
    excluded_feed = await _feed(db, "existing-event-excluded")
    active_feed = await _feed(db, "existing-event-active")
    candidate_feed = await _feed(db, "existing-event-candidate")
    excluded_article = await _article(db, excluded_feed, "existing-excluded", now)
    active_article = await _article(db, active_feed, "existing-active", now)
    candidate = await _article(db, candidate_feed, "existing-candidate", now)
    for article_id, score in (
        (excluded_article, 95),
        (active_article, 90),
        (candidate, 92),
    ):
        await _insert_score(db, article_id, score=score, now=now)
    assert await db.save_reading_focus(
        1,
        [{
            "title": "会被失效内容影响的事件",
            "summary": "包含即将排除来源的旧概况",
            "report_ids": [excluded_article, active_article],
            "summary_report_ids": [excluded_article, active_article],
            "progress": False,
        }],
    ) == 1
    event_id = (
        await db.reading_focus([1], since=_iso(now - timedelta(hours=24)))
    )[0]["id"]
    fake.focus_replies.append(
        _events_reply(
            [{
                "id": event_id,
                "title": "并发更新事件",
                "summary": "基于请求前旧概况生成的新摘要",
                "value": 92,
                "report_ids": [candidate],
                "progress": True,
            }]
        )
    )

    request = asyncio.create_task(service.refresh_focus(1, await service.settings(1)))
    await asyncio.wait_for(entered.wait(), timeout=3)
    await db.update_subscription_global_config(excluded_feed, "exclude_from_focus", True)
    release.set()

    assert await request == 0
    snapshot = await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)), focus_min_score=80
    )
    assert len(snapshot) == 1
    assert snapshot[0]["id"] == event_id
    assert snapshot[0]["summary"] == ""
    assert snapshot[0]["report_ids"] == [active_article]
    async with db._acquire() as conn:
        candidate_links = await conn.execute_fetchall(
            "SELECT event_id FROM reading_event_reports WHERE article_id = ?", (candidate,)
        )
        assert candidate_links == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("setting_key", "new_value", "filter_enabled"),
    [
        ("reading_focus_min_score", "96", False),
        ("reading_filter_min_score", "96", True),
    ],
)
async def test_focus_request_drops_results_when_effective_threshold_changes_in_flight(
    db, monkeypatch, setting_key, new_value, filter_enabled
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    entered, release = asyncio.Event(), asyncio.Event()
    fake.focus_gate = (entered, release)
    service = _service(db, fake, focus_min_score=80)
    await service.enable()
    if setting_key == "reading_filter_min_score":
        await db.set_board_config(setting_key, "0")
    feed_id = await _feed(
        db, "threshold-race", ai_filter_enabled=filter_enabled
    )
    article_id = await _article(db, feed_id, "threshold-race-article", now)
    await _insert_score(db, article_id, score=90, now=now)
    settings = await service.settings(1)
    fake.focus_replies.append(
        _events_reply(
            [{
                "id": None,
                "title": "过期阈值生成的事件",
                "summary": "由旧阈值允许的候选生成",
                "value": 90,
                "report_ids": [article_id],
                "progress": False,
            }]
        )
    )

    request = asyncio.create_task(service.refresh_focus(1, settings))
    await asyncio.wait_for(entered.wait(), timeout=3)
    await db.set_board_config(setting_key, new_value)
    release.set()

    assert await request == 0
    async with db._acquire() as conn:
        assert await conn.execute_fetchall("SELECT id FROM reading_events") == []
        assert await conn.execute_fetchall("SELECT event_id FROM reading_event_reports") == []


@pytest.mark.asyncio
async def test_focus_request_drops_results_when_existing_event_context_loses_qualification(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    entered, release = asyncio.Event(), asyncio.Event()
    fake.focus_gate = (entered, release)
    service = _service(db, fake, focus_min_score=80)
    await service.enable()
    await db.set_board_config("reading_filter_min_score", "90")
    high_feed = await _feed(db, "context-high")
    low_feed = await _feed(db, "context-low", ai_filter_enabled=False)
    candidate_feed = await _feed(db, "context-candidate")
    high = await _article(db, high_feed, "context-high-report", now)
    low = await _article(db, low_feed, "context-low-report", now)
    candidate = await _article(db, candidate_feed, "context-new-candidate", now)
    await _insert_score(db, high, score=95, now=now)
    await _insert_score(db, low, score=85, now=now)
    await _insert_score(db, candidate, score=92, now=now)
    assert await db.save_reading_focus(
        1,
        [{
            "title": "上下文待失效事件",
            "summary": "概况依赖两个仍合格的旧报道",
            "report_ids": [high, low],
            "summary_report_ids": [high, low],
            "progress": False,
        }],
        filter_min_score=90,
        min_score=80,
    ) == 1
    event_id = (
        await db.reading_focus(
            [1], since=_iso(now - timedelta(hours=24)),
            filter_min_scores={1: 90}, focus_min_score=80,
        )
    )[0]["id"]
    settings = await service.settings(1)
    fake.focus_replies.append(
        _events_reply(
            [{
                "id": event_id,
                "title": "沿用失效上下文的更新",
                "summary": "旧事件上下文仍影响了本次聚合",
                "value": 92,
                "report_ids": [candidate],
                "progress": True,
            }]
        )
    )

    request = asyncio.create_task(service.refresh_focus(1, settings))
    await asyncio.wait_for(entered.wait(), timeout=3)
    # This switch does not fire a reading trigger or bump summary_version; it
    # changes whether one of the event's linked reports passes the active filter.
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET ai_filter_enabled = 1 WHERE id = ?",
            (low_feed,),
        )
        await conn.commit()
        version = await conn.execute_fetchall(
            "SELECT summary_version FROM reading_events WHERE id = ?", (event_id,)
        )
    release.set()

    assert await request == 0
    async with db._acquire() as conn:
        after_version = await conn.execute_fetchall(
            "SELECT summary_version FROM reading_events WHERE id = ?", (event_id,)
        )
        candidate_links = await conn.execute_fetchall(
            "SELECT event_id FROM reading_event_reports WHERE article_id = ?",
            (candidate,),
        )
    assert after_version == version
    assert candidate_links == []
    snapshot = await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)),
        filter_min_scores={1: 90}, focus_min_score=80,
    )
    assert len(snapshot) == 1
    assert snapshot[0]["id"] == event_id
    assert snapshot[0]["summary"] == ""
    assert snapshot[0]["report_ids"] == [high]


@pytest.mark.asyncio
async def test_stale_summary_is_not_saved_after_focus_threshold_changes_in_flight(
    db, monkeypatch
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel()
    service = _service(db, fake, focus_min_score=80)
    await service.enable()
    excluded_feed = await _feed(db, "summary-race-excluded")
    active_feed = await _feed(db, "summary-race-active")
    excluded = await _article(db, excluded_feed, "summary-race-excluded-article", now)
    active = await _article(db, active_feed, "summary-race-active-article", now)
    await _insert_score(db, excluded, score=95, now=now)
    await _insert_score(db, active, score=90, now=now)
    assert await db.save_reading_focus(
        1,
        [{
            "title": "概况再生成事件",
            "summary": "旧概况待失效",
            "report_ids": [excluded, active],
            "summary_report_ids": [excluded, active],
            "progress": False,
        }],
    ) == 1
    event_id = (
        await db.reading_focus([1], since=_iso(now - timedelta(hours=24)))
    )[0]["id"]
    await db.update_subscription_global_config(excluded_feed, "exclude_from_focus", True)
    entered, release = asyncio.Event(), asyncio.Event()
    fake.summary_gate = (entered, release)
    fake.summary_replies.append(
        json.dumps(
            {"summaries": [{"event_id": event_id, "summary": "按旧焦点阈值生成的新概况"}]},
            ensure_ascii=False,
        )
    )
    settings = await service.settings(1)

    request = asyncio.create_task(service.refresh_focus(1, settings))
    await asyncio.wait_for(entered.wait(), timeout=3)
    await db.set_board_config("reading_focus_min_score", "96")
    release.set()

    assert await request == 0
    async with db._acquire() as conn:
        row = await conn.execute_fetchall(
            "SELECT summary, summary_report_ids FROM reading_events WHERE id = ?",
            (event_id,),
        )
    assert row[0][0] == ""
    assert json.loads(row[0][1]) == []


@pytest.mark.asyncio
async def test_scoring_and_focus_use_separate_hermes_auxiliary_tasks(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)

    class Facade:
        def __init__(self):
            self.tasks = []

        async def acomplete(self, **kwargs):
            self.tasks.append(kwargs["task"])
            prompt = kwargs["messages"][-1]["content"]
            if kwargs["task"] == "airss_reading":
                articles = _prompt_json(prompt, "文章（id 必须原样返回）：\n")
                return json.dumps({
                    "scores": [
                        {"id": item["id"], "content": 88, "reason": "ok"}
                        for item in articles
                    ]
                }, ensure_ascii=False)
            return json.dumps({"events": []}, ensure_ascii=False)

    facade = Facade()
    service = ReadingService(
        db,
        AIRSSConfig(reading_config={"batch_size": 1, "min_batch": 1}),
        llm_facade=facade,
        aux_task="airss_reading",
        summary_aux_task="airss_summary",
    )
    await service.enable()
    feed_id = await _feed(db, "aux-tasks")
    article_id = await _article(db, feed_id, "aux-article", now)
    await service.enqueue()
    assert await service.score_batch(1, await service.settings(1), owner="aux-worker") == 1
    assert await _score_row(db, article_id) is not None

    # Focus aggregation must use the summary slot, not the scoring slot.
    await service.refresh_focus(1, await service.settings(1))
    assert facade.tasks[:2] == ["airss_reading", "airss_summary"]


@pytest.mark.asyncio
async def test_stale_focus_summary_is_regenerated_from_remaining_reports(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=95)
    service = _service(db, fake, batch_size=1, min_batch=1, focus_min_score=80)
    await service.enable()
    first_feed = await _feed(db, "stale-a")
    second_feed = await _feed(db, "stale-b")
    first = await _article(db, first_feed, "stale-a-1", now)
    second = await _article(db, second_feed, "stale-b-1", now)
    await _insert_score(db, first, score=95, now=now)
    await _insert_score(db, second, score=90, now=now)
    assert await db.save_reading_focus(
        1,
        [{
            "title": "旧事件标题",
            "summary": "旧事件概况",
            "report_ids": [first, second],
            "progress": False,
            "summary_report_ids": [first, second],
        }],
        filter_min_score=0,
        min_score=80,
    ) == 1
    event_id = (
        await db.reading_focus([1], since=_iso(now - timedelta(hours=24)))
    )[0]["id"]
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET exclude_from_focus = 1 WHERE id = ?", (first_feed,)
        )
        await conn.commit()

    fake.summary_replies.append(
        json.dumps(
            {"summaries": [{"event_id": event_id, "summary": "仅基于剩余报道重建"}]},
            ensure_ascii=False,
        )
    )
    assert await service.refresh_focus(1, await service.settings(1)) == 0
    rebuilt = await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24)),
        filter_min_scores={1: 0}, focus_min_score=80,
    )
    assert rebuilt[0]["summary"] == "仅基于剩余报道重建"
    assert rebuilt[0]["title"] == "测试标题 stale-b-1"
    assert rebuilt[0]["report_ids"] == [second]
    assert rebuilt[0]["summary_stale"] is False


@pytest.mark.asyncio
async def test_multiple_stale_focus_summaries_keep_each_event_title(db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(reading, "_now", lambda: now)
    fake = AsyncFakeModel(content_score=95)
    service = _service(db, fake, batch_size=1, min_batch=1, focus_min_score=80)
    await service.enable()
    first_feed = await _feed(db, "multi-stale-a")
    second_feed = await _feed(db, "multi-stale-b")
    third_feed = await _feed(db, "multi-stale-c")
    fourth_feed = await _feed(db, "multi-stale-d")
    first = await _article(db, first_feed, "multi-stale-a-1", now)
    second = await _article(db, second_feed, "multi-stale-b-1", now)
    third = await _article(db, third_feed, "multi-stale-c-1", now)
    fourth = await _article(db, fourth_feed, "multi-stale-d-1", now)
    for article_id in (first, second, third, fourth):
        await _insert_score(db, article_id, score=95, now=now)

    assert await db.save_reading_focus(
        1,
        [
            {
                "title": "旧事件一",
                "summary": "旧概况一",
                "report_ids": [first, second],
                "progress": False,
                "summary_report_ids": [first, second],
            },
            {
                "title": "旧事件二",
                "summary": "旧概况二",
                "report_ids": [third, fourth],
                "progress": False,
                "summary_report_ids": [third, fourth],
            },
        ],
        filter_min_score=0,
        min_score=80,
    ) == 2
    initial = await db.reading_focus(
        [1], since=_iso(now - timedelta(hours=24))
    )
    event_ids = {event["title"]: event["id"] for event in initial}
    async with db._acquire() as conn:
        await conn.execute(
            "UPDATE subscriptions SET exclude_from_focus = 1 WHERE id IN (?, ?)",
            (first_feed, third_feed),
        )
        await conn.commit()

    fake.summary_replies.append(
        json.dumps(
            {
                "summaries": [
                    {"event_id": event_ids["旧事件一"], "summary": "事件一新概况"},
                    {"event_id": event_ids["旧事件二"], "summary": "事件二新概况"},
                ]
            },
            ensure_ascii=False,
        )
    )
    assert await service.refresh_focus(1, await service.settings(1)) == 0
    rebuilt = {
        event["id"]: event
        for event in await db.reading_focus(
            [1], since=_iso(now - timedelta(hours=24)),
            filter_min_scores={1: 0}, focus_min_score=80,
        )
    }
    assert rebuilt[event_ids["旧事件一"]]["summary"] == "事件一新概况"
    assert rebuilt[event_ids["旧事件一"]]["title"] == "测试标题 multi-stale-b-1"
    assert rebuilt[event_ids["旧事件一"]]["report_ids"] == [second]
    assert rebuilt[event_ids["旧事件二"]]["summary"] == "事件二新概况"
    assert rebuilt[event_ids["旧事件二"]]["title"] == "测试标题 multi-stale-d-1"
    assert rebuilt[event_ids["旧事件二"]]["report_ids"] == [fourth]
    assert all(event["summary_stale"] is False for event in rebuilt.values())


def test_user_score_prompt_braces_do_not_break_program_constraints():
    settings = ReadingSettings(
        score_prompt='自定义规则 {preference} {articles} {{double}}',
        preference="关注开源项目",
        filter_min_score=0,
    )
    prompt = ReadingService.build_score_prompt(
        settings,
        [],
        [{"id": 7, "title": "示例", "source": "源", "fetched_at": "2026-01-01"}],
    )
    assert "自定义规则 {preference} {articles} {{double}}" in prompt
    assert "个人兴趣偏好：\n关注开源项目" in prompt
    assert "文章（id 必须原样返回）：\n" in prompt
    assert '"id": 7' in prompt
    assert "每篇文章恰好一项，不得新增或遗漏 id。" in prompt
