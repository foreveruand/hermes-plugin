import datetime
import fcntl
import importlib
import json
import queue
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.modules.setdefault("imapclient", types.SimpleNamespace(IMAPClient=object))
watcher = importlib.import_module("watcher")


def setup_watcher(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(watcher, "LEGACY_STATE_PATH", tmp_path / "old.json")
    monkeypatch.setattr(watcher, "_OUTBOX", watcher.Outbox(tmp_path / "outbox.sqlite3"))
    monkeypatch.setattr(watcher, "_NOTIFICATION_QUEUE", queue.Queue())
    watcher._STATE = watcher._empty_state()
    watcher._PROCESSED_UIDS.clear()
    watcher._PROCESSED_MSG_IDS.clear()
    watcher._WORKER_GENERATIONS.clear()
    watcher._WORKER_GENERATIONS["account"] = 1
    watcher._STOP_EVENT.clear()


class FakeClient:
    def __init__(self, folder, uid):
        self.folder = folder
        self.uid = uid

    def select_folder(self, folder):
        pass

    def folder_status(self, folder, fields):
        return {b"UIDVALIDITY": 1}

    def search(self, query):
        return [self.uid]

    def fetch(self, uids, fields):
        if fields == ["ENVELOPE", "INTERNALDATE"]:
            envelope = types.SimpleNamespace(message_id=b"<id@example.com>", subject=b"Hello", from_=None)
            return {self.uid: {b"ENVELOPE": envelope, b"INTERNALDATE": datetime.datetime.now(datetime.timezone.utc)}}
        return {self.uid: {b"BODY[]": b"Subject: Hello\r\n\r\nExample message"}}


def test_same_message_across_folders_queued_once(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    for folder in ("INBOX", "Archive"):
        watcher._STATE["folders"]["account|" + folder] = {"last_seen_uid": 1, "uidvalidity": 1, "recent_uids": [1]}
    watcher._save_state()
    account = {"name": "account"}
    for folder, uid in (("INBOX", 2), ("Archive", 3)):
        watcher._check_and_process_folder(FakeClient(folder, uid), account, folder, "telegram", 24, 5, 1)
    assert watcher._NOTIFICATION_QUEUE.qsize() == 1
    assert len(watcher._OUTBOX.pending()) == 1


def test_new_mail_in_initialized_empty_folder_is_not_skipped(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    watcher._STATE["folders"]["account|INBOX"] = {"last_seen_uid": 0, "uidvalidity": 1, "recent_uids": []}
    watcher._save_state()
    watcher._check_and_process_folder(FakeClient("INBOX", 1), {"name": "account"}, "INBOX", "telegram", 24, 5, 1)
    assert watcher._NOTIFICATION_QUEUE.qsize() == 1


def test_uidvalidity_reset_drops_old_watermark(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    watcher._STATE["folders"]["account|INBOX"] = {"last_seen_uid": 900, "uidvalidity": 2, "recent_uids": [900]}
    watcher._save_state()
    watcher._check_and_process_folder(FakeClient("INBOX", 2), {"name": "account"}, "INBOX", "telegram", 24, 5, 1)
    data = json.loads(watcher.STATE_PATH.read_text())["folders"]["account|INBOX"]
    assert data["last_seen_uid"] == 2
    assert data["uidvalidity"] == 1
    assert watcher._NOTIFICATION_QUEUE.empty()


def test_legacy_state_is_migrated_without_resetting_watermark(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    watcher.LEGACY_STATE_PATH.write_text(json.dumps({
        "version": 2,
        "folders": {"account|INBOX": {"last_seen_uid": 42, "uidvalidity": 1, "recent_uids": [42]}},
        "accounts": {"account": {"recent_msg_ids": ["<id@example.com>"]}},
    }))
    state = watcher._load_state()
    watcher._OUTBOX.migrate_ids(state["accounts"])
    watcher._save_state()
    assert json.loads(watcher.STATE_PATH.read_text())["folders"]["account|INBOX"]["last_seen_uid"] == 42
    assert not watcher._OUTBOX.enqueue(watcher.message_key("account", "<id@example.com>", b""), "telegram", "example")


def test_recent_ids_evict_oldest_first(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    for uid in range(1, 203):
        watcher._record_processed_item("account|INBOX", "account", uid, f"<{uid}@example.com>", 1)
    ids = json.loads(watcher.STATE_PATH.read_text())["accounts"]["account"]["recent_msg_ids"]
    assert len(ids) == 200
    assert ids[0] == "<3@example.com>"
    assert ids[-1] == "<202@example.com>"


def test_timeout_is_unknown_and_never_retried(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    watcher._OUTBOX.enqueue("key", "telegram", "example")
    watcher._NOTIFICATION_QUEUE.put("key")
    calls = []

    def timeout(*args, **kwargs):
        calls.append(1)
        raise subprocess.TimeoutExpired("hermes", 60)

    monkeypatch.setattr(watcher.subprocess, "run", timeout)
    watcher._STOP_EVENT.set()
    watcher._notification_worker_loop()
    assert len(calls) == 1
    assert watcher._OUTBOX.pending() == []
    with watcher._OUTBOX.connect() as db:
        assert db.execute("SELECT status, message FROM notifications").fetchone() == ("unknown", "")


def test_second_watcher_does_not_start(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    config = tmp_path / "config.json"
    config.write_text('{"accounts": []}')
    monkeypatch.setattr(watcher, "CONFIG_PATH", config)
    monkeypatch.setattr(watcher, "DATA_DIR", tmp_path)
    with (tmp_path / "watcher.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        watcher.start_watcher()
        assert watcher._PROCESS_LOCK is None
        assert watcher._NOTIFICATION_WORKER is None


def test_only_proven_failure_is_retried(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    watcher._OUTBOX.enqueue("key", "telegram", "example")
    watcher._NOTIFICATION_QUEUE.put("key")
    results = iter([
        types.SimpleNamespace(returncode=1, stdout=json.dumps({"error": "offline", "retryable": True})),
        types.SimpleNamespace(returncode=0, stdout=json.dumps({"success": True})),
    ])
    monkeypatch.setattr(watcher.subprocess, "run", lambda *args, **kwargs: next(results))
    monkeypatch.setattr(watcher.time, "sleep", lambda _: None)
    watcher._STOP_EVENT.set()
    watcher._notification_worker_loop()
    with watcher._OUTBOX.connect() as db:
        assert db.execute("SELECT status FROM notifications").fetchone() == ("sent",)


def test_timeout_after_retry_is_unknown(monkeypatch, tmp_path):
    setup_watcher(monkeypatch, tmp_path)
    watcher._OUTBOX.enqueue("key", "telegram", "example")
    watcher._NOTIFICATION_QUEUE.put("key")
    calls = []

    def send(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return types.SimpleNamespace(returncode=1, stdout=json.dumps({"error": "offline", "retryable": True}))
        raise subprocess.TimeoutExpired("hermes", 60)

    monkeypatch.setattr(watcher.subprocess, "run", send)
    monkeypatch.setattr(watcher.time, "sleep", lambda _: None)
    watcher._STOP_EVENT.set()
    watcher._notification_worker_loop()
    assert len(calls) == 2
    with watcher._OUTBOX.connect() as db:
        assert db.execute("SELECT status FROM notifications").fetchone() == ("unknown",)
