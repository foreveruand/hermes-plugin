"""Shared SQLite schema for the dashboard and the gateway."""

SUBSCRIPTION_COLUMNS = {
    "interval": "INTEGER DEFAULT 5",
    "source_group_id": "INTEGER DEFAULT 1",
    "cookies": "TEXT",
    "black_keyword": "TEXT",
    "content_to_remove": "TEXT",
    "max_image_number": "INTEGER DEFAULT 0",
    "ai_summary_enabled": "INTEGER DEFAULT 0",
    "ai_filter_enabled": "INTEGER NOT NULL DEFAULT 0",
    # 排除焦点总结：只阻止文章进入今日焦点，不影响评分、阅读、推送或总结。
    "exclude_from_focus": "INTEGER NOT NULL DEFAULT 0",
    # 旧版独立 AI 过滤的列保留用于历史数据查询，不再参与业务写入。
    "ai_filter_prompt": "TEXT",
    "ai_filter_ref_count": "INTEGER NOT NULL DEFAULT 0",
    "ai_filter_batch_enabled": "INTEGER NOT NULL DEFAULT 0",
    "ai_filter_drain_through_id": "INTEGER",
    "ai_filter_drain_batch_size": "INTEGER",
    "enable_proxy": "INTEGER DEFAULT 0",
    "stop": "INTEGER DEFAULT 0",
    "error_count": "INTEGER DEFAULT 0",
    "last_fetch": "TEXT",
    "etag": "TEXT",
    "last_modified": "TEXT",
    "visible_in_panel": "INTEGER NOT NULL DEFAULT 1",
}

ARTICLE_COLUMNS = {
    "content": "TEXT",
    "guid": "TEXT",
    "author": "TEXT DEFAULT ''",
    "is_sent": "INTEGER DEFAULT 0",
    "image_urls": "TEXT",
    "content_hash": "TEXT",
    # 历史 AI 过滤结果只用于「已过滤」查询和交付排除；不再写入新状态。
    "ai_filter_result": "INTEGER",
    "ai_filter_checked_at": "TEXT",
    "ai_filter_batch_state": "INTEGER NOT NULL DEFAULT 0",
    "link_key": "TEXT",
    "title_key": "TEXT",
    "date_key": "TEXT",
    "duplicate_of": "INTEGER",
}

MIGRATIONS = {
    "subscriptions": SUBSCRIPTION_COLUMNS,
    "articles": ARTICLE_COLUMNS,
    "board_state": {"starred": "INTEGER NOT NULL DEFAULT 0"},
    "article_covers": {"embed_url": "TEXT"},
    "groups": {"persona_prompt": "TEXT", "summary_model": "TEXT"},
    "translate_config": {"model": "TEXT"},
    # 事件概况的来源报道：分数过滤/排除焦点导致来源失效时，旧概况必须隐藏。
    "reading_events": {"summary_report_ids": "TEXT DEFAULT '[]'"},
}


# ---------------------------------------------------------------------------
# 智能阅读（reading）
#
# 评分队列、文章评分与「今日焦点」事件都按 profile 库幂等建表；文章一律用
# articles.id 关联，重复执行不会重复入队。队列里只保存分析生命周期，已读
# 语义仍只看 board_state.read_at 与 article_sent（推送成功即已读）。
#
# 图片分组只决定阅读入口；这里不再有任何 group_in_all 排除。旧版图片分组
# 触发器与批次审核触发器在升级时必须删除，避免它们继续清理评分/队列。
# ---------------------------------------------------------------------------

