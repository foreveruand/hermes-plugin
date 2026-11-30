"""Background scheduler for GameKee rating/evaluation sync.

The dashboard and the gateway each run a plugin host; every host that loads the
plugin starts this thread, but :func:`nikke_core.sync_gamekee` takes a
cross-process lock, so at most one of them talks to GameKee at a time.  The
thread sleeps first, which keeps one-shot CLI invocations (``plugins doctor``,
``plugins validate``) from doing any network work.
"""

from __future__ import annotations

import logging
import random
import threading
from typing import Any

import nikke_core as core

log = logging.getLogger("hermes.plugin.nikke_tracker")

_THREAD: threading.Thread | None = None
_STOP = threading.Event()
_START_LOCK = threading.Lock()

TICK_SECONDS = 1800.0


def start(config: dict[str, Any] | None = None) -> None:
    """Start the per-process worker once.  Safe to call from every host."""
    global _THREAD
    merged = core.set_gamekee_config(config)
    if not merged.get("enabled", True):
        log.info("GameKee sync disabled by config")
        return
    with _START_LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return
        _STOP.clear()
        _THREAD = threading.Thread(
            target=_worker,
            name="nikke-gamekee-sync",
            daemon=True,
        )
        _THREAD.start()
        log.info("GameKee sync worker started (pid=%s)", threading.get_ident())


def stop() -> None:
    """Stop the worker (called from ``ctx.on_unload``)."""
    global _THREAD
    _STOP.set()
    thread = _THREAD
    _THREAD = None
    if thread is not None and thread.is_alive():
        thread.join(timeout=2.0)


def _sleep(seconds: float) -> bool:
    """Sleep unless stopped; returns True when the caller should exit."""
    return _STOP.wait(max(0.0, seconds))


def _worker() -> None:
    # Keep short-lived CLI plugin hosts out of the network entirely.
    if _sleep(random.uniform(45.0, 120.0)):
        return
    while not _STOP.is_set():
        try:
            result = core.sync_gamekee()
            if result.get("skipped"):
                log.debug("GameKee sync skipped: %s", result.get("skipped"))
            elif result.get("ok"):
                log.info(
                    "GameKee sync: ratings=%s added=%s updated=%s evals=%s/%s pending=%s",
                    result.get("ratings"),
                    len(result.get("added") or []),
                    result.get("updated"),
                    result.get("evals_done"),
                    result.get("evals_done", 0) + result.get("evals_failed", 0),
                    result.get("evals_pending"),
                )
            else:
                log.warning("GameKee sync failed: %s", result.get("error"))
        except Exception:  # noqa: BLE001 - the worker must survive a bad run
            log.exception("GameKee sync worker crashed; will retry")
        if _sleep(TICK_SECONDS):
            return


def idle_run(run: Any = None) -> str:
    """Entry point for ``ctx.register_idle_task`` (hosts without the thread)."""
    try:
        result = core.sync_gamekee()
    except Exception as exc:  # noqa: BLE001
        log.exception("GameKee idle sync failed")
        return f"GameKee 同步失败: {exc}"
    if result.get("skipped"):
        return f"GameKee 同步跳过: {result['skipped']}"
    if not result.get("ok"):
        return f"GameKee 同步失败: {result.get('error')}"
    return (
        "GameKee 同步完成: "
        f"评分 {result.get('ratings', 0)} 条，新增 {len(result.get('added') or [])} 人，"
        f"抓取评测 {result.get('evals_done', 0)} 个，待抓 {result.get('evals_pending', 0)} 个"
    )


__all__ = ["idle_run", "start", "stop"]
