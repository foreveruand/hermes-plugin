#!/usr/bin/env python3
"""Manual GameKee sync for the NIKKE plugin.

Usage (on the profile that owns the plugin):

    python3 scripts/gamekee_sync.py --status
    python3 scripts/gamekee_sync.py --once --force
    python3 scripts/gamekee_sync.py --refresh "迪塞尔：冬日甜心"

The script only uses the standard library.  It resolves the profile from the
plugin's installed location (``<profile>/plugins/nikke-tracker``), so it writes
to ``<profile>/data/nikke``; set ``NIKKE_DATA_DIR`` to override for tests.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
DASHBOARD = PLUGIN / "dashboard"
if str(DASHBOARD) not in sys.path:
    sys.path.insert(0, str(DASHBOARD))

import nikke_core as core  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="NIKKE GameKee rating/evaluation sync")
    parser.add_argument("--once", action="store_true", help="run one sync (default)")
    parser.add_argument("--force", action="store_true", help="ignore the next_due window")
    parser.add_argument("--status", action="store_true", help="print sync status only")
    parser.add_argument("--refresh", metavar="NAME", help="refresh one character's advice")
    parser.add_argument("--max-evals", type=int, default=None, help="override evaluations per run")
    parser.add_argument("--min-eval-seconds", type=float, default=None, help="override CDN request gap")
    args = parser.parse_args()

    config = {}
    if args.max_evals is not None:
        config["max_evals_per_run"] = max(0, args.max_evals)
    if args.min_eval_seconds is not None:
        config["min_eval_seconds"] = max(0.0, args.min_eval_seconds)

    if args.status:
        print(json.dumps(core.gamekee_status(), ensure_ascii=False, indent=2))
        return 0
    if args.refresh:
        try:
            result = core.refresh_evaluation(args.refresh)
        except core.PluginError as exc:
            print(f"刷新失败: {exc}", file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "ok": True,
                    "name": result.get("target", {}).get("name"),
                    "advice_status": result.get("target", {}).get("advice_status"),
                    "guide_updated": result.get("target", {}).get("guide_updated"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    result = core.sync_gamekee(force=args.force, config=config or None)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") or result.get("skipped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