READING_SCHEMA = """
DROP TRIGGER IF EXISTS airss_reading_subscription_group_change;
DROP TRIGGER IF EXISTS airss_reading_article_invalidated;
DROP TRIGGER IF EXISTS airss_reading_article_deleted;
DROP TRIGGER IF EXISTS airss_reading_hidden_subscription;
DROP TRIGGER IF EXISTS airss_reading_excluded_from_focus;
DROP TRIGGER IF EXISTS airss_reading_image_group;
DROP TRIGGER IF EXISTS airss_reading_image_group_update;
DROP TRIGGER IF EXISTS airss_capture_drain;
DROP TRIGGER IF EXISTS airss_clear_previous_drains;

CREATE TABLE IF NOT EXISTS reading_queue (
    article_id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL,
    subscription_id INTEGER NOT NULL,
    eligible_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    batch_id TEXT,
    claimed_at TEXT,
    claimed_by TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_reading_queue_group
    ON reading_queue(group_id, state, eligible_at);

CREATE TABLE IF NOT EXISTS reading_scores (
    article_id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL,
    content_score INTEGER NOT NULL,
    interest_score INTEGER,
    total_score INTEGER NOT NULL,
    level TEXT NOT NULL,
    reason TEXT DEFAULT '',
    preference_version INTEGER NOT NULL DEFAULT 0,
    batch_id TEXT,
    scored_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_reading_scores_group
    ON reading_scores(group_id, total_score DESC, article_id);

CREATE TABLE IF NOT EXISTS reading_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    summary TEXT DEFAULT '',
    score INTEGER DEFAULT 0,
    summary_version INTEGER NOT NULL DEFAULT 0,
    summary_report_ids TEXT DEFAULT '[]',
    sources TEXT DEFAULT '',
    first_seen_at TEXT,
    last_report_at TEXT,
    summary_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reading_events_group
    ON reading_events(group_id, score DESC, last_report_at DESC);

CREATE TABLE IF NOT EXISTS reading_event_reports (
    event_id INTEGER NOT NULL,
    article_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (event_id, article_id)
);

CREATE INDEX IF NOT EXISTS idx_reading_event_reports_article
    ON reading_event_reports(article_id);

-- A subscription move invalidates all group-scoped analysis and user feedback.
-- Dashboard writes use SQLite directly, so keep this invariant in the shared schema.
CREATE TRIGGER airss_reading_subscription_group_change
AFTER UPDATE OF source_group_id ON subscriptions
WHEN OLD.source_group_id IS NOT NEW.source_group_id
BEGIN
    UPDATE reading_events SET sources = '[]',
        summary = '', summary_report_ids = '[]', summary_at = NULL,
        summary_version = summary_version + 1,
        first_seen_at = (
            SELECT MIN(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id
              AND a.subscription_id != OLD.id
        ),
        last_report_at = (
            SELECT MAX(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id
              AND a.subscription_id != OLD.id
        ),
        score = COALESCE((
            SELECT MAX(rs.total_score)
            FROM reading_event_reports er
            JOIN reading_scores rs ON rs.article_id = er.article_id
            JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id
              AND a.subscription_id != OLD.id
        ), 0)
    WHERE id IN (
        SELECT DISTINCT event_id FROM reading_event_reports
        WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = OLD.id)
    );
    DELETE FROM reading_event_reports
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = OLD.id);
    DELETE FROM reading_scores
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = OLD.id);
    DELETE FROM reading_queue
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = OLD.id);
    UPDATE board_state SET feedback = 0
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = OLD.id);
    DELETE FROM reading_events
    WHERE NOT EXISTS (
        SELECT 1 FROM reading_event_reports er WHERE er.event_id = reading_events.id
    );
END;

-- Keep the live waiting set accurate even when state changes outside the worker.
CREATE TRIGGER IF NOT EXISTS airss_reading_marked_read
AFTER UPDATE OF read_at ON board_state
WHEN NEW.read_at IS NOT NULL
BEGIN
    DELETE FROM reading_queue WHERE article_id = NEW.article_id;
END;

CREATE TRIGGER IF NOT EXISTS airss_reading_inserted_read
AFTER INSERT ON board_state
WHEN NEW.read_at IS NOT NULL
BEGIN
    DELETE FROM reading_queue WHERE article_id = NEW.article_id;
END;

CREATE TRIGGER IF NOT EXISTS airss_reading_article_sent
AFTER INSERT ON article_sent
BEGIN
    DELETE FROM reading_queue WHERE article_id = NEW.article_id;
END;

CREATE TRIGGER airss_reading_article_invalidated
AFTER UPDATE OF duplicate_of, ai_filter_result ON articles
WHEN NEW.duplicate_of IS NOT NULL
  OR NEW.ai_filter_result = 1
BEGIN
    UPDATE reading_events SET sources = '[]',
        summary = '', summary_report_ids = '[]', summary_at = NULL,
        summary_version = summary_version + 1,
        first_seen_at = (
            SELECT MIN(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id AND er.article_id != NEW.id
        ),
        last_report_at = (
            SELECT MAX(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id AND er.article_id != NEW.id
        ),
        score = COALESCE((
            SELECT MAX(rs.total_score)
            FROM reading_event_reports er
            JOIN reading_scores rs ON rs.article_id = er.article_id
            WHERE er.event_id = reading_events.id AND er.article_id != NEW.id
        ), 0)
    WHERE id IN (
        SELECT DISTINCT event_id FROM reading_event_reports WHERE article_id = NEW.id
    );
    DELETE FROM reading_event_reports WHERE article_id = NEW.id;
    DELETE FROM reading_scores WHERE article_id = NEW.id;
    DELETE FROM reading_queue WHERE article_id = NEW.id;
    DELETE FROM reading_events
    WHERE NOT EXISTS (
        SELECT 1 FROM reading_event_reports er WHERE er.event_id = reading_events.id
    );
END;

CREATE TRIGGER airss_reading_article_deleted
AFTER DELETE ON articles
BEGIN
    UPDATE reading_events SET sources = '[]',
        summary = '', summary_report_ids = '[]', summary_at = NULL,
        summary_version = summary_version + 1,
        first_seen_at = (
            SELECT MIN(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id AND er.article_id != OLD.id
        ),
        last_report_at = (
            SELECT MAX(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id AND er.article_id != OLD.id
        ),
        score = COALESCE((
            SELECT MAX(rs.total_score)
            FROM reading_event_reports er
            JOIN reading_scores rs ON rs.article_id = er.article_id
            WHERE er.event_id = reading_events.id AND er.article_id != OLD.id
        ), 0)
    WHERE id IN (
        SELECT DISTINCT event_id FROM reading_event_reports WHERE article_id = OLD.id
    );
    DELETE FROM reading_event_reports WHERE article_id = OLD.id;
    DELETE FROM reading_scores WHERE article_id = OLD.id;
    DELETE FROM reading_queue WHERE article_id = OLD.id;
    DELETE FROM reading_events
    WHERE NOT EXISTS (
        SELECT 1 FROM reading_event_reports er WHERE er.event_id = reading_events.id
    );
END;

CREATE TRIGGER airss_reading_hidden_subscription
AFTER UPDATE OF visible_in_panel ON subscriptions
WHEN OLD.visible_in_panel != 0 AND NEW.visible_in_panel = 0
BEGIN
    DELETE FROM reading_queue
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = NEW.id);
    UPDATE reading_events SET sources = '[]',
        summary = '', summary_report_ids = '[]', summary_at = NULL,
        summary_version = summary_version + 1,
        first_seen_at = (
            SELECT MIN(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            JOIN subscriptions s ON s.id = a.subscription_id
            WHERE er.event_id = reading_events.id AND s.id != NEW.id
        ),
        last_report_at = (
            SELECT MAX(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            JOIN subscriptions s ON s.id = a.subscription_id
            WHERE er.event_id = reading_events.id AND s.id != NEW.id
        ),
        score = COALESCE((
            SELECT MAX(rs.total_score)
            FROM reading_event_reports er
            JOIN reading_scores rs ON rs.article_id = er.article_id
            JOIN articles a ON a.id = er.article_id
            JOIN subscriptions s ON s.id = a.subscription_id
            WHERE er.event_id = reading_events.id AND s.id != NEW.id
        ), 0)
    WHERE id IN (
        SELECT DISTINCT event_id FROM reading_event_reports
        WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = NEW.id)
    );
    DELETE FROM reading_event_reports
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = NEW.id);
    DELETE FROM reading_scores
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = NEW.id);
    DELETE FROM reading_events
    WHERE NOT EXISTS (
        SELECT 1 FROM reading_event_reports er WHERE er.event_id = reading_events.id
    );
END;

-- 排除焦点：立即从已生成事件的关联报道中移除，并让旧概况缓存失效。
-- 剩余报道仍参与事件；没有有效报道的事件随删除消失。评分保留。
CREATE TRIGGER airss_reading_excluded_from_focus
AFTER UPDATE OF exclude_from_focus ON subscriptions
WHEN NEW.exclude_from_focus != 0 AND COALESCE(OLD.exclude_from_focus, 0) = 0
BEGIN
    UPDATE reading_events SET sources = '[]',
        summary = '', summary_report_ids = '[]', summary_at = NULL,
        summary_version = summary_version + 1,
        first_seen_at = (
            SELECT MIN(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id
              AND a.subscription_id != NEW.id
        ),
        last_report_at = (
            SELECT MAX(COALESCE(a.fetched_at, a.published_at))
            FROM reading_event_reports er JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id
              AND a.subscription_id != NEW.id
        ),
        score = COALESCE((
            SELECT MAX(rs.total_score)
            FROM reading_event_reports er
            JOIN reading_scores rs ON rs.article_id = er.article_id
            JOIN articles a ON a.id = er.article_id
            WHERE er.event_id = reading_events.id
              AND a.subscription_id != NEW.id
        ), 0)
    WHERE id IN (
        SELECT DISTINCT event_id FROM reading_event_reports
        WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = NEW.id)
    );
    DELETE FROM reading_event_reports
    WHERE article_id IN (SELECT id FROM articles WHERE subscription_id = NEW.id);
    DELETE FROM reading_events
    WHERE NOT EXISTS (
        SELECT 1 FROM reading_event_reports er WHERE er.event_id = reading_events.id
    );
END;
"""

