import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from plugins.airss.tests.test_dashboard_api import _load_api, _make_db


@pytest.fixture
def api(tmp_path):
    return _load_api(tmp_path)


class FakeLLM:
    def __init__(self, result="改写结果"):
        self.result = result
        self.calls = []

    async def acomplete(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def rewrite(api, llm, **payload):
    services = SimpleNamespace(services=SimpleNamespace(llm=llm))
    return asyncio.run(api._rewrite_prompt(payload, services))


@pytest.mark.parametrize("kind", ["score", "summary", "preference"])
def test_rewrite_uses_auxiliary_model_without_saving(api, kind, monkeypatch):
    monkeypatch.setattr(api, "_connect", lambda **kwargs: pytest.fail("must not save"))
    llm = FakeLLM()
    assert rewrite(api, llm, kind=kind, prompt="原提示", instruction="更简洁") == {"prompt": "改写结果"}
    assert llm.calls[0]["task"] == "airss_reading"
    assert "格式" in llm.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize("payload", [
    {"kind": [], "prompt": "x", "instruction": "x"},
    {"kind": "other", "prompt": "x", "instruction": "x"},
    {"kind": "score", "prompt": 1, "instruction": "x"},
    {"kind": "score", "prompt": "x", "instruction": " "},
    {"kind": "score", "prompt": "x" * 8001, "instruction": "x"},
    {"kind": "preference", "prompt": "x" * 4001, "instruction": "x"},
    {"kind": "summary", "prompt": "x", "instruction": "x" * 4001},
])
def test_invalid_rewrite_request(api, payload):
    llm = FakeLLM()
    with pytest.raises(api.HTTPException) as exc:
        rewrite(api, llm, **payload)
    assert exc.value.status_code == 400
    assert not llm.calls


@pytest.mark.parametrize("result", ["", None, "x" * 8001, RuntimeError("secret")])
def test_invalid_model_reply(api, result):
    with pytest.raises(api.HTTPException) as exc:
        rewrite(api, FakeLLM(result), kind="score", prompt="x", instruction="x")
    assert exc.value.status_code == 502
    assert "secret" not in str(exc.value.detail)


def test_disliked_items_counts_and_read_all(api, tmp_path, monkeypatch):
    db = tmp_path / "rss.db"
    _make_db(db)
    monkeypatch.setattr(api, "_db_path", lambda: db)
    conn = api._connect()
    conn.execute("INSERT INTO board_state (article_id, feedback) VALUES (1, -1), (2, -1)")
    conn.execute("UPDATE articles SET ai_filter_result = 1 WHERE id = 2")
    conn.commit()
    conn.close()
    assert api.board_meta()["counts"]["disliked"] == 2
    assert api.board_items(view="disliked")["total"] == 2
    assert api.board_meta(images=True)["counts"]["disliked"] == 0
    assert api.board_read_all({"view": "disliked"})["marked"] == 2
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM board_state WHERE feedback = -1 AND read_at IS NOT NULL").fetchone()[0] == 2
    conn.execute("INSERT INTO board_config (key, value) VALUES ('group_in_all:2', '0')")
    conn.commit()
    conn.close()
    assert api.board_meta()["counts"]["disliked"] == 0
    assert api.board_meta(images=True)["counts"]["disliked"] == 2
    assert api.board_items(view="disliked", images=True)["total"] == 2
