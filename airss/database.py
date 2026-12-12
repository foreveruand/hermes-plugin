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
from .schema import (
    ARTICLE_COLUMNS, BOARD_SCHEMA, DRAIN_SCHEMA, MIGRATIONS, SUBSCRIPTION_COLUMNS,
    batch_size, reviewable_title,
)

logger = logging.getLogger("airss")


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
                await conn.create_function("reviewable_title", 1, reviewable_title)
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
        await conn.executescript(DRAIN_SCHEMA)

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
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_articles_batch_pending "
            "ON articles(subscription_id, ai_filter_batch_state, id)"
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

    async def _validate_batch_config(self, conn: aiosqlite.Connection) -> None:
        cursor = await conn.execute(
            "SELECT value FROM board_config WHERE key = 'ai_filter_batch_size'"
        )
        row = await cursor.fetchone()
        if row and batch_size(row[0]) > 0:
            return
        active = await conn.execute(
            "SELECT 1 FROM subscriptions WHERE ai_filter_enabled AND ai_filter_batch_enabled LIMIT 1"
        )
        if await active.fetchone():
            raise ValueError(
                "ai_filter_batch_enabled requires a positive global ai_filter_batch_size"
            )

    async def add_subscription(self, sub: RSSSubscription) -> int:
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(
                """
                INSERT INTO subscriptions (
                    name, url, interval, source_group_id, cookies, black_keyword,
                    content_to_remove, max_image_number, ai_summary_enabled,
                    ai_filter_enabled, ai_filter_prompt, ai_filter_ref_count,
                    ai_filter_batch_enabled, enable_proxy, stop
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub.name, sub.url, sub.interval, sub.source_group_id,
                    sub.cookies, sub.black_keyword, sub.content_to_remove,
                    sub.max_image_number, sub.ai_summary_enabled, sub.ai_filter_enabled,
                    (sub.ai_filter_prompt or "").strip() or None,
                    max(0, int(sub.ai_filter_ref_count or 0)),
                    sub.ai_filter_batch_enabled, sub.enable_proxy, sub.stop,
                ),
            )
            if sub.ai_filter_enabled and sub.ai_filter_batch_enabled:
                await self._validate_batch_config(conn)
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
            ai_filter_prompt=row["ai_filter_prompt"],
            ai_filter_ref_count=row["ai_filter_ref_count"] or 0,
            ai_filter_batch_enabled=bool(row["ai_filter_batch_enabled"]),
            ai_filter_drain_through_id=row["ai_filter_drain_through_id"],
            ai_filter_drain_batch_size=row["ai_filter_drain_batch_size"],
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
            await conn.execute(
                """
                UPDATE subscriptions SET
                    name = ?, url = ?, interval = ?, source_group_id = ?,
                    cookies = ?, black_keyword = ?, content_to_remove = ?,
                    max_image_number = ?, ai_summary_enabled = ?,
                    ai_filter_enabled = ?, ai_filter_prompt = ?, ai_filter_ref_count = ?,
                    ai_filter_batch_enabled = ?,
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
                    (sub.ai_filter_prompt or "").strip() or None,
                    max(0, int(sub.ai_filter_ref_count or 0)),
                    1 if sub.ai_filter_batch_enabled else 0,
                    1 if sub.enable_proxy else 0,
                    1 if sub.stop else 0,
                    sub.error_count,
                    sub.last_fetch.isoformat() if sub.last_fetch else None,
                    sub.etag,
                    sub.last_modified,
                    sub.id,
                ),
            )
            if sub.ai_filter_enabled and sub.ai_filter_batch_enabled:
                await self._validate_batch_config(conn)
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
            mode_change = key in ("ai_filter_enabled", "ai_filter_batch_enabled")
            if mode_change:
                await conn.execute("BEGIN IMMEDIATE")
            await conn.execute(
                f"UPDATE subscriptions SET {key} = ? WHERE id = ?",
                (value, subscription_id),
            )
            if mode_change and value:
                await self._validate_batch_config(conn)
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
                        link_key, title_key, date_key, duplicate_of,
                        ai_filter_batch_state
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        CASE WHEN ? IS NULL AND EXISTS (
                            SELECT 1 FROM subscriptions
                            WHERE id = ? AND ai_filter_enabled = 1
                            AND ai_filter_batch_enabled = 1
                        ) THEN 1 ELSE 0 END
                    )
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
                        article.duplicate_of,
                        article.subscription_id,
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
            "AND a.ai_filter_batch_state != 1 "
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

    async def get_unchecked_articles(
        self, subscription_id: int, limit: int = 50, exclude_ids: Optional[List[int]] = None
    ) -> List[RSSArticle]:
        """该订阅里还没跑过 AI 判定的文章，按抓取时间倒序（用于补跑积压）。"""
        if limit <= 0:
            return []
        async with self._acquire() as conn:
            params: List[Any] = [subscription_id]
            exclude_clause = ""
            if exclude_ids:
                placeholders = ",".join("?" * len(exclude_ids))
                exclude_clause = f"AND id NOT IN ({placeholders})"
                params.extend(exclude_ids)
            params.append(limit)
            cursor = await conn.execute(
                f"""
                SELECT * FROM articles
                WHERE subscription_id = ?
                AND ai_filter_result IS NULL
                AND ai_filter_batch_state != 1
                AND duplicate_of IS NULL
                AND title IS NOT NULL AND title != ''
                {exclude_clause}
                ORDER BY fetched_at DESC, id DESC
                LIMIT ?
                """,
                params,
            )
            rows = await cursor.fetchall()
            return [self._row_to_article(row) for row in rows]

    async def get_unsent_articles(self, subscription_id: int) -> List[RSSArticle]:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM articles
                WHERE subscription_id = ? AND is_sent = 0
                AND ai_filter_batch_state != 1
                AND duplicate_of IS NULL
                ORDER BY published_at DESC, fetched_at DESC
                """,
                (subscription_id,),
            )
            rows = await cursor.fetchall()
            return [self._row_to_article(row) for row in rows]

    async def get_recent_articles(
        self, subscription_id: Optional[int] = None, limit: int = 20, *, for_digest: bool = False
    ) -> List[RSSArticle]:
        query = "SELECT * FROM articles WHERE duplicate_of IS NULL AND ai_filter_batch_state != 1"
        params = []
        if subscription_id:
            query += " AND subscription_id = ?"
            params.append(subscription_id)
        if for_digest:
            query += " AND (ai_filter_batch_state != 2 OR ai_filter_result = 0)"
        async with self._acquire() as conn:
            cursor = await conn.execute(query + " ORDER BY fetched_at DESC LIMIT ?", [*params, limit])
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
                        AND ai_filter_batch_state != 1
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
                    AND ai_filter_batch_state != 1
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
                AND a.ai_filter_batch_state != 1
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
                    if self._normalize_datetime(
                        a.ai_filter_checked_at
                        if a.ai_filter_batch_state == 2 and a.ai_filter_checked_at
                        else (a.published_at or a.fetched_at)
                    ) >= cutoff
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
                return RSSGroup(
                    id=row["id"],
                    name=row["name"],
                    schedules=json.loads(row["schedules"] or "[]"),
                    persona_id=row["persona_id"],
                    persona_prompt=row["persona_prompt"],
                    summary_model=row["summary_model"],
                )
            return None

    async def get_all_groups(self) -> List[RSSGroup]:
        async with self._acquire() as conn:
            cursor = await conn.execute("SELECT * FROM groups ORDER BY id ASC")
            rows = await cursor.fetchall()
            return [
                RSSGroup(
                    id=row["id"],
                    name=row["name"],
                    schedules=json.loads(row["schedules"] or "[]"),
                    persona_id=row["persona_id"],
                    persona_prompt=row["persona_prompt"],
                    summary_model=row["summary_model"],
                )
                for row in rows
            ]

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
            if key == "ai_filter_batch_size":
                await conn.execute("BEGIN IMMEDIATE")
            if value is None:
                await conn.execute("DELETE FROM board_config WHERE key = ?", (key,))
            else:
                await conn.execute(
                    "INSERT INTO board_config (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
            if key == "ai_filter_batch_size":
                await self._validate_batch_config(conn)
            await conn.commit()

    # ==================== AI Filter Cache Operations ====================

    async def get_filter_cache(
        self, article_ids: List[int], *, pending: bool
    ) -> dict[int, Optional[bool]]:
        """Read eligibility and cached answers from the same snapshot under the filter lock."""
        if not article_ids:
            return {}
        async with self._acquire() as conn:
            placeholders = ",".join("?" * len(article_ids))
            cursor = await conn.execute(
                f"""
                SELECT id, ai_filter_result FROM articles
                WHERE id IN ({placeholders}) AND (ai_filter_batch_state = 1) = ?
                """,
                [*article_ids, pending],
            )
            rows = await cursor.fetchall()
            return {aid: bool(value) if value is not None else None for aid, value in rows}

    async def set_article_ai_filter_results(
        self, results: dict[int, bool], release_pending: bool = False
    ) -> List[int]:
        if not results:
            return []
        checked_at = datetime.now(timezone.utc).isoformat()
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            released_ids: List[int] = []
            if release_pending:
                ids = list(results)
                placeholders = ",".join("?" * len(ids))
                cursor = await conn.execute(
                    f"SELECT id FROM articles WHERE ai_filter_batch_state = 1 "
                    f"AND id IN ({placeholders}) ORDER BY id ASC",
                    ids,
                )
                released_ids = [int(row[0]) for row in await cursor.fetchall()]
            await conn.executemany(
                "UPDATE articles SET ai_filter_result = ?, ai_filter_checked_at = ?, "
                "ai_filter_batch_state = CASE WHEN ? THEN 2 ELSE ai_filter_batch_state END "
                "WHERE id = ? AND ai_filter_batch_state = ?",
                [
                    (is_dup, checked_at, release_pending, aid, int(release_pending))
                    for aid, is_dup in results.items()
                ],
            )
            await conn.commit()
            return released_ids

    async def get_pending_ai_filter_articles(
        self,
        subscription_id: int,
        limit: int,
        *,
        through_id: int,
        after_id: int,
        retry_before: str,
    ) -> List[RSSArticle]:
        """Get eligible pending articles in stable insertion/FIFO order."""
        if limit <= 0:
            return []
        async with self._acquire() as conn:
            # Filtering uses only IDs and titles. A malformed date or body must not
            # prevent another article from being reviewed.
            rows = await conn.execute_fetchall(
                "SELECT id, title FROM articles WHERE subscription_id = ? "
                "AND ai_filter_batch_state = 1 AND duplicate_of IS NULL AND reviewable_title(title) "
                "AND id > ? AND id <= ? AND (ai_filter_checked_at IS NULL OR ai_filter_checked_at <= ?) "
                "ORDER BY id LIMIT ?",
                (subscription_id, after_id, through_id, retry_before, limit),
            )
            return [RSSArticle(id=aid, subscription_id=subscription_id, title=title) for aid, title in rows]

    async def get_pending_ai_filter_max_id(self, subscription_id: int) -> Optional[int]:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT MAX(id) FROM articles "
                "WHERE subscription_id = ? AND ai_filter_batch_state = 1",
                (subscription_id,),
            )
            return (await cursor.fetchone())[0]

    async def get_due_drains(self, retry_before: str) -> List[RSSSubscription]:
        """A config change wakes the owner even for a paused feed or a long fetch interval."""
        async with self._acquire() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM subscriptions s WHERE s.ai_filter_drain_through_id IS NOT NULL
                AND EXISTS (
                    SELECT 1 FROM articles a WHERE a.subscription_id = s.id
                    AND a.ai_filter_batch_state = 1 AND a.id <= s.ai_filter_drain_through_id
                    AND reviewable_title(a.title) AND a.duplicate_of IS NULL
                    AND (a.ai_filter_checked_at IS NULL OR a.ai_filter_checked_at <= ?)
                )
                """,
                (retry_before,),
            )
            return [self._row_to_sub(row) for row in await cursor.fetchall()]

    async def previous_drains(self, subscription_id: int) -> List[tuple[int, int]]:
        async with self._acquire() as conn:
            cursor = await conn.execute(
                "SELECT through_id, batch_size FROM ai_filter_previous_drains "
                "WHERE subscription_id = ? ORDER BY through_id", (subscription_id,)
            )
            return [(cutoff, size) for cutoff, size in await cursor.fetchall()]

    async def record_batch_review_failure(
        self, article_ids: List[int], *, attempted_at: Optional[datetime] = None
    ) -> None:
        """Persist a bounded retry delay without marking an article as reviewed."""
        if not article_ids:
            return
        checked_at = (attempted_at or datetime.now(timezone.utc)).isoformat()
        placeholders = ",".join("?" * len(article_ids))
        async with self._acquire() as conn:
            await conn.execute(
                f"UPDATE articles SET ai_filter_checked_at = ? "
                f"WHERE ai_filter_batch_state = 1 AND id IN ({placeholders})",
                [checked_at, *article_ids],
            )
            await conn.commit()

    async def clear_ai_filter_drain_if_complete(
        self, subscription_id: int, cutoff_id: int
    ) -> bool:
        """Clear only the exact drain generation whose pending work is finished."""
        async with self._acquire() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(
                "UPDATE subscriptions SET ai_filter_drain_through_id = NULL, "
                "ai_filter_drain_batch_size = NULL "
                "WHERE id = ? AND ai_filter_drain_through_id = ? AND NOT EXISTS ("
                "SELECT 1 FROM articles WHERE subscription_id = ? "
                "AND ai_filter_batch_state = 1 AND id <= ?)",
                (subscription_id, cutoff_id, subscription_id, cutoff_id),
            )
            if cursor.rowcount:
                await conn.execute(
                    "DELETE FROM ai_filter_previous_drains WHERE subscription_id = ?", (subscription_id,)
                )
            await conn.commit()
            return bool(cursor.rowcount)

    async def get_subscription_ai_filter_candidates(
        self, subscription_id: int, exclude_article_ids: List[int], limit: int = 50
    ) -> List[Tuple[int, str]]:
        """同一订阅源内、最近的参考文章（用于 AI 主题去重）。

        只取该订阅源自己的文章，不跨订阅源、也不跨分组；按 fetched_at 倒序取
        limit 条。跨订阅源的重复由入库时的确定性判重负责。
        已判定为重复（ai_filter_result=1）的文章不再作为参考。
        """
        if subscription_id <= 0 or limit <= 0:
            return []
        async with self._acquire() as conn:
            params: List[Any] = [subscription_id]
            exclude_clause = ""
            if exclude_article_ids:
                placeholders = ",".join("?" * len(exclude_article_ids))
                exclude_clause = f"AND id NOT IN ({placeholders})"
                params.extend(exclude_article_ids)
            params.append(limit)
            cursor = await conn.execute(
                f"""
                SELECT id, title FROM articles
                WHERE subscription_id = ?
                AND title IS NOT NULL AND title != ''
                AND duplicate_of IS NULL
                AND ai_filter_batch_state != 1
                AND (ai_filter_result IS NULL OR ai_filter_result = 0)
                {exclude_clause}
                ORDER BY fetched_at DESC, id DESC
                LIMIT ?
                """,
                params,
            )
            rows = await cursor.fetchall()
            return [(int(r["id"]), str(r["title"])) for r in rows]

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
        if kind in ("summary", "filter"):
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
          1) 普通文章按 fetched_at、批量过滤释放的文章按 ai_filter_checked_at
             计算 retention_days，避免刚释放的旧文章被立即清理；
          2) 该订阅源内比它更新的文章数已达到 keep_min_articles。
        keep_min_articles=0 表示不保留下限，只看时间条件。
        """
        cutoff = self._retention_cutoff(retention_days).isoformat()
        keep = max(0, int(keep_min_articles or 0))
        async with self._acquire() as conn:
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
                           CASE WHEN ai_filter_batch_state = 2
                                THEN COALESCE(ai_filter_checked_at, fetched_at, published_at)
                                ELSE COALESCE(fetched_at, published_at)
                           END AS ts,
                           ROW_NUMBER() OVER (
                                PARTITION BY subscription_id
                                ORDER BY CASE WHEN ai_filter_batch_state = 2
                                              THEN COALESCE(ai_filter_checked_at, fetched_at, published_at)
                                              ELSE COALESCE(fetched_at, published_at)
                                         END DESC, id DESC
                            ) AS rn
                    FROM articles
                    WHERE ai_filter_batch_state != 1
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
