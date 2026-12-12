"""Cumulative, fail-closed AI review for subscription article batches."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from .database import Database
from .filter import AIFilterService
from .models import RSSSubscription

logger = logging.getLogger("airss")


def retry_before() -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()


class AIBatchReviewService:
    def __init__(self, db: Database, filter_service: AIFilterService):
        self.db = db
        self.filter_service = filter_service

    async def _review_range(
        self,
        sub: RSSSubscription,
        after_id: int,
        through_id: int,
        size: int,
        *,
        drain: bool,
        should_stop: Optional[Callable[[], bool]],
    ) -> list[int]:
        reviewed = []
        retry_cutoff = retry_before()
        while size > 0 and after_id < through_id:
            if should_stop and should_stop():
                break
            articles = await self.db.get_pending_ai_filter_articles(
                sub.id, size, after_id=after_id, through_id=through_id, retry_before=retry_cutoff
            )
            if not articles or (not drain and len(articles) < size):
                break
            # Always advance, even if the call fails or another owner already
            # released these IDs. A slow batch must never retry itself in a loop.
            after_id = articles[-1].id
            try:
                _, released = await self.filter_service.filter_duplicate_articles(
                    articles,
                    group_id=sub.source_group_id,
                    subscription_prompt=sub.ai_filter_prompt,
                    ref_count=sub.ai_filter_ref_count,
                    subscription_id=sub.id,
                    strict=True,
                    return_processed_ids=True,
                )
                reviewed.extend(released)
            except Exception as exc:
                await self.db.record_batch_review_failure([a.id for a in articles])
                logger.warning("AI batch review failed for subscription %s (%s)", sub.id, type(exc).__name__)
        return reviewed

    async def process_subscription(
        self, subscription_id: int, *, should_stop: Optional[Callable[[], bool]] = None
    ) -> list[int]:
        """Drain each frozen range separately, then process only full live batches."""
        high_water = await self.db.get_pending_ai_filter_max_id(subscription_id)
        sub = await self.db.get_subscription(subscription_id)
        if sub is None:
            return []

        reviewed = []
        after_id = 0
        cutoff = sub.ai_filter_drain_through_id
        if cutoff is not None:
            ranges = await self.db.previous_drains(subscription_id)
            ranges.append((cutoff, sub.ai_filter_drain_batch_size))
            for through_id, size in ranges:
                if through_id > cutoff:
                    break
                reviewed.extend(await self._review_range(
                    sub, after_id, through_id, size, drain=True, should_stop=should_stop
                ))
                after_id = through_id
            await self.db.clear_ai_filter_drain_if_complete(subscription_id, cutoff)

        if high_water and high_water > after_id and sub.ai_filter_enabled and sub.ai_filter_batch_enabled:
            size = await self.filter_service.effective_batch_size()
            reviewed.extend(await self._review_range(
                sub, after_id, high_water, size, drain=False, should_stop=should_stop
            ))
        return reviewed
