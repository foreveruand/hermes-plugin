#!/usr/bin/env python3
"""Generate desktop/plugin.js from dashboard/dist/index.js.

The RSS board UI has no separate frontend source tree: dashboard/dist/
index.js (an unbuilt, unminified IIFE written against the legacy dashboard
SDK) is the only frontend artifact. This script mechanically re-wraps it
as a Desktop/Webapp ESM plugin:

- the window.__HERMES_PLUGIN_SDK__ / __HERMES_PLUGINS__ prologue becomes
  imports from "react" + "@hermes/plugin-sdk" plus a small adapter object;
- SDK.fetchJSON (which used to append ?profile= and the session token) is
  replaced by ctx.rest() scoped to /api/plugins/airss/;
- the dashboard Toast component is replaced by a local toast with the same
  {toast, showToast(text, kind)} shape the board already calls;
- the trailing registry.register(...) becomes the default-exported
  HermesPlugin registering the /airss-board route + sidebar nav.

Everything between the prologue and the registration tail is copied
verbatim. Run from anywhere:

    python3 airss/desktop/build.py

The generated plugin.js is committed; regenerate it whenever
dashboard/dist/index.js changes (and bump versions in the same commit).
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = ROOT / "dashboard" / "dist" / "index.js"
DST = HERE / "plugin.js"

PROLOGUE_ANCHOR = '''(function () {
  "use strict";

  var SDK = window.__HERMES_PLUGIN_SDK__;
  var registry = window.__HERMES_PLUGINS__;
  if (!SDK || !SDK.React || !registry || typeof registry.register !== "function") {
    console.warn("[airss] Hermes plugin SDK 未就绪，跳过注册");
    return;
  }

  var React = SDK.React;
  var useState = SDK.hooks.useState;
  var useEffect = SDK.hooks.useEffect;
  var useCallback = SDK.hooks.useCallback || function (f) { return f; };
  var useToastHook = SDK.hooks.useToast || function () {
    return { toast: null, showToast: function () {} };
  };
  var ToastComp = SDK.components && SDK.components.Toast;
  var el = React.createElement;
'''

PROLOGUE_REPLACEMENT = '''/* airss「RSS 展板」Desktop/Webapp UI 插件（ESM 单文件）。
 *
 * GENERATED from dashboard/dist/index.js by desktop/build.py — do not edit
 * the board body here; change the dashboard bundle and regenerate.
 * The generation only swaps the host adapter: React/hooks come from the
 * runtime "react" shim, backend calls go through ctx.rest scoped to
 * /api/plugins/airss/ (same plugin_api.py routes as the dashboard), and
 * registration is a DESKTOP route + sidebar nav instead of a dashboard tab.
 */
import { ROUTES_AREA, SIDEBAR_NAV_AREA } from "@hermes/plugin-sdk";
import * as __ReactNS from "react";

var React = __ReactNS.default || __ReactNS;
var useState = __ReactNS.useState || React.useState;
var useEffect = __ReactNS.useEffect || React.useEffect;
var useCallback =
  __ReactNS.useCallback || React.useCallback || function (f) { return f; };

/* Local toast with the same shape the board already uses
 * ({toast, showToast(text, kind)}), replacing the dashboard SDK Toast. */
function __useLocalToast() {
  var state = useState([]);
  var items = state[0];
  var setItems = state[1];
  var showToast = useCallback(function (text, kind) {
    var id = Date.now() + Math.random();
    setItems(function (prev) {
      return prev.concat([{ id: id, text: String(text || ""), kind: kind || "info" }]);
    });
    setTimeout(function () {
      setItems(function (prev) {
        return prev.filter(function (i) { return i.id !== id; });
      });
    }, 3600);
  }, []);
  return { toast: items, showToast: showToast };
}

function __LocalToast(props) {
  var items = (props && props.toast) || [];
  if (!items.length) return null;
  return React.createElement(
    "div",
    {
      style: {
        position: "fixed", right: 16, bottom: 16, zIndex: 9999,
        display: "flex", flexDirection: "column", gap: 8, maxWidth: 360,
      },
    },
    items.map(function (item) {
      var accent =
        item.kind === "error" ? "#e5534b" : item.kind === "success" ? "#3fb950" : "#58a6ff";
      return React.createElement(
        "div",
        {
          key: item.id,
          style: {
            background: "var(--card, #161b22)", color: "var(--foreground, #e6edf3)",
            border: "1px solid var(--border, #30363d)", borderLeft: "3px solid " + accent,
            borderRadius: 8, padding: "10px 14px", fontSize: 13, lineHeight: 1.5,
            boxShadow: "0 8px 24px rgba(0,0,0,.35)",
          },
        },
        item.text,
      );
    }),
  );
}

var __ctx = null;
var __API_PREFIX = "/api/plugins/airss";

/* Drop-in for the dashboard SDK.fetchJSON the board calls: routes through
 * ctx.rest (agent-aware, profile-scoped, credentialled by the host) and
 * normalizes failures to Error{message,status,body} like the old helper. */
function __desktopFetchJSON(path, init) {
  if (!__ctx) return Promise.reject(new Error("airss desktop context not ready"));
  var rel = String(path || "");
  if (rel.indexOf(__API_PREFIX) === 0) rel = rel.slice(__API_PREFIX.length) || "/";
  var opts = {};
  if (init && init.method) opts.method = init.method;
  if (init && init.body !== undefined) {
    try { opts.body = JSON.parse(init.body); } catch (e) { opts.body = init.body; }
  }
  return __ctx.rest(rel, opts).catch(function (err) {
    var e = new Error((err && err.message) || "请求失败");
    e.status = err && (err.status !== undefined ? err.status : err.code);
    e.body = err && (err.body !== undefined ? err.body : err.detail);
    throw e;
  });
}

var SDK = {
  React: React,
  hooks: {
    useState: useState,
    useEffect: useEffect,
    useCallback: useCallback,
    useToast: __useLocalToast,
  },
  components: { Toast: __LocalToast },
  fetchJSON: __desktopFetchJSON,
};
var useToastHook = __useLocalToast;
var ToastComp = __LocalToast;
var el = React.createElement;
'''

TAIL_ANCHOR = '''  registry.register("airss", BoardPage);
})();
'''

TAIL_REPLACEMENT = '''export default {
  id: "airss",
  name: "RSS 展板",
  register(ctx) {
    __ctx = ctx;
    ctx.registerMany([
      {
        id: "page",
        area: ROUTES_AREA,
        data: { path: "/airss-board" },
        render: () =>
          React.createElement(
            "div",
            { style: { height: "100%", minHeight: 0, overflowY: "auto" } },
            React.createElement(BoardPage),
          ),
      },
      {
        id: "nav",
        area: SIDEBAR_NAV_AREA,
        data: { path: "/airss-board", label: "RSS 展板", codicon: "rss" },
      },
    ]);
  },
};
'''


def main() -> None:
    text = SRC.read_text(encoding="utf-8")
    for anchor, name in ((PROLOGUE_ANCHOR, "prologue"), (TAIL_ANCHOR, "tail")):
        count = text.count(anchor)
        if count != 1:
            raise SystemExit(f"build.py: expected exactly one {name} anchor, found {count} — dashboard bundle changed shape; update the anchors")
    text = text.replace(PROLOGUE_ANCHOR, PROLOGUE_REPLACEMENT, 1)
    text = text.replace(TAIL_ANCHOR, TAIL_REPLACEMENT, 1)
    DST.write_text(text, encoding="utf-8")
    print(f"built {DST} ({len(text)} bytes)")


if __name__ == "__main__":
    main()
