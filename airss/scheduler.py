"""Background scheduler for AIRSS feed fetching and digest delivery."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .batch import AIBatchReviewService, retry_before
from .config import AIRSSConfig
from .database import Database
from .delivery import MessageDelivery
from .digest import DigestService
from .fetcher import RSSFetcher
from .filter import AIFilterService
from .jobs import JobQueue
from .models import RSSArticle, RSSSubscription, Subscriber
from .process_lock import worker_lock
from .reader import TranslationError, run_cover_task, run_translate_task
from .render import render_digest_images

logger = logging.getLogger("airss")


class _JobPersistenceError(RuntimeError):
    """A claimed job needs recovery by the next worker loop."""


def match_cron_field(field_str: str, val: int, min_val: int, max_val: int) -> bool:
    """Matches a single cron field against an integer value."""
    if field_str == "*":
        return True
    for part in field_str.split(","):
        part = part.strip()
        if not part:
            continue
        if "/" in part:
            range_part, step_str = part.split("/", 1)
            step = int(step_str)
            if range_part == "*":
                start, end = min_val, max_val
            elif "-" in range_part:
                s, e = range_part.split("-", 1)
                start, end = int(s), int(e)
            else:
                start, end = int(range_part), max_val
            if start <= val <= end and (val - start) % step == 0:
                return True
        elif "-" in part:
            s, e = part.split("-", 1)
            if int(s) <= val <= int(e):
                return True
        elif part.isdigit():
            if int(part) == val:
                return True
    return False


def is_schedule_due(schedule: str, dt: datetime) -> bool:
    """Check if HH:MM or 5-part cron expression matches given datetime."""
    schedule = schedule.strip()
    if not schedule:
        return False

    # HH:MM format
    if re.match(r"^\d{1,2}:\d{2}$", schedule):
        h, m = schedule.split(":")
        return dt.hour == int(h) and dt.minute == int(m)

    # 5-part cron: minute hour day month day_of_week
    parts = schedule.split()
    if len(parts) == 5:
        m, h, dom, mon, dow = parts
        # Python weekday: Monday is 0, Sunday is 6. Cron typically Sunday=0 or 7.
        cron_dow = (dt.weekday() + 1) % 7
        return (
            match_cron_field(m, dt.minute, 0, 59)
            and match_cron_field(h, dt.hour, 0, 23)
            and match_cron_field(dom, dt.day, 1, 31)
            and match_cron_field(mon, dt.month, 1, 12)
            and match_cron_field(dow, cron_dow, 0, 7)
        )

    return False


class RSSScheduler:
    """Manages periodic feed fetches and scheduled digest distributions."""

    def __init__(
        self,
        ctx: Any,
        db: Database,
        fetcher: RSSFetcher,
        config: AIRSSConfig,
        delivery: Optional[MessageDelivery] = None,
        filter_service: Optional[AIFilterService] = None,
        digest_service: Optional[DigestService] = None,
        profile_dir: Optional[Path] = None,
        owner_check: Optional[Callable[[], bool]] = None,
    ):
        self.ctx = ctx
        self.db = db
        self.fetcher = fetcher
        self.config = config
        self.delivery = delivery or MessageDelivery(
            default_webhook=config.delivery_config.get("default_webhook", ""),
            telegram_bot_token=config.delivery_config.get("telegram_bot_token", ""),
        )
        self.filter_service = filter_service or AIFilterService(db, config)
        self.batch_review = AIBatchReviewService(db, self.filter_service)
        self.digest_service = digest_service or DigestService(
            db, config, llm_facade=getattr(ctx, "llm", None) if ctx else None
        )
        self.profile_dir = profile_dir
        self.owner_check = owner_check
        self.jobs = JobQueue(db.db_path)

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_digest_runs: Dict[str, str] = {}  # group_id:schedule -> YYYY-MM-DD-HH:MM

    def start(self) -> None:
        """Start the background scheduler task in a dedicated daemon thread."""
        self.stop()
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._thread = threading.Thread(
            target=self._worker_thread_main,
            args=(stop_event,),
            name="airss-scheduler",
            daemon=True,
        )
        self._thread.start()

    def _worker_thread_main(self, stop_event: threading.Event) -> None:
        try:
            from hermes_constants import get_hermes_home, set_hermes_home_override
            from agent.secret_scope import build_profile_secret_scope, set_secret_scope
            phome = self.profile_dir or getattr(getattr(self.ctx, "_manager", None), "home_path", None)
            if not phome:
                phome = get_hermes_home()
            set_hermes_home_override(str(phome))
            set_secret_scope(build_profile_secret_scope(phome), profile_home=str(phome))
        except Exception as exc:
            logger.warning("Failed to initialize secret scope in scheduler thread: %s", exc)
        lock = worker_lock(self.db.db_path)
        while not stop_event.is_set():
            if self.owner_check and not self.owner_check():
                return
            try:
                if not lock.try_acquire():
                    stop_event.wait(1.0)
                    continue
                logger.info("AIRSS business worker acquired profile lock (pid=%d)", os.getpid())
                # Wait for async generators and executor work before handing over the lock.
                asyncio.run(self._run_loop(stop_event))
            except Exception as exc:
                logger.error("AIRSS business worker stopped unexpectedly (%s)", type(exc).__name__)
            finally:
                lock.release()
            if not stop_event.is_set():
                stop_event.wait(2.0)

    def stop(self) -> None:
        """Stop background scheduler."""
        self._stop_event.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None

    def _stopping(self, stop_event: Optional[threading.Event] = None) -> bool:
        return (stop_event or self._stop_event).is_set() or (
            self.owner_check is not None and not self.owner_check()
        )

    async def _run_loop(self, stop_event: threading.Event) -> None:
        try:
            await self.db.init_db()
            await asyncio.to_thread(self.jobs.interrupt_running)
            await asyncio.to_thread(self.jobs.board_fetch, legacy_only=True)
            await self._serve(stop_event)
        finally:
            await self.db.close_current_loop()

    async def _serve(self, stop_event: threading.Event) -> None:
        """Process manual requests promptly and run periodic work from the first tick."""
        next_backlog_check = next_periodic_check = 0.0

        while not self._stopping(stop_event):
            try:
                await self._handle_jobs(stop_event)
                if self._stopping(stop_event):
                    break
                for sub in await self.db.get_due_drains(retry_before()):
                    if self._stopping(stop_event):
                        return
                    released = await self._run_batch_review(sub)
                    if released and not sub.stop:
                        await self.deliver_subscription_articles(sub, set(released))
                if time.monotonic() < next_periodic_check:
                    await asyncio.sleep(1)
                    continue
                next_periodic_check = time.monotonic() + 30
                now = datetime.now()

                if time.monotonic() >= next_backlog_check:
                    minutes = max(1, int(self.config.fetch_config.get("backlog_interval", 5) or 5))
                    next_backlog_check = time.monotonic() + minutes * 60
                    await self.recover_unpushed_backlogs()
                if self._stopping(stop_event):
                    break
                await self._check_and_fetch_due_subscriptions(datetime.now(timezone.utc))
                if self._stopping(stop_event):
                    break
                await self._check_group_digests(now)

                # 3. Daily cleanup at 03:00
                if now.hour == 3 and now.minute == 0:
                    retention_days, keep_min = await self._cleanup_settings()
                    await self.db.cleanup_old_articles(retention_days, keep_min)
                    await asyncio.to_thread(self.jobs.cleanup)
                    log_enabled, log_days, log_max = await self._ai_log_settings()
                    if log_enabled:
                        await self.db.cleanup_ai_request_logs(log_days, log_max)

            except asyncio.CancelledError:
                break
            except _JobPersistenceError:
                raise
            except Exception as exc:
                logger.error(f"Error in AIRSS scheduler loop: {exc}", exc_info=True)

            await asyncio.sleep(1)

    async def _handle_jobs(self, stop_event: Optional[threading.Event] = None) -> None:
        """Run submitted operations only while this worker owns the profile lock."""
        for _ in range(3):
            if self._stopping(stop_event):
                return
            job = await asyncio.to_thread(self.jobs.claim)
            if job is None:
                return
            logger.info("AIRSS job started: id=%s kind=%s pid=%s", job["id"], job["kind"], os.getpid())
            try:
                result = await self._execute_job(job["kind"], job["payload"], stop_event)
            except Exception as exc:
                logger.warning(
                    "AIRSS job failed: id=%s kind=%s error=%s",
                    job["id"], job["kind"], type(exc).__name__,
                )
                if isinstance(exc, LookupError) and job["kind"] in ("cover", "translate"):
                    error = "文章不存在或尚未完成审核"
                elif isinstance(exc, TranslationError):
                    error = "翻译模型不可用或返回了无效结果，请检查模型配置和日志"
                else:
                    error = f"AIRSS 操作失败（{type(exc).__name__}）"
                result = None
            else:
                error = ""
            try:
                await asyncio.to_thread(self.jobs.finish, job["id"], result, error)
            except Exception as exc:
                raise _JobPersistenceError("Failed to persist AIRSS job result") from exc

    async def _execute_job(
        self, kind: str, payload: dict, stop_event: Optional[threading.Event] = None
    ) -> dict:
        if kind == "fetch":
            sub_id = payload.get("subscription_id")
            if sub_id:
                sub = await self.db.get_subscription(int(sub_id))
                if not sub:
                    raise ValueError("Subscription not found")
                count = await self.fetch_subscription(sub)
                if sub.error_count:
                    raise RuntimeError("Feed request failed")
                return {
                    "success": True,
                    "subscription_id": sub.id,
                    "name": sub.name,
                    "new_articles_count": count,
                }
            details = []
            failed = 0
            for sub in await self.db.get_all_subscriptions():
                if self._stopping(stop_event):
                    raise RuntimeError("AIRSS worker is stopping")
                if sub.stop:
                    continue
                try:
                    count = await self.fetch_subscription(sub)
                except Exception as exc:
                    logger.warning("Manual fetch failed for subscription %s (%s)", sub.id, type(exc).__name__)
                    failed += 1
                    continue
                if sub.error_count:
                    failed += 1
                details.append({"id": sub.id, "name": sub.name, "new_articles": count})
            return {
                "success": not failed,
                "failed": failed,
                "total_new_articles": sum(item["new_articles"] for item in details),
                "subscriptions": details,
            }

        if kind == "probe":
            result = await self.fetcher.fetch_feed(str(payload.get("url") or ""))
            return {"success": result.success, "feed_title": result.feed_title or ""}

        if kind == "digest":
            group_id = int(payload.get("group_id") or 1)
            group = await self.db.get_group(group_id)
            if not group:
                raise ValueError("Group not found")
            if payload.get("send"):
                recipients = await self.run_group_digest(group_id)
                return {
                    "success": True,
                    "message": f"Digest generated and sent to {recipients} recipients for group '{group.name}'",
                    "recipients": recipients,
                }
            subscriptions = await self.db.get_subscriptions_by_group(group_id)
            enabled = [sub for sub in subscriptions if sub.ai_summary_enabled]
            if subscriptions and not enabled:
                return {"success": True, "digest": "该分组下没有启用 AI 总结的订阅，请先在展板「订阅源」里为订阅打开总结开关。"}
            articles = []
            for sub in enabled:
                if sub.id:
                    articles.extend(await self.db.get_recent_articles(
                        subscription_id=sub.id, limit=10, for_digest=True
                    ))
            if not articles:
                return {"success": True, "digest": "该分组下暂无可用于生成摘要的文章。"}
            digest, count = await self.digest_service.generate_digest(articles, group_id=group_id)
            return {"success": True, "group_name": group.name, "article_count": count, "digest": digest}

        if kind == "cover":
            return await asyncio.to_thread(run_cover_task, self.db.db_path, int(payload["article_id"]))
        if kind == "translate":
            return await asyncio.to_thread(
                run_translate_task, self.db.db_path, payload, getattr(self.ctx, "llm", None)
            )

        raise ValueError("Unknown AIRSS job")

    async def _cleanup_settings(self) -> Tuple[int, int]:
        """清理参数：展板「设置」页（board_config）优先，回退插件 storage_config。"""
        storage = self.config.storage_config
        try:
            default_days = int(storage.get("article_retention_days", 30) or 30)
        except (TypeError, ValueError):
            default_days = 30
        try:
            default_keep = int(storage.get("min_articles_per_subscription", 0) or 0)
        except (TypeError, ValueError):
            default_keep = 0

        days, keep = default_days, default_keep
        try:
            raw_days = await self.db.get_board_config("article_retention_days")
            raw_keep = await self.db.get_board_config("min_articles_per_subscription")
        except Exception:
            raw_days = raw_keep = None
        try:
            if raw_days not in (None, ""):
                days = int(raw_days)
        except (TypeError, ValueError):
            pass
        try:
            if raw_keep not in (None, ""):
                keep = int(raw_keep)
        except (TypeError, ValueError):
            pass
        return max(1, min(days, 3650)), max(0, min(keep, 10000))

    async def _ai_log_settings(self) -> Tuple[bool, int, int]:
        """AI 请求日志开关与保留：board_config 优先，回退 storage_config。"""
        storage = self.config.storage_config
        enabled = bool(storage.get("ai_log_enabled", True))
        try:
            days = int(storage.get("ai_log_retention_days", 7) or 7)
        except (TypeError, ValueError):
            days = 7
        try:
            max_entries = int(storage.get("ai_log_max_entries", 500) or 500)
        except (TypeError, ValueError):
            max_entries = 500

        try:
            raw_enabled = await self.db.get_board_config("ai_log_enabled")
            raw_days = await self.db.get_board_config("ai_log_retention_days")
            raw_max = await self.db.get_board_config("ai_log_max_entries")
        except Exception:
            raw_enabled = raw_days = raw_max = None
        if raw_enabled not in (None, ""):
            enabled = str(raw_enabled).strip().lower() not in (
                "0", "false", "off", "no"
            )
        try:
            if raw_days not in (None, ""):
                days = int(raw_days)
        except (TypeError, ValueError):
            pass
        try:
            if raw_max not in (None, ""):
                max_entries = int(raw_max)
        except (TypeError, ValueError):
            pass
        return bool(enabled), max(1, min(days, 3650)), max(0, min(max_entries, 20000))

    async def recover_unpushed_backlogs(self) -> None:
        """Scan active subscriptions and push any unpushed articles within the last 24 hours."""
        for sub in await self.db.get_all_subscriptions():
            if self._stopping():
                break
            if sub.stop:
                continue
            try:
                await self._run_batch_review(sub)
                await self.deliver_subscription_articles(sub, new_article_ids=set())
            except Exception as exc:
                logger.error("Backlog recovery failed for subscription %s (%s)", sub.id, type(exc).__name__)

    async def _check_and_fetch_due_subscriptions(self, now: datetime) -> None:
        subscriptions = await self.db.get_all_subscriptions()
        for sub in subscriptions:
            if self._stopping():
                break
            if sub.stop:
                continue

            if sub.last_fetch:
                last = sub.last_fetch if sub.last_fetch.tzinfo else sub.last_fetch.replace(tzinfo=timezone.utc)
                if now - last < timedelta(minutes=max(1, sub.interval)):
                    continue
            try:
                await self.fetch_subscription(sub)
            except Exception as exc:
                logger.error("Error fetching subscription %s (%s)", sub.id, type(exc).__name__)

    async def fetch_subscription(self, sub: RSSSubscription) -> int:
        """Fetch a single subscription, store articles, and deliver unsent updates."""
        logger.info("Fetching RSS feed for subscription %s", sub.id)
        res = await self.fetcher.fetch_feed(
            url=sub.url,
            etag=sub.etag,
            last_modified=sub.last_modified,
            cookies=sub.cookies,
            enable_proxy=sub.enable_proxy,
        )

        sub.last_fetch = datetime.now(timezone.utc)

        if not res.success:
            sub.error_count += 1
            max_errors = int(self.config.fetch_config.get("max_error_count", 100))
            pause = sub.error_count >= max_errors
            if pause:
                logger.warning(
                    f"Subscription {sub.id} ({sub.name}) exceeded max errors ({max_errors}), stopping"
                )
            await self.db.update_subscription_fetch_state(sub, pause_for_errors=pause)
            return 0

        # Success - reset error count
        sub.error_count = 0
        if res.etag:
            sub.etag = res.etag
        if res.last_modified:
            sub.last_modified = res.last_modified
        await self.db.update_subscription_fetch_state(sub)

        # A user may have edited or removed the subscription during the HTTP request.
        current = await self.db.get_subscription(sub.id)
        if current is None or current.url != sub.url:
            return 0
        sub = current

        # 新消息入库链路保持线性，顺序不要调换：
        #   1) content_to_remove 正则清洗
        #   2) 订阅 black_keyword（命中直接丢弃，不入库）
        #   3) 跨订阅确定性判重（重复也入库，但标记 duplicate_of）
        #   4) 入库；只有未标记重复的文章才算本次新文章
        #   5) AI 主题过滤（只看未标记重复的新文章）
        #   6) 推送 / 分组总结（查询层再排除 duplicate_of）
        prepared = self._prepare_fetched_articles(sub, res.articles)
        new_article_ids, new_articles = await self._store_fetched_articles(sub, prepared)

        # AI 主题过滤在抓取后就执行，不依赖是否绑定推送接收端：
        # 面板的「已过滤」视图对没有接收端的订阅也应有内容。
        if sub.ai_filter_enabled and sub.id:
            try:
                await self._run_ai_filter(sub, new_articles)
            except Exception as exc:
                logger.warning(
                    f"AI filter failed during fetch of subscription {sub.id} ({sub.name}): {exc}"
                )

        # 累计审核：满批或处于收尾状态的待审文章在这里放行；失败的保持隐藏，
        # 由下一次抓取或积压恢复重试。
        await self._run_batch_review(sub)

        # Deliver newly discovered articles + catch up on unpushed backlogs (<24h)
        await self.deliver_subscription_articles(sub, new_article_ids)
        return len(new_article_ids)

    async def _run_batch_review(self, sub: RSSSubscription) -> List[int]:
        if not sub.id:
            return []
        try:
            return await self.batch_review.process_subscription(sub.id, should_stop=self._stopping)
        except Exception as exc:
            logger.warning(
                "AI batch review failed for subscription %s (%s): %s", sub.id, sub.name, exc
            )
            return []

    def _prepare_fetched_articles(
        self, sub: RSSSubscription, articles: List[RSSArticle]
    ) -> List[RSSArticle]:
        """链路第 1-2 步：content_to_remove 正则清洗 + 订阅黑名单。"""
        if not articles:
            return []

        regex = None
        if sub.content_to_remove:
            try:
                regex = re.compile(sub.content_to_remove)
            except Exception as e:
                logger.warning(f"Invalid content_to_remove regex for {sub.name}: {e}")

        black_keywords = [
            k.strip() for k in (sub.black_keyword or "").split(",") if k.strip()
        ]

        prepared: List[RSSArticle] = []
        for art in articles:
            if not art.title and not (sub.ai_filter_enabled and sub.ai_filter_batch_enabled):
                art.title = "Untitled"
            if regex and art.content:
                art.content = regex.sub("", art.content)

            if black_keywords and any(
                (kw in (art.title or "")) or (kw in (art.content or ""))
                for kw in black_keywords
            ):
                continue
            prepared.append(art)
        return prepared

    async def _store_fetched_articles(
        self, sub: RSSSubscription, articles: List[RSSArticle]
    ) -> tuple[Set[int], List[RSSArticle]]:
        """链路第 3-4 步：跨订阅判重后入库。

        命中重复时仍写库并标记 duplicate_of，保留可审计记录；
        但它不进入 new_articles，因此不会被送去 AI 过滤、推送或分组总结。
        """
        new_article_ids: Set[int] = set()
        new_articles: List[RSSArticle] = []
        for art in articles:
            art.subscription_id = sub.id or 0
            art.duplicate_of = await self.db.find_duplicate_article(
                art, incoming_visible=sub.visible_in_panel
            )
            art_id = await self.db.add_article(art)
            if art_id is None:
                continue
            art.id = art_id
            if art.duplicate_of is None:
                new_article_ids.add(art_id)
                new_articles.append(art)
            else:
                logger.info(
                    "Duplicate article marked: sub=%s article=%s duplicate_of=%s",
                    sub.id,
                    art_id,
                    art.duplicate_of,
                )
        return new_article_ids, new_articles

    async def _run_ai_filter(
        self, sub: RSSSubscription, new_articles: List[RSSArticle]
    ) -> None:
        """判断本次新文章 + 少量历史未判定文章，结果缓存在 articles.ai_filter_result。

        backfill 让刚开启过滤的老订阅能逐步追上积压，每次抓取最多处理
        ai_filter_backfill_limit 篇（默认 50），避免一次性打爆模型。
        """
        if not sub.id:
            return
        try:
            backfill_limit = int(
                self.config.ai_config.get("ai_filter_backfill_limit", 50) or 0
            )
        except (TypeError, ValueError):
            backfill_limit = 50
        backfill_limit = max(0, min(backfill_limit, 500))

        to_check: List[RSSArticle] = list(new_articles)
        if backfill_limit > 0:
            exclude_ids = [a.id for a in to_check if a.id is not None]
            backlog = await self.db.get_unchecked_articles(
                sub.id, limit=backfill_limit, exclude_ids=exclude_ids
            )
            to_check.extend(backlog)
        if not to_check:
            return

        await self.filter_service.filter_duplicate_articles(
            to_check,
            group_id=sub.source_group_id,
            subscription_prompt=sub.ai_filter_prompt,
            ref_count=sub.ai_filter_ref_count,
            subscription_id=sub.id,
        )

    async def deliver_subscription_articles(
        self, sub: RSSSubscription, new_article_ids: Set[int]
    ) -> int:
        """Deliver new articles and catch up on unpushed backlogs (<24h). Stale (>24h) marked sent."""
        group = await self.db.get_group(sub.source_group_id)
        is_digest_group = group and len(group.schedules) > 0

        if not sub.id:
            return 0
        # 分组总结的订阅级开关（ai_summary_enabled，展板「订阅源/总结」面板可改）：
        # 开 = 文章留给分组定时总结、不逐条推送；关 = 即使所在分组有总结
        # 排期，也照常逐条推送（这正是该字段原本的语义，此前未被执行）。
        if is_digest_group and sub.ai_summary_enabled:
            return 0

        subscribers = await self.db.get_subscribers(sub.id)
        if not subscribers:
            return 0

        now = datetime.now(timezone.utc)
        cutoff_24h = now - timedelta(hours=24)
        total_delivered = 0

        for subscriber in subscribers:
            if subscriber.id is None:
                continue
            cfg = subscriber.personal_config or {}
            if cfg.get("stop", False):
                continue

            # Retrieve all articles for this subscription not yet sent to this subscriber
            unsent_articles = await self.db.get_unsent_articles_for_subscriber(
                sub.id, subscriber.id
            )
            if not unsent_articles:
                continue

            to_send = []
            stale_ids = []

            for art in unsent_articles:
                if not art.id:
                    continue
                # 1. Newly fetched articles in this round:
                # Per requirements, new RSS items fetched after a long offline period
                # or first run must ALWAYS be delivered; 24h limit does NOT apply to them!
                if art.id in new_article_ids:
                    to_send.append(art)
                    continue

                ts = art.fetched_at or art.published_at
                if art.ai_filter_batch_state == 2 and art.ai_filter_checked_at:
                    ts = art.ai_filter_checked_at
                if ts and not ts.tzinfo:
                    ts = ts.replace(tzinfo=timezone.utc)

                if ts and ts < cutoff_24h:
                    # Stale backlog older than 24 hours: mark as sent without sending to prevent spam
                    stale_ids.append(art.id)
                else:
                    # Unsent backlog within 24 hours: eligible for catch-up push (补推)
                    to_send.append(art)

            # Mark stale backlog as sent in database
            if stale_ids:
                await self.db.mark_articles_sent_to_subscriber(subscriber.id, stale_ids)

            if not to_send:
                continue

            # Sort ascending (oldest first) so user receives them in chronological order
            to_send.sort(key=lambda a: a.id or 0)

            # Filter articles for subscriber (keywords, personal filters)
            kept, skipped_ids = await self.filter_articles_for_subscriber(
                to_send, subscriber, sub
            )
            if skipped_ids:
                await self.db.mark_articles_sent_to_subscriber(
                    subscriber.id, skipped_ids
                )

            for art in kept:
                delivered = await self.delivery.send_article(subscriber, art, sub.name, cfg)
                if delivered and art.id:
                    # Immediately mark this article as sent in the database!
                    await self.db.mark_articles_sent_to_subscriber(
                        subscriber.id, [art.id]
                    )
                    total_delivered += 1
                    # Polite throttle between messages
                    await asyncio.sleep(1.0)

        return total_delivered

    async def filter_articles_for_subscriber(
        self,
        articles: List[RSSArticle],
        subscriber: Subscriber,
        sub: RSSSubscription,
    ) -> Tuple[List[RSSArticle], List[int]]:
        """Filter articles based on personal settings, keywords, and AI topic filter."""
        cfg = subscriber.personal_config or {}
        kept: List[RSSArticle] = []
        skipped_ids: List[int] = []

        black_kws = [
            k.strip() for k in cfg.get("black_keyword", "").split(",") if k.strip()
        ]
        white_kws = [
            k.strip() for k in cfg.get("white_keyword", "").split(",") if k.strip()
        ]

        for art in articles:
            if art.ai_filter_batch_state == 2 and art.ai_filter_result:
                if art.id:
                    skipped_ids.append(art.id)
                continue
            title = art.title or ""
            content = art.content or ""
            text = f"{title} {content}"

            # Black keyword
            if black_kws and any(kw in text for kw in black_kws):
                if art.id:
                    skipped_ids.append(art.id)
                continue

            # White keyword
            if white_kws and not any(kw in text for kw in white_kws):
                if art.id:
                    skipped_ids.append(art.id)
                continue

            # Only has pic
            if cfg.get("only_has_pic", False) and not art.image_urls:
                if art.id:
                    skipped_ids.append(art.id)
                continue

            kept.append(art)

        # AI duplicate topic filter（订阅源级开关，取代旧的个人配置）
        if sub.ai_filter_enabled and kept:
            duplicate_ids = await self.filter_service.filter_duplicate_articles(
                kept,
                group_id=sub.source_group_id,
                subscription_prompt=sub.ai_filter_prompt,
                ref_count=sub.ai_filter_ref_count,
                subscription_id=sub.id,
            )
            final_kept = []
            for art in kept:
                if art.id in duplicate_ids:
                    skipped_ids.append(art.id)
                else:
                    final_kept.append(art)
            kept = final_kept

        return kept, skipped_ids

    async def _check_group_digests(self, now: datetime) -> None:
        groups = await self.db.get_all_groups()

        tz_name = self.config.ai_config.get("ai_summary_timezone", "Asia/Shanghai") or "Asia/Shanghai"
        try:
            import zoneinfo
            target_tz = zoneinfo.ZoneInfo(tz_name)
            sched_now = datetime.now(timezone.utc).astimezone(target_tz)
        except Exception:
            sched_now = now

        time_key = sched_now.strftime("%Y-%m-%d-%H:%M")

        for group in groups:
            if self._stopping():
                return
            if not group.schedules:
                continue
            for schedule in group.schedules:
                run_key = f"{group.id}:{schedule}"
                if self._last_digest_runs.get(run_key) == time_key:
                    logger.debug(
                        "Group digest skipped, already ran in this slot: "
                        "group=%s(%s) schedule=%s slot=%s",
                        group.name,
                        group.id,
                        schedule,
                        time_key,
                    )
                    continue

                if is_schedule_due(schedule, sched_now) and group.id:
                    self._last_digest_runs[run_key] = time_key
                    logger.info(
                        "Group digest due: group=%s(%s) schedule=%s slot=%s pid=%d",
                        group.name,
                        group.id,
                        schedule,
                        time_key,
                        os.getpid(),
                    )
                    try:
                        await self.run_group_digest(group.id)
                    except Exception as e:
                        logger.error(
                            "Failed to generate digest for group=%s(%s): %s",
                            group.name,
                            group.id,
                            e,
                            exc_info=True,
                        )

    async def run_group_digest(self, group_id: int) -> int:
        """Collect unsent articles for all group subscribers, generate digests, and deliver."""
        started = time.monotonic()
        group = await self.db.get_group(group_id)
        if not group:
            logger.debug("Group digest skipped: group_id=%s not found", group_id)
            return 0

        subscriptions = await self.db.get_subscriptions_by_group(group_id)
        if not subscriptions:
            logger.debug(
                "Group digest skipped: group=%s(%s) has no subscriptions",
                group.name,
                group_id,
            )
            return 0

        # Collect targets bucketed by visible articles
        recent_days = int(self.config.ai_config.get("ai_digest_recent_days", 0) or 0)
        digest_targets = await self._collect_digest_targets(subscriptions, recent_days)
        if not digest_targets:
            logger.debug(
                "Group digest skipped: group=%s(%s) has no unsent articles",
                group.name,
                group_id,
            )
            return 0

        logger.info(
            "Group digest started: group=%s(%s) pid=%d buckets=%d",
            group.name,
            group_id,
            os.getpid(),
            len(digest_targets),
        )

        total_recipients = 0
        for bucket_index, (signature, target) in enumerate(digest_targets.items(), 1):
            articles = target["articles"]
            logger.info(
                "Group digest generating: group=%s(%s) pid=%d bucket=%d/%d articles=%d",
                group.name,
                group_id,
                os.getpid(),
                bucket_index,
                len(digest_targets),
                len(articles),
            )
            digest_content, _ = await self.digest_service.generate_digest(
                articles=articles,
                group_id=group_id,
                article_signature=signature,
            )

            formatted_msg = self.delivery.format_digest(digest_content, group.name)
            caption = self.delivery.format_digest_caption(group.name, len(articles))
            # Rendering costs a few seconds per page, so skip it when every
            # recipient is a webhook or another text-only platform.
            wants_images = any(
                recipient["subscribers"]
                and recipient["subscribers"][0].umo.strip().startswith("telegram:")
                for recipient in target["recipients"]
            )
            image_paths = (
                await self._render_digest_images(digest_content, group.name, len(articles))
                if wants_images
                else []
            )

            try:
                for recipient in target["recipients"]:
                    subscribers = recipient["subscribers"]
                    if not subscribers:
                        continue

                    # Each recipient represents a distinct UMO (destination chat / webhook).
                    # All sub_records in subscribers share the same UMO.
                    # Send the group digest once to this recipient.
                    primary_sub = subscribers[0]
                    umo = primary_sub.umo or ""
                    platform = (
                        "webhook"
                        if umo.startswith(("http://", "https://"))
                        else umo.split(":", 1)[0] or "-"
                    )
                    ok = False
                    if image_paths:
                        ok = await self.delivery.send_digest_images(
                            primary_sub, caption, image_paths
                        )
                    if not ok:
                        # Webhooks and non-Telegram targets keep the text digest,
                        # as do failed image sends.
                        ok = await self.delivery.send_to_subscriber(
                            primary_sub, formatted_msg
                        )
                    if ok:
                        # Mark articles sent to all subscriber records for this recipient
                        for sub_record in subscribers:
                            await self.db.mark_articles_sent_to_subscriber(
                                sub_record.id, target["article_ids"]
                            )
                        total_recipients += 1
                        logger.debug(
                            "Group digest delivered: group=%s(%s) platform=%s "
                            "subscribers=%d articles=%d",
                            group.name,
                            group_id,
                            platform,
                            len(subscribers),
                            len(target["article_ids"]),
                        )
                    else:
                        logger.warning(
                            "Group digest delivery failed: group=%s(%s) platform=%s articles=%d",
                            group.name,
                            group_id,
                            platform,
                            len(target["article_ids"]),
                        )
            finally:
                if image_paths:
                    shutil.rmtree(image_paths[0].parent, ignore_errors=True)

        logger.info(
            "Group digest finished: group=%s(%s) pid=%d buckets=%d recipients=%d elapsed=%.1fs",
            group.name,
            group_id,
            os.getpid(),
            len(digest_targets),
            total_recipients,
            time.monotonic() - started,
        )
        return total_recipients

    async def _render_digest_images(
        self, digest_content: str, group_name: str, article_count: int
    ) -> List[Path]:
        """Render the digest as image cards when enabled. Returns [] to mean 'send text'."""
        ai_cfg = self.config.ai_config
        if not bool(ai_cfg.get("ai_digest_image_enabled", True)):
            return []

        try:
            width = max(600, int(ai_cfg.get("ai_digest_image_width", 900) or 900))
            scale = max(1, int(ai_cfg.get("ai_digest_image_scale", 2) or 2))
        except (TypeError, ValueError):
            width, scale = 900, 2

        out_dir = Path(tempfile.mkdtemp(prefix="airss-digest-"))
        try:
            paths = await render_digest_images(
                digest_content,
                out_dir,
                group_name=group_name,
                subtitle=f"{self._digest_date()} · {article_count} 篇资讯",
                width=width,
                scale=scale,
            )
        except Exception as exc:
            logger.warning("Digest image rendering failed: %s", exc)
            paths = []

        if not paths:
            shutil.rmtree(out_dir, ignore_errors=True)
        return paths

    def _digest_date(self) -> str:
        tz_name = self.config.ai_config.get("ai_summary_timezone", "Asia/Shanghai") or "Asia/Shanghai"
        try:
            import zoneinfo

            return datetime.now(timezone.utc).astimezone(zoneinfo.ZoneInfo(tz_name)).strftime("%Y-%m-%d")
        except Exception:
            return datetime.now().strftime("%Y-%m-%d")

    async def _collect_digest_targets(
        self, subscriptions: List[RSSSubscription], recent_days: int
    ) -> Dict[str, dict]:
        sub_by_id = {s.id: s for s in subscriptions if s.id is not None}
        umo_to_subscribers: Dict[str, List[Subscriber]] = {}

        for sub in subscriptions:
            # 只汇总启用了总结的订阅；未启用的订阅走逐条推送路径，
            # 它们的文章不进分组总结（ai_summary_enabled 的既定语义）。
            if sub.id is None or not sub.ai_summary_enabled:
                continue
            for subscriber in await self.db.get_subscribers(sub.id):
                umo_to_subscribers.setdefault(subscriber.umo, []).append(subscriber)

        digest_targets: Dict[str, dict] = {}
        for umo, sub_list in umo_to_subscribers.items():
            active_subs = [
                s for s in sub_list if not (s.personal_config or {}).get("stop", False)
            ]
            if not active_subs:
                continue

            visible_articles: Dict[int, RSSArticle] = {}
            for subscriber in active_subs:
                if subscriber.id is None:
                    continue
                sub = sub_by_id.get(subscriber.subscription_id)
                if not sub:
                    continue
                unsent = await self.db.get_unsent_articles_for_subscriber(
                    subscriber.subscription_id, subscriber.id, recent_days=recent_days
                )
                kept, skipped_ids = await self.filter_articles_for_subscriber(
                    unsent, subscriber, sub
                )
                if skipped_ids:
                    await self.db.mark_articles_sent_to_subscriber(
                        subscriber.id, skipped_ids
                    )
                for art in kept:
                    if art.id:
                        visible_articles[art.id] = art

            if not visible_articles:
                continue

            article_ids = sorted(visible_articles)
            signature = ",".join(str(i) for i in article_ids)
            bucket = digest_targets.setdefault(
                signature,
                {
                    "article_ids": article_ids,
                    "articles": sorted(
                        visible_articles.values(),
                        key=lambda a: (a.published_at or a.fetched_at, a.id or 0),
                        reverse=True,
                    ),
                    "recipients": [],
                },
            )
            bucket["recipients"].append({"umo": umo, "subscribers": active_subs})

        logger.debug(
            "Collected digest targets: subscriptions=%d buckets=%d",
            len(subscriptions),
            len(digest_targets),
        )
        return digest_targets
