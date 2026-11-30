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
            # AI 过滤的运行参数；模型 / provider / 思考等级统一由 Hermes
            # auxiliary.airss_filter 决定（插件不再提供模型选择）。
            "ai_filter_prompt": "",
            # 过滤时作为参照的同分组文章数量（0 = 用内置默认）。
            "ai_filter_ref_count": 50,
            # 每次请求一起判断的文章数（0 = 全部一次）。参考文章不计入此数。
            "ai_filter_batch_size": 0,
            # 每次抓取用于补跑历史未判定文章的上限（0 = 不补跑）。
            "ai_filter_backfill_limit": 50,
            # jev 路由的兜底配置：留空时沿用 jev-approvals 插件的 base_url 与环境变量。
            "ai_filter_decision_url": "",
            "ai_filter_decision_key": "",
            "ai_filter_decision_model": "~typesafe/jev-latest",
            "ai_filter_decision_threshold": 0.5,
            "ai_filter_recent_minutes": 30,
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
        ]:
            if key in data and isinstance(data[key], dict):
                getattr(cfg, key).update(data[key])
        return cfg
