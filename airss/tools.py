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
from .reading_config import (
    GLOBAL_SCORE_PROMPT_KEY,
    READING_DEFAULTS,
    READING_LIMITS,
    clamp_int,
    resolve_group_params,
    resolve_score_prompt,
)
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
    "Manage RSS groups: summaries, schedules, explicit reading preferences, scoring prompts, batch parameters, filter thresholds, and returning to global inheritance.",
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
        "preference": {
            "type": "string",
            "maxLength": 4000,
            "description": "Explicit personal-interest preference for this group. Only change it when the user asks; changes affect future scoring batches only.",
        },
        "score_prompt": {
            "type": "string",
            "maxLength": 8000,
            "description": "Custom title-scoring prompt for this group. Empty string clears the override and inherits the global prompt.",
        },
        "batch_size": {
            "type": "integer",
            "minimum": 1,
            "maximum": 500,
            "description": "Group override for articles per scoring batch.",
        },
        "max_wait_hours": {
            "type": "integer",
            "minimum": 1,
            "maximum": 168,
            "description": "Group override for the longest wait before a partial batch is scored.",
        },
        "min_batch": {
            "type": "integer",
            "minimum": 1,
            "maximum": 500,
            "description": "Group override for the minimum article count after waiting.",
        },
        "filter_min_score": {
            "type": "integer",
            "minimum": 0,
            "maximum": 100,
            "description": "Group override for the AI-filter minimum score. 0 is a valid explicit override, not inheritance.",
        },
        "reset": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": [
                    "preference",
                    "score_prompt",
                    "batch_size",
                    "max_wait_hours",
                    "min_batch",
                    "filter_min_score",
                ],
            },
            "description": "Fields to return to global/default inheritance; used with action=update.",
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
    "Query recent or unsent articles, page explicit feedback, or list filtered articles with their scores. Normal lists apply the current score filter.",
    {
        "subscription_id": {
            "type": "integer",
            "description": "Optional subscription ID filter.",
        },
        "limit": {
            "type": "integer",
            "description": "Maximum number of articles to return (default 20; feedback pages accept 1-100).",
        },
        "unsent_only": {
            "type": "boolean",
            "description": "If true, only returns articles not yet marked sent.",
        },
        "group_id": {
            "type": "integer",
            "description": "Required with feedback; limits feedback results to this RSS group.",
        },
        "feedback": {
            "type": "string",
            "enum": ["liked", "disliked"],
            "description": "Explicit feedback category to page through; do not infer it from reading behavior. Use with group_id.",
        },
        "filtered_only": {
            "type": "boolean",
            "description": "If true, returns articles hidden by score filtering or historical AI filtering.",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "Zero-based feedback result offset (default 0).",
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
        self.config = getattr(scheduler, "config", None)

    async def _global_reading_params(self) -> Dict[str, int]:
        base = getattr(self.config, "reading_config", {}) or {}
        values: Dict[str, int] = {}
        for key, default in READING_DEFAULTS.items():
            fallback = clamp_int(base.get(key), default, *READING_LIMITS[key])
            raw = await self.db.get_board_config("reading_" + key)
            values[key] = clamp_int(raw, fallback, *READING_LIMITS[key])
        return values

    async def _group_strategy(self, group: RSSGroup) -> Dict[str, Any]:
        group_config = await self.db.get_reading_group_config(group.id)
        global_params = await self._global_reading_params()
        resolved = resolve_group_params(global_params, group_config)
        prompt = resolve_score_prompt(
            group_config, await self.db.get_board_config(GLOBAL_SCORE_PROMPT_KEY)
        )
        global_summary = (await self.db.get_board_config("summary_prompt") or "").strip()
        persona = (group.persona_prompt or "").strip()
        summary_source = "group" if persona else ("global" if global_summary else "default")
        reading: Dict[str, Any] = {
            "preference": group.reading_preference,
            "preference_version": group.reading_preference_version,
            "score_prompt": {
                "configured": prompt["configured"],
                "effective": prompt["effective"],
                "source": prompt["source"],
            },
        }
        for key in ("batch_size", "max_wait_hours", "min_batch", "filter_min_score"):
            reading[key] = {
                "configured": resolved["overrides"].get(key),
                "effective": resolved["effective"][key],
                "source": resolved["sources"][key],
            }
        return {
            "reading": reading,
            "summary": {
                "prompt": persona,
                "effective_prompt": persona or global_summary,
                "prompt_source": summary_source,
                "schedules": group.schedules,
            },
        }

    async def _feedback_articles(
        self, group_id: Any, feedback: Any, limit: Any, offset: Any
    ) -> Dict[str, Any]:
        if type(group_id) is not int or group_id < 1:
            return {"success": False, "error": "group_id must be a positive integer"}
        if feedback not in ("liked", "disliked"):
            return {"success": False, "error": "feedback must be liked or disliked"}
        if type(limit) is not int or not 1 <= limit <= 100:
            return {"success": False, "error": "limit must be between 1 and 100"}
        if type(offset) is not int or offset < 0:
            return {"success": False, "error": "offset must be a non-negative integer"}

        feedback_value = 1 if feedback == "liked" else -1
        async with self.db._acquire() as conn:
            await conn.execute("BEGIN")
            group_rows = await conn.execute_fetchall(
                "SELECT id FROM groups WHERE id = ?", (group_id,)
            )
            if not group_rows:
                raise ValueError(f"Group {group_id} not found")

            # 显式反馈属于用户数据：不受评分过滤影响，图片分组同样可查询。
            where = (
                " FROM articles a JOIN subscriptions s ON s.id = a.subscription_id "
                "JOIN board_state bs ON bs.article_id = a.id "
                "LEFT JOIN reading_scores rs ON rs.article_id = a.id "
                "AND rs.group_id = s.source_group_id "
                "WHERE s.source_group_id = ? AND bs.feedback = ? "
                "AND s.visible_in_panel = 1 AND a.duplicate_of IS NULL"
            )
            total_rows = await conn.execute_fetchall(
                "SELECT COUNT(*)" + where, (group_id, feedback_value)
            )
            rows = await conn.execute_fetchall(
                "SELECT a.id, a.subscription_id, s.name AS subscription_name, a.title, "
                "a.link, a.author, a.published_at, a.fetched_at, "
                "rs.content_score, rs.interest_score, rs.total_score, rs.level, rs.reason " + where +
                " ORDER BY COALESCE(a.published_at, a.fetched_at) DESC, a.id DESC LIMIT ? OFFSET ?",
                (group_id, feedback_value, limit, offset),
            )
            await conn.commit()

        total = int(total_rows[0][0] or 0)
        articles = [
            {
                "id": int(row[0]),
                "subscription_id": int(row[1]),
                "subscription_name": row[2] or "",
                "title": row[3] or "",
                "link": row[4] or "",
                "author": row[5] or "",
                "published_at": row[6],
                "fetched_at": row[7],
                "content_score": row[8],
                "interest_score": row[9],
                "total_score": row[10],
                "level": row[11],
                "reason": row[12] or "",
                "feedback": feedback,
            }
            for row in rows
        ]
        next_offset = offset + len(articles)
        return {
            "success": True,
            "group_id": group_id,
            "feedback": feedback,
            "offset": offset,
            "limit": limit,
            "total": total,
            "next_offset": next_offset if next_offset < total else None,
            "count": len(articles),
            "articles": articles,
        }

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
                        "ai_filter_enabled": s.ai_filter_enabled,
                        "exclude_from_focus": s.exclude_from_focus,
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
                    "exclude_from_focus": sub.exclude_from_focus,
                    "enable_proxy": sub.enable_proxy,
                    "visible_in_panel": sub.visible_in_panel,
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
            if key in [
                "stop", "ai_summary_enabled", "ai_filter_enabled",
                "exclude_from_focus", "enable_proxy",
            ]:
                value = str(value).lower() in ("true", "1", "yes", "on")
            elif key in ["interval", "source_group_id", "max_image_number"]:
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
            panel = await self.db.get_board_config(f"group_in_all:{group.id}")
            return {
                "success": True,
                "group": {
                    "id": group.id,
                    "name": group.name,
                    "schedules": group.schedules,
                    "persona_prompt": group.persona_prompt,
                    # 图片分组只决定阅读入口；评分、偏好和焦点策略同样可配置。
                    "image": str(panel).lower() in ("0", "false"),
                    **await self._group_strategy(group),
                },
            }

        if action == "update":
            if not group_id:
                return {"success": False, "error": "group_id is required"}
            group = await self.db.get_group(group_id)
            if not group:
                return {"success": False, "error": f"Group {group_id} not found"}
            reading_keys = {
                "preference", "score_prompt", "reset",
                "batch_size", "max_wait_hours", "min_batch", "filter_min_score",
            }
            if any(key in kwargs for key in reading_keys):
                if any(key in kwargs for key in ("name", "schedules", "persona_prompt")):
                    return {
                        "success": False,
                        "error": "Update reading strategy separately from group settings",
                    }
                updates: Dict[str, Any] = {}
                if "preference" in kwargs:
                    preference = kwargs["preference"]
                    if not isinstance(preference, str) or len(preference) > 4000:
                        return {"success": False, "error": "preference must be a string (max 4000 characters)"}
                    updates["preference"] = preference
                if "score_prompt" in kwargs:
                    prompt = kwargs["score_prompt"]
                    if not isinstance(prompt, str) or len(prompt) > 8000:
                        return {"success": False, "error": "score_prompt must be a string (max 8000 characters)"}
                    updates["score_prompt"] = prompt
                for key in ("batch_size", "max_wait_hours", "min_batch", "filter_min_score"):
                    if key not in kwargs:
                        continue
                    value = kwargs[key]
                    low, high = READING_LIMITS[key]
                    if value is None:
                        updates[key] = None
                        continue
                    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                        return {
                            "success": False,
                            "error": f"{key} must be an integer between {low} and {high}",
                        }
                    updates[key] = int(value)
                reset = kwargs.get("reset") or []
                if not isinstance(reset, list):
                    return {"success": False, "error": "reset must be a list"}
                for key in reset:
                    if key not in reading_keys or key == "reset":
                        return {"success": False, "error": f"Cannot reset {key}"}
                    updates[key] = None if key != "preference" else ""
                if not updates:
                    return {"success": False, "error": "No reading strategy fields provided"}
                try:
                    config = await self.db.update_reading_group_strategy(group.id, updates)
                except ValueError as exc:
                    return {"success": False, "error": str(exc)}
                return {
                    "success": True,
                    "message": f"Group {group_id} reading strategy updated",
                    "reading": config,
                }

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

    async def _article_extras(self, article_ids: List[int]) -> Dict[int, Dict[str, Any]]:
        ids = [int(i) for i in article_ids if i is not None]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        async with self.db._acquire() as conn:
            rows = await conn.execute_fetchall(
                "SELECT a.id, rs.content_score, rs.interest_score, rs.total_score, "
                "rs.level, rs.reason, COALESCE(bs.feedback, 0) AS feedback "
                "FROM articles a JOIN subscriptions s ON s.id = a.subscription_id "
                "LEFT JOIN reading_scores rs ON rs.article_id = a.id "
                "AND rs.group_id = s.source_group_id "
                "LEFT JOIN board_state bs ON bs.article_id = a.id "
                f"WHERE a.id IN ({placeholders})",
                ids,
            )
        return {
            int(row[0]): {
                "content_score": row[1],
                "interest_score": row[2],
                "total_score": row[3],
                "level": row[4],
                "reason": row[5] or "",
                "feedback": int(row[6] or 0),
            }
            for row in rows
        }

    async def _filtered_articles(
        self, subscription_id: Optional[int], limit: int
    ) -> Dict[str, Any]:
        thresholds, fallback = await self.db.effective_filter_thresholds()
        clause, params = self.db.score_filter_clause(
            thresholds,
            fallback,
            group_expr="s.source_group_id",
            score_expr="rs.total_score",
            enabled_expr="s.ai_filter_enabled",
        )
        where = [
            "s.visible_in_panel = 1",
            "a.duplicate_of IS NULL",
            f"(COALESCE(a.ai_filter_result, 0) = 1 OR {clause})",
        ]
        args: List[Any] = list(params)
        if subscription_id:
            where.append("a.subscription_id = ?")
            args.append(int(subscription_id))
        args.append(max(1, min(int(limit), 200)))
        async with self.db._acquire() as conn:
            rows = await conn.execute_fetchall(
                "SELECT a.id, a.subscription_id, a.title, a.link, a.author, "
                "a.published_at, a.fetched_at, a.is_sent, a.ai_filter_result, "
                "s.source_group_id, s.name AS subscription_name, "
                "rs.content_score, rs.interest_score, rs.total_score, rs.level, rs.reason, "
                "COALESCE(bs.feedback, 0) AS feedback "
                "FROM articles a JOIN subscriptions s ON s.id = a.subscription_id "
                "LEFT JOIN reading_scores rs ON rs.article_id = a.id "
                "AND rs.group_id = s.source_group_id "
                "LEFT JOIN board_state bs ON bs.article_id = a.id "
                "WHERE " + " AND ".join(where) +
                " ORDER BY a.fetched_at DESC, a.id DESC LIMIT ?",
                args,
            )
            await conn.commit()
        articles = []
        for row in rows:
            group_id = int(row[9])
            threshold = thresholds.get(group_id, fallback)
            historical = int(row[8] or 0) == 1
            score_filtered = (
                not historical
                and row[13] is not None
                and int(row[13]) < threshold
            )
            articles.append(
                {
                    "id": int(row[0]),
                    "subscription_id": int(row[1]),
                    "subscription_name": row[10] or "",
                    "title": row[2] or "",
                    "link": row[3] or "",
                    "author": row[4] or "",
                    "published_at": row[5],
                    "fetched_at": row[6],
                    "is_sent": bool(row[7]),
                    "content_score": row[11],
                    "interest_score": row[12],
                    "total_score": row[13],
                    "level": row[14],
                    "reason": row[15] or "",
                    "feedback": int(row[16] or 0),
                    "filter_kind": "ai" if historical else ("score" if score_filtered else None),
                    "filter_threshold": threshold,
                }
            )
        return {
            "success": True,
            "filtered_only": True,
            "count": len(articles),
            "articles": articles,
        }

    async def handle_rss_articles(self, args: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        kwargs = {**(args or {}), **kwargs}
        group_id = kwargs.get("group_id")
        feedback = kwargs.get("feedback")
        if group_id is not None or feedback is not None or kwargs.get("offset") is not None:
            if group_id is None or feedback is None:
                return {
                    "success": False,
                    "error": "group_id and feedback are both required for feedback queries",
                }
            try:
                return await self._feedback_articles(
                    group_id,
                    feedback,
                    kwargs.get("limit", 20),
                    kwargs.get("offset", 0),
                )
            except ValueError as exc:
                return {"success": False, "error": str(exc)}

        sub_id = kwargs.get("subscription_id")
        limit = kwargs.get("limit", 20)
        unsent_only = kwargs.get("unsent_only", False)
        if kwargs.get("filtered_only"):
            return await self._filtered_articles(sub_id, limit)

        if unsent_only and sub_id:
            articles = await self.db.get_unsent_articles(sub_id)
        else:
            articles = await self.db.get_recent_articles(subscription_id=sub_id, limit=limit)
        extras = await self._article_extras([a.id for a in articles if a.id is not None])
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
                    **extras.get(a.id, {}),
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
