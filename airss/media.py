"""RSS/HTML 媒体解析：抓取器与展板共用，只用标准库、不发网络请求。"""

from __future__ import annotations

import re
from html.parser import HTMLParser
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
