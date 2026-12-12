"""AI topic duplicate filter for AIRSS.

对同一订阅源内的文章做主题去重：当前文章与同订阅源的近期文章、以及本批
排在前面的文章比较。跨订阅源的重复在入库时由 dedupe.py 的确定性判重处理。

模型 / provider / 思考等级统一由 Hermes 的 auxiliary.airss_filter 决定；
插件只保留过滤自身的参数：展板 board_config 里的参考文章数、批量大小与提示词。

两条路由由 Hermes 辅助任务的路由决定：
  - provider 为 typesafe-jev / jev：走 Jev 决策模型（凭据复用 jev-approvals）；
  - 其他 provider：走 chat 模型（Hermes 负责鉴权、模型与 reasoning_effort）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

import aiohttp

from .ailog import log_ai_request
from .config import AIRSSConfig
from .database import Database
from .jev import resolve_jev_settings
from .models import RSSArticle
from .process_lock import ProcessLock
from .schema import batch_size

logger = logging.getLogger("airss")

DEFAULT_FILTER_PROMPT = (
    "判断每篇当前文章是否需要过滤。\n"
    "需要过滤 = 与已有文章，或与当前批次中排在前面的当前文章重复，或明确命中附加过滤规则。\n"
    "当前文章按给定顺序排列；每篇只与已有文章和排在前面的当前文章比较，不要与排在后面的当前文章比较，"
    "由后面那篇负责判重，这样同一批重复只保留最前面一篇。\n"
    "同一主体但不同事件，以及同一事件的实质性新进展，都不算重复。\n"
    "逐项判断每篇当前文章是否需要过滤。返回项的 id 必须是当前文章的 id，绝不能使用已有文章的 id。"
    "每篇当前文章恰好返回一项。\n"
    '只返回 JSON 数组，每项必须是 {"id": 当前文章 ID, "duplicate": 布尔值}；'
    "true 表示需要过滤，false 表示保留，不要解释。"
)
DEFAULT_FILTER_SYSTEM_PROMPT = "你是 RSS 内容过滤器。只输出指定 JSON。"
INTRA_BATCH_NOTE = (
    "【批次内去重】当前文章按给定顺序排列；每篇只与已有文章及排在前面的当前文章比较，"
    "不要与排在后面的当前文章比较。这样同一批重复只保留最前面一篇。"
)
ADDITIONAL_FILTER_NOTE = (
    "【附加过滤要求】如果文章没有与已有文章或前面的当前文章重复，但明确命中上面的附加过滤要求，"
    "也把 duplicate 判为 true（表示需要过滤）；规则没有明确覆盖时保持 false。"
)
DEFAULT_JEV_FILTER_INSTRUCTIONS = (
    "当前文章《{title}》序号 {index}。是否需要过滤？"
    "按 state 中的过滤规则判断；不需要过滤时判 false。"
)
JEV_DUPLICATE_RULE = (
    "与任一已有文章，或与序号小于当前文章的当前文章，表达同一事件、同一新闻或高度重复主题。"
    "同一主体但不同事件、同一事件的实质性新进展不算重复。"
    "序号 1 没有更早的当前文章，不能因为重复判 true。"
)

# Hermes 辅助任务槽：模型 / 思考等级 / 超时统一在 auxiliary.airss_filter 配置。
AUX_TASK = "airss_filter"
JEV_PROVIDERS = {"typesafe-jev", "jev"}


def _normalize_title(title: str) -> str:
    """标题归一化，仅用于同批次完全相同标题的去重。

    去掉空白、标点和大小写差异，让“标题：xxx”和“标题: xxx”这类
    只差排版的文章也能被确定性去重。
    """
    return re.sub(r"[\W_]+", "", (title or "").casefold())


def _split_exact_title_duplicates(
    articles: List[RSSArticle],
) -> tuple[List[RSSArticle], Set[int]]:
    """同一批次内标题完全相同的文章只保留第一篇，其余直接标记为过滤。

    语义重复仍由模型判断；这里只是给完全相同的标题一个确定性的兜底，
    避免两篇一模一样的最新文章都被发出去。
    """
    seen: Set[str] = set()
    kept: List[RSSArticle] = []
    duplicates: Set[int] = set()
    for article in articles:
        if article.id is None:
            kept.append(article)
            continue
        key = _normalize_title(article.title or "")
        if key and key in seen:
            duplicates.add(article.id)
            continue
        if key:
            seen.add(key)
        kept.append(article)
    return kept, duplicates


def build_jev_questions(
    current_articles: List[dict],
) -> Dict[str, Dict[str, Any]]:
    """每篇文章只问一个问题：是否需要过滤。

    重复和附加规则的区别放在 state 的「过滤规则」里，模型只需要回答
    true/false，不再分别回答重复和规则两个问题。
    """
    questions: Dict[str, Dict[str, Any]] = {}
    for index, article in enumerate(current_articles, 1):
        article_id = article["id"]
        article_index = article.get("index", index)
        title = (article.get("title") or "").strip()
        questions[f"q_{article_id}"] = {
            "type": "noul",
            "instructions": DEFAULT_JEV_FILTER_INSTRUCTIONS.format(
                title=title, index=article_index
            ),
            "criteria": {
                "true": "需要过滤（命中 state 中的任一过滤规则）",
                "false": "不需要过滤",
            },
        }
    return questions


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

    async def effective_batch_size(self) -> int:
        # An explicit 0 on the board means unlimited, not a missing override.
        raw = await self._board_setting("ai_filter_batch_size")
        return batch_size(raw or self.config.ai_config.get("ai_filter_batch_size"))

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

        return {
            "model_type": model_type,
            "model": model,
            "base_url": route["base_url"],
            "prompt": prompt,
            "ref_count": ref_count,
            "batch_size": await self.effective_batch_size(),
        }

    # ------------------------------------------------------------------
    # 结果解析
    # ------------------------------------------------------------------

    @staticmethod
    def parse_generative_duplicate_results(
        text: str, article_ids: Set[int], *, strict: bool = False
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
                type(article_id) is not int
                or article_id not in article_ids
                or not isinstance(duplicate, bool)
                or (strict and article_id in results)
            ):
                return None
            results[article_id] = duplicate
        if strict and set(results) != article_ids:
            return None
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
        filter_prompt: str = "",
        log_meta: Optional[Dict[str, Any]] = None,
        strict: bool = False,
    ) -> Dict[int, bool]:
        started = time.monotonic()
        ai_config = self.config.ai_config
        filter_prompt = (filter_prompt or "").strip()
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
        ordered_articles = []
        for index, article in enumerate(current_articles, 1):
            item = dict(article)
            item["index"] = index
            ordered_articles.append(item)
        state_text = json.dumps(
            {
                "过滤规则": {
                    "重复": JEV_DUPLICATE_RULE,
                    "附加": filter_prompt or "（无）",
                },
                "当前文章（按序号排列，序号越小越早）": ordered_articles,
                "已有文章": candidate_articles,
            },
            ensure_ascii=False,
        )
        jev_system_prompt = (
            f"附加过滤规则：\n{filter_prompt}" if filter_prompt else ""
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
                system_prompt=jev_system_prompt,
                prompt=state_text,
                **log_meta,
            )
            raise ValueError(
                "Jev 需要 jev-approvals 的 OPENROUTER_API_KEY/TYPESAFE_API_KEY 与模型名"
            )

        questions = build_jev_questions(ordered_articles)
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
                system_prompt=jev_system_prompt,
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
                system_prompt=jev_system_prompt,
                prompt=state_text,
                output=json.dumps(data, ensure_ascii=False),
                **log_meta,
            )
            raise ValueError("Decision model response is missing answers")

        if strict and answers.keys() != questions.keys():
            raise ValueError("Decision model response did not answer each article exactly once")

        results: Dict[int, bool] = {}
        for article in ordered_articles:
            article_id = article["id"]
            answer = answers.get(f"q_{article_id}")
            noul = answer.get("noul") if isinstance(answer, dict) else None
            if (
                not isinstance(noul, (int, float))
                or isinstance(noul, bool)
                or (strict and not 0 <= noul <= 1)
            ):
                raise ValueError("Decision model response is missing valid per-article answers")
            results[article_id] = float(noul) >= threshold

        await log_ai_request(
            self.db,
            kind="filter",
            provider=jev.get("host") or "typesafe-jev",
            model=model,
            status="ok",
            duration_ms=int((time.monotonic() - started) * 1000),
            system_prompt=jev_system_prompt,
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
        self, prompt: str, system_prompt: str, article_count: int
    ) -> tuple[str, str, str]:
        """返回 (文本, 实际 provider, 实际 model) 供日志记录。"""
        if self.llm_facade and hasattr(self.llm_facade, "acomplete"):
            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})
            call_kwargs: Dict[str, Any] = {
                "messages": messages,
                # A strict response must fit one JSON object per article, even at N=500.
                "max_tokens": max(2048, article_count * 24),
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

    @staticmethod
    def _resolve_subscription_scope(
        subscription_id: Optional[int], articles: List[RSSArticle]
    ) -> int:
        """确定本批文章用于取参考文章的订阅源。

        优先用调用方传入的 subscription_id；没有传入时，从文章本身推导。
        本批文章必须来自同一个订阅源才能取参考；确定不了就返回 0，
        此时只做批内比较，绝不跨订阅源拿参考文章。
        """
        if subscription_id:
            try:
                return int(subscription_id)
            except (TypeError, ValueError):
                pass
        scope_ids = {
            int(article.subscription_id)
            for article in articles
            if article.subscription_id
        }
        return scope_ids.pop() if len(scope_ids) == 1 else 0

    async def filter_duplicate_articles(
        self,
        articles: List[RSSArticle],
        group_id: Optional[int] = None,
        subscription_prompt: Optional[str] = None,
        ref_count: Optional[int] = None,
        subscription_id: Optional[int] = None,
        *,
        strict: bool = False,
        return_processed_ids: bool = False,
    ) -> Set[int] | tuple[Set[int], List[int]]:
        """Filter articles under a per-database cross-process lock.

        Strict mode is reserved for batch review: it rejects incomplete model
        answers, never fails open, and releases pending rows atomically with their
        persisted result. Ordinary callers retain their historical fail-open path.
        """
        by_id = {a.id: a for a in articles if a.id is not None and (a.title or "").strip()}
        async with self._process_lock():
            cache = await self.db.get_filter_cache(list(by_id), pending=strict)
            unchecked = [a for aid, a in by_id.items() if aid in cache and cache[aid] is None]
            results = {}
            if unchecked:
                results = await self._evaluate(
                    unchecked, list(cache), group_id, subscription_prompt, ref_count,
                    self._resolve_subscription_scope(subscription_id, articles), strict,
                )
            cache.update(results)
            # Never rewrite cached rows: their timestamp is also the release time.
            released = await self.db.set_article_ai_filter_results(
                cache if strict else results, release_pending=strict
            )
            duplicates = {aid for aid, duplicate in cache.items() if duplicate}
            return (duplicates, released) if return_processed_ids else duplicates

    @asynccontextmanager
    async def _process_lock(self):
        path = self.db.db_path.resolve()
        lock = ProcessLock(path.with_name(path.name + ".ai-filter.lock"))
        # try_acquire uses nonblocking OS locks. There is no suspension point
        # between taking the lock and installing its cancellation cleanup.
        while not lock.try_acquire():
            await asyncio.sleep(0.05)
        try:
            yield
        finally:
            lock.release()

    async def _evaluate(
        self,
        pending_articles: List[RSSArticle],
        exclude_ids: List[int],
        group_id: Optional[int],
        subscription_prompt: Optional[str],
        ref_count: Optional[int],
        scope_subscription_id: int,
        strict: bool,
    ) -> Dict[int, bool]:
        settings = await self._effective_settings()
        limit = int(ref_count or 0) or settings["ref_count"]
        if scope_subscription_id:
            # 参考文章只取同一订阅源；跨订阅源的重复由入库判重（dedupe.py）负责。
            candidates = await self.db.get_subscription_ai_filter_candidates(
                scope_subscription_id, exclude_article_ids=exclude_ids, limit=limit
            )
        else:
            # 无法确定订阅源时不做跨源比较，只保留批内去重。
            candidates = []
        # 同一批次内标题完全相同的文章只保留最前面一篇；语义重复仍交给模型。
        model_pending, exact_duplicate_ids = _split_exact_title_duplicates(
            pending_articles
        )
        results: Dict[int, bool] = {aid: True for aid in exact_duplicate_ids}

        sub_prompt = (subscription_prompt or "").strip()
        # 没有参考文章时，只有一篇待判断文章就没有可比较对象；但只要配置了
        # 附加过滤规则，仍要调用模型判断这篇是否命中规则。
        if (
            not candidates
            and len(model_pending) <= 1
            and not sub_prompt
            and not settings["prompt"]
            and not strict
        ):
            results.update({article.id: False for article in model_pending})
            return results

        candidate_payload = [{"id": cid, "title": ctitle} for cid, ctitle in candidates]

        # 过滤提示词：全局默认 + 全局自定义（订阅源个性化在下面按批追加）。
        global_prompt = settings["prompt"] or DEFAULT_FILTER_PROMPT

        # Jev 用独立的第二问承接附加规则；生成模型则把规则追加到提示词。
        jev_filter_parts: List[str] = []
        if settings["prompt"]:
            jev_filter_parts.append("全局过滤规则：\n" + settings["prompt"])
        if sub_prompt:
            jev_filter_parts.append("本条订阅源的特殊要求：\n" + sub_prompt)
        jev_filter_prompt = "\n\n".join(jev_filter_parts)

        # 待判断文章按批切分：批内文章按顺序互相比较，后面的重复由后面那篇负责。
        batch_size = 0 if strict else settings["batch_size"]
        if batch_size > 0:
            chunks = [
                model_pending[i : i + batch_size]
                for i in range(0, len(model_pending), batch_size)
            ]
        else:
            chunks = [model_pending]

        for batch_index, chunk in enumerate(chunks, 1):
            chunk_ids = {a.id for a in chunk if a.id is not None}
            if not chunk_ids:
                continue
            chunk_payload = [{"id": a.id, "title": (a.title or "").strip()} for a in chunk]
            log_meta: Dict[str, Any] = {
                "group_id": int(group_id) if group_id else None,
                "subscription_id": scope_subscription_id or None,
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
                        filter_prompt=jev_filter_prompt,
                        log_meta=log_meta,
                        strict=strict,
                    )
                else:
                    prompt_parts = [global_prompt]
                    if sub_prompt:
                        prompt_parts.append("【本条订阅源的特殊要求】\n" + sub_prompt)
                    if sub_prompt or settings["prompt"]:
                        prompt_parts.append(ADDITIONAL_FILTER_NOTE)
                    if settings["prompt"]:
                        prompt_parts.append(INTRA_BATCH_NOTE)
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
                            prompt, system_prompt, len(chunk_ids)
                        )
                        parsed = self.parse_generative_duplicate_results(
                            raw_response, chunk_ids, strict=strict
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
                if strict:
                    raise
                # Fail open: default to False
                chunk_results = {aid: False for aid in chunk_ids}

            if strict and chunk_results.keys() != chunk_ids:
                raise ValueError("AI duplicate filter did not answer every article")
            results.update({aid: chunk_results.get(aid, False) for aid in chunk_ids})
        return results
