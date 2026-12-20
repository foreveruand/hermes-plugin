import multiprocessing
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dedup import Outbox, message_key


def _enqueue(path, key, results):
    results.put(Outbox(path).enqueue(key, "telegram", "example"))


def test_concurrent_processes_claim_one_notification(tmp_path):
    path = tmp_path / "outbox.sqlite3"
    Outbox(path)
    key = message_key("account", "<example@example.com>", b"")
    results = multiprocessing.Queue()
    processes = [multiprocessing.Process(target=_enqueue, args=(path, key, results)) for _ in range(4)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(10)
        assert process.exitcode == 0
    assert sorted(results.get(timeout=2) for _ in processes) == [False, False, False, True]
    outbox = Outbox(path)
    assert outbox.begin(key) == ("telegram", "example")
    assert outbox.begin(key) is None
    outbox.finish(key, "sent")
    assert not outbox.enqueue(key, "telegram", "example")


def test_recovery_preserves_pending_and_does_not_resend_unknown(tmp_path):
    outbox = Outbox(tmp_path / "outbox.sqlite3")
    assert outbox.enqueue("one", "telegram", "example")
    assert outbox.enqueue("two", "telegram", "example")
    outbox.begin("one")
    outbox.recover()
    assert outbox.pending() == [("two",)]
    assert not outbox.enqueue("one", "telegram", "example")


def test_message_identity_and_legacy_migration(tmp_path):
    outbox = Outbox(tmp_path / "outbox.sqlite3")
    outbox.migrate_ids({"account": {"recent_msg_ids": [" <example@example.com> "]}})
    assert not outbox.enqueue(message_key("account", "<example@example.com>", b""), "telegram", "example")
    assert message_key("account", "", b"same message") == message_key("account", "", b"same message")
    assert message_key("account", "", b"code 123456") != message_key("account", "", b"code 654321")
    assert message_key("account", "<id@example.com>", b"") != message_key("other", "<id@example.com>", b"")
    first = b"Received: one\r\nSubject: Test\r\n\r\nExample"
    second = b"Received: two\r\nSubject: Test\r\n\r\nExample"
    assert message_key("account", "", first) == message_key("account", "", second)


def test_expired_results_are_pruned_but_pending_messages_are_kept(tmp_path):
    path = tmp_path / "outbox.sqlite3"
    outbox = Outbox(path)
    outbox.enqueue("sent", "telegram", "example")
    outbox.enqueue("pending", "telegram", "example")
    outbox.begin("sent")
    outbox.finish("sent", "sent")
    with outbox.connect() as db:
        db.execute("UPDATE notifications SET updated = ?", (time.time() - 31 * 24 * 60 * 60,))
    outbox = Outbox(path)
    assert outbox.pending() == [("pending",)]
    assert outbox.enqueue("sent", "telegram", "example")
