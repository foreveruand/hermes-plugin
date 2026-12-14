"""AIRSS 智能阅读：标题评分与「今日焦点」事件聚合。

只有用户在面板手动开启后才运行，由所属 profile 的 gateway/插件宿主调度；
前端不触发分析。标题评分使用 Hermes 辅助任务 ``auxiliary.airss_reading``，
焦点事件聚合与概况生成使用 ``auxiliary.airss_summary``；插件只保留攒批、
提示词、评分过滤与焦点参数。

约定：
  - 新文章立即进入阅读列表，评分等待不影响阅读、推送或每日总结；
  - 每批只送标题、来源、时间、ID、同组偏好和精简事件索引，不送正文；
  - 两维百分制：内容价值与个人兴趣，有偏好时 70/30 合成，无偏好只用内容价值；
  - 低分只影响「已过滤」与焦点候选，不在评分时改写阅读/推送状态；
  - 焦点先按分数确定入选事件，再为新增/有进展/概况失效的事件花正文额度写概况。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from .ailog import log_ai_request
from .config import AIRSSConfig
from .database import Database
from .reading_config import (
    DEFAULT_SCORE_PROMPT,
    GLOBAL_SCORE_PROMPT_KEY,
    GROUP_PREFIX,
    READING_DEFAULTS,
    READING_LIMITS,
    clamp_int,
    parse_group_config,
    resolve_group_params,
    resolve_score_prompt,
)
from .schema import reading_level

logger = logging.getLogger("airss")

AUX_TASK = "airss_reading"
SUMMARY_AUX_TASK = "airss_summary"
MODEL_STATE_KEY = "reading_model_state"
MODEL_RETRY_KEY = "reading_model_retry_at"
WORKER_SEEN_KEY = "reading_worker_seen_at"
FOCUS_LAST_PREFIX = "reading_focus_last:"
SCORES_VERSION_KEY = "reading_scores_version"

SCORE_SYSTEM_PROMPT = "你是资讯价值评估器。只输出指定 JSON，不解释。"
FOCUS_SYSTEM_PROMPT = "你是资讯编辑。只输出指定 JSON，不解释，不虚构。"

# 程序固定附加在用户可编辑评分标准之后；用户提示词不参与字符串模板格式化。
SCORE_PROGRAM_PROMPT = """请对每篇文章分别给出两个百分制分数：
1. content：内容价值。优先实际信息增量、一手经验、教程、资源发布、可验证的数据；
   闲聊、情绪水帖、标题党、纯转述、广告软文要明显降权。
2. interest：与「个人兴趣偏好」的相关程度。有偏好时必须给出，没有偏好时可以省略。
只依据标题、来源和时间判断，不要猜测正文内容。"""

SCORE_JSON_PROMPT = """只返回 JSON：{"scores":[{"id":整数,"content":0-100整数,"interest":0-100整数（设置本组偏好时必填，无偏好时可省略）,"reason":"不超过40字的依据"}]}
每篇文章恰好一项，不得新增或遗漏 id。"""

FOCUS_PROMPT = """把候选报道按「同一事件」聚合成今日焦点。要求：
- 同一事件跨来源合并；同一主体的不同事件分开；
- 若报道属于已有事件，复用该事件 id；只有实质新进展时 progress 才为 true，
  同一事件的新进展不要另建成新事件；
- 每篇候选最多归入一个事件；不得使用候选以外的 id；
- 事件按 value 降序，最多 {max_events} 个事件；
- value 取该事件内最高价值报道的分数；
- summary 用 50-100 字中文说明发生了什么，只依据标题，不虚构；

已有事件：
{events}

候选报道：
{candidates}

只返回 JSON：{{"events":[{{"id":已有事件id或null,"title":"事件标题","summary":"50-100字","value":0-100整数,"report_ids":[整数],"progress":false}}]}}"""

FOCUS_SUMMARY_PROMPT = """为下列事件写 50-100 字中文概况。只依据给定标题与正文摘录，
不补充未出现的事实，不评价立场，不使用「据悉」「可能」等模糊措辞。
每个事件只返回一条概况，event_id 原样返回（包括负数）。

事件与正文摘录：
{events}

