import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

from plugins.airss.tests.test_dashboard_api import _load_api, _make_db


@pytest.fixture
def api(tmp_path):
    module = _load_api(tmp_path)
    db = tmp_path / 'rss.db'
    _make_db(db)
    module._db_path = lambda: db
    return module


def test_prompt_history_scopes_and_limits(api):
    api.board_set_global_prompt({'prompt': 'new'})
    assert [v['prompt'] for v in api.board_prompt_history('summary')['versions']] == ['new', 'global prompt']
    api.board_update_group(2, {'persona_prompt': ''})
    assert [v['prompt'] for v in api.board_prompt_history('summary', 2)['versions']] == ['', 'group prompt']
    api.board_update_group_reading(2, {'preference': 'one', 'score_prompt': 'score'})
    for i in range(12):
        api.board_update_group_reading(2, {'preference': str(i)})
    versions = api.board_prompt_history('preference', 2)['versions']
    assert len(versions) == 10 and versions[0]['prompt'] == '11'
    assert all('T' in v['saved_at'] for v in versions)
    assert [v['prompt'] for v in api.board_prompt_history('score', 2)['versions']] == ['score', '']
    with pytest.raises(api.HTTPException):
        api.board_prompt_history('preference')


def test_history_restore_and_rollback(api):
    for prompt in ('first', 'first', '', 'first'):
        api.board_set_global_score_prompt({'prompt': prompt})
    assert [v['prompt'] for v in api.board_prompt_history('score')['versions']] == ['first', '', 'first', '']
    with pytest.raises(api.HTTPException):
        api.board_update_group_reading(2, {'score_prompt': 'invalid', 'min_batch': 2, 'batch_size': 1})
    assert api.board_prompt_history('score', 2)['versions'] == []
    group_id = api.board_create_group({'name': '测试组'})['group_id']
    api.board_update_group_reading(group_id, {'preference': 'test'})
    assert api.board_prompt_history('preference', group_id)['versions']
    api.board_delete_group(group_id)
    with sqlite3.connect(api._db_path()) as conn:
        assert not conn.execute('SELECT 1 FROM board_config WHERE key LIKE ?', (f'prompt_history:%:{group_id}',)).fetchone()


def test_liked_and_suggestion(api):
    api.board_meta()
    with sqlite3.connect(api._db_path()) as conn:
        conn.execute("UPDATE articles SET fetched_at = '2026-01-01'")
        conn.executemany('INSERT INTO board_state (article_id, feedback, starred) VALUES (?, ?, ?)', [(1, 1, 0), (2, -1, 1)])
    assert api.board_meta()['counts']['liked'] == 1
    assert [x['id'] for x in api.board_items(view='liked')['items']] == [1]
    captured = {}
    async def complete(**kwargs):
        captured.update(kwargs)
        return 'suggested'
    services = SimpleNamespace(services=SimpleNamespace(llm=SimpleNamespace(acomplete=complete)))
    result = asyncio.run(api._preference_suggestion({'group_id': 2, 'preference': 'current'}, services))
    assert result == {'preference': 'suggested', 'counts': {'liked': 1, 'disliked': 1, 'starred': 1}}
    data = json.loads(captured['messages'][1]['content'])
    assert len(data['articles']) == 2
    assert any(a['disliked'] and a['starred'] for a in data['articles'])
    assert captured['task'] == 'airss_reading'
    assert data['preference'] == 'current'
    assert api.board_prompt_history('preference', 2)['versions'] == []
    assert api.board_read_all({'view': 'liked'})['marked'] == 1
    api.board_set_group_panel(2, {'in_all': False})
    assert api.board_meta()['counts']['liked'] == 0
    assert api.board_items(view='liked', images=True)['total'] == 1


def test_suggestions_need_feedback_and_valid_model_reply(api):
    import unittest.mock

    complete = unittest.mock.AsyncMock(return_value='  ')
    services = SimpleNamespace(services=SimpleNamespace(llm=SimpleNamespace(acomplete=complete)))
    payload = {'group_id': 2, 'preference': ''}
    with pytest.raises(api.HTTPException) as exc:
        asyncio.run(api._preference_suggestion(payload, services))
    assert exc.value.status_code == 400
    complete.assert_not_awaited()
    api.board_set_feedback(2, {'value': 1})
    with pytest.raises(api.HTTPException) as exc:
        asyncio.run(api._preference_suggestion(payload, services))
    assert exc.value.status_code == 502
    assert api.board_prompt_history('preference', 2)['versions'] == []


def test_focus_unread_filter_before_limit(api):
    api.board_set_reading_settings({'enabled': True})
    with sqlite3.connect(api._db_path()) as conn:
        api._write_board_config(conn, 'reading_focus_max_events', '1')
    api.board_set_group_panel(2, {'in_all': False})
    now = api._now_iso()
    with sqlite3.connect(api._db_path()) as conn:
        conn.execute('UPDATE articles SET fetched_at = ?', (now,))
        conn.executemany("INSERT INTO reading_events (id, group_id, title, score, last_report_at, created_at) VALUES (?, 2, 'event', ?, ?, ?)", [(1, 99, now, now), (2, 80, now, now)])
        conn.executemany("INSERT INTO reading_scores (article_id, group_id, content_score, total_score, level, scored_at) VALUES (?, 2, ?, ?, 'A', ?)", [(1, 99, 99, now), (2, 80, 80, now)])
        conn.executemany('INSERT INTO reading_event_reports(event_id, article_id, group_id, added_at) VALUES (?, ?, 2, ?)', [(1, 1, now), (2, 2, now)])
    group = api.board_focus(2, unread_only=True)['groups'][0]
    assert group['image'] is True
    assert [event['id'] for event in group['events']] == [2]
    assert [report['id'] for report in group['events'][0]['reports']] == [2]
