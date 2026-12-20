"""Durable notification outbox and account-wide message deduplication."""

import email
import email.policy
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time


RETENTION_SECONDS = 30 * 24 * 60 * 60


def message_key(account, message_id, raw_message):
    """Hash identifiers so the database does not contain message headers."""
    if message_id:
        identity = "id:" + message_id.strip()
    else:
        # Delivery headers can change when a message is copied to another folder.
        message = email.message_from_bytes(raw_message, policy=email.policy.default)
        digest = hashlib.sha256()
        for header in ("From", "To", "Cc", "Date", "Subject"):
            digest.update(str(message.get(header, "")).encode("utf-8", errors="replace"))
            digest.update(b"\0")
        for part in message.walk():
            if not part.is_multipart():
                digest.update(part.get_content_type().encode())
                digest.update(b"\0")
                digest.update(part.get_payload(decode=True) or b"")
                digest.update(b"\0")
        identity = "body:" + digest.hexdigest()
    return hashlib.sha256(json.dumps([account, identity], ensure_ascii=False).encode()).hexdigest()


class Outbox:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS notifications (
                key TEXT PRIMARY KEY, target TEXT NOT NULL, message TEXT NOT NULL,
                status TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL
            )""")
            db.execute("DELETE FROM notifications WHERE status IN ('sent', 'unknown', 'failed', 'legacy') AND updated < ?",
                       (time.time() - RETENTION_SECONDS,))

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            db.execute("PRAGMA secure_delete = ON")
            with db:
                yield db

    def migrate_ids(self, accounts):
        now = time.time()
        with self.connect() as db:
            for account, data in accounts.items():
                if isinstance(data, dict):
                    for message_id in data.get("recent_msg_ids", []):
                        if message_id and not message_id.startswith("fp:"):
                            db.execute("INSERT OR IGNORE INTO notifications VALUES (?, '', '', 'legacy', ?, ?)",
                                       (message_key(account, message_id, b''), now, now))

    def enqueue(self, key, target, message):
        now = time.time()
        with self.connect() as db:
            result = db.execute("INSERT OR IGNORE INTO notifications VALUES (?, ?, ?, 'pending', ?, ?)",
                                (key, target, message, now, now))
            return result.rowcount == 1

    def pending(self):
        with self.connect() as db:
            return db.execute("SELECT key FROM notifications WHERE status = 'pending' ORDER BY created").fetchall()

    def begin(self, key):
        with self.connect() as db:
            changed = db.execute("UPDATE notifications SET status = 'sending', updated = ? WHERE key = ? AND status = 'pending'",
                                 (time.time(), key)).rowcount
            if changed:
                return db.execute("SELECT target, message FROM notifications WHERE key = ?", (key,)).fetchone()
        return None

    def finish(self, key, status):
        with self.connect() as db:
            # Clear private message content once it is no longer needed.
            db.execute("UPDATE notifications SET status = ?, target = '', message = '', updated = ? WHERE key = ?",
                       (status, time.time(), key))

    def recover(self):
        # A previous process may have sent the request before it died.
        with self.connect() as db:
            db.execute("UPDATE notifications SET status = 'unknown', target = '', message = '', updated = ? WHERE status = 'sending'",
                       (time.time(),))
