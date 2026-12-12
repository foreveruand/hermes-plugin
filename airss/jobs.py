"""Profile-local requests consumed by the single AIRSS business worker."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobError(RuntimeError):
    """A worker could not complete a requested operation."""


class JobPending(JobError):
    """The caller stopped waiting; the worker may still finish the request."""

    def __init__(self, job_id: int, *, offline: bool = False):
        self.job_id = job_id
        reason = "所属 profile 的 gateway 执行者不在线" if offline else "等待超时"
        super().__init__(f"AIRSS 任务 {job_id}：{reason}，任务已保留，请稍后查询")


class JobQueue:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS airss_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                payload TEXT NOT NULL,
                state TEXT NOT NULL,
                result TEXT,
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_airss_jobs_state ON airss_jobs(state, id)"
        )
        return conn

    def submit(self, kind: str, payload: dict[str, Any]) -> int:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            job_id = self._enqueue(conn, kind, payload)
            conn.commit()
            return job_id

    @staticmethod
    def _enqueue(conn: sqlite3.Connection, kind: str, payload: dict[str, Any]) -> int:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        # Multiple viewers requesting the same unfinished operation share its result.
        row = conn.execute(
            "SELECT id FROM airss_jobs WHERE kind = ? AND payload = ? "
            "AND state IN ('pending', 'running') ORDER BY id LIMIT 1",
            (kind, body),
        ).fetchone()
        if row is not None:
            return int(row["id"])
        now = _now()
        cursor = conn.execute(
            "INSERT INTO airss_jobs (kind, payload, state, created_at, updated_at) "
            "VALUES (?, ?, 'pending', ?, ?)",
            (kind, body, now, now),
        )
        return int(cursor.lastrowid)

    def board_fetch(self, *, legacy_only: bool = False) -> Optional[dict]:
        """Keep a pointer for old dashboards that poll /fetch-status without an ID."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            legacy = conn.execute(
                "SELECT value FROM board_config WHERE key = 'manual_fetch_request'"
            ).fetchone()
            if legacy_only and not legacy:
                return None
            job_id = self._enqueue(conn, "fetch", {"subscription_id": None})
            requested_at = conn.execute(
                "SELECT created_at FROM airss_jobs WHERE id = ?", (job_id,)
            ).fetchone()[0]
            if legacy:
                conn.execute("DELETE FROM board_config WHERE key = 'manual_fetch_request'")
                try:
                    requested_at = json.loads(legacy[0])["requested_at"]
                except (KeyError, TypeError, ValueError):
                    pass
            ref = {"job_id": job_id, "requested_at": requested_at}
            conn.execute(
                "INSERT OR REPLACE INTO board_config (key, value) VALUES ('manual_fetch_status', ?)",
                (json.dumps(ref),),
            )
            conn.commit()
            return ref

    def get(self, job_id: int) -> Optional[dict[str, Any]]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT state, result, error FROM airss_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "state": row["state"],
            "result": json.loads(row["result"]) if row["result"] is not None else None,
            "error": row["error"] or "",
        }

    def claim(self) -> Optional[dict[str, Any]]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT id, kind, payload FROM airss_jobs WHERE state = 'pending' "
                "ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            claimed = conn.execute(
                "UPDATE airss_jobs SET state = 'running', updated_at = ? "
                "WHERE id = ? AND state = 'pending'",
                (_now(), row["id"]),
            )
            if not claimed.rowcount:
                return None
            return {
                "id": int(row["id"]),
                "kind": row["kind"],
                "payload": json.loads(row["payload"]),
            }

    def finish(self, job_id: int, result: Any = None, error: str = "") -> None:
        try:
            encoded = None if error else json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError):
            encoded, error = None, "AIRSS 任务结果无法保存"
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE airss_jobs SET state = ?, result = ?, error = ?, payload = '{}', updated_at = ? "
                "WHERE id = ? AND state = 'running'",
                (
                    "error" if error else "done",
                    encoded,
                    error,
                    _now(),
                    job_id,
                ),
            )

    def interrupt_running(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE airss_jobs SET state = 'interrupted', error = ?, payload = '{}', updated_at = ? "
                "WHERE state = 'running'",
                ("执行者退出，操作结果未知；请检查后重试", _now()),
            )

    def cleanup(self, retention_days: int = 7) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))).isoformat()
        with closing(self._connect()) as conn:
            conn.execute(
                "DELETE FROM airss_jobs WHERE state IN ('done', 'error', 'interrupted') "
                "AND updated_at < ?",
                (cutoff,),
            )

    def worker_active(self) -> bool:
        from .process_lock import worker_lock

        return worker_lock(self.db_path).held()

    async def request(
        self, kind: str, payload: dict[str, Any], timeout: float = 120.0
    ) -> Any:
        job_id = await asyncio.to_thread(self.submit, kind, payload)
        deadline = time.monotonic() + timeout
        next_worker_check = 0.0
        while True:
            job = await asyncio.to_thread(self.get, job_id)
            if job is None:
                raise JobError(f"AIRSS 任务 {job_id} 不存在")
            if job["state"] == "done":
                return job["result"]
            if job["state"] in ("error", "interrupted"):
                raise JobError(f"AIRSS 任务 {job_id}：{job['error'] or '任务失败'}")
            now = time.monotonic()
            if now >= next_worker_check:
                if not await asyncio.to_thread(self.worker_active):
                    raise JobPending(job_id, offline=True)
                next_worker_check = now + 2.0
            if now >= deadline:
                raise JobPending(job_id)
            await asyncio.sleep(min(0.25, deadline - now))