# 评分等级分档：前端只显示字母与颜色，不再二次计算。
READING_LEVELS = ((85, "S"), (70, "A"), (50, "B"), (0, "C"))


def reading_level(score: int) -> str:
    for floor, level in READING_LEVELS:
        if score >= floor:
            return level
    return "C"


# 旧版独立 AI 过滤/批次审核的数据迁移。幂等执行：
#   - 待审文章解除隐藏，回到普通文章状态；
#   - 旧审核触发器已经在上面的 READING_SCHEMA 里删除；
#   - 旧的过滤配置不再读取，避免升级后继续尝试已不存在的服务；
#   - 历史 ai_filter_result / ai_request_log 保留。
LEGACY_FILTER_MIGRATION = """
BEGIN IMMEDIATE;

UPDATE articles SET ai_filter_batch_state = 0
WHERE ai_filter_batch_state = 1;

UPDATE subscriptions SET
    ai_filter_batch_enabled = 0,
    ai_filter_drain_through_id = NULL,
    ai_filter_drain_batch_size = NULL
WHERE ai_filter_batch_enabled != 0
   OR ai_filter_drain_through_id IS NOT NULL
   OR ai_filter_drain_batch_size IS NOT NULL;

DROP TABLE IF EXISTS ai_filter_previous_drains;

DELETE FROM board_config WHERE key IN (
    'ai_filter_model_type',
    'ai_filter_model'
);

COMMIT;
"""


