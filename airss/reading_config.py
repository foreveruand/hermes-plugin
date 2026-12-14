"""Shared defaults and inheritance rules for AIRSS smart reading.

This module is intentionally dependency-free: the plugin imports it normally,
while the dashboard loads it by file path. Both must resolve titles, prompts and
effective filter thresholds the same way, so those rules live here instead of
being duplicated in ``reading.py`` and ``dashboard/plugin_api.py``.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Optional, Tuple

# 用户可编辑的评分标准。程序只在这个正文之外附加偏好、事件索引、文章
# 列表和 JSON 返回约束，避免用户提示词里的花括号破坏模板。
DEFAULT_SCORE_PROMPT = """你是一名 RSS 资讯价值评估助手，请根据文章标题、来源、发布时间、近期事件及个人兴趣偏好，对每篇文章进行价值评估。

**内容价值评分：**

优先考虑实际信息增量、原创内容、一手经验、深度分析、实用教程、资源发布、重要事件、可验证的数据以及具有参考意义的观点。

对广告软文、标题党、情绪宣泄、无实质内容的闲聊、低质量营销、简单转述、缺乏信息增量的重复报道适当降低评分。

对同一事件的新进展、新事实、新数据及不同角度的深入分析，应根据其实际新增价值独立评分。

**个人兴趣评分：**

根据提供的分组兴趣偏好判断文章与用户需求的相关程度。没有提供兴趣偏好时，仅评估内容价值。

**评分参考：**

- 90–100 分：极具价值，值得优先阅读。
- 80–89 分：具有较高价值，值得关注。
- 60–79 分：具有一定价值，可以阅读。
- 40–59 分：一般信息，价值有限。
- 20–39 分：信息增量较少，阅读优先级较低。
- 0–19 分：明显低质量、无实际信息价值或营销内容。

请合理拉开评分差距，避免所有文章集中在相近的分数区间。仅依据已提供的信息判断，不猜测不存在的正文内容。"""

READING_DEFAULTS: Dict[str, int] = {
    "batch_size": 100,
    "max_wait_hours": 6,
    "min_batch": 10,
    "filter_min_score": 0,
    "focus_min_score": 80,
    "focus_max_events": 10,
    "focus_max_reports": 3,
    "focus_report_chars": 1000,
}

READING_LIMITS: Dict[str, Tuple[int, int]] = {
    "batch_size": (1, 500),
    "max_wait_hours": (1, 168),
    "min_batch": (1, 500),
    "filter_min_score": (0, 100),
    "focus_min_score": (0, 100),
    "focus_max_events": (1, 50),
    "focus_max_reports": (1, 5),
    "focus_report_chars": (1, 4000),
}

# 分组可覆盖的四项评分/过滤参数；焦点参数保持全局。
GROUP_FIELDS = ("batch_size", "max_wait_hours", "min_batch", "filter_min_score")
SCORING_FIELDS = ("batch_size", "max_wait_hours", "min_batch", "filter_min_score")
FOCUS_FIELDS = (
    "focus_min_score",
    "focus_max_events",
    "focus_max_reports",
    "focus_report_chars",
)

GROUP_PREFIX = "reading_group:"
GLOBAL_SCORE_PROMPT_KEY = "reading_score_prompt"
GLOBAL_FILTER_MIN_KEY = "reading_filter_min_score"


def clamp_int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(number, high))


def param_value(value: Any, key: str, default: Optional[int] = None) -> int:
    base = READING_DEFAULTS[key] if default is None else default
    low, high = READING_LIMITS[key]
    return clamp_int(value, base, low, high)


def parse_group_config(raw: Any) -> Dict[str, Any]:
    """Parse ``reading_group:<id>`` JSON, tolerating old or broken values."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        data = json.loads(str(raw))
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _group_override(config: Dict[str, Any], key: str) -> Optional[int]:
    if key not in config or config.get(key) is None:
        return None
    low, high = READING_LIMITS[key]
    value = clamp_int(config.get(key), None, low, high)  # type: ignore[arg-type]
    if value is None:
        return None
    # Keep 0 valid for filter_min_score; the other fields never default to 0.
    if key != "filter_min_score" and value <= 0:
        return None
    return value


