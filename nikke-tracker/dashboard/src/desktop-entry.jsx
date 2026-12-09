// Desktop/Webapp entry — bundled by build.sh into desktop/plugin.js as a
// single ESM file. The runtime loader rewrites "react" and
// "@hermes/plugin-sdk" to live shims, so both stay external.
//
// The dashboard bundle and this bundle share every component; only the
// transport differs. Here the dashboard's fetchJSON/authedFetch globals are
// replaced with ctx.rest calls scoped to /api/plugins/nikke-tracker/.
// First import on purpose: injects React into sdk.js before any component
// module body evaluates (see desktop-bootstrap.js).
import "./desktop-bootstrap.js";
import * as ReactNS from "react";
import { ROUTES_AREA, SIDEBAR_NAV_AREA } from "@hermes/plugin-sdk";
import { App } from "./index.jsx";
import { __setDesktopTransport } from "./sdk.js";
import cssText from "./styles.css";

const React = ReactNS.default || ReactNS;

const API_PREFIX = "/api/plugins/nikke-tracker";
let activeCtx = null;

function stripPrefix(path) {
  const text = String(path || "");
  return text.startsWith(API_PREFIX) ? text.slice(API_PREFIX.length) || "/" : text;
}

function restOptions(init) {
  const opts = {};
  if (init && init.method) opts.method = init.method;
  if (init && init.body !== undefined && init.body !== null) {
    try {
      opts.body = JSON.parse(init.body);
    } catch (err) {
      opts.body = init.body;
    }
  }
  return opts;
}

function desktopFetchJSON(path, init) {
  if (!activeCtx) return Promise.reject(new Error("nikke-tracker desktop context not ready"));
  return activeCtx.rest(stripPrefix(path), restOptions(init)).catch((err) => {
    const error = new Error((err && err.message) || "请求失败");
    error.status = err && (err.status !== undefined ? err.status : err.code);
    error.body = err && (err.body !== undefined ? err.body : err.detail);
    throw error;
  });
}

// Portraits are binary; ctx.rest speaks JSON, so the backend serves a
// base64 variant (?format=base64). Rebuild a Blob so portrait.jsx can keep
// its existing object-URL flow unchanged.
async function desktopAuthedFetch(path) {
  if (!activeCtx) throw new Error("nikke-tracker desktop context not ready");
  const rel = stripPrefix(path);
  const separator = rel.includes("?") ? "&" : "?";
  const data = await activeCtx.rest(rel + separator + "format=base64");
  const dataUrl = data && data.data_url;
  if (!dataUrl) throw new Error("头像不可用");
  const comma = dataUrl.indexOf(",");
  const meta = dataUrl.slice(0, comma);
  const mimeMatch = /data:([^;,]+)/.exec(meta);
  const mime = (data && data.content_type) || (mimeMatch && mimeMatch[1]) || "image/png";
  const binary = atob(dataUrl.slice(comma + 1));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return {
    ok: true,
    blob: async () => new Blob([bytes], { type: mime }),
  };
}

export default {
  id: "nikke-tracker",
  name: "NIKKE 养成",
  register(ctx) {
    activeCtx = ctx;
    __setDesktopTransport({ fetchJSON: desktopFetchJSON, authedFetch: desktopAuthedFetch });

    const styleId = "nikke-tracker-desktop-css";
    if (typeof document !== "undefined" && !document.getElementById(styleId)) {
      const tag = document.createElement("style");
      tag.id = styleId;
      tag.textContent = cssText;
      (document.head || document.body).appendChild(tag);
      ctx.onDispose(() => tag.remove());
    }

    ctx.registerMany([
      {
        id: "page",
        area: ROUTES_AREA,
        data: { path: "/nikke" },
        render: () =>
          React.createElement(
            "div",
            { style: { height: "100%", minHeight: 0, overflowY: "auto" } },
            React.createElement(App),
          ),
      },
      {
        id: "nav",
        area: SIDEBAR_NAV_AREA,
        data: { path: "/nikke", label: "NIKKE 养成", codicon: "star" },
      },
    ]);
  },
};
