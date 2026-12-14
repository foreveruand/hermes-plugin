"""Unit tests for the airss dashboard plugin API.

Hermes dashboard 进程才装 fastapi，测试里用最小 stub 加载模块，并直接
调用路由函数；数据库用临时 sqlite，避免读写真实 airss 库。
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import types
from pathlib import Path

import pytest

from plugins.airss import reader


def _load_api(hermes_home: Path):
    fastapi = types.ModuleType("fastapi")

    class APIRouter:
        def get(self, *_a, **_k):
            return lambda fn: fn

        def post(self, *_a, **_k):
            return lambda fn: fn

        def patch(self, *_a, **_k):
            return lambda fn: fn

        def put(self, *_a, **_k):
            return lambda fn: fn

        def delete(self, *_a, **_k):
            return lambda fn: fn

    class HTTPException(Exception):
        def __init__(self, status_code, detail=None):
            self.status_code = status_code
            self.detail = detail
            super().__init__(detail)

    fastapi.APIRouter = APIRouter
    fastapi.Body = lambda *_a, **_k: None
    fastapi.HTTPException = HTTPException
    previous_fastapi = sys.modules.get("fastapi")
    sys.modules["fastapi"] = fastapi

    import os

    old = os.environ.get("HERMES_HOME")
    os.environ["HERMES_HOME"] = str(hermes_home)
    try:
        path = Path(__file__).resolve().parents[1] / "dashboard" / "plugin_api.py"
        name = "airss_dashboard_api_test_" + str(id(hermes_home))
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    finally:
        if previous_fastapi is None:
            sys.modules.pop("fastapi", None)
        else:
            sys.modules["fastapi"] = previous_fastapi
        if old is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = old


@pytest.fixture()
def api(tmp_path):
    return _load_api(tmp_path / "hermes-empty")


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            schedules TEXT DEFAULT '[]',
            persona_id TEXT,
            persona_prompt TEXT
        );
        CREATE TABLE subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT NOT NULL UNIQUE,
            interval INTEGER DEFAULT 5,
            source_group_id INTEGER DEFAULT 1,
            cookies TEXT,
            black_keyword TEXT,
            content_to_remove TEXT,
            max_image_number INTEGER DEFAULT 0,
            ai_summary_enabled INTEGER DEFAULT 0,
            enable_proxy INTEGER DEFAULT 0,
            stop INTEGER DEFAULT 0,
            error_count INTEGER DEFAULT 0,
            last_fetch TEXT,
            etag TEXT,
            last_modified TEXT
        );
        CREATE TABLE articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscription_id INTEGER NOT NULL,
            title TEXT,
            content TEXT,
            link TEXT,
            guid TEXT,
            author TEXT,
            published_at TEXT,
            fetched_at TEXT,
            is_sent INTEGER DEFAULT 0,
            image_urls TEXT,
            content_hash TEXT,
            ai_filter_result INTEGER,
            ai_filter_checked_at TEXT
        );
        CREATE TABLE subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscription_id INTEGER,
            umo TEXT,
            personal_config TEXT
        );
        CREATE TABLE article_sent (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER,
            subscriber_id INTEGER,
            sent_at TEXT
        );
        CREATE TABLE board_config (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE board_state (
            article_id INTEGER PRIMARY KEY,
            read_at TEXT,
            feedback INTEGER NOT NULL DEFAULT 0,
            starred INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO groups (id, name, schedules, persona_prompt)
            VALUES (1, '新闻', '[]', NULL), (2, '财经', '["08:00"]', 'group prompt');
        INSERT INTO subscriptions (
            id, name, url, interval, source_group_id, cookies, black_keyword,
            max_image_number, ai_summary_enabled, enable_proxy, stop, error_count, last_fetch
        ) VALUES (
            2, '示例订阅', 'https://example.com/feed.xml', 7, 2, 'a=b', 'bad',
            3, 1, 1, 0, 0, '2026-11-10T10:00:00+00:00'
        );
        INSERT INTO articles (subscription_id, title, link)
            VALUES (2, '已推送文章', 'https://example.com/a'),
                   (2, '未推送文章', 'https://example.com/b');
        INSERT INTO article_sent (article_id, subscriber_id) VALUES (1, 10);
        INSERT INTO board_config (key, value) VALUES ('summary_prompt', 'global prompt');
        """
    )
    conn.commit()
    conn.close()


def test_profile_dir_prefers_install_layout(api, tmp_path):
    fake = tmp_path / "profiles" / "p1" / "plugins" / "airss" / "dashboard" / "plugin_api.py"
    original = api.__file__
    try:
        api.__file__ = str(fake)
        assert api._profile_dir() == tmp_path / "profiles" / "p1"
        assert api._db_path() == tmp_path / "profiles" / "p1" / "data" / "airss" / "rss.db"
    finally:
        api.__file__ = original