def resolve_group_params(
    global_params: Dict[str, int], group_config: Dict[str, Any]
) -> Dict[str, Any]:
    """Return configured overrides, effective values and each value's source."""
    effective = {key: int(global_params.get(key, READING_DEFAULTS[key])) for key in GROUP_FIELDS}
    overrides: Dict[str, int] = {}
    sources: Dict[str, str] = {}
    for key in GROUP_FIELDS:
        value = _group_override(group_config, key)
        if value is None:
            sources[key] = "global"
            continue
        overrides[key] = value
        effective[key] = value
        sources[key] = "group"
    return {"overrides": overrides, "effective": effective, "sources": sources}


def resolve_score_prompt(
    group_config: Dict[str, Any], global_prompt: Any
) -> Dict[str, str]:
    """Resolve group > global > built-in prompt, returning the source marker."""
    configured = group_config.get("score_prompt")
    configured = configured.strip() if isinstance(configured, str) else ""
    global_value = str(global_prompt or "").strip()
    if configured:
        return {
            "configured": configured,
            "effective": configured,
            "source": "group",
        }
    if global_value:
        return {
            "configured": "",
            "effective": global_value,
            "source": "global",
        }
    return {
        "configured": "",
        "effective": DEFAULT_SCORE_PROMPT,
        "source": "default",
    }


def prompt_source(configured: Any, global_value: Any) -> str:
    if isinstance(configured, str) and configured.strip():
        return "group"
    if str(global_value or "").strip():
        return "global"
    return "default"


def filter_threshold_case(
    thresholds: Dict[int, int], fallback: int, group_expr: str
) -> Tuple[str, list]:
    """Build a SQL CASE that yields the effective filter threshold per group."""
    items = sorted(
        (int(group_id), clamp_int(value, fallback, 0, 100))
        for group_id, value in (thresholds or {}).items()
    )
    if not items:
        return "?", [fallback]
    whens = " ".join("WHEN ? THEN ?" for _ in items)
    params: list = []
    for group_id, value in items:
        params.extend([group_id, value])
    params.append(fallback)
    return f"(CASE {group_expr} {whens} ELSE ? END)", params


def score_filtered_sql(
    *,
    group_expr: str,
    score_expr: str,
    enabled_expr: str,
    thresholds: Dict[int, int],
    fallback: int,
) -> Tuple[str, list]:
    """SQL predicate: the source applies filtering and the score is below it.

    Unscored articles are never filtered; a score equal to the threshold stays.
    """
    case, params = filter_threshold_case(thresholds, fallback, group_expr)
    return (
        f"({enabled_expr} = 1 AND {score_expr} IS NOT NULL AND {score_expr} < {case})",
        params,
    )


def not_score_filtered_sql(
    *,
    group_expr: str,
    score_expr: str,
    enabled_expr: str,
    thresholds: Dict[int, int],
    fallback: int,
) -> Tuple[str, list]:
    clause, params = score_filtered_sql(
        group_expr=group_expr,
        score_expr=score_expr,
        enabled_expr=enabled_expr,
        thresholds=thresholds,
        fallback=fallback,
    )
    return "NOT " + clause, params


def score_is_filtered(
    *,
    enabled: bool,
    total_score: Optional[int],
    threshold: int,
) -> bool:
    return bool(enabled and total_score is not None and int(total_score) < int(threshold))


def iter_group_thresholds(
    entries: Iterable[Tuple[int, Any]], fallback: int
) -> Dict[int, int]:
    thresholds: Dict[int, int] = {}
    for group_id, raw in entries:
        config = parse_group_config(raw)
        if "filter_min_score" not in config or config.get("filter_min_score") is None:
            continue
        thresholds[int(group_id)] = clamp_int(
            config.get("filter_min_score"), fallback, 0, 100
        )
    return thresholds
