"""Regression tests for ambiguous clip targets and recording cleanup configuration."""

import asyncio
import sys
import types
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import commands
import telegram_ui


def test_multiple_matches_require_selection(tmp_path, monkeypatch):
    files = [tmp_path / "one.mp4", tmp_path / "two.mp4"]
    for path in files:
        path.touch()
    monkeypatch.setattr(commands, "search_candidates", lambda *args: files)
    monkeypatch.setattr(commands, "has_bot", lambda: False)
    with mock.patch.object(commands, "submit_task") as submit:
        result = asyncio.run(commands.AudioExtractCommands({}).handle_vclip("match 0:00 0:10"))
    assert all(str(path) in result for path in files)
    submit.assert_not_called()


def test_clip_selection_callback_and_cleanup_setting(tmp_path, monkeypatch):
    record = tmp_path / "record"
    record.mkdir()
    files = [record / "one.mp4", record / "two.mp4"]
    for path in files:
        path.touch()
    cfg = {"record_dir": str(record), "record_cleanup_source": False}
    monkeypatch.setattr(commands, "search_candidates", lambda *args: files)
    monkeypatch.setattr(commands, "has_bot", lambda: True)
    monkeypatch.setattr(commands, "_session_chat_id", lambda: "123")
    monkeypatch.setattr(commands, "get_originating_delivery_target", lambda: "telegram:123")
    prompt = {}

    async def send(chat, token, entry):
        prompt.update(token=token, entry=entry)
        return True

    monkeypatch.setattr(commands, "send_selection_prompt", send)
    result = asyncio.run(commands.AudioExtractCommands(cfg).handle_vclip(
        "match 0:00 0:10 --reencode --out /tmp/clip.mp4"
    ))
    assert result is None
    token = prompt["token"]
    telegram_ui.toggle_pending(token, 0)
    telegram_ui.toggle_pending(token, 1)
    assert prompt["entry"]["selected"] == {1}

    class App:
        bot = object()

        def add_handler(self, handler):
            self.handler = handler

    class Handler:
        def __init__(self, callback, pattern):
            self.callback = callback

    telegram = types.ModuleType("telegram")
    telegram.ParseMode = types.SimpleNamespace(HTML="HTML")
    ext = types.ModuleType("telegram.ext")
    ext.CallbackQueryHandler = Handler
    monkeypatch.setitem(sys.modules, "telegram", telegram)
    monkeypatch.setitem(sys.modules, "telegram.ext", ext)
    app = App()
    monkeypatch.setattr(telegram_ui, "_BOT", None)
    monkeypatch.setattr(telegram_ui, "_CFG", {})
    telegram_ui.wire_telegram_handlers(app, None, cfg)

    class Query:
        data = f"auex:c:{token}"
        message = types.SimpleNamespace(chat_id=123)

        async def answer(self, *args, **kwargs):
            pass

        async def edit_message_text(self, text, **kwargs):
            self.text = text

    query = Query()
    with mock.patch.object(commands, "submit_task", return_value=types.SimpleNamespace(id="clip1")) as submit:
        asyncio.run(app.handler.callback(types.SimpleNamespace(callback_query=query), None))
        asyncio.run(app.handler.callback(types.SimpleNamespace(callback_query=query), None))
    submit.assert_called_once()
    args = submit.call_args.kwargs
    assert args["resolved_path"] == str(files[1])
    assert args["params"]["out"] == "/tmp/clip.mp4"
    assert args["params"]["reencode"] is True
    assert args["params"]["cleanup_source"] is False
    assert args["delivery_target"] == "telegram:123"


def test_single_record_defaults_to_cleanup(tmp_path):
    record = tmp_path / "record"
    record.mkdir()
    source = record / "one.mp4"
    source.touch()
    with mock.patch.object(commands, "submit_task", return_value=types.SimpleNamespace(id="clip1")) as submit:
        asyncio.run(commands.AudioExtractCommands({"record_dir": str(record)}).handle_vclip(
            f"{source} 0:00 0:10"
        ))
    assert submit.call_args.kwargs["params"]["cleanup_source"] is True
