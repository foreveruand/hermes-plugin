"""Deterministic cross-subscription duplicate keys for AIRSS.

只做确定性的同链接 / 同标题 + 同日期判重，不调用模型。
语义重复仍由 filter.py 的 AI 主题过滤负责。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Tuple
from urllib.parse import urlsplit

# 标题只保留文字和数字：去掉空白、标点、大小写差异。
_TITLE_NOISE = re.compile(r"[\W_]+", re.UNICODE)
_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def normalize_title(title: Any) -> str:
    """标题归一化：去空白/标点，忽略大小写。"""
    return _TITLE_NOISE.sub("", str(title or "").casefold())


def normalize_link(link: Any) -> str:
    """链接归一化：忽略 scheme、www、末尾斜杠与 fragment。

    同一个镜像站的 http/https、带不带 www 视为同一地址；
    查询串保留，避免把同一路径下的不同作品合并。
    """
    raw = str(link or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw.casefold().rstrip("/")
    host = parts.netloc.casefold()
    if host.startswith("www."):
        host = host[4:]
    normalized = host + parts.path.rstrip("/")
    if parts.query:
        normalized += "?" + parts.query
    return normalized


def _as_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    match = _DATE_PREFIX.match(str(value or "").strip())
    return match.group(1) if match else ""


def article_date_key(published_at: Any, fetched_at: Any) -> str:
    """发布日期；缺失时退回抓取日期。"""
    return _as_date(published_at) or _as_date(fetched_at)


def article_keys(
    title: Any,
    link: Any,
    published_at: Any,
    fetched_at: Any,
) -> Tuple[str, str, str]:
    """返回 (link_key, title_key, date_key)。"""
    return (
        normalize_link(link),
        normalize_title(title),
        article_date_key(published_at, fetched_at),
    )
