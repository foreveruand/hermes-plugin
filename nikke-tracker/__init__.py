"""Dashboard plugin; UI/API live in dashboard/.

The GameKee sync worker starts here so it runs inside the persistent plugin
host.  Multiple hosts (dashboard + gateway) are expected; the core takes a
cross-process lock before touching the network or ``targets.json``.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger("hermes.plugin.nikke_tracker")


def _sync_module():
    dashboard = Path(__file__).resolve().parent / "dashboard"
    if str(dashboard) not in sys.path:
        sys.path.insert(0, str(dashboard))
    import nikke_sync  # noqa: PLC0415 - only imported once the plugin loads

    return nikke_sync


def register(ctx):
    try:
        sync = _sync_module()
        config = {}
        if hasattr(ctx, "get_config"):
            value = ctx.get_config("gamekee_sync", None)
            if isinstance(value, dict):
                config = value
        sync.start(config)
        if hasattr(ctx, "on_unload"):
            ctx.on_unload(sync.stop)
        # Fallback for hosts that only poll idle tasks (no long-lived worker).
        if hasattr(ctx, "register_idle_task"):
            try:
                interval = max(1.0, float(config.get("interval_hours", 24) or 24))
                ctx.register_idle_task(
                    "gamekee-sync",
                    sync.idle_run,
                    interval_hours=interval,
                    min_idle_hours=2.0,
                    first_run="defer",
                )
            except Exception:  # pragma: no cover - older/partial host API
                log.debug("register_idle_task unavailable for GameKee sync", exc_info=True)
    except Exception:  # noqa: BLE001 - never stop the plugin host from loading
        log.exception("Failed to start the GameKee sync worker")
    return None
