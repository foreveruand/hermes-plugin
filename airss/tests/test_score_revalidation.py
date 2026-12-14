"""Regression coverage for score eligibility immediately before a model call."""

from datetime import datetime, timezone

import pytest

from plugins.airss.config import AIRSSConfig
from plugins.airss.reading import ReadingService, ReadingSettings


@pytest.mark.asyncio
async def test_read_during_context_fetch_defers_the_remaining_batch():
    now = datetime.now(timezone.utc).isoformat()

    class FakeDatabase:
        def __init__(self):
            self.checks = 0
            self.dropped = []
            self.deferred = []

        async def get_board_config(self, key):
            return "1" if key == "reading_enabled" else ""

        async def claim_reading_batch(self, *args, **kwargs):
            return [
                {"id": article_id, "eligible_at": now}
                for article_id in (1, 2)
            ]

        async def reading_claim_eligibility(self, ids, **kwargs):
            self.checks += 1
            return ids if self.checks == 1 else [2]

        async def drop_reading_claims(self, batch_id, ids):
            self.dropped.extend(ids)

        async def defer_reading_batch(self, batch_id, ids, now):
            self.deferred.extend(ids)

        async def reading_recent_events(self, group_id, **kwargs):
            return []

    database = FakeDatabase()
    calls = []

    async def model(**kwargs):
        calls.append(kwargs)
        return ""

    service = ReadingService(database, AIRSSConfig(), llm_caller=model)
    settings = ReadingSettings(batch_size=2, min_batch=2)
    assert await service.score_batch(1, settings, owner="worker") == 0
    assert database.dropped == [1]
    assert database.deferred == [2]
    assert calls == []


@pytest.mark.asyncio
async def test_score_prompt_uses_only_events_eligible_for_current_focus_settings():
    now = datetime.now(timezone.utc).isoformat()

    class FakeDatabase:
        def __init__(self):
            self.event_query = None
            self.saved_scores = []

        async def get_board_config(self, key):
            return "1" if key == "reading_enabled" else ""

        async def claim_reading_batch(self, *args, **kwargs):
            return [
                {
                    "id": article_id,
                    "eligible_at": now,
                    "title": f"Article {article_id}",
                    "subscription_name": "Example source",
                    "fetched_at": now,
                    "attempts": 0,
                }
                for article_id in (1, 2)
            ]

        async def reading_claim_eligibility(self, ids, **kwargs):
            return ids

        async def reading_recent_events(self, group_id, **kwargs):
            self.event_query = kwargs
            if kwargs.get("eligible_only"):
                return []
            return [
                {
                    "title": "EXCLUDED_OLD_EVENT_SUMMARY",
                    "last_report_at": now,
                }
            ]

        async def save_reading_scores(self, batch_id, scores):
            self.saved_scores.extend(scores)
            return len(scores)

        async def set_board_config(self, key, value):
            pass

    database = FakeDatabase()
    calls = []

    async def model(**kwargs):
        calls.append(kwargs)
        return '{"scores":[{"id":1,"content":80},{"id":2,"content":70}]}'

    service = ReadingService(database, AIRSSConfig(), llm_caller=model)
    settings = ReadingSettings(
        batch_size=2,
        min_batch=2,
        filter_min_score=61,
        focus_min_score=82,
    )

    assert await service.score_batch(1, settings, owner="worker") == 2
    assert database.event_query["eligible_only"] is True
    assert database.event_query["filter_min_score"] == 61
    assert database.event_query["focus_min_score"] == 82
    assert len(calls) == 1
    assert "EXCLUDED_OLD_EVENT_SUMMARY" not in calls[0]["prompt"]