BOARD_SCHEMA = """
CREATE TABLE IF NOT EXISTS board_state (
    article_id INTEGER PRIMARY KEY,
    read_at TEXT,
    feedback INTEGER NOT NULL DEFAULT 0,
    starred INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS board_config (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS article_notes (
    id INTEGER PRIMARY KEY,
    article_id INTEGER NOT NULL,
    note_text TEXT,
    created_at TEXT,
    UNIQUE(article_id)
);

CREATE TABLE IF NOT EXISTS translate_config (
    subscription_id INTEGER PRIMARY KEY,
    target_language TEXT,
    auto_translate BOOLEAN DEFAULT 0,
    model TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS article_translations (
    id INTEGER PRIMARY KEY,
    article_id INTEGER NOT NULL,
    target_language TEXT NOT NULL,
    translated_title TEXT,
    translated_content TEXT,
    created_at TEXT,
    UNIQUE(article_id, target_language)
);

CREATE TABLE IF NOT EXISTS article_covers (
    article_id INTEGER PRIMARY KEY,
    image_url TEXT,
    status TEXT,
    embed_url TEXT,
    fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS ai_request_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    provider TEXT DEFAULT '',
    model TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    error TEXT DEFAULT '',
    duration_ms INTEGER DEFAULT 0,
    group_id INTEGER,
    subscription_id INTEGER,
    batch_index INTEGER,
    article_count INTEGER DEFAULT 0,
    duplicate_count INTEGER DEFAULT 0,
    system_prompt TEXT DEFAULT '',
    prompt TEXT DEFAULT '',
    output TEXT DEFAULT '',
    truncated INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_ai_request_log_created ON ai_request_log(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_ai_request_log_kind ON ai_request_log(kind);
"""
