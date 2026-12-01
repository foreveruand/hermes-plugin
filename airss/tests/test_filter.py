"""Unit tests for AIFilterService."""

import json

import pytest
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.filter import AIFilterService
from plugins.airss.models import RSSArticle


def test_parse_generative_duplicate_results():
    text = """```json
    [
        {"id": 10, "duplicate": true},
        {"id": 11, "duplicate": false}
    ]
    ```"""
    res = AIFilterService.parse_generative_duplicate_results(text, {10, 11})
    assert res == {10: True, 11: False}


def test_parse_generative_invalid():
    res = AIFilterService.parse_generative_duplicate_results("invalid json", {1, 2})
    assert res is None

    # Missing ID in set
    res2 = AIFilterService.parse_generative_duplicate_results(
        '[{"id": 99, "duplicate": true}]', {1, 2}
    )
    assert res2 is None


@pytest.mark.asyncio
async def test_filter_duplicate_articles_mock_llm(tmp_path):
    db = Database(tmp_path / "test_filter.db")
    await db.init_db()

    config = AIRSSConfig()

    async def mock_llm_caller(prompt: str, system_prompt: str = "") -> str:
        return '[{"id": 1, "duplicate": true}, {"id": 2, "duplicate": false}]'

    service = AIFilterService(db, config, llm_caller=mock_llm_caller)

    # First add a candidate article in the DB so filter has something to compare against
    art_cand = RSSArticle(
        subscription_id=1,
        title="Existing Breaking News",
        link="https://example.com/c1",
        guid="c1",
    )
    cand_id = await db.add_article(art_cand)
    assert cand_id is not None

    # New articles to test
    art1 = RSSArticle(id=1, subscription_id=1, title="Breaking News Again", guid="a1", link="https://example.com/a1")
    art2 = RSSArticle(id=2, subscription_id=1, title="Something Completely Different", guid="a2", link="https://example.com/a2")
    await db.add_article(art1)
    await db.add_article(art2)

    duplicates = await service.filter_duplicate_articles([art1, art2])
    assert duplicates == {1}

    # Second run should hit cache without calling LLM
    async def failing_llm(prompt: str, system_prompt: str = "") -> str:
        raise RuntimeError("Should not be called")

    service_cached = AIFilterService(db, config, llm_caller=failing_llm)
    duplicates2 = await service_cached.filter_duplicate_articles([art1, art2])
    assert duplicates2 == {1}

    await db.close()


def test_split_exact_title_duplicates_keeps_first():
    from plugins.airss import filter as filter_mod

    first = RSSArticle(id=1, title="  Hello   World  ")
    second = RSSArticle(id=2, title="hello world")
    other = RSSArticle(id=3, title="Another title")

    kept, duplicates = filter_mod._split_exact_title_duplicates(
        [first, second, other]
    )

    assert [article.id for article in kept] == [1, 3]
    assert duplicates == {2}


def test_build_jev_questions_is_single_filter_question():
    from plugins.airss import filter as filter_mod

    articles = [
        {"id": 1, "title": "第一篇"},
        {"id": 2, "title": "第二篇"},
    ]

    questions = filter_mod.build_jev_questions(articles)
    assert set(questions) == {"q_1", "q_2"}
    assert "是否需要过滤" in questions["q_1"]["instructions"]
    assert "序号 1" in questions["q_1"]["instructions"]
    assert "序号 2" in questions["q_2"]["instructions"]
    assert questions["q_1"]["type"] == "noul"
    assert "需要过滤" in questions["q_1"]["criteria"]["true"]


@pytest.mark.asyncio
async def test_filter_exact_title_duplicates_without_llm(tmp_path):
    """同批次完全相同的标题只保留第一篇，且不需要调用模型。"""
    db = Database(tmp_path / "exact_dup.db")
    await db.init_db()
    config = AIRSSConfig()
    called = False

    async def mock_llm(prompt: str, system_prompt: str = "") -> str:
        nonlocal called
        called = True
        return "[]"

    service = AIFilterService(db, config, llm_caller=mock_llm)
    first = RSSArticle(
        subscription_id=1, title="同一标题", guid="a1", link="https://example.com/a1"
    )
    second = RSSArticle(
        subscription_id=1, title="  同一标题  ", guid="a2", link="https://example.com/a2"
    )
    first.id = await db.add_article(first)
    second.id = await db.add_article(second)

    duplicates = await service.filter_duplicate_articles([first, second])

    assert duplicates == {second.id}
    assert called is False
    await db.close()


