"""AI topic duplicate filter for AIRSS.

模型 / provider / 思考等级统一由 Hermes 的 auxiliary.airss_filter 决定；
插件只保留过滤自身的参数：展板 board_config 里的参考文章数、批量大小与提示词。

两条路由由 Hermes 辅助任务的路由决定：
  - provider 为 typesafe-jev / jev：走 Jev 决策模型（凭据复用 jev-approvals）；
  - 其他 provider：走 chat 模型（Hermes 负责鉴权、模型与 reasoning_effort）。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

import aiohttp

from .ailog import log_ai_request
from .config import AIRSSConfig
from .database import Database
from .jev import resolve_jev_settings
from .models import RSSArticle

logger = logging.getLogger("airss")

DEFAULT_FILTER_PROMPT = (
    "判断当前 RSS 文章是否与已有文章标题表达同一事件、同一新闻或高度重复主题。\n"
    "同一主体但不同事件，以及同一事件的实质性新进展，都不算重复。\n"
    "逐项判断每篇当前文章是否与任一已有文章重复。返回项的 id 必须是当前文章的 id，"
    "绝不能使用已有文章的 id。每篇当前文章恰好返回一项。\n"
    '只返回 JSON 数组，每项必须是 {"id": 当前文章 ID, "duplicate": 布尔值}，不要解释。'
)
DEFAULT_FILTER_SYSTEM_PROMPT = "你是 RSS 新闻主题去重分类器。只输出指定 JSON。"

# Hermes 辅助任务槽：模型 / 思考等级 / 超时统一在 auxiliary.airss_filter 配置。
AUX_TASK = "airss_filter"
JEV_PROVIDERS = {"typesafe-jev", "jev"}


def _aux_task_route(task: str) -> Dict[str, str]:
    """读 Hermes 的 auxiliary.<task> 路由（读不到按 chat 模型处理）。"""
    block: Any = {}
    try:
        from hermes_cli.config import load_config_readonly

        cfg = load_config_readonly() or {}
        block = ((cfg.get("auxiliary") or {}).get(task) or {}) if task else {}
    except Exception:
        block = {}
    if not isinstance(block, dict):
        block = {}
    return {
        "provider": str(block.get("provider") or "").strip().lower(),
        "model": str(block.get("model") or "").strip(),
        "base_url": str(block.get("base_url") or "").strip(),
    }


class AIFilterService:
    """Detect duplicate news topics using Generative LLM or Jev decisions."""

    def __init__(
        self,
        db: Database,
        config: AIRSSConfig,
        llm_caller: Optional[Callable] = None,
        llm_facade: Optional[Any] = None,
        profile_dir: Optional[Path] = None,
        aux_task: Optional[str] = None,
    ):
        self.db = db
        self.config = config
        self.llm_caller = llm_caller
        self.llm_facade = llm_facade
        self.profile_dir = profile_dir
        # Hermes 辅助任务槽名（如 airss_filter）：思考等级由 auxiliary.<task> 决定。
        self.aux_task = aux_task

    # ------------------------------------------------------------------
    # 全局设置（board_config 优先，ai_config 兜底）
    # ------------------------------------------------------------------

    async def _board_setting(self, key: str) -> str:
        try:
            value = await self.db.get_board_config(key)
        except Exception:
            return ""
        return str(value or "").strip()

    async def _effective_settings(self) -> Dict[str, Any]:
        ai = self.config.ai_config

        # 模型选择统一由 Hermes auxiliary.<airss_filter> 决定：
        # provider=typesafe-jev/jev 时走 Jev 决策接口，其余走 chat 模型。
        route = _aux_task_route(self.aux_task or AUX_TASK)
        model_type = "jev" if route["provider"] in JEV_PROVIDERS else "generative"
        model = route["model"] if model_type == "jev" else ""

        prompt = await self._board_setting("ai_filter_prompt")
        if not prompt:
            prompt = str(ai.get("ai_filter_prompt") or "").strip()

        ref_count = 0
        raw_ref = await self._board_setting("ai_filter_ref_count")
        for candidate in (raw_ref, ai.get("ai_filter_ref_count")):
            try:
                ref_count = int(candidate) if candidate not in (None, "") else 0
            except (TypeError, ValueError):
                ref_count = 0
            if ref_count > 0:
                break
        if ref_count <= 0:
            ref_count = 50

        batch_size = 0
        raw_batch = await self._board_setting("ai_filter_batch_size")
        for candidate in (raw_batch, ai.get("ai_filter_batch_size")):
            try:
                batch_size = int(candidate) if candidate not in (None, "") else 0
            except (TypeError, ValueError):
                batch_size = 0
            if batch_size > 0:
                break
        batch_size = max(0, min(batch_size, 500))

        return {
            "model_type": model_type,
            "model": model,
            "base_url": route["base_url"],
            "prompt": prompt,
            "ref_count": ref_count,
            "batch_size": batch_size,
        }

    # ------------------------------------------------------------------
    # 结果解析
    # ------------------------------------------------------------------

    @staticmethod
    def parse_generative_duplicate_results(
        text: str, article_ids: Set[int]
    ) -> Optional[Dict[int, bool]]:
        normalized = (text or "").strip()
        if normalized.startswith("```"):
            normalized = normalized.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            payload = json.loads(normalized)
        except json.JSONDecodeError:
            return None

        if isinstance(payload, dict):
            payload = payload.get("results")
        if not isinstance(payload, list):
            return None

        results: Dict[int, bool] = {}
        for item in payload:
            if not isinstance(item, dict):
                return None
            article_id = item.get("id")
            duplicate = item.get("duplicate")
            if (
                not isinstance(article_id, int)
                or article_id not in article_ids
                or not isinstance(duplicate, bool)
            ):
                return None
            results[article_id] = duplicate
        return results

    @staticmethod
    def _extract_text(result: Any) -> str:
        if isinstance(result, str):
            return result
        if isinstance(result, tuple) and result:
            return str(result[0] or "")
        text = getattr(result, "text", None)
        return str(text) if text is not None else str(result or "")

    # ------------------------------------------------------------------
    # Jev 决策模型
    # ------------------------------------------------------------------

    async def get_decision_model_duplicate_results(
        self,
        current_articles: List[dict],
        candidate_articles: List[dict],
        model_override: str = "",
        base_url_override: str = "",
        log_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[int, bool]:
        started = time.monotonic()
        ai_config = self.config.ai_config
        jev = resolve_jev_settings(
            ai_config,
            profile_dir=self.profile_dir,
            model_override=model_override,
            base_url_override=base_url_override,
        )
        url = jev["endpoint"]
        api_key = jev["api_key"]
        model = jev["model"]
        threshold = float(ai_config.get("ai_filter_decision_threshold", 0.5) or 0.5)
        log_meta = log_meta or {}
        state_text = json.dumps(
            {"当前文章": current_articles, "已有文章": candidate_articles},
            ensure_ascii=False,
        )

        if not url or not api_key or not model:
            await log_ai_request(
                self.db,
                kind="filter",
                provider="typesafe-jev",
                model=model or "",
                status="error",
                error="Jev 凭据或模型未配置",
                duration_ms=int((time.monotonic() - started) * 1000),
                prompt=state_text,
                **log_meta,
            )
            raise ValueError(
                "Jev 需要 jev-approvals 的 OPENROUTER_API_KEY/TYPESAFE_API_KEY 与模型名"
            )

        questions = {
            f"q_{article['id']}": {
                "type": "noul",
                "instructions": (
                    f"当前文章《{article['title']}》是否与任一已有文章表达同一事件、同一新闻或高度重复主题？"
                    "同一主体但不同事件，以及同一事件的实质性新进展，都算不重复。"
                ),
                "criteria": {
                    "true": "与任一已有文章重复",
                    "false": "不与任何已有文章重复",
                },
            }
            for article in current_articles
        }
        payload = {"model": model, "state": state_text, "questions": questions}
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url, json=payload, headers=headers,
                    timeout=aiohttp.ClientTimeout(total=60),
                ) as response:
                    if response.status != 200:
                        raise ValueError(
                            f"Decision model API returned status {response.status}"
                        )
                    data = await response.json()
        except Exception as exc:
            await log_ai_request(
                self.db,
                kind="filter",
                provider=jev.get("host") or "typesafe-jev",
                model=model,
                status="error",
                error=str(exc),
                duration_ms=int((time.monotonic() - started) * 1000),
                prompt=state_text,
                **log_meta,
            )
            raise

        answers = data.get("answers")
        if not isinstance(answers, dict):
            await log_ai_request(
                self.db,
                kind="filter",
                provider=jev.get("host") or "typesafe-jev",
                model=model,
                status="error",
                error="响应缺少 answers",
                duration_ms=int((time.monotonic() - started) * 1000),
                prompt=state_text,
                output=json.dumps(data, ensure_ascii=False),
                **log_meta,
            )
            raise ValueError("Decision model response is missing answers")

        results: Dict[int, bool] = {}
        for article in current_articles:
            answer = answers.get(f"q_{article['id']}")
            noul = answer.get("noul") if isinstance(answer, dict) else None
            if not isinstance(noul, (int, float)) or isinstance(noul, bool):
                raise ValueError("Decision model response is missing valid per-article answers")
            results[article["id"]] = float(noul) >= threshold

        await log_ai_request(
            self.db,
            kind="filter",
            provider=jev.get("host") or "typesafe-jev",
            model=model,
            status="ok",
            duration_ms=int((time.monotonic() - started) * 1000),
            prompt=state_text,
            output=json.dumps(data, ensure_ascii=False),
            duplicate_count=sum(1 for v in results.values() if v),
            **log_meta,
        )
        return results

    # ------------------------------------------------------------------
    # Generative 模型：模型 / provider / 思考等级全部交给 Hermes 辅助任务槽
    # ------------------------------------------------------------------

    async def _call_generative(
        self, prompt: str, system_prompt: str
    ) -> tuple[str, str, str]:
        """返回 (文本, 实际 provider, 实际 model) 供日志记录。"""
        if self.llm_facade and hasattr(self.llm_facade, "acomplete"):
            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})
            call_kwargs: Dict[str, Any] = {
                "messages": messages,
                "max_tokens": 2048,
            }
            if self.aux_task:
                # 模型、provider、思考等级与超时统一由 auxiliary.<task> 决定。
                call_kwargs["task"] = self.aux_task
            else:
                call_kwargs["timeout"] = 120.0
            result = await self.llm_facade.acomplete(**call_kwargs)
            return (
                self._extract_text(result),
                str(getattr(result, "provider", "") or ""),
                str(getattr(result, "model", "") or ""),
            )

        if self.llm_caller:
            result = await self.llm_caller(prompt=prompt, system_prompt=system_prompt)
            return self._extract_text(result), "", ""

        raise RuntimeError("No LLM caller or facade configured for generative filter")

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------

    async def filter_duplicate_articles(
        self,
        articles: List[RSSArticle],
        group_id: Optional[int] = None,
        subscription_prompt: Optional[str] = None,
        ref_count: Optional[int] = None,
        subscription_id: Optional[int] = None,
    ) -> Set[int]:
        articles_by_id = {
            article.id: article
            for article in articles
            if article.id is not None and (article.title or "").strip()
        }
        if not articles_by_id:
            return set()

        cached_results = await self.db.get_article_ai_filter_results(list(articles_by_id))
        pending_articles = [
            article for aid, article in articles_by_id.items() if aid not in cached_results
        ]
        if not pending_articles:
            return {aid for aid, is_dup in cached_results.items() if is_dup}

        settings = await self._effective_settings()
        limit = int(ref_count or 0) or settings["ref_count"]

        pending_ids = set(articles_by_id) - set(cached_results)
        exclude_ids = list(articles_by_id)
        if group_id:
            candidates = await self.db.get_group_ai_filter_candidates(
                int(group_id), exclude_article_ids=exclude_ids, limit=limit
            )
        else:
            recent_minutes = int(
                self.config.ai_config.get("ai_filter_recent_minutes", 30) or 30
            )
            candidates = await self.db.get_recent_ai_filter_candidates(
                recent_minutes, exclude_article_ids=exclude_ids, limit=limit
            )
        if not candidates:
            await self.db.set_article_ai_filter_results(dict.fromkeys(pending_ids, False))
            return {aid for aid, is_dup in cached_results.items() if is_dup}

        current_payload = [{"id": a.id, "title": (a.title or "").strip()} for a in pending_articles]
        candidate_payload = [{"id": cid, "title": ctitle} for cid, ctitle in candidates]

        # 过滤提示词：全局默认 + 全局自定义（订阅源个性化在下面按批追加）。
        global_prompt = settings["prompt"] or DEFAULT_FILTER_PROMPT
        sub_prompt = (subscription_prompt or "").strip()

        # 待判断文章按批切分：参考文章固定为同一组，因此批内/批间都不会
        # 互相成为参照，A、B 同时重复时不会被彼此屏蔽。
        batch_size = int(settings["batch_size"] or 0)
        if batch_size > 0:
            chunks = [
                pending_articles[i : i + batch_size]
                for i in range(0, len(pending_articles), batch_size)
            ]
        else:
            chunks = [pending_articles]

        results: Dict[int, bool] = {}
        for batch_index, chunk in enumerate(chunks, 1):
            chunk_ids = {a.id for a in chunk if a.id is not None}
            if not chunk_ids:
                continue
            chunk_payload = [{"id": a.id, "title": (a.title or "").strip()} for a in chunk]
            log_meta: Dict[str, Any] = {
                "group_id": int(group_id) if group_id else None,
                "subscription_id": int(subscription_id) if subscription_id else None,
                "batch_index": batch_index if len(chunks) > 1 else None,
                "article_count": len(chunk_ids),
            }
            try:
                if settings["model_type"] == "jev":
                    chunk_results = await self.get_decision_model_duplicate_results(
                        chunk_payload,
                        candidate_payload,
                        model_override=settings["model"],
                        base_url_override=settings.get("base_url", ""),
                        log_meta=log_meta,
                    )
                else:
                    prompt_parts = [global_prompt]
                    if sub_prompt:
                        prompt_parts.append("【本条订阅源的特殊要求】\n" + sub_prompt)
                    prompt = (
                        "\n\n".join(prompt_parts)
                        + "\n\n"
                        + f"当前文章：{json.dumps(chunk_payload, ensure_ascii=False)}\n"
                        + f"已有文章：{json.dumps(candidate_payload, ensure_ascii=False)}"
                    )
                    system_prompt = DEFAULT_FILTER_SYSTEM_PROMPT
                    started = time.monotonic()
                    raw_response = ""
                    actual_provider, actual_model = "", ""
                    try:
                        raw_response, actual_provider, actual_model = await self._call_generative(
                            prompt, system_prompt
                        )
                        parsed = self.parse_generative_duplicate_results(
                            raw_response, chunk_ids
                        )
                        if parsed is None:
                            raise ValueError("AI duplicate filter returned invalid output")
                        chunk_results = parsed
                        await log_ai_request(
                            self.db,
                            kind="filter",
                            provider=actual_provider,
                            model=actual_model,
                            status="ok",
                            duration_ms=int((time.monotonic() - started) * 1000),
                            system_prompt=system_prompt,
                            prompt=prompt,
                            output=raw_response,
                            duplicate_count=sum(1 for v in parsed.values() if v),
                            **log_meta,
                        )
                    except Exception as exc:
                        await log_ai_request(
                            self.db,
                            kind="filter",
                            provider=actual_provider,
                            model=actual_model,
                            status="error",
                            error=str(exc),
                            duration_ms=int((time.monotonic() - started) * 1000),
                            system_prompt=system_prompt,
                            prompt=prompt,
                            output=raw_response,
                            **log_meta,
                        )
                        raise
            except Exception as exc:
                logger.warning(f"AI duplicate filter failed for articles {chunk_ids}: {exc}")
                # Fail open: default to False
                chunk_results = {aid: False for aid in chunk_ids}

            for aid in chunk_ids:
                results[aid] = bool(chunk_results.get(aid, False))

        # Ensure all pending articles have an entry
        results = {aid: results.get(aid, False) for aid in pending_ids}
        await self.db.set_article_ai_filter_results(results)
        cached_results.update(results)

        return {aid for aid, is_dup in cached_results.items() if is_dup}
