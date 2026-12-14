"""Database operations for the RSS plugin using async SQLite."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Optional, Tuple

import aiosqlite

from .dedupe import article_keys
from .models import (
    GLOBAL_CONFIGURABLE_FIELDS,
    RSSArticle,
    RSSGroup,
    RSSSubscription,
    Subscriber,
)
from .reading_config import (
    GLOBAL_FILTER_MIN_KEY,
    GROUP_FIELDS,
    GROUP_PREFIX,
    READING_DEFAULTS,
    READING_LIMITS,
    clamp_int,
    parse_group_config,
    score_filtered_sql,
)
from .schema import (
    ARTICLE_COLUMNS, BOARD_SCHEMA, LEGACY_FILTER_MIGRATION, MIGRATIONS,
    READING_SCHEMA, SUBSCRIPTION_COLUMNS, reading_level,
)

logger = logging.getLogger("airss")


def _json_int_list(raw: Any) -> List[int]:
    try:
        data = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [int(item) for item in data if type(item) is int]


class Database:
    """Async SQLite database for RSS plugin."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conns: dict[asyncio.AbstractEventLoop, aiosqlite.Connection] = {}
        self._locks: dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}
        self._initialized = False

    async def _get_conn(self) -> aiosqlite.Connection:
        loop = asyncio.get_running_loop()
        conn = self._conns.get(loop)
        if conn is None:
            # Some hosts use a fresh event loop for each tool invocation.
            for previous in list(self._conns):
                if previous.is_closed():
                    stale = self._conns.pop(previous, None)
                    self._locks.pop(previous, None)
                    if stale is not None:
                        await stale.close()
            conn = await aiosqlite.connect(self.db_path, timeout=60.0, isolation_level=None)
            conn.row_factory = aiosqlite.Row
            try:
                # A simultaneous WAL conversion can return SQLITE_BUSY immediately,
                # even with a busy timeout. Once the first opener finishes, retry.
                for attempt in range(5):
                    try:
                        await conn.execute_fetchall("PRAGMA journal_mode=WAL")
                        break
                    except aiosqlite.OperationalError as exc:
                        if "locked" not in str(exc) or attempt == 4:
                            raise
                        await asyncio.sleep(0.05 * (attempt + 1))
            except BaseException:
                await conn.close()
                raise
            self._conns[loop] = conn
        return conn

    async def init_db(self) -> None:
        """Initialize database tables and schema."""
        async with self._acquire():
            pass

    async def _initialize(self, conn: aiosqlite.Connection) -> None:
        if self._initialized:
            return
        await conn.executescript(BOARD_SCHEMA)
        # A dashboard or interrupted initialization may have created only some tables.
        sub_columns = ", ".join(f"{k} {v}" for k, v in SUBSCRIPTION_COLUMNS.items())
        article_columns = ", ".join(f"{k} {v}" for k, v in ARTICLE_COLUMNS.items())
        await conn.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                {sub_columns}
            );

            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subscription_id INTEGER NOT NULL,
                title TEXT,
                link TEXT,
                published_at TEXT,
                fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
                {article_columns},
                UNIQUE(subscription_id, content_hash)
            );

            CREATE TABLE IF NOT EXISTS groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                schedules TEXT DEFAULT '[]',
                persona_id TEXT DEFAULT NULL,
                persona_prompt TEXT DEFAULT NULL,
                summary_model TEXT DEFAULT NULL
            );

            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subscription_id INTEGER NOT NULL,
                umo TEXT NOT NULL,
                personal_config TEXT DEFAULT '{{}}',
                UNIQUE(subscription_id, umo)
            );

            CREATE TABLE IF NOT EXISTS article_sent (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_id INTEGER NOT NULL,
                subscriber_id INTEGER NOT NULL,
                sent_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(article_id, subscriber_id)
            );

            CREATE INDEX IF NOT EXISTS idx_articles_subscription ON articles(subscription_id);
            CREATE INDEX IF NOT EXISTS idx_subscribers_subscription ON subscribers(subscription_id);
            CREATE INDEX IF NOT EXISTS idx_article_sent_article ON article_sent(article_id);
            CREATE INDEX IF NOT EXISTS idx_article_sent_subscriber ON article_sent(subscriber_id);
            """
        )
        for table, definitions in MIGRATIONS.items():
            await self._ensure_columns(conn, table, definitions)
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_articles_sent ON articles(is_sent)")
        await conn.execute("INSERT OR IGNORE INTO groups (id, name) VALUES (1, '默认分组')")
        await conn.executescript(READING_SCHEMA)
        # Old filter state and queue metadata must be released once and remain so.
        await conn.executescript(LEGACY_FILTER_MIGRATION)
        await conn.execute(
            "INSERT INTO board_config (key, value) VALUES ('airss_schema_version', '2') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        await conn.commit()

        await self._ensure_article_dedupe_schema(conn)
        self._initialized = True
        logger.info(f"AIRSS database initialized at {self.db_path}")

    async def _ensure_article_dedupe_schema(self, conn: aiosqlite.Connection) -> None:
        """补齐文章判重列并回填归一化键。

        判重键只回填，不标记历史重复；duplicate_of 只由新的抓取链路写入。
        """
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_articles_link_key ON articles(link_key)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_articles_title_key ON articles(title_key, date_key)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_articles_duplicate_of ON articles(duplicate_of)"
        )

        # Acquire the write lock before reading migration rows. Multiple gateway /
        # dashboard processes may initialize the same database at the same time.
        await conn.execute("BEGIN IMMEDIATE")
        rows = await conn.execute_fetchall(
            "SELECT id, title, link, published_at, fetched_at FROM articles "
            "WHERE link_key IS NULL OR title_key IS NULL OR date_key IS NULL"
        )
        if rows:
            await conn.executemany(
                "UPDATE articles SET link_key = ?, title_key = ?, date_key = ? WHERE id = ?",
                [(*article_keys(title, link, published, fetched), aid)
                 for aid, title, link, published, fetched in rows],
            )
        await conn.commit()

    @staticmethod
    async def _ensure_columns(
        conn: aiosqlite.Connection, table: str, definitions: dict
    ) -> None:
        """Add a column while tolerating another AIRSS process doing the same migration."""
        cursor = await conn.execute(f"PRAGMA table_info('{table}')")
        columns = {row[1] for row in await cursor.fetchall()}
        if not columns:
            # The table is created later by READING_SCHEMA with the new column.
            return
        for column, definition in definitions.items():
            if column in columns:
                continue
            try:
                await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            except aiosqlite.OperationalError as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise

    async def close_current_loop(self) -> None:
        """A stopped scheduler must not leave an aiosqlite thread behind."""
        loop = asyncio.get_running_loop()
        self._locks.pop(loop, None)
        conn = self._conns.pop(loop, None)
        if conn is not None:
            await conn.close()

    async def close(self) -> None:
        """Close connection."""
        for conn in list(self._conns.values()):
            try:
                await conn.close()
            except Exception:
                pass
        self._conns.clear()
        self._locks.clear()
        self._initialized = False

    @asynccontextmanager
    async def _acquire(self):
        """Serialize whole operations, not just individual statements on a shared connection."""
        loop = asyncio.get_running_loop()
        async with self._locks.setdefault(loop, asyncio.Lock()):
            conn = await self._get_conn()
            try:
                await self._initialize(conn)
                yield conn
            except BaseException:
                await conn.rollback()
                raise

    @staticmethod
    def _hash_content(guid: str, link: str) -> str:
        return hashlib.md5(f"{guid}:{link}".encode()).hexdigest()

    @staticmethod
    def _retention_cutoff(retention_days: int) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=retention_days)

    @staticmethod
    def _normalize_datetime(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    # ==================== Subscription Operations ====================

    async def add_subscription(self, sub: RSSSubscription) -> int:
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(
                """
                INSERT INTO subscriptions (
                    name, url, interval, source_group_id, cookies, black_keyword,
                    content_to_remove, max_image_number, ai_summary_enabled,
                    ai_filter_enabled, exclude_from_focus, enable_proxy, stop
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub.name, sub.url, sub.interval, sub.source_group_id,
                    sub.cookies, sub.black_keyword, sub.content_to_remove,
                    sub.max_image_number, sub.ai_summary_enabled, sub.ai_filter_enabled,
                    sub.exclude_from_focus, sub.enable_proxy, sub.stop,
                ),
            )
            await conn.commit()
            return cursor.lastrowid or 0

    def _row_to_sub(self, row: Any) -> RSSSubscription:
        return RSSSubscription(
            id=row["id"],
            name=row["name"],
            url=row["url"],
            interval=row["interval"],
            source_group_id=row["source_group_id"],
            cookies=row["cookies"],
            black_keyword=row["black_keyword"],
            content_to_remove=row["content_to_remove"],
            max_image_number=row["max_image_number"] or 0,
            ai_summary_enabled=bool(row["ai_summary_enabled"]),
            ai_filter_enabled=bool(row["ai_filter_enabled"]),
            exclude_from_focus=bool(row["exclude_from_focus"]),
            enable_proxy=bool(row["enable_proxy"]),
            stop=bool(row["stop"]),
            visible_in_panel=bool(row["visible_in_panel"]),
            error_count=row["error_count"] or 0,
            last_fetch=datetime.fromisoformat(row["last_fetch"])
            if row["last_fetch"]
            else None,
            etag=row["etag"],
            last_modified=row["last_modified"],
        )

    async def get_subscription(self, sub_id: int) -> Optional[RSSSubscription]:
        async with self._acquire() as conn:
            cursor = await conn.execute("SELECT * FROM subscriptions WHERE id = ?", (sub_id,))
            row = await cursor.fetchone()
            return self._row_to_sub(row) if row else None

    async def get_subscription_by_url(self, url: str) -> Optional[RSSSubscription]:
        async with self._acquire() as conn:
            cursor = await conn.execute("SELECT * FROM subscriptions WHERE url = ?", (url,))
            row = await cursor.fetchone()
            return self._row_to_sub(row) if row else None

    async def get_all_subscriptions(self) -> List[RSSSubscription]:
        async with self._acquire() as conn:
            cursor = await conn.execute("SELECT * FROM subscriptions ORDER BY id ASC")
            rows = await cursor.fetchall()
            return [self._row_to_sub(row) for row in rows]

    async def update_subscription(self, sub: RSSSubscription) -> None:
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            before = await conn.execute(
                "SELECT source_group_id FROM subscriptions WHERE id = ?", (sub.id,)
            )
            before_row = await before.fetchone()
            await conn.execute(
                """
                UPDATE subscriptions SET
                    name = ?, url = ?, interval = ?, source_group_id = ?,
                    cookies = ?, black_keyword = ?, content_to_remove = ?,
                    max_image_number = ?, ai_summary_enabled = ?,
                    ai_filter_enabled = ?, exclude_from_focus = ?,
                    enable_proxy = ?, stop = ?,
                    error_count = ?, last_fetch = ?, etag = ?, last_modified = ?
                WHERE id = ?
                """,
                (
                    sub.name,
                    sub.url,
                    sub.interval,
                    sub.source_group_id,
                    sub.cookies,
                    sub.black_keyword,
                    sub.content_to_remove,
                    sub.max_image_number,
                    1 if sub.ai_summary_enabled else 0,
                    1 if sub.ai_filter_enabled else 0,
                    1 if sub.exclude_from_focus else 0,
                    1 if sub.enable_proxy else 0,
                    1 if sub.stop else 0,
                    sub.error_count,
                    sub.last_fetch.isoformat() if sub.last_fetch else None,
                    sub.etag,
                    sub.last_modified,
                    sub.id,
                ),
            )
            # 换组后旧组的偏好结果、队列与事件关联都不再适用。
            if before_row is not None and before_row[0] != sub.source_group_id:
                rows = await conn.execute_fetchall(
                    "SELECT id FROM articles WHERE subscription_id = ?", (sub.id,)
                )
                await self._invalidate_reading_articles(
                    conn, [int(row[0]) for row in rows], clear_feedback=True
                )
            await conn.commit()

    async def update_subscription_fetch_state(
        self, sub: RSSSubscription, *, pause_for_errors: bool = False
    ) -> None:
        """Persist fetch bookkeeping without overwriting concurrently edited config.

        ``stop`` is intentionally untouched unless the scheduler explicitly passes
        ``pause_for_errors=True`` after reaching its max-error threshold. In
        particular, a stale ``sub.stop`` value never resumes or pauses a feed.
        """
        if sub.id is None:
            return
        async with self._acquire() as conn:
            await conn.execute(
                "UPDATE subscriptions SET error_count = ?, last_fetch = ?, "
                "etag = ?, last_modified = ?, stop = CASE WHEN ? THEN 1 ELSE stop END "
                "WHERE id = ? AND url = ?",
                (sub.error_count, sub.last_fetch.isoformat() if sub.last_fetch else None,
                 sub.etag, sub.last_modified, pause_for_errors, sub.id, sub.url),
            )

    async def delete_subscription(self, sub_id: int) -> None:
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute("DELETE FROM subscribers WHERE subscription_id = ?", (sub_id,))
            # 清理阅读器扩展数据，避免删除订阅后残留注解/译文
            await conn.execute(
                "DELETE FROM article_notes WHERE article_id IN "
                "(SELECT id FROM articles WHERE subscription_id = ?)",
                (sub_id,),
            )
            await conn.execute(
                "DELETE FROM article_translations WHERE article_id IN "
                "(SELECT id FROM articles WHERE subscription_id = ?)",
                (sub_id,),
            )
            await conn.execute(
                "DELETE FROM translate_config WHERE subscription_id = ?", (sub_id,)
            )
            reading_rows = await conn.execute_fetchall(
                "SELECT id FROM articles WHERE subscription_id = ?", (sub_id,)
            )
            await self._invalidate_reading_articles(
                conn, [int(row[0]) for row in reading_rows]
            )
            await conn.execute("DELETE FROM articles WHERE subscription_id = ?", (sub_id,))
            # 保留文章被删除后，让它的重复文章回到列表，避免永久隐藏。
            await conn.execute(
                "UPDATE articles SET duplicate_of = NULL "
                "WHERE duplicate_of IS NOT NULL "
                "AND duplicate_of NOT IN (SELECT id FROM articles)"
            )
            await conn.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
            await conn.commit()

    async def update_subscription_global_config(
        self, subscription_id: int, key: str, value: Any
    ) -> None:
        if key not in GLOBAL_CONFIGURABLE_FIELDS:
            raise ValueError(f"Field '{key}' is not configurable")
        async with self._acquire() as conn:
            group_change = key == "source_group_id"
            if group_change:
                await conn.execute("BEGIN IMMEDIATE")
            before = None
            if key == "source_group_id":
                cursor = await conn.execute(
                    "SELECT source_group_id FROM subscriptions WHERE id = ?",
                    (subscription_id,),
                )
                before = await cursor.fetchone()
            await conn.execute(
                f"UPDATE subscriptions SET {key} = ? WHERE id = ?",
                (int(value) if group_change else value, subscription_id),
            )
            if (
                group_change
                and before is not None
                and before[0] != int(value)
            ):
                rows = await conn.execute_fetchall(
                    "SELECT id FROM articles WHERE subscription_id = ?",
                    (subscription_id,),
                )
                await self._invalidate_reading_articles(
                    conn, [int(row[0]) for row in rows], clear_feedback=True
                )
            await conn.commit()

    # ==================== Article Operations ====================

    def _row_to_article(self, row: Any) -> RSSArticle:
        return RSSArticle(
            id=row["id"],
            subscription_id=row["subscription_id"],
            title=row["title"] or "",
            content=row["content"] or "",
            link=row["link"] or "",
            guid=row["guid"] or "",
            author=row["author"] or "",
            published_at=datetime.fromisoformat(row["published_at"])
            if row["published_at"]
            else None,
            fetched_at=datetime.fromisoformat(row["fetched_at"]),
            is_sent=bool(row["is_sent"]),
            image_urls=row["image_urls"].split("|||") if row["image_urls"] else [],
            ai_filter_result=bool(row["ai_filter_result"])
            if row["ai_filter_result"] is not None
            else None,
            ai_filter_checked_at=datetime.fromisoformat(row["ai_filter_checked_at"])
            if row["ai_filter_checked_at"]
            else None,
            ai_filter_batch_state=row["ai_filter_batch_state"],
            duplicate_of=row["duplicate_of"],
        )

    async def add_article(self, article: RSSArticle) -> Optional[int]:
        content_hash = self._hash_content(article.guid, article.link)
        link_key, title_key, date_key = article_keys(
            article.title, article.link, article.published_at, article.fetched_at
        )
        async with self._acquire() as conn:
            try:
                cursor = await conn.execute(
                    """
                    INSERT INTO articles (
                        subscription_id, title, content, link, guid, author,
                        published_at, fetched_at, is_sent, image_urls, content_hash,
                        link_key, title_key, date_key, duplicate_of
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        article.subscription_id,
                        article.title,
                        article.content,
                        article.link,
                        article.guid,
                        article.author,
                        article.published_at.isoformat() if article.published_at else None,
                        article.fetched_at.isoformat(),
                        1 if article.is_sent else 0,
                        "|||".join(article.image_urls),
                        content_hash,
                        link_key,
                        title_key,
                        date_key,
                        article.duplicate_of,
                    ),
                )
                await conn.commit()
                return cursor.lastrowid
            except aiosqlite.IntegrityError:
                return None

    async def find_duplicate_article(
        self, article: RSSArticle, incoming_visible: bool = True
    ) -> Optional[int]:
        """在其它订阅源里找已存在的同一篇文章，返回保留文章的 id。

        命中条件：同归一化链接，或同归一化标题 + 同发布日期。
        命中已标记的重复文章时，返回它指向的保留文章，保证 A~B、B~C 时都归到 A。
        可见订阅不跟隐藏订阅判重，避免被面板看不见的旧订阅抢走卡片。
        """
        link_key, title_key, date_key = article_keys(
            article.title, article.link, article.published_at, article.fetched_at
        )
        if not link_key and not (title_key and date_key):
            return None

        base = (
            "SELECT COALESCE(a.duplicate_of, a.id) AS canonical FROM articles a "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "WHERE a.subscription_id != ? "
            "AND (? = 0 OR s.visible_in_panel = 1) "
        )
        visibility = 1 if incoming_visible else 0
        async with self._acquire() as conn:
            # 分开查同链接和同标题+日期，让两个索引都能命中。
            if link_key:
                cursor = await conn.execute(
                    base + "AND a.link_key = ? ORDER BY a.id ASC LIMIT 1",
                    (int(article.subscription_id or 0), visibility, link_key),
                )
                row = await cursor.fetchone()
                if row:
                    return int(row[0])
            if title_key and date_key:
                cursor = await conn.execute(
                    base + "AND a.title_key = ? AND a.date_key = ? "
                    "ORDER BY a.id ASC LIMIT 1",
                    (
                        int(article.subscription_id or 0),
                        visibility,
                        title_key,
                        date_key,
                    ),
                )
                row = await cursor.fetchone()
                if row:
                    return int(row[0])
        return None

    async def get_unsent_articles(self, subscription_id: int) -> List[RSSArticle]:
        thresholds, fallback = await self.effective_filter_thresholds()
        clause, clause_params = self.score_filter_clause(
            thresholds, fallback, group_expr="s.source_group_id",
            score_expr="rs.total_score", enabled_expr="s.ai_filter_enabled",
        )
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT a.* FROM articles a "
                "JOIN subscriptions s ON s.id = a.subscription_id "
                "LEFT JOIN reading_scores rs ON rs.article_id = a.id "
                "WHERE a.subscription_id = ? AND a.is_sent = 0 "
                "AND a.duplicate_of IS NULL "
                "AND COALESCE(a.ai_filter_result, 0) = 0 "
                "AND NOT " + clause +
                " ORDER BY a.published_at DESC, a.fetched_at DESC",
                [subscription_id, *clause_params],
            )
            rows = await cursor.fetchall()
            return [self._row_to_article(row) for row in rows]

    async def get_recent_articles(
        self, subscription_id: Optional[int] = None, limit: int = 20, *, for_digest: bool = False
    ) -> List[RSSArticle]:
        query = (
            "SELECT a.* FROM articles a JOIN subscriptions s ON s.id = a.subscription_id "
            "LEFT JOIN reading_scores rs ON rs.article_id = a.id "
            "WHERE a.duplicate_of IS NULL AND COALESCE(a.ai_filter_result, 0) = 0"
        )
        params: List[Any] = []
        if subscription_id:
            query += " AND a.subscription_id = ?"
            params.append(subscription_id)
        if not for_digest:
            thresholds, fallback = await self.effective_filter_thresholds()
            clause, clause_params = self.score_filter_clause(
                thresholds, fallback, group_expr="s.source_group_id",
                score_expr="rs.total_score", enabled_expr="s.ai_filter_enabled",
            )
            query += " AND NOT " + clause
            params.extend(clause_params)
        async with self._acquire() as conn:
            cursor = await conn.execute(
                query + " ORDER BY a.fetched_at DESC LIMIT ?", [*params, limit]
            )
            rows = await cursor.fetchall()
            return [self._row_to_article(row) for row in rows]

    # ==================== Subscriber Operations ====================

    async def add_subscriber(self, subscriber: Subscriber) -> Optional[int]:
        async with self._acquire() as conn:
            try:
                await conn.execute("BEGIN IMMEDIATE")
                cursor = await conn.execute(
                    "INSERT INTO subscribers (subscription_id, umo, personal_config) VALUES (?, ?, ?)",
                    (
                        subscriber.subscription_id,
                        subscriber.umo,
                        json.dumps(subscriber.personal_config),
                    ),
                )
                subscriber_id = cursor.lastrowid
                if subscriber_id:
                    # Mark all existing articles as sent to new subscriber
                    await conn.execute(
                        """
                        INSERT OR IGNORE INTO article_sent (article_id, subscriber_id)
                        SELECT id, ? FROM articles WHERE subscription_id = ?
                        """,
                        (subscriber_id, subscriber.subscription_id),
                    )
                await conn.commit()
                return subscriber_id
            except aiosqlite.IntegrityError:
                await conn.rollback()
                return None

    async def get_subscribers(self, subscription_id: int) -> List[Subscriber]:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT * FROM subscribers WHERE subscription_id = ?",
                (subscription_id,),
            )
            rows = await cursor.fetchall()
            return [
                Subscriber(
                    id=row["id"],
                    subscription_id=row["subscription_id"],
                    umo=row["umo"],
                    personal_config=json.loads(row["personal_config"] or "{}"),
                )
                for row in rows
            ]

    async def get_subscriber(self, subscription_id: int, umo: str) -> Optional[Subscriber]:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT * FROM subscribers WHERE subscription_id = ? AND umo = ?",
                (subscription_id, umo),
            )
            row = await cursor.fetchone()
            if row:
                return Subscriber(
                    id=row["id"],
                    subscription_id=row["subscription_id"],
                    umo=row["umo"],
                    personal_config=json.loads(row["personal_config"] or "{}"),
                )
            return None

    async def update_subscriber(self, subscriber: Subscriber) -> None:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT personal_config FROM subscribers WHERE id = ?",
                (subscriber.id,),
            )
            row = await cursor.fetchone()
            old_config = json.loads(row["personal_config"] or "{}") if row else {}
            new_config = subscriber.personal_config or {}

            await conn.execute(
                "UPDATE subscribers SET personal_config = ? WHERE id = ?",
                (json.dumps(subscriber.personal_config), subscriber.id),
            )

            # If unpausing (stop: True -> False), mark backlog as sent to prevent barrage
            if subscriber.id and old_config.get("stop", False) and not new_config.get("stop", False):
                await conn.execute(
                    """
                    INSERT OR IGNORE INTO article_sent (article_id, subscriber_id)
                    SELECT id, ? FROM articles WHERE subscription_id = ?
                    """,
                    (subscriber.id, subscriber.subscription_id),
                )
            await conn.commit()

    async def delete_subscriber(self, subscription_id: int, umo: str) -> None:
        async with self._acquire() as conn:
            await conn.execute(
                "DELETE FROM subscribers WHERE subscription_id = ? AND umo = ?",
                (subscription_id, umo),
            )
            await conn.commit()

    async def get_unsent_articles_for_subscriber(
        self, subscription_id: int, subscriber_id: int, recent_days: int = 0
    ) -> List[RSSArticle]:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                """
                SELECT a.* FROM articles a
                WHERE a.subscription_id = ?
                AND a.duplicate_of IS NULL
                AND COALESCE(a.ai_filter_result, 0) = 0
                AND a.id NOT IN (
                    SELECT article_id FROM article_sent WHERE subscriber_id = ?
                )
                ORDER BY a.published_at DESC, a.fetched_at DESC
                """,
                (subscription_id, subscriber_id),
            )
            rows = await cursor.fetchall()
            articles = [self._row_to_article(r) for r in rows]

            if recent_days > 0:
                cutoff = self._retention_cutoff(recent_days)
                articles = [
                    a for a in articles
                    if self._normalize_datetime(a.published_at or a.fetched_at) >= cutoff
                ]
            return articles

    async def mark_articles_sent_to_subscriber(
        self, subscriber_id: int, article_ids: List[int]
    ) -> None:
        if not article_ids:
            return
        async with self._acquire() as conn:
            await conn.executemany(
                "INSERT OR IGNORE INTO article_sent (article_id, subscriber_id) VALUES (?, ?)",
                [(aid, subscriber_id) for aid in article_ids],
            )
            await conn.commit()

    # ==================== Group Operations ====================

    async def add_group(self, group: RSSGroup) -> int:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "INSERT INTO groups (name, schedules, persona_id, persona_prompt, summary_model) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    group.name,
                    json.dumps(group.schedules),
                    group.persona_id,
                    group.persona_prompt,
                    group.summary_model,
                ),
            )
            await conn.commit()
            return cursor.lastrowid or 0

    async def get_group(self, group_id: int) -> Optional[RSSGroup]:
        async with self._acquire() as conn:
            cursor = await conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,))
            row = await cursor.fetchone()
            if row:
                preference, preference_version = await self._reading_group_preference(
                    conn, group_id
                )
                return RSSGroup(
                    id=row["id"],
                    name=row["name"],
                    schedules=json.loads(row["schedules"] or "[]"),
                    persona_id=row["persona_id"],
                    persona_prompt=row["persona_prompt"],
                    summary_model=row["summary_model"],
                    reading_preference=preference,
                    reading_preference_version=preference_version,
                )
            return None

    async def get_all_groups(self) -> List[RSSGroup]:
        async with self._acquire() as conn:
            cursor = await conn.execute("SELECT * FROM groups ORDER BY id ASC")
            rows = await cursor.fetchall()
            groups = []
            for row in rows:
                preference, preference_version = await self._reading_group_preference(
                    conn, int(row["id"])
                )
                groups.append(RSSGroup(
                    id=row["id"],
                    name=row["name"],
                    schedules=json.loads(row["schedules"] or "[]"),
                    persona_id=row["persona_id"],
                    persona_prompt=row["persona_prompt"],
                    summary_model=row["summary_model"],
                    reading_preference=preference,
                    reading_preference_version=preference_version,
                ))
            return groups

    @staticmethod
    async def _reading_group_preference(
        conn: aiosqlite.Connection, group_id: int
    ) -> tuple[str, int]:
        cursor = await conn.execute(
            "SELECT value FROM board_config WHERE key = ?",
            (f"reading_group:{int(group_id)}",),
        )
        row = await cursor.fetchone()
        try:
            value = json.loads(row[0]) if row and row[0] else {}
        except (TypeError, ValueError):
            value = {}
        if not isinstance(value, dict):
            return "", 0
        preference = value.get("preference")
        try:
            version = max(0, int(value.get("preference_version") or 0))
        except (TypeError, ValueError, OverflowError):
            version = 0
        return (preference.strip() if isinstance(preference, str) else "", version)

    async def set_reading_group_preference(
        self, group_id: int, preference: str
    ) -> int:
        """Update only a group's explicit preference, preserving its other JSON keys."""
        config = await self.update_reading_group_strategy(
            group_id, {"preference": preference}
        )
        return int(config.get("preference_version") or 0)

    async def get_reading_group_config(self, group_id: int) -> dict:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT value FROM board_config WHERE key = ?",
                (f"{GROUP_PREFIX}{int(group_id)}",),
            )
            row = await cursor.fetchone()
        return parse_group_config(row[0] if row else None)

    async def update_reading_group_strategy(
        self, group_id: int, updates: dict
    ) -> dict:
        """Atomically patch a group's reading strategy JSON.

        ``None`` removes an override so the group inherits the global setting.
        ``filter_min_score=0`` is a valid explicit override, not inheritance.
        Changing the preference bumps its version; editing prompts or batch
        parameters never touches the preference version.
        """
        allowed = {"preference", "score_prompt", *GROUP_FIELDS}
        unknown = set(updates) - allowed
        if unknown:
            raise ValueError(f"unsupported reading fields: {', '.join(sorted(unknown))}")
        preference: Optional[str] = None
        if "preference" in updates:
            raw = updates.get("preference")
            preference = str(raw or "").strip()
            if len(preference) > 4000:
                raise ValueError("reading preference is too long (max 4000 characters)")
        prompt: Optional[str] = None
        if "score_prompt" in updates:
            prompt = str(updates.get("score_prompt") or "").strip()
            if len(prompt) > 8000:
                raise ValueError("score prompt is too long (max 8000 characters)")
        numeric: dict[str, Optional[int]] = {}
        for key in GROUP_FIELDS:
            if key not in updates:
                continue
            raw = updates.get(key)
            if raw is None:
                numeric[key] = None
                continue
            low, high = READING_LIMITS[key]
            if isinstance(raw, bool) or not isinstance(raw, int) or not low <= raw <= high:
                raise ValueError(f"{key} must be an integer between {low} and {high}")
            numeric[key] = int(raw)
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            exists = await conn.execute(
                "SELECT 1 FROM groups WHERE id = ?", (int(group_id),)
            )
            if await exists.fetchone() is None:
                raise ValueError(f"group {group_id} not found")
            key = f"{GROUP_PREFIX}{int(group_id)}"
            cursor = await conn.execute(
                "SELECT value FROM board_config WHERE key = ?", (key,)
            )
            row = await cursor.fetchone()
            value = parse_group_config(row[0] if row else None)
            if "preference" in updates:
                old_preference = value.get("preference")
                old_preference = (
                    old_preference.strip() if isinstance(old_preference, str) else ""
                )
                try:
                    version = max(0, int(value.get("preference_version") or 0))
                except (TypeError, ValueError, OverflowError):
                    version = 0
                if old_preference != preference:
                    version += 1
                value["preference"] = preference or ""
                value["preference_version"] = version
            if "score_prompt" in updates:
                if prompt:
                    value["score_prompt"] = prompt
                else:
                    value.pop("score_prompt", None)
            for field, field_value in numeric.items():
                if field_value is None:
                    value.pop(field, None)
                else:
                    value[field] = field_value
            await conn.execute(
                "INSERT INTO board_config (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            await conn.commit()
            return value

    async def update_group(self, group: RSSGroup) -> None:
        async with self._acquire() as conn:
            await conn.execute(
                "UPDATE groups SET name = ?, schedules = ?, persona_id = ?, "
                "persona_prompt = ?, summary_model = ? WHERE id = ?",
                (
                    group.name,
                    json.dumps(group.schedules),
                    group.persona_id,
                    group.persona_prompt,
                    group.summary_model,
                    group.id,
                ),
            )
            await conn.commit()

    async def delete_group(self, group_id: int) -> None:
        """删除分组；默认分组和非空分组拒绝删除。

        这里做硬性校验是为了让工具、斜杠命令和面板共用同一套规则：
        订阅的 source_group_id 没有外键约束，删掉被引用的分组会留下孤儿订阅。
        """
        if group_id == 1:
            raise ValueError("cannot delete default group (id=1)")
        async with self._acquire() as conn:
            # Serialize the reference check with concurrent subscription moves.
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM subscriptions WHERE source_group_id = ?",
                (group_id,),
            )
            row = await cursor.fetchone()
            count = row[0] if row else 0
            if count:
                raise ValueError(
                    f"group {group_id} still has {count} subscription(s); move them first"
                )
            await conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
            await conn.execute("DELETE FROM reading_queue WHERE group_id = ?", (group_id,))
            await conn.execute("DELETE FROM reading_scores WHERE group_id = ?", (group_id,))
            await conn.execute("DELETE FROM reading_event_reports WHERE group_id = ?", (group_id,))
            await conn.execute("DELETE FROM reading_events WHERE group_id = ?", (group_id,))
            await conn.execute(
                "DELETE FROM board_config WHERE key IN (?, ?, ?)",
                (
                    f"reading_group:{group_id}",
                    f"group_in_all:{group_id}",
                    f"reading_focus_last:{group_id}",
                ),
            )
            await conn.commit()

    async def get_subscriptions_by_group(self, group_id: int) -> List[RSSSubscription]:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT * FROM subscriptions WHERE source_group_id = ?",
                (group_id,),
            )
            rows = await cursor.fetchall()
            return [self._row_to_sub(row) for row in rows]

    # ==================== Board Config Operations ====================
    # 展板面板设置（key/value）。总结提示词的全局值存 key='summary_prompt'，
    # 由 dashboard 展板写入、DigestService 读取；分组级覆盖仍用 groups.persona_prompt。

    async def get_board_config(self, key: str) -> Optional[str]:
        async with self._acquire() as conn:
            try:
                cursor = await conn.execute(
                    "SELECT value FROM board_config WHERE key = ?", (key,)
                )
                row = await cursor.fetchone()
            except Exception:
                return None
            return row["value"] if row else None

    async def set_board_config(self, key: str, value: Optional[str]) -> None:
        async with self._acquire() as conn:
            if value is None:
                await conn.execute("DELETE FROM board_config WHERE key = ?", (key,))
            else:
                await conn.execute(
                    "INSERT INTO board_config (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
            await conn.commit()

    async def effective_filter_thresholds(self) -> tuple[dict[int, int], int]:
        """Resolve the global score-filter threshold and per-group overrides."""
        async with self._acquire() as conn:
            global_row = await conn.execute(
                "SELECT value FROM board_config WHERE key = ?", (GLOBAL_FILTER_MIN_KEY,)
            )
            global_value = await global_row.fetchone()
            fallback = clamp_int(
                global_value[0] if global_value else None,
                int(READING_DEFAULTS["filter_min_score"]),
                0,
                100,
            )
            rows = await conn.execute_fetchall(
                "SELECT key, value FROM board_config WHERE key LIKE ?",
                (GROUP_PREFIX + "%",),
            )
        thresholds: dict[int, int] = {}
        for key, raw in rows:
            try:
                group_id = int(str(key).split(":", 1)[1])
            except (IndexError, ValueError):
                continue
            config = parse_group_config(raw)
            if "filter_min_score" not in config or config.get("filter_min_score") is None:
                continue
            thresholds[group_id] = clamp_int(config.get("filter_min_score"), fallback, 0, 100)
        return thresholds, fallback

    @staticmethod
    async def _current_reading_focus_thresholds(
        conn: aiosqlite.Connection,
        group_id: int,
        *,
        filter_fallback: int,
        focus_fallback: int,
    ) -> tuple[int, int]:
        """Resolve the currently effective thresholds on the caller's transaction."""
        rows = await conn.execute_fetchall(
            "SELECT key, value FROM board_config WHERE key IN (?, ?, ?)",
            (
                GLOBAL_FILTER_MIN_KEY,
                f"{GROUP_PREFIX}{int(group_id)}",
                "reading_focus_min_score",
            ),
        )
        config = {str(row[0]): row[1] for row in rows}
        global_filter = clamp_int(
            config.get(GLOBAL_FILTER_MIN_KEY), int(filter_fallback), 0, 100
        )
        group_config = parse_group_config(config.get(f"{GROUP_PREFIX}{int(group_id)}"))
        group_filter = clamp_int(
            group_config.get("filter_min_score"), global_filter, 0, 100
        )
        focus_min_score = clamp_int(
            config.get("reading_focus_min_score"), int(focus_fallback), 0, 100
        )
        return group_filter, focus_min_score

    @staticmethod
    async def _reading_focus_context_snapshot(
        conn: aiosqlite.Connection,
        group_id: int,
        *,
        since: str,
        filter_min_score: int,
        focus_min_score: int,
    ) -> list[dict]:
        """Rebuild the eligible existing-event context from rows visible in txn."""
        events = await conn.execute_fetchall(
            "SELECT id, title, summary, score, summary_version, summary_report_ids "
            "FROM reading_events WHERE group_id = ? AND last_report_at >= ?",
            (int(group_id), since),
        )
        if not events:
            return []
        event_ids = [int(row[0]) for row in events]
        placeholders = ",".join("?" for _ in event_ids)
        reports = await conn.execute_fetchall(
            "SELECT er.event_id, a.id, a.title, COALESCE(a.fetched_at, a.published_at), "
            "s.source_group_id, s.visible_in_panel, s.exclude_from_focus, "
            "s.ai_filter_enabled, COALESCE(a.ai_filter_result, 0), a.duplicate_of, "
            "rs.total_score, er.group_id, rs.group_id "
            "FROM reading_event_reports er "
            "JOIN articles a ON a.id = er.article_id "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "LEFT JOIN reading_scores rs ON rs.article_id = a.id "
            f"WHERE er.event_id IN ({placeholders}) "
            "ORDER BY COALESCE(a.fetched_at, a.published_at) DESC, a.id DESC",
            event_ids,
        )
        by_event: dict[int, list[tuple[int, str, int]]] = {}
        all_report_ids: dict[int, set[int]] = {}
        for row in reports:
            event_id, article_id = int(row[0]), int(row[1])
            all_report_ids.setdefault(event_id, set()).add(article_id)
            total = row[10]
            if (
                row[4] is None
                or int(row[4]) != int(group_id)
                or not bool(row[5])
                or bool(row[6])
                or int(row[8]) != 0
                or row[9] is not None
                or total is None
                or int(row[11]) != int(group_id)
                or row[12] is None
                or int(row[12]) != int(group_id)
                or int(total) < int(focus_min_score)
                or (bool(row[7]) and int(total) < int(filter_min_score))
            ):
                continue
            by_event.setdefault(event_id, []).append(
                (article_id, str(row[3] or ""), int(total))
            )

        snapshot = []
        for row in events:
            event_id = int(row[0])
            items = by_event.get(event_id, [])
            if not items:
                continue
            score = max(item[2] for item in items)
            timestamps = [item[1] for item in items if item[1]]
            if not timestamps:
                continue
            last_report_at = max(timestamps)
            if last_report_at < since or score < int(focus_min_score):
                continue
            summary_ids = _json_int_list(row[5])
            summary = str(row[2] or "")
            if summary.strip():
                source_ids = set(summary_ids) if summary_ids else all_report_ids.get(event_id, set())
                if not source_ids.issubset({item[0] for item in items}):
                    continue
            else:
                continue
            snapshot.append(
                {
                    "id": event_id,
                    "title": str(row[1] or ""),
                    "summary": summary,
                    "score": score,
                    "last_report_at": last_report_at,
                    "summary_version": int(row[4] or 0),
                    "summary_report_ids": summary_ids,
                    "report_ids": [item[0] for item in items],
                }
            )
        snapshot.sort(
            key=lambda event: (
                event["score"], event["last_report_at"], event["id"]
            ),
            reverse=True,
        )
        return snapshot[:50]

    @staticmethod
    async def _reading_focus_candidate_snapshot(
        conn: aiosqlite.Connection,
        group_id: int,
        *,
        since: str,
        filter_min_score: int,
        focus_min_score: int,
        limit: int,
    ) -> list[dict]:
        rows = await conn.execute_fetchall(
            "SELECT a.id, a.title, a.fetched_at, a.published_at, "
            "s.name AS subscription_name, rs.total_score, "
            "(SELECT GROUP_CONCAT(DISTINCT ds.name) FROM articles da "
            "JOIN subscriptions ds ON ds.id = da.subscription_id "
            "WHERE da.duplicate_of = a.id AND ds.source_group_id = rs.group_id "
            "AND ds.visible_in_panel = 1 AND COALESCE(ds.exclude_from_focus, 0) = 0) "
            "AS duplicate_sources "
            "FROM reading_scores rs JOIN articles a ON a.id = rs.article_id "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "WHERE rs.group_id = ? AND rs.total_score >= ? AND a.fetched_at >= ? "
            "AND a.duplicate_of IS NULL AND s.source_group_id = rs.group_id "
            "AND s.visible_in_panel = 1 AND COALESCE(s.exclude_from_focus, 0) = 0 "
            "AND COALESCE(a.ai_filter_result, 0) = 0 "
            "AND a.title IS NOT NULL AND TRIM(a.title) != '' "
            "AND (s.ai_filter_enabled = 0 OR rs.total_score >= ?) "
            "AND NOT EXISTS (SELECT 1 FROM reading_event_reports er "
            "WHERE er.article_id = a.id) "
            "ORDER BY rs.total_score DESC, a.fetched_at DESC, a.id DESC LIMIT ?",
            (
                int(group_id), int(focus_min_score), since,
                int(filter_min_score), max(0, int(limit)),
            ),
        )
        return [
            {
                "id": int(row[0]),
                "title": row[1] or "",
                "fetched_at": row[2] or row[3] or "",
                "subscription_name": row[4] or "",
                "total_score": int(row[5]),
                "duplicate_sources": [
                    name for name in sorted(
                        str(row[6] or "").split(",")
                    ) if name
                ],
            }
            for row in rows
        ]

    @staticmethod
    def score_filter_clause(
        thresholds: dict[int, int],
        fallback: int,
        *,
        group_expr: str,
        score_expr: str,
        enabled_expr: str,
    ) -> tuple[str, list]:
        return score_filtered_sql(
            group_expr=group_expr,
            score_expr=score_expr,
            enabled_expr=enabled_expr,
            thresholds=thresholds,
            fallback=fallback,
        )

    # 独立 AI 过滤已移除：历史结果留在 articles.ai_filter_result，日志保留。

    # ==================== Reading (智能阅读) Operations ====================
    # 队列只保存分析生命周期；已读语义仍只看 board_state.read_at 与
    # article_sent（任意成功推送即已读），评分从不改写阅读状态。

    async def enqueue_reading_candidates(
        self, since: str, *, eligible_at: Optional[str] = None
    ) -> int:
        """把符合条件的未读文章放进评分队列；已评分/已入队的不会重复插入。

        仅对启用标题评分的订阅评分；图片分组也可参与。文章须在展板可见、
        未读未推送、通过确定性判重且没有旧版明确过滤记录。
        """
        qualified_at = eligible_at or datetime.now(timezone.utc).isoformat()
        async with self._acquire() as conn:
            cursor = await conn.execute(
                """
                INSERT OR IGNORE INTO reading_queue
                    (article_id, group_id, subscription_id, eligible_at, state)
                SELECT a.id, s.source_group_id, a.subscription_id, ?, 'pending'
                FROM articles a
                JOIN subscriptions s ON s.id = a.subscription_id
                LEFT JOIN board_state bs ON bs.article_id = a.id
                WHERE a.duplicate_of IS NULL
                  AND s.visible_in_panel = 1
                  AND s.ai_filter_enabled = 1
                  AND bs.read_at IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM article_sent x WHERE x.article_id = a.id
                  )
                  AND COALESCE(a.ai_filter_result, 0) = 0
                  AND a.title IS NOT NULL AND TRIM(a.title) != ''
                  AND a.fetched_at IS NOT NULL AND a.fetched_at >= ?
                  AND NOT EXISTS (
                      SELECT 1 FROM reading_scores rs WHERE rs.article_id = a.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM reading_queue rq WHERE rq.article_id = a.id
                  )
                """,
                [qualified_at, since],
            )
            inserted = cursor.rowcount or 0
            await conn.commit()
            return inserted

    async def prune_reading_queue(
        self, *, claim_timeout: Optional[str] = None
    ) -> int:
        """等待集合以实时未读为准：已读、已推送、历史过滤、隐藏或换组的行移除。"""
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            if claim_timeout is not None:
                await conn.execute(
                    "UPDATE reading_queue SET state = 'pending', batch_id = NULL, "
                    "claimed_at = NULL, claimed_by = NULL "
                    "WHERE state = 'claimed' AND claimed_at IS NOT NULL AND claimed_at < ?",
                    (claim_timeout,),
                )
            await conn.execute(
                "DELETE FROM reading_queue WHERE state = 'failed' AND subscription_id IN "
                "(SELECT id FROM subscriptions WHERE COALESCE(ai_filter_enabled, 0) = 0)"
            )
            cursor = await conn.execute(
                """
                DELETE FROM reading_queue
                WHERE state IN ('pending', 'claimed') AND article_id IN (
                    SELECT rq.article_id FROM reading_queue rq
                    JOIN articles a ON a.id = rq.article_id
                    JOIN subscriptions s ON s.id = a.subscription_id
                    LEFT JOIN board_state bs ON bs.article_id = a.id
                    WHERE rq.state IN ('pending', 'claimed') AND (
                        a.duplicate_of IS NOT NULL
                        OR a.ai_filter_result = 1
                        OR s.visible_in_panel = 0
                        OR COALESCE(s.ai_filter_enabled, 0) = 0
                        OR bs.read_at IS NOT NULL
                        OR EXISTS (
                            SELECT 1 FROM article_sent x WHERE x.article_id = a.id
                        )
                        OR s.source_group_id != rq.group_id
                        OR a.title IS NULL OR TRIM(a.title) = ''
                    )
                )
                """,
            )
            removed = cursor.rowcount or 0
            await conn.commit()
            return removed

    async def reading_group_stats(self, now: Optional[str] = None) -> List[dict]:
        """每组待分析数量与最早等待时间，用于攒批触发判断与状态展示。"""
        current = now or datetime.now(timezone.utc).isoformat()
        async with self._acquire() as conn:
            rows = await conn.execute_fetchall(
                """
                SELECT rq.group_id,
                       SUM(CASE WHEN rq.state = 'pending'
                                     AND (rq.next_attempt_at IS NULL OR rq.next_attempt_at <= ?)
                                THEN 1 ELSE 0 END) AS pending,
                       SUM(CASE WHEN rq.state = 'claimed' THEN 1 ELSE 0 END) AS claimed,
                       MIN(CASE WHEN rq.state = 'pending'
                                     AND (rq.next_attempt_at IS NULL OR rq.next_attempt_at <= ?)
                                THEN rq.eligible_at END) AS oldest
                FROM reading_queue rq
                GROUP BY rq.group_id
                """,
                (current, current),
            )
            return [
                {
                    "group_id": int(row[0]),
                    "pending": int(row[1] or 0),
                    "claimed": int(row[2] or 0),
                    "oldest": row[3],
                }
                for row in rows
            ]

    async def claim_reading_batch(
        self,
        group_id: int,
        size: int,
        *,
        owner: str,
        batch_id: str,
        now: str,
        claim_timeout: str,
    ) -> List[dict]:
        """原子领取一批待分析文章；过期租约先回收，重复领取不会拿到同一批。"""
        if size <= 0:
            return []
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            # 领取者崩溃后由下一次领取回收；已发出的模型请求无法收回消耗。
            await conn.execute(
                "UPDATE reading_queue SET state = 'pending', batch_id = NULL, "
                "claimed_at = NULL, claimed_by = NULL "
                "WHERE state = 'claimed' AND claimed_at IS NOT NULL AND claimed_at < ?",
                (claim_timeout,),
            )
            rows = await conn.execute_fetchall(
                "SELECT rq.article_id FROM reading_queue rq "
                "JOIN articles a ON a.id = rq.article_id "
                "JOIN subscriptions s ON s.id = a.subscription_id "
                "LEFT JOIN board_state bs ON bs.article_id = a.id "
                "WHERE rq.group_id = ? AND rq.state = 'pending' "
                "AND (rq.next_attempt_at IS NULL OR rq.next_attempt_at <= ?) "
                "AND s.source_group_id = rq.group_id AND s.visible_in_panel = 1 "
                "AND s.ai_filter_enabled = 1 "
                "AND a.duplicate_of IS NULL "
                "AND a.title IS NOT NULL AND TRIM(a.title) != '' "
                "AND COALESCE(a.ai_filter_result, 0) = 0 "
                "AND bs.read_at IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM article_sent x WHERE x.article_id = a.id) "
                "ORDER BY rq.eligible_at ASC, rq.article_id ASC LIMIT ?",
                (group_id, now, size),
            )
            ids = [int(row[0]) for row in rows]
            if not ids:
                await conn.commit()
                return []
            placeholders = ",".join("?" for _ in ids)
            await conn.execute(
                "UPDATE reading_queue SET state = 'claimed', batch_id = ?, "
                "claimed_at = ?, claimed_by = ? "
                f"WHERE state = 'pending' AND article_id IN ({placeholders})",
                [batch_id, now, owner, *ids],
            )
            detail = await conn.execute_fetchall(
                "SELECT a.id, a.title, a.subscription_id, s.name AS subscription_name, "
                "a.fetched_at, a.published_at, rq.group_id, rq.attempts, rq.eligible_at "
                "FROM reading_queue rq JOIN articles a ON a.id = rq.article_id "
                "JOIN subscriptions s ON s.id = a.subscription_id "
                "WHERE rq.batch_id = ? AND rq.state = 'claimed' "
                "ORDER BY rq.eligible_at ASC, a.id ASC",
                (batch_id,),
            )
            await conn.commit()
            return [
                {
                    "id": int(row[0]),
                    "title": row[1] or "",
                    "subscription_id": int(row[2]),
                    "subscription_name": row[3] or "",
                    "fetched_at": row[4] or row[5] or "",
                    "group_id": int(row[6]),
                    "attempts": int(row[7] or 0),
                    "eligible_at": row[8],
                }
                for row in detail
            ]

    async def save_reading_scores(
        self, batch_id: str, scores: List[dict]
    ) -> int:
        """按版本幂等写回评分：只写仍由本批次领取的行，并递增结果版本。"""
        if not scores:
            return 0
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            raw = await conn.execute(
                "SELECT value FROM board_config WHERE key = 'reading_scores_version'"
            )
            row = await raw.fetchone()
            try:
                version = max(0, int(row[0])) + 1 if row and row[0] not in (None, "") else 1
            except (TypeError, ValueError, OverflowError):
                version = 1
            written = 0
            for item in scores:
                article_id = int(item["id"])
                group_id = int(item["group_id"])
                content_score = int(item["content_score"])
                interest_score = item.get("interest_score")
                if interest_score is not None:
                    interest_score = int(interest_score)
                total_score = int(item["total_score"])
                if (
                    not 0 <= content_score <= 100
                    or (interest_score is not None and not 0 <= interest_score <= 100)
                    or not 0 <= total_score <= 100
                ):
                    raise ValueError("reading scores must be between 0 and 100")
                claimed = await conn.execute(
                    "UPDATE reading_queue SET state = 'done', error = NULL "
                    "WHERE article_id = ? AND group_id = ? AND batch_id = ? "
                    "AND state = 'claimed' AND EXISTS ("
                    "SELECT 1 FROM articles a "
                    "JOIN subscriptions s ON s.id = a.subscription_id "
                    "LEFT JOIN board_state bs ON bs.article_id = a.id "
                    "WHERE a.id = reading_queue.article_id "
                    "AND s.source_group_id = reading_queue.group_id "
                    "AND s.visible_in_panel = 1 AND s.ai_filter_enabled = 1 "
                    "AND a.duplicate_of IS NULL "
                    "AND a.title IS NOT NULL AND TRIM(a.title) != '' "
                    "AND COALESCE(a.ai_filter_result, 0) = 0 "
                    "AND bs.read_at IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM article_sent x WHERE x.article_id = a.id)"
                    ")",
                    (article_id, group_id, batch_id),
                )
                if not claimed.rowcount:
                    # 已被回收/换组/重新领取：这一条结果作废，避免覆盖新状态。
                    await conn.execute(
                        "DELETE FROM reading_queue WHERE article_id = ? AND batch_id = ? "
                        "AND state = 'claimed'",
                        (article_id, batch_id),
                    )
                    continue
                await conn.execute(
                    """
                    INSERT INTO reading_scores (
                        article_id, group_id, content_score, interest_score,
                        total_score, level, reason, preference_version,
                        batch_id, scored_at, version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(article_id) DO UPDATE SET
                        group_id = excluded.group_id,
                        content_score = excluded.content_score,
                        interest_score = excluded.interest_score,
                        total_score = excluded.total_score,
                        level = excluded.level,
                        reason = excluded.reason,
                        preference_version = excluded.preference_version,
                        batch_id = excluded.batch_id,
                        scored_at = excluded.scored_at,
                        version = excluded.version
                    """,
                    (
                        article_id,
                        group_id,
                        content_score,
                        interest_score,
                        total_score,
                        str(item.get("level") or reading_level(total_score)),
                        str(item.get("reason") or ""),
                        int(item.get("preference_version") or 0),
                        batch_id,
                        str(item["scored_at"]),
                        version,
                    ),
                )
                written += 1
            if written:
                await conn.execute(
                    "INSERT INTO board_config (key, value) VALUES "
                    "('reading_scores_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (str(version),),
                )
            await conn.commit()
            return written

    async def fail_reading_batch(
        self,
        batch_id: str,
        article_ids: List[int],
        *,
        error: str,
        next_attempt_at: str,
        max_attempts: int,
    ) -> None:
        """失败退避：保留在队列里等下一次；超过次数才标记 failed。"""
        if not article_ids:
            return
        async with self._acquire() as conn:
            placeholders = ",".join("?" for _ in article_ids)
            await conn.execute(
                "UPDATE reading_queue SET attempts = attempts + 1, "
                "state = CASE WHEN attempts + 1 >= ? THEN 'failed' ELSE 'pending' END, "
                "batch_id = NULL, claimed_at = NULL, claimed_by = NULL, "
                "next_attempt_at = ?, error = ? "
                f"WHERE batch_id = ? AND state = 'claimed' "
                f"AND article_id IN ({placeholders})",
                [int(max_attempts), next_attempt_at, error[:500], batch_id, *article_ids],
            )
            await conn.commit()

    async def reading_focus_candidates(
        self,
        group_id: int,
        *,
        since: str,
        min_score: int,
        filter_min_score: int = 0,
        limit: int,
    ) -> List[dict]:
        """24 小时窗口内达到分数线的报道（含已读，作为事件上下文）。

        评分过滤只隐藏当前阈值以下的报道；等于阈值保留。排除焦点总结的订阅
        不进入候选，但仍可正常评分和阅读。
        """
        if limit <= 0:
            return []
        async with self._acquire() as conn:
            rows = await conn.execute_fetchall(
                """
                SELECT a.id, a.title, a.fetched_at, a.published_at, a.link,
                       a.subscription_id, s.name AS subscription_name,
                       rs.total_score, rs.content_score, rs.interest_score,
                       rs.level, rs.reason,
                       (bs.read_at IS NOT NULL OR EXISTS (
                           SELECT 1 FROM article_sent x WHERE x.article_id = a.id
                       )) AS is_read,
                        (SELECT GROUP_CONCAT(DISTINCT ds.name)
                           FROM articles da JOIN subscriptions ds ON ds.id = da.subscription_id
                          WHERE da.duplicate_of = a.id
                            AND ds.source_group_id = rs.group_id
                            AND ds.visible_in_panel = 1
                            AND COALESCE(ds.exclude_from_focus, 0) = 0) AS duplicate_sources
                FROM reading_scores rs
                JOIN articles a ON a.id = rs.article_id
                JOIN subscriptions s ON s.id = a.subscription_id
                LEFT JOIN board_state bs ON bs.article_id = a.id
                WHERE rs.group_id = ? AND rs.total_score >= ?
                  AND a.fetched_at >= ?
                  AND a.duplicate_of IS NULL
                   AND s.source_group_id = rs.group_id AND s.visible_in_panel = 1
                   AND COALESCE(s.exclude_from_focus, 0) = 0
                   AND COALESCE(a.ai_filter_result, 0) = 0
                   AND a.title IS NOT NULL AND TRIM(a.title) != ''
                   AND (s.ai_filter_enabled = 0 OR rs.total_score >= ?)
                  AND NOT EXISTS (
                      SELECT 1 FROM reading_event_reports er WHERE er.article_id = a.id
                  )
                ORDER BY rs.total_score DESC, a.fetched_at DESC, a.id DESC
                LIMIT ?
                """,
                (group_id, int(min_score), since, int(filter_min_score), limit),
            )
            return [
                {
                    "id": int(row[0]),
                    "title": row[1] or "",
                    "fetched_at": row[2] or row[3] or "",
                    "published_at": row[3],
                    "link": row[4] or "",
                    "subscription_id": int(row[5]),
                    "subscription_name": row[6] or "",
                    "total_score": int(row[7]),
                    "content_score": int(row[8]),
                    "interest_score": row[9],
                    "level": row[10],
                    "reason": row[11] or "",
                    "read": bool(row[12]),
                    "duplicate_sources": [
                        name for name in str(row[13] or "").split(",") if name
                    ],
                }
                for row in rows
            ]

    async def reading_recent_events(
        self,
        group_id: int,
        *,
        since: str,
        eligible_only: bool = False,
        filter_min_score: int = 0,
        focus_min_score: int = 0,
    ) -> List[dict]:
        """精简的近期事件索引：只给模型事件标题、概况与最后报道时间。

        Focus 聚合必须只复用仍有合格报道的事件，并对失效概况使用当前有效
        报道的标题；评分提示继续使用原有轻量事件索引。
        """
        if eligible_only:
            events = await self.reading_focus(
                [group_id],
                since=since,
                filter_min_scores={int(group_id): int(filter_min_score)},
                focus_min_score=int(focus_min_score),
            )
            return [
                {
                    "id": event["id"],
                    "title": event["title"],
                    "summary": event["summary"],
                    "score": event["score"],
                    "last_report_at": event["last_report_at"],
                    "summary_version": event["summary_version"],
                    "summary_report_ids": event["summary_report_ids"],
                    "report_ids": event["report_ids"],
                }
                for event in events
                if not event["summary_stale"]
            ][:50]
        async with self._acquire() as conn:
            rows = await conn.execute_fetchall(
                "SELECT id, title, summary, score, last_report_at, summary_version, "
                "summary_report_ids FROM reading_events "
                "WHERE group_id = ? AND last_report_at >= ? "
                "ORDER BY score DESC, last_report_at DESC LIMIT 50",
                (group_id, since),
            )
            return [
                {
                    "id": int(row[0]),
                    "title": row[1] or "",
                    "summary": row[2] or "",
                    "score": int(row[3] or 0),
                    "last_report_at": row[4] or "",
                    "summary_version": int(row[5] or 0),
                    "summary_report_ids": _json_int_list(row[6]),
                }
                for row in rows
            ]

    async def save_reading_focus(
        self,
        group_id: int,
        events: List[dict],
        *,
        filter_min_score: int = 0,
        min_score: int = 0,
        expected_event_versions: Optional[dict[int, int]] = None,
        expected_existing_context: Optional[List[dict]] = None,
        expected_candidates: Optional[List[dict]] = None,
        context_since: Optional[str] = None,
        candidate_limit: int = 0,
        filter_fallback: Optional[int] = None,
        focus_fallback: Optional[int] = None,
        require_all_reports: bool = False,
    ) -> int:
        """按事件幂等写入：已有事件只追加报道，概况版本由调用方决定是否递增。

        写入前重新校验报道是否仍有焦点资格（可见、未历史过滤、未排除焦点、
        分数达到过滤阈值及焦点最低分），避免候选查询与保存之间的状态变化。
        如果提供了请求快照，会在同一写事务中验证已有事件概况版本未变化；
        焦点模型结果还会复核当前有效阈值、完整候选集和已有事件上下文，
        并可要求全部报道仍合格，防止保存受过期输入影响的结果。
        """
        if not events:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            if require_all_reports:
                current_filter, current_focus = await self._current_reading_focus_thresholds(
                    conn,
                    int(group_id),
                    filter_fallback=(
                        int(filter_fallback)
                        if filter_fallback is not None
                        else int(filter_min_score)
                    ),
                    focus_fallback=(
                        int(focus_fallback)
                        if focus_fallback is not None
                        else int(min_score)
                    ),
                )
                if current_filter != int(filter_min_score) or current_focus != int(min_score):
                    await conn.commit()
                    return 0

                if expected_existing_context is not None:
                    current_context = await self._reading_focus_context_snapshot(
                        conn,
                        int(group_id),
                        since=context_since or cutoff,
                        filter_min_score=current_filter,
                        focus_min_score=current_focus,
                    )
                    context_keys = (
                        "id", "title", "summary", "score", "last_report_at",
                        "summary_version", "summary_report_ids", "report_ids",
                    )
                    expected_context = [
                        {key: event.get(key) for key in context_keys}
                        for event in expected_existing_context
                    ]
                    if expected_context != current_context:
                        await conn.commit()
                        return 0

                if expected_candidates is not None:
                    current_candidates = await self._reading_focus_candidate_snapshot(
                        conn,
                        int(group_id),
                        since=context_since or cutoff,
                        filter_min_score=current_filter,
                        focus_min_score=current_focus,
                        limit=candidate_limit,
                    )
                    candidate_keys = (
                        "id", "title", "fetched_at", "subscription_name",
                        "total_score", "duplicate_sources",
                    )
                    expected_candidate_context = [
                        {
                            key: (
                                sorted(item.get(key) or [])
                                if key == "duplicate_sources"
                                else item.get(key)
                            )
                            for key in candidate_keys
                        }
                        for item in expected_candidates
                    ]
                    if expected_candidate_context != current_candidates:
                        await conn.commit()
                        return 0

            if expected_event_versions:
                for event_id, expected_version in expected_event_versions.items():
                    current = await conn.execute(
                        "SELECT summary_version FROM reading_events "
                        "WHERE id = ? AND group_id = ? AND last_report_at >= ?",
                        (int(event_id), int(group_id), cutoff),
                    )
                    row = await current.fetchone()
                    if row is None or int(row[0] or 0) != int(expected_version):
                        await conn.commit()
                        return 0

            saved = 0
            for event in events:
                report_ids = list(dict.fromkeys(
                    int(i) for i in event.get("report_ids") or []
                ))
                if not report_ids:
                    continue
                event_id = event.get("id")
                title = str(event.get("title") or "").strip()[:200] or "未命名事件"
                summary = str(event.get("summary") or "").strip()[:400]
                progress = event.get("progress", False)
                if type(progress) is not bool:
                    continue

                placeholders = ",".join("?" for _ in report_ids)
                valid_rows = await conn.execute_fetchall(
                    "SELECT a.id, a.fetched_at, a.published_at, rs.total_score "
                    "FROM articles a "
                    "JOIN subscriptions s ON s.id = a.subscription_id "
                    "JOIN reading_scores rs ON rs.article_id = a.id "
                    "WHERE a.id IN (" + placeholders + ") "
                    "AND rs.group_id = ? AND s.source_group_id = ? "
                    "AND s.visible_in_panel = 1 AND a.duplicate_of IS NULL "
                    "AND COALESCE(s.exclude_from_focus, 0) = 0 "
                    "AND COALESCE(a.ai_filter_result, 0) = 0 "
                    "AND (s.ai_filter_enabled = 0 OR rs.total_score >= ?) "
                    "AND rs.total_score >= ? "
                    "AND a.fetched_at >= ?",
                    [
                        *report_ids, int(group_id), int(group_id),
                        int(filter_min_score), int(min_score), cutoff,
                    ],
                )
                valid_by_id = {
                    int(row[0]): {
                        "fetched_at": row[1] or row[2],
                        "score": int(row[3] or 0),
                    }
                    for row in valid_rows
                }
                if require_all_reports and len(valid_by_id) != len(report_ids):
                    continue
                report_ids = [article_id for article_id in report_ids if article_id in valid_by_id]
                if not report_ids:
                    continue
                placeholders = ",".join("?" for _ in report_ids)
                summary_ids = [
                    int(i)
                    for i in (event.get("summary_report_ids") or report_ids)
                    if int(i) in valid_by_id
                ]
                if not summary_ids:
                    summary_ids = list(report_ids)

                existing_event = None
                if event_id is not None:
                    try:
                        event_id = int(event_id)
                    except (TypeError, ValueError):
                        continue
                    exists = await conn.execute(
                        "SELECT id, title, summary, sources FROM reading_events "
                        "WHERE id = ? AND group_id = ? AND last_report_at >= ?",
                        (event_id, group_id, cutoff),
                    )
                    existing_event = await exists.fetchone()
                    if existing_event is None:
                        # A disappeared/cross-group event must not silently become a new event.
                        continue

                already = await conn.execute_fetchall(
                    "SELECT article_id, event_id FROM reading_event_reports "
                    "WHERE article_id IN (" + placeholders + ")",
                    report_ids,
                )
                owners = {int(row[0]): int(row[1]) for row in already}
                new_report_ids = [
                    article_id for article_id in report_ids
                    if article_id not in owners
                ]
                if existing_event is None:
                    if not new_report_ids:
                        continue
                    cursor = await conn.execute(
                        "INSERT INTO reading_events (group_id, title, summary, score, "
                        "summary_version, summary_report_ids, sources, first_seen_at, "
                        "last_report_at, summary_at, created_at) "
                        "VALUES (?, ?, ?, 0, 1, ?, '[]', ?, ?, ?, ?)",
                        (
                            group_id, title, summary or title,
                            json.dumps(summary_ids, ensure_ascii=False),
                            now, now, now, now,
                        ),
                    )
                    eid = int(cursor.lastrowid or 0)
                else:
                    eid = int(event_id)
                if new_report_ids:
                    await conn.executemany(
                        "INSERT OR IGNORE INTO reading_event_reports "
                        "(event_id, article_id, group_id, added_at) VALUES (?, ?, ?, ?)",
                        [(eid, article_id, group_id, now) for article_id in new_report_ids],
                    )

                if existing_event is not None:
                    old_summary = str(existing_event[2] or "")
                    update_summary = progress or not old_summary.strip()
                    old_sources = existing_event[3]
                    try:
                        source_names = json.loads(old_sources or "[]")
                    except (TypeError, ValueError):
                        source_names = []
                    if not isinstance(source_names, list):
                        source_names = []
                    try:
                        added_sources = json.loads(str(event.get("sources_json") or "[]"))
                    except (TypeError, ValueError):
                        added_sources = []
                    if not isinstance(added_sources, list):
                        added_sources = []
                    source_json = json.dumps(
                        sorted({str(name) for name in source_names + added_sources if str(name)}),
                        ensure_ascii=False,
                    )
                    await conn.execute(
                        "UPDATE reading_events SET "
                        "title = CASE WHEN ? THEN ? ELSE title END, "
                        "summary = CASE WHEN ? THEN ? ELSE summary END, "
                        "summary_report_ids = CASE WHEN ? THEN ? ELSE summary_report_ids END, "
                        "summary_version = summary_version + ?, "
                        "summary_at = CASE WHEN ? THEN ? ELSE summary_at END, "
                        "sources = ? WHERE id = ? AND group_id = ?",
                        (
                            int(bool(progress or not str(existing_event[1] or "").strip())),
                            title,
                            int(update_summary),
                            summary or title,
                            int(update_summary),
                            json.dumps(summary_ids, ensure_ascii=False),
                            int(update_summary),
                            int(update_summary),
                            now,
                            source_json,
                            eid,
                            group_id,
                        ),
                    )
                else:
                    try:
                        sources = json.loads(str(event.get("sources_json") or "[]"))
                    except (TypeError, ValueError):
                        sources = []
                    if not isinstance(sources, list):
                        sources = []
                    await conn.execute(
                        "UPDATE reading_events SET sources = ? WHERE id = ?",
                        (json.dumps(sorted({str(name) for name in sources if str(name)}),
                                    ensure_ascii=False), eid),
                    )
                await conn.execute(
                    "UPDATE reading_events SET "
                    "first_seen_at = COALESCE((SELECT MIN(COALESCE(a.fetched_at, a.published_at)) "
                    "FROM reading_event_reports er JOIN articles a ON a.id = er.article_id "
                    "WHERE er.event_id = ?), first_seen_at), "
                    "last_report_at = (SELECT MAX(COALESCE(a.fetched_at, a.published_at)) "
                    "FROM reading_event_reports er JOIN articles a ON a.id = er.article_id "
                    "WHERE er.event_id = ?), "
                    "score = COALESCE((SELECT MAX(rs.total_score) "
                    "FROM reading_event_reports er JOIN reading_scores rs ON rs.article_id = er.article_id "
                    "JOIN articles a ON a.id = er.article_id "
                    "WHERE er.event_id = ? AND COALESCE(a.fetched_at, a.published_at) >= ?), 0) "
                    "WHERE id = ? AND group_id = ?",
                    (eid, eid, eid, cutoff, eid, group_id),
                )
                saved += 1
            await conn.commit()
            return saved

    async def update_reading_event_summary(
        self,
        group_id: int,
        event_id: int,
        summary: str,
        report_ids: List[int],
        *,
        title: Optional[str] = None,
        filter_min_score: int = 0,
        min_score: int = 0,
        filter_fallback: Optional[int] = None,
        focus_fallback: Optional[int] = None,
        expected_summary_version: Optional[int] = None,
        expected_context_report_ids: Optional[List[int]] = None,
        context_since: Optional[str] = None,
    ) -> bool:
        """Regenerate a summary only if its thresholds and event context still match."""
        ids = list(dict.fromkeys(int(i) for i in report_ids or []))
        if not ids:
            return False
        cutoff = context_since or (
            datetime.now(timezone.utc) - timedelta(hours=24)
        ).isoformat()
        placeholders = ",".join("?" for _ in ids)
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            current_filter, current_focus = await self._current_reading_focus_thresholds(
                conn,
                int(group_id),
                filter_fallback=(
                    int(filter_fallback)
                    if filter_fallback is not None
                    else int(filter_min_score)
                ),
                focus_fallback=(
                    int(focus_fallback)
                    if focus_fallback is not None
                    else int(min_score)
                ),
            )
            if current_filter != int(filter_min_score) or current_focus != int(min_score):
                await conn.commit()
                return False
            current_event = await conn.execute(
                "SELECT summary_version FROM reading_events WHERE id = ? AND group_id = ?",
                (int(event_id), int(group_id)),
            )
            event_row = await current_event.fetchone()
            if (
                event_row is None
                or (
                    expected_summary_version is not None
                    and int(event_row[0] or 0) != int(expected_summary_version)
                )
            ):
                await conn.commit()
                return False
            if expected_context_report_ids is not None:
                context_rows = await conn.execute_fetchall(
                    "SELECT a.id, s.source_group_id, s.visible_in_panel, "
                    "s.exclude_from_focus, s.ai_filter_enabled, "
                    "COALESCE(a.ai_filter_result, 0), a.duplicate_of, rs.total_score, "
                    "er.group_id, rs.group_id, COALESCE(a.fetched_at, a.published_at) "
                    "FROM reading_event_reports er "
                    "JOIN articles a ON a.id = er.article_id "
                    "JOIN subscriptions s ON s.id = a.subscription_id "
                    "LEFT JOIN reading_scores rs ON rs.article_id = a.id "
                    "WHERE er.event_id = ?",
                    (int(event_id),),
                )
                current_context_ids = set()
                current_score = 0
                last_report_at = ""
                for row in context_rows:
                    total = row[7]
                    if (
                        row[1] is None
                        or int(row[1]) != int(group_id)
                        or not bool(row[2])
                        or bool(row[3])
                        or int(row[5]) != 0
                        or row[6] is not None
                        or total is None
                        or int(total) < current_focus
                        or (bool(row[4]) and int(total) < current_filter)
                        or int(row[8]) != int(group_id)
                        or row[9] is None
                        or int(row[9]) != int(group_id)
                    ):
                        continue
                    current_context_ids.add(int(row[0]))
                    current_score = max(current_score, int(total))
                    last_report_at = max(last_report_at, str(row[10] or ""))
                if (
                    current_context_ids
                    != {int(article_id) for article_id in expected_context_report_ids}
                    or current_score < current_focus
                    or not last_report_at
                    or last_report_at < cutoff
                ):
                    await conn.commit()
                    return False
            valid = await conn.execute_fetchall(
                "SELECT 1 FROM articles a "
                "JOIN subscriptions s ON s.id = a.subscription_id "
                "JOIN reading_scores rs ON rs.article_id = a.id "
                "JOIN reading_event_reports er ON er.article_id = a.id "
                "WHERE a.id IN (" + placeholders + ") AND er.event_id = ? "
                "AND er.group_id = ? AND rs.group_id = ? "
                "AND s.source_group_id = ? AND s.visible_in_panel = 1 "
                "AND a.duplicate_of IS NULL "
                "AND COALESCE(s.exclude_from_focus, 0) = 0 "
                "AND COALESCE(a.ai_filter_result, 0) = 0 "
                "AND (s.ai_filter_enabled = 0 OR rs.total_score >= ?) "
                "AND rs.total_score >= ? AND a.fetched_at >= ?",
                [*ids, int(event_id), int(group_id), int(group_id), int(group_id),
                 int(filter_min_score), int(min_score), cutoff],
            )
            if len(valid) != len(ids):
                await conn.commit()
                return False
            cursor = await conn.execute(
                "UPDATE reading_events SET summary = ?, summary_report_ids = ?, "
                "title = COALESCE(NULLIF(?, ''), title), "
                "summary_version = summary_version + 1, summary_at = ? "
                "WHERE id = ? AND group_id = ?",
                (
                    str(summary or "")[:400],
                    json.dumps(ids, ensure_ascii=False),
                    str(title or "")[:200],
                    datetime.now(timezone.utc).isoformat(),
                    int(event_id),
                    int(group_id),
                ),
            )
            await conn.commit()
            return bool(cursor.rowcount)

    async def reading_focus(
        self,
        group_ids: List[int],
        *,
        since: str,
        filter_min_scores: Optional[dict[int, int]] = None,
        focus_min_score: int = 0,
    ) -> List[dict]:
        """返回窗口内的事件及其有效报道。

        有效报道 = 订阅可见、未历史过滤、未重复、未排除焦点，且当前分数不低于
        所属分组的评分过滤阈值。事件分数、最高分和最新时间按有效报道重算；
        概况引用了已失效报道时隐藏旧概况，直到调度器重新生成。
        """
        groups = [int(g) for g in group_ids]
        if not groups:
            return []
        placeholders = ",".join("?" for _ in groups)
        async with self._acquire() as conn:
            events = await conn.execute_fetchall(
                f"SELECT id, group_id, title, summary, score, summary_version, "
                f"summary_report_ids, first_seen_at, last_report_at, summary_at, sources "
                f"FROM reading_events WHERE group_id IN ({placeholders}) "
                f"AND last_report_at >= ? ORDER BY score DESC, last_report_at DESC, id DESC",
                [*groups, since],
            )
            if not events:
                return []
            ids = [int(row[0]) for row in events]
            id_ph = ",".join("?" for _ in ids)
            reports = await conn.execute_fetchall(
                f"SELECT er.event_id, a.id, a.title, a.link, a.fetched_at, "
                f"a.published_at, a.subscription_id, s.name AS subscription_name, "
                f"s.source_group_id, s.visible_in_panel, s.exclude_from_focus, "
                f"s.ai_filter_enabled, COALESCE(a.ai_filter_result, 0) AS ai_filter_result, "
                f"a.duplicate_of, rs.total_score, "
                f"(bs.read_at IS NOT NULL OR EXISTS ("
                f"SELECT 1 FROM article_sent x WHERE x.article_id = a.id)) AS is_read, "
                f"er.group_id AS relation_group_id, rs.group_id AS score_group_id "
                f"FROM reading_event_reports er "
                f"JOIN articles a ON a.id = er.article_id "
                f"JOIN subscriptions s ON s.id = a.subscription_id "
                f"LEFT JOIN reading_scores rs ON rs.article_id = a.id "
                f"LEFT JOIN board_state bs ON bs.article_id = a.id "
                f"WHERE er.event_id IN ({id_ph}) "
                f"ORDER BY COALESCE(a.fetched_at, a.published_at) DESC, a.id DESC",
                ids,
            )
            thresholds = {int(k): int(v) for k, v in (filter_min_scores or {}).items()}
            event_groups = {int(row[0]): int(row[1]) for row in events}
            by_event: dict[int, List[dict]] = {}
            invalid_reports: dict[int, List[int]] = {}
            for row in reports:
                event_id = int(row[0])
                group_id = int(row[8])
                event_group_id = event_groups.get(event_id)
                total = row[14]
                threshold = thresholds.get(group_id, 0)
                valid = (
                    event_group_id is not None
                    and group_id == event_group_id
                    and row[16] is not None
                    and int(row[16]) == event_group_id
                    and row[17] is not None
                    and int(row[17]) == event_group_id
                    and bool(row[9])
                    and not bool(row[10])
                    and int(row[12]) == 0
                    and row[13] is None
                    and total is not None
                    and int(total) >= int(focus_min_score)
                    and not (bool(row[11]) and int(total) < threshold)
                )
                if not valid:
                    invalid_reports.setdefault(event_id, []).append(int(row[1]))
                    continue
                by_event.setdefault(event_id, []).append(
                    {
                        "id": int(row[1]),
                        "title": row[2] or "",
                        "link": row[3] or "",
                        "fetched_at": row[4] or row[5] or "",
                        "subscription_id": int(row[6]),
                        "subscription_name": row[7] or "",
                        "read": bool(row[15]),
                        "total_score": int(total),
                    }
                )
            result = []
            for row in events:
                event_id = int(row[0])
                group_id = int(row[1])
                items = by_event.get(event_id, [])
                if not items:
                    continue
                score = max(item["total_score"] for item in items)
                if focus_min_score and score < int(focus_min_score):
                    continue
                summary_ids = _json_int_list(row[6])
                valid_ids = {item["id"] for item in items}
                summary = row[3] or ""
                title = row[2] or ""
                stale = False
                top_item = max(
                    items,
                    key=lambda item: (
                        item["total_score"], item["fetched_at"] or "", item["id"]
                    ),
                )
                if summary.strip():
                    source_ids = set(summary_ids) if summary_ids else set(valid_ids) | set(
                        invalid_reports.get(event_id, [])
                    )
                    if not source_ids.issubset(valid_ids):
                        summary = ""
                        stale = True
                        title = top_item["title"] or title
                else:
                    # Invalidated summaries clear both fields; do not keep a title
                    # that may have been generated from excluded reports.
                    title = top_item["title"] or title
                    stale = True
                first_seen = min(item["fetched_at"] for item in items if item["fetched_at"])
                last_report = max(item["fetched_at"] for item in items if item["fetched_at"])
                if not last_report or last_report < since:
                    continue
                result.append(
                    {
                        "id": event_id,
                        "group_id": group_id,
                        "title": title,
                        "summary": summary,
                        "score": score,
                        "summary_version": int(row[5] or 0),
                        "summary_report_ids": summary_ids,
                        "summary_stale": stale,
                        "first_seen_at": first_seen,
                        "last_report_at": last_report,
                        "reports": items,
                        "report_ids": [item["id"] for item in items],
                        "unread_count": sum(1 for item in items if not item["read"]),
                        "sources": sorted({
                            item["subscription_name"] for item in items
                            if item["subscription_name"]
                        }),
                    }
                )
            result.sort(key=lambda event: (event["score"], event["last_report_at"], event["id"]), reverse=True)
            return result

    async def reading_status_counts(self) -> dict:
        async with self._acquire() as conn:
            scored = (
                await conn.execute("SELECT COUNT(*) FROM reading_scores")
            ).fetchone()[0]
            pending = (
                await conn.execute(
                    "SELECT COUNT(*) FROM reading_queue WHERE state IN ('pending', 'claimed')"
                )
            ).fetchone()[0]
            failed = (
                await conn.execute(
                    "SELECT COUNT(*) FROM reading_queue WHERE state = 'failed'"
                )
            ).fetchone()[0]
            version_row = await conn.execute(
                "SELECT value FROM board_config WHERE key = 'reading_scores_version'"
            )
            version = await version_row.fetchone()
            return {
                "scored": int(scored or 0),
                "pending": int(pending or 0),
                "failed": int(failed or 0),
                "version": int(version[0]) if version and version[0] else 0,
            }

    async def list_board_config_prefix(self, prefix: str) -> List[tuple[str, Optional[str]]]:
        async with self._acquire() as conn:
            rows = await conn.execute_fetchall(
                "SELECT key, value FROM board_config WHERE key LIKE ?",
                (prefix + "%",),
            )
            return [(str(row[0]), row[1]) for row in rows]

    async def reading_claim_eligibility(
        self,
        article_ids: List[int],
        *,
        batch_id: Optional[str] = None,
        group_id: Optional[int] = None,
    ) -> List[int]:
        """复核领取的文章是否仍然合格（未读、未推送、未历史过滤、未判重）。"""
        if not article_ids:
            return []
        eligible: List[int] = []
        async with self._acquire() as conn:
            for start in range(0, len(article_ids), 400):
                chunk = [int(i) for i in article_ids[start:start + 400]]
                placeholders = ",".join("?" for _ in chunk)
                clauses = [
                    "a.duplicate_of IS NULL",
                    "a.title IS NOT NULL AND TRIM(a.title) != ''",
                    "COALESCE(a.ai_filter_result, 0) = 0",
                    "s.visible_in_panel = 1",
                    "s.ai_filter_enabled = 1",
                    "s.source_group_id = rq.group_id",
                    "bs.read_at IS NULL",
                    "NOT EXISTS (SELECT 1 FROM article_sent x WHERE x.article_id = a.id)",
                ]
                params: List[Any] = list(chunk)
                if batch_id is not None:
                    clauses.append("rq.batch_id = ? AND rq.state = 'claimed'")
                    params.append(batch_id)
                if group_id is not None:
                    clauses.append("rq.group_id = ?")
                    params.append(int(group_id))
                rows = await conn.execute_fetchall(
                    "SELECT a.id FROM articles a "
                    "JOIN subscriptions s ON s.id = a.subscription_id "
                    "JOIN reading_queue rq ON rq.article_id = a.id "
                    "LEFT JOIN board_state bs ON bs.article_id = a.id "
                    "WHERE a.id IN (" + placeholders + ") "
                    "AND " + " AND ".join(clauses),
                    params,
                )
                eligible.extend(int(row[0]) for row in rows)
        return eligible

    async def drop_reading_claims(self, batch_id: str, article_ids: List[int]) -> None:
        """复核失败的行直接离开队列，不覆盖任何阅读状态。"""
        if not article_ids:
            return
        async with self._acquire() as conn:
            placeholders = ",".join("?" for _ in article_ids)
            await conn.execute(
                "DELETE FROM reading_queue WHERE batch_id = ? AND state = 'claimed' "
                f"AND article_id IN ({placeholders})",
                [batch_id, *article_ids],
            )
            await conn.commit()

    async def defer_reading_batch(
        self, batch_id: str, article_ids: List[int], next_attempt_at: str
    ) -> None:
        """模型不可用或调度中断：退回队列但不计失败次数。"""
        if not article_ids:
            return
        async with self._acquire() as conn:
            placeholders = ",".join("?" for _ in article_ids)
            await conn.execute(
                "UPDATE reading_queue SET state = 'pending', batch_id = NULL, "
                "claimed_at = NULL, claimed_by = NULL, next_attempt_at = ? "
                f"WHERE batch_id = ? AND state = 'claimed' "
                f"AND article_id IN ({placeholders})",
                [next_attempt_at, batch_id, *article_ids],
            )
            await conn.commit()

    async def get_article_content(self, article_id: int) -> str:
        async with self._acquire() as conn:
            row = await conn.execute(
                "SELECT content FROM articles WHERE id = ?", (article_id,)
            )
            result = await row.fetchone()
            return str(result[0] or "") if result else ""

    async def clear_reading_group(self, group_id: int) -> None:
        """删除分组时清掉它的事件、报道关联与分组偏好配置。"""
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute("DELETE FROM reading_queue WHERE group_id = ?", (group_id,))
            await conn.execute("DELETE FROM reading_scores WHERE group_id = ?", (group_id,))
            await conn.execute(
                "DELETE FROM reading_event_reports WHERE group_id = ?", (group_id,)
            )
            await conn.execute(
                "DELETE FROM reading_events WHERE group_id = ?", (group_id,)
            )
            await conn.execute(
                "DELETE FROM board_config WHERE key IN (?, ?, ?)",
                (
                    f"reading_group:{group_id}",
                    f"group_in_all:{group_id}",
                    f"reading_focus_last:{group_id}",
                ),
            )
            await conn.commit()

    async def invalidate_reading_for_subscription(self, subscription_id: int) -> int:
        """换组/删除订阅时丢弃失效关联：评分、队列、事件报道都不跨组沿用。"""
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            article_ids = [
                int(row[0])
                for row in await conn.execute_fetchall(
                    "SELECT id FROM articles WHERE subscription_id = ?",
                    (subscription_id,),
                )
            ]
            removed = await self._invalidate_reading_articles(conn, article_ids)
            await conn.commit()
            return removed

    @staticmethod
    async def _invalidate_reading_articles(
        conn: aiosqlite.Connection,
        article_ids: List[int],
        *,
        clear_feedback: bool = False,
    ) -> int:
        if not article_ids:
            return 0
        removed = 0
        for start in range(0, len(article_ids), 400):
            chunk = article_ids[start:start + 400]
            placeholders = ",".join("?" for _ in chunk)
            affected = await conn.execute_fetchall(
                "SELECT DISTINCT event_id FROM reading_event_reports "
                f"WHERE article_id IN ({placeholders})",
                chunk,
            )
            affected_ids = [int(row[0]) for row in affected]
            await conn.execute(
                f"DELETE FROM reading_event_reports WHERE article_id IN ({placeholders})",
                chunk,
            )
            await conn.execute(
                f"DELETE FROM reading_scores WHERE article_id IN ({placeholders})",
                chunk,
            )
            cur = await conn.execute(
                f"DELETE FROM reading_queue WHERE article_id IN ({placeholders})",
                chunk,
            )
            removed += cur.rowcount or 0
            if clear_feedback:
                await conn.execute(
                    f"UPDATE board_state SET feedback = 0 WHERE article_id IN ({placeholders})",
                    chunk,
                )
            for event_id in affected_ids:
                await conn.execute(
                    "UPDATE reading_events SET sources = '[]', "
                    "summary = '', summary_report_ids = '[]', summary_at = NULL, "
                    "summary_version = summary_version + 1, "
                    "first_seen_at = (SELECT MIN(COALESCE(a.fetched_at, a.published_at)) "
                    "FROM reading_event_reports er JOIN articles a ON a.id = er.article_id "
                    "WHERE er.event_id = ?), "
                    "last_report_at = (SELECT MAX(COALESCE(a.fetched_at, a.published_at)) "
                    "FROM reading_event_reports er JOIN articles a ON a.id = er.article_id "
                    "WHERE er.event_id = ?), "
                    "score = COALESCE((SELECT MAX(rs.total_score) "
                    "FROM reading_event_reports er JOIN reading_scores rs ON rs.article_id = er.article_id "
                    "WHERE er.event_id = ?), 0) WHERE id = ?",
                    (event_id, event_id, event_id, event_id),
                )
                await conn.execute(
                    "DELETE FROM reading_events WHERE id = ? AND NOT EXISTS ("
                    "SELECT 1 FROM reading_event_reports WHERE event_id = ?)",
                    (event_id, event_id),
                )
        return removed

    # ==================== AI Request Log Operations ====================

    async def add_ai_request_log(
        self,
        *,
        kind: str,
        created_at: str,
        provider: str = "",
        model: str = "",
        status: str = "ok",
        error: str = "",
        duration_ms: int = 0,
        group_id: Optional[int] = None,
        subscription_id: Optional[int] = None,
        batch_index: Optional[int] = None,
        article_count: int = 0,
        duplicate_count: int = 0,
        system_prompt: str = "",
        prompt: str = "",
        output: str = "",
        truncated: bool = False,
    ) -> int:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO ai_request_log (
                    created_at, kind, provider, model, status, error, duration_ms,
                    group_id, subscription_id, batch_index, article_count,
                    duplicate_count, system_prompt, prompt, output, truncated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at, kind, provider, model, status, error, int(duration_ms),
                    group_id, subscription_id, batch_index, int(article_count),
                    int(duplicate_count), system_prompt, prompt, output,
                    1 if truncated else 0,
                ),
            )
            await conn.commit()
            return cursor.lastrowid or 0

    async def list_ai_request_logs(
        self,
        kind: Optional[str] = None,
        q: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[dict], int]:
        """列表只返回元信息，不拉大字段；详情用 get_ai_request_log。"""
        where, params = [], []
        if kind in ("summary", "filter", "reading_score", "reading_focus"):
            where.append("l.kind = ?")
            params.append(kind)
        if q:
            where.append(
                "(l.model LIKE ? OR l.provider LIKE ? OR l.error LIKE ? "
                "OR l.output LIKE ? OR l.system_prompt LIKE ?)"
            )
            like = f"%{q}%"
            params.extend([like] * 5)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        async with self._acquire() as conn:
            total = (
                await (
                    await conn.execute(
                        "SELECT COUNT(*) FROM ai_request_log l" + clause, params
                    )
                ).fetchone()
            )[0]
            rows = await (
                await conn.execute(
                    """
                    SELECT l.id, l.created_at, l.kind, l.provider, l.model, l.status,
                           l.error, l.duration_ms, l.group_id, l.subscription_id,
                           l.batch_index, l.article_count, l.duplicate_count, l.truncated,
                           g.name AS group_name, s.name AS subscription_name
                    FROM ai_request_log l
                    LEFT JOIN groups g ON g.id = l.group_id
                    LEFT JOIN subscriptions s ON s.id = l.subscription_id
                    """
                    + clause
                    + " ORDER BY l.id DESC LIMIT ? OFFSET ?",
                    params + [max(1, min(int(limit), 200)), max(0, int(offset))],
                )
            ).fetchall()
            return [dict(r) for r in rows], int(total)

    async def get_ai_request_log(self, log_id: int) -> Optional[dict]:
        async with self._acquire() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT l.*, g.name AS group_name, s.name AS subscription_name
                    FROM ai_request_log l
                    LEFT JOIN groups g ON g.id = l.group_id
                    LEFT JOIN subscriptions s ON s.id = l.subscription_id
                    WHERE l.id = ?
                    """,
                    (log_id,),
                )
            ).fetchone()
            return dict(row) if row else None

    async def delete_ai_request_logs(self) -> int:
        async with self._acquire() as conn:
            cursor = await conn.execute("DELETE FROM ai_request_log")
            await conn.commit()
            return cursor.rowcount or 0

    async def cleanup_ai_request_logs(
        self, retention_days: int = 7, max_entries: int = 500
    ) -> int:
        """按时间和条数双上限清理日志：超过天数的删除，再裁到最近 max_entries 条。"""
        deleted = 0
        cutoff = self._retention_cutoff(max(1, int(retention_days))).isoformat()
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "DELETE FROM ai_request_log WHERE created_at IS NOT NULL AND created_at < ?",
                (cutoff,),
            )
            deleted += cursor.rowcount or 0
            if int(max_entries) > 0:
                cursor = await conn.execute(
                    """
                    DELETE FROM ai_request_log
                    WHERE id NOT IN (
                        SELECT id FROM ai_request_log ORDER BY id DESC LIMIT ?
                    )
                    """,
                    (int(max_entries),),
                )
                deleted += cursor.rowcount or 0
            await conn.commit()
        return deleted

    # ==================== Cleanup Operations ====================

    async def cleanup_old_articles(
        self, retention_days: int = 30, keep_min_articles: int = 0
    ) -> int:
        """清理旧文章。

        两个条件同时满足才删除：
          1) 普通文章按 fetched_at 计算 retention_days；
          2) 该订阅源内比它更新的文章数已达到 keep_min_articles。
        keep_min_articles=0 表示不保留下限，只看时间条件。
        """
        cutoff = self._retention_cutoff(retention_days).isoformat()
        keep = max(0, int(keep_min_articles or 0))
        async with self._acquire() as conn:
            # Candidate selection and all dependent-row cleanup must share one
            # transaction so another process cannot add a relation mid-cleanup.
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute("DROP TABLE IF EXISTS temp._airss_cleanup_ids")
            await conn.execute(
                "CREATE TEMP TABLE _airss_cleanup_ids (id INTEGER PRIMARY KEY)"
            )
            # 每个订阅源按抓取时间倒序编号；超过保留下限且超过时间窗的才进入候选。
            await conn.execute(
                """
                INSERT INTO _airss_cleanup_ids (id)
                SELECT id FROM (
                    SELECT id,
                           COALESCE(fetched_at, published_at) AS ts,
                           ROW_NUMBER() OVER (
                                PARTITION BY subscription_id
                                ORDER BY COALESCE(fetched_at, published_at) DESC, id DESC
                            ) AS rn
                    FROM articles
                )
                WHERE ts IS NOT NULL AND ts < ?
                  AND (? <= 0 OR rn > ?)
                """,
                (cutoff, keep, keep),
            )
            # 连带清理面板/推送的附属行，避免孤儿记录。
            # 老库或独立测试库里某些面板表可能还没建，按实际存在的表处理。
            cursor = await conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
            existing = {str(r[0]) for r in await cursor.fetchall()}
            for table, column in (
                ("article_sent", "article_id"),
                ("article_notes", "article_id"),
                ("article_translations", "article_id"),
                ("article_covers", "article_id"),
                ("board_state", "article_id"),
            ):
                if table not in existing:
                    continue
                await conn.execute(
                    f"DELETE FROM {table} "
                    f"WHERE {column} IN (SELECT id FROM _airss_cleanup_ids)"
                )
            # 智能阅读的评分/队列/事件关联同样不能留下孤儿行。
            cleanup_ids = [
                int(r[0])
                for r in await conn.execute_fetchall(
                    "SELECT id FROM _airss_cleanup_ids"
                )
            ]
            await self._invalidate_reading_articles(conn, cleanup_ids)
            cursor = await conn.execute(
                "DELETE FROM articles WHERE id IN (SELECT id FROM _airss_cleanup_ids)"
            )
            deleted = cursor.rowcount or 0
            # 保留文章被清理后，让还留着的重复文章回到列表。
            await conn.execute(
                "UPDATE articles SET duplicate_of = NULL "
                "WHERE duplicate_of IS NOT NULL "
                "AND duplicate_of NOT IN (SELECT id FROM articles)"
            )
            await conn.execute("DROP TABLE IF EXISTS temp._airss_cleanup_ids")
            await conn.commit()
            return deleted
