"""Configuration loader for Hermes airss plugin."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class AIRSSConfig:
    ai_config: Dict[str, Any] = field(
        default_factory=lambda: {
            "ai_provider": "",
            "ai_summary_timezone": "Asia/Shanghai",
            "ai_digest_max_articles": 50,
            "ai_digest_max_input_tokens": 131072,
            "ai_digest_max_output_tokens": 8192,
            "ai_digest_min_chars": 150,
            "ai_digest_title_max_len": 120,
            "ai_digest_content_max_len": 2048,
            "ai_digest_recent_days": 0,
            "ai_fallback_message": "",
            "ai_digest_image_enabled": True,
            "ai_digest_image_width": 900,
            "ai_digest_image_scale": 2,
        }
    )
    fetch_config: Dict[str, Any] = field(
        default_factory=lambda: {
            "default_interval": 5,
            "max_error_count": 100,
            "max_concurrent_fetches": 5,
            "request_timeout": 30,
            "max_image_number": 0,
            "enable_spoiler": True,
            "backlog_interval": 5,
        }
    )
    rsshub_config: Dict[str, Any] = field(
        default_factory=lambda: {
            "rsshub_url": "",
            "rsshub_key": "",
        }
    )
    proxy_config: Dict[str, Any] = field(
        default_factory=lambda: {
            "proxy": "",
            "enable_proxy": False,
        }
    )
    storage_config: Dict[str, Any] = field(
        default_factory=lambda: {
            "article_retention_days": 30,
            # 每个订阅源至少保留的最近文章数（按抓取时间）；0 = 只看时间条件。
            "min_articles_per_subscription": 0,
            # AI 请求日志（面板「AI 日志」）：默认开启，保留 7 天 / 最近 500 条。
            "ai_log_enabled": True,
            "ai_log_retention_days": 7,
            "ai_log_max_entries": 500,
        }
    )
    delivery_config: Dict[str, Any] = field(
        default_factory=lambda: {
            "default_webhook": "",
            "telegram_bot_token": "",
        }
    )
    # 智能阅读：只有用户手动开启后才运行；面板 board_config 可覆盖这些默认值，
    # 分组级覆盖四项评分/过滤参数。标题评分与焦点分别使用 Hermes 辅助任务
    # auxiliary.airss_reading / auxiliary.airss_summary。
    reading_config: Dict[str, Any] = field(
        default_factory=lambda: {
            "enabled": False,
            "batch_size": 100,
            "max_wait_hours": 6,
            "min_batch": 10,
            "filter_min_score": 0,
            "focus_min_score": 80,
            "focus_max_events": 10,
            "focus_max_reports": 3,
            "focus_report_chars": 1000,
            # 焦点重算间隔：只有攒批评分完成后或到了这个间隔才重新聚合。
            "focus_interval_minutes": 30,
            # 领取租约与失败退避：过期领取回收，失败按次数指数退避。
            "claim_timeout_minutes": 10,
            "retry_backoff_minutes": 5,
            "max_attempts": 5,
            # 首启边界：首次开启时纳入最近 N 小时的未读，之后不再重算。
            "first_enable_lookback_hours": 24,
        }
    )

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "AIRSSConfig":
        if not data:
            return cls()
        cfg = cls()
        for key in [
            "ai_config",
            "fetch_config",
            "rsshub_config",
            "proxy_config",
            "storage_config",
            "delivery_config",
            "reading_config",
        ]:
            if key in data and isinstance(data[key], dict):
                getattr(cfg, key).update(data[key])
        return cfg
