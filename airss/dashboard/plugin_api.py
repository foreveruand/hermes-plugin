"""airss 仪表盘「RSS 展板」后端（Hermes dashboard plugin）。

路由由 Hermes 挂到 /api/plugins/airss/ 下。

安全约束：绝不写推送语义字段——articles.is_sent 与 article_sent 是
Telegram 推送语义，改了会吞推送，展板任何接口都不碰它们。
展板自己的已读/收藏/反馈状态只存本模块新建的 board_state 表；
面板设置存 board_config 表。在此之外，用户明确授权展板写「配置字段」
（2026-11-10）：subscriptions 的 GLOBAL_CONFIGURABLE_FIELDS（名称、URL、
抓取间隔、分组、关键词、Cookies、图片上限、代理、总结开关、暂停开关）
以及 groups 的 name / persona_prompt / schedules（分组名、总结提示词与
排期）——都是配置，不是投递状态。

数据源与 airss 插件一致：<profile>/data/airss/rss.db。
profile 优先从插件安装位置推断（<profile>/plugins/airss/dashboard/plugin_api.py），
因为 gateway/dashboard 多 profile 进程里的 HERMES_HOME 可能指向 Hermes 根目录，
而不是当前插件所属的 profile；推断失败才回退 HERMES_HOME、~/.hermes。
数据库文件不存在时不抛 500：meta 返回 available:false，items 返回空列表。

文件末尾另有一组不带 /board 前缀的「阅读器」接口（/subscriptions、/articles、
/groups），供独立 RSS 阅读界面使用。面板用户是全局唯一虚拟用户，不落
subscribers 表；因此 subscribers 表里的行都是真实的 Gateway/命令行接收端，
has_gateway_subscriber 直接由它的行数判定。

阅读增强接口（批量已读、翻译、注解、订阅可见性）只写 board_state /
article_notes / translate_config / article_translations 与订阅的
visible_in_panel 配置列，同样不碰 articles.is_sent / article_sent。

分组级「不在全部分组展示」是展板设置，存 board_config（键 group_in_all:<id>），
只影响聚合视图与全局计数，选中该分组时照常显示，不影响抓取与推送。
「设置」页的全局总结提示词与全局翻译设置（目标语言 / 自动翻译 / 模型）
同样存 board_config，翻译模型只覆盖模型名，provider 与鉴权仍由宿主决定。
面板唯一会新增 subscribers 行的是用户明确点击「绑定接收端」：与插件的
add_subscriber 一致，先给新接收端补 article_sent 历史，再交给 Gateway
推送，避免绑定瞬间补推整段历史。OPML 导入导出只读写 subscriptions /
groups 配置。
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import os
import re
import socket
import sqlite3
from datetime import datetime, timezone
from html import escape as _html_escape
from html import unescape as _html_unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from fastapi import APIRouter, Body, HTTPException

router = APIRouter()


def _load_media_module():
    """RSS 媒体解析在插件根目录 media.py，与 fetcher 共用同一份实现。

    dashboard 按文件路径加载本模块（不是 airss 包的一部分），所以这里也按
    文件路径加载，不依赖 sys.path 上有插件目录；也不注册进 sys.modules，
    避免多 profile 同进程时拿到别的 profile 的副本。
    """
    path = Path(__file__).resolve().parent.parent / "media.py"
    spec = importlib.util.spec_from_file_location("airss_media", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


media = _load_media_module()


# ---------------------------------------------------------------------------
# 数据库连接
# ---------------------------------------------------------------------------

def _profile_dir() -> Path:
    """解析当前插件所属 profile 目录。

    安装路径是 <profile>/plugins/airss/dashboard/plugin_api.py，所以
    parents[2] 是 plugins、parents[3] 是 profile。仓库 checkout 里路径
    不满足这个形状，回退 HERMES_HOME / ~/.hermes，避免影响本地调试。
    """
    # 不用 resolve()：插件目录本身可能是软链接，跟随到仓库会丢掉 profile 形状。
    here = Path(__file__).absolute()
    if len(here.parents) > 3 and here.parents[2].name == "plugins":
        return here.parents[3]
    hermes_home = os.environ.get("HERMES_HOME")
    if hermes_home:
        return Path(hermes_home)
    return Path.home() / ".hermes"


def _db_path() -> Path:
    return _profile_dir() / "data" / "airss" / "rss.db"


def _ensure_board_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS board_state (
            article_id INTEGER PRIMARY KEY,
            read_at TEXT,
            feedback INTEGER NOT NULL DEFAULT 0,
            starred INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS board_config (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    # 阅读器扩展表（与数据库本体共用 rss.db；只服务面板，不参与推送）。
    # article_notes：每篇文章一条站内注解。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS article_notes (
            id INTEGER PRIMARY KEY,
            article_id INTEGER NOT NULL,
            note_text TEXT,
            created_at TEXT,
            UNIQUE(article_id)
        )
        """
    )
    # translate_config：按订阅保存默认目标语言、是否自动翻译与翻译模型。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS translate_config (
            subscription_id INTEGER PRIMARY KEY,
            target_language TEXT,
            auto_translate BOOLEAN DEFAULT 0,
            model TEXT,
            created_at TEXT
        )
        """
    )
    # article_translations：翻译结果按（文章, 语言）缓存，重复打开不再调 LLM。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS article_translations (
            id INTEGER PRIMARY KEY,
            article_id INTEGER NOT NULL,
            target_language TEXT NOT NULL,
            translated_title TEXT,
            translated_content TEXT,
            created_at TEXT,
            UNIQUE(article_id, target_language)
        )
        """
    )
    # article_covers：RSS 没给图/视频的条目，按目标页元数据解析出的
    # 封面与嵌入播放器缓存。status: ok（已解析）| failed（不再反复请求）
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS article_covers (
            article_id INTEGER PRIMARY KEY,
            image_url TEXT,
            status TEXT,
            embed_url TEXT,
            fetched_at TEXT
        )
        """
    )
    # 老库迁移：article_covers 早期版本没有 embed_url 列
    cover_cols = [r[1] for r in conn.execute("PRAGMA table_info(article_covers)")]
    if cover_cols and "embed_url" not in cover_cols:
        conn.execute("ALTER TABLE article_covers ADD COLUMN embed_url TEXT")
    # 老库迁移：articles 早期版本没有 duplicate_of 列（跨订阅判重标记）。
    article_cols = [r[1] for r in conn.execute("PRAGMA table_info(articles)")]
    if article_cols and "duplicate_of" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN duplicate_of INTEGER DEFAULT NULL")
    # 老库迁移：board_state 早期版本没有 starred 列
    cols = [r[1] for r in conn.execute("PRAGMA table_info(board_state)")]
    if cols and "starred" not in cols:
        conn.execute(
            "ALTER TABLE board_state ADD COLUMN starred INTEGER NOT NULL DEFAULT 0"
        )
    # 老库迁移：subscriptions 早期版本没有 visible_in_panel 列。
    # 只影响面板展示，默认 1 让现有订阅保持可见；Gateway 推送不受影响。
    sub_cols = [r[1] for r in conn.execute("PRAGMA table_info(subscriptions)")]
    if sub_cols and "visible_in_panel" not in sub_cols:
        conn.execute(
            "ALTER TABLE subscriptions "
            "ADD COLUMN visible_in_panel INTEGER NOT NULL DEFAULT 1"
        )
    # 老库迁移：订阅源级 AI 过滤配置（原为订阅者个人配置）。
    if sub_cols and "ai_filter_enabled" not in sub_cols:
        conn.execute(
            "ALTER TABLE subscriptions ADD COLUMN ai_filter_enabled INTEGER NOT NULL DEFAULT 0"
        )
    if sub_cols and "ai_filter_prompt" not in sub_cols:
        conn.execute("ALTER TABLE subscriptions ADD COLUMN ai_filter_prompt TEXT DEFAULT NULL")
    if sub_cols and "ai_filter_ref_count" not in sub_cols:
        conn.execute(
            "ALTER TABLE subscriptions ADD COLUMN ai_filter_ref_count INTEGER NOT NULL DEFAULT 0"
        )
    # ai_request_log：AI 总结 / 过滤请求日志；由 airss 本体写入，面板只读。
    conn.execute(
        """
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
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ai_request_log_created "
        "ON ai_request_log(created_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ai_request_log_kind ON ai_request_log(kind)"
    )
    # 老库迁移：translate_config 早期版本没有翻译模型列。
    tc_cols = [r[1] for r in conn.execute("PRAGMA table_info(translate_config)")]
    if tc_cols and "model" not in tc_cols:
        conn.execute("ALTER TABLE translate_config ADD COLUMN model TEXT")
    # 老库迁移：groups 早期版本没有分组总结模型覆盖列。
    group_cols = [r[1] for r in conn.execute("PRAGMA table_info(groups)")]
    if group_cols and "summary_model" not in group_cols:
        conn.execute("ALTER TABLE groups ADD COLUMN summary_model TEXT DEFAULT NULL")
    conn.commit()