def test_meta_returns_full_subscription_config(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    meta = api.board_meta()
    assert meta["available"] is True
    sub = meta["subscriptions"][0]
    assert sub["interval"] == 7
    assert sub["group_id"] == 2
    assert sub["cookies"] == "a=b"
    assert sub["black_keyword"] == "bad"
    assert sub["max_image_number"] == 3
    assert sub["ai_summary_enabled"] is True
    assert sub["enable_proxy"] is True
    assert sub["last_fetch"] == "2026-11-10T10:00:00+00:00"


def test_pushed_article_is_read_on_board(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    meta = api.board_meta()
    assert meta["counts"]["total"] == 2
    assert meta["counts"]["unread"] == 1
    assert meta["subscriptions"][0]["unread"] == 1

    unread = api.board_items(view="unread")
    assert [item["title"] for item in unread["items"]] == ["未推送文章"]

    pushed = api.board_item_detail(1)
    assert pushed["delivered"] is True
    assert pushed["read"] is True

    unsent = api.board_item_detail(2)
    assert unsent["delivered"] is False
    assert unsent["read"] is False


def test_summary_uses_same_config_and_global_prompt(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    summary = api.board_summary_config()
    assert summary["available"] is True
    assert summary["global_prompt"] == "global prompt"
    finance = [g for g in summary["groups"] if g["id"] == 2][0]
    assert finance["prompt_source"] == "group"
    assert finance["subscriptions"][0]["interval"] == 7
    assert summary["subscriptions"][0]["url"] == "https://example.com/feed.xml"


def test_subscription_crud(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    created = api.board_create_subscription(
        {
            "url": "https://example.com/new.xml",
            "name": "新订阅",
            "interval": 9,
            "source_group_id": 1,
        }
    )
    assert created["ok"] is True
    new_id = created["subscription"]["id"]

    updated = api.board_update_subscription(
        new_id,
        {"interval": 11, "black_keyword": "x", "source_group_id": 2, "enable_proxy": True},
    )
    assert updated["subscription"]["interval"] == 11
    assert updated["subscription"]["group_id"] == 2
    assert updated["subscription"]["enable_proxy"] is True

    with pytest.raises(api.HTTPException) as exc:
        api.board_update_subscription(new_id, {"interval": 0})
    assert exc.value.status_code == 400

    with pytest.raises(api.HTTPException) as exc:
        api.board_create_subscription({"url": "https://example.com/feed.xml", "name": "重复"})
    assert exc.value.status_code == 409

    deleted = api.board_delete_subscription(new_id)
    assert deleted["ok"] is True


def test_legacy_filter_state_is_released_and_filter_settings_are_gone(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE subscriptions SET ai_filter_enabled = 1, ai_filter_batch_enabled = 1, "
        "ai_filter_prompt = 'legacy rule', ai_filter_ref_count = 9, "
        "ai_filter_drain_through_id = 2, ai_filter_drain_batch_size = 3 WHERE id = 2"
    )
    conn.execute(
        "INSERT INTO articles (subscription_id, title, ai_filter_batch_state, ai_filter_result) "
        "VALUES (2, 'legacy pending', 1, NULL)"
    )
    pending_id = conn.execute("SELECT MAX(id) FROM articles").fetchone()[0]
    conn.execute(
        "INSERT INTO articles (subscription_id, title, ai_filter_batch_state, ai_filter_result) "
        "VALUES (2, 'historical filtered', 2, 1)"
    )
    filtered_id = conn.execute("SELECT MAX(id) FROM articles").fetchone()[0]
    conn.execute(
        "INSERT INTO board_config (key, value) VALUES ('ai_filter_prompt', 'legacy')"
    )
    # Simulate an old database migrated by a newer plugin: clear the schema marker
    # so the next dashboard connection runs the one-shot legacy migration.
    conn.execute(
        "DELETE FROM board_config WHERE key = 'airss_schema_version'"
    )
    conn.commit()
    conn.close()

    # Opening the dashboard applies the one-shot legacy migration.
    meta = api.board_meta()
    assert meta["available"] is True
    conn = sqlite3.connect(db)
    assert conn.execute(
        "SELECT ai_filter_batch_state FROM articles WHERE id = ?", (pending_id,)
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT ai_filter_batch_state, ai_filter_result FROM articles WHERE id = ?",
        (filtered_id,),
    ).fetchone() == (2, 1)
    assert conn.execute(
        "SELECT ai_filter_batch_enabled, ai_filter_drain_through_id, "
        "ai_filter_drain_batch_size FROM subscriptions WHERE id = 2"
    ).fetchone() == (0, None, None)
    # 旧过滤提示词作为历史配置保留，但不再被任何页面或服务读取。
    assert conn.execute(
        "SELECT value FROM board_config WHERE key = 'ai_filter_prompt'"
    ).fetchone()[0] == "legacy"
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='ai_filter_previous_drains'"
    ).fetchone() is None
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' "
        "AND name LIKE 'airss_reading_image_group%'"
    ).fetchone() is None
    conn.close()

    settings = api.board_settings()
    assert "ai_filter" not in settings
    assert settings["reading"]["title"]["default_prompt"]
    # Deprecated subscription-level filter fields are no longer writable.
    with pytest.raises(api.HTTPException) as exc:
        api.update_subscription(2, {"ai_filter_prompt": "ignored"})
    assert exc.value.status_code == 400


def test_score_filter_is_dynamic_across_lists_counts_and_group_overrides(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE subscriptions SET ai_filter_enabled = 1, visible_in_panel = 1 WHERE id = 2"
    )
    ids = {}
    for title, score in (("unscored", None), ("low", 30), ("equal", 40), ("high", 80)):
        cur = conn.execute(
            "INSERT INTO articles (subscription_id, title, link, fetched_at) "
            "VALUES (2, ?, ?, '2026-01-01T00:00:00+00:00')",
            (title, "https://example.com/" + title),
        )
        ids[title] = cur.lastrowid
        if score is not None:
            conn.execute(
                "INSERT INTO reading_scores (article_id, group_id, content_score, "
                "interest_score, total_score, level, reason, preference_version, "
                "batch_id, scored_at, version) "
                "VALUES (?, 2, ?, NULL, ?, 'A', 'reason', 0, 'fixture', "
                "'2026-01-01T00:00:00+00:00', 1)",
                (cur.lastrowid, score, score),
            )
    conn.commit()
    conn.close()

    # Default threshold 0 means no new scored articles are hidden.
    normal = api.board_items(view="all", limit=50)
    assert {item["id"] for item in normal["items"]} >= set(ids.values())

    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO board_config (key, value) "
                 "VALUES ('reading_filter_min_score', '40')")
    conn.commit()
    conn.close()
    visible = {item["id"] for item in api.board_items(view="all", limit=50)["items"]}
    assert ids["low"] not in visible
    assert {ids["unscored"], ids["equal"], ids["high"]} <= visible
    filtered = {item["id"]: item for item in api.board_items(view="filtered", limit=50)["items"]}
    assert ids["low"] in filtered
    assert filtered[ids["low"]]["filter_kind"] == "score"
    assert filtered[ids["low"]]["filter_threshold"] == 40
    assert api.board_meta()["counts"]["filtered"] >= 1

    # A group-level 0 override is explicit and does not inherit global 40.
    api.board_update_group_reading(2, {"filter_min_score": 0})
    visible = {item["id"] for item in api.board_items(view="all", limit=50)["items"]}
    assert ids["low"] in visible

    # Raising the threshold hides existing scores immediately; lowering restores.
    api.board_update_group_reading(2, {"filter_min_score": 60})
    visible = {item["id"] for item in api.board_items(view="all", limit=50)["items"]}
    assert ids["equal"] not in visible and ids["high"] in visible
    api.board_update_group_reading(2, {"filter_min_score": 40})
    visible = {item["id"] for item in api.board_items(view="all", limit=50)["items"]}
    assert ids["equal"] in visible

    # Disabling the source filter restores low scores without model calls.
    api.update_subscription(2, {"ai_filter_enabled": False})
    visible = {item["id"] for item in api.board_items(view="all", limit=50)["items"]}
    assert ids["low"] in visible


def test_group_crud_and_delete_guard(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    created = api.board_create_group({"name": "新分组", "schedules": ["09:00"]})
    group_id = created["group_id"]
    api.board_update_group(group_id, {"name": "改名分组", "persona_prompt": "p"})

    names = {g["id"]: g["name"] for g in api.board_meta()["groups"]}
    assert names[group_id] == "改名分组"

    # summary_model 已弃用：只剩它时视为没有可编辑字段。
    with pytest.raises(api.HTTPException) as exc:
        api.board_update_group(group_id, {"summary_model": "gpt-4.1-mini"})
    assert exc.value.status_code == 400

    with pytest.raises(api.HTTPException) as exc:
        api.board_update_group(group_id, {"name": "   "})
    assert exc.value.status_code == 400

    with pytest.raises(api.HTTPException) as exc:
        api.board_delete_group(2)
    assert exc.value.status_code == 409

    with pytest.raises(api.HTTPException) as exc:
        api.board_delete_group(999)
    assert exc.value.status_code == 404

    with pytest.raises(api.HTTPException) as exc:
        api.board_delete_group(1)
    assert exc.value.status_code == 400

    assert api.board_delete_group(group_id)["ok"] is True


# ---------------------------------------------------------------------------
# 阅读器接口（/subscriptions、/articles、/groups）
# ---------------------------------------------------------------------------

def _add_subscriber(db: Path, subscription_id: int = 2, umo: str = "telegram:100") -> int:
    conn = sqlite3.connect(db)
    cur = conn.execute(
        "INSERT INTO subscribers (subscription_id, umo, personal_config) VALUES (?, ?, ?)",
        (subscription_id, umo, '{"only_title": true}'),
    )
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    return new_id


def test_reader_subscriptions_include_counts(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    _add_subscriber(db)

    subs = api.list_subscriptions()["subscriptions"]
    assert len(subs) == 1
    sub = subs[0]
    assert sub["unread_count"] == 1
    assert sub["unread"] == 1
    assert sub["subscriber_count"] == 1
    assert sub["has_gateway_subscriber"] is True
    assert sub["interval"] == 7 and sub["group_id"] == 2


def test_reader_articles_filters(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    everything = api.list_articles()
    assert everything["available"] is True
    assert everything["total"] == 2

    unread = api.list_articles(unread_only=True)
    assert [item["title"] for item in unread["items"]] == ["未推送文章"]

    by_sub = api.list_articles(subscription_id=2)
    assert by_sub["total"] == 2
    assert api.list_articles(subscription_id=99)["total"] == 0

    by_keyword = api.list_articles(keyword="已推送")
    assert [item["title"] for item in by_keyword["items"]] == ["已推送文章"]

    paged = api.list_articles(limit=1, offset=1)
    assert len(paged["items"]) == 1
    assert paged["total"] == 2


def test_reader_mark_read_and_star(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    marked = api.mark_article_read(2)
    assert marked["ok"] is True
    assert marked["read_at"]

    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT read_at, is_sent FROM board_state bs JOIN articles a "
        "ON a.id = bs.article_id WHERE a.id = 2"
    ).fetchone()
    assert row[0] is not None and row[1] == 0
    conn.close()

    assert api.list_articles(unread_only=True)["total"] == 0

    starred = api.star_article(1, {"value": True})
    assert starred["starred"] is True
    toggled = api.star_article(1, None)
    assert toggled["starred"] is False

    with pytest.raises(api.HTTPException) as exc:
        api.mark_article_read(999)
    assert exc.value.status_code == 404


def test_reader_subscription_crud_and_whitelist(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    created = api.create_subscription(
        {"url": "https://example.com/reader.xml", "name": "阅读器订阅", "interval": 8}
    )
    assert created["ok"] is True
    new_id = created["id"]
    assert created["subscription"]["subscriber_count"] == 0

    updated = api.update_subscription(
        new_id, {"interval": 12, "group_id": 2, "is_sent": 1}
    )
    sub = updated["subscription"]
    assert sub["interval"] == 12
    assert sub["group_id"] == 2

    conn = sqlite3.connect(db)
    is_sent = conn.execute(
        "SELECT is_sent FROM articles WHERE subscription_id = ?", (new_id,)
    ).fetchall()
    conn.close()
    assert is_sent == []

    with pytest.raises(api.HTTPException) as exc:
        api.update_subscription(new_id, {"is_sent": 1})
    assert exc.value.status_code == 400

    with pytest.raises(api.HTTPException) as exc:
        api.update_subscription(new_id, {"interval": 0})
    assert exc.value.status_code == 400

    deleted = api.delete_subscription(new_id)
    assert deleted["ok"] is True and deleted["stop"] is True

    # 软删除：订阅行保留并暂停，历史文章不动
    kept = [s for s in api.list_subscriptions()["subscriptions"] if s["id"] == new_id][0]
    assert kept["stop"] is True
    assert kept["subscriber_count"] == 0


def test_reader_subscribers_and_last_delete_stops(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    subscriber_id = _add_subscriber(db)

    subs = api.list_subscribers(2)["subscribers"]
    assert len(subs) == 1
    assert subs[0]["id"] == subscriber_id
    assert subs[0]["adapter_type"] == "telegram"
    assert subs[0]["personal_config"] == {"only_title": True}

    with pytest.raises(api.HTTPException) as exc:
        api.list_subscribers(999)
    assert exc.value.status_code == 404

    result = api.delete_subscriber(2, subscriber_id)
    assert result["ok"] is True
    assert result["stopped"] is True
    assert result["remaining_subscribers"] == 0

    conn = sqlite3.connect(db)
    stop = conn.execute("SELECT stop FROM subscriptions WHERE id = 2").fetchone()[0]
    orphan = conn.execute(
        "SELECT COUNT(*) FROM article_sent WHERE subscriber_id = ?", (subscriber_id,)
    ).fetchone()[0]
    conn.close()
    assert stop == 1 and orphan == 0

    # 文章与展板状态不随订阅者删除而丢失
    sub = [s for s in api.list_subscriptions()["subscriptions"] if s["id"] == 2][0]
    assert sub["stop"] is True and sub["subscriber_count"] == 0
    assert api.list_articles(subscription_id=2)["total"] == 2

    with pytest.raises(api.HTTPException) as exc:
        api.delete_subscriber(2, subscriber_id)
    assert exc.value.status_code == 404


def test_reader_delete_one_subscriber_keeps_subscription_running(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    first = _add_subscriber(db, subscription_id=2, umo="telegram:100")
    second = _add_subscriber(db, subscription_id=2, umo="telegram:200")

    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO article_sent (article_id, subscriber_id) VALUES (2, ?), (2, ?)",
        (first, second),
    )
    conn.commit()
    conn.close()

    result = api.delete_subscriber(2, first)
    assert result["ok"] is True
    assert result["stopped"] is False
    assert result["remaining_subscribers"] == 1

    conn = sqlite3.connect(db)
    stop = conn.execute("SELECT stop FROM subscriptions WHERE id = 2").fetchone()[0]
    sent = conn.execute(
        "SELECT subscriber_id FROM article_sent WHERE article_id = 2"
    ).fetchall()
    conn.close()
    # 只剩一个接收端：不停更，另一个接收端的推送记录保持不动
    assert stop == 0
    assert sent == [(second,)]

    # 权限隔离：用别的订阅 id 删同一个 subscriber 必须 404，且该行不受影响
    other = api.create_subscription(
        {"url": "https://example.com/other.xml", "name": "另一个订阅"}
    )
    with pytest.raises(api.HTTPException) as exc:
        api.delete_subscriber(other["id"], second)
    assert exc.value.status_code == 404
    assert api.list_subscribers(2)["subscribers"][0]["id"] == second


def test_reader_groups_list_and_update(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    groups = api.list_groups()["groups"]
    assert [g["id"] for g in groups] == [1, 2]
    finance = [g for g in groups if g["id"] == 2][0]
    assert finance["schedules"] == ["08:00"]
    assert finance["persona_prompt"] == "group prompt"
    assert finance["subscription_count"] == 1

    updated = api.update_group(
        2, {"name": "财经改", "schedules": ["09:30"], "persona_prompt": "新提示"}
    )
    assert updated["group"]["name"] == "财经改"
    assert updated["group"]["schedules"] == ["09:30"]
    assert updated["group"]["persona_prompt"] == "新提示"

    with pytest.raises(api.HTTPException) as exc:
        api.update_group(999, {"name": "x"})
    assert exc.value.status_code == 404

    with pytest.raises(api.HTTPException) as exc:
        api.update_group(2, {"unknown": 1})
    assert exc.value.status_code == 400


# ---------------------------------------------------------------------------
# 阅读增强：批量已读 / 全文 / 注解 / 翻译 / 可见性
# ---------------------------------------------------------------------------

class _FakeLlm:
    def __init__(self, text: str):
        self.text = text
        self.calls = []
        self.kwargs_seen = []

    def complete(self, messages, **kwargs):
        self.calls.append(messages)
        self.kwargs_seen.append(kwargs)
        return types.SimpleNamespace(text=self.text)


class _FakeJobQueue:
    def __init__(self):
        self.submitted = []
        self.jobs = {}

    def submit(self, kind, payload):
        job_id = len(self.submitted) + 1
        self.submitted.append((kind, payload))
        self.jobs[job_id] = {"state": "pending", "result": None, "error": None}
        return job_id

    def get(self, job_id):
        return self.jobs.get(job_id)


def test_schema_creates_reader_tables(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()

    conn = sqlite3.connect(db)
    names = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    cols = {r[1] for r in conn.execute("PRAGMA table_info(subscriptions)")}
    article_cols = {r[1] for r in conn.execute("PRAGMA table_info(articles)")}
    cover_cols = {r[1] for r in conn.execute("PRAGMA table_info(article_covers)")}
    conn.close()
    assert {"article_notes", "translate_config", "article_translations", "article_covers"} <= names
    assert "visible_in_panel" in cols
    assert {
        "ai_filter_batch_enabled",
        "ai_filter_drain_through_id",
        "ai_filter_drain_batch_size",
    } <= cols
    assert "ai_filter_batch_state" in article_cols
    assert "embed_url" in cover_cols


def test_batch_mark_read_and_unread(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    marked = api.batch_mark_read({"article_ids": [1, 2, 999], "read": True})
    assert marked == {"ok": True, "count": 2, "read": True}
    assert api.list_articles(unread_only=True)["total"] == 0

    unread = api.batch_mark_read({"article_ids": [2], "read": False})
    assert unread["count"] == 1
    assert [i["id"] for i in api.list_articles(unread_only=True)["items"]] == [2]

    # 已推送文章即使清掉 board_state.read_at，仍按 delivered 显示已读
    api.batch_mark_read({"article_ids": [1], "read": False})
    assert api.board_item_detail(1)["read"] is True

    conn = sqlite3.connect(db)
    is_sent = conn.execute("SELECT is_sent FROM articles WHERE id = 2").fetchone()[0]
    sent_rows = conn.execute("SELECT COUNT(*) FROM article_sent").fetchone()[0]
    conn.close()
    assert is_sent == 0 and sent_rows == 1

    with pytest.raises(api.HTTPException) as exc:
        api.batch_mark_read({"article_ids": [1], "read": "yes"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.batch_mark_read({"article_ids": "1,2"})
    assert exc.value.status_code == 400


def test_full_content_returns_sanitized_existing_content(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE articles SET content = ? WHERE id = 1",
        ("<p>正文</p><script>alert(1)</script><a href=\"javascript:x\">x</a>",),
    )
    conn.commit()
    conn.close()

    result = api.get_full_content(1)
    assert result["id"] == 1
    assert result["is_fetched"] is False
    assert "正文" in result["content"]
    assert "script" not in result["content"].lower()
    assert "javascript:" not in result["content"].lower()

    with pytest.raises(api.HTTPException) as exc:
        api.get_full_content(999)
    assert exc.value.status_code == 404


def test_article_notes_crud(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    empty = api.get_article_notes(1)
    assert empty == {"id": 1, "note_text": "", "created_at": None}

    saved = api.save_article_notes(1, {"note_text": "  重要  "})
    assert saved["ok"] is True and saved["note_text"] == "重要"
    assert saved["created_at"]

    loaded = api.get_article_notes(1)
    assert loaded["note_text"] == "重要"

    api.save_article_notes(1, {"note_text": "更新后的注解"})
    assert api.get_article_notes(1)["note_text"] == "更新后的注解"

    deleted = api.save_article_notes(1, {"note_text": ""})
    assert deleted["deleted"] is True
    assert api.get_article_notes(1)["note_text"] == ""

    with pytest.raises(api.HTTPException) as exc:
        api.save_article_notes(999, {"note_text": "x"})
    assert exc.value.status_code == 404
    with pytest.raises(api.HTTPException) as exc:
        api.save_article_notes(1, {"note_text": 1})
    assert exc.value.status_code == 400


def test_translate_config_crud(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    default = api.get_translate_config(2)
    assert default["target_language"] == "zh-CN"
    assert default["auto_translate"] is False
    assert default["model"] == ""
    assert default["configured"] is False

    saved = api.update_translate_config(
        2, {"target_language": "ja", "auto_translate": True, "model": " gpt-4.1-mini "}
    )
    assert saved == {
        "ok": True,
        "subscription_id": 2,
        "target_language": "ja",
        "auto_translate": True,
        "model": "gpt-4.1-mini",
    }
    loaded = api.get_translate_config(2)
    assert loaded["target_language"] == "ja"
    assert loaded["auto_translate"] is True
    assert loaded["model"] == "gpt-4.1-mini"
    assert loaded["configured"] is True

    # 留空保存 = 清除模型覆盖
    cleared = api.update_translate_config(
        2, {"target_language": "ja", "auto_translate": True, "model": ""}
    )
    assert cleared["model"] == ""

    with pytest.raises(api.HTTPException) as exc:
        api.update_translate_config(999, {"target_language": "ja"})
    assert exc.value.status_code == 404
    with pytest.raises(api.HTTPException) as exc:
        api.update_translate_config(2, {"target_language": "not a lang!"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.update_translate_config(2, {"auto_translate": "yes"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.update_translate_config(2, {"model": "m" * 201})
    assert exc.value.status_code == 400


def test_board_settings_defaults_and_save(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    defaults = api.board_settings()
    assert defaults["available"] is True
    assert defaults["summary_prompt"] == "global prompt"
    assert defaults["translate"] == {
        "target_language": "zh-CN",
        "auto_translate": False,
        "model": "",
    }

    saved = api.board_set_translate_settings(
        {"target_language": "ja", "auto_translate": True, "model": " gpt-4.1-mini "}
    )
    assert saved["ok"] is True
    assert saved["translate"] == {
        "target_language": "ja",
        "auto_translate": True,
        "model": "gpt-4.1-mini",
    }

    loaded = api.board_settings()
    assert loaded["translate"] == saved["translate"]

    # 留空模型 = 清除覆盖
    cleared = api.board_set_translate_settings(
        {"target_language": "ja", "auto_translate": False, "model": ""}
    )
    assert cleared["translate"]["model"] == ""

    with pytest.raises(api.HTTPException) as exc:
        api.board_set_translate_settings({"target_language": "bad lang!"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.board_set_translate_settings({"auto_translate": "yes"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.board_set_translate_settings({"model": "m" * 201})
    assert exc.value.status_code == 400


def test_board_reading_settings_roundtrip(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    # 缺省开：与旧版 localStorage 的默认值保持一致
    defaults = api.board_settings()["reading"]
    assert defaults["scroll_read"] is True
    assert defaults["enabled"] is False
    assert defaults["first_enabled_at"] is None
    assert api.board_meta()["reading"] == defaults

    saved = api.board_set_reading_settings({"scroll_read": False})
    assert saved["ok"] is True
    assert saved["reading"] == dict(defaults, scroll_read=False)
    assert api.board_settings()["reading"] == saved["reading"]
    assert api.board_meta()["reading"] == saved["reading"]

    with pytest.raises(api.HTTPException) as exc:
        api.board_set_reading_settings({"scroll_read": "0"})
    assert exc.value.status_code == 400


def test_reading_first_enable_global_params_and_atomic_group_overrides(api, tmp_path):
    from datetime import datetime, timedelta

    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    saved = api.board_set_reading_settings({
        "enabled": True,
        "params": {
            "batch_size": 20,
            "max_wait_hours": 4,
            "min_batch": 2,
            "filter_min_score": 35,
        },
    })["reading"]
    start = datetime.fromisoformat(saved["first_enabled_at"])
    assert start - datetime.fromisoformat(saved["candidate_since"]) == timedelta(hours=24)
    assert saved["params"]["max_wait_hours"] == 4
    assert saved["params"]["filter_min_score"] == 35
    for params in ({"min_batch": 101}, {"batch_size": 0}, {"min_batch": 1.5}):
        with pytest.raises(api.HTTPException):
            api.board_set_reading_settings({"enabled": False, "params": params})
        assert api.board_settings()["reading"] == saved
    api.board_set_reading_settings({"enabled": False})
    assert api.board_set_reading_settings({"enabled": True})["reading"] == saved

    group = api.board_update_group_reading(2, {
        "score_prompt": "只看深度分析",
        "preference": "教程",
        "batch_size": 10,
        "max_wait_hours": 3,
        "min_batch": 2,
        "filter_min_score": 0,
    })["group"]
    assert group["sources"]["batch_size"] == "group"
    assert group["overrides"]["filter_min_score"] == 0
    assert group["score_prompt_source"] == "group"
    assert group["preference"] == "教程"
    assert group["overrides"]["max_wait_hours"] == 3

    reset = api.board_update_group_reading(2, {
        "reset": ["score_prompt", "batch_size", "max_wait_hours", "min_batch", "filter_min_score"],
    })["group"]
    assert reset["overrides"] == {}
    assert reset["score_prompt_source"] == "default"
    assert reset["preference"] == "教程"  # 恢复评分参数不影响个人兴趣偏好
    with sqlite3.connect(db) as conn:
        config = api._group_reading_config(conn, 2)
    assert config["preference"] == "教程"
    assert "score_prompt" not in config

    # 图片分组同样可配置策略。
    api.board_set_group_panel(2, {"in_all": False})
    image_group = api.board_update_group_reading(2, {"filter_min_score": 10})["group"]
    assert image_group["image"] is True
    assert image_group["effective"]["filter_min_score"] == 10

def test_smart_cursor_freezes_late_scores(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api.board_set_reading_settings({"enabled": True})
    score_sql = """INSERT INTO reading_scores
        (article_id, group_id, content_score, total_score, level, scored_at, version)
        VALUES (?, 2, ?, ?, 'S', ?, ?)"""
    now = api._now_iso()
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO articles (subscription_id, title, link) VALUES (2, '测试', 'https://example.com/c')")
        conn.execute("UPDATE articles SET fetched_at = ?", (now,))
        conn.executemany(score_sql, [(1, 85, 85, now, 1), (3, 85, 85, now, 1)])
        api._write_board_config(conn, "reading_scores_version", "1")
    first = api.board_items(view="all", sort="smart", limit=1)
    assert [i["id"] for i in first["items"]] == [3]
    with sqlite3.connect(db) as conn:
        conn.execute(score_sql, (2, 99, 99, now, 2))
        api._write_board_config(conn, "reading_scores_version", "2")
    rest = api.board_items(view="all", sort="smart", smart_cursor=first["next_smart_cursor"])
    assert [i["id"] for i in rest["items"]] == [1, 2]
    assert rest["items"][-1]["total_score"] is None
    synced = api.board_items(view="all", sort="smart", smart_version=first["version"])
    assert [i["id"] for i in synced["items"]] == [3, 1, 2]
    assert api.board_items(view="all", sort="smart")["items"][0]["id"] == 2


def test_delete_subscription_recomputes_focus_from_remaining_reports(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api.board_set_reading_settings({"enabled": True})
    now = api._now_iso()
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO subscriptions (id, name, url, source_group_id) "
                     "VALUES (3, '来源乙', 'https://example.com/other', 2)")
        conn.execute("INSERT INTO articles (subscription_id, title, fetched_at) "
                     "VALUES (3, '报道乙', ?)", (now,))
        conn.execute("INSERT INTO reading_events (id, group_id, title, score, last_report_at, created_at) "
                     "VALUES (1, 2, '事件', 95, ?, ?)", (now, now))
        conn.executemany("INSERT INTO reading_scores "
                         "(article_id, group_id, content_score, total_score, level, scored_at) "
                         "VALUES (?, 2, ?, ?, 'A', ?)", [(2, 95, 95, now), (3, 81, 81, now)])
        conn.executemany("INSERT INTO reading_event_reports(event_id, article_id, group_id, added_at) "
                         "VALUES (1, ?, 2, ?)", [(2, now), (3, now)])
    api.board_delete_subscription(2)
    event = api.board_focus(2)["groups"][0]["events"][0]
    assert event["score"] == 81
    assert [report["id"] for report in event["reports"]] == [3]


def test_focus_read_snapshot_expiry_and_image_groups_participate(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api.board_set_reading_settings({"enabled": True})
    now = api._now_iso()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE articles SET fetched_at = ?", (now,))
        conn.executemany(
            "INSERT INTO reading_scores (article_id, group_id, content_score, "
            "total_score, level, scored_at) VALUES (?, 2, ?, ?, 'A', ?)",
            [(1, 90, 90, now), (2, 90, 90, now)],
        )
        conn.execute("INSERT INTO reading_events (id, group_id, title, score, last_report_at, created_at) "
                     "VALUES (1, 2, '事件', 90, ?, ?)", (now, now))
        conn.executemany("INSERT INTO reading_event_reports(event_id, article_id, group_id, added_at) "
                         "VALUES (1, ?, 2, ?)", [(1, now), (2, now)])

    def reports():
        return api.board_focus(2)["groups"][0]["events"][0]["reports"]

    shown = reports()
    assert {item["id"]: item["read"] for item in shown} == {1: True, 2: False}
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO articles (id, subscription_id, title, link, fetched_at) "
                     "VALUES (3, 2, '更新', 'https://example.com/c', ?)", (now,))
        conn.execute("INSERT INTO reading_scores (article_id, group_id, content_score, "
                     "total_score, level, scored_at) VALUES (3, 2, 90, 90, 'A', ?)", (now,))
        conn.execute("INSERT INTO reading_event_reports(event_id, article_id, group_id, added_at) "
                     "VALUES (1, 3, 2, ?)", (now,))
    api.board_read_many({"ids": [item["id"] for item in shown]})
    assert [item["id"] for item in reports() if not item["read"]] == [3]
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE reading_events SET last_report_at = datetime('now', '-25 hours')")
    assert not api.board_focus(2)["groups"][0]["events"]
    # 图片分组只决定阅读入口；今日焦点仍包含该分组。
    api.board_set_group_panel(2, {"in_all": False})
    assert api.board_focus(2)["groups"]


def test_board_manual_fetch_request_and_status(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    idle = api.board_fetch_status()
    assert idle["available"] is True
    assert idle["pending"] is False

    first = api.board_fetch_now()
    assert first["ok"] is True
    assert first["pending"] is True
    assert first["requested_at"]

    # 已有未处理的请求时不重复排队
    second = api.board_fetch_now()
    assert second["requested_at"] == first["requested_at"]

    pending = api.board_fetch_status()
    assert pending["state"] == "pending"
    assert pending["pending"] is True
    assert pending["requested_at"] == first["requested_at"]

    queue = api._job_queue()
    assert queue.claim()["id"] == first["job_id"] == second["job_id"]
    assert api.board_fetch_status()["state"] == "running"
    assert api.board_fetch_now()["job_id"] == first["job_id"]
    assert queue.submit("fetch", {"subscription_id": None}) == first["job_id"]
    queue.finish(first["job_id"], {"total_new_articles": 3})

    done = api.board_fetch_status()
    assert done["state"] == "done"
    assert done["pending"] is False
    assert done["new_articles"] == 3
    assert api.board_fetch_now()["job_id"] != first["job_id"]
    assert api.board_job_status(first["job_id"])["result"]["total_new_articles"] == 3


def test_subscription_visibility_filters_board_and_list(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    hidden = api.update_subscription_visibility(2, {"visible_in_panel": False})
    assert hidden == {"ok": True, "subscription_id": 2, "visible_in_panel": False}

    assert api.list_subscriptions()["subscriptions"] == []
    assert len(api.list_subscriptions(include_hidden=True)["subscriptions"]) == 1
    assert api.board_items()["total"] == 0
    assert api.board_items(view="all", include_hidden=True)["total"] == 2
    assert api.board_meta()["counts"]["total"] == 0

    api.update_subscription_visibility(2, {"visible_in_panel": True})
    assert api.board_meta()["counts"]["total"] == 2

    with pytest.raises(api.HTTPException) as exc:
        api.update_subscription_visibility(999, {"visible_in_panel": True})
    assert exc.value.status_code == 404
    with pytest.raises(api.HTTPException) as exc:
        api.update_subscription_visibility(2, {"visible_in_panel": 1})
    assert exc.value.status_code == 400


def test_translate_article_uses_cache_and_sanitizes(api, tmp_path, monkeypatch):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE articles SET content = ? WHERE id = 2",
        ("<p>Original body</p>",),
    )
    conn.commit()
    conn.close()

    fake = _FakeLlm(
        '{"title": "译文标题", "content": "<p>你好</p><script>bad()</script>"}'
    )
    jobs = _FakeJobQueue()
    monkeypatch.setattr(api, "_job_queue", lambda: jobs)

    pending = api.translate_article(2, {"target_language": "zh-CN"})
    assert pending == {"pending": True, "job_id": 1}
    assert jobs.submitted == [
        ("translate", {"article_id": 2, "target_language": "zh-CN", "force": False})
    ]
    assert not fake.calls
    first = reader.run_translate_task(db, jobs.submitted[0][1], fake)
    assert first["translated_title"] == "译文标题"
    assert "你好" in first["translated_content"]
    assert "script" not in first["translated_content"].lower()
    assert first["cached"] is False
    assert len(fake.calls) == 1
    # 订阅没配置翻译模型时不传 model，走宿主默认
    assert "model" not in fake.kwargs_seen[0]

    second = api.translate_article(2, {"target_language": "zh-CN"})
    assert second["cached"] is True
    assert second["translated_content"] == first["translated_content"]
    assert len(fake.calls) == 1

    # force 重新翻译会再调一次 LLM，且带上「设置」页的全局翻译模型
    api.board_set_translate_settings(
        {"target_language": "zh-CN", "auto_translate": False, "model": "gpt-4.1-mini"}
    )
    forced = api.translate_article(2, {"target_language": "zh-CN", "force": True})
    assert forced == {"pending": True, "job_id": 2}
    reader.run_translate_task(db, jobs.submitted[-1][1], fake)
    assert len(fake.calls) == 2
    assert fake.kwargs_seen[-1]["model"] == "gpt-4.1-mini"

    with pytest.raises(api.HTTPException) as exc:
        api.translate_article(2, {"target_language": "bad lang!"})
    assert exc.value.status_code == 400


def test_translate_article_without_llm_fails_in_worker(api, tmp_path, monkeypatch):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    jobs = _FakeJobQueue()
    monkeypatch.setattr(api, "_job_queue", lambda: jobs)
    assert api.translate_article(2, {"target_language": "zh-CN"}) == {
        "pending": True,
        "job_id": 1,
    }
    with pytest.raises(reader.TranslationError, match="unavailable"):
        reader.run_translate_task(db, jobs.submitted[0][1], None)


# ---------------------------------------------------------------------------
# 本轮改动：订阅人、接收端绑定、游标分页/排序、筛选已读、OPML
# ---------------------------------------------------------------------------

def test_add_subscriber_backfills_existing_articles(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()
    conn = sqlite3.connect(db)
    pending_id = conn.execute(
        "INSERT INTO articles (subscription_id, title, ai_filter_batch_state) "
        "VALUES (2, 'pending article', 1)"
    ).lastrowid
    conn.commit()
    conn.close()

    result = api.add_subscriber(2, {"umo": "telegram:300"})
    assert result["ok"] is True
    assert result["remaining_subscribers"] == 1
    assert result["subscription_stopped"] is False
    assert result["subscriber"]["adapter_type"] == "telegram"
    # 旧版批次待审文章在迁移后已解除隐藏，和其他既有文章一起回填。
    assert result["backfilled"] == 3

    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT article_id FROM article_sent WHERE subscriber_id = ? ORDER BY article_id",
        (result["subscriber"]["id"],),
    ).fetchall()
    conn.close()
    assert [r[0] for r in rows] == [1, 2, pending_id]
    assert api.list_subscribers(2)["subscribers"][0]["umo"] == "telegram:300"

    with pytest.raises(api.HTTPException) as exc:
        api.add_subscriber(2, {"umo": "telegram:300"})
    assert exc.value.status_code == 409
    with pytest.raises(api.HTTPException) as exc:
        api.add_subscriber(2, {"umo": "bad umo"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.add_subscriber(999, {"umo": "telegram:1"})
    assert exc.value.status_code == 404


def test_board_items_cursor_and_sort(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    conn = sqlite3.connect(db)
    conn.execute("UPDATE articles SET fetched_at = '2026-11-10 10:00:00' WHERE id = 1")
    conn.execute("UPDATE articles SET fetched_at = '2026-11-10 11:00:00' WHERE id = 2")
    conn.commit()
    conn.close()

    newest = api.board_items(view="all", limit=1)
    assert [i["id"] for i in newest["items"]] == [2]
    assert newest["sort"] == "newest"
    second = api.board_items(
        view="all",
        limit=1,
        cursor_fetched_at=newest["items"][0]["fetched_at"],
        cursor_id=newest["items"][0]["id"],
    )
    assert second["cursor_used"] is True
    assert [i["id"] for i in second["items"]] == [1]

    oldest = api.board_items(view="all", limit=1, sort="oldest")
    assert [i["id"] for i in oldest["items"]] == [1]
    older = api.board_items(
        view="all",
        limit=1,
        sort="oldest",
        cursor_fetched_at=oldest["items"][0]["fetched_at"],
        cursor_id=oldest["items"][0]["id"],
    )
    assert older["cursor_used"] is True
    assert [i["id"] for i in older["items"]] == [2]

    # 非法 sort 退回最新优先，不报错
    assert api.board_items(view="all", limit=1, sort="bogus")["items"][0]["id"] == 2


def test_read_all_respects_view_and_query(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    # 隐藏的订阅不在「全部标已读」范围内
    api.update_subscription_visibility(2, {"visible_in_panel": False})
    assert api.board_read_all({"view": "all"})["marked"] == 0
    assert api.board_item_detail(2)["read"] is False
    api.update_subscription_visibility(2, {"visible_in_panel": True})

    # 搜索条件参与范围：只标命中「未推送」的那一篇
    marked = api.board_read_all({"view": "all", "q": "未推送"})
    assert marked["ok"] is True and marked["marked"] == 1
    assert marked["remaining_unread"] == 0
    assert api.board_item_detail(2)["read"] is True

    with pytest.raises(api.HTTPException) as exc:
        api.board_read_all({"view": "bogus"})
    assert exc.value.status_code == 400


def test_opml_export_and_import(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    exported = api.export_opml()
    assert exported["ok"] is True and exported["count"] == 1
    assert 'xmlUrl="https://example.com/feed.xml"' in exported["opml"]
    assert 'text="财经"' in exported["opml"]

    content = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0"><head><title>t</title></head><body>
  <outline text="财经">
    <outline type="rss" text="重复" xmlUrl="https://example.com/feed.xml" />
    <outline type="rss" text="新增" xmlUrl="https://example.com/new.xml" />
  </outline>
  <outline text="读书">
    <outline type="rss" text="书评" xmlUrl="https://example.com/books.xml" />
  </outline>
</body></opml>"""
    result = api.import_opml({"content": content})
    assert result["ok"] is True
    assert result["created"] == ["新增", "书评"]
    assert result["groups_created"] == ["读书"]
    assert [s["url"] for s in result["skipped"]] == ["https://example.com/feed.xml"]

    by_url = {s["url"]: s for s in api.board_subscriptions()["subscriptions"]}
    assert by_url["https://example.com/new.xml"]["group_id"] == 2
    assert by_url["https://example.com/books.xml"]["group_id"] not in (1, 2)
    assert by_url["https://example.com/books.xml"]["interval"] == 5
    assert by_url["https://example.com/books.xml"]["visible_in_panel"] is True

    with pytest.raises(api.HTTPException) as exc:
        api.import_opml({"content": "<opml><body><outline text='x'/></body></opml>"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.import_opml({"content": "not xml"})
    assert exc.value.status_code == 400


def test_group_in_all_toggle_scopes_aggregate(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    meta = api.board_meta()
    assert all(g["in_all"] is True for g in meta["groups"])
    assert meta["counts"]["total"] == 2

    saved = api.board_set_group_panel(2, {"in_all": False})
    assert saved == {"ok": True, "group_id": 2, "in_all": False}

    meta = api.board_meta()
    group2 = [g for g in meta["groups"] if g["id"] == 2][0]
    assert group2["in_all"] is False
    assert meta["counts"]["total"] == 0
    assert api.board_items(view="all")["total"] == 0
    # 即使显式指定分组或订阅也只能在图片页显示。
    for filters in ({"group_id": 2}, {"subscription_id": 2}, {"q": "文章"}):
        assert api.board_items(view="all", **filters)["total"] == 0
        assert api.board_items(view="all", images=True, **filters)["total"] == 2
        assert api.board_read_all({"view": "all", **filters})["marked"] == 0
    assert api.board_meta(images=True)["counts"]["unread"] == 1
    api.board_set_star(2, {"value": True})
    assert api.board_items(view="starred")["total"] == 0
    assert api.board_items(view="starred", images=True)["total"] == 1
    api.board_read_many({"ids": [2]})
    # 聚合已读也不会波及被排除的分组
    assert api.board_read_all({"view": "all"})["marked"] == 0
    assert api.board_item_detail(2, images=True)["read"] is False

    api.board_set_group_panel(2, {"in_all": True})
    assert api.board_meta()["counts"]["total"] == 2
    assert api.board_items(view="all")["total"] == 2

    with pytest.raises(api.HTTPException) as exc:
        api.board_set_group_panel(2, {"in_all": "yes"})
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc:
        api.board_set_group_panel(999, {"in_all": False})
    assert exc.value.status_code == 404


def _add_video_article(db: Path, link: str) -> int:
    conn = sqlite3.connect(db)
    cur = conn.execute(
        "INSERT INTO articles (subscription_id, title, link, image_urls) "
        "VALUES (2, '视频条目', ?, '')",
        (link,),
    )
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    return new_id


def test_pornhub_cover_and_embed(api, tmp_path, monkeypatch):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    video_id = _add_video_article(
        db, "https://www.pornhub.com/view_video.php?viewkey=0badc0de"
    )

    item = [i for i in api.board_items(view="all")["items"] if i["id"] == video_id][0]
    assert item["image"] is None
    assert item["cover_pending"] is True
    # 已知站点不用抓页面就能给出播放器
    assert item["video_embed"] == "https://www.pornhub.com/embed/0badc0de"

    calls = []

    def fake_meta(link):
        calls.append(link)
        return "https://cdn.example.com/thumb.jpg", None

    monkeypatch.setattr(reader, "_fetch_page_meta", fake_meta)
    jobs = _FakeJobQueue()
    monkeypatch.setattr(api, "_job_queue", lambda: jobs)
    assert api.board_item_cover(video_id) == {"pending": True, "job_id": 1}
    assert jobs.submitted == [("cover", {"article_id": video_id})]
    first = reader.run_cover_task(db, video_id)
    assert first == {
        "ok": True,
        "image_url": "https://cdn.example.com/thumb.jpg",
        "video_embed": "https://www.pornhub.com/embed/0badc0de",
        "cached": False,
    }
    second = api.board_item_cover(video_id)
    assert second["cached"] is True
    assert calls == ["https://www.pornhub.com/view_video.php?viewkey=0badc0de"]

    item = [i for i in api.board_items(view="all")["items"] if i["id"] == video_id][0]
    assert item["image"] == "https://cdn.example.com/thumb.jpg"
    assert item["cover_pending"] is False


def test_generic_link_meta_cover_and_embed(api, tmp_path, monkeypatch):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    video_id = _add_video_article(db, "https://video.example.com/watch/abc123")

    item = [i for i in api.board_items(view="all")["items"] if i["id"] == video_id][0]
    assert item["cover_pending"] is True
    assert item["video_embed"] is None

    monkeypatch.setattr(
        reader,
        "_fetch_page_meta",
        lambda link: ("https://cdn.example.com/cover.jpg", "https://player.example.com/embed/abc123"),
    )
    jobs = _FakeJobQueue()
    monkeypatch.setattr(api, "_job_queue", lambda: jobs)
    assert api.board_item_cover(video_id) == {"pending": True, "job_id": 1}
    result = reader.run_cover_task(db, video_id)
    assert result == {
        "ok": True,
        "image_url": "https://cdn.example.com/cover.jpg",
        "video_embed": "https://player.example.com/embed/abc123",
        "cached": False,
    }
    item = [i for i in api.board_items(view="all")["items"] if i["id"] == video_id][0]
    assert item["image"] == "https://cdn.example.com/cover.jpg"
    assert item["video_embed"] == "https://player.example.com/embed/abc123"
    assert item["cover_pending"] is False


def test_link_meta_failure_is_cached(api, tmp_path, monkeypatch):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    other_id = _add_video_article(db, "https://example.com/watch?v=abc123456")

    calls = []

    def fake_meta(link):
        calls.append(link)
        return None, None

    monkeypatch.setattr(reader, "_fetch_page_meta", fake_meta)
    jobs = _FakeJobQueue()
    monkeypatch.setattr(api, "_job_queue", lambda: jobs)
    assert api.board_item_cover(other_id) == {"pending": True, "job_id": 1}
    assert reader.run_cover_task(db, other_id) == {
        "ok": True,
        "image_url": "",
        "video_embed": None,
        "cached": False,
    }
    assert calls == ["https://example.com/watch?v=abc123456"]
    item = [i for i in api.board_items(view="all")["items"] if i["id"] == other_id][0]
    assert item["cover_pending"] is False
    # failed 之后不再重复请求
    api.board_item_cover(other_id)
    assert calls == ["https://example.com/watch?v=abc123456"]

    with pytest.raises(api.HTTPException) as exc:
        api.board_item_cover(999)
    assert exc.value.status_code == 404


def test_known_video_link_media(api):
    player, thumb = api.media.provider_video(
        api.media.http_parts("https://www.pornhub.com/view_video.php?viewkey=0badc0de")
    )
    assert player == "https://www.pornhub.com/embed/0badc0de"
    assert thumb is None
    assert api.media.video_media("https://example.com/watch/1") == (None, None)
    assert api.media.video_media("") == (None, None)


def test_page_meta_parsing(api, monkeypatch):
    html = b"""<html><head>
      <meta property="og:image" content="https://cdn.example.com/a.jpg" />
      <meta property="og:video:type" content="text/html" />
      <meta property="og:video:url" content="https://player.example.com/embed/1" />
      <title>x</title></head><body>...</body></html>"""
    monkeypatch.setattr(reader, "_fetch_page_head", lambda link: html)
    assert reader._fetch_page_meta("https://example.com/a") == (
        "https://cdn.example.com/a.jpg",
        "https://player.example.com/embed/1",
    )

    twitter = b"""<html><head>
      <meta name="twitter:image" content="https://cdn.example.com/b.jpg" />
      <meta name="twitter:card" content="player" />
      <meta name="twitter:player" content="https://player.example.com/embed/2" />
    </head></html>"""
    monkeypatch.setattr(reader, "_fetch_page_head", lambda link: twitter)
    assert reader._fetch_page_meta("https://example.com/b") == (
        "https://cdn.example.com/b.jpg",
        "https://player.example.com/embed/2",
    )

    # 非 iframe 的视频类型不当作播放器
    mp4 = b'<html><head><meta property="og:video:type" content="video/mp4" />' \
          b'<meta property="og:video:url" content="https://cdn.example.com/v.mp4" /></head></html>'
    monkeypatch.setattr(reader, "_fetch_page_head", lambda link: mp4)
    assert reader._fetch_page_meta("https://example.com/c") == (None, None)

    # 非法协议/相对地址丢弃
    junk = b'<html><head><meta property="og:image" content="javascript:alert(1)" /></head></html>'
    monkeypatch.setattr(reader, "_fetch_page_head", lambda link: junk)
    assert reader._fetch_page_meta("https://example.com/d") == (None, None)


def test_page_url_ssrf_guard(api):
    assert reader._is_safe_page_url("http://127.0.0.1/x") is False
    assert reader._is_safe_page_url("http://localhost/x") is False
    assert reader._is_safe_page_url("http://[::1]/x") is False
    assert reader._is_safe_page_url("http://169.254.169.254/x") is False
    assert reader._is_safe_page_url("http://239.524.461.384/x") is False
    assert reader._is_safe_page_url("file:///etc/passwd") is False
    assert reader._is_safe_page_url("javascript:alert(1)") is False
    assert reader._is_safe_page_url("https://example.com/x") is True


def test_parse_image_urls_unescapes_and_filters(api):
    raw = (
        "https://img.example.com/p?url=x?format=jpg&amp;name=orig|||"
        "https://cdn.example.com/a.mp4?tag=1|||javascript:alert(1)"
    )
    assert api.media.parse_image_urls(raw) == [
        "https://img.example.com/p?url=x?format=jpg&name=orig"
    ]
    assert api.media.parse_image_urls('["https://a.example.com/x.jpg"]') == [
        "https://a.example.com/x.jpg"
    ]
    # 缩略图路径里带 .mp4/ 但最终是 .jpg，不能误杀
    ph = "https://pix.example.com/videos/202611/18/1/original_1.mp4/plain/a.jpg"
    assert api.media.parse_image_urls(ph) == [ph]


def test_content_cover_and_poster(api, tmp_path, monkeypatch):
    assert api.media.content_cover(
        '<img src="https://cdn.example.com/a.jpg?x=1&amp;y=2">'
    ) == "https://cdn.example.com/a.jpg?x=1&y=2"
    assert api.media.content_cover(
        '<img src="https://cdn.example.com/v.mp4">'
        '<video poster="https://cdn.example.com/poster.jpg"></video>'
    ) == "https://cdn.example.com/poster.jpg"
    assert api.media.content_cover("<p>no media</p>") is None

    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    conn = sqlite3.connect(db)
    cur = conn.execute(
        "INSERT INTO articles (subscription_id, title, link, image_urls, content) "
        "VALUES (2, '视频条目', 'https://video.example.com/watch/abc', '', ?)",
        (
            '<video poster="https://img.example.com/poster.jpg" '
            'src="https://cdn.example.com/v.mp4"></video>',
        ),
    )
    conn.commit()
    vid = cur.lastrowid
    conn.close()

    calls = []
    monkeypatch.setattr(
        reader, "_fetch_page_meta", lambda link: calls.append(link) or (None, None)
    )
    jobs = _FakeJobQueue()
    monkeypatch.setattr(api, "_job_queue", lambda: jobs)
    assert api.board_item_cover(vid) == {"pending": True, "job_id": 1}
    result = reader.run_cover_task(db, vid)
    assert result["image_url"] == "https://img.example.com/poster.jpg"
    assert result["video_embed"] is None
    # 正文（poster）已有封面时不再抓目标页
    assert calls == []
    assert api.board_item_cover(vid)["cached"] is True
    assert calls == []


def test_filtered_view_uses_duplicate_flag(api, tmp_path):
    """ai_filter_result=1 才是被 AI 判定重复（过滤），0 表示未重复。"""
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()

    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE articles SET ai_filter_result = 1, ai_filter_batch_state = 2 WHERE id = 1"
    )
    conn.execute("UPDATE articles SET ai_filter_result = 0 WHERE id = 2")
    conn.commit()
    conn.close()

    filtered = api.board_items(view="filtered")
    assert [item["title"] for item in filtered["items"]] == ["已推送文章"]
    assert api.board_meta()["counts"]["filtered"] == 1


def test_filtered_articles_are_not_unread(api, tmp_path):
    """被 AI 判定重复的文章不再计入未读视图与未读计数。"""
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    conn = sqlite3.connect(db)
    conn.execute("UPDATE articles SET ai_filter_result = 1 WHERE id = 2")
    conn.commit()
    conn.close()

    assert api.board_items(view="unread")["items"] == []
    meta = api.board_meta()
    assert meta["counts"]["unread"] == 0
    assert meta["subscriptions"][0]["unread"] == 0
    # 「已过滤」视图仍然能看到它
    assert [i["title"] for i in api.board_items(view="filtered")["items"]] == ["未推送文章"]


def test_released_pending_articles_are_visible_but_historical_filter_stays(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    bootstrap = api._connect()
    bootstrap.close()
    conn = sqlite3.connect(db)
    pending_id = conn.execute(
        "INSERT INTO articles (subscription_id, title, content, ai_filter_batch_state) "
        "VALUES (2, 'released pending title', 'released pending content', 1)"
    ).lastrowid
    historical_id = conn.execute(
        "INSERT INTO articles (subscription_id, title, content, ai_filter_batch_state, "
        "ai_filter_result) VALUES (2, 'historical filtered title', 'body', 2, 1)"
    ).lastrowid
    duplicate_id = conn.execute(
        "INSERT INTO articles (subscription_id, title, duplicate_of, ai_filter_batch_state) "
        "VALUES (2, 'still duplicate', 1, 1)"
    ).lastrowid
    conn.execute(
        "INSERT INTO ai_request_log "
        "(created_at, kind, group_id, subscription_id, system_prompt, prompt, output) "
        "VALUES ('2026-01-01', 'filter', 2, 2, 'legacy system', "
        "'legacy prompt', 'legacy output')"
    )
    log_id = conn.execute("SELECT MAX(id) FROM ai_request_log").fetchone()[0]
    conn.commit()
    conn.close()

    # First dashboard open releases state-1 rows and keeps historical filter rows.
    meta = api.board_meta()
    assert pending_id in {item["id"] for item in api.board_items(view="all", limit=50)["items"]}
    assert pending_id in {
        item["id"] for item in api.board_items(q="released pending", limit=50)["items"]
    }
    assert api.board_item_detail(pending_id)["available"] is True
    assert api.board_item_detail(pending_id)["title"] == "released pending title"

    assert historical_id not in {
        item["id"] for item in api.board_items(view="all", limit=50)["items"]
    }
    filtered = api.board_items(view="filtered", limit=50)["items"]
    assert historical_id in {item["id"] for item in filtered}
    assert next(item for item in filtered if item["id"] == historical_id)["filter_kind"] == "ai"

    assert duplicate_id not in {
        item["id"] for item in api.board_items(view="all", limit=50)["items"]
    }
    duplicates = api.board_item_detail(1)["duplicates"]
    assert [item["id"] for item in duplicates] == [duplicate_id]
    assert meta["subscriptions"][0]["unread"] >= 1

    # Historical AI filter logs remain readable; only the independent service is gone.
    log = api.board_ai_log_detail(log_id)
    assert log["kind"] == "filter"
    assert log["prompt"] == "legacy prompt"
    assert api.board_ai_logs(kind="filter")["total"] == 1


def test_ai_log_filter_history_is_queryable_but_new_filter_kind_is_not_written(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO ai_request_log (created_at, kind, prompt) "
            "VALUES ('2026-01-01', 'filter', 'legacy prompt')"
        )
        conn.execute(
            "INSERT INTO ai_request_log (created_at, kind, prompt) "
            "VALUES ('2026-01-02', 'reading_score', 'score prompt')"
        )
    assert api.board_ai_logs(kind="filter")["total"] == 1
    assert api.board_ai_logs(kind="reading_score")["total"] == 1
    assert api.board_ai_logs(kind="summary")["total"] == 0


def test_dashboard_job_queue_loads_by_plugin_path(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    queued = api.board_item_cover(2)
    assert queued["pending"] is True
    assert api.board_job_status(queued["job_id"]) == {
        "state": "pending",
        "worker_active": False,
        "result": None,
        "error": "",
    }


def test_dashboard_can_open_a_queue_only_database(api, tmp_path):
    db = tmp_path / "rss.db"
    api._db_path = lambda: db
    api._job_queue().submit("fetch", {"subscription_id": None})
    conn = api._connect()
    assert conn is not None
    conn.close()
    assert not api.board_focus()["available"]
    assert not api.board_reading_status()["available"]
    assert not api.board_set_reading_settings({"enabled": True})["ok"]


def test_long_subscription_url_is_accepted(api, tmp_path):
    """RSSHub/站点筛选 URL 常超过 500 字符，只有异常大的输入才应被拒绝。"""
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db

    long_url = "https://example.com/feed.xml?" + "&".join(
        "p%d=value" % i for i in range(120)
    )
    assert 500 < len(long_url) < api._SUB_URL_MAX_CHARS

    created = api.board_create_subscription({"url": long_url, "name": "长链接订阅"})
    assert created["ok"] is True
    sub_id = created["subscription"]["id"]
    assert created["subscription"]["url"] == long_url

    edited_url = long_url + "&extra=1"
    updated = api.board_update_subscription(sub_id, {"url": edited_url})
    assert updated["subscription"]["url"] == edited_url

    too_long = "https://example.com/feed.xml?x=" + "a" * api._SUB_URL_MAX_CHARS
    with pytest.raises(api.HTTPException) as exc:
        api.board_create_subscription({"url": too_long, "name": "超长"})
    assert exc.value.status_code == 400
    assert "max" in exc.value.detail


def test_duplicate_articles_hidden_from_lists_but_listed_in_detail(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    # 先走一次面板连接，让 _ensure_board_table 给旧库补上 duplicate_of。
    bootstrap = api._connect()
    bootstrap.close()

    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO subscriptions (id, name, url, source_group_id) "
        "VALUES (3, '镜像源', 'https://example.com/feed2.xml', 2)"
    )
    conn.execute(
        "INSERT INTO articles (subscription_id, title, link, ai_filter_result, duplicate_of) "
        "VALUES (3, '重复文章', 'https://example.com/dup', 1, 2)"
    )
    conn.commit()
    conn.close()

    meta = api.board_meta()
    assert meta["counts"]["total"] == 2
    assert meta["counts"]["unread"] == 1
    assert meta["counts"]["filtered"] == 0

    everything = api.board_items(view="all")
    assert everything["total"] == 2
    assert all(item["id"] != 3 for item in everything["items"])

    filtered = api.board_items(view="filtered")
    assert filtered["total"] == 0

    canonical = api.board_item_detail(2)
    assert [d["id"] for d in canonical["duplicates"]] == [3]
    assert canonical["duplicates"][0]["subscription_name"] == "镜像源"

    duplicate = api.board_item_detail(3)
    assert duplicate["duplicate_of"] == 2
    assert duplicate["duplicate_of_article"]["id"] == 2

    api.board_update_subscription(3, {"source_group_id": 1})
    api.board_set_group_panel(1, {"in_all": False})
    assert api.board_item_detail(2)["duplicates"] == []
    assert not api.board_item_detail(3, images=True).get("duplicate_of_article")


def test_reading_log_kinds_are_independent(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api.board_settings()
    kinds = ("reading_score", "reading_focus", "filter", "summary")
    with sqlite3.connect(db) as conn:
        conn.executemany("INSERT INTO ai_request_log (created_at, kind) VALUES (?, ?)",
                         [(api._now_iso(), kind) for kind in kinds])
    for kind in kinds:
        assert [log["kind"] for log in api.board_ai_logs(kind=kind)["items"]] == [kind]


def test_reading_status_excludes_live_reads_and_image_panel_keeps_queue(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api.board_set_reading_settings({"enabled": True})
    now = api._now_iso()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE articles SET fetched_at = ?", (now,))
        conn.executemany("INSERT INTO reading_queue(article_id, subscription_id, group_id, eligible_at) "
                         "VALUES (?, 2, 2, ?)", [(1, now), (2, now)])
    assert api.board_reading_status()["pending"] == 1  # 第一篇有推送记录
    api.board_mark_read(2)
    assert api.board_focus()["pending"] == 0
    # 图片分区只改变阅读入口，不再清理评分队列或偏好。
    api.board_set_group_panel(2, {"in_all": False})
    with sqlite3.connect(db) as conn:
        # 标记已读会通过 board_state 触发器移除该行；图片分区不再额外清理。
        assert len(conn.execute("SELECT * FROM reading_queue").fetchall()) == 1


def test_strategy_page_exposes_all_groups_sources_and_counts(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()
    api.board_set_global_score_prompt({"prompt": "全局评分规则"})
    api.board_update_group_reading(2, {
        "score_prompt": "分组评分规则",
        "preference": "教程",
        "filter_min_score": 0,
    })
    api.board_set_group_panel(2, {"in_all": False})

    data = api.board_strategy()
    assert data["available"] is True
    assert data["reading"]["title"]["effective_prompt"] == "全局评分规则"
    groups = {group["id"]: group for group in data["groups"]}
    assert groups[1]["score_prompt_source"] == "global"
    assert groups[1]["effective_score_prompt"] == "全局评分规则"
    assert groups[2]["image"] is True
    assert groups[2]["score_prompt_source"] == "group"
    assert groups[2]["effective_score_prompt"] == "分组评分规则"
    assert groups[2]["overrides"]["filter_min_score"] == 0
    assert groups[2]["preference"] == "教程"
    assert groups[2]["summary_prompt_source"] == "group"
    assert groups[2]["subscription_count"] == 1
    assert groups[2]["summary_enabled_count"] == 1
    assert groups[2]["exclude_from_focus_count"] == 0
    assert data["default_summary_prompt"]


def test_batch_ai_switches_update_only_selected_sources(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api._connect().close()
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO subscriptions (id, name, url, source_group_id, ai_filter_enabled) "
            "VALUES (3, '第一组订阅', 'https://example.com/group1.xml', 1, 0)"
        )
    result = api.board_batch_subscription_config({
        "group_id": 2,
        "ai_filter_enabled": True,
        "exclude_from_focus": True,
    })
    assert result["ok"] is True
    assert result["updated"] == 1
    with sqlite3.connect(db) as conn:
        rows = dict(conn.execute(
            "SELECT id, ai_filter_enabled || ':' || exclude_from_focus "
            "FROM subscriptions ORDER BY id"
        ).fetchall())
    assert rows[3] == "0:0"
    assert rows[2] == "1:1"
    with pytest.raises(api.HTTPException):
        api.board_batch_subscription_config({"group_id": 2})
    with pytest.raises(api.HTTPException):
        api.board_batch_subscription_config({"group_id": 2, "ai_filter_enabled": "yes"})


def test_focus_filter_threshold_change_recomputes_events_and_hides_stale_summary(api, tmp_path):
    db = tmp_path / "rss.db"
    _make_db(db)
    api._db_path = lambda: db
    api.board_set_reading_settings({"enabled": True, "params": {"focus_min_score": 0}})
    now = api._now_iso()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE articles SET fetched_at = ?", (now,))
        conn.execute("UPDATE subscriptions SET ai_filter_enabled = 1 WHERE id = 2")
        conn.execute(
            "INSERT INTO reading_scores (article_id, group_id, content_score, total_score, "
            "level, scored_at) VALUES (1, 2, 30, 30, 'C', ?)", (now,)
        )
        conn.execute(
            "INSERT INTO reading_scores (article_id, group_id, content_score, total_score, "
            "level, scored_at) VALUES (2, 2, 90, 90, 'S', ?)", (now,)
        )
        conn.execute(
            "INSERT INTO reading_events (id, group_id, title, summary, score, "
            "summary_report_ids, last_report_at, created_at) "
            "VALUES (1, 2, '混合事件', '同时包含高低分报道', 90, '[1,2]', ?, ?)",
            (now, now),
        )
        conn.executemany(
            "INSERT INTO reading_event_reports(event_id, article_id, group_id, added_at) "
            "VALUES (1, ?, 2, ?)", [(1, now), (2, now)],
        )
    event = api.board_focus(2)["groups"][0]["events"][0]
    assert event["summary"] == "同时包含高低分报道"
    assert {report["id"] for report in event["reports"]} == {1, 2}

    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO board_config (key, value) VALUES ('reading_filter_min_score', '50')"
        )
    event = api.board_focus(2)["groups"][0]["events"][0]
    assert {report["id"] for report in event["reports"]} == {2}
    assert event["score"] == 90
    # The stored summary used the now-filtered report, so it must not be shown.
    assert event["summary"] == ""
    assert event["summary_stale"] is True

    # Turning the filter off makes both reports valid again; the cached summary
    # can be shown without another model call.
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM board_config WHERE key = 'reading_filter_min_score'")
    event = api.board_focus(2)["groups"][0]["events"][0]
    assert {report["id"] for report in event["reports"]} == {1, 2}
    assert event["summary"] == "同时包含高低分报道"
    assert event["summary_stale"] is False

    api.board_set_reading_settings({"params": {"focus_min_score": 80}})
    event = api.board_focus(2)["groups"][0]["events"][0]
    assert [report["id"] for report in event["reports"]] == [2]
    assert event["summary"] == ""
    assert event["summary_stale"] is True
