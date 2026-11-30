"""AI 请求日志：把总结 / 过滤的真实请求与响应写进面板可读的表。

约束：
  - 只记请求体（系统提示词、输入、输出），绝不记 API Key、请求头；
  - 任何写入失败都吞掉，不能影响总结或过滤本身；
  - 单字段超长按 MAX_FIELD_CHARS 截断并标记，避免日志把库撑大；
  - 开关与保留策略读 board_config，回退插件 storage_config。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger("airss")

MAX_FIELD_CHARS = 32768
TRUNCATION_MARK = "\n…[已截断]"


def truncate_field(text: Any, limit: int = MAX_FIELD_CHARS) -> tuple[str, bool]:
    """返回 (文本, 是否截断)。"""
    value = "" if text is None else str(text)
    if limit <= 0 or len(value) <= limit:
        return value, False
    return value[: max(0, limit - len(TRUNCATION_MARK))] + TRUNCATION_MARK, True


async def log_enabled(db: Any) -> bool:
    try:
        raw = await db.get_board_config("ai_log_enabled")
    except Exception:
        return True
    return str(raw or "").strip().lower() not in ("0", "false", "off", "no")


async def log_ai_request(
    db: Any,
    *,
    kind: str,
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
) -> None:
    """写入一条日志；失败只记 debug，不抛出。"""
    try:
        if not await log_enabled(db):
            return
        sys_text, t1 = truncate_field(system_prompt)
        in_text, t2 = truncate_field(prompt)
        out_text, t3 = truncate_field(output)
        err_text, t4 = truncate_field(error, 4000)
        await db.add_ai_request_log(
            kind=kind,
            created_at=datetime.now(timezone.utc).isoformat(),
            provider=provider or "",
            model=model or "",
            status=status,
            error=err_text,
            duration_ms=max(0, int(duration_ms or 0)),
            group_id=group_id,
            subscription_id=subscription_id,
            batch_index=batch_index,
            article_count=max(0, int(article_count or 0)),
            duplicate_count=max(0, int(duplicate_count or 0)),
            system_prompt=sys_text,
            prompt=in_text,
            output=out_text,
            truncated=bool(t1 or t2 or t3 or t4),
        )
    except Exception as exc:  # never break the caller
        logger.debug("Failed to write AI request log: %s", exc)