只返回 JSON：{{"summaries":[{{"event_id":整数,"summary":"50-100字"}}]}}"""


class ReadingModelUnavailable(RuntimeError):
    """没有可用的辅助模型：保留待分析状态，等用户配置。"""


@dataclass
class ReadingSettings:
    enabled: bool = False
    batch_size: int = 100
    max_wait_hours: int = 6
    min_batch: int = 10
    filter_min_score: int = 0
    focus_min_score: int = 80
    focus_max_events: int = 10
    focus_max_reports: int = 3
    focus_report_chars: int = 1000
    focus_interval_minutes: int = 30
    claim_timeout_minutes: int = 10
    retry_backoff_minutes: int = 5
    max_attempts: int = 5
    first_enable_lookback_hours: int = 24
    preference: str = ""
    preference_version: int = 0
    score_prompt: str = DEFAULT_SCORE_PROMPT
    score_prompt_source: str = "default"
    filter_min_source: str = "global"
    filter_fallback: Optional[int] = None
    focus_fallback: Optional[int] = None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() not in ("", "0", "false", "off", "no")


def _strip_json(text: str) -> Any:
    normalized = (text or "").strip()
    if normalized.startswith("```"):
        normalized = normalized.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return json.loads(normalized)


def _int_value(value: Any, default: int, low: int, high: int) -> int:
    return clamp_int(value, default, low, high)


def combine_scores(
    content: int, interest: Optional[int], *, has_preference: bool
) -> int:
    """内容价值与个人兴趣合成：有偏好 70/30，无偏好只看内容价值。"""
    if not has_preference:
        return int(content)
    if interest is None:
        raise ValueError("interest is required when a group preference exists")
    return int(round(content * 0.7 + interest * 0.3))


def should_trigger(
    pending: int,
    oldest_iso: Optional[str],
    settings: ReadingSettings,
    now: Optional[datetime] = None,
) -> bool:
    """满批，或最早合格候选等待满 N 小时且达到最低数量。"""
    if pending <= 0:
        return False
    if pending >= settings.batch_size:
        return True
    if pending < settings.min_batch:
        return False
    oldest = _parse_iso(oldest_iso)
    if oldest is None:
        return False
    return (now or _now()) - oldest >= timedelta(hours=settings.max_wait_hours)


class ReadingService:
    def __init__(
        self,
        db: Database,
        config: AIRSSConfig,
        *,
        llm_facade: Optional[Any] = None,
        llm_caller: Optional[Callable] = None,
        aux_task: Optional[str] = None,
        summary_aux_task: Optional[str] = None,
    ):
        self.db = db
        self.config = config
        self.llm_facade = llm_facade
        self.llm_caller = llm_caller
        self.aux_task = aux_task or AUX_TASK
        self.summary_aux_task = summary_aux_task or SUMMARY_AUX_TASK

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------

    async def _global_params(self) -> Dict[str, int]:
        base = self.config.reading_config
        values: Dict[str, int] = {}
        for key, default in READING_DEFAULTS.items():
            fallback = clamp_int(base.get(key), default, *READING_LIMITS[key])
            raw = await self.db.get_board_config("reading_" + key)
            values[key] = _int_value(raw, fallback, *READING_LIMITS[key])
        return values

    async def settings(self, group_id: Optional[int] = None) -> ReadingSettings:
        global_params = await self._global_params()
        base_config = self.config.reading_config
        filter_fallback = clamp_int(
            base_config.get("filter_min_score"),
            READING_DEFAULTS["filter_min_score"],
            *READING_LIMITS["filter_min_score"],
        )
        focus_fallback = clamp_int(
            base_config.get("focus_min_score"),
            READING_DEFAULTS["focus_min_score"],
            *READING_LIMITS["focus_min_score"],
        )
        global_prompt = await self.db.get_board_config(GLOBAL_SCORE_PROMPT_KEY)
        result = ReadingSettings(
            enabled=_truthy(await self.db.get_board_config("reading_enabled")),
            batch_size=global_params["batch_size"],
            max_wait_hours=global_params["max_wait_hours"],
            min_batch=global_params["min_batch"],
            filter_min_score=global_params["filter_min_score"],
            focus_min_score=global_params["focus_min_score"],
            filter_fallback=filter_fallback,
            focus_fallback=focus_fallback,
            focus_max_events=global_params["focus_max_events"],
            focus_max_reports=global_params["focus_max_reports"],
            focus_report_chars=global_params["focus_report_chars"],
            focus_interval_minutes=clamp_int(
                self.config.reading_config.get("focus_interval_minutes", 30),
                30, 1, 1440,
            ),
            claim_timeout_minutes=clamp_int(
                self.config.reading_config.get("claim_timeout_minutes", 10),
                10, 1, 120,
            ),
            retry_backoff_minutes=clamp_int(
                self.config.reading_config.get("retry_backoff_minutes", 5),
                5, 1, 120,
            ),
            max_attempts=clamp_int(
                self.config.reading_config.get("max_attempts", 5), 5, 1, 20
            ),
            first_enable_lookback_hours=clamp_int(
                self.config.reading_config.get("first_enable_lookback_hours", 24),
                24, 1, 168,
            ),
        )
        if group_id is not None:
            raw = await self.db.get_board_config(GROUP_PREFIX + str(int(group_id)))
            group_config = parse_group_config(raw)
            resolved = resolve_group_params(global_params, group_config)
            result.batch_size = resolved["effective"]["batch_size"]
            result.max_wait_hours = resolved["effective"]["max_wait_hours"]
            result.min_batch = resolved["effective"]["min_batch"]
            result.filter_min_score = resolved["effective"]["filter_min_score"]
            result.filter_min_source = resolved["sources"]["filter_min_score"]
            prompt = resolve_score_prompt(group_config, global_prompt)
            result.score_prompt = prompt["effective"]
            result.score_prompt_source = prompt["source"]
            preference = group_config.get("preference")
            result.preference = preference.strip() if isinstance(preference, str) else ""
            result.preference_version = clamp_int(
                group_config.get("preference_version"), 0, 0, 2**31 - 1
            )
        else:
            # A group-less caller still sees the resolved global prompt/threshold.
            result.score_prompt = (
                str(global_prompt or "").strip() or DEFAULT_SCORE_PROMPT
            )
            result.score_prompt_source = (
                "global" if str(global_prompt or "").strip() else "default"
            )
        result.min_batch = min(result.min_batch, result.batch_size)
        return result

    async def enable(self) -> dict:
        """首次开启才写边界；重启不重算首启时间。"""
        now = _now()
        enabled = _truthy(await self.db.get_board_config("reading_enabled"))
        first = await self.db.get_board_config("reading_first_enabled_at")
        since = await self.db.get_board_config("reading_candidate_since")
        if not first:
            first = _iso(now)
            await self.db.set_board_config("reading_first_enabled_at", first)
        if not since:
            lookback = clamp_int(
                self.config.reading_config.get("first_enable_lookback_hours", 24),
                24, 1, 168,
            )
            since = _iso(now - timedelta(hours=lookback))
            await self.db.set_board_config("reading_candidate_since", since)
        if not enabled:
            await self.db.set_board_config("reading_enabled", "1")
        return {"enabled": True, "first_enabled_at": first, "candidate_since": since}

    async def disable(self) -> dict:
        await self.db.set_board_config("reading_enabled", "0")
        return {"enabled": False}

    async def enqueue(self) -> int:
        since = await self.db.get_board_config("reading_candidate_since")
        if not since:
            return 0
        timeout_minutes = clamp_int(
            self.config.reading_config.get("claim_timeout_minutes", 10), 10, 1, 120
        )
        await self.db.prune_reading_queue(
            claim_timeout=_iso(_now() - timedelta(minutes=timeout_minutes)),
        )
        return await self.db.enqueue_reading_candidates(
            since, eligible_at=_iso(_now())
        )

    # ------------------------------------------------------------------
    # 模型调用
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_text(result: Any) -> str:
        if isinstance(result, str):
            return result
        if isinstance(result, tuple) and result:
            return str(result[0] or "")
        text = getattr(result, "text", None)
        return str(text) if text is not None else str(result or "")

    async def _call_model(
        self,
        kind: str,
        prompt: str,
        *,
        system: str,
        group_id: int,
        article_count: int,
        task: Optional[str] = None,
    ) -> str:
        started = time.monotonic()
        provider = model = ""
        aux_task = task or self.aux_task
        try:
            if self.llm_facade and hasattr(self.llm_facade, "acomplete"):
                messages = [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ]
                output_budget = max(2048, min(50000, 1024 + max(0, article_count) * 96))
                kwargs: Dict[str, Any] = {
                    "messages": messages,
                    "max_tokens": output_budget,
                }
                kwargs["task"] = aux_task
                result = await self.llm_facade.acomplete(**kwargs)
                provider = str(getattr(result, "provider", "") or "")
                model = str(getattr(result, "model", "") or "")
                text = self._extract_text(result)
            elif self.llm_caller:
                result = await self.llm_caller(prompt=prompt, system_prompt=system)
                text = self._extract_text(result)
            else:
                raise ReadingModelUnavailable("没有可用的辅助模型")
        except ReadingModelUnavailable as exc:
            await log_ai_request(
                self.db, kind=kind, provider=provider, model=model, status="error",
                error=str(exc), duration_ms=int((time.monotonic() - started) * 1000),
                group_id=group_id, article_count=article_count,
                system_prompt=system, prompt=prompt,
            )
            raise
        except Exception as exc:
            await log_ai_request(
                self.db, kind=kind, provider=provider, model=model, status="error",
                error=str(exc), duration_ms=int((time.monotonic() - started) * 1000),
                group_id=group_id, article_count=article_count,
                system_prompt=system, prompt=prompt,
            )
            if self._model_unavailable(exc):
                raise ReadingModelUnavailable(str(exc)) from exc
            raise
        await log_ai_request(
            self.db, kind=kind, provider=provider, model=model, status="ok",
            duration_ms=int((time.monotonic() - started) * 1000),
            group_id=group_id, article_count=article_count,
            system_prompt=system, prompt=prompt, output=text,
        )
        return text

    @staticmethod
    def _model_unavailable(exc: Exception) -> bool:
        """Recognize routing/configuration failures without masking ordinary call errors."""
        name = type(exc).__name__.lower()
        if name in ("auxiliaryclientunavailable", "pluginllmtrusterror"):
            return True
        if any(token in name for token in ("modelunavailable", "providerunavailable", "noroute")):
            return True
        message = str(exc).lower()
        return any(
            marker in message
            for marker in (
                "no model configured",
                "model is not configured",
                "no model available",
                "model unavailable",
                "no provider available",
                "no llm provider configured",
                "provider is not configured",
                "no llm caller",
                "auxiliary task is not configured",
            )
        )

    async def _model_retry_blocked(self) -> bool:
        """Avoid probing an unavailable route on every scheduler tick or group."""
        retry_at = _parse_iso(await self.db.get_board_config(MODEL_RETRY_KEY))
        if retry_at is None:
            return False
        if _now() < retry_at:
            return True
        await self.db.set_board_config(MODEL_RETRY_KEY, "")
        return False

    async def _mark_model_unavailable(self) -> None:
        await self.db.set_board_config(MODEL_STATE_KEY, "unavailable")
        await self.db.set_board_config(
            MODEL_RETRY_KEY, _iso(_now() + timedelta(minutes=10))
        )

    # ------------------------------------------------------------------
    # 评分
    # ------------------------------------------------------------------

    @staticmethod
    def build_score_prompt(
        settings: ReadingSettings,
        events: List[dict],
        article_payload: List[dict],
    ) -> str:
        preference_block = (
            "个人兴趣偏好：\n" + settings.preference
            if settings.preference
            else "本组没有设置偏好：只评估内容价值，省略 interest。"
        )
        return "\n\n".join(
            [
                settings.score_prompt or DEFAULT_SCORE_PROMPT,
                SCORE_PROGRAM_PROMPT,
                preference_block,
                "近期事件索引（仅供参考，避免把旧闻当新进展）：\n"
                + json.dumps(
                    [
                        {"title": e["title"], "last": e["last_report_at"]}
                        for e in events[:20]
                    ],
                    ensure_ascii=False,
                ),
                "文章（id 必须原样返回）：\n"
                + json.dumps(article_payload, ensure_ascii=False),
                SCORE_JSON_PROMPT,
            ]
        )

    @staticmethod
    def parse_scores(
        text: str, expected_ids: List[int], *, has_preference: bool
    ) -> List[dict]:
        payload = _strip_json(text)
        if isinstance(payload, dict):
            payload = payload.get("scores")
        if not isinstance(payload, list):
            raise ValueError("评分结果不是数组")
        expected = set(int(i) for i in expected_ids)
        seen = set()
        results = []
        for item in payload:
            if not isinstance(item, dict):
                raise ValueError("评分项不是对象")
            article_id = item.get("id")
            content = item.get("content")
            interest = item.get("interest")
            if type(article_id) is not int or article_id not in expected or article_id in seen:
                raise ValueError("评分结果包含未知或重复的 id")
            if type(content) is not int or not 0 <= content <= 100:
                raise ValueError("content 必须是 0-100 整数")
            if interest is not None and (
                type(interest) is not int or not 0 <= interest <= 100
            ):
                raise ValueError("interest 必须是 0-100 整数")
            total = combine_scores(content, interest, has_preference=has_preference)
            seen.add(article_id)
            results.append(
                {
                    "id": article_id,
                    "content_score": content,
                    "interest_score": interest,
                    "total_score": total,
                    "level": reading_level(total),
                    "reason": str(item.get("reason") or "")[:120],
                }
            )
        if seen != expected:
            raise ValueError("评分结果没有覆盖全部文章")
        return results

    async def _eligible_claimed_ids(
        self, batch_id: str, group_id: int, ids: List[int]
    ) -> List[int]:
        """模型调用前复核：已读/已推送/历史过滤/换组的领取直接作废。"""
        if not ids:
            return []
        rows = await self.db.reading_claim_eligibility(
            ids,
            batch_id=batch_id,
            group_id=group_id,
        )
        eligible = [int(i) for i in rows]
        dropped = [i for i in ids if i not in set(eligible)]
        if dropped:
            await self.db.drop_reading_claims(batch_id, dropped)
        return eligible

    async def score_batch(
        self,
        group_id: int,
        settings: ReadingSettings,
        *,
        owner: str,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> int:
        if stop_check and stop_check():
            return 0
        now = _now()
        if not _truthy(await self.db.get_board_config("reading_enabled")):
            return 0
        if await self._model_retry_blocked():
            return 0
        batch_id = f"reading-{group_id}-{uuid.uuid4().hex}"
        rows = await self.db.claim_reading_batch(
            group_id,
            settings.batch_size,
            owner=owner,
            batch_id=batch_id,
            now=_iso(now),
            claim_timeout=_iso(now - timedelta(minutes=settings.claim_timeout_minutes)),
        )
        if not rows:
            return 0
        ids = [row["id"] for row in rows]
        eligible = await self._eligible_claimed_ids(batch_id, group_id, ids)
        if not eligible:
            return 0
        allowed = set(eligible)
        rows = [row for row in rows if row["id"] in allowed]
        oldest = min(
            (row.get("eligible_at") or "" for row in rows),
            default=None,
        )
        if not should_trigger(len(rows), oldest, settings, _now()):
            await self.db.defer_reading_batch(batch_id, [r["id"] for r in rows], _iso(_now()))
            return 0
        if not _truthy(await self.db.get_board_config("reading_enabled")):
            await self.db.defer_reading_batch(batch_id, [r["id"] for r in rows], _iso(_now()))
            return 0
        if stop_check and stop_check():
            await self.db.defer_reading_batch(batch_id, [r["id"] for r in rows], _iso(_now()))
            return 0

        events = await self.db.reading_recent_events(
            group_id,
            since=_iso(now - timedelta(hours=24)),
            eligible_only=True,
            filter_min_score=settings.filter_min_score,
            focus_min_score=settings.focus_min_score,
        )
        eligible = await self._eligible_claimed_ids(
            batch_id, group_id, [row["id"] for row in rows]
        )
        allowed = set(eligible)
        rows = [row for row in rows if row["id"] in allowed]
        if not rows:
            return 0
        oldest = min((row.get("eligible_at") or "" for row in rows), default=None)
        if not should_trigger(len(rows), oldest, settings, _now()):
            await self.db.defer_reading_batch(batch_id, [r["id"] for r in rows], _iso(_now()))
            return 0
        article_payload = [
            {
                "id": row["id"],
                "title": row["title"],
                "source": row["subscription_name"],
                "fetched_at": row["fetched_at"],
            }
            for row in rows
        ]
        prompt = self.build_score_prompt(settings, events, article_payload)
        try:
            text = await self._call_model(
                "reading_score",
                prompt,
                system=SCORE_SYSTEM_PROMPT,
                group_id=group_id,
                article_count=len(rows),
                task=self.aux_task,
            )
            scores = self.parse_scores(
                text, [r["id"] for r in rows], has_preference=bool(settings.preference)
            )
        except asyncio.CancelledError:
            await self.db.defer_reading_batch(
                batch_id, [r["id"] for r in rows], _iso(_now())
            )
            raise
        except ReadingModelUnavailable:
            await self.db.defer_reading_batch(
                batch_id, [r["id"] for r in rows], _iso(now + timedelta(minutes=10))
            )
            await self._mark_model_unavailable()
            return 0
        except Exception as exc:
            attempts = max((r["attempts"] for r in rows), default=0)
            backoff = min(
                settings.retry_backoff_minutes * (2 ** min(attempts, 4)),
                120,
            )
            await self.db.fail_reading_batch(
                batch_id,
                [r["id"] for r in rows],
                error=str(exc),
                next_attempt_at=_iso(now + timedelta(minutes=backoff)),
                max_attempts=settings.max_attempts,
            )
            await self.db.set_board_config(MODEL_STATE_KEY, "error")
            logger.warning("AIRSS reading score failed for group %s (%s)", group_id, type(exc).__name__)
            return 0

        scored_at = _iso(_now())
        for item in scores:
            item["group_id"] = group_id
            item["scored_at"] = scored_at
            item["preference_version"] = settings.preference_version
        written = await self.db.save_reading_scores(batch_id, scores)
        await self.db.set_board_config(MODEL_STATE_KEY, "ok")
        await self.db.set_board_config(MODEL_RETRY_KEY, "")
        return written

    # ------------------------------------------------------------------
    # 今日焦点
    # ------------------------------------------------------------------

    @staticmethod
    def parse_focus(
        text: str,
        candidate_ids: List[int],
        existing_ids: List[int],
        *,
        max_events: int,
    ) -> List[dict]:
        payload = _strip_json(text)
        if isinstance(payload, dict):
            payload = payload.get("events")
        if not isinstance(payload, list):
            raise ValueError("焦点结果不是数组")
        candidates = set(int(i) for i in candidate_ids)
        existing = set(int(i) for i in existing_ids)
        used_reports = set()
        used_events = set()
        events = []
        for item in payload:
            if not isinstance(item, dict):
                raise ValueError("事件不是对象")
            report_ids = item.get("report_ids")
            if not isinstance(report_ids, list) or not report_ids:
                raise ValueError("事件缺少报道 id")
            cleaned = []
            for raw in report_ids:
                if type(raw) is not int or raw not in candidates or raw in used_reports:
                    raise ValueError("事件包含未知或重复的报道 id")
                used_reports.add(raw)
                cleaned.append(raw)
            event_id = item.get("id")
            if event_id is not None:
                if type(event_id) is not int or event_id not in existing or event_id in used_events:
                    raise ValueError("事件引用了未知或重复的已有事件")
                used_events.add(event_id)
            value = item.get("value", item.get("score"))
            if type(value) is not int or not 0 <= value <= 100:
                raise ValueError("事件价值必须是 0-100 整数")
            progress = item.get("progress", False)
            if type(progress) is not bool:
                raise ValueError("progress 必须是布尔值")
            title = str(item.get("title") or "").strip()
            if not title:
                raise ValueError("事件缺少标题")
            events.append(
                {
                    "id": event_id,
                    "title": title[:200],
                    "summary": str(item.get("summary") or "").strip()[:400],
                    "score": value,
                    "report_ids": cleaned,
                    "progress": progress,
                }
            )
        if len(events) > max_events:
            raise ValueError("事件数量超过上限")
        return events

    async def _refine_summaries(
        self,
        group_id: int,
        settings: ReadingSettings,
        events: List[dict],
        bodies: Dict[int, List[dict]],
    ) -> None:
        needs = [
            event
            for event in events
            if event.get("id") is None or event.get("progress")
        ]
        if not needs:
            return
        payload = []
        by_key = {}
        for event in needs[: settings.focus_max_events]:
            report_ids = event.get("representative_ids") or event["report_ids"]
            report_ids = report_ids[: settings.focus_max_reports]
            reports = []
            for article_id in report_ids:
                for body in bodies.get(article_id, []):
                    reports.append(body)
            if not reports:
                continue
            # 新事件尚未入库，用负的报道 ID 作本次请求的唯一键，避免同名事件串写。
            event_key = event.get("id") or -event["report_ids"][0]
            by_key[event_key] = event
            payload.append(
                {
                    "event_id": event_key,
                    "title": event["title"],
                    "reports": reports,
                }
            )
        if not payload:
            return
        try:
            text = await self._call_model(
                "reading_focus",
                FOCUS_SUMMARY_PROMPT.format(
                    events=json.dumps(payload, ensure_ascii=False)
                ),
                system=FOCUS_SYSTEM_PROMPT,
                group_id=group_id,
                article_count=sum(len(p["reports"]) for p in payload),
                task=self.summary_aux_task,
            )
            data = _strip_json(text)
            summaries = data.get("summaries") if isinstance(data, dict) else None
            if not isinstance(summaries, list):
                return
            for item in summaries:
                if not isinstance(item, dict):
                    continue
                key = item.get("event_id")
                summary = str(item.get("summary") or "").strip()[:400]
                if type(key) is int and key in by_key and summary:
                    by_key.pop(key)["summary"] = summary
        except ReadingModelUnavailable:
            raise
        except Exception as exc:
            # 正文概况失败时保留标题概况，不虚构也不阻塞焦点写入。
            logger.warning(
                "AIRSS focus summary refinement failed for group %s (%s)",
                group_id,
                type(exc).__name__,
            )

    async def _regenerate_stale_summaries(
        self,
        group_id: int,
        settings: ReadingSettings,
        *,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Regenerate summaries invalidated by score filtering or exclusion."""
        if stop_check and stop_check():
            return
        since = _iso(_now() - timedelta(hours=24))
        snapshot = await self.db.reading_focus(
            [group_id],
            since=since,
            filter_min_scores={group_id: settings.filter_min_score},
            focus_min_score=settings.focus_min_score,
        )
        stale = [
            event for event in snapshot
            if event.get("summary_stale") and event.get("reports")
        ]
        if not stale:
            return
        payload = []
        selected: Dict[int, List[int]] = {}
        titles: Dict[int, str] = {}
        context_report_ids: Dict[int, List[int]] = {}
        summary_versions: Dict[int, int] = {}
        for event in stale[: settings.focus_max_events]:
            report_ids = [
                report["id"]
                for report in sorted(
                    event["reports"],
                    key=lambda report: (
                        report.get("total_score") or 0,
                        report.get("fetched_at") or "",
                        report["id"],
                    ),
                    reverse=True,
                )[: settings.focus_max_reports]
            ]
            if not report_ids:
                continue
            reports = []
            for article_id in report_ids:
                title = next(
                    (
                        report["title"]
                        for report in event["reports"]
                        if report["id"] == article_id
                    ),
                    "",
                )
                content = await self.db.get_article_content(article_id)
                reports.append(
                    {
                        "title": title,
                        "content": content[: settings.focus_report_chars],
                    }
                )
            event_id = int(event["id"])
            selected[event_id] = report_ids
            titles[event_id] = event["title"]
            context_report_ids[event_id] = [
                int(report["id"]) for report in event["reports"]
            ]
            summary_versions[event_id] = int(event["summary_version"])
            payload.append(
                {
                    "event_id": event_id,
                    "title": event["title"],
                    "reports": reports,
                }
            )
        if not payload:
            return
        text = await self._call_model(
            "reading_focus",
            FOCUS_SUMMARY_PROMPT.format(events=json.dumps(payload, ensure_ascii=False)),
            system=FOCUS_SYSTEM_PROMPT,
            group_id=group_id,
            article_count=sum(len(p["reports"]) for p in payload),
            task=self.summary_aux_task,
        )
        data = _strip_json(text)
        summaries = data.get("summaries") if isinstance(data, dict) else None
        if not isinstance(summaries, list):
            return
        for item in summaries:
            if not isinstance(item, dict):
                continue
            event_id = item.get("event_id")
            summary = str(item.get("summary") or "").strip()[:400]
            if type(event_id) is not int or not summary:
                continue
            report_ids = selected.get(event_id)
            if not report_ids:
                continue
            await self.db.update_reading_event_summary(
                group_id,
                event_id,
                summary,
                report_ids,
                title=titles.get(event_id, ""),
                filter_min_score=settings.filter_min_score,
                min_score=settings.focus_min_score,
                filter_fallback=(
                    settings.filter_fallback
                    if settings.filter_fallback is not None
                    else settings.filter_min_score
                ),
                focus_fallback=(
                    settings.focus_fallback
                    if settings.focus_fallback is not None
                    else settings.focus_min_score
                ),
                expected_summary_version=summary_versions.get(event_id),
                expected_context_report_ids=context_report_ids.get(event_id),
                context_since=since,
            )

    async def refresh_focus(
        self,
        group_id: int,
        settings: ReadingSettings,
        *,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> int:
        if stop_check and stop_check():
            return 0
        if await self._model_retry_blocked():
            return 0
        now = _now()
        since = _iso(now - timedelta(hours=24))
        # 先补写因排除焦点/评分过滤而失效的旧概况；不能用旧概况继续展示。
        try:
            await self._regenerate_stale_summaries(
                group_id, settings, stop_check=stop_check
            )
        except ReadingModelUnavailable:
            await self._mark_model_unavailable()
            return 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "AIRSS focus summary regeneration failed for group %s (%s)",
                group_id,
                type(exc).__name__,
            )
        candidates = await self.db.reading_focus_candidates(
            group_id,
            since=since,
            min_score=settings.focus_min_score,
            filter_min_score=settings.filter_min_score,
            limit=max(settings.focus_max_events * 4, 40),
        )
        existing = await self.db.reading_recent_events(
            group_id,
            since=since,
            eligible_only=True,
            filter_min_score=settings.filter_min_score,
            focus_min_score=settings.focus_min_score,
        )
        if not candidates:
            await self.db.set_board_config(FOCUS_LAST_PREFIX + str(group_id), _iso(now))
            return 0
        prompt = FOCUS_PROMPT.format(
            max_events=settings.focus_max_events,
            events=json.dumps(
                [
                    {
                        "id": e["id"],
                        "title": e["title"],
                        "summary": e["summary"],
                        "last_report_at": e["last_report_at"],
                    }
                    for e in existing
                ],
                ensure_ascii=False,
            ),
            candidates=json.dumps(
                [
                    {
                        "id": c["id"],
                        "title": c["title"],
                        "source": c["subscription_name"],
                        "also_reported_by": c.get("duplicate_sources") or [],
                        "fetched_at": c["fetched_at"],
                        "value": c["total_score"],
                    }
                    for c in candidates
                ],
                ensure_ascii=False,
            ),
        )
        if stop_check and stop_check():
            return 0
        try:
            text = await self._call_model(
                "reading_focus",
                prompt,
                system=FOCUS_SYSTEM_PROMPT,
                group_id=group_id,
                article_count=len(candidates),
                task=self.summary_aux_task,
            )
            events = self.parse_focus(
                text,
                [c["id"] for c in candidates],
                [e["id"] for e in existing],
                max_events=settings.focus_max_events,
            )
        except ReadingModelUnavailable:
            await self._mark_model_unavailable()
            return 0
        except Exception as exc:
            await self.db.set_board_config(MODEL_STATE_KEY, "error")
            await self.db.set_board_config(FOCUS_LAST_PREFIX + str(group_id), _iso(_now()))
            logger.warning("AIRSS focus failed for group %s (%s)", group_id, type(exc).__name__)
            return 0

        # 先确定入选事件，再为新增/有进展的事件花正文额度。
        candidate_by_id = {c["id"]: c for c in candidates}
        for event in events:
            # 事件价值由程序按成员报道最高分确定，不信任模型给出的任意值。
            event["score"] = max(
                candidate_by_id[article_id]["total_score"]
                for article_id in event["report_ids"]
            )
            extra = set()
            for article_id in event["report_ids"]:
                extra.update(candidate_by_id.get(article_id, {}).get("duplicate_sources") or [])
            if extra:
                event["sources_json"] = json.dumps(sorted(extra), ensure_ascii=False)
        # 跨批次按展板的 (最高分、最新抓取时间、事件 ID) 排名。未进榜的
        # 事件保留标题概况与关联，避免下次调度又对同一批报道做聚合。
        ranks = {e["id"]: (e["score"], e["last_report_at"], e["id"]) for e in existing}
        next_id = max(ranks, default=0) + 1
        updates = {}
        for event in events:
            event_id = event["id"]
            if event_id is None:
                event_id = next_id
                next_id += 1
            previous_score, previous_time, _ = ranks.get(event_id, (0, "", event_id))
            latest = max(candidate_by_id[i]["fetched_at"] for i in event["report_ids"])
            ranks[event_id] = (max(previous_score, event["score"]), max(previous_time, latest), event_id)
            updates[event_id] = event
        top = sorted(ranks, key=ranks.get, reverse=True)[:settings.focus_max_events]
        selected = [updates[key] for key in top if key in updates]
        bodies: Dict[int, List[dict]] = {}
        for event in selected:
            # 没有新增/实质进展的旧事件不读取正文；未入选的候选更不会消耗正文预算。
            if event.get("id") is not None and not event.get("progress"):
                continue
            representative_ids = sorted(
                event["report_ids"],
                key=lambda article_id: (
                    -candidate_by_id[article_id]["total_score"],
                    candidate_by_id[article_id]["fetched_at"],
                    article_id,
                ),
            )[: settings.focus_max_reports]
            event["representative_ids"] = representative_ids
            for article_id in representative_ids:
                if article_id in bodies:
                    continue
                content = await self.db.get_article_content(article_id)
                if content:
                    bodies[article_id] = [
                        {
                            "title": candidate_by_id[article_id]["title"],
                            "content": content[: settings.focus_report_chars],
                        }
                    ]
        if stop_check and stop_check():
            return 0
        summary_unavailable = False
        try:
            await self._refine_summaries(group_id, settings, selected, bodies)
        except ReadingModelUnavailable:
            # The clustering response already contains a title-only summary;
            # save that usable result, but cool down before another model probe.
            await self._mark_model_unavailable()
            summary_unavailable = True
        saved = await self.db.save_reading_focus(
            group_id,
            events,
            filter_min_score=settings.filter_min_score,
            min_score=settings.focus_min_score,
            filter_fallback=(
                settings.filter_fallback
                if settings.filter_fallback is not None
                else settings.filter_min_score
            ),
            focus_fallback=(
                settings.focus_fallback
                if settings.focus_fallback is not None
                else settings.focus_min_score
            ),
            expected_existing_context=existing,
            expected_candidates=candidates,
            context_since=since,
            candidate_limit=max(settings.focus_max_events * 4, 40),
            expected_event_versions={
                int(event["id"]): int(event["summary_version"])
                for event in existing
            },
            require_all_reports=True,
        )
        await self.db.set_board_config(FOCUS_LAST_PREFIX + str(group_id), _iso(_now()))
        if not summary_unavailable:
            await self.db.set_board_config(MODEL_STATE_KEY, "ok")
            await self.db.set_board_config(MODEL_RETRY_KEY, "")
        return saved

    # ------------------------------------------------------------------
    # 调度入口
    # ------------------------------------------------------------------

    async def run_pending(
        self, *, owner: str, stop_check: Optional[Callable[[], bool]] = None
    ) -> int:
        """一次调度：入队 → 按组判断攒批 → 评分 → 焦点。由 gateway worker 调用。"""
        enabled = _truthy(await self.db.get_board_config("reading_enabled"))
        if not enabled:
            return 0
        await self.db.set_board_config(WORKER_SEEN_KEY, _iso(_now()))
        await self.enqueue()
        if await self._model_retry_blocked():
            return 0
        now = _now()
        stats = {
            row["group_id"]: row
            for row in await self.db.reading_group_stats(_iso(now))
        }
        groups = await self.db.get_all_groups()
        scored = 0
        for group in groups:
            if group.id is None:
                continue
            if await self._model_retry_blocked():
                break
            if stop_check and stop_check():
                break
            settings = await self.settings(group.id)
            row = stats.get(group.id) or {"pending": 0, "oldest": None}
            if should_trigger(int(row["pending"]), row["oldest"], settings, now):
                written = await self.score_batch(
                    group.id, settings, owner=owner, stop_check=stop_check
                )
                scored += written
                if written:
                    await self.refresh_focus(group.id, settings, stop_check=stop_check)
                    continue
            # 没有新批次时，也按间隔刷新焦点（24 小时窗口滚动）。
            last = _parse_iso(
                await self.db.get_board_config(FOCUS_LAST_PREFIX + str(group.id))
            )
            if last is None or now - last >= timedelta(minutes=settings.focus_interval_minutes):
                await self.refresh_focus(group.id, settings, stop_check=stop_check)
        return scored