@pytest.mark.asyncio
async def test_generative_prompt_covers_intra_batch_and_extra_rules(tmp_path):
    """没有参考文章时也要比较同批次；附加提示词要变成过滤条件。"""
    db = Database(tmp_path / "intra_batch.db")
    await db.init_db()
    config = AIRSSConfig()
    prompts = []

    async def mock_llm(prompt: str, system_prompt: str = "") -> str:
        prompts.append(prompt)
        return '[{"id": 1, "duplicate": false}, {"id": 2, "duplicate": true}]'

    service = AIFilterService(db, config, llm_caller=mock_llm)
    first = RSSArticle(
        subscription_id=1, title="新闻 A", guid="a1", link="https://example.com/a1"
    )
    second = RSSArticle(
        subscription_id=1, title="新闻 B", guid="a2", link="https://example.com/a2"
    )
    first.id = await db.add_article(first)
    second.id = await db.add_article(second)

    duplicates = await service.filter_duplicate_articles(
        [first, second], subscription_prompt="过滤掉交易贴"
    )

    assert duplicates == {second.id}
    assert len(prompts) == 1
    assert "同一批重复只保留最前面一篇" in prompts[0]
    assert "附加过滤要求" in prompts[0]
    assert "过滤掉交易贴" in prompts[0]
    await db.close()


@pytest.mark.asyncio
async def test_single_article_still_uses_extra_filter_rule(tmp_path):
    """只有一篇文章、没有参考文章时，附加过滤规则仍要生效。"""
    db = Database(tmp_path / "single_rule.db")
    await db.init_db()
    prompts = []

    async def mock_llm(prompt: str, system_prompt: str = "") -> str:
        prompts.append(prompt)
        return '[{"id": 1, "duplicate": true}]'

    service = AIFilterService(db, AIRSSConfig(), llm_caller=mock_llm)
    article = RSSArticle(
        subscription_id=1, title="出售 VPS", guid="a1", link="https://example.com/a1"
    )
    article.id = await db.add_article(article)

    duplicates = await service.filter_duplicate_articles(
        [article], subscription_prompt="过滤掉交易贴"
    )

    assert duplicates == {article.id}
    assert len(prompts) == 1
    assert "过滤掉交易贴" in prompts[0]
    await db.close()


@pytest.mark.asyncio
async def test_jev_filter_prompt_is_single_filter_question(tmp_path, monkeypatch):
    """Jev 只回答一个问题：是否需要过滤；附加规则放在 state 里。"""
    from plugins.airss import filter as filter_mod

    db = Database(tmp_path / "jev_filter.db")
    await db.init_db()
    service = AIFilterService(db, AIRSSConfig())
    captured = {}

    class FakeResponse:
        status = 200

        def __init__(self, data):
            self._data = data

        async def json(self):
            return self._data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def post(self, url, json=None, headers=None, timeout=None):
            captured["payload"] = json
            return FakeResponse(
                {
                    "answers": {
                        "q_1": {"type": "noul", "noul": 0.9},
                        "q_2": {"type": "noul", "noul": 0.2},
                    }
                }
            )

    monkeypatch.setattr(
        filter_mod,
        "resolve_jev_settings",
        lambda *args, **kwargs: {
            "endpoint": "https://api.example.com/systemone",
            "api_key": "test-key",
            "model": "typesafe/jev",
            "host": "api.example.com",
        },
    )
    monkeypatch.setattr(filter_mod.aiohttp, "ClientSession", FakeSession)

    results = await service.get_decision_model_duplicate_results(
        [{"id": 1, "title": "出售 VPS"}, {"id": 2, "title": "普通新闻"}],
        [],
        filter_prompt="过滤掉交易贴",
    )

    questions = captured["payload"]["questions"]
    assert set(questions) == {"q_1", "q_2"}
    assert "是否需要过滤" in questions["q_1"]["instructions"]
    assert "序号 2" in questions["q_2"]["instructions"]
    state = json.loads(captured["payload"]["state"])
    assert state["过滤规则"]["附加"] == "过滤掉交易贴"
    assert "序号越小越早" in captured["payload"]["state"]
    assert results == {1: True, 2: False}
    await db.close()


@pytest.mark.asyncio
async def test_jev_parses_filter_flag_and_keeps_first(tmp_path, monkeypatch):
    """Jev 的单值就是“是否需要过滤”；第一篇低分、后面的重复高分。"""
    from plugins.airss import filter as filter_mod

    db = Database(tmp_path / "jev_first.db")
    await db.init_db()
    service = AIFilterService(db, AIRSSConfig())

    class FakeResponse:
        status = 200

        async def json(self):
            return {
                "answers": {
                    "q_1": {"type": "noul", "noul": 0.1},
                    "q_2": {"type": "noul", "noul": 0.9},
                }
            }

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def post(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(
        filter_mod,
        "resolve_jev_settings",
        lambda *args, **kwargs: {
            "endpoint": "https://api.example.com/systemone",
            "api_key": "test-key",
            "model": "typesafe/jev",
            "host": "api.example.com",
        },
    )
    monkeypatch.setattr(filter_mod.aiohttp, "ClientSession", FakeSession)

    results = await service.get_decision_model_duplicate_results(
        [{"id": 1, "title": "第一篇"}, {"id": 2, "title": "第二篇"}], []
    )

    assert results == {1: False, 2: True}
    await db.close()
