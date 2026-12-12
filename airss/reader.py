"""Worker-only cover discovery and translation. No dashboard imports or global clients."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from html import escape as _html_escape
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import media


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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
                chunk = resp.read(min(32768, _META_MAX_BYTES - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
                if b"</head>" in buf.lower():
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
        "SELECT id, ?, ?, ?, ? FROM articles WHERE id = ? AND ai_filter_batch_state != 1 "
        "ON CONFLICT(article_id) DO UPDATE SET "
        "image_url = excluded.image_url, status = excluded.status, "
        "embed_url = excluded.embed_url, fetched_at = excluded.fetched_at",
        (image_url, status, embed_url, _now_iso(), article_id),
    )


def run_cover_task(path: Path, item_id: int) -> dict:
    """Resolve and cache an article cover; invoked only by the owning scheduler."""
    with closing(_connect(path)) as conn:
        row = conn.execute(
            "SELECT a.link, a.image_urls, a.content, ac.image_url, ac.status, ac.embed_url "
            "FROM articles a LEFT JOIN article_covers ac ON ac.article_id = a.id "
            "WHERE a.id = ? AND a.ai_filter_batch_state != 1",
            (item_id,),
        ).fetchone()
        if row is None:
            raise LookupError("article not found")
        link = row["link"] or ""
        known_embed, known_thumb = media.video_media(link)
        embed = known_embed or (row["embed_url"] or "")
        if (row["status"] or "") in ("ok", "failed"):
            return {
                "ok": True,
                "image_url": row["image_url"] or "",
                "video_embed": embed or None,
                "cached": True,
            }
        # Prefer an image already present in RSS/content; only fetch page metadata
        # when there is no usable image and the article has a public HTTP(S) link.
        existing = media.parse_image_urls(row["image_urls"])
        image = existing[0] if existing else media.content_cover(row["content"])
        if not image and media.http_url(link):
            page_image, page_embed = _fetch_page_meta(link)
            image = page_image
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
        return media.sanitize_html(text)
    escaped = _html_escape(text, quote=False)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", escaped) if p.strip()]
    return "".join(
        "<p>" + p.replace("\n", "<br/>") + "</p>" for p in paragraphs
    )


def _translation_messages(title, content, target_language):
    source = str(content)[:12000]
    user_prompt = (
        f"请将以下 RSS 文章翻译成 {target_language}，保持 HTML 标记不变"
        "（原有标签、链接与段落结构不要新增或删除）。\n"
        '只返回一个 JSON 对象，格式为 {"title": "翻译后的标题", '
        '"content": "翻译后的正文"}，不要输出解释或 Markdown 围栏。\n\n'
        f"标题：{title}\n\n"
        f"正文：\n{source}"
    )
    return [
        {
            "role": "system",
            "content": (
                f"请将以下RSS文章翻译成{target_language}，保持HTML标记不变。"
                "只输出指定 JSON。"
            ),
        },
        {"role": "user", "content": user_prompt},
    ]


class TranslationError(RuntimeError):
    """The host did not provide a usable translation."""


def run_translate_task(path: Path, payload: dict, llm) -> dict:
    article_id = int(payload["article_id"])
    language = payload.get("target_language") or "zh-CN"
    with closing(_connect(path)) as conn:
        row = conn.execute(
            """
            SELECT a.title, a.content, t.translated_title, t.translated_content,
                   (SELECT value FROM board_config WHERE key = 'translate_model') AS model
            FROM articles a LEFT JOIN article_translations t
              ON t.article_id = a.id AND t.target_language = ?
            WHERE a.id = ? AND a.ai_filter_batch_state != 1
            """,
            (language, article_id),
        ).fetchone()
        if row is None:
            raise LookupError("article not found")
        result = {"id": article_id, "target_language": language}
        if not payload.get("force") and row["translated_content"]:
            return {
                **result, "cached": True,
                "translated_title": row["translated_title"] or "",
                "translated_content": row["translated_content"],
            }

        messages = _translation_messages(row["title"] or "", row["content"] or "", language)
        kwargs = {"max_tokens": 4096, "timeout": 120.0}
        model = (row["model"] or "").strip()
        if model:
            kwargs["model"] = model
        if llm is None:
            raise TranslationError("translation model unavailable")
        try:
            response = llm.complete(messages, **kwargs)
        except Exception as exc:
            raise TranslationError("translation failed") from exc
        raw = response if isinstance(response, str) else getattr(response, "text", "")
        title, content = _parse_translation_payload(raw)
        content = _translation_html(content)
        if not content.strip():
            raise TranslationError("empty translation")
        cursor = conn.execute(
            """
            INSERT INTO article_translations
                (article_id, target_language, translated_title, translated_content, created_at)
            SELECT id, ?, ?, ?, ? FROM articles WHERE id = ? AND ai_filter_batch_state != 1
            ON CONFLICT(article_id, target_language) DO UPDATE SET
                translated_title = excluded.translated_title,
                translated_content = excluded.translated_content,
                created_at = excluded.created_at
            """,
            (language, title, content, _now_iso(), article_id),
        )
        if not cursor.rowcount:
            raise LookupError("article not found")
        conn.commit()
        return {**result, "cached": False, "translated_title": title, "translated_content": content}
