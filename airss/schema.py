"""Shared SQLite schema for the dashboard and the gateway."""


def batch_size(value) -> int:
    """0 means unlimited ordinary filtering; cumulative review requires a positive size."""
    try:
        return max(0, min(int(value), 500))
    except (TypeError, ValueError, OverflowError):
        return 0


def reviewable_title(title) -> bool:
    return isinstance(title, str) and bool(title.strip())


SUBSCRIPTION_COLUMNS = {
    "interval": "INTEGER DEFAULT 5",
    "source_group_id": "INTEGER DEFAULT 1",
    "cookies": "TEXT",
    "black_keyword": "TEXT",
    "content_to_remove": "TEXT",
    "max_image_number": "INTEGER DEFAULT 0",
    "ai_summary_enabled": "INTEGER DEFAULT 0",
    "ai_filter_enabled": "INTEGER NOT NULL DEFAULT 0",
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
}

# The subscription stores the latest cutoff, including drains from older installs.
# Archive it only when another disable would replace an unfinished range.
DRAIN_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_filter_previous_drains (
    subscription_id INTEGER NOT NULL,
    through_id INTEGER NOT NULL,
    batch_size INTEGER NOT NULL,
    PRIMARY KEY (subscription_id, through_id)
);
CREATE TRIGGER IF NOT EXISTS airss_capture_drain
AFTER UPDATE OF ai_filter_enabled, ai_filter_batch_enabled ON subscriptions
WHEN OLD.ai_filter_enabled AND OLD.ai_filter_batch_enabled
     AND NOT (NEW.ai_filter_enabled AND NEW.ai_filter_batch_enabled)
     AND EXISTS (
         SELECT 1 FROM articles WHERE subscription_id = NEW.id
         AND ai_filter_batch_state = 1 AND id > COALESCE(OLD.ai_filter_drain_through_id, 0)
     )
BEGIN
    INSERT OR IGNORE INTO ai_filter_previous_drains
    SELECT NEW.id, OLD.ai_filter_drain_through_id, OLD.ai_filter_drain_batch_size
    WHERE OLD.ai_filter_drain_through_id IS NOT NULL;

    UPDATE subscriptions SET
        ai_filter_drain_through_id = (
            SELECT MAX(id) FROM articles WHERE subscription_id = NEW.id AND ai_filter_batch_state = 1
        ),
        ai_filter_drain_batch_size = COALESCE((
            SELECT MAX(1, MIN(500, CAST(value AS INTEGER))) FROM board_config
            WHERE key = 'ai_filter_batch_size'
        ), 1)
    WHERE id = NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS airss_clear_previous_drains
AFTER DELETE ON subscriptions
BEGIN
    DELETE FROM ai_filter_previous_drains WHERE subscription_id = OLD.id;
END;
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
