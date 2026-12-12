"""RSS/HTML 媒体解析：抓取器与展板共用，只用标准库、不发网络请求。"""

from __future__ import annotations

import json
import re
from html import escape as _html_escape, unescape as _html_unescape
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import SplitResult, parse_qs, urljoin, urlsplit


_VIDEO_SUFFIXES = (".mp4", ".m3u8", ".webm", ".mov", ".m4v")


def http_parts(value: str) -> SplitResult | None:
    """校验并拆解绝对 http(s) URL；带凭据、空白或非法端口的返回 None。"""
    if not value or "\\" in value or any(c.isspace() or ord(c) < 32 for c in value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme in ("http", "https") and parts.hostname and parts.username is None:
            # Accessing .port validates malformed/out-of-range ports.
            if parts.port is None or parts.port > 0:
                return parts
    except ValueError:
        pass
    return None


def image_or_player_url(value: str | None, base: str = "") -> str | None:
    """还原 HTML 里的媒体地址：相对路径按 base 补全，直接视频文件不算图片/播放器。"""
    if not value or not value.strip():
        return None
    try:
        url = urljoin(base, value.strip())
    except ValueError:
        return None
    parts = http_parts(url)
    if parts and not parts.path.lower().endswith(_VIDEO_SUFFIXES):
        return url
    return None


class _MediaTags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.images: list[str] = []
        self.posters: list[str] = []
        self.meta: list[tuple[str, str]] = []
        self.in_head = True

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.in_head = False
        if tag == "img":
            self.images.append(dict(attrs).get("src") or "")
        elif tag == "video":
            self.posters.append(dict(attrs).get("poster") or "")
        elif tag == "meta" and self.in_head:
            attrs = dict(attrs)
            key = (attrs.get("property") or attrs.get("name") or "").strip().lower()
            value = (attrs.get("content") or "").strip()
            if key and value:
                self.meta.append((key, value))

    def handle_endtag(self, tag):
        if tag == "head":
            self.in_head = False


def content_images(content: str, base: str = "", limit: int = 5) -> list[str]:
    """正文里的 <img src> 与 <video poster>；图片优先，去重后最多 limit 个。"""
    if not content:
        return []
    tags = _MediaTags()
    tags.feed(content)
    tags.close()
    images = []
    for value in (*tags.images, *tags.posters):
        url = image_or_player_url(value, base)
        if url and url not in images:
            images.append(url)
            if len(images) == limit:
                break
    return images


def page_media(document: str, url: str) -> tuple[str | None, str | None]:
    """读目标页的 Open Graph / Player Card 元数据，只返回可嵌入的 HTML 播放器。"""
    tags = _MediaTags()
    tags.feed(document)
    tags.close()
    meta: dict[str, str] = {}
    videos: list[dict[str, str]] = [{}]
    for key, value in tags.meta:
        meta.setdefault(key, value)
        if key in ("og:video", "og:video:url"):
            if videos[-1].get("url") not in (None, value):
                videos.append({})
            videos[-1]["url"] = value
        elif key in ("og:video:type", "og:video:secure_url"):
            videos[-1][key.removeprefix("og:video:")] = value

    image = next(
        (image for key in ("og:image:secure_url", "og:image", "og:image:url",
                           "twitter:image", "twitter:image:src")
         if (image := image_or_player_url(meta.get(key), url))),
        None,
    )
    for video in videos:
        mime = video.get("type", "").partition(";")[0].strip().lower()
        if mime in ("text/html", "application/xhtml+xml"):
            player = image_or_player_url(video.get("secure_url"), url) or image_or_player_url(
                video.get("url"), url
            )
            if player:
                return image, player
    if meta.get("twitter:card", "").lower() == "player":
        return image, image_or_player_url(meta.get("twitter:player"), url)
    return image, None


def _on_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


# 已知视频站：页面通常拿不到 og:video（或直接抓不到），按链接格式拼官方播放器。
_VIDEO_PATHS = (
    ("vimeo.com", r"/([0-9]+)/?", "https://player.vimeo.com/video/{}"),
    ("bilibili.com", r"/video/(BV[0-9A-Za-z]+)/?", "https://player.bilibili.com/player.html?bvid={}"),
    ("bilibili.com", r"/video/[aA][vV]([0-9]+)/?", "https://player.bilibili.com/player.html?aid={}"),
    ("xhamster.com", r"/videos/(?:[^/]*-)?([0-9]+)/?", "https://xhamster.com/xembed.php?video={}"),
    ("xvideos.com", r"/video([0-9]+)(?:/.*)?", "https://www.xvideos.com/embedframe/{}"),
)


def provider_video(parts: SplitResult | None) -> tuple[str | None, str | None]:
    """已知视频站的 (播放器, 缩略图)；不是视频页返回 (None, None)。"""
    if parts is None:
        return None, None
    host, path = parts.hostname.rstrip("."), parts.path
    if host == "youtu.be" or _on_domain(host, "youtube.com"):
        if host == "youtu.be":
            video_id = path.strip("/")
        elif path.rstrip("/") == "/watch":
            video_id = parse_qs(parts.query).get("v", [""])[0]
        else:
            match = re.fullmatch(r"/(?:shorts|live|embed)/([^/]+)/?", path)
            video_id = match[1] if match else ""
        if re.fullmatch(r"[0-9A-Za-z_-]{11}", video_id):
            return (
                f"https://www.youtube.com/embed/{video_id}",
                f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            )
    elif _on_domain(host, "pornhub.com") and path.rstrip("/") == "/view_video.php":
        key = parse_qs(parts.query).get("viewkey", [""])[0]
        if re.fullmatch(r"(?:ph)?[0-9a-fA-F]{6,40}", key):
            return "https://www.pornhub.com/embed/" + key.lower(), None
    for domain, pattern, template in _VIDEO_PATHS:
        if _on_domain(host, domain) and (match := re.fullmatch(pattern, path)):
            return template.format(match[1]), None
    return None, None


def _clean_image_url(value) -> str:
    """老库里可能存着 HTML 实体（&amp; → &），读取时统一还原。

    相对地址无法判断基准，直接丢弃；视频文件由 media 模块过滤。
    """
    return image_or_player_url(_html_unescape(str(value or ""))) or ""


def content_cover(raw) -> Optional[str]:
    """文章正文里的第一张图；视频条目退回 <video poster>。"""
    images = content_images(str(raw or ""), limit=1)
    return images[0] if images else None


def parse_image_urls(raw) -> list:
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


def video_media(link: str):
    """已知视频站的 (播放器地址, 缩略图)；不是视频页时返回 (None, None)。"""
    return provider_video(http_parts(link))


def http_url(value: str) -> bool:
    return http_parts(value or "") is not None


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
