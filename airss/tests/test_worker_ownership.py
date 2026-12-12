"""Regression checks for the profile business worker and its request queue."""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from plugins import airss
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.delivery import MessageDelivery
from plugins.airss.fetcher import FetchResult, RSSFetcher
from plugins.airss.filter import AIFilterService
from plugins.airss.jobs import JobPending, JobQueue
from plugins.airss.models import RSSArticle, RSSSubscription, Subscriber
from plugins.airss.process_lock import ProcessLock
from plugins.airss.scheduler import RSSScheduler
from plugins.airss.tools import AirssToolHandlers


def test_process_lock_excludes_another_process(tmp_path):
    path = tmp_path / "worker.lock"
    lock = ProcessLock(path)
    assert lock.try_acquire()
    script = (
        "from plugins.airss.process_lock import ProcessLock; "
        f"lock = ProcessLock({str(path)!r}); "
        "print('acquired' if lock.try_acquire() else 'waiting')"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", script], check=True, capture_output=True, text=True
        )
        assert result.stdout.strip() == "waiting"
    finally:
        lock.release()
    result = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    )
    assert result.stdout.strip() == "acquired"
    assert lock.try_acquire()
    lock.release()


def test_isolated_registration_skips_native_hooks_and_respects_profile_owner(tmp_path, monkeypatch):
    profile = tmp_path / "profiles" / "p1"
    profile.mkdir(parents=True)
    monkeypatch.setattr(airss, "__file__", str(profile / "plugins" / "airss" / "__init__.py"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_PLUGIN_HOST_PROCESS", "1")
    callbacks = []

    def unsupported(*args):
        pytest.fail("a plugin host has no native platform SDK")

    ctx = SimpleNamespace(register_telegram_handler=unsupported, register_platform_handler=unsupported,
                          on_unload=callbacks.append)
    lock_path = profile / "gateway.lock"
    lock_path.write_text(json.dumps({"kind": "hermes-gateway", "pid": os.getppid()}))
    guard = ProcessLock(lock_path, offset=1024 * 1024)
    airss.register(ctx)
    assert not callbacks  # stale gateway record
    assert guard.try_acquire()
    try:
        airss.register(ctx)
        assert len(callbacks) == 1
        scheduler = callbacks[0].__self__
        assert scheduler.db.db_path == profile / "data" / "airss" / "rss.db"
        assert not (tmp_path / "data" / "airss").exists()
    finally:
        for callback in callbacks:
            callback()
        guard.release()


@pytest.mark.asyncio
async def test_paused_subscription_drains_on_disable_without_fetch(tmp_path):
    db = Database(tmp_path / "rss.db")
    await db.set_board_config("ai_filter_batch_size", "3")
    sub_id = await db.add_subscription(RSSSubscription(
        name="Example", url="https://example.com/paused", stop=True,
        ai_filter_enabled=True, ai_filter_batch_enabled=True,
    ))
    aid = await db.add_article(RSSArticle(subscription_id=sub_id, title="Example", guid="first"))
    config = AIRSSConfig()
    reviewed = threading.Event()

    async def review(prompt, system_prompt):
        reviewed.set()
        return json.dumps([{"id": aid, "duplicate": False}])

    scheduler = RSSScheduler(None, db, object(), config, profile_dir=tmp_path,
                             filter_service=AIFilterService(db, config, llm_caller=review))
    scheduler.start()
    try:
        assert not await asyncio.to_thread(reviewed.wait, 0.2)
        await db.update_subscription_global_config(sub_id, "ai_filter_batch_enabled", False)
        assert await asyncio.to_thread(reviewed.wait, 5)
    finally:
        await asyncio.to_thread(scheduler.stop)
        await db.close()
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT ai_filter_batch_state FROM articles").fetchone() == (2,)


def test_job_claim_and_interruption_are_persistent(tmp_path):
    queue = JobQueue(tmp_path / "rss.db")
    job_id = queue.submit("fetch", {"subscription_id": 1})
    assert queue.submit("fetch", {"subscription_id": 1}) == job_id
    assert queue.claim() == {
        "id": job_id,
        "kind": "fetch",
        "payload": {"subscription_id": 1},
    }
    assert queue.claim() is None
    queue.interrupt_running()
    assert queue.get(job_id)["state"] == "interrupted"
    assert queue.claim() is None


@pytest.mark.asyncio
async def test_job_request_waits_for_worker_result(tmp_path):
    queue = JobQueue(tmp_path / "rss.db")
    lock = ProcessLock(tmp_path / ".rss.db.worker.lock")
    assert lock.try_acquire()
    request = asyncio.create_task(queue.request("fetch", {"subscription_id": 1}, timeout=3))
    try:
        for _ in range(100):
            job = await asyncio.to_thread(queue.claim)
            if job:
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("request was not queued")
        await asyncio.to_thread(queue.finish, job["id"], {"new_articles_count": 2})
        assert await request == {"new_articles_count": 2}
    finally:
        lock.release()


def test_request_without_worker_stays_queued(tmp_path):
    queue = JobQueue(tmp_path / "rss.db")

    async def request():
        with pytest.raises(JobPending) as caught:
            await queue.request("fetch", {"subscription_id": 1})
        assert queue.get(caught.value.job_id)["state"] == "pending"

    asyncio.run(request())


def test_fetch_tool_does_not_fetch_without_a_worker(tmp_path):
    queue = JobQueue(tmp_path / "rss.db")

    class FakeFetcher:
        async def fetch_feed(self, **kwargs):
            pytest.fail("the tool must not fetch feeds directly")

    handler = AirssToolHandlers(object(), SimpleNamespace(jobs=queue), FakeFetcher())
    result = asyncio.run(handler.handle_rss_fetch())
    assert result["pending"] is True
    assert queue.get(result["job_id"])["state"] == "pending"


def test_job_persistence_failure_can_be_recovered(tmp_path):
    class DummyDatabase:
        db_path = tmp_path / "rss.db"

    class TestScheduler(RSSScheduler):
        async def _execute_job(self, kind, payload, stop_event=None):
            return {"ok": True}

    async def exercise():
        scheduler = TestScheduler(
            None,
            DummyDatabase(),
            object(),
            AIRSSConfig(),
            delivery=object(),
            filter_service=object(),
            digest_service=object(),
        )
        job_id = scheduler.jobs.submit("probe", {})
        finish = scheduler.jobs.finish

        def fail_finish(*args, **kwargs):
            raise OSError("simulated database failure")

        scheduler.jobs.finish = fail_finish
        with pytest.raises(RuntimeError, match="persist"):
            await scheduler._handle_jobs()
        scheduler.jobs.finish = finish
        scheduler.jobs.interrupt_running()
        assert scheduler.jobs.get(job_id)["state"] == "interrupted"

    asyncio.run(exercise())


def test_standby_worker_takes_over_after_owner_stops(tmp_path):
    class DummyDatabase:
        db_path = tmp_path / "rss.db"

    class TestScheduler(RSSScheduler):
        def __init__(self, entered):
            super().__init__(
                None,
                DummyDatabase(),
                object(),
                AIRSSConfig(),
                delivery=object(),
                filter_service=object(),
                digest_service=object(),
                profile_dir=tmp_path,
            )
            self.entered = entered

        async def _run_loop(self, stop_event):
            self.entered.set()
            while not stop_event.is_set():
                await asyncio.sleep(0.01)

    first_entered, second_entered = threading.Event(), threading.Event()
    first, second = TestScheduler(first_entered), TestScheduler(second_entered)
    try:
        first.start()
        assert first_entered.wait(5)
        second.start()
        assert not second_entered.wait(0.2)
        first.stop()
        assert second_entered.wait(5)
    finally:
        first.stop()
        second.stop()


def test_worker_lock_is_held_until_inflight_work_finishes(tmp_path):
    class DummyDatabase:
        db_path = tmp_path / "rss.db"

    release = threading.Event()

    class TestScheduler(RSSScheduler):
        def __init__(self, entered):
            super().__init__(
                None,
                DummyDatabase(),
                object(),
                AIRSSConfig(),
                delivery=object(),
                filter_service=object(),
                digest_service=object(),
                profile_dir=tmp_path,
            )
            self.entered = entered

        async def _run_loop(self, stop_event):
            self.entered.set()
            while not release.is_set():
                await asyncio.sleep(0.01)

    first_entered, second_entered = threading.Event(), threading.Event()
    first, second = TestScheduler(first_entered), TestScheduler(second_entered)
    try:
        first.start()
        assert first_entered.wait(5)
        first.stop()  # The in-flight operation outlives the bounded join.
        second.start()
        assert not second_entered.wait(0.2)
        release.set()
        assert second_entered.wait(5)
    finally:
        release.set()
        first.stop()
        second.stop()


def test_reader_jobs_use_the_owning_database_and_llm(tmp_path):
    class FakeLLM:
        def complete(self, messages, **kwargs):
            return SimpleNamespace(text=json.dumps({"title": "translated", "content": "translated body"}))

    async def exercise():
        db = Database(tmp_path / "rss.db")
        await db.init_db()
        sub_id = await db.add_subscription(
            RSSSubscription(name="Example", url="https://example.com/feed")
        )
        article = RSSArticle(
            subscription_id=sub_id,
            title="Example",
            content="Example body",
            guid="example-1",
            link="https://example.com/article",
            image_urls=["https://example.com/cover.png"],
        )
        article_id = await db.add_article(article)
        scheduler = RSSScheduler(
            SimpleNamespace(llm=FakeLLM()),
            db,
            object(),
            AIRSSConfig(),
            delivery=object(),
            filter_service=object(),
            digest_service=object(),
            profile_dir=tmp_path,
        )
        try:
            cover = await scheduler._execute_job("cover", {"article_id": article_id})
            assert cover["image_url"] == "https://example.com/cover.png"
            translation = await scheduler._execute_job(
                "translate", {"article_id": article_id, "target_language": "zh-CN"}
            )
            assert translation["translated_title"] == "translated"
            assert "translated body" in translation["translated_content"]
        finally:
            await db.close()

    asyncio.run(exercise())


def test_queued_fetch_is_run_by_the_profile_worker(tmp_path):
    class FakeFetcher:
        def __init__(self):
            self.calls = 0

        async def fetch_feed(self, **kwargs):
            self.calls += 1
            return FetchResult(success=True, articles=[])

    async def exercise():
        db = Database(tmp_path / "rss.db")
        await db.init_db()
        sub = RSSSubscription(
            name="Example",
            url="https://example.com/feed",
            interval=1440,
            last_fetch=datetime.now(timezone.utc),
        )
        sub.id = await db.add_subscription(sub)
        with sqlite3.connect(db.db_path) as conn:
            conn.execute(
                "UPDATE subscriptions SET last_fetch = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), sub.id),
            )
        fetcher = FakeFetcher()
        scheduler = RSSScheduler(None, db, fetcher, AIRSSConfig(), profile_dir=tmp_path)
        try:
            scheduler.start()
            for _ in range(100):
                if await asyncio.to_thread(scheduler.jobs.worker_active):
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("business worker did not acquire its lock")
            result = await scheduler.jobs.request("fetch", {"subscription_id": sub.id}, timeout=5)
            assert result["success"] is True
            assert result["new_articles_count"] == 0
            assert fetcher.calls == 1
        finally:
            scheduler.stop()
            await db.close()

    asyncio.run(exercise())


def test_fetch_entrypoint_waits_for_a_complete_ai_batch(tmp_path):
    class FakeFetcher:
        def __init__(self):
            self.count = 0

        async def fetch_feed(self, **kwargs):
            self.count += 1
            return FetchResult(
                success=True,
                articles=[RSSArticle(
                    title=f"Example {self.count}",
                    guid=f"example-{self.count}",
                    link=f"https://example.com/article-{self.count}",
                )],
            )

    async def exercise():
        db = Database(tmp_path / "rss.db")
        await db.init_db()
        await db.set_board_config("ai_filter_batch_size", "2")
        sub = RSSSubscription(
            name="Example",
            url="https://example.com/feed",
            ai_filter_enabled=True,
            ai_filter_batch_enabled=True,
        )
        sub.id = await db.add_subscription(sub)
        await db.add_subscriber(Subscriber(subscription_id=sub.id, umo="mock:user"))
        calls, delivered = [], []

        async def llm_caller(prompt, system_prompt):
            payload = json.JSONDecoder().raw_decode(prompt.split("当前文章：", 1)[1])[0]
            calls.append([item["id"] for item in payload])
            return json.dumps([{"id": item["id"], "duplicate": False} for item in payload])

        async def sender(umo, text):
            delivered.append(text)
            return True

        config = AIRSSConfig()
        scheduler = RSSScheduler(
            None,
            db,
            FakeFetcher(),
            config,
            delivery=MessageDelivery(platform_sender=sender),
            filter_service=AIFilterService(db, config, llm_caller=llm_caller),
        )
        try:
            await scheduler.fetch_subscription(sub)
            assert calls == []
            assert delivered == []
            with sqlite3.connect(db.db_path) as conn:
                assert conn.execute("SELECT ai_filter_batch_state FROM articles").fetchall() == [(1,)]
                conn.execute("UPDATE articles SET fetched_at = ?", (
                    (datetime.now(timezone.utc) - timedelta(days=40)).isoformat(),
                ))

            # A real entry with no title must not become a synthetic 'Untitled'
            # candidate that releases the first article before a valid second one.
            missing = RSSFetcher()._parse_entries([{"link": "https://example.com/no-title"}])
            await scheduler._store_fetched_articles(sub, scheduler._prepare_fetched_articles(sub, missing))
            assert await scheduler._run_batch_review(sub) == []
            assert not calls

            await scheduler.fetch_subscription(sub)
            assert len(calls) == 1
            assert len(calls[0]) == 2
            assert len(delivered) == 2
            with sqlite3.connect(db.db_path) as conn:
                assert conn.execute(
                    "SELECT ai_filter_batch_state FROM articles ORDER BY id"
                ).fetchall() == [(2,), (1,), (2,)]
        finally:
            await db.close()

    asyncio.run(exercise())