def _get_board_config(conn: sqlite3.Connection, key: str):
    try:
        row = conn.execute(
            "SELECT value FROM board_config WHERE key = ?", (key,)
        ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def _set_board_config(conn: sqlite3.Connection, key: str, value) -> None:
    if value is None:
        conn.execute("DELETE FROM board_config WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO board_config (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
    conn.commit()


# 阅读偏好：滚动已读默认开（与旧版 localStorage 缺省值一致）。
_READING_SCROLL_KEY = "reading_scroll_read"

# 手动抓取桥：gateway 里的 scheduler 独占抓取与推送，面板进程碰不到它。
# 面板只写一条请求（带 requested_at），scheduler 每个轮询周期原子取走并执行，
# 结果写回 manual_fetch_status；两边都只读写 board_config，不新增表。
_MANUAL_FETCH_REQUEST_KEY = "manual_fetch_request"
_MANUAL_FETCH_STATUS_KEY = "manual_fetch_status"


def _default_reading_settings() -> dict:
    return {"scroll_read": True}


def _get_reading_settings(conn: sqlite3.Connection) -> dict:
    raw = _get_board_config(conn, _READING_SCROLL_KEY)
    if raw is None:
        return _default_reading_settings()
    return {"scroll_read": str(raw).strip().lower() not in ("0", "false", "off", "no")}


# 分组级展板选项：该分组是否出现在「全部分组」聚合视图里。
# 存在 board_config（键 group_in_all:<id>），缺省视为展示，不影响推送。
_GROUP_IN_ALL_PREFIX = "group_in_all:"


def _groups_not_in_all(conn: sqlite3.Connection) -> list:
    """返回被设为「不在全部分组展示」的分组 id（缺省展示）。"""
    try:
        rows = conn.execute(
            "SELECT key, value FROM board_config WHERE key LIKE ?",
            (_GROUP_IN_ALL_PREFIX + "%",),
        ).fetchall()
    except sqlite3.Error:
        return []
    hidden = []
    for key, value in rows:
        if str(value or "").strip() not in ("0", "false", "False"):
            continue
        try:
            hidden.append(int(str(key).split(":", 1)[1]))
        except (IndexError, ValueError):
            continue
    return hidden


# RSS 地址常带很长的查询参数（RSSHub 规则、站点筛选条件），500 字符会误伤正常订阅；
# 数据库 TEXT 列本身没有长度限制，这里只挡住异常大的输入。
_SUB_URL_MAX_CHARS = 8192
_SUB_NAME_MAX_CHARS = 200

# 与 airss/models.py 的 GLOBAL_CONFIGURABLE_FIELDS 保持一致。展板进程
# 无法 import 插件本体，只能在写库前用白名单校验列名。
_SUB_CONFIG_FIELDS = (
    "name",
    "url",
    "black_keyword",
    "cookies",
    "content_to_remove",
    "max_image_number",
    "interval",
    "ai_summary_enabled",
    "ai_filter_enabled",
    "ai_filter_prompt",
    "ai_filter_ref_count",
    "enable_proxy",
    "stop",
    "source_group_id",
    # 面板专有字段，不属于 GLOBAL_CONFIGURABLE_FIELDS：只控制是否在面板
    # 展示订阅及其文章，不影响 Gateway 推送。
    "visible_in_panel",
)

_SUB_SELECT = (
    "id, name, url, interval, source_group_id, cookies, black_keyword, "
    "content_to_remove, max_image_number, ai_summary_enabled, "
    "ai_filter_enabled, ai_filter_prompt, ai_filter_ref_count, "
    "enable_proxy, stop, visible_in_panel, error_count, last_fetch"
)

_BOOL_SUB_FIELDS = {
    "ai_summary_enabled",
    "ai_filter_enabled",
    "enable_proxy",
    "stop",
    "visible_in_panel",
}


def _subscription_dict(row: sqlite3.Row, unread: int = 0) -> dict:
    """把 subscriptions 行转成展板使用的完整配置（只读状态另外附带）。"""
    return {
        "id": row["id"],
        "name": row["name"] or "",
        "url": row["url"] or "",
        "group_id": row["source_group_id"],
        "source_group_id": row["source_group_id"],
        "interval": row["interval"] if row["interval"] is not None else 5,
        "cookies": row["cookies"] or "",
        "black_keyword": row["black_keyword"] or "",
        "content_to_remove": row["content_to_remove"] or "",
        "max_image_number": row["max_image_number"] or 0,
        "ai_summary_enabled": bool(row["ai_summary_enabled"]),
        "ai_filter_enabled": bool(row["ai_filter_enabled"]),
        "ai_filter_prompt": row["ai_filter_prompt"] or "",
        "ai_filter_ref_count": row["ai_filter_ref_count"] or 0,
        "enable_proxy": bool(row["enable_proxy"]),
        "stop": bool(row["stop"]),
        "visible_in_panel": bool(row["visible_in_panel"]),
        "error_count": row["error_count"] or 0,
        "last_fetch": row["last_fetch"],
        "unread": unread,
    }


def _clean_sub_value(key: str, value):
    """校验并归一化单个订阅配置值；非法值直接转成 400。"""
    def bad(message: str):
        raise HTTPException(status_code=400, detail=message)

    if key in _BOOL_SUB_FIELDS:
        if not isinstance(value, bool):
            bad(f"{key} must be a boolean")
        return 1 if value else 0
    if key in ("interval", "source_group_id", "max_image_number", "ai_filter_ref_count"):
        if isinstance(value, bool) or value is None:
            bad(f"{key} must be an integer")
        try:
            num = int(value)
        except (TypeError, ValueError):
            bad(f"{key} must be an integer")
        if key == "interval" and not (1 <= num <= 10080):
            bad("interval must be between 1 and 10080 minutes")
        if key == "source_group_id" and num <= 0:
            bad("source_group_id must be positive")
        if key == "max_image_number" and num < 0:
            bad("max_image_number must be >= 0")
        if key == "ai_filter_ref_count" and not (0 <= num <= 1000):
            bad("ai_filter_ref_count must be between 0 and 1000")
        return num
    if not isinstance(value, str):
        bad(f"{key} must be a string")
    if key in ("name", "url"):
        value = value.strip()
        if not value:
            bad(f"{key} must not be empty")
        limit = _SUB_URL_MAX_CHARS if key == "url" else _SUB_NAME_MAX_CHARS
        if len(value) > limit:
            bad(f"{key} is too long (max {limit} chars)")
        return value
    if len(value) > 10000:
        bad(f"{key} is too long (max 10000 chars)")
    if key == "ai_filter_prompt" and len(value) > 4000:
        bad("ai_filter_prompt is too long (max 4000 chars)")
    return value


def _require_group(conn: sqlite3.Connection, group_id: int) -> None:
    row = conn.execute("SELECT 1 FROM groups WHERE id = ?", (group_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=400, detail=f"group {group_id} not found")


def _get_subscription(conn: sqlite3.Connection, sub_id: int):
    return conn.execute(
        "SELECT " + _SUB_SELECT + " FROM subscriptions WHERE id = ?", (sub_id,)
    ).fetchone()


# 与 airss/digest.py 的 DEFAULT_SYSTEM_PROMPT 保持一致（展板进程无法直接
# import 插件本体，这里存一份只读副本，仅用于面板展示与「恢复默认」对照）。
DEFAULT_SUMMARY_PROMPT = (
    "你是一位资深资讯编辑，负责把零散文章整理成可以快速扫读的中文日报。\n"
    "本任务为纯归纳模式：严禁尝试调用任何外部工具或网络搜索，禁止提及工具调用，"
    "必须且只能基于下方提供的 RSS 文章内容进行归纳。\n"
    "输出会被直接排版成一张卡片，请严格按以下格式输出 Markdown：\n"
    "1. 第一行用 `# ` 写一个 24 字以内的总标题，概括当天最值得关注的主线；\n"
    "2. 用 3-6 个 `## ` 小节归类内容，小节标题控制在 12 字以内；\n"
    "3. 每个小节写 2-5 条 `- ` 要点，先陈述事实再点出影响或看点，单条不超过 70 字；\n"
    "4. 用 **粗体** 标出关键主体、数字或结论，不要整句加粗；\n"
    "5. 信息足够时，用 `## 观察` 收尾，写 1-2 句编辑判断；\n"
    "6. 只依据提供的文章内容归纳，不编造、不复述原文链接，不使用代码块、表格、图片与多级嵌套；\n"
    "7. 严格禁止开场白与规划语：不要输出「好的」「接下来我将」「先核对」等任何问候或思考过程，"
    "从第一行 `# ` 标题直接开始。"
)


def _connect() -> Optional[sqlite3.Connection]:
    """返回连接；数据库文件不存在时返回 None（调用方据此报 available:false）。"""
    path = _db_path()
    if not path.is_file():
        return None
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    _ensure_board_table(conn)
    return conn


# 插件加载时若库已存在，先把 board_state 建好（失败不影响后续请求里的懒建）。
try:
    _boot_conn = _connect()
    if _boot_conn is not None:
        _boot_conn.close()
except Exception:
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_image_url(value) -> str:
    """老库里可能存着 HTML 实体（&amp; → &），读取时统一还原。

    相对地址无法判断基准，直接丢弃；视频文件由 media 模块过滤。
    """
    return media.image_or_player_url(_html_unescape(str(value or ""))) or ""


def _content_cover(raw) -> Optional[str]:
    """文章正文里的第一张图；视频条目退回 <video poster>。"""
    images = media.content_images(str(raw or ""), limit=1)
    return images[0] if images else None


def _parse_image_urls(raw) -> list:
    """image_urls 的实际存储格式以 airss/database.py 为准：'|||'.join(...)。

    同时兼容 JSON 数组字符串与单个裸 URL；读取时统一还原 HTML 实体，
    这样老库里带 `&amp;` 的记录也能正常显示。
    """
    if not raw:
        return []
    text = str(raw).strip()
    if not text:
        return []
    values = []
    if text.startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                values = [str(u) for u in data if u]
        except Exception:
            pass
    if not values:
        values = text.split("|||")
    urls = []
    for value in values:
        url = _clean_image_url(value)
        if url and url not in urls:
            urls.append(url)
    return urls


# ---------------------------------------------------------------------------
# 正文 HTML 清洗（只用标准库）：去掉危险标签及其内容、on* 属性、javascript: 链接
# ---------------------------------------------------------------------------

_DROP_WITH_CONTENT = {"script", "iframe", "style", "object", "form"}
_DROP_TAG_ONLY = {"embed", "link", "meta", "base"}
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}
_URL_ATTRS = {"href", "src", "xlink:href", "action", "formaction"}


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list = []
        self._skip = 0  # 位于被删标签（含内容）内部的深度

    def _clean_attrs(self, attrs) -> list:
        cleaned = []
        for name, value in attrs:
            lname = (name or "").lower()
            if lname.startswith("on"):
                continue
            if value is not None and lname in _URL_ATTRS:
                v = value.strip().lower()
                if v.startswith("javascript:") or v.startswith("vbscript:"):
                    continue
            cleaned.append((lname, value))
        return cleaned

    @staticmethod
    def _render_attrs(attrs) -> str:
        parts = []
        for name, value in attrs:
            if value is None:
                parts.append(" " + name)
            else:
                parts.append(' %s="%s"' % (name, _html_escape(value, quote=True)))
        return "".join(parts)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self._skip:
            if tag in _DROP_WITH_CONTENT:
                self._skip += 1
            return
        if tag in _DROP_WITH_CONTENT:
            self._skip = 1
            return
        if tag in _DROP_TAG_ONLY:
            return
        self._out.append("<" + tag + self._render_attrs(self._clean_attrs(attrs)) + ">")

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if self._skip or tag in _DROP_WITH_CONTENT or tag in _DROP_TAG_ONLY:
            return
        self._out.append("<" + tag + self._render_attrs(self._clean_attrs(attrs)) + ">")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self._skip:
            if tag in _DROP_WITH_CONTENT:
                self._skip -= 1
            return
        if tag in _DROP_WITH_CONTENT or tag in _DROP_TAG_ONLY or tag in _VOID_TAGS:
            return
        self._out.append("</" + tag + ">")

    def handle_data(self, data):
        if self._skip:
            return
        self._out.append(_html_escape(data, quote=False))

    def result(self) -> str:
        return "".join(self._out)


def sanitize_html(raw) -> str:
    if not raw:
        return ""
    parser = _Sanitizer()
    try:
        parser.feed(str(raw))
        parser.close()
    except Exception:
        return _html_escape(str(raw), quote=False)
    return parser.result()


# ---------------------------------------------------------------------------
# 查询辅助
# ---------------------------------------------------------------------------

_ITEM_COLUMNS = """
    a.id, a.subscription_id, a.title, a.link, a.author, a.published_at,
    a.fetched_at, a.is_sent, a.ai_filter_result,
    a.duplicate_of,
    s.name AS subscription_name, s.source_group_id AS group_id,
    bs.read_at AS board_read_at, bs.feedback AS board_feedback,
    bs.starred AS board_starred,
    ac.image_url AS cover_image, ac.status AS cover_status,
    ac.embed_url AS cover_embed,
    EXISTS(SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id) AS delivered
"""

# ---------------------------------------------------------------------------
# 链接元数据兜底：RSS 只给标题/链接时，从目标页的 <meta> 取封面与嵌入播放器。
# 常见视频站直接拼官方嵌入地址；其他站点退回 og:image / og:video /
# twitter:player。抓取前校验公网 http(s)，并限制大小、超时与重定向，
# 避免被订阅源里的链接拿去做 SSRF。
# ---------------------------------------------------------------------------

_COVER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
_META_MAX_BYTES = 200_000
_META_TIMEOUT = 8
def _video_media(link: str):
    """已知视频站的 (播放器地址, 缩略图)；不是视频页时返回 (None, None)。"""
    return media.provider_video(media.http_parts(link))


def _http_url(value: str) -> bool:
    return media.http_parts(value or "") is not None


def _host_is_public(host: str) -> bool:
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


def _is_safe_page_url(url: str) -> bool:
    parts = media.http_parts(url or "")
    return bool(parts) and _host_is_public(parts.hostname)


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_safe_page_url(newurl):
            raise HTTPError(newurl, code, "redirect blocked", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_SAFE_OPENER = build_opener(_SafeRedirectHandler)


def _fetch_page_head(url: str) -> bytes:
    """只读到 </head> 或上限为止，避免把整页大文件拉回来。"""
    if not _is_safe_page_url(url):
        return b""
    req = Request(
        url,
        headers={
            "User-Agent": _COVER_UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with _SAFE_OPENER.open(req, timeout=_META_TIMEOUT) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if ctype and "html" not in ctype and "xml" not in ctype:
                return b""
            buf = bytearray()
            while len(buf) < _META_MAX_BYTES:
                chunk = resp.read(32768)
                if not chunk:
                    break
                buf.extend(chunk)
                if b"</head>" in bytes(buf).lower():
                    break
        return bytes(buf)
    except Exception:
        return b""


def _fetch_page_meta(link: str):
    """返回 (封面图 URL, 嵌入播放器 URL)；取不到返回 (None, None)。"""
    document = _fetch_page_head(link)
    if not document:
        return None, None
    return media.page_media(document.decode("utf-8", "ignore"), link)


def _set_article_cover(conn, article_id: int, image_url, status: str, embed_url=None) -> None:
    conn.execute(
        "INSERT INTO article_covers (article_id, image_url, status, embed_url, fetched_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(article_id) DO UPDATE SET "
        "image_url = excluded.image_url, status = excluded.status, "
        "embed_url = excluded.embed_url, fetched_at = excluded.fetched_at",
        (article_id, image_url, status, embed_url, _now_iso()),
    )


_ITEM_FROM = """
FROM articles a
JOIN subscriptions s ON s.id = a.subscription_id
LEFT JOIN board_state bs ON bs.article_id = a.id
LEFT JOIN article_covers ac ON ac.article_id = a.id
"""


def _row_to_item(row: sqlite3.Row, image_urls: list) -> dict:
    keys = row.keys()
    link = row["link"] or ""
    # 已知视频站由链接直接得到播放器；有的站（如 YouTube）连缩略图也能直接拼。
    known_embed, known_thumb = _video_media(link)
    image = image_urls[0] if image_urls else None
    if not image and "cover_image" in keys and row["cover_image"]:
        image = row["cover_image"]
    if not image:
        image = known_thumb
    cover_status = row["cover_status"] if "cover_status" in keys else None
    cached_embed = row["cover_embed"] if "cover_embed" in keys else None
    return {
        "id": row["id"],
        "title": row["title"] or "",
        "subscription_id": row["subscription_id"],
        "subscription_name": row["subscription_name"],
        "group_id": row["group_id"],
        "author": row["author"] or "",
        "published_at": row["published_at"],
        "fetched_at": row["fetched_at"],
        "link": link,
        "image": image,
        # 常见视频站直接给官方嵌入地址；其他站点等封面接口解析后补
        "video_embed": known_embed or (cached_embed or None),
        # 没有图且还没解析过：前端按需请求 /cover（任意 http(s) 链接）
        "cover_pending": bool(not image and cover_status is None and _http_url(link)),
        "has_content": bool(row["has_content"]) if "has_content" in keys else False,
        "is_sent": bool(row["is_sent"]),
        "delivered": bool(row["delivered"]) if "delivered" in keys else False,
        "ai_filter_result": row["ai_filter_result"],
        "duplicate_of": row["duplicate_of"] if "duplicate_of" in keys else None,
        # 推送成功过（article_sent 有任一接收端记录）也算已读；
        # 展板自己的 read_at 只是站内阅读状态，两者取并集。
        "read": (row["board_read_at"] is not None)
        or (bool(row["delivered"]) if "delivered" in keys else False),
        "feedback": row["board_feedback"] if row["board_feedback"] is not None else 0,
        "starred": bool(row["board_starred"]) if "board_starred" in keys and row["board_starred"] is not None else False,
    }


def _filter_clauses(
    view, group_id, subscription_id, q, include_hidden: bool = False, exclude_groups=()
):
    clauses, params = [], []
    # 跨订阅重复的文章只在详情里可见，所有列表（含已过滤）都不显示。
    clauses.append("a.duplicate_of IS NULL")
    if view == "unread":
        clauses.append("bs.read_at IS NULL")
        # 被 AI 判定重复（过滤）的文章不算未读。
        clauses.append("(a.ai_filter_result IS NULL OR a.ai_filter_result = 0)")
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id)"
        )
    elif view == "starred":
        clauses.append("bs.starred = 1")
    elif view == "filtered":
        # ai_filter_result = 1 表示被 AI 判定为重复（被过滤），见 set_article_ai_filter_results。
        clauses.append("a.ai_filter_result = 1")
    # view == "all" 不加状态条件
    # 面板视图默认隐藏 visible_in_panel=0 的订阅；订阅管理/调试可传 include_hidden。
    if not include_hidden:
        clauses.append("s.visible_in_panel = 1")
    if subscription_id is not None:
        clauses.append("a.subscription_id = ?")
        params.append(subscription_id)
    if group_id is not None:
        clauses.append("s.source_group_id = ?")
        params.append(group_id)
    elif subscription_id is None and exclude_groups:
        # 分组级「不在全部分组展示」只作用于聚合视图；明确选中分组或订阅时照常显示。
        placeholders = ",".join("?" for _ in exclude_groups)
        clauses.append("s.source_group_id NOT IN (" + placeholders + ")")
        params.extend(int(g) for g in exclude_groups)
    if q:
        clauses.append("(a.title LIKE ? OR a.author LIKE ?)")
        like = "%" + q + "%"
        params.extend([like, like])
    return clauses, params


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------

@router.get("/board/meta")
def board_meta():
    conn = _connect()
    if conn is None:
        return {
            "available": False,
            "error": "airss 数据库不存在",
            "counts": {"total": 0, "unread": 0, "starred": 0, "filtered": 0},
            "groups": [],
            "subscriptions": [],
            "reading": _default_reading_settings(),
        }
    try:
        # 聚合视图（全部分组）不统计被设为「不在全部分组展示」的分组；
        # 分组 chip 自己的未读数仍然完整统计。
        excluded = _groups_not_in_all(conn)
        excl_sql, excl_params = "", []
        if excluded:
            excl_sql = " AND s.source_group_id NOT IN (" + ",".join(
                "?" for _ in excluded
            ) + ")"
            excl_params = list(excluded)
        total = conn.execute(
            "SELECT COUNT(*) FROM articles a "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "WHERE s.visible_in_panel = 1 AND a.duplicate_of IS NULL" + excl_sql,
            excl_params,
        ).fetchone()[0]
        unread = conn.execute(
            "SELECT COUNT(*) FROM articles a "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "LEFT JOIN board_state bs ON bs.article_id = a.id "
            "WHERE s.visible_in_panel = 1 AND bs.read_at IS NULL "
            "AND a.duplicate_of IS NULL "
            "AND (a.ai_filter_result IS NULL OR a.ai_filter_result = 0) "
            "AND NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id)"
            + excl_sql,
            excl_params,
        ).fetchone()[0]
        starred = conn.execute(
            "SELECT COUNT(*) FROM board_state bs "
            "JOIN articles a ON a.id = bs.article_id "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "WHERE bs.starred = 1 AND s.visible_in_panel = 1 "
            "AND a.duplicate_of IS NULL" + excl_sql,
            excl_params,
        ).fetchone()[0]
        filtered = conn.execute(
            "SELECT COUNT(*) FROM articles a "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "WHERE a.ai_filter_result = 1 AND s.visible_in_panel = 1 "
            "AND a.duplicate_of IS NULL" + excl_sql,
            excl_params,
        ).fetchone()[0]
        unread_by_sub = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT a.subscription_id, COUNT(*) FROM articles a "
                "JOIN subscriptions s ON s.id = a.subscription_id "
                "LEFT JOIN board_state bs ON bs.article_id = a.id "
                "WHERE s.visible_in_panel = 1 AND bs.read_at IS NULL "
                "AND a.duplicate_of IS NULL "
                "AND (a.ai_filter_result IS NULL OR a.ai_filter_result = 0) "
                "AND NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id) "
                "GROUP BY a.subscription_id"
            )
        }
        unread_by_group = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT s.source_group_id, COUNT(*) FROM articles a "
                "JOIN subscriptions s ON s.id = a.subscription_id "
                "LEFT JOIN board_state bs ON bs.article_id = a.id "
                "WHERE s.visible_in_panel = 1 AND bs.read_at IS NULL "
                "AND a.duplicate_of IS NULL "
                "AND (a.ai_filter_result IS NULL OR a.ai_filter_result = 0) "
                "AND NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id) "
                "GROUP BY s.source_group_id"
            )
        }
        groups = []
        for r in conn.execute(
            "SELECT id, name, schedules, persona_prompt FROM groups ORDER BY id"
        ):
            groups.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "schedules": _schedules_of(r["schedules"]),
                    "has_persona_prompt": bool((r["persona_prompt"] or "").strip()),
                    "unread": unread_by_group.get(r["id"], 0),
                    "in_all": r["id"] not in excluded,
                }
            )
        subscriptions = [
            _subscription_dict(r, unread_by_sub.get(r["id"], 0))
            for r in conn.execute(
                "SELECT " + _SUB_SELECT + " FROM subscriptions ORDER BY id"
            )
        ]
        return {
            "available": True,
            "counts": {
                "total": total,
                "unread": unread,
                "starred": starred,
                "filtered": filtered,
            },
            "groups": groups,
            "subscriptions": subscriptions,
            "reading": _get_reading_settings(conn),
        }
    except sqlite3.Error as exc:
        return {
            "available": False,
            "error": str(exc),
            "counts": {"total": 0, "unread": 0, "starred": 0, "filtered": 0},
            "groups": [],
            "subscriptions": [],
            "reading": _default_reading_settings(),
        }
    finally:
        conn.close()


