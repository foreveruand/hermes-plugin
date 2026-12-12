"""Agent tools for Hermes AIRSS plugin."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from .database import Database
from .fetcher import RSSFetcher
from .jobs import JobError, JobPending
from .models import GLOBAL_CONFIGURABLE_FIELDS, RSSGroup, RSSSubscription, Subscriber
from .scheduler import RSSScheduler

logger = logging.getLogger("airss")


def _schema(name: str, description: str, properties: Dict[str, Any], required: Optional[List[str]] = None) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        params["required"] = required
    return {
        "name": name,
        "description": description,
        "parameters": params,
    }


# ==================== Tool Schemas ====================

RSS_SUBSCRIPTION_SCHEMA = _schema(
    "rss_subscription",
    "Manage RSS subscriptions in Hermes AIRSS: add, list, get, update, delete, or set_config.",
    {
        "action": {
            "type": "string",
            "enum": ["add", "list", "get", "update", "delete", "set_config"],
            "description": "Action to perform on subscriptions.",
        },
        "subscription_id": {
            "type": "integer",
            "description": "ID of the subscription (required for get, update, delete, set_config).",
        },
        "url": {"type": "string", "description": "RSS feed URL (required for add)."},
        "name": {"type": "string", "description": "Display name of the subscription."},
        "interval": {"type": "integer", "description": "Fetch interval in minutes (default 5)."},
        "source_group_id": {"type": "integer", "description": "Group ID for this subscription (default 1)."},
        "key": {
            "type": "string",
            "description": f"Field name to update for set_config: {', '.join(GLOBAL_CONFIGURABLE_FIELDS)}",
        },
        "value": {
            "type": "string",
            "description": "New value for set_config (booleans/integers will be parsed automatically).",
        },
    },
    required=["action"],
)

RSS_GROUP_SCHEMA = _schema(
    "rss_group",
    "Manage RSS groups, schedules, and persona prompts for AI digests.",
    {
        "action": {
            "type": "string",
            "enum": ["add", "list", "get", "update", "delete"],
            "description": "Action to perform on groups.",
        },
        "group_id": {"type": "integer", "description": "ID of the group (required for get, update, delete)."},
        "name": {"type": "string", "description": "Group name."},
        "schedules": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Push schedules (e.g. ['09:00', '18:00'] or 5-part cron expressions).",
        },
        "persona_prompt": {
            "type": "string",
            "description": "Custom system prompt for AI digests generated for this group.",
        },
    },
    required=["action"],
)

RSS_FETCH_SCHEMA = _schema(
    "rss_fetch",
    "Trigger immediate fetching of RSS subscriptions or generate a signed RSSHub URL.",
    {
        "subscription_id": {
            "type": "integer",
            "description": "Optional subscription ID to fetch. If omitted, all active subscriptions are checked.",
        },
        "rsshub_path": {
            "type": "string",
            "description": "Optional RSSHub route path (e.g. '/bilibili/user/video/12345') to build signed URL.",
        },
        "job_id": {
            "type": "integer",
            "description": "Check the status of an earlier AIRSS operation.",
        },
    },
)

RSS_ARTICLES_SCHEMA = _schema(
    "rss_articles",
    "Query recent or unsent articles from the AIRSS database.",
    {
        "subscription_id": {
            "type": "integer",
            "description": "Optional subscription ID filter.",
        },
        "limit": {
            "type": "integer",
            "description": "Maximum number of articles to return (default 20).",
        },
        "unsent_only": {
            "type": "boolean",
            "description": "If true, only returns articles not yet marked sent.",
        },
    },
)

RSS_DIGEST_SCHEMA = _schema(
    "rss_digest",
    "Generate or send an AI summary digest for a specific RSS group.",
    {
        "group_id": {
            "type": "integer",
            "description": "ID of the group (default 1).",
        },
        "send": {
            "type": "boolean",
            "description": "If true, distributes the digest to all subscribers of this group. Default false (preview only).",
        },
        "job_id": {
            "type": "integer",
            "description": "Check the status of an earlier AIRSS operation.",
        },
    },
)

RSS_SUBSCRIBER_SCHEMA = _schema(
    "rss_subscriber",
    "Manage subscribers and personal delivery configurations for RSS feeds.",
    {
        "action": {
            "type": "string",
            "enum": ["add", "list", "get", "update", "delete"],
            "description": "Action to perform on subscribers.",
        },
        "subscription_id": {
            "type": "integer",
            "description": "ID of the subscription.",
        },
        "umo": {
            "type": "string",
            "description": "Subscriber destination UMO (e.g. 'telegram:12345678' or webhook URL).",
        },
        "config": {
            "type": "object",
            "description": "Personal config options: only_title, only_pic, enable_spoiler, stop, black_keyword, white_keyword.",
        },
    },
    required=["action", "subscription_id"],
)


# ==================== Tool Handlers ====================

class AirssToolHandlers:
    """Read local data and submit business operations to the profile worker."""

    def __init__(
        self,
        db: Database,
        scheduler: RSSScheduler,
        fetcher: RSSFetcher,
    ):
        self.db = db
        self.jobs = scheduler.jobs
        self.fetcher = fetcher

    async def _job_status(self, job_id: int) -> dict:
        job = await asyncio.to_thread(self.jobs.get, int(job_id))
        if job is None:
            return {"success": False, "error": "AIRSS 任务不存在"}
        if job["state"] in ("pending", "running"):
            job["worker_active"] = await asyncio.to_thread(self.jobs.worker_active)
        return {"success": True, "job_id": job_id, "job": job}

    async def _request_job(self, kind: str, payload: dict, timeout: float = 120.0) -> dict:
        try:
            return await self.jobs.request(kind, payload, timeout=timeout)
        except JobPending as exc:
            return {"success": False, "pending": True, "job_id": exc.job_id, "error": str(exc)}
        except JobError as exc:
            return {"success": False, "error": str(exc)}

    async def handle_rss_subscription(self, args: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        kwargs = {**(args or {}), **kwargs}
        action = kwargs.get("action")
        sub_id = kwargs.get("subscription_id")

        if action == "list":
            subs = await self.db.get_all_subscriptions()
            return {
                "success": True,
                "count": len(subs),
                "subscriptions": [
                    {
                        "id": s.id,
                        "name": s.name,
                        "url": s.url,
                        "interval": s.interval,
                        "group_id": s.source_group_id,
                        "stop": s.stop,
                        "ai_summary_enabled": s.ai_summary_enabled,
                        "ai_filter_batch_enabled": s.ai_filter_batch_enabled,
                        "error_count": s.error_count,
                        "last_fetch": s.last_fetch.isoformat() if s.last_fetch else None,
                    }
                    for s in subs
                ],
            }

        if action == "get":
            if not sub_id:
                return {"success": False, "error": "subscription_id is required for get"}
            sub = await self.db.get_subscription(sub_id)
            if not sub:
                return {"success": False, "error": f"Subscription {sub_id} not found"}
            return {
                "success": True,
                "subscription": {
                    "id": sub.id,
                    "name": sub.name,
                    "url": sub.url,
                    "interval": sub.interval,
                    "group_id": sub.source_group_id,
                    "stop": sub.stop,
                    "black_keyword": sub.black_keyword,
                    "ai_summary_enabled": sub.ai_summary_enabled,
                    "ai_filter_enabled": sub.ai_filter_enabled,
                    "ai_filter_batch_enabled": sub.ai_filter_batch_enabled,
                    "ai_filter_prompt": sub.ai_filter_prompt or "",
                    "ai_filter_ref_count": sub.ai_filter_ref_count,
                    "enable_proxy": sub.enable_proxy,
                },
            }

        if action == "add":
            url = kwargs.get("url")
            if not url:
                return {"success": False, "error": "url is required for add"}
            existing = await self.db.get_subscription_by_url(url)
            if existing:
                return {"success": False, "error": f"Subscription with URL already exists (id={existing.id})"}

            name = kwargs.get("name") or "New Subscription"
            interval = kwargs.get("interval", 5)
            group_id = kwargs.get("source_group_id", 1)

            sub = RSSSubscription(
                name=name,
                url=url,
                interval=interval,
                source_group_id=group_id,
            )
            new_id = await self.db.add_subscription(sub)
            return {"success": True, "subscription_id": new_id, "name": name, "url": url}

        if action == "delete":
            if not sub_id:
                return {"success": False, "error": "subscription_id is required for delete"}
            await self.db.delete_subscription(sub_id)
            return {"success": True, "message": f"Subscription {sub_id} deleted"}

        if action == "set_config":
            if not sub_id:
                return {"success": False, "error": "subscription_id is required for set_config"}
            key = kwargs.get("key")
            value = kwargs.get("value")
            if key not in GLOBAL_CONFIGURABLE_FIELDS:
                return {"success": False, "error": "Unknown subscription configuration key"}

            # Cast value appropriately
            if key in ["stop", "ai_summary_enabled", "ai_filter_enabled", "ai_filter_batch_enabled", "enable_proxy"]:
                value = str(value).lower() in ("true", "1", "yes", "on")
            elif key in ["interval", "source_group_id", "max_image_number", "ai_filter_ref_count"]:
                value = int(value) if value is not None else 0
            else:
                value = str(value)
            try:
                await self.db.update_subscription_global_config(sub_id, key, value)
            except ValueError as exc:
                return {"success": False, "error": str(exc)}

            return {"success": True, "message": f"Updated subscription {sub_id} {key}"}

        return {"success": False, "error": f"Unknown action {action}"}

    async def handle_rss_group(self, args: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        kwargs = {**(args or {}), **kwargs}
        action = kwargs.get("action")
        group_id = kwargs.get("group_id")

        if action == "list":
            groups = await self.db.get_all_groups()
            return {
                "success": True,
                "groups": [
                    {
                        "id": g.id,
                        "name": g.name,
                        "schedules": g.schedules,
                        "persona_prompt": g.persona_prompt,
                    }
                    for g in groups
                ],
            }

        if action == "add":
            name = kwargs.get("name") or "New Group"
            schedules = kwargs.get("schedules") or []
            persona_prompt = kwargs.get("persona_prompt")
            new_group = RSSGroup(
                name=name,
                schedules=schedules,
                persona_prompt=persona_prompt,
            )
            new_id = await self.db.add_group(new_group)
            return {"success": True, "group_id": new_id, "name": name}

        if action == "get":
            if not group_id:
                return {"success": False, "error": "group_id is required"}
            group = await self.db.get_group(group_id)
            if not group:
                return {"success": False, "error": f"Group {group_id} not found"}
            return {
                "success": True,
                "group": {
                    "id": group.id,
                    "name": group.name,
                    "schedules": group.schedules,
                    "persona_prompt": group.persona_prompt,
                },
            }

        if action == "update":
            if not group_id:
                return {"success": False, "error": "group_id is required"}
            group = await self.db.get_group(group_id)
            if not group:
                return {"success": False, "error": f"Group {group_id} not found"}
            if "name" in kwargs:
                name = str(kwargs["name"] or "").strip()
                if not name:
                    return {"success": False, "error": "name must not be empty"}
                if len(name) > 100:
                    return {"success": False, "error": "name too long (max 100 chars)"}
                group.name = name
            if "schedules" in kwargs:
                group.schedules = kwargs["schedules"]
            if "persona_prompt" in kwargs:
                group.persona_prompt = kwargs["persona_prompt"]
            # summary_model 已弃用：总结模型统一由 Hermes auxiliary.airss_summary 决定。
            await self.db.update_group(group)
            return {"success": True, "message": f"Group {group_id} updated"}

        if action == "delete":
            if not group_id:
                return {"success": False, "error": "group_id is required"}
            if group_id == 1:
                return {"success": False, "error": "Cannot delete default group (id=1)"}
            if not await self.db.get_group(group_id):
                return {"success": False, "error": f"Group {group_id} not found"}
            subs = await self.db.get_subscriptions_by_group(group_id)
            if subs:
                return {
                    "success": False,
                    "error": (
                        f"group still has {len(subs)} subscription(s); "
                        "move them to another group first"
                    ),
                }
            try:
                await self.db.delete_group(group_id)
            except ValueError as exc:
                return {"success": False, "error": str(exc)}
            return {"success": True, "message": f"Group {group_id} deleted"}

        return {"success": False, "error": f"Unknown action {action}"}

    async def handle_rss_fetch(self, args: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        kwargs = {**(args or {}), **kwargs}
        if kwargs.get("job_id") is not None:
            return await self._job_status(kwargs["job_id"])
        rsshub_path = kwargs.get("rsshub_path")
        if rsshub_path:
            signed_url = self.fetcher.build_rsshub_url(rsshub_path)
            return {"success": True, "rsshub_url": signed_url}

        sub_id = kwargs.get("subscription_id")
        if sub_id:
            sub = await self.db.get_subscription(sub_id)
            if not sub:
                return {"success": False, "error": f"Subscription {sub_id} not found"}
        return await self._request_job("fetch", {"subscription_id": sub_id})

    async def handle_rss_articles(self, args: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        kwargs = {**(args or {}), **kwargs}
        sub_id = kwargs.get("subscription_id")
        limit = kwargs.get("limit", 20)
        unsent_only = kwargs.get("unsent_only", False)

        if unsent_only and sub_id:
            articles = await self.db.get_unsent_articles(sub_id)
        else:
            articles = await self.db.get_recent_articles(subscription_id=sub_id, limit=limit)

        return {
            "success": True,
            "count": len(articles),
            "articles": [
                {
                    "id": a.id,
                    "subscription_id": a.subscription_id,
                    "title": a.title,
                    "link": a.link,
                    "author": a.author,
                    "published_at": a.published_at.isoformat() if a.published_at else None,
                    "fetched_at": a.fetched_at.isoformat() if a.fetched_at else None,
                    "is_sent": a.is_sent,
                }
                for a in articles
            ],
        }

    async def handle_rss_digest(self, args: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        kwargs = {**(args or {}), **kwargs}
        if kwargs.get("job_id") is not None:
            return await self._job_status(kwargs["job_id"])
        group_id = kwargs.get("group_id", 1)
        send = kwargs.get("send", False)

        group = await self.db.get_group(group_id)
        if not group:
            return {"success": False, "error": f"Group {group_id} not found"}

        return await self._request_job("digest", {"group_id": group_id, "send": bool(send)}, timeout=300.0)

    async def handle_rss_subscriber(self, args: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        kwargs = {**(args or {}), **kwargs}
        action = kwargs.get("action")
        sub_id = kwargs.get("subscription_id")
        umo = kwargs.get("umo")

        if not sub_id:
            return {"success": False, "error": "subscription_id is required"}

        if action == "list":
            subscribers = await self.db.get_subscribers(sub_id)
            return {
                "success": True,
                "subscribers": [
                    {
                        "id": s.id,
                        "subscription_id": s.subscription_id,
                        "umo": s.umo,
                        "personal_config": s.personal_config,
                    }
                    for s in subscribers
                ],
            }

        if not umo:
            return {"success": False, "error": "umo is required for add/get/update/delete"}

        if action == "add":
            existing = await self.db.get_subscriber(sub_id, umo)
            if existing:
                return {"success": False, "error": f"Subscriber {umo} already subscribed to {sub_id}"}
            cfg = kwargs.get("config") or {}
            new_sub = Subscriber(subscription_id=sub_id, umo=umo, personal_config=cfg)
            subscriber_id = await self.db.add_subscriber(new_sub)
            return {"success": True, "subscriber_id": subscriber_id, "umo": umo}

        if action == "get":
            s = await self.db.get_subscriber(sub_id, umo)
            if not s:
                return {"success": False, "error": f"Subscriber {umo} not found"}
            return {
                "success": True,
                "subscriber": {
                    "id": s.id,
                    "subscription_id": s.subscription_id,
                    "umo": s.umo,
                    "personal_config": s.personal_config,
                },
            }

        if action == "update":
            s = await self.db.get_subscriber(sub_id, umo)
            if not s:
                return {"success": False, "error": f"Subscriber {umo} not found"}
            new_cfg = kwargs.get("config") or {}
            s.personal_config.update(new_cfg)
            await self.db.update_subscriber(s)
            return {"success": True, "message": f"Updated subscriber {umo}"}

        if action == "delete":
            await self.db.delete_subscriber(sub_id, umo)
            return {"success": True, "message": f"Deleted subscriber {umo}"}

        return {"success": False, "error": f"Unknown action {action}"}


def register_all_tools(
    ctx: Any,
    db: Database,
    scheduler: RSSScheduler,
    fetcher: RSSFetcher,
) -> None:
    """Register all 6 tools into Hermes Agent."""
    handlers = AirssToolHandlers(db, scheduler, fetcher)

    tools = [
        ("rss_subscription", RSS_SUBSCRIPTION_SCHEMA, handlers.handle_rss_subscription, "📡"),
        ("rss_group", RSS_GROUP_SCHEMA, handlers.handle_rss_group, "📁"),
        ("rss_fetch", RSS_FETCH_SCHEMA, handlers.handle_rss_fetch, "🔄"),
        ("rss_articles", RSS_ARTICLES_SCHEMA, handlers.handle_rss_articles, "📰"),
        ("rss_digest", RSS_DIGEST_SCHEMA, handlers.handle_rss_digest, "📑"),
        ("rss_subscriber", RSS_SUBSCRIBER_SCHEMA, handlers.handle_rss_subscriber, "👤"),
    ]

    def _wrap(fn):
        async def _wrapped(*args, **kwargs):
            try:
                res = await fn(*args, **kwargs)
            except Exception as exc:
                logger.warning("AIRSS tool failed: %s", type(exc).__name__)
                res = {"success": False, "error": f"AIRSS 操作失败（{type(exc).__name__}）"}
            return json.dumps(res, ensure_ascii=False) if isinstance(res, (dict, list)) else str(res)
        return _wrapped

    for name, schema, handler, emoji in tools:
        if hasattr(ctx, "register_tool"):
            ctx.register_tool(
                name=name,
                toolset="airss",
                schema=schema,
                handler=_wrap(handler),
                is_async=True,
                emoji=emoji,
                description=schema["description"],
            )
            logger.info(f"Registered tool {name} into Hermes toolset 'airss'")