@router.post("/board/fetch-now")
def board_fetch_now():
    """请求 gateway 里的 scheduler 立即抓取全部订阅源。

    抓取与推送只能在 gateway 进程执行（面板进程没有 scheduler），这里只落
    一条请求；已有未处理的请求时不重复排队，返回同一条 requested_at。
    """
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False, "error": "airss 数据库不存在"}
    try:
        existing = _get_board_config(conn, _MANUAL_FETCH_REQUEST_KEY)
        if existing:
            try:
                requested_at = str((json.loads(existing) or {}).get("requested_at") or "")
            except Exception:
                requested_at = ""
            return {"ok": True, "pending": True, "requested_at": requested_at}
        requested_at = _now_iso()
        _set_board_config(
            conn,
            _MANUAL_FETCH_REQUEST_KEY,
            json.dumps({"requested_at": requested_at}, ensure_ascii=False),
        )
        _set_board_config(
            conn,
            _MANUAL_FETCH_STATUS_KEY,
            json.dumps({"state": "pending", "requested_at": requested_at}, ensure_ascii=False),
        )
        return {"ok": True, "pending": True, "requested_at": requested_at}
    finally:
        conn.close()


@router.get("/board/fetch-status")
def board_fetch_status():
    conn = _connect()
    if conn is None:
        return {"available": False, "state": "idle", "pending": False}
    try:
        pending = _get_board_config(conn, _MANUAL_FETCH_REQUEST_KEY) is not None
        raw = _get_board_config(conn, _MANUAL_FETCH_STATUS_KEY)
        data = {}
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:
                data = {}
        data["available"] = True
        data["pending"] = pending
        if pending:
            data["state"] = "pending"
            try:
                req = json.loads(_get_board_config(conn, _MANUAL_FETCH_REQUEST_KEY) or "{}")
                data["requested_at"] = str(req.get("requested_at") or "")
            except Exception:
                pass
        return data
    finally:
        conn.close()


@router.get("/board/items")
def board_items(
    view: str = "unread",
    group_id: Optional[int] = None,
    subscription_id: Optional[int] = None,
    q: str = "",
    sort: str = "newest",
    limit: int = 50,
    offset: int = 0,
    cursor_fetched_at: str = "",
    cursor_id: Optional[int] = None,
    include_hidden: bool = False,
):
    conn = _connect()
    if conn is None:
        return {"available": False, "items": [], "total": 0}
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    sort = sort if sort in ("newest", "oldest") else "newest"
    order = "ASC" if sort == "oldest" else "DESC"
    clauses, params = _filter_clauses(
        view,
        group_id,
        subscription_id,
        q,
        include_hidden=include_hidden,
        exclude_groups=_groups_not_in_all(conn),
    )
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    try:
        total = conn.execute(
            "SELECT COUNT(*) " + _ITEM_FROM + where, params
        ).fetchone()[0]
        # 边读边标已读会让 OFFSET 分页跳动（未读集合在缩小），所以翻页优先用
        # (fetched_at, id) 游标；拿不到游标（fetched_at 为空）才退回 offset。
        row_clauses = list(clauses)
        row_params = list(params)
        cursor_fetched_at = (cursor_fetched_at or "").strip()
        use_cursor = bool(cursor_fetched_at) and cursor_id is not None
        if use_cursor:
            try:
                cursor_value = int(cursor_id)
            except (TypeError, ValueError):
                use_cursor = False
        if use_cursor:
            cmp = ">" if sort == "oldest" else "<"
            row_clauses.append(
                "(a.fetched_at " + cmp + " ? OR (a.fetched_at = ? AND a.id " + cmp + " ?))"
            )
            row_params.extend([cursor_fetched_at, cursor_fetched_at, cursor_value])
            offset = 0
        row_where = (" WHERE " + " AND ".join(row_clauses)) if row_clauses else ""
        rows = conn.execute(
            "SELECT " + _ITEM_COLUMNS + ", a.image_urls, "
            "(a.content IS NOT NULL AND TRIM(a.content) != '') AS has_content "
            + _ITEM_FROM + row_where
            + " ORDER BY a.fetched_at " + order + ", a.id " + order
            + " LIMIT ? OFFSET ?",
            row_params + [limit, offset],
        ).fetchall()
        items = [
            _row_to_item(r, _parse_image_urls(r["image_urls"]))
            for r in rows
        ]
        return {
            "available": True,
            "items": items,
            "total": total,
            "sort": sort,
            "cursor_used": use_cursor,
        }
    except sqlite3.Error:
        return {"available": False, "items": [], "total": 0}
    finally:
        conn.close()


def _article_brief(conn: sqlite3.Connection, article_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT a.id, a.title, a.link, a.published_at, s.name AS subscription_name "
        "FROM articles a JOIN subscriptions s ON s.id = a.subscription_id "
        "WHERE a.id = ?",
        (article_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"] or "",
        "link": row["link"] or "",
        "published_at": row["published_at"],
        "subscription_name": row["subscription_name"] or "",
    }


def _article_duplicates(conn: sqlite3.Connection, article_id: int) -> list:
    """返回被标记为这篇文章重复的其他来源。"""
    rows = conn.execute(
        "SELECT a.id, a.title, a.link, a.published_at, a.subscription_id, "
        "s.name AS subscription_name "
        "FROM articles a JOIN subscriptions s ON s.id = a.subscription_id "
        "WHERE a.duplicate_of = ? ORDER BY a.id",
        (article_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "title": row["title"] or "",
            "link": row["link"] or "",
            "published_at": row["published_at"],
            "subscription_id": row["subscription_id"],
            "subscription_name": row["subscription_name"] or "",
        }
        for row in rows
    ]


@router.get("/board/items/{item_id}")
def board_item_detail(item_id: int):
    conn = _connect()
    if conn is None:
        return {"available": False}
    try:
        row = conn.execute(
            "SELECT " + _ITEM_COLUMNS + ", a.image_urls, a.content, 1 AS has_content "
            + _ITEM_FROM + " WHERE a.id = ?",
            (item_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="article not found")
        image_urls = _parse_image_urls(row["image_urls"])
        item = _row_to_item(row, image_urls)
        item["has_content"] = bool(row["content"] and str(row["content"]).strip())
        item["content"] = sanitize_html(row["content"])
        item["image_urls"] = image_urls
        # 重复文章来源只在这里露出来，列表本身不显示重复。
        item["duplicates"] = _article_duplicates(conn, item_id)
        if item.get("duplicate_of"):
            item["duplicate_of_article"] = _article_brief(conn, int(item["duplicate_of"]))
        item["available"] = True
        return item
    finally:
        conn.close()


@router.post("/board/items/{item_id}/cover")
def board_item_cover(item_id: int):
    """解析条目的封面与嵌入播放器并缓存。

    常见视频站直接由链接格式得到官方播放器；无图条目再读目标页的
    og:image / og:video / twitter:player。结果只抓一次页面并缓存，
    失败写 failed，之后不再重试。
    """
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False, "image_url": "", "video_embed": None}
    try:
        row = conn.execute(
            "SELECT a.link, a.image_urls, a.content, ac.image_url, ac.status, ac.embed_url "
            "FROM articles a "
            "LEFT JOIN article_covers ac ON ac.article_id = a.id WHERE a.id = ?",
            (item_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="article not found")
        link = row["link"] or ""
        known_embed, known_thumb = _video_media(link)
        embed = known_embed or (row["embed_url"] or "")
        if (row["status"] or "") in ("ok", "failed"):
            # 已解析过（含失败）：只补已知站点的播放器，不再抓页面。
            return {
                "ok": True,
                "image_url": row["image_url"] or "",
                "video_embed": embed or None,
                "cached": True,
            }
        # 优先用 RSS/正文里已有的图（如 Twitter 视频的 poster）；有图时
        # 不再抓目标页（前端也只在无图时才请求 /cover）。
        existing = _parse_image_urls(row["image_urls"])
        image = existing[0] if existing else _content_cover(row["content"])
        if not image and _http_url(link):
            page_image, page_embed = _fetch_page_meta(link)
            image = image or page_image
            embed = embed or (page_embed or "")
        image = image or known_thumb
        _set_article_cover(
            conn,
            item_id,
            image,
            "ok" if (image or embed) else "failed",
            embed or None,
        )
        conn.commit()
        return {
            "ok": True,
            "image_url": image or "",
            "video_embed": embed or None,
            "cached": False,
        }
    finally:
        conn.close()


@router.post("/board/items/{item_id}/read")
def board_mark_read(item_id: int):
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        conn.execute(
            """
            INSERT INTO board_state (article_id, read_at, feedback) VALUES (?, ?, 0)
            ON CONFLICT(article_id) DO UPDATE
            SET read_at = COALESCE(board_state.read_at, excluded.read_at)
            """,
            (item_id, _now_iso()),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.post("/board/items/{item_id}/feedback")
def board_set_feedback(item_id: int, payload: dict = Body(...)):
    value = payload.get("value") if isinstance(payload, dict) else None
    if value not in (-1, 0, 1):
        raise HTTPException(status_code=400, detail="value must be -1, 0 or 1")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        conn.execute(
            """
            INSERT INTO board_state (article_id, read_at, feedback) VALUES (?, NULL, ?)
            ON CONFLICT(article_id) DO UPDATE SET feedback = excluded.feedback
            """,
            (item_id, value),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.post("/board/read-all")
def board_read_all(payload: Optional[dict] = Body(default=None)):
    """把当前筛选（视图/分组/订阅/搜索）里的文章标已读，含未加载的条目。

    只写 board_state.read_at，不出现在展板的隐藏订阅不在范围内。
    """
    payload = payload or {}
    subscription_id = payload.get("subscription_id")
    group_id = payload.get("group_id")
    view = payload.get("view") or "all"
    q = payload.get("q") or ""
    if view not in ("unread", "all", "starred", "filtered"):
        raise HTTPException(
            status_code=400, detail="view must be unread, all, starred or filtered"
        )
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False, "marked": 0, "remaining_unread": 0}
    try:
        excluded = _groups_not_in_all(conn)
        clauses, params = _filter_clauses(
            view,
            group_id,
            subscription_id,
            q,
            exclude_groups=excluded,
        )
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        id_query = "SELECT a.id " + _ITEM_FROM + where
        now = _now_iso()
        # 尚无 board_state 行的：插入
        cur = conn.execute(
            "INSERT INTO board_state (article_id, read_at, feedback) "
            "SELECT id, ?, 0 FROM (" + id_query + ") "
            "WHERE id NOT IN (SELECT article_id FROM board_state)",
            [now] + params,
        )
        marked = cur.rowcount or 0
        # 已有行但未读的（如只给过反馈）：补 read_at
        cur = conn.execute(
            "UPDATE board_state SET read_at = ? "
            "WHERE read_at IS NULL AND article_id IN (" + id_query + ")",
            [now] + params,
        )
        marked += cur.rowcount or 0
        conn.commit()
        remaining = conn.execute(
            "SELECT COUNT(*) FROM articles a "
            "JOIN subscriptions s ON s.id = a.subscription_id "
            "LEFT JOIN board_state bs ON bs.article_id = a.id "
            "WHERE s.visible_in_panel = 1 AND bs.read_at IS NULL "
            "AND a.duplicate_of IS NULL "
            "AND (a.ai_filter_result IS NULL OR a.ai_filter_result = 0) "
            "AND NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id)"
            + (
                " AND s.source_group_id NOT IN ("
                + ",".join("?" for _ in excluded)
                + ")"
                if excluded
                else ""
            ),
            excluded,
        ).fetchone()[0]
        return {"ok": True, "marked": marked, "remaining_unread": remaining}
    finally:
        conn.close()


@router.post("/board/items/{item_id}/star")
def board_set_star(item_id: int, payload: dict = Body(...)):
    value = payload.get("value") if isinstance(payload, dict) else None
    if value not in (0, 1, True, False):
        raise HTTPException(status_code=400, detail="value must be 0 or 1")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        conn.execute(
            """
            INSERT INTO board_state (article_id, read_at, feedback, starred)
            VALUES (?, NULL, 0, ?)
            ON CONFLICT(article_id) DO UPDATE SET starred = excluded.starred
            """,
            (item_id, 1 if value else 0),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.post("/board/read-many")
def board_read_many(payload: dict = Body(...)):
    """批量标已读（兼容旧接口），写入逻辑与 /articles/batch-mark-read 共用。"""
    ids = payload.get("ids") if isinstance(payload, dict) else None
    if not isinstance(ids, list):
        raise HTTPException(status_code=400, detail="ids must be a list")
    result = batch_mark_read({"article_ids": ids, "read": True})
    return {"ok": result["ok"], "available": True, "marked": result["count"]}


# ---------------------------------------------------------------------------
# 订阅配置（用户授权展板可写的配置字段：总结开关 / 暂停开关）
# ---------------------------------------------------------------------------

@router.post("/board/subscriptions/{sub_id}/summary")
def board_set_subscription_summary(sub_id: int, payload: dict = Body(...)):
    enabled = payload.get("enabled") if isinstance(payload, dict) else None
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="enabled must be a boolean")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        cur = conn.execute(
            "UPDATE subscriptions SET ai_summary_enabled = ? WHERE id = ?",
            (1 if enabled else 0, sub_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="subscription not found")
        return {"ok": True, "ai_summary_enabled": enabled}
    finally:
        conn.close()


@router.post("/board/subscriptions/{sub_id}/stop")
def board_set_subscription_stop(sub_id: int, payload: dict = Body(...)):
    stopped = payload.get("stopped") if isinstance(payload, dict) else None
    if not isinstance(stopped, bool):
        raise HTTPException(status_code=400, detail="stopped must be a boolean")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        cur = conn.execute(
            "UPDATE subscriptions SET stop = ? WHERE id = ?",
            (1 if stopped else 0, sub_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="subscription not found")
        return {"ok": True, "stop": stopped}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 订阅完整配置：与 airss 的 GLOBAL_CONFIGURABLE_FIELDS 对齐
# 展板可读写 name / url / interval / source_group_id / cookies /
# black_keyword / content_to_remove / max_image_number / ai_summary_enabled /
# enable_proxy / stop；error_count / last_fetch 只读展示。
# ---------------------------------------------------------------------------

@router.get("/board/subscriptions")
def board_subscriptions():
    conn = _connect()
    if conn is None:
        return {"available": False, "subscriptions": []}
    try:
        subs = [
            _subscription_dict(r)
            for r in conn.execute("SELECT " + _SUB_SELECT + " FROM subscriptions ORDER BY id")
        ]
        return {"available": True, "subscriptions": subs}
    except sqlite3.Error as exc:
        return {"available": False, "error": str(exc), "subscriptions": []}
    finally:
        conn.close()


@router.get("/board/subscriptions/{sub_id}")
def board_subscription_detail(sub_id: int):
    conn = _connect()
    if conn is None:
        return {"available": False}
    try:
        row = _get_subscription(conn, sub_id)
        if row is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        group = conn.execute(
            "SELECT name FROM groups WHERE id = ?", (row["source_group_id"],)
        ).fetchone()
        item = _subscription_dict(row)
        item["group_name"] = group["name"] if group else ""
        item["available"] = True
        return item
    finally:
        conn.close()


@router.post("/board/subscriptions")
def board_create_subscription(payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    url = _clean_sub_value("url", payload.get("url"))
    name = _clean_sub_value("name", payload.get("name") or url[:200])
    interval = _clean_sub_value("interval", payload.get("interval", 5))
    group_id = _clean_sub_value("source_group_id", payload.get("source_group_id", 1))
    values = {
        "name": name,
        "url": url,
        "interval": interval,
        "source_group_id": group_id,
        "cookies": _clean_sub_value("cookies", payload.get("cookies", "")),
        "black_keyword": _clean_sub_value(
            "black_keyword", payload.get("black_keyword", "")
        ),
        "content_to_remove": _clean_sub_value(
            "content_to_remove", payload.get("content_to_remove", "")
        ),
        "max_image_number": _clean_sub_value(
            "max_image_number", payload.get("max_image_number", 0)
        ),
        "ai_summary_enabled": _clean_sub_value(
            "ai_summary_enabled", payload.get("ai_summary_enabled", False)
        ),
        "ai_filter_enabled": _clean_sub_value(
            "ai_filter_enabled", payload.get("ai_filter_enabled", False)
        ),
        "ai_filter_prompt": _clean_sub_value(
            "ai_filter_prompt", payload.get("ai_filter_prompt", "") or ""
        ),
        "ai_filter_ref_count": _clean_sub_value(
            "ai_filter_ref_count", payload.get("ai_filter_ref_count", 0)
        ),
        "enable_proxy": _clean_sub_value(
            "enable_proxy", payload.get("enable_proxy", False)
        ),
        "stop": _clean_sub_value("stop", payload.get("stop", False)),
        "visible_in_panel": _clean_sub_value(
            "visible_in_panel", payload.get("visible_in_panel", True)
        ),
    }
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        _require_group(conn, values["source_group_id"])
        existing = conn.execute(
            "SELECT id FROM subscriptions WHERE url = ?", (values["url"],)
        ).fetchone()
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail=f"subscription with this URL already exists (id={existing['id']})",
            )
        columns = list(values.keys())
        cur = conn.execute(
            "INSERT INTO subscriptions (" + ", ".join(columns) + ") VALUES ("
            + ", ".join("?" for _ in columns) + ")",
            [values[c] for c in columns],
        )
        conn.commit()
        row = _get_subscription(conn, cur.lastrowid)
        return {"ok": True, "subscription": _subscription_dict(row)}
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    finally:
        conn.close()


@router.patch("/board/subscriptions/{sub_id}")
def board_update_subscription(sub_id: int, payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    sets, values = [], []
    for key in _SUB_CONFIG_FIELDS:
        if key not in payload:
            continue
        value = _clean_sub_value(key, payload[key])
        sets.append(key + " = ?")
        values.append(value)
    if not sets:
        raise HTTPException(status_code=400, detail="no configurable fields provided")

    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        if _get_subscription(conn, sub_id) is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        if "source_group_id" in payload:
            _require_group(conn, int(payload["source_group_id"]))
        if "url" in payload:
            other = conn.execute(
                "SELECT id FROM subscriptions WHERE url = ? AND id != ?",
                (_clean_sub_value("url", payload["url"]), sub_id),
            ).fetchone()
            if other is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"subscription with this URL already exists (id={other['id']})",
                )
        values.append(sub_id)
        conn.execute(
            "UPDATE subscriptions SET " + ", ".join(sets) + " WHERE id = ?", values
        )
        conn.commit()
        row = _get_subscription(conn, sub_id)
        return {"ok": True, "subscription": _subscription_dict(row)}
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    finally:
        conn.close()


@router.delete("/board/subscriptions/{sub_id}")
def board_delete_subscription(sub_id: int):
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        row = _get_subscription(conn, sub_id)
        if row is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        article_count = conn.execute(
            "SELECT COUNT(*) FROM articles WHERE subscription_id = ?", (sub_id,)
        ).fetchone()[0]
        subscriber_count = conn.execute(
            "SELECT COUNT(*) FROM subscribers WHERE subscription_id = ?", (sub_id,)
        ).fetchone()[0]
        conn.execute(
            "DELETE FROM board_state WHERE article_id IN "
            "(SELECT id FROM articles WHERE subscription_id = ?)",
            (sub_id,),
        )
        conn.execute(
            "DELETE FROM article_sent WHERE article_id IN "
            "(SELECT id FROM articles WHERE subscription_id = ?)",
            (sub_id,),
        )
        conn.execute(
            "DELETE FROM article_notes WHERE article_id IN "
            "(SELECT id FROM articles WHERE subscription_id = ?)",
            (sub_id,),
        )
        conn.execute(
            "DELETE FROM article_translations WHERE article_id IN "
            "(SELECT id FROM articles WHERE subscription_id = ?)",
            (sub_id,),
        )
        conn.execute(
            "DELETE FROM article_covers WHERE article_id IN "
            "(SELECT id FROM articles WHERE subscription_id = ?)",
            (sub_id,),
        )
        conn.execute("DELETE FROM translate_config WHERE subscription_id = ?", (sub_id,))
        conn.execute("DELETE FROM subscribers WHERE subscription_id = ?", (sub_id,))
        conn.execute("DELETE FROM articles WHERE subscription_id = ?", (sub_id,))
        conn.execute(
            "UPDATE articles SET duplicate_of = NULL "
            "WHERE duplicate_of IS NOT NULL "
            "AND duplicate_of NOT IN (SELECT id FROM articles)"
        )
        conn.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
        conn.commit()
        return {
            "ok": True,
            "deleted_articles": article_count,
            "deleted_subscribers": subscriber_count,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 分组配置：名称 / 排期 / 提示词与 airss 的 rss_group 工具保持一致
# ---------------------------------------------------------------------------

def _clean_schedules(value) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HTTPException(status_code=400, detail="schedules must be a list")
    cleaned = []
    for item in value:
        if not isinstance(item, str):
            raise HTTPException(status_code=400, detail="schedules must be strings")
        item = item.strip()
        if item:
            cleaned.append(item)
    if len(cleaned) > 10:
        raise HTTPException(status_code=400, detail="at most 10 schedules per group")
    return cleaned


def _schedules_of(raw) -> list:
    """groups.schedules 存的是 JSON 数组；坏数据按空排期处理。"""
    try:
        data = json.loads(raw or "[]")
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _group_update_sets(payload: dict):
    """校验并构造 groups 的 SET 片段（名称 / 排期 / 提示词）。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    sets, values = [], []
    if "name" in payload:
        name = payload["name"]
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=400, detail="name must not be empty")
        name = name.strip()
        if len(name) > 100:
            raise HTTPException(status_code=400, detail="name too long (max 100 chars)")
        sets.append("name = ?")
        values.append(name)
    if "schedules" in payload:
        sets.append("schedules = ?")
        values.append(json.dumps(_clean_schedules(payload["schedules"])))
    if "persona_prompt" in payload:
        prompt = payload["persona_prompt"]
        if not isinstance(prompt, str):
            raise HTTPException(status_code=400, detail="persona_prompt must be a string")
        prompt = prompt.strip()
        if len(prompt) > 8000:
            raise HTTPException(status_code=400, detail="prompt too long (max 8000 chars)")
        sets.append("persona_prompt = ?")
        values.append(prompt or None)
    if "summary_model" in payload:
        # 已弃用：总结模型统一由 Hermes auxiliary.airss_summary 决定。
        pass
    if not sets:
        raise HTTPException(status_code=400, detail="no editable fields provided")
    return sets, values


@router.post("/board/groups")
def board_create_group(payload: dict = Body(...)):
    name = payload.get("name") if isinstance(payload, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise HTTPException(status_code=400, detail="name is required")
    name = name.strip()
    if len(name) > 100:
        raise HTTPException(status_code=400, detail="name too long (max 100 chars)")
    schedules = _clean_schedules(payload.get("schedules"))
    prompt = payload.get("persona_prompt") or ""
    if not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="persona_prompt must be a string")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        cur = conn.execute(
            "INSERT INTO groups (name, schedules, persona_id, persona_prompt) "
            "VALUES (?, ?, NULL, ?)",
            (name, json.dumps(schedules), prompt.strip() or None),
        )
        conn.commit()
        return {"ok": True, "group_id": cur.lastrowid}
    finally:
        conn.close()


@router.patch("/board/groups/{group_id}")
def board_update_group(group_id: int, payload: dict = Body(...)):
    sets, values = _group_update_sets(payload)
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        values.append(group_id)
        cur = conn.execute(
            "UPDATE groups SET " + ", ".join(sets) + " WHERE id = ?", values
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="group not found")
        return {"ok": True}
    finally:
        conn.close()


@router.put("/board/groups/{group_id}/panel")
def board_set_group_panel(group_id: int, payload: dict = Body(...)):
    """分组在展板聚合视图的可见性。

    in_all=False 时，该分组的文章不出现在「全部分组」视图与全局计数里，
    选中该分组时仍照常显示；纯面板设置，不影响抓取/推送。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    in_all = payload.get("in_all")
    if not isinstance(in_all, bool):
        raise HTTPException(status_code=400, detail="in_all must be a boolean")

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        if conn.execute("SELECT 1 FROM groups WHERE id = ?", (group_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="group not found")
        _set_board_config(
            conn,
            _GROUP_IN_ALL_PREFIX + str(group_id),
            None if in_all else "0",
        )
        return {"ok": True, "group_id": group_id, "in_all": in_all}
    finally:
        conn.close()


@router.delete("/board/groups/{group_id}")
def board_delete_group(group_id: int):
    if group_id == 1:
        raise HTTPException(status_code=400, detail="cannot delete default group (id=1)")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM subscriptions WHERE source_group_id = ?", (group_id,)
        ).fetchone()[0]
        if count:
            raise HTTPException(
                status_code=409,
                detail=f"group still has {count} subscription(s); move them first",
            )
        cur = conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
        conn.execute(
            "DELETE FROM board_config WHERE key = ?",
            (_GROUP_IN_ALL_PREFIX + str(group_id),),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="group not found")
        return {"ok": True}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 分组总结配置：提示词（分组覆盖 > 面板全局 > 内置默认）与排期
# 与 airss/digest.py 的口径一致：DigestService 生成总结时按同一优先级取词。
# ---------------------------------------------------------------------------

def _prompt_source(group_persona: str, global_prompt: str) -> str:
    if group_persona:
        return "group"
    if global_prompt:
        return "global"
    return "default"


@router.get("/board/summary")
def board_summary_config():
    conn = _connect()
    if conn is None:
        return {
            "available": False,
            "error": "airss 数据库不存在",
            "global_prompt": "",
            "groups": [],
            "subscriptions": [],
        }
    try:
        global_prompt = (_get_board_config(conn, "summary_prompt") or "").strip()
        groups = []
        for r in conn.execute(
            "SELECT id, name, schedules, persona_prompt, summary_model FROM groups ORDER BY id"
        ):
            persona = (r["persona_prompt"] or "").strip()
            subs = [
                _subscription_dict(s, 0)
                for s in conn.execute(
                    "SELECT " + _SUB_SELECT + " FROM subscriptions "
                    "WHERE source_group_id = ? ORDER BY id",
                    (r["id"],),
                )
            ]
            groups.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "schedules": _schedules_of(r["schedules"]),
                    "persona_prompt": persona,
                    "summary_model": (r["summary_model"] or "").strip(),
                    "prompt_source": _prompt_source(persona, global_prompt),
                    "subscriptions": subs,
                }
            )
        all_subs = [
            _subscription_dict(s, 0)
            for s in conn.execute("SELECT " + _SUB_SELECT + " FROM subscriptions ORDER BY id")
        ]
        return {
            "available": True,
            "global_prompt": global_prompt,
            "default_prompt": DEFAULT_SUMMARY_PROMPT,
            "groups": groups,
            "subscriptions": all_subs,
        }
    except sqlite3.Error as exc:
        return {
            "available": False,
            "error": str(exc),
            "global_prompt": "",
            "groups": [],
            "subscriptions": [],
        }
    finally:
        conn.close()


@router.post("/board/summary/global-prompt")
def board_set_global_prompt(payload: dict = Body(...)):
    prompt = payload.get("prompt") if isinstance(payload, dict) else None
    if not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="prompt must be a string")
    prompt = prompt.strip()
    if len(prompt) > 8000:
        raise HTTPException(status_code=400, detail="prompt too long (max 8000 chars)")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        # 空串 = 清除面板全局提示词，回落到分组覆盖 / 内置默认
        _set_board_config(conn, "summary_prompt", prompt or None)
        return {"ok": True, "global_prompt": prompt}
    finally:
        conn.close()


@router.post("/board/summary/group-prompt")
def board_set_group_prompt(payload: dict = Body(...)):
    """兼容旧的总结页接口；写入逻辑与 /board/groups/{id} 完全一致。"""
    payload = payload if isinstance(payload, dict) else {}
    group_id, prompt = payload.get("group_id"), payload.get("prompt")
    if not isinstance(group_id, int) or not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="group_id and prompt are required")
    return board_update_group(group_id, {"persona_prompt": prompt})


@router.post("/board/summary/group-schedules")
def board_set_group_schedules(payload: dict = Body(...)):
    """兼容旧的总结页接口；排期校验与 /board/groups/{id} 共用。"""
    payload = payload if isinstance(payload, dict) else {}
    group_id, schedules = payload.get("group_id"), payload.get("schedules")
    if not isinstance(group_id, int) or not isinstance(schedules, list):
        raise HTTPException(status_code=400, detail="group_id and schedules are required")
    result = board_update_group(group_id, {"schedules": schedules})
    return {"ok": result["ok"], "schedules": _clean_schedules(schedules)}


# ---------------------------------------------------------------------------
# 面板全局设置（「设置」页）
#
# 只放全局参数：总结全局提示词与翻译设置（目标语言 / 自动翻译 / 模型）。
# 都存 board_config，与 digest.py 读取 summary_prompt 的口径一致。
# ---------------------------------------------------------------------------

_TRANSLATE_SETTINGS_KEYS = {
    "target_language": "translate_target_language",
    "auto_translate": "translate_auto",
    "model": "translate_model",
}


def _get_translate_settings(conn: sqlite3.Connection) -> dict:
    """面板全局翻译设置；缺省为 zh-CN、不自动翻译、跟随宿主默认模型。"""
    language = (_get_board_config(conn, _TRANSLATE_SETTINGS_KEYS["target_language"]) or "").strip()
    auto = str(_get_board_config(conn, _TRANSLATE_SETTINGS_KEYS["auto_translate"]) or "").strip()
    model = (_get_board_config(conn, _TRANSLATE_SETTINGS_KEYS["model"]) or "").strip()
    return {
        "target_language": language or "zh-CN",
        "auto_translate": auto in ("1", "true", "True"),
        "model": model,
    }


# 与 airss/filter.py 的 DEFAULT_FILTER_PROMPT 保持一致（展板进程无法直接 import
# 插件本体，这里存一份只读副本，仅用于面板展示）。
DEFAULT_FILTER_PROMPT = (
    "判断每篇当前文章是否需要过滤。\n"
    "需要过滤 = 与已有文章，或与当前批次中排在前面的当前文章重复，或明确命中附加过滤规则。\n"
    "当前文章按给定顺序排列；每篇只与已有文章和排在前面的当前文章比较，不要与排在后面的当前文章比较，"
    "由后面那篇负责判重，这样同一批重复只保留最前面一篇。\n"
    "同一主体但不同事件，以及同一事件的实质性新进展，都不算重复。\n"
    "逐项判断每篇当前文章是否需要过滤。返回项的 id 必须是当前文章的 id，绝不能使用已有文章的 id。"
    "每篇当前文章恰好返回一项。\n"
    '只返回 JSON 数组，每项必须是 {"id": 当前文章 ID, "duplicate": 布尔值}；'
    "true 表示需要过滤，false 表示保留，不要解释。"
)


def _clean_ai_filter_ref_count(value, default: int = 50) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    if num < 0:
        return 0
    return min(num, 1000)


def _clean_ai_filter_batch_size(value, default: int = 0) -> int:
    """每次请求一起判断的文章数；0 = 全部一次，参考文章不计入。"""
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    if num < 0:
        return 0
    return min(num, 500)


def _aux_filter_route() -> dict:
    """当前 Hermes auxiliary.airss_filter 路由，仅用于面板展示。"""
    block: dict = {}
    try:
        from hermes_cli.config import load_config_readonly

        cfg = load_config_readonly() or {}
        block = ((cfg.get("auxiliary") or {}).get("airss_filter") or {})
    except Exception:
        block = {}
    if not isinstance(block, dict):
        block = {}
    return {
        "provider": str(block.get("provider") or "auto").strip() or "auto",
        "model": str(block.get("model") or "").strip(),
        "reasoning_effort": str(block.get("reasoning_effort") or "low").strip(),
    }


def _default_ai_filter_settings() -> dict:
    return {
        "ref_count": 50,
        "batch_size": 0,
        "prompt": "",
        "default_prompt": DEFAULT_FILTER_PROMPT,
        "route": {"provider": "auto", "model": "", "reasoning_effort": "low"},
    }


def _get_ai_filter_settings(conn: sqlite3.Connection) -> dict:
    """过滤的运行参数（条数/批大小/提示词）；模型与思考等级在 Hermes 辅助模型里。"""
    ref_count = _clean_ai_filter_ref_count(
        _get_board_config(conn, "ai_filter_ref_count"), 50
    )
    return {
        "ref_count": ref_count,
        "batch_size": _clean_ai_filter_batch_size(
            _get_board_config(conn, "ai_filter_batch_size"), 0
        ),
        "prompt": (_get_board_config(conn, "ai_filter_prompt") or "").strip(),
        "default_prompt": DEFAULT_FILTER_PROMPT,
        "route": _aux_filter_route(),
    }


@router.put("/board/settings/ai-filter")
def board_set_ai_filter_settings(payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    prompt = payload.get("prompt", "")
    if not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="prompt must be a string")
    prompt = prompt.strip()
    if len(prompt) > 4000:
        raise HTTPException(status_code=400, detail="prompt too long (max 4000 chars)")
    ref_count = _clean_ai_filter_ref_count(payload.get("ref_count"), 50)
    batch_size = _clean_ai_filter_batch_size(payload.get("batch_size"), 0)

    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        _set_board_config(conn, "ai_filter_ref_count", str(ref_count))
        _set_board_config(conn, "ai_filter_batch_size", str(batch_size))
        _set_board_config(conn, "ai_filter_prompt", prompt or None)
        # 旧版面板的插件级模型设置已弃用：清掉，避免误以为还在生效。
        _set_board_config(conn, "ai_filter_model_type", None)
        _set_board_config(conn, "ai_filter_model", None)
        return {
            "ok": True,
            "ai_filter": {
                "ref_count": ref_count,
                "batch_size": batch_size,
                "prompt": prompt,
            },
        }
    finally:
        conn.close()


def _default_retention_settings() -> dict:
    return {"article_retention_days": 30, "min_articles_per_subscription": 0}


def _get_retention_settings(conn: sqlite3.Connection) -> dict:
    """文章清理：按抓取时间计算，保留每个订阅源最近 N 篇不受时间影响。"""
    try:
        days = int(_get_board_config(conn, "article_retention_days") or 30)
    except (TypeError, ValueError):
        days = 30
    try:
        keep = int(_get_board_config(conn, "min_articles_per_subscription") or 0)
    except (TypeError, ValueError):
        keep = 0
    return {
        "article_retention_days": max(1, min(days, 3650)),
        "min_articles_per_subscription": max(0, min(keep, 10000)),
    }


@router.put("/board/settings/retention")
def board_set_retention_settings(payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    try:
        days = int(payload.get("article_retention_days", 30))
        keep = int(payload.get("min_articles_per_subscription", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="retention values must be integers")
    if not (1 <= days <= 3650):
        raise HTTPException(status_code=400, detail="article_retention_days must be 1..3650")
    if not (0 <= keep <= 10000):
        raise HTTPException(
            status_code=400, detail="min_articles_per_subscription must be 0..10000"
        )
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        _set_board_config(conn, "article_retention_days", str(days))
        _set_board_config(conn, "min_articles_per_subscription", str(keep))
        return {
            "ok": True,
            "retention": {
                "article_retention_days": days,
                "min_articles_per_subscription": keep,
            },
        }
    finally:
        conn.close()


def _default_ai_log_settings() -> dict:
    return {"enabled": True, "retention_days": 7, "max_entries": 500}


def _get_ai_log_settings(conn: sqlite3.Connection) -> dict:
    raw_enabled = _get_board_config(conn, "ai_log_enabled")
    enabled = str(raw_enabled or "").strip().lower() not in ("0", "false", "off", "no")
    try:
        days = int(_get_board_config(conn, "ai_log_retention_days") or 7)
    except (TypeError, ValueError):
        days = 7
    try:
        max_entries = int(_get_board_config(conn, "ai_log_max_entries") or 500)
    except (TypeError, ValueError):
        max_entries = 500
    return {
        "enabled": enabled,
        "retention_days": max(1, min(days, 3650)),
        "max_entries": max(0, min(max_entries, 20000)),
    }


@router.put("/board/settings/ai-log")
def board_set_ai_log_settings(payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="enabled must be a boolean")
    try:
        days = int(payload.get("retention_days", 7))
        max_entries = int(payload.get("max_entries", 500))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="retention_days/max_entries must be integers")
    if not (1 <= days <= 3650):
        raise HTTPException(status_code=400, detail="retention_days must be 1..3650")
    if not (0 <= max_entries <= 20000):
        raise HTTPException(status_code=400, detail="max_entries must be 0..20000")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        _set_board_config(conn, "ai_log_enabled", "1" if enabled else "0")
        _set_board_config(conn, "ai_log_retention_days", str(days))
        _set_board_config(conn, "ai_log_max_entries", str(max_entries))
        return {
            "ok": True,
            "ai_log": {
                "enabled": enabled,
                "retention_days": days,
                "max_entries": max_entries,
            },
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# AI 请求日志（面板「AI 日志」页）：只读 ai_request_log，不碰其它表。
# ---------------------------------------------------------------------------

@router.get("/board/ai-logs")
def board_ai_logs(
    kind: str = "",
    q: str = "",
    limit: int = 50,
    offset: int = 0,
):
    conn = _connect()
    if conn is None:
        return {"available": False, "items": [], "total": 0}
    where, params = [], []
    if kind in ("summary", "filter"):
        where.append("l.kind = ?")
        params.append(kind)
    q = (q or "").strip()
    if q:
        where.append(
            "(l.model LIKE ? OR l.provider LIKE ? OR l.error LIKE ? "
            "OR l.output LIKE ? OR l.system_prompt LIKE ?)"
        )
        params.extend(["%" + q + "%"] * 5)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    try:
        total = conn.execute(
            "SELECT COUNT(*) FROM ai_request_log l" + clause, params
        ).fetchone()[0]
        rows = conn.execute(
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
            params + [limit, offset],
        ).fetchall()
        return {
            "available": True,
            "items": [dict(r) for r in rows],
            "total": total,
        }
    except sqlite3.Error as exc:
        return {"available": False, "error": str(exc), "items": [], "total": 0}
    finally:
        conn.close()


@router.get("/board/ai-logs/{log_id}")
def board_ai_log_detail(log_id: int):
    conn = _connect()
    if conn is None:
        return {"available": False}
    try:
        row = conn.execute(
            """
            SELECT l.*, g.name AS group_name, s.name AS subscription_name
            FROM ai_request_log l
            LEFT JOIN groups g ON g.id = l.group_id
            LEFT JOIN subscriptions s ON s.id = l.subscription_id
            WHERE l.id = ?
            """,
            (log_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="ai log not found")
        item = dict(row)
        item["available"] = True
        return item
    finally:
        conn.close()


@router.delete("/board/ai-logs")
def board_clear_ai_logs():
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        cur = conn.execute("DELETE FROM ai_request_log")
        conn.commit()
        return {"ok": True, "deleted": cur.rowcount or 0}
    finally:
        conn.close()


@router.get("/board/settings")
def board_settings():
    conn = _connect()
    if conn is None:
        return {
            "available": False,
            "error": "airss 数据库不存在",
            "summary_prompt": "",
            "default_summary_prompt": DEFAULT_SUMMARY_PROMPT,
            "translate": {"target_language": "zh-CN", "auto_translate": False, "model": ""},
            "ai_filter": _default_ai_filter_settings(),
            "retention": _default_retention_settings(),
            "ai_log": _default_ai_log_settings(),
            "reading": _default_reading_settings(),
        }
    try:
        return {
            "available": True,
            "summary_prompt": (_get_board_config(conn, "summary_prompt") or "").strip(),
            "default_summary_prompt": DEFAULT_SUMMARY_PROMPT,
            "translate": _get_translate_settings(conn),
            "ai_filter": _get_ai_filter_settings(conn),
            "retention": _get_retention_settings(conn),
            "ai_log": _get_ai_log_settings(conn),
            "reading": _get_reading_settings(conn),
        }
    except sqlite3.Error as exc:
        return {
            "available": False,
            "error": str(exc),
            "summary_prompt": "",
            "default_summary_prompt": DEFAULT_SUMMARY_PROMPT,
            "translate": {"target_language": "zh-CN", "auto_translate": False, "model": ""},
            "ai_filter": _default_ai_filter_settings(),
            "retention": _default_retention_settings(),
            "ai_log": _default_ai_log_settings(),
            "reading": _default_reading_settings(),
        }
    finally:
        conn.close()


@router.put("/board/settings/reading")
def board_set_reading_settings(payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    scroll_read = payload.get("scroll_read")
    if not isinstance(scroll_read, bool):
        raise HTTPException(status_code=400, detail="scroll_read must be a boolean")

    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        _set_board_config(conn, _READING_SCROLL_KEY, "1" if scroll_read else "0")
        return {"ok": True, "reading": {"scroll_read": scroll_read}}
    finally:
        conn.close()


@router.put("/board/settings/translate")
def board_set_translate_settings(payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    language = _clean_target_language(payload.get("target_language", "zh-CN"))
    auto_translate = payload.get("auto_translate", False)
    if not isinstance(auto_translate, bool):
        raise HTTPException(status_code=400, detail="auto_translate must be a boolean")
    model = payload.get("model", "")
    if not isinstance(model, str):
        raise HTTPException(status_code=400, detail="model must be a string")
    model = model.strip()
    if len(model) > 200:
        raise HTTPException(status_code=400, detail="model too long (max 200 chars)")

    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        _set_board_config(conn, _TRANSLATE_SETTINGS_KEYS["target_language"], language)
        _set_board_config(
            conn,
            _TRANSLATE_SETTINGS_KEYS["auto_translate"],
            "1" if auto_translate else None,
        )
        _set_board_config(conn, _TRANSLATE_SETTINGS_KEYS["model"], model or None)
        return {
            "ok": True,
            "translate": {
                "target_language": language,
                "auto_translate": auto_translate,
                "model": model,
            },
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 阅读器接口（不带 /board 前缀）
#
# 面板用户 = 全局唯一虚拟用户，不在 subscribers 表里建记录；所以这里看到的
# subscribers 都是真实的 Gateway/命令行接收端。面板的已读/收藏仍只写
# board_state，绝不碰 articles.is_sent / article_sent。
# ---------------------------------------------------------------------------

def _reader_counts(conn: sqlite3.Connection, sub_id: int):
    """返回 (未读数, 真实订阅者数)。未读口径与 /board 一致。"""
    unread = conn.execute(
        "SELECT COUNT(*) FROM articles a "
        "LEFT JOIN board_state bs ON bs.article_id = a.id "
        "WHERE a.subscription_id = ? AND bs.read_at IS NULL "
        "AND a.duplicate_of IS NULL "
        "AND (a.ai_filter_result IS NULL OR a.ai_filter_result = 0) "
        "AND NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id)",
        (sub_id,),
    ).fetchone()[0]
    subscribers = conn.execute(
        "SELECT COUNT(*) FROM subscribers WHERE subscription_id = ?", (sub_id,)
    ).fetchone()[0]
    return unread, subscribers


def _reader_subscription_dict(row: sqlite3.Row, unread: int, subscribers: int) -> dict:
    """订阅配置 + 阅读器需要的统计字段。

    has_gateway_subscriber 表示是否存在真实推送接收端；面板虚拟用户不计入。
    """
    item = _subscription_dict(row, unread)
    item["unread_count"] = unread
    item["subscriber_count"] = subscribers
    item["has_gateway_subscriber"] = subscribers > 0
    return item


def _normalize_sub_payload(payload: dict) -> dict:
    """接受 group_id 作为 source_group_id 的别名（前端两种叫法都出现过）。"""
    if "group_id" in payload and "source_group_id" not in payload:
        payload = dict(payload)
        payload["source_group_id"] = payload["group_id"]
    return payload


def _parse_personal_config(raw) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _adapter_type(umo: str) -> str:
    """与 airss/models.py 的 Subscriber.get_adapter 保持同一口径。"""
    value = (umo or "").strip()
    if value.startswith("http://") or value.startswith("https://"):
        return "webhook"
    head, sep, _ = value.partition(":")
    return head if sep else "telegram"


def _clean_umo(value) -> str:
    """接收端地址：`platform:chat_id`、会话 id 或 http(s) webhook。"""
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="umo must be a string")
    umo = value.strip()
    if not umo:
        raise HTTPException(status_code=400, detail="umo must not be empty")
    if len(umo) > 500:
        raise HTTPException(status_code=400, detail="umo is too long (max 500 chars)")
    if any(ch.isspace() for ch in umo):
        raise HTTPException(status_code=400, detail="umo must not contain whitespace")
    return umo


@router.get("/subscriptions")
def list_subscriptions(include_hidden: bool = False):
    conn = _connect()
    if conn is None:
        return {"available": False, "subscriptions": []}
    try:
        visible_clause = "" if include_hidden else " WHERE s.visible_in_panel = 1"
        unread_by_sub = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT a.subscription_id, COUNT(*) FROM articles a "
                "JOIN subscriptions s ON s.id = a.subscription_id "
                "LEFT JOIN board_state bs ON bs.article_id = a.id "
                "WHERE bs.read_at IS NULL "
                "AND a.duplicate_of IS NULL "
                "AND (a.ai_filter_result IS NULL OR a.ai_filter_result = 0) "
                "AND NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id)"
                + (" AND s.visible_in_panel = 1" if not include_hidden else "")
                + " GROUP BY a.subscription_id"
            )
        }
        subscribers_by_sub = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT subscription_id, COUNT(*) FROM subscribers GROUP BY subscription_id"
            )
        }
        subs = [
            _reader_subscription_dict(
                r,
                unread_by_sub.get(r["id"], 0),
                subscribers_by_sub.get(r["id"], 0),
            )
            for r in conn.execute(
                "SELECT " + _SUB_SELECT + " FROM subscriptions s"
                + visible_clause
                + " ORDER BY s.id"
            )
        ]
        return {"available": True, "subscriptions": subs}
    except sqlite3.Error as exc:
        return {"available": False, "error": str(exc), "subscriptions": []}
    finally:
        conn.close()


@router.post("/subscriptions")
def create_subscription(payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    payload = _normalize_sub_payload(payload)
    created = board_create_subscription(payload)
    if not created.get("ok"):
        return created
    sub = created["subscription"]
    sub["unread_count"] = 0
    sub["subscriber_count"] = 0
    sub["has_gateway_subscriber"] = False
    return {"ok": True, "id": sub["id"], "subscription": sub}


@router.put("/subscriptions/{subscription_id}")
def update_subscription(subscription_id: int, payload: dict = Body(...)):
    """阅读器接口：与 /board/subscriptions/{id} 共用白名单校验，额外回传统计。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    result = board_update_subscription(subscription_id, _normalize_sub_payload(payload))
    if not result.get("ok"):
        return result
    conn = _connect()
    if conn is None:
        return result
    try:
        unread, subscribers = _reader_counts(conn, subscription_id)
        row = _get_subscription(conn, subscription_id)
        return {
            "ok": True,
            "subscription": _reader_subscription_dict(row, unread, subscribers),
        }
    finally:
        conn.close()


@router.delete("/subscriptions/{subscription_id}")
def delete_subscription(subscription_id: int):
    """从面板删除订阅源：清空订阅者并置 stop=true，保留订阅行与历史文章。

    面板是共享库上的虚拟用户，直接删行会连带毁掉 Gateway 订阅者的历史；
    这里按「退订 + 暂停抓取」处理：subscribers 全删，stop=1，文章留给阅读器。
    """
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        if _get_subscription(conn, subscription_id) is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        subscriber_count = conn.execute(
            "SELECT COUNT(*) FROM subscribers WHERE subscription_id = ?",
            (subscription_id,),
        ).fetchone()[0]
        conn.execute(
            "UPDATE subscriptions SET stop = 1 WHERE id = ?", (subscription_id,)
        )
        conn.execute(
            "DELETE FROM article_sent WHERE subscriber_id IN "
            "(SELECT id FROM subscribers WHERE subscription_id = ?)",
            (subscription_id,),
        )
        conn.execute(
            "DELETE FROM subscribers WHERE subscription_id = ?", (subscription_id,)
        )
        conn.commit()
        return {
            "ok": True,
            "stop": True,
            "deleted_subscribers": subscriber_count,
            "remaining_subscribers": 0,
        }
    finally:
        conn.close()


@router.get("/articles")
def list_articles(
    subscription_id: Optional[int] = None,
    unread_only: bool = False,
    visible_only: bool = False,
    keyword: str = "",
    limit: int = 20,
    offset: int = 0,
):
    conn = _connect()
    if conn is None:
        return {"available": False, "items": [], "total": 0}
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    clauses, params = [], []
    # 跨订阅重复的文章不在任何列表里显示。
    clauses.append("a.duplicate_of IS NULL")
    if subscription_id is not None:
        clauses.append("a.subscription_id = ?")
        params.append(subscription_id)
    if visible_only:
        clauses.append("s.visible_in_panel = 1")
    if unread_only:
        clauses.append("bs.read_at IS NULL")
        clauses.append("(a.ai_filter_result IS NULL OR a.ai_filter_result = 0)")
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM article_sent _sent WHERE _sent.article_id = a.id)"
        )
    keyword = (keyword or "").strip()
    if keyword:
        clauses.append("(a.title LIKE ? OR a.author LIKE ?)")
        like = "%" + keyword + "%"
        params.extend([like, like])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    try:
        total = conn.execute(
            "SELECT COUNT(*) " + _ITEM_FROM + where, params
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT " + _ITEM_COLUMNS + ", a.image_urls, "
            "(a.content IS NOT NULL AND TRIM(a.content) != '') AS has_content "
            + _ITEM_FROM + where
            + " ORDER BY a.fetched_at DESC, a.id DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
        items = [_row_to_item(r, _parse_image_urls(r["image_urls"])) for r in rows]
        return {"available": True, "items": items, "total": total}
    except sqlite3.Error as exc:
        return {"available": False, "error": str(exc), "items": [], "total": 0}
    finally:
        conn.close()


@router.post("/articles/{article_id}/mark-read")
def mark_article_read(article_id: int):
    """阅读器接口：与 /board/items/{id}/read 共用写入，额外回传 read_at。"""
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        if conn.execute(
            "SELECT 1 FROM articles WHERE id = ?", (article_id,)
        ).fetchone() is None:
            raise HTTPException(status_code=404, detail="article not found")
    finally:
        conn.close()
    board_mark_read(article_id)
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT read_at FROM board_state WHERE article_id = ?", (article_id,)
        ).fetchone()
        return {
            "ok": True,
            "article_id": article_id,
            "read_at": row["read_at"] if row else None,
        }
    finally:
        conn.close()


@router.post("/articles/{article_id}/star")
def star_article(article_id: int, payload: Optional[dict] = Body(default=None)):
    """收藏/取消收藏；不传 value/starred 时按当前状态取反。"""
    desired = None
    if payload is not None:
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="payload must be an object")
        if "value" in payload:
            raw = payload["value"]
        elif "starred" in payload:
            raw = payload["starred"]
        else:
            raise HTTPException(status_code=400, detail="value or starred is required")
        if isinstance(raw, bool):
            desired = raw
        elif raw in (0, 1):
            desired = bool(raw)
        else:
            raise HTTPException(status_code=400, detail="value must be a boolean")
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        if conn.execute(
            "SELECT 1 FROM articles WHERE id = ?", (article_id,)
        ).fetchone() is None:
            raise HTTPException(status_code=404, detail="article not found")
        row = conn.execute(
            "SELECT starred FROM board_state WHERE article_id = ?", (article_id,)
        ).fetchone()
        current = bool(row["starred"]) if row is not None else False
        starred = (not current) if desired is None else desired
        conn.execute(
            """
            INSERT INTO board_state (article_id, read_at, feedback, starred)
            VALUES (?, NULL, 0, ?)
            ON CONFLICT(article_id) DO UPDATE SET starred = excluded.starred
            """,
            (article_id, 1 if starred else 0),
        )
        conn.commit()
        return {"ok": True, "article_id": article_id, "starred": starred}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 阅读增强：批量已读 / 完整正文 / 翻译 / 注解 / 订阅翻译与可见性
#
# 翻译通过 Hermes 宿主提供的 agent.plugin_llm.PluginLlm（ctx.llm 同款 facade）
# 调用用户当前模型；dashboard 进程没有插件 ctx，所以这里按插件名直接构造，
# 失败时返回 503，绝不影响其它阅读接口。翻译结果写入 article_translations，
# 同一（文章, 语言）只调用一次 LLM。
# ---------------------------------------------------------------------------

_TRANSLATE_MAX_INPUT_CHARS = 12000
_TRANSLATE_MAX_TOKENS = 4096
_LLM_CLIENT = None
_LLM_CLIENT_RESOLVED = False


def set_llm_client(client) -> None:
    """注入 LLM 客户端（测试/宿主定制用）。

    生产环境不调用它：首次翻译时按 ``agent.plugin_llm.PluginLlm`` 懒加载。
    """
    global _LLM_CLIENT, _LLM_CLIENT_RESOLVED
    _LLM_CLIENT = client
    _LLM_CLIENT_RESOLVED = True


def _get_llm_client():
    global _LLM_CLIENT, _LLM_CLIENT_RESOLVED
    if not _LLM_CLIENT_RESOLVED:
        _LLM_CLIENT_RESOLVED = True
        try:
            from agent.plugin_llm import PluginLlm

            _LLM_CLIENT = PluginLlm(plugin_id="airss")
        except Exception:
            _LLM_CLIENT = None
    return _LLM_CLIENT


def _llm_result_text(result) -> str:
    if isinstance(result, str):
        return result
    text = getattr(result, "text", None)
    if text is None:
        text = str(result)
    return str(text)


def _call_llm_sync(
    messages: list, max_tokens: int = _TRANSLATE_MAX_TOKENS, model: Optional[str] = None
) -> str:
    """调用宿主 LLM。model 非空时只覆盖模型名，provider 与鉴权仍由宿主决定。

    模型覆盖需要 Hermes 侧开启 plugins.entries.airss.llm.allow_model_override，
    否则 PluginLlm 会拒绝并把错误抛给调用方（转成 502 提示）。
    """
    client = _get_llm_client()
    if client is None:
        raise HTTPException(
            status_code=503,
            detail="翻译不可用：Hermes 未提供 agent.plugin_llm（请在 dashboard 进程中使用）",
        )
    kwargs = {"max_tokens": max_tokens, "timeout": 120.0}
    if model:
        kwargs["model"] = model
    try:
        if hasattr(client, "complete"):
            result = client.complete(messages, **kwargs)
        elif callable(client):
            result = client(messages=messages, **kwargs)
        else:
            raise TypeError("LLM client has no complete() method")
    except HTTPException:
        raise
    except Exception as exc:  # 网络/鉴权/配额错误统一转成可读的 502
        raise HTTPException(status_code=502, detail=f"翻译调用失败：{exc}")
    return _llm_result_text(result)


def _parse_translation_payload(raw: str):
    """把模型输出解析成 (title, content)；兼容 ```json 围栏与纯文本回退。"""
    text = (raw or "").strip()
    fenced = re.match(r"^\s*```[a-zA-Z]*\s*\n?(.*?)\n?```\s*$", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    data = None
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        title = data.get("title") or data.get("translated_title") or ""
        content = data.get("content") or data.get("translated_content") or ""
        return str(title).strip(), str(content)
    # 模型只返回译文正文（没有 JSON）时，标题沿用原文。
    return "", text


def _translation_html(raw) -> str:
    """翻译正文按 HTML 清洗；纯文本则按空行拆段，避免整段挤成一行。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    if re.search(r"<[a-zA-Z][^>]*>", text):
        return sanitize_html(text)
    escaped = _html_escape(text, quote=False)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", escaped) if p.strip()]
    return "".join(
        "<p>" + p.replace("\n", "<br/>") + "</p>" for p in paragraphs
    )


def _clean_target_language(value) -> str:
    if value is None:
        return "zh-CN"
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="target_language must be a string")
    value = value.strip()
    if not value:
        return "zh-CN"
    if len(value) > 32 or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", value):
        raise HTTPException(
            status_code=400,
            detail="target_language must be a BCP-47 style tag, e.g. zh-CN",
        )
    return value


def _require_article(conn: sqlite3.Connection, article_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT id, title, content, subscription_id FROM articles WHERE id = ?",
        (article_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="article not found")
    return row


@router.post("/articles/batch-mark-read")
def batch_mark_read(payload: dict = Body(...)):
    """批量标记已读/未读；只写 board_state.read_at，绝不碰推送语义字段。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    ids = payload.get("article_ids")
    read = payload.get("read", True)
    if not isinstance(ids, list):
        raise HTTPException(status_code=400, detail="article_ids must be a list")
    if not isinstance(read, bool):
        raise HTTPException(status_code=400, detail="read must be a boolean")

    cleaned = []
    seen = set()
    for raw in ids:
        if isinstance(raw, bool):
            continue
        try:
            num = int(raw)
        except (TypeError, ValueError):
            continue
        if num > 0 and num not in seen:
            seen.add(num)
            cleaned.append(num)
    cleaned = cleaned[:500]

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        if not cleaned:
            return {"ok": True, "count": 0, "read": read}
        placeholders = ",".join("?" for _ in cleaned)
        existing = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM articles WHERE id IN (" + placeholders + ")", cleaned
            )
        ]
        if not existing:
            return {"ok": True, "count": 0, "read": read}
        if read:
            now = _now_iso()
            conn.executemany(
                """
                INSERT INTO board_state (article_id, read_at, feedback) VALUES (?, ?, 0)
                ON CONFLICT(article_id) DO UPDATE
                SET read_at = COALESCE(board_state.read_at, excluded.read_at)
                """,
                [(article_id, now) for article_id in existing],
            )
            count = len(existing)
        else:
            cur = conn.execute(
                "UPDATE board_state SET read_at = NULL "
                "WHERE read_at IS NOT NULL AND article_id IN ("
                + placeholders
                + ")",
                existing,
            )
            count = cur.rowcount or 0
        conn.commit()
        return {"ok": True, "count": count, "read": read}
    finally:
        conn.close()


@router.get("/articles/{article_id}/full-content")
def get_full_content(article_id: int):
    """返回库内已有正文；is_fetched 预留给后续按原文链接抓取全文。"""
    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        row = _require_article(conn, article_id)
        content = sanitize_html(row["content"])
        return {
            "id": article_id,
            "content": content,
            "is_fetched": False,
            "has_content": bool(content.strip()),
        }
    finally:
        conn.close()


@router.post("/articles/{article_id}/translate")
def translate_article(article_id: int, payload: Optional[dict] = Body(default=None)):
    payload = payload if isinstance(payload, dict) else {}
    target_language = _clean_target_language(payload.get("target_language", "zh-CN"))
    force = bool(payload.get("force", False))

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        row = _require_article(conn, article_id)
        if not force:
            cached = conn.execute(
                "SELECT translated_title, translated_content FROM article_translations "
                "WHERE article_id = ? AND target_language = ?",
                (article_id, target_language),
            ).fetchone()
            if cached is not None:
                return {
                    "id": article_id,
                    "target_language": target_language,
                    "translated_title": cached["translated_title"] or "",
                    "translated_content": cached["translated_content"] or "",
                    "cached": True,
                }
        title = row["title"] or ""
        content = row["content"] or ""
        # 翻译是面板全局设置：模型留空则用宿主默认模型（provider/鉴权不动）。
        model = (_get_board_config(conn, _TRANSLATE_SETTINGS_KEYS["model"]) or "").strip()
    finally:
        conn.close()

    source = str(content)[:_TRANSLATE_MAX_INPUT_CHARS]
    user_prompt = (
        f"请将以下 RSS 文章翻译成 {target_language}，保持 HTML 标记不变"
        "（原有标签、链接与段落结构不要新增或删除）。\n"
        '只返回一个 JSON 对象，格式为 {"title": "翻译后的标题", '
        '"content": "翻译后的正文"}，不要输出解释或 Markdown 围栏。\n\n'
        f"标题：{title}\n\n"
        f"正文：\n{source}"
    )
    raw = _call_llm_sync(
        [
            {
                "role": "system",
                "content": (
                    f"请将以下RSS文章翻译成{target_language}，保持HTML标记不变。"
                    "只输出指定 JSON。"
                ),
            },
            {"role": "user", "content": user_prompt},
        ],
        model=model or None,
    )
    translated_title, translated_content = _parse_translation_payload(raw)
    if not translated_content.strip():
        raise HTTPException(status_code=502, detail="翻译结果为空")
    translated_content = _translation_html(translated_content)
    translated_title = (translated_title or "").strip()

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        conn.execute(
            """
            INSERT INTO article_translations
                (article_id, target_language, translated_title,
                 translated_content, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(article_id, target_language) DO UPDATE SET
                translated_title = excluded.translated_title,
                translated_content = excluded.translated_content,
                created_at = excluded.created_at
            """,
            (
                article_id,
                target_language,
                translated_title,
                translated_content,
                _now_iso(),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "id": article_id,
        "target_language": target_language,
        "translated_title": translated_title,
        "translated_content": translated_content,
        "cached": False,
    }


@router.get("/articles/{article_id}/notes")
def get_article_notes(article_id: int):
    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        _require_article(conn, article_id)
        row = conn.execute(
            "SELECT note_text, created_at FROM article_notes WHERE article_id = ?",
            (article_id,),
        ).fetchone()
        return {
            "id": article_id,
            "note_text": (row["note_text"] if row else "") or "",
            "created_at": row["created_at"] if row else None,
        }
    finally:
        conn.close()


@router.post("/articles/{article_id}/notes")
def save_article_notes(article_id: int, payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    note_text = payload.get("note_text")
    if not isinstance(note_text, str):
        raise HTTPException(status_code=400, detail="note_text must be a string")
    if len(note_text) > 20000:
        raise HTTPException(status_code=400, detail="note_text is too long (max 20000 chars)")
    note_text = note_text.strip()

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        _require_article(conn, article_id)
        if not note_text:
            conn.execute("DELETE FROM article_notes WHERE article_id = ?", (article_id,))
            conn.commit()
            return {
                "ok": True,
                "id": article_id,
                "note_text": "",
                "created_at": None,
                "deleted": True,
            }
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO article_notes (article_id, note_text, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(article_id) DO UPDATE SET
                note_text = excluded.note_text,
                created_at = excluded.created_at
            """,
            (article_id, note_text, now),
        )
        conn.commit()
        return {
            "ok": True,
            "id": article_id,
            "note_text": note_text,
            "created_at": now,
            "deleted": False,
        }
    finally:
        conn.close()


@router.get("/subscriptions/{subscription_id}/translate-config")
def get_translate_config(subscription_id: int):
    """旧版按订阅的翻译配置：面板已改用「设置」页的全局翻译设置，这里保留给旧客户端。"""
    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        if _get_subscription(conn, subscription_id) is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        row = conn.execute(
            "SELECT target_language, auto_translate, model FROM translate_config "
            "WHERE subscription_id = ?",
            (subscription_id,),
        ).fetchone()
        return {
            "subscription_id": subscription_id,
            "target_language": (row["target_language"] if row else None) or "zh-CN",
            "auto_translate": bool(row["auto_translate"]) if row else False,
            "model": ((row["model"] if row else None) or "").strip(),
            "configured": row is not None,
        }
    finally:
        conn.close()


@router.put("/subscriptions/{subscription_id}/translate-config")
def update_translate_config(subscription_id: int, payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    target_language = _clean_target_language(payload.get("target_language", "zh-CN"))
    auto_translate = payload.get("auto_translate", False)
    if not isinstance(auto_translate, bool):
        raise HTTPException(status_code=400, detail="auto_translate must be a boolean")
    model = payload.get("model", "")
    if not isinstance(model, str):
        raise HTTPException(status_code=400, detail="model must be a string")
    model = model.strip()
    if len(model) > 200:
        raise HTTPException(status_code=400, detail="model too long (max 200 chars)")

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        if _get_subscription(conn, subscription_id) is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        conn.execute(
            """
            INSERT INTO translate_config
                (subscription_id, target_language, auto_translate, model, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(subscription_id) DO UPDATE SET
                target_language = excluded.target_language,
                auto_translate = excluded.auto_translate,
                model = excluded.model,
                created_at = excluded.created_at
            """,
            (
                subscription_id,
                target_language,
                1 if auto_translate else 0,
                model or None,
                _now_iso(),
            ),
        )
        conn.commit()
        return {
            "ok": True,
            "subscription_id": subscription_id,
            "target_language": target_language,
            "auto_translate": auto_translate,
            "model": model,
        }
    finally:
        conn.close()


@router.put("/subscriptions/{subscription_id}/visibility")
def update_subscription_visibility(subscription_id: int, payload: dict = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    visible = payload.get("visible_in_panel")
    if not isinstance(visible, bool):
        raise HTTPException(status_code=400, detail="visible_in_panel must be a boolean")

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        cur = conn.execute(
            "UPDATE subscriptions SET visible_in_panel = ? WHERE id = ?",
            (1 if visible else 0, subscription_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="subscription not found")
        return {
            "ok": True,
            "subscription_id": subscription_id,
            "visible_in_panel": visible,
        }
    finally:
        conn.close()


@router.get("/subscriptions/{subscription_id}/subscribers")
def list_subscribers(subscription_id: int):
    conn = _connect()
    if conn is None:
        return {"available": False, "subscribers": []}
    try:
        if _get_subscription(conn, subscription_id) is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        subscribers = [
            {
                "id": r["id"],
                "subscription_id": r["subscription_id"],
                "umo": r["umo"],
                "adapter_type": _adapter_type(r["umo"]),
                "personal_config": _parse_personal_config(r["personal_config"]),
            }
            for r in conn.execute(
                "SELECT id, subscription_id, umo, personal_config FROM subscribers "
                "WHERE subscription_id = ? ORDER BY id",
                (subscription_id,),
            )
        ]
        return {"available": True, "subscribers": subscribers}
    finally:
        conn.close()


@router.post("/subscriptions/{subscription_id}/subscribers")
def add_subscriber(subscription_id: int, payload: dict = Body(...)):
    """绑定推送接收端（subscribers 行）。

    与插件的 add_subscriber 语义一致：新接收端先把这个订阅的既有文章记入
    article_sent，避免绑定瞬间补推整段历史。绑定不会自动恢复 stop，
    暂停中的订阅需要用户自己点「抓取」。
    """
    umo = _clean_umo(payload.get("umo") if isinstance(payload, dict) else None)
    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        sub = _get_subscription(conn, subscription_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        existing = conn.execute(
            "SELECT id FROM subscribers WHERE subscription_id = ? AND umo = ?",
            (subscription_id, umo),
        ).fetchone()
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail=f"subscriber already bound (id={existing['id']})",
            )
        cur = conn.execute(
            "INSERT INTO subscribers (subscription_id, umo, personal_config) "
            "VALUES (?, ?, '{}')",
            (subscription_id, umo),
        )
        subscriber_id = cur.lastrowid
        backfilled = conn.execute(
            "INSERT OR IGNORE INTO article_sent (article_id, subscriber_id) "
            "SELECT id, ? FROM articles WHERE subscription_id = ?",
            (subscriber_id, subscription_id),
        ).rowcount or 0
        conn.commit()
        remaining = conn.execute(
            "SELECT COUNT(*) FROM subscribers WHERE subscription_id = ?",
            (subscription_id,),
        ).fetchone()[0]
        return {
            "ok": True,
            "subscriber": {
                "id": subscriber_id,
                "subscription_id": subscription_id,
                "umo": umo,
                "adapter_type": _adapter_type(umo),
                "personal_config": {},
            },
            "backfilled": backfilled,
            "remaining_subscribers": remaining,
            "subscription_stopped": bool(sub["stop"]),
        }
    finally:
        conn.close()


@router.delete("/subscriptions/{subscription_id}/subscribers/{subscriber_id}")
def delete_subscriber(subscription_id: int, subscriber_id: int):
    """按 subscribers.id 删除接收端；删到最后一个时自动 stop=true。"""
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False}
    try:
        if _get_subscription(conn, subscription_id) is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        cur = conn.execute(
            "DELETE FROM subscribers WHERE id = ? AND subscription_id = ?",
            (subscriber_id, subscription_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="subscriber not found")
        conn.execute(
            "DELETE FROM article_sent WHERE subscriber_id = ?", (subscriber_id,)
        )
        remaining = conn.execute(
            "SELECT COUNT(*) FROM subscribers WHERE subscription_id = ?",
            (subscription_id,),
        ).fetchone()[0]
        stopped = remaining == 0
        if stopped:
            conn.execute(
                "UPDATE subscriptions SET stop = 1 WHERE id = ?", (subscription_id,)
            )
        conn.commit()
        message = "subscriber deleted"
        if stopped:
            message += "; subscription stopped (no subscribers left)"
        return {
            "ok": True,
            "message": message,
            "stopped": stopped,
            "remaining_subscribers": remaining,
        }
    finally:
        conn.close()


@router.get("/groups")
def list_groups():
    conn = _connect()
    if conn is None:
        return {"available": False, "groups": []}
    try:
        counts = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT source_group_id, COUNT(*) FROM subscriptions GROUP BY source_group_id"
            )
        }
        groups = []
        for r in conn.execute(
            "SELECT id, name, schedules, persona_prompt FROM groups ORDER BY id"
        ):
            groups.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "schedules": _schedules_of(r["schedules"]),
                    "persona_prompt": r["persona_prompt"] or "",
                    "subscription_count": counts.get(r["id"], 0),
                }
            )
        return {"available": True, "groups": groups}
    except sqlite3.Error as exc:
        return {"available": False, "error": str(exc), "groups": []}
    finally:
        conn.close()


@router.put("/groups/{group_id}")
def update_group(group_id: int, payload: dict = Body(...)):
    """阅读器接口：与 /board/groups/{group_id} 共用校验，额外回传分组本身。"""
    result = board_update_group(group_id, payload)
    if not result.get("ok"):
        return result
    conn = _connect()
    if conn is None:
        return result
    try:
        row = conn.execute(
            "SELECT id, name, schedules, persona_prompt FROM groups WHERE id = ?",
            (group_id,),
        ).fetchone()
        return {
            "ok": True,
            "group": {
                "id": row["id"],
                "name": row["name"],
                "schedules": _schedules_of(row["schedules"]),
                "persona_prompt": row["persona_prompt"] or "",
            },
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# OPML 导入 / 导出（只动 subscriptions / groups 配置，不碰推送状态）
# ---------------------------------------------------------------------------

_OPML_MAX_CHARS = 2_000_000
_OPML_MAX_ENTRIES = 500


def _opml_attr(value) -> str:
    return _html_escape(str(value or ""), quote=True)


def _opml_payload(conn: sqlite3.Connection):
    """按分组生成 OPML 2.0 文本，返回 (xml, 订阅数)。"""
    group_names = {
        r[0]: (r[1] or "") for r in conn.execute("SELECT id, name FROM groups")
    }
    rows = conn.execute(
        "SELECT id, name, url, source_group_id FROM subscriptions "
        "ORDER BY source_group_id, id"
    ).fetchall()
    grouped, order = {}, []
    for row in rows:
        gid = row["source_group_id"]
        if gid not in grouped:
            grouped[gid] = []
            order.append(gid)
        grouped[gid].append(row)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<opml version="2.0">',
        "  <head>",
        "    <title>airss subscriptions</title>",
        "    <dateCreated>" + _now_iso() + "</dateCreated>",
        "  </head>",
        "  <body>",
    ]
    for gid in order:
        group_name = group_names.get(gid) or ("分组 " + str(gid))
        lines.append(
            '    <outline text="%s" title="%s">'
            % (_opml_attr(group_name), _opml_attr(group_name))
        )
        for row in grouped[gid]:
            name = row["name"] or row["url"]
            lines.append(
                '      <outline type="rss" text="%s" title="%s" xmlUrl="%s" />'
                % (_opml_attr(name), _opml_attr(name), _opml_attr(row["url"]))
            )
        lines.append("    </outline>")
    lines.extend(["  </body>", "</opml>", ""])
    return "\n".join(lines), len(rows)


def _opml_outlines(root) -> list:
    """按文档顺序取 (名称, xmlUrl, 分类名)；分类取最近的上级 outline 标题。"""
    result = []

    def walk(node, group_name):
        for child in list(node):
            tag = str(child.tag).lower()
            if tag == "head":
                continue
            if tag != "outline":
                # 允许 <body>（以及个别导出器的额外包层）
                walk(child, group_name)
                continue
            xml_url = (child.get("xmlUrl") or child.get("xmlurl") or "").strip()
            title = (child.get("title") or child.get("text") or "").strip()
            if xml_url:
                result.append((title, xml_url, group_name))
            else:
                walk(child, title or group_name)

    walk(root, "")
    return result


@router.get("/opml/export")
def export_opml():
    conn = _connect()
    if conn is None:
        return {"ok": False, "available": False, "opml": "", "count": 0}
    try:
        opml, count = _opml_payload(conn)
        return {
            "ok": True,
            "available": True,
            "filename": "airss-subscriptions.opml",
            "opml": opml,
            "count": count,
        }
    except sqlite3.Error as exc:
        return {"ok": False, "error": str(exc), "opml": "", "count": 0}
    finally:
        conn.close()


@router.post("/opml/import")
def import_opml(payload: dict = Body(...)):
    """导入 OPML：按同名分组归档，同名 URL 跳过；不删除任何现有订阅。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    content = payload.get("content")
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(status_code=400, detail="content must be OPML text")
    if len(content) > _OPML_MAX_CHARS:
        raise HTTPException(status_code=400, detail="OPML file is too large")
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"invalid OPML: {exc}")

    entries = _opml_outlines(root)[:_OPML_MAX_ENTRIES]
    if not entries:
        raise HTTPException(status_code=400, detail="OPML 里没有找到 xmlUrl 订阅")

    conn = _connect()
    if conn is None:
        raise HTTPException(status_code=503, detail="airss 数据库不存在")
    try:
        groups = {
            (name or "").strip(): gid
            for gid, name in conn.execute("SELECT id, name FROM groups")
        }
        group_ids = list(groups.values())
        default_group = groups.get("默认") or (min(group_ids) if group_ids else None)
        created, skipped, groups_created = [], [], []
        for title, url, group_name in entries:
            try:
                url = _clean_sub_value("url", url)
            except HTTPException:
                skipped.append({"url": url[:200], "reason": "URL 不合法"})
                continue
            if conn.execute(
                "SELECT id FROM subscriptions WHERE url = ?", (url,)
            ).fetchone():
                skipped.append({"url": url, "reason": "已存在"})
                continue
            gid = default_group
            gname = (group_name or "").strip()[:100]
            if gname:
                gid = groups.get(gname)
                if gid is None:
                    cur = conn.execute(
                        "INSERT INTO groups (name, schedules, persona_prompt) "
                        "VALUES (?, '[]', NULL)",
                        (gname,),
                    )
                    gid = cur.lastrowid
                    groups[gname] = gid
                    groups_created.append(gname)
            name = (title or url).strip()[:200] or url[:200]
            conn.execute(
                "INSERT INTO subscriptions "
                "(name, url, interval, source_group_id, cookies, black_keyword, "
                "content_to_remove, max_image_number, ai_summary_enabled, "
                "enable_proxy, stop, visible_in_panel) "
                "VALUES (?, ?, 5, ?, '', '', '', 0, 0, 0, 0, 1)",
                (name, url, gid),
            )
            created.append(name)
        conn.commit()
        return {
            "ok": True,
            "created": created,
            "skipped": skipped,
            "groups_created": groups_created,
        }
    except sqlite3.Error as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=f"import failed: {exc}")
    finally:
        conn.close()
