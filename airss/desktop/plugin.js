/* airss「RSS 展板」仪表盘 UI 插件（无构建、纯 IIFE）。
 * 首页为今日焦点；展板与图片分区各自浏览，管理页签保持独立。
 * 数据经本插件后端 /api/plugins/airss/board/* 读 airss 本地库；
 * 已读/收藏/反馈只写后端 board_state 表；总结开关、分组提示词与排期
 * 写订阅/分组的配置字段，绝不碰 articles.is_sent / article_sent 推送语义。
 * 关键约定：点喜欢/不感兴趣/收藏/标已读只就地更新本地 state，
 * 绝不重新拉整个列表（整表刷新会丢失滚动位置）。
 * 列表为瀑布流：时间排序用 (fetched_at, id)，智能排序用固定结果游标；
 * 自动已读可开关：只有进入过视口、之后滚出顶部的未读条目会被标记，
 * 停在列表末尾时只处理此刻仍在屏幕内的条目；另有显式的「标记当前筛选为已读」。
 */
/* airss「RSS 展板」Desktop/Webapp UI 插件（ESM 单文件）。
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

  var API = "/api/plugins/airss";
  var PAGE_SIZE = 50;
  var BOTTOM_DWELL_MS = 2500;

  function httpError(res) {
    return res.text().then(function (text) {
      var msg = text;
      try {
        var data = JSON.parse(text);
        msg = data.detail || data.error || text;
      } catch (e) {}
      var err = new Error(msg || ("HTTP " + res.status));
      err.status = res.status;
      throw err;
    });
  }

  function withProfileFallback(path) {
    // SDK.fetchJSON 会按管理 profile 自动追加 ?profile=；没有 SDK 时至少
    // 用后端注入的 serving profile，避免写请求落到 default profile 被
    // 插件门禁回 404 "Plugin not found"。
    if (SDK.fetchJSON) return path;
    var p = typeof window !== "undefined" ? (window.__HERMES_DASHBOARD_PROFILE__ || "") : "";
    if (!p || path.indexOf("profile=") >= 0) return path;
    return path + (path.indexOf("?") >= 0 ? "&" : "?") + "profile=" + encodeURIComponent(p);
  }

  function fetchJSON(path) {
    if (SDK.fetchJSON) return SDK.fetchJSON(path);
    return fetch(withProfileFallback(path)).then(function (r) {
      if (!r.ok) return httpError(r);
      return r.json();
    });
  }

  function requestJSON(method, path, body) {
    var init = {
      method: method,
      headers: { "Content-Type": "application/json" },
    };
    if (body !== undefined) init.body = JSON.stringify(body || {});
    // 写请求必须走 SDK.fetchJSON：它负责附加 ?profile=<当前 profile> 和
    // 会话 token。直接 fetch 在多 profile 下会被门禁判成 Plugin not found。
    if (SDK.fetchJSON) return SDK.fetchJSON(path, init);
    return fetch(withProfileFallback(path), init).then(function (r) {
      if (!r.ok) return httpError(r);
      return r.json();
    });
  }

  function postJSON(path, body) {
    return requestJSON("POST", path, body);
  }

  function resolveJobResponse(response) {
    if (!response || response.pending !== true) return Promise.resolve(response);
    var jobId = response.job_id;
    if (typeof jobId !== "number" || !isFinite(jobId) || Math.floor(jobId) !== jobId) {
      return Promise.reject(new Error("后台任务响应缺少有效的 job_id"));
    }

    var timeoutMs = 5 * 60 * 1000;
    var pollIntervalMs = 1000;
    var startedAt = Date.now();
    return new Promise(function (resolve, reject) {
      function poll() {
        if (Date.now() - startedAt >= timeoutMs) {
          reject(new Error("任务 " + jobId + " 等待超时，稍后可重新查看结果"));
          return;
        }
        fetchJSON(API + "/board/jobs/" + jobId)
          .then(function (job) {
            if (!job || typeof job !== "object") {
              reject(new Error("后台任务状态响应无效"));
              return;
            }
            if (job.state === "done") {
              resolve(job.result);
              return;
            }
            if (job.state === "error" || job.state === "interrupted") {
              reject(new Error(job.error || (job.state === "error" ? "后台任务失败" : "后台任务已中断")));
              return;
            }
            if (job.state !== "pending" && job.state !== "running") {
              reject(new Error("未知后台任务状态：" + String(job.state || "(空)")));
              return;
            }
            if (job.worker_active === false) {
              reject(new Error("当前 profile 的 gateway 执行者不在线，任务 " + jobId + " 已保留"));
              return;
            }
            setTimeout(poll, pollIntervalMs);
          })
          .catch(reject);
      }
      poll();
    });
  }

  function postJSONWithJobPolling(path, body) {
    return postJSON(path, body).then(resolveJobResponse);
  }

  function fmtTime(item) {
    var t = item.published_at || item.fetched_at || "";
    return String(t).replace("T", " ").slice(0, 16);
  }

  /* 阅读时长：按正文纯文本估算，中文约 400 字/分钟 */
  function readingMinutes(html) {
    var text = String(html || "").replace(/<[^>]*>/g, "").replace(/\s+/g, "");
    if (!text) return 0;
    return Math.max(1, Math.round(text.length / 400));
  }

  function fmtDateValue(value) {
    if (!value) return "";
    return String(value).replace("T", " ").slice(0, 16);
  }

  function fmtInterval(value) {
    var n = Number(value);
    if (!isFinite(n) || n <= 0) return "未设置";
    return n + " 分钟";
  }

  function subGroupName(groups, id) {
    for (var i = 0; i < groups.length; i++) {
      if (groups[i].id === id) return groups[i].name;
    }
    return "分组 " + id;
  }

  function configError(res) {
    if (!res || res.ok) return "";
    return res.error || res.detail || "请求失败";
  }

  function emptySubDraft() {
    return {
      name: "", url: "", interval: 5, source_group_id: 1,
      cookies: "", black_keyword: "", content_to_remove: "",
      max_image_number: 0, ai_summary_enabled: false,
      title_scoring_enabled: false, exclude_from_focus: false,
      enable_proxy: false, stop: false, visible_in_panel: true,
    };
  }

  function draftFromSub(sub) {
    return {
      name: sub.name || "",
      url: sub.url || "",
      interval: sub.interval == null ? 5 : sub.interval,
      source_group_id: sub.group_id || sub.source_group_id || 1,
      cookies: sub.cookies || "",
      black_keyword: sub.black_keyword || "",
      content_to_remove: sub.content_to_remove || "",
      max_image_number: sub.max_image_number || 0,
      ai_summary_enabled: !!sub.ai_summary_enabled,
      title_scoring_enabled: !!sub.ai_filter_enabled,
      exclude_from_focus: !!sub.exclude_from_focus,
      enable_proxy: !!sub.enable_proxy,
      stop: !!sub.stop,
      visible_in_panel: sub.visible_in_panel !== false,
    };
  }

  /* 复制到剪贴板：HTTP 环境下 navigator.clipboard 不可用，
     退回 textarea + execCommand（仍在点击手势内，浏览器允许）。 */
  function copyText(text) {
    if (
      window.isSecureContext &&
      navigator.clipboard &&
      navigator.clipboard.writeText
    ) {
      return navigator.clipboard.writeText(text).catch(function () {
        return legacyCopy(text);
      });
    }
    return legacyCopy(text);
  }

  function legacyCopy(text) {
    return new Promise(function (resolve, reject) {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.cssText =
        "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;pointer-events:none;";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      ta.setSelectionRange(0, ta.value.length);
      var ok = false;
      try {
        ok = document.execCommand("copy");
      } catch (e) {
        ok = false;
      }
      document.body.removeChild(ta);
      if (ok) resolve();
      else reject(new Error("copy failed"));
    });
  }

  var S = {
    page: { padding: 16, maxWidth: 1440, margin: "0 auto", userSelect: "text", WebkitUserSelect: "text" },
    tabs: {
      position: "sticky", top: 0, zIndex: 50, display: "flex", gap: 8,
      padding: "10px 0", marginBottom: 10,
      background: "var(--background, #1c1c1e)",
      borderBottom: "1px solid rgba(127,127,127,.25)",
    },
    tab: {
      padding: "6px 18px", borderRadius: 999, border: "1px solid rgba(127,127,127,.4)",
      background: "transparent", cursor: "pointer", fontSize: 14,
    },
    tabOn: { background: "rgba(127,127,127,.30)", fontWeight: 700 },
    header: { display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 10 },
    title: { fontSize: 20, fontWeight: 700 },
    unreadBadge: {
      background: "#d33", color: "#fff", borderRadius: 999, padding: "1px 9px",
      fontSize: 12, fontWeight: 600,
    },
    toolbar: { display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 10 },
    chip: {
      padding: "4px 12px", borderRadius: 999, border: "1px solid rgba(127,127,127,.4)",
      background: "transparent", cursor: "pointer", fontSize: 13,
    },
    chipOn: { background: "rgba(127,127,127,.28)", fontWeight: 700 },
    btn: {
      padding: "5px 12px", borderRadius: 8, border: "1px solid rgba(127,127,127,.4)",
      background: "transparent", cursor: "pointer", fontSize: 13,
    },
    grid: {
      display: "grid", gap: 14,
      gridTemplateColumns: "repeat(auto-fill, minmax(270px, 1fr))",
    },
    listWrap: { display: "flex", flexDirection: "column", gap: 8 },
    row: {
      border: "1px solid rgba(127,127,127,.3)", borderRadius: 10, padding: "10px 12px",
      cursor: "pointer", display: "flex", gap: 12, alignItems: "flex-start",
    },
    compactRow: {
      position: "relative", display: "flex", alignItems: "center", gap: 10,
      minHeight: 40, padding: "5px 9px", borderBottom: "1px solid rgba(127,127,127,.17)",
      cursor: "pointer", minWidth: 0,
    },
    compactTitle: {
      flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis",
      whiteSpace: "nowrap", fontSize: 13.5, lineHeight: 1.45,
    },
    compactMeta: {
      display: "flex", alignItems: "center", gap: 8, flexShrink: 0,
      fontSize: 11.5, opacity: 0.62, whiteSpace: "nowrap",
    },
    scoreBadge: {
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      minWidth: 35, padding: "1px 6px", borderRadius: 999, fontSize: 10.5,
      fontVariantNumeric: "tabular-nums", border: "1px solid rgba(127,127,127,.38)",
      background: "rgba(127,127,127,.12)", whiteSpace: "nowrap",
    },
    previewPane: {
      position: "sticky", top: 66, minWidth: 0, maxHeight: "calc(100vh - 160px)", overflowY: "auto",
      border: "1px solid rgba(127,127,127,.3)", borderRadius: 10,
      padding: 16, background: "rgba(127,127,127,.045)",
    },
    previewHover: {
      position: "absolute", zIndex: 70, left: 8, top: "calc(100% + 3px)",
      width: 320, maxWidth: "min(420px, calc(100vw - 36px))", padding: 10,
      border: "1px solid rgba(127,127,127,.36)", borderRadius: 9,
      background: "var(--background, #1c1c1e)", boxShadow: "0 12px 32px rgba(0,0,0,.35)",
      fontSize: 12, lineHeight: 1.55, cursor: "default",
    },
    card: {
      border: "1px solid rgba(127,127,127,.3)", borderRadius: 10, overflow: "hidden",
      cursor: "pointer", display: "flex", flexDirection: "column",
    },
    cardBody: { padding: "10px 12px", display: "flex", flexDirection: "column", gap: 6, flex: 1 },
    cardTitle: { fontSize: 15, fontWeight: 600, lineHeight: 1.4 },
    metaLine: { fontSize: 12, opacity: 0.65, display: "flex", gap: 8, flexWrap: "wrap" },
    /* 文章操作：图标按钮，选中态才上色；手机端放大触控区 */
    fbActs: { display: "flex", gap: 4, alignItems: "center", flexWrap: "wrap" },
    fbIcon: {
      width: 26, height: 24, padding: 0, borderRadius: 7, cursor: "pointer",
      border: "1px solid rgba(127,127,127,.4)", background: "transparent",
      color: "inherit", display: "inline-flex", alignItems: "center",
      justifyContent: "center", flexShrink: 0, opacity: 0.65,
    },
    fbIconMobile: { width: 30, height: 28, borderRadius: 8 },
    fbIconLike: {
      color: "#57b98a", borderColor: "rgba(76,175,125,.55)",
      background: "rgba(76,175,125,.16)", opacity: 1,
    },
    fbIconDislike: {
      color: "#e08585", borderColor: "rgba(224,122,122,.5)",
      background: "rgba(224,122,122,.14)", opacity: 1,
    },
    fbIconStar: {
      color: "#e8b74a", borderColor: "rgba(233,185,73,.55)",
      background: "rgba(233,185,73,.14)", opacity: 1,
    },
    fbIconCopied: {
      color: "#57b98a", borderColor: "rgba(76,175,125,.55)",
      background: "rgba(76,175,125,.16)", opacity: 1,
    },
    aiBadge: {
      fontSize: 11, padding: "1px 7px", borderRadius: 999,
      background: "rgba(200,140,0,.25)", border: "1px solid rgba(200,140,0,.6)",
    },
    srcBadge: {
      fontSize: 11, padding: "1px 7px", borderRadius: 999,
      background: "rgba(80,140,220,.18)", border: "1px solid rgba(80,140,220,.55)",
    },
    /* 文章阅读页：仍是居中的悬浮窗，内部工具栏 + 单列正文 */
    readerOverlay: {
      position: "fixed", inset: 0, zIndex: 999,
      background: "rgba(0,0,0,.55)",
      display: "flex", alignItems: "flex-start", justifyContent: "center",
      padding: "24px 12px",
    },
    readerPanel: {
      width: "100%", maxWidth: 760, maxHeight: "calc(100vh - 48px)",
      display: "flex", flexDirection: "column", overflow: "hidden",
      background: "var(--background, #1c1c1e)", color: "inherit",
      borderRadius: 12, boxShadow: "0 18px 50px rgba(0,0,0,.5)",
    },
    readerBar: {
      display: "flex", alignItems: "center", gap: 4, flexWrap: "wrap",
      minHeight: 52, padding: "6px 12px", flexShrink: 0, position: "relative", zIndex: 20,
      borderBottom: "1px solid rgba(127,127,127,.22)",
    },
    readerBarLeft: { display: "flex", alignItems: "center", gap: 4, minWidth: 0 },
    readerBarRight: {
      display: "flex", alignItems: "center", gap: 4, marginLeft: "auto",
      flexWrap: "wrap", justifyContent: "flex-end",
    },
    readerIcon: {
      width: 30, height: 30, padding: 0, flexShrink: 0, cursor: "pointer",
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      borderRadius: 8, border: "1px solid transparent",
      background: "transparent", color: "inherit", opacity: 0.72,
    },
    /* 移动端阅读页：真正全屏，工具栏让开刘海/状态栏；按钮可见 34px，热区 44px */
    readerOverlayMobile: { padding: 0, alignItems: "stretch" },
    readerPanelMobile: {
      width: "100%", maxWidth: "none", maxHeight: "100dvh",
      borderRadius: 0, boxShadow: "none",
    },
    readerBarMobile: {
      flexWrap: "nowrap",
      paddingTop: "calc(6px + env(safe-area-inset-top))",
      paddingLeft: "max(12px, env(safe-area-inset-left))",
      paddingRight: "max(12px, env(safe-area-inset-right))",
      background: "var(--background, #1c1c1e)",
    },
    readerHitMobile: {
      minWidth: 44, height: 44, padding: "5px 0", flexShrink: 0,
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      border: 0, background: "transparent", color: "inherit", cursor: "pointer",
    },
    readerBackVisualMobile: {
      display: "inline-flex", alignItems: "center", gap: 5,
      height: 34, padding: "0 10px 0 8px", borderRadius: 9,
      border: "1px solid rgba(127,127,127,.42)",
      background: "rgba(127,127,127,.10)",
      fontSize: 12.5, fontWeight: 600,
    },
    readerCloseVisualMobile: {
      width: 34, height: 34, borderRadius: 9,
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      border: "1px solid rgba(127,127,127,.42)",
      background: "rgba(127,127,127,.10)",
    },
    readerScrollMobile: { padding: "0 12px", overscrollBehavior: "contain" },
    readerSource: {
      display: "inline-flex", alignItems: "center", gap: 7, minWidth: 0,
      maxWidth: 220, marginLeft: 4, fontSize: 12.5,
    },
    readerFav: {
      width: 17, height: 17, borderRadius: 5, flexShrink: 0,
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      fontSize: 9.5, fontWeight: 700,
      background: "rgba(91,141,239,.20)", color: "rgba(170,196,250,.95)",
      border: "1px solid rgba(91,141,239,.32)",
    },
    readerSrcName: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },
    readerSep: {
      width: 1, height: 18, margin: "0 4px", flexShrink: 0,
      background: "rgba(127,127,127,.3)",
    },
    langWrap: { position: "relative", display: "inline-flex", flexShrink: 0 },
    langPill: {
      display: "inline-flex", alignItems: "center", gap: 6, height: 30,
      padding: "0 9px", borderRadius: 8, cursor: "pointer", flexShrink: 0,
      border: "1px solid rgba(127,127,127,.4)", background: "transparent",
      color: "inherit", fontSize: 12.5,
    },
    langGlyph: {
      fontSize: 10.5, lineHeight: 1.2, padding: "1px 4px", borderRadius: 4,
      background: "rgba(91,141,239,.2)", color: "rgba(160,190,245,.95)",
    },
    langPop: {
      position: "absolute", right: 0, top: "calc(100% + 8px)", zIndex: 30,
      width: 230, padding: 12, borderRadius: 10,
      display: "flex", flexDirection: "column", gap: 8,
      background: "var(--background, #1c1c1e)",
      border: "1px solid rgba(127,127,127,.4)",
      boxShadow: "0 18px 40px rgba(0,0,0,.45)",
    },
    langPopMask: { position: "fixed", inset: 0, zIndex: 10, background: "transparent" },
    langPopLabel: { fontSize: 11.5, opacity: 0.6 },
    langSelect: {
      width: "100%", padding: "6px 8px", borderRadius: 8, fontSize: 13,
      background: "transparent", color: "inherit",
      border: "1px solid rgba(127,127,127,.4)",
    },
    langGo: {
      padding: "6px 10px", borderRadius: 8, fontSize: 13, cursor: "pointer",
      border: "1px solid rgba(91,141,239,.55)",
      background: "rgba(91,141,239,.18)", color: "inherit",
    },
    langGhost: {
      padding: "4px 6px", borderRadius: 7, fontSize: 12, cursor: "pointer",
      border: "1px solid transparent", background: "transparent",
      color: "inherit", opacity: 0.75, textAlign: "left",
    },
    readerScroll: {
      flex: "1 1 auto", minHeight: 0, overflowY: "auto", overflowX: "hidden", padding: "0 16px",
      WebkitOverflowScrolling: "touch", scrollbarWidth: "thin",
    },
    readerDoc: { maxWidth: 700, margin: "0 auto", padding: "30px 16px 64px", boxSizing: "border-box" },
    readerHead: { display: "flex", flexDirection: "column", gap: 10 },
    readerByline: {
      display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap",
      fontSize: 12,
    },
    readerMeta: { opacity: 0.62 },
    readerTitle: {
      margin: 0, fontSize: 27, lineHeight: 1.42, fontWeight: 700, letterSpacing: ".01em",
    },
    readerRule: { height: 1, margin: "18px 0 20px", background: "rgba(127,127,127,.24)" },
    trStatus: {
      display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap",
      fontSize: 12, color: "rgba(120,190,150,.95)",
    },
    trDot: { width: 6, height: 6, borderRadius: "50%", background: "#57b98a", flexShrink: 0 },
    trLink: {
      padding: 0, border: 0, background: "transparent", color: "inherit",
      opacity: 0.65, fontSize: 12, cursor: "pointer", textDecoration: "underline",
    },
    trErr: {
      padding: "6px 10px", borderRadius: 8, fontSize: 12,
      border: "1px solid rgba(200,60,60,.45)", background: "rgba(200,60,60,.12)",
    },
    readerBody: { fontSize: 15.5, lineHeight: 1.85, wordBreak: "break-word" },
    readerMuted: { marginTop: 18, fontSize: 14, opacity: 0.66 },
    readerSection: { marginTop: 16 },
    readerNotes: {
      marginTop: 28, padding: "12px 14px", borderRadius: 10,
      border: "1px solid rgba(127,127,127,.26)",
      borderLeft: "2px solid rgba(87,185,138,.5)",
      background: "rgba(127,127,127,.06)",
    },
    notesHead: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 },
    notesTitle: { fontSize: 12.5, fontWeight: 600 },
    notesText: { marginTop: 6, fontSize: 13.5, lineHeight: 1.7, opacity: 0.86, whiteSpace: "pre-wrap" },
    notesEmpty: { marginTop: 5, fontSize: 12.5, opacity: 0.45 },
    readerFoot: {
      display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap",
      marginTop: 22, fontSize: 12.5,
    },
    footLink: {
      display: "inline-flex", alignItems: "center", gap: 5, padding: 0, border: 0,
      background: "transparent", color: "inherit", opacity: 0.72,
      fontSize: 12.5, cursor: "pointer", textDecoration: "none",
    },
    readerNavs: { display: "flex", gap: 10, marginTop: 18 },
    readerBottom: {
      display: "flex", alignItems: "center", gap: 4, flexShrink: 0,
      padding: "4px 8px max(4px, env(safe-area-inset-bottom))",
      borderTop: "1px solid rgba(127,127,127,.22)",
      background: "var(--background, #1c1c1e)",
    },
    readerBottomActs: {
      display: "flex", alignItems: "center", justifyContent: "space-around",
      flex: 1, minWidth: 0,
    },
    readerNav: {
      flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 3,
      padding: "10px 12px", borderRadius: 10, textAlign: "left", cursor: "pointer",
      border: "1px solid rgba(127,127,127,.28)", background: "transparent", color: "inherit",
    },
    readerNavNext: { alignItems: "flex-end", textAlign: "right" },
    readerNavOff: { opacity: 0.35, cursor: "default" },
    readerNavLabel: { display: "flex", alignItems: "center", gap: 4, fontSize: 11, opacity: 0.55 },
    readerNavTitle: {
      maxWidth: "100%", fontSize: 13, overflow: "hidden",
      textOverflow: "ellipsis", whiteSpace: "nowrap",
    },
    readerOther: {
      marginTop: 28, paddingTop: 18,
      borderTop: "1px solid rgba(127,127,127,.2)",
    },
    empty: { padding: "48px 16px", textAlign: "center", opacity: 0.75, fontSize: 14 },
    errorNote: {
      padding: "6px 9px", borderRadius: 8, fontSize: 12,
      border: "1px solid rgba(200,60,60,.45)", background: "rgba(200,60,60,.12)",
    },
    subRow: {
      border: "1px solid rgba(127,127,127,.3)", borderRadius: 10, padding: "10px 12px",
      display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap",
    },
    switchBtn: {
      padding: "3px 10px", borderRadius: 999, fontSize: 12, cursor: "pointer",
      border: "1px solid rgba(127,127,127,.45)", background: "transparent", minWidth: 74,
    },
    switchOn: { background: "rgba(60,160,80,.30)", borderColor: "rgba(60,160,80,.7)", fontWeight: 700 },
    textarea: {
      width: "100%", minHeight: 120, padding: "8px 10px", borderRadius: 8, fontSize: 13,
      lineHeight: 1.6, boxSizing: "border-box",
      background: "transparent", color: "inherit",
      border: "1px solid rgba(127,127,127,.4)",
    },
    input: {
      padding: "5px 9px", borderRadius: 8, fontSize: 13,
      background: "transparent", color: "inherit",
      border: "1px solid rgba(127,127,127,.4)",
    },
    groupCard: {
      border: "1px solid rgba(127,127,127,.3)", borderRadius: 10, padding: "14px 16px",
      marginBottom: 14, display: "flex", flexDirection: "column", gap: 8,
    },
    note: { fontSize: 12, opacity: 0.7, lineHeight: 1.6 },
    tipWrap: { position: "relative", display: "inline-flex", alignItems: "center", flexShrink: 0 },
    tipIcon: {
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      width: 15, height: 15, borderRadius: 999, border: "1px solid rgba(127,127,127,.55)",
      fontSize: 10, lineHeight: 1, fontWeight: 700, opacity: 0.55, cursor: "help",
      userSelect: "none", flexShrink: 0,
    },
    tipIconOn: { opacity: 0.95, background: "rgba(127,127,127,.2)" },
    tipBubble: {
      position: "absolute", top: "calc(100% + 6px)", left: 0, zIndex: 90,
      width: "max-content", maxWidth: "min(420px, calc(100vw - 48px))",
      padding: "8px 10px", borderRadius: 8, fontSize: 12, lineHeight: 1.6,
      fontWeight: 400, textAlign: "left", whiteSpace: "normal",
      background: "var(--background, #1c1c1e)", color: "inherit",
      border: "1px solid rgba(127,127,127,.4)",
      boxShadow: "0 12px 30px rgba(0,0,0,.35)",
    },
    formGrid: {
      display: "grid", gap: 10, gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))",
      marginTop: 10,
    },
    field: { display: "flex", flexDirection: "column", gap: 4 },
    label: { fontSize: 12, opacity: 0.75 },
    fieldWide: { gridColumn: "1 / -1" },
    dangerBtn: {
      padding: "5px 12px", borderRadius: 8, fontSize: 13, cursor: "pointer",
      border: "1px solid rgba(200,60,60,.65)", color: "#e46a6a", background: "transparent",
    },
    magazineGrid: {
      display: "grid", gap: 16,
      gridTemplateColumns: "repeat(auto-fill, minmax(360px, 1fr))",
    },
    magazineCard: {
      border: "1px solid rgba(127,127,127,.3)", borderRadius: 10, overflow: "hidden",
      cursor: "pointer", display: "flex", gap: 0, minHeight: 132,
      transition: "border-color .15s ease, background .15s ease",
    },
    magazineImg: {
      width: 132, height: "100%", minHeight: 132, objectFit: "cover",
      flexShrink: 0, display: "block",
    },
    dot: {
      width: 8, height: 8, borderRadius: "50%", background: "#5b8def",
      flexShrink: 0, marginTop: 6,
    },
    dotRead: {
      background: "transparent", boxShadow: "inset 0 0 0 1px rgba(127,127,127,.45)",
    },
    detailsBox: {
      border: "1px solid rgba(127,127,127,.3)", borderRadius: 10,
      padding: "2px 12px 10px", marginBottom: 10,
    },
    summaryRow: {
      display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap",
      padding: "8px 0", fontWeight: 700, fontSize: 13,
    },
    subActions: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" },
    groupMeta: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginLeft: "auto" },
    groupSettings: {
      display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap",
      padding: "2px 0 10px", fontSize: 12,
    },
    badgeSoft: {
      fontSize: 11, padding: "1px 7px", borderRadius: 999,
      background: "rgba(127,127,127,.18)", border: "1px solid rgba(127,127,127,.45)",
    },
    badgeTrans: {
      fontSize: 11, padding: "1px 7px", borderRadius: 999,
      background: "rgba(60,160,80,.20)", border: "1px solid rgba(60,160,80,.60)",
    },
    smallSelect: {
      padding: "4px 8px", borderRadius: 8, fontSize: 13,
      background: "transparent", color: "inherit",
      border: "1px solid rgba(127,127,127,.4)",
    },
    /* 视图切换：一个胶囊框包住三个 icon，滑块指示当前视图 */
    capsule: {
      display: "inline-flex", alignItems: "center", padding: 3, gap: 0,
      borderRadius: 999, border: "1px solid rgba(127,127,127,.4)",
      background: "rgba(127,127,127,.10)", position: "relative", flexShrink: 0,
    },
    capsuleBtn: {
      position: "relative", zIndex: 1, width: 34, height: 26, padding: 0,
      border: "none", background: "transparent", color: "inherit", cursor: "pointer",
      borderRadius: 999, display: "inline-flex", alignItems: "center",
      justifyContent: "center", opacity: 0.55, flexShrink: 0,
    },
    capsuleBtnOn: { opacity: 1 },
    capsuleThumb: {
      position: "absolute", top: 3, left: 3, width: 34, height: 26, borderRadius: 999,
      background: "rgba(127,127,127,.32)", transition: "transform .18s ease", zIndex: 0,
    },
    iconBtn: {
      width: 32, height: 30, padding: 0, borderRadius: 8, cursor: "pointer",
      border: "1px solid rgba(127,127,127,.4)", background: "transparent",
      color: "inherit", display: "inline-flex", alignItems: "center",
      justifyContent: "center", flexShrink: 0,
    },
    iconBtnOn: { background: "rgba(127,127,127,.28)" },
    /* 顶部筛选：三个下拉 + 搜索浮层 + 视图切换，全部挤在同一行。
       浮层用 absolute 定位，不参与布局，点开时不会把旁边的按钮挤走。 */
    toolbarWrap: { position: "relative", marginBottom: 10 },
    toolbarRow: { display: "flex", alignItems: "center", gap: 8, minHeight: 32, minWidth: 0 },
    dd: { position: "relative", display: "inline-flex", minWidth: 0 },
    ddTrigger: {
      display: "inline-flex", alignItems: "center", gap: 6, minWidth: 0, maxWidth: "100%",
      padding: "4px 11px", borderRadius: 999, fontSize: 13, cursor: "pointer",
      border: "1px solid rgba(127,127,127,.4)", background: "transparent", color: "inherit",
      whiteSpace: "nowrap",
    },
    ddTriggerOn: { background: "rgba(127,127,127,.28)" },
    ddLabel: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 },
    ddIcon: { display: "inline-flex", opacity: 0.7, flexShrink: 0 },
    ddChev: { display: "inline-flex", opacity: 0.55, flexShrink: 0 },
    ddMenu: {
      position: "absolute", top: "calc(100% + 6px)", left: 0, zIndex: 60,
      minWidth: 200, maxWidth: "min(320px, calc(100vw - 32px))",
      maxHeight: 320, overflowY: "auto", padding: 6, borderRadius: 10,
      background: "var(--background, #1c1c1e)", color: "inherit",
      border: "1px solid rgba(127,127,127,.35)",
      boxShadow: "0 14px 36px rgba(0,0,0,.4)",
    },
    ddMenuWide: { left: 0, right: 0, minWidth: 0, maxWidth: "none" },
    ddMenuItem: {
      display: "flex", alignItems: "center", gap: 8, width: "100%",
      padding: "7px 8px", border: 0, borderRadius: 7, background: "transparent",
      color: "inherit", font: "inherit", fontSize: 13, textAlign: "left", cursor: "pointer",
    },
    ddMenuItemOn: { background: "rgba(127,127,127,.24)", fontWeight: 700 },
    ddMenuHead: { padding: "8px 8px 2px", fontSize: 11, opacity: 0.55, fontWeight: 600 },
    ddCount: { marginLeft: "auto", opacity: 0.55, fontSize: 11, fontVariantNumeric: "tabular-nums" },
    searchPop: {
      position: "absolute", top: "calc(100% + 6px)", right: 0, zIndex: 65,
      width: 340, maxWidth: "calc(100vw - 24px)", padding: 8, borderRadius: 10,
      background: "var(--background, #1c1c1e)", color: "inherit",
      border: "1px solid rgba(127,127,127,.35)",
      boxShadow: "0 16px 40px rgba(0,0,0,.45)",
    },
    searchField: {
      display: "flex", alignItems: "center", gap: 7, padding: "0 9px",
      borderRadius: 8, border: "1px solid rgba(127,127,127,.4)",
    },
    searchInput: {
      flex: 1, minWidth: 0, padding: "7px 0", border: 0, outline: "none",
      background: "transparent", color: "inherit", font: "inherit", fontSize: 13,
    },
    searchHint: {
      display: "flex", alignItems: "center", gap: 6, padding: "7px 2px 1px",
      fontSize: 11, opacity: 0.65,
    },
    linkBtn: {
      padding: "0 2px", border: 0, background: "transparent", color: "inherit",
      font: "inherit", fontSize: 11, cursor: "pointer", textDecoration: "underline",
    },
    fabWrap: {
      position: "fixed", right: 20, bottom: 20, zIndex: 900,
      display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 10,
    },
    fab: {
      display: "inline-flex", alignItems: "center", gap: 8, height: 42,
      padding: "0 16px 0 12px", borderRadius: 999, border: 0,
      background: "#3f74e0", color: "#fff", fontSize: 13, fontWeight: 600,
      cursor: "pointer", boxShadow: "0 10px 26px rgba(0,0,0,.38)",
    },
    fabCount: {
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      minWidth: 20, height: 20, padding: "0 5px", borderRadius: 999,
      background: "rgba(255,255,255,.22)", fontSize: 11, fontVariantNumeric: "tabular-nums",
    },
    fabConfirm: { background: "#3f74e0", borderColor: "transparent", color: "#fff", fontWeight: 600 },
    fabPanel: {
      width: 300, maxWidth: "calc(100vw - 28px)", padding: 12, borderRadius: 12,
      background: "var(--background, #1c1c1e)", color: "inherit", fontSize: 13,
      border: "1px solid rgba(127,127,127,.35)",
      boxShadow: "0 18px 44px rgba(0,0,0,.45)",
    },
  };

  /* 正文阅读样式：文章 HTML 是 sanitize 后直接 innerHTML 的，这里统一图片、
   * 引用、代码块等元素的排版；只作用于详情页正文容器。 */
  var READER_CSS = [
    ".airss-reader-body > :first-child{margin-top:0}",
    ".airss-reader-body p{margin:0 0 1em}",
    ".airss-reader-body img{max-width:100%!important;height:auto!important;display:block;margin:14px auto;border-radius:8px}",
    ".airss-reader-body iframe,.airss-reader-body video{max-width:100%}",
    ".airss-reader-body h1,.airss-reader-body h2,.airss-reader-body h3,.airss-reader-body h4{line-height:1.5;margin:1.6em 0 .6em}",
    ".airss-reader-body a{color:inherit;text-decoration:underline;text-decoration-color:rgba(127,127,127,.55);text-underline-offset:2px}",
    ".airss-reader-body blockquote{margin:1.2em 0;padding:.2em 0 .2em 14px;border-left:2px solid rgba(127,127,127,.45);opacity:.86}",
    ".airss-reader-body pre{overflow-x:auto;padding:12px;border-radius:8px;background:rgba(127,127,127,.12);font-size:13px;line-height:1.6}",
    ".airss-reader-body code{font-size:.92em}",
    ".airss-reader-body table{display:block;max-width:100%;overflow-x:auto}",
    ".airss-reader-body figure{margin:1.2em 0}",
    ".airss-reader-body figcaption{margin-top:6px;font-size:12px;opacity:.6;text-align:center}",
    ".airss-reader-body hr{border:0;border-top:1px solid rgba(127,127,127,.3);margin:24px 0}",
  ].join("\n");

  /* 今日焦点样式独立于 React 结构，复用 dashboard 当前主题色。 */
  var FOCUS_CSS = [
    ".airss-focus{display:flex;flex-direction:column;gap:14px}",
    ".airss-focus-head,.airss-focus-group-head,.airss-focus-event-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}",
    ".airss-focus-head{margin-bottom:2px}",
    ".airss-focus-title{font-size:1.35rem;font-weight:750}",
    ".airss-focus-status{font-size:.82rem;opacity:.78}",
    ".airss-focus-actions{display:flex;gap:7px;flex-wrap:wrap;margin-left:auto}",
    ".airss-focus-btn{border:1px solid rgba(127,127,127,.38);border-radius:8px;padding:6px 10px;background:rgba(127,127,127,.08);color:inherit;font:inherit;font-size:.86rem;cursor:pointer}",
    ".airss-focus-btn:hover{background:rgba(127,127,127,.17)}",
    ".airss-focus-btn:disabled{opacity:.55;cursor:default}",
    ".airss-focus-notice{padding:12px 14px;border:1px solid rgba(127,127,127,.28);border-radius:10px;background:rgba(127,127,127,.07);line-height:1.65}",
    ".airss-focus-notice[data-tone=warning]{border-color:rgba(220,160,55,.45);background:rgba(220,160,55,.09)}",
    ".airss-focus-group{display:flex;flex-direction:column;gap:9px}",
    ".airss-focus-group-head{padding:2px 1px}",
    ".airss-focus-group-name{font-size:1.05rem;font-weight:700}",
    ".airss-focus-group-count,.airss-focus-meta{font-size:.78rem;opacity:.68}",
    ".airss-focus-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr));gap:10px;align-items:start}",
    ".airss-focus-event{min-width:0;border:1px solid rgba(127,127,127,.28);border-radius:11px;background:rgba(127,127,127,.045);overflow:hidden;overflow-wrap:anywhere}",
    ".airss-focus-event[data-read=true]{opacity:.72}",
    ".airss-focus-event-head{padding:11px 12px 4px}",
    ".airss-focus-event-title{font-size:1rem;font-weight:700;line-height:1.5;flex:1;min-width:160px}",
    ".airss-focus-score{font-variant-numeric:tabular-nums;font-size:.78rem;font-weight:700;border-radius:999px;padding:2px 8px;background:rgba(76,145,220,.16)}",
    ".airss-focus-summary{display:block;width:calc(100% - 24px);margin:3px 12px 7px;padding:0;border:0;background:none;color:inherit;font:inherit;font-size:.88rem;line-height:1.6;text-align:left;white-space:pre-wrap;overflow-wrap:anywhere;cursor:pointer}",
    ".airss-focus-summary[aria-expanded=false]{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;white-space:normal}",
    ".airss-focus-source{margin:0 12px 9px;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}",
    ".airss-focus-event-foot .airss-focus-btn{font-size:.78rem;padding:3px 6px}",
    ".airss-focus-event-foot{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:0 12px 10px}",
    ".airss-focus-reports{border-top:1px solid rgba(127,127,127,.2);padding:5px 12px 10px;display:flex;flex-direction:column;gap:2px}",
    ".airss-focus-report{display:flex;flex-direction:column;gap:4px;min-width:0;text-align:left;border:0;border-radius:6px;padding:7px 5px;background:transparent;color:inherit;font:inherit;cursor:pointer}",
    ".airss-focus-report:hover{background:rgba(127,127,127,.1)}",
    ".airss-focus-report-title{white-space:normal;overflow-wrap:anywhere;line-height:1.45}",
    ".airss-focus-report-info{display:flex;align-items:center;gap:8px;white-space:nowrap}",
    ".airss-focus-report-source{min-width:0;overflow:hidden;text-overflow:ellipsis}",
    ".airss-focus-report-state{font-size:.73rem;white-space:nowrap;opacity:.66}",
    ".airss-focus-settings{display:flex;flex-direction:column;gap:12px;margin-top:3px}",
    ".airss-focus-settings-card{border:1px solid rgba(127,127,127,.28);border-radius:10px;padding:12px;background:rgba(127,127,127,.045)}",
    ".airss-focus-settings-title{font-weight:700;margin-bottom:9px}",
    ".airss-focus-settings-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:9px}",
    ".airss-focus-field{display:flex;flex-direction:column;gap:4px;font-size:.82rem}",
    ".airss-focus-input{box-sizing:border-box;width:100%;max-width:220px;border:1px solid rgba(127,127,127,.4);border-radius:7px;background:var(--background,#1c1c1e);color:inherit;padding:7px 8px;font:inherit}",
    ".airss-focus-group-settings{display:flex;flex-direction:column;gap:9px;padding:10px 0;border-top:1px solid rgba(127,127,127,.18)}",
    ".airss-focus-error{color:var(--destructive,#d33);font-size:.84rem}",
    "@media(max-width:600px){.airss-focus-head{align-items:flex-start}.airss-focus-actions{width:100%;margin-left:0}.airss-focus-event-head{align-items:flex-start}.airss-focus-input{max-width:none}}",
  ].join("\n");

  (function injectReaderCSS() {
    if (typeof document === "undefined") return;
    if (document.getElementById("airss-reader-css")) return;
    var tag = document.createElement("style");
    tag.id = "airss-reader-css";
    tag.textContent = READER_CSS;
    (document.head || document.body).appendChild(tag);
  })();

  (function injectFocusCSS() {
    if (typeof document === "undefined") return;
    if (document.getElementById("airss-focus-css")) return;
    var tag = document.createElement("style");
    tag.id = "airss-focus-css";
    tag.textContent = FOCUS_CSS;
    (document.head || document.body).appendChild(tag);
  })();

  var VIEW_MODES = [["compact", "紧凑"], ["list", "列表"], ["card", "卡片"], ["magazine", "杂志"]];

  /* 三个视图的线性图标（16×16，跟随 currentColor） */
  var VIEW_ICON_DEFS = {
    compact: [
      ["path", { d: "M2.5 4h11M2.5 8h11M2.5 12h11" }],
      ["path", { d: "M15.5 4h1M15.5 8h1M15.5 12h1" }],
    ],
    list: [
      ["path", { d: "M2.5 4h1.4M2.5 8h1.4M2.5 12h1.4" }],
      ["path", { d: "M6.5 4h7M6.5 8h7M6.5 12h7" }],
    ],
    card: [
      ["rect", { x: 2, y: 2.5, width: 5, height: 4.8, rx: 1.1 }],
      ["rect", { x: 9, y: 2.5, width: 5, height: 4.8, rx: 1.1 }],
      ["rect", { x: 2, y: 8.7, width: 5, height: 4.8, rx: 1.1 }],
      ["rect", { x: 9, y: 8.7, width: 5, height: 4.8, rx: 1.1 }],
    ],
    magazine: [
      ["rect", { x: 2, y: 3, width: 5.5, height: 10, rx: 1.2 }],
      ["path", { d: "M10 4.2h4M10 7.2h4M10 10.2h3" }],
    ],
  };

  function viewIcon(name) {
    var defs = VIEW_ICON_DEFS[name] || [];
    return el("svg", {
      viewBox: "0 0 16 16", width: 16, height: 16, fill: "none",
      stroke: "currentColor", strokeWidth: 1.5, strokeLinecap: "round",
      "aria-hidden": "true", focusable: "false", style: { display: "block" },
    }, defs.map(function (d, i) {
      return el(d[0], Object.assign({ key: i }, d[1]));
    }));
  }

  /* 顶部工具栏的小图标（24×24 线性，跟随 currentColor） */
  var TOOLBAR_ICON_DEFS = {
    filter: [
      ["path", { d: "M4 6h16M7 12h10M10 18h4" }],
    ],
    folder: [
      ["path", { d: "M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5z" }],
    ],
    rss: [
      ["path", { d: "M4 11a9 9 0 0 1 9 9" }],
      ["path", { d: "M4 4a16 16 0 0 1 16 16" }],
      ["circle", { cx: 5.5, cy: 18.5, r: 1.3, fill: "currentColor", stroke: "none" }],
    ],
    search: [
      ["circle", { cx: 11, cy: 11, r: 7 }],
      ["path", { d: "M16.5 16.5L21 21" }],
    ],
    close: [
      ["path", { d: "M6 6l12 12M18 6L6 18" }],
    ],
  };

  function toolbarIcon(name, size) {
    var defs = TOOLBAR_ICON_DEFS[name] || [];
    return el("svg", {
      viewBox: "0 0 24 24", width: size || 14, height: size || 14, fill: "none",
      stroke: "currentColor", strokeWidth: 1.9, strokeLinecap: "round",
      strokeLinejoin: "round", "aria-hidden": "true", focusable: "false",
      style: { display: "block" },
    }, defs.map(function (d, i) {
      return el(d[0], Object.assign({ key: i }, d[1]));
    }));
  }

  /* 文章操作图标（24×24 线性图标，跟随 currentColor） */
  var ARTICLE_ICON_DEFS = {
    like: [
      ["path", { d: "M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3" }],
    ],
    dislike: [
      ["path", { d: "M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17" }],
    ],
    star: [
      ["path", { d: "M12 2.6l2.94 5.96 6.58.96-4.76 4.64 1.12 6.55L12 17.6l-5.88 3.1 1.12-6.55-4.76-4.64 6.58-.96z" }],
    ],
    unread: [
      ["polyline", { points: "1 4 1 10 7 10" }],
      ["path", { d: "M3.51 15a9 9 0 1 0 2.13-9.36L1 10" }],
    ],
    link: [
      ["path", { d: "M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" }],
      ["path", { d: "M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" }],
    ],
    check: [
      ["polyline", { points: "20 6 9 17 4 12" }],
    ],
    chevron: [
      ["polyline", { points: "6 9 12 15 18 9" }],
    ],
    back: [
      ["path", { d: "M19 12H5" }],
      ["path", { d: "M12 19l-7-7 7-7" }],
    ],
    prev: [
      ["path", { d: "M15 5l-7 7 7 7" }],
    ],
    next: [
      ["path", { d: "M9 5l7 7-7 7" }],
    ],
    note: [
      ["path", { d: "M4 20h4L20 8l-4-4L4 16v4z" }],
      ["path", { d: "M14 6l4 4" }],
    ],
    close: [
      ["path", { d: "M6 6l12 12" }],
      ["path", { d: "M18 6L6 18" }],
    ],
    external: [
      ["path", { d: "M14 4h6v6" }],
      ["path", { d: "M20 4l-9 9" }],
      ["path", { d: "M18 14v5.5a.5.5 0 0 1-.5.5h-13a.5.5 0 0 1-.5-.5v-13a.5.5 0 0 1 .5-.5H10" }],
    ],
  };

  function articleIcon(name, opts) {
    opts = opts || {};
    var defs = ARTICLE_ICON_DEFS[name] || [];
    return el("svg", {
      viewBox: "0 0 24 24", width: opts.size || 14, height: opts.size || 14,
      fill: opts.filled ? "currentColor" : "none",
      stroke: "currentColor", strokeWidth: 1.8,
      strokeLinecap: "round", strokeLinejoin: "round",
      "aria-hidden": "true", focusable: "false",
      style: opts.style || { display: "block" },
    }, defs.map(function (d, i) {
      return el(d[0], Object.assign({ key: i }, d[1]));
    }));
  }

  var LANGUAGES = [
    ["zh-CN", "简体中文"], ["zh-TW", "繁體中文"], ["en", "English"],
    ["ja", "日本語"], ["ko", "한국어"], ["fr", "Français"],
    ["de", "Deutsch"], ["es", "Español"], ["ru", "Русский"],
  ];

  function readStored(key, fallback) {
    try {
      var v = window.localStorage.getItem(key);
      return v || fallback;
    } catch (e) { return fallback; }
  }

  function writeStored(key, value) {
    try { window.localStorage.setItem(key, value); } catch (e) {}
  }

  /* 视图记忆：按分组保存（null = 全部分组聚合视图），切回分组时还原。
     读不到或没记录时回落到全局默认 airss.viewMode。 */
  var VIEW_BY_GROUP_KEY = "airss.viewModeByGroup";
  var IMAGE_VIEW_BY_GROUP_KEY = "airss.imageViewModeByGroup";
  /* 图片瀑布流：卡片宽度=列宽，高度随图片比例伸展。列数由容器宽度和最小列宽算出。
     最小列宽保证横板图片在窄列下仍能看清，按小图/中图/大图三档调整。 */
  var IMAGE_GAP = 10;
  var IMAGE_COLUMN_MIN = { small: 240, medium: 300, large: 420 };

  function masonryColumnCount(width, minColumn, gap) {
    if (!width || width <= 0) return 1;
    var cols = Math.floor((width + gap) / (minColumn + gap));
    return Math.max(1, Math.min(8, cols));
  }

  /* 量当前列表容器宽度：节点随布局/加载状态重建时由 callback ref 重新挂观察器。 */
  function useBoxWidth() {
    var box = useState(function () {
      var state = { node: null, ro: null, onResize: null };
      state.ref = function (node) {
        if (state.node === node) return;
        if (state.ro) { state.ro.disconnect(); state.ro = null; }
        if (state.onResize) { window.removeEventListener("resize", state.onResize); state.onResize = null; }
        state.node = node;
        if (!node) return;
        function measure() {
          var w = node.getBoundingClientRect ? node.getBoundingClientRect().width : node.clientWidth;
          if (!(w > 0)) return;
          setWidth(function (prev) { return Math.abs(prev - w) < 0.5 ? prev : w; });
        }
        measure();
        if (typeof ResizeObserver !== "undefined") {
          state.ro = new ResizeObserver(measure);
          state.ro.observe(node);
        } else {
          state.onResize = measure;
          window.addEventListener("resize", measure);
        }
      };
      return state;
    })[0];
    var st = useState(0);
    var width = st[0], setWidth = st[1];
    return [box.ref, width];
  }

  function readViewMap() {
    try {
      var raw = window.localStorage.getItem(VIEW_BY_GROUP_KEY);
      var obj = raw ? JSON.parse(raw) : null;
      return obj && typeof obj === "object" ? obj : {};
    } catch (e) { return {}; }
  }

  function readImageViewMap() {
    try {
      var raw = window.localStorage.getItem(IMAGE_VIEW_BY_GROUP_KEY);
      var obj = raw ? JSON.parse(raw) : null;
      return obj && typeof obj === "object" ? obj : {};
    } catch (e) { return {}; }
  }

  function viewScopeKey(groupId) {
    return groupId === null || groupId === undefined ? "agg" : "g" + groupId;
  }

  /* 窄屏（手机）布局开关：只切布局，不隐藏任何功能 */
  function useIsMobile() {
    var st = useState(function () {
      if (typeof window === "undefined" || !window.matchMedia) return false;
      return window.matchMedia("(max-width: 720px)").matches;
    });
    var isMobile = st[0], setMobile = st[1];
    useEffect(function () {
      if (typeof window === "undefined" || !window.matchMedia) return undefined;
      var mq = window.matchMedia("(max-width: 720px)");
      function onChange(e) { setMobile(!!(e && e.matches)); }
      if (mq.addEventListener) mq.addEventListener("change", onChange);
      else if (mq.addListener) mq.addListener(onChange);
      return function () {
        if (mq.removeEventListener) mq.removeEventListener("change", onChange);
        else if (mq.removeListener) mq.removeListener(onChange);
      };
    }, []);
    return isMobile;
  }

  function isTypingTarget(target) {
    if (!target) return false;
    var tag = String(target.tagName || "").toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" || !!target.isContentEditable;
  }

  function langLabel(code) {
    for (var i = 0; i < LANGUAGES.length; i++) {
      if (LANGUAGES[i][0] === code) return LANGUAGES[i][1];
    }
    return code || "简体中文";
  }

  /* 小「?」图标：说明文字收起，悬停（移动端点击）时显示气泡。 */
  function InfoTip(props) {
    var st = useState(false);
    var open = st[0], setOpen = st[1];
    var text = props && props.text ? String(props.text) : "";
    if (!text) return null;
    return el("span", {
      style: S.tipWrap,
      onMouseEnter: function () { setOpen(true); },
      onMouseLeave: function () { setOpen(false); },
    },
      el("span", {
        role: "button", tabIndex: 0,
        "aria-label": (props && props.label) || "说明",
        "aria-expanded": open ? "true" : "false",
        style: Object.assign({}, S.tipIcon, open ? S.tipIconOn : null),
        onClick: function (e) {
          e.preventDefault(); e.stopPropagation(); setOpen(!open);
        },
        onKeyDown: function (e) {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault(); setOpen(!open);
          } else if (e.key === "Escape") {
            setOpen(false);
          }
        },
        onFocus: function () { setOpen(true); },
        onBlur: function () { setOpen(false); },
      }, "?"),
      open ? el("span", { role: "tooltip", style: S.tipBubble }, text) : null
    );
  }

  /* 视图切换：一排三个 icon 的胶囊开关，滑块指示当前视图。
     groupId 维度记忆由调用方负责（见 changeLayout）。 */
  function ViewToggle(props) {
    var idx = 0;
    for (var i = 0; i < VIEW_MODES.length; i++) {
      if (VIEW_MODES[i][0] === props.value) idx = i;
    }
    var w = props.compact ? 26 : 34;
    var h = props.compact ? 22 : 26;
    return el("div", {
      style: S.capsule, role: "group", "aria-label": "视图切换",
    },
      el("span", {
        key: "thumb",
        style: Object.assign({}, S.capsuleThumb, {
          width: w, height: h,
          transform: "translateX(" + (idx * w) + "px)",
        }),
        "aria-hidden": "true",
      }),
      VIEW_MODES.map(function (m) {
        var on = props.value === m[0];
        return el("button", {
          key: m[0], type: "button",
          style: Object.assign({}, S.capsuleBtn, { width: w, height: h },
            on ? S.capsuleBtnOn : null),
          onClick: function () { props.onChange(m[0]); },
          title: m[1] + "视图" + (on ? "（当前）" : ""),
          "aria-label": m[1] + "视图",
          "aria-pressed": on ? "true" : "false",
        }, viewIcon(m[0]));
      })
    );
  }

  /* 订阅是否在面板显示（只影响展板，不影响推送） */
  function SubscriptionVisibilityToggle(props) {
    var visible = props.visible !== false;
    return el("button", {
      style: Object.assign({}, S.switchBtn, {
        borderColor: visible ? "rgba(60,160,80,.7)" : "rgba(127,127,127,.45)",
      }, visible ? S.switchOn : null),
      title: visible ? "在展板显示该订阅的文章" : "已在展板隐藏，点击恢复显示",
      onClick: props.onToggle,
    }, visible ? "面板 · 显示" : "面板 · 隐藏");
  }

  /* 订阅分组：默认收起，可折叠；extra 是分组级设置，收起时也保持可见 */
  function SubGroup(props) {
    var st = useState(false);
    var open = st[0], setOpen = st[1];
    return el("div", { style: S.detailsBox },
      el("div", { style: S.summaryRow },
        el("button", {
          style: Object.assign({}, S.btn, { padding: "0 8px", fontSize: 12 }),
          onClick: function () { setOpen(!open); },
          "aria-expanded": open ? "true" : "false",
          title: open ? "收起分组" : "展开分组",
        }, open ? "▾" : "▸"),
        props.nameNode || el("span", null, props.name),
        props.meta
      ),
      props.extra || null,
      open ? el("div", null, props.children) : null
    );
  }

  /* 推送接收端管理：查看 / 绑定 / 移除。订阅人显示名不等于接收端。 */
  function SubscriberManager(props) {
    var st = useState({ loading: true, items: [], error: "", busy: false });
    var state = st[0], setState = st[1];
    var inputSt = useState("");
    var input = inputSt[0], setInput = inputSt[1];

    function load() {
      setState(function (prev) {
        return Object.assign({}, prev, { loading: true, error: "" });
      });
      fetchJSON(API + "/subscriptions/" + props.subscriptionId + "/subscribers")
        .then(function (d) {
          setState({
            loading: false,
            items: (d && d.subscribers) || [],
            error: "",
            busy: false,
          });
        })
        .catch(function (e) {
          setState({
            loading: false,
            items: [],
            error: (e && e.message) || "读取接收端失败",
            busy: false,
          });
        });
    }

    useEffect(function () { load(); }, [props.subscriptionId]);

    function say(kind, text) {
      if (props.onMessage) props.onMessage(kind, text);
    }

    function onAdd() {
      var umo = String(input || "").trim();
      if (!umo) {
        say("err", "先填写接收端 UMO（如 telegram:123456）或 Webhook 地址");
        return;
      }
      var ok = window.confirm(
        "绑定推送接收端：\n" + umo + "\n\n" +
        "绑定后新文章会推送到这里；该订阅已有的文章会先标记为已发，不会补推历史。"
      );
      if (!ok) return;
      setState(function (prev) { return Object.assign({}, prev, { busy: true }); });
      postJSON(API + "/subscriptions/" + props.subscriptionId + "/subscribers", { umo: umo })
        .then(function (d) {
          setInput("");
          load();
          if (props.onChanged) props.onChanged(d);
          say("ok", "已绑定接收端 " + umo +
            (d && d.subscription_stopped
              ? "；该订阅当前为「暂停抓取」，需要时点「抓取 · 关」恢复。"
              : ""));
        })
        .catch(function (e) {
          setState(function (prev) { return Object.assign({}, prev, { busy: false }); });
          say("err", "绑定接收端失败：" + (e && e.message ? e.message : e));
        });
    }

    function onRemove(item) {
      var ok = window.confirm(
        "移除接收端：\n" + item.umo + "\n\n" +
        "移除最后一个接收端会自动暂停该订阅的抓取。"
      );
      if (!ok) return;
      setState(function (prev) { return Object.assign({}, prev, { busy: true }); });
      requestJSON(
        "DELETE",
        API + "/subscriptions/" + props.subscriptionId + "/subscribers/" + item.id
      )
        .then(function (d) {
          load();
          if (props.onChanged) props.onChanged(d);
          say("ok", d && d.stopped
            ? "已移除接收端；订阅已自动暂停抓取。"
            : "已移除接收端 " + item.umo);
        })
        .catch(function (e) {
          setState(function (prev) { return Object.assign({}, prev, { busy: false }); });
          say("err", "移除接收端失败：" + (e && e.message ? e.message : e));
        });
    }

    var body;
    if (state.loading) {
      body = el("span", { style: S.note }, "读取接收端…");
    } else if (state.error) {
      body = el("span", { style: S.note }, state.error);
    } else if (!state.items.length) {
      body = el("span", { style: S.note }, "还没有推送接收端。");
    } else {
      body = el("div", null, state.items.map(function (item) {
        return el("div", {
          key: item.id,
          style: {
            display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap",
            padding: "6px 0", borderTop: "1px solid rgba(127,127,127,.16)",
          },
        },
          el("span", { style: S.srcBadge }, item.adapter_type || "unknown"),
          el("span", { style: { fontSize: 12, wordBreak: "break-all", flex: 1, minWidth: 160 } },
            item.umo),
          item.personal_config && item.personal_config.stop
            ? el("span", { style: S.aiBadge }, "该接收端已停用")
            : null,
          el("button", {
            style: S.dangerBtn, disabled: state.busy,
            onClick: function () { onRemove(item); },
          }, "移除")
        );
      }));
    }

    return el("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
      el("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } },
        el("span", { style: { fontSize: 12, fontWeight: 600 } }, "推送接收端"),
        el(InfoTip, {
          text: "只影响推送，不影响展板阅读。" +
            "绑定时该订阅已有文章会先标记为已发，不会补推历史；移除最后一个接收端会自动暂停该订阅抓取。",
        }),
        el("button", {
          style: Object.assign({}, S.btn, { padding: "2px 9px", fontSize: 12 }),
          onClick: load, disabled: state.busy,
        }, "刷新")
      ),
      body,
      el("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } },
        el("input", {
          style: Object.assign({}, S.input, { flex: 1, minWidth: 200 }),
          value: input,
          placeholder: "telegram:123456 或 https://example.com/webhook",
          onChange: function (e) { setInput(e.target.value); },
          onKeyDown: function (e) { if (e.key === "Enter") onAdd(); },
        }),
        el("button", {
          style: S.btn, disabled: state.busy,
          onClick: onAdd,
        }, state.busy ? "处理中…" : "绑定接收端")
      )
    );
  }

  /* 注解编辑器（阅读页末尾，有内容才展开） */
  function NotesEditor(props) {
    if (!props.open) {
      return el("div", { style: S.readerNotes },
        el("div", { style: S.notesHead },
          el("span", { style: S.notesTitle }, "我的注解"),
          el("button", {
            style: S.footLink, onClick: props.onToggle,
          }, props.hasNote ? "编辑" : "添加注解")
        ),
        props.hasNote
          ? el("div", { style: S.notesText },
              props.text.length > 600 ? props.text.slice(0, 600) + "…" : props.text)
          : el("div", { style: S.notesEmpty }, "写点什么，例如为什么收藏、待跟进的事项…")
      );
    }
    return el("div", { style: S.readerNotes },
      el("div", { style: S.notesHead },
        el("span", { style: S.notesTitle }, "我的注解"),
        el("span", { style: { fontSize: 11.5, opacity: 0.55 } }, "Ctrl/⌘ + Enter 保存")
      ),
      el("textarea", {
        style: Object.assign({}, S.textarea, { minHeight: 110, marginTop: 8, background: "transparent" }),
        value: props.text, "aria-label": "我的注解",
        placeholder: "写点什么，例如为什么收藏、待跟进的事项…",
        autoFocus: true,
        onChange: function (e) { props.onChange(e.target.value); },
        onKeyDown: function (e) {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            props.onSave();
          }
        },
      }),
      el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 } },
        el("button", { style: S.btn, disabled: props.busy, onClick: props.onSave },
          props.busy ? "保存中…" : "保存注解"),
        el("button", { style: S.btn, disabled: props.busy, onClick: props.onClear }, "删除注解"),
        el("button", { style: S.btn, onClick: props.onToggle }, "收起")
      )
    );
  }

  /* 文章阅读页：顶部固定工具栏 + 单列正文，翻译/注解收进阅读流 */
  function ArticleOverlay(props) {
    var current = props.current;
    var detail = props.detail && props.detail.id === current.id ? props.detail : current;
    var detailLoaded = !!(props.detail && props.detail.id === current.id);
    var isMobile = useIsMobile();

    var langState = useState(props.defaultLang || "zh-CN");
    var lang = langState[0], setLang = langState[1];
    var trState = useState(function () {
      var c = props.translationCache && props.translationCache[current.id];
      return c || null;
    });
    var tr = trState[0], setTr = trState[1];
    var busyState = useState(false);
    var busy = busyState[0], setBusy = busyState[1];
    var errState = useState("");
    var trErr = errState[0], setTrErr = errState[1];
    var origState = useState(false);
    var showOriginal = origState[0], setShowOriginal = origState[1];
    var playState = useState(false);
    var showPlayer = playState[0], setShowPlayer = playState[1];
    var langOpenState = useState(false);
    var langOpen = langOpenState[0], setLangOpen = langOpenState[1];
    var notesRef = useState(function () { return { current: null }; })[0];

    var notesCacheItem = (props.notesCache && props.notesCache[current.id]) || null;
    var noteTextState = useState(notesCacheItem ? (notesCacheItem.note_text || "") : "");
    var noteText = noteTextState[0], setNoteText = noteTextState[1];
    var noteSavedState = useState(notesCacheItem ? (notesCacheItem.created_at || null) : null);
    var noteSavedAt = noteSavedState[0], setNoteSavedAt = noteSavedState[1];
    var noteOpenState = useState(false);
    var noteOpen = noteOpenState[0], setNoteOpen = noteOpenState[1];
    var noteBusyState = useState(false);
    var noteBusy = noteBusyState[0], setNoteBusy = noteBusyState[1];
    var noteMsgState = useState("");
    var noteMsg = noteMsgState[0], setNoteMsg = noteMsgState[1];

    var box = useState(function () { return { current: {} }; })[0];

    function applyTranslation(out) {
      setTr(out);
      setShowOriginal(false);
      if (props.onTranslation) props.onTranslation(current.id, out);
    }

    function doTranslate(target) {
      var language = target || lang;
      setBusy(true);
      setTrErr("");
      postJSONWithJobPolling(API + "/articles/" + current.id + "/translate", {
        target_language: language,
      })
        .then(function (d) {
          d = d || {};
          applyTranslation({
            target_language: d.target_language || language,
            translated_title: d.translated_title || "",
            translated_content: d.translated_content || "",
            cached: !!d.cached,
          });
        })
        .catch(function (e) {
          setTrErr("翻译失败：" + (e && e.message ? e.message : e));
        })
        .then(function () { setBusy(false); });
    }

    function saveNote() {
      setNoteBusy(true);
      setNoteMsg("");
      postJSON(API + "/articles/" + current.id + "/notes", { note_text: noteText })
        .then(function (d) {
          setNoteText(d.note_text || "");
          setNoteSavedAt(d.created_at || null);
          setNoteMsg(d.deleted ? "注解已删除" : "注解已保存");
          if (props.onNoteSaved) {
            props.onNoteSaved(current.id, {
              note_text: d.note_text || "",
              created_at: d.created_at || null,
            });
          }
        })
        .catch(function (e) {
          setNoteMsg("保存失败：" + (e && e.message ? e.message : e));
        })
        .then(function () { setNoteBusy(false); });
    }

    function clearNote() {
      setNoteText("");
      saveNote();
    }

    /* 注解开关：打开时把编辑区滚进视野，按 N 不会看起来没反应 */
    function toggleNotes(open) {
      var next = open === undefined ? !noteOpen : !!open;
      setNoteOpen(next);
      if (next) {
        window.setTimeout(function () {
          var node = notesRef.current;
          if (node && node.scrollIntoView) {
            node.scrollIntoView({ behavior: "smooth", block: "center" });
          }
        }, 80);
      }
    }

    box.current.translate = function () { doTranslate(lang); };
    box.current.toggleNotes = function () { toggleNotes(); };
    box.current.escape = function () {
      if (langOpen) { setLangOpen(false); return; }
      props.onClose();
    };

    useEffect(function () {
      var previous = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      return function () { document.body.style.overflow = previous; };
    }, []);

    useEffect(function () {
      var cached = props.notesCache && props.notesCache[current.id];
      if (!cached) {
        fetchJSON(API + "/articles/" + current.id + "/notes")
          .then(function (d) {
            setNoteText(d.note_text || "");
            setNoteSavedAt(d.created_at || null);
            if (props.onNoteSaved) {
              props.onNoteSaved(current.id, {
                note_text: d.note_text || "",
                created_at: d.created_at || null,
              });
            }
          })
          .catch(function () {});
      }
      // 全局翻译设置（「设置」页）：默认目标语言 + 打开文章自动翻译
      var ts = props.translateSettings;
      function applyTranslateSettings(cfg) {
        if (!cfg) return;
        var language = cfg.target_language || "zh-CN";
        setLang(language);
        var already = props.translationCache && props.translationCache[current.id];
        if (cfg.auto_translate && !already) doTranslate(language);
      }
      if (ts) {
        applyTranslateSettings(ts);
      } else {
        fetchJSON(API + "/board/settings")
          .then(function (d) { applyTranslateSettings(d && d.translate); })
          .catch(function () {});
      }
      function onKey(e) {
        if (isTypingTarget(e.target)) return;
        var k = String(e.key || "").toLowerCase();
        if (k === "escape") {
          if (box.current.escape) box.current.escape(); else props.onClose();
        } else if (k === "t") box.current.translate && box.current.translate();
        else if (k === "n") box.current.toggleNotes && box.current.toggleNotes();
      }
      window.addEventListener("keydown", onKey);
      return function () {
        window.removeEventListener("keydown", onKey);
      };
    }, []);

    var showingTr = !!(tr && !showOriginal);
    var title = showingTr && tr.translated_title ? tr.translated_title : (detail.title || "(无标题)");
    // 不在正文前铺 image_urls：正文本身已含这些图，前置一份会重复展示。
    var content = "";
    if (showingTr) content = tr.translated_content || "";
    else if (detailLoaded) content = detail.content || "";
    var minutes = content ? readingMinutes(content) : 0;

    function meta(text, key) {
      return el("span", { key: key, style: S.readerMeta }, text);
    }

    function iconButton(name, title, onClick, size) {
      return el("button", {
        style: S.readerIcon, onClick: onClick,
        title: title, "aria-label": title,
      }, articleIcon(name, { size: size || 15 }));
    }

    /* 顶栏「译」按钮：语言的浮层，替代原来常驻的翻译大盒子 */
    var langOpts = LANGUAGES.slice();
    var langHas = false;
    for (var li = 0; li < langOpts.length; li++) if (langOpts[li][0] === lang) langHas = true;
    if (!langHas && lang) langOpts.unshift([lang, lang]);

    var translateControl = el("div", { style: S.langWrap },
      el("button", {
        style: S.langPill,
        onClick: function () { setLangOpen(function (v) { return !v; }); },
        title: "翻译",
      },
        el("span", { style: S.langGlyph }, "译"),
        isMobile ? null : el("span", null, langLabel(lang) || lang),
        articleIcon("chevron", { size: 12 })
      ),
      langOpen ? el("div", {
        style: S.langPop,
        onClick: function (e) { e.stopPropagation(); },
      },
        el("div", { style: S.langPopLabel }, "翻译为"),
        el("select", {
          style: S.langSelect, value: lang, "aria-label": "翻译语言",
          onChange: function (e) {
            var v = e.target.value;
            setLang(v);
            if (props.onLangChange) props.onLangChange(v);
          },
        }, langOpts.map(function (l) {
          return el("option", { key: l[0], value: l[0] }, l[1]);
        })),
        el("button", {
          style: S.langGo, disabled: busy,
          onClick: function () { setLangOpen(false); doTranslate(lang); },
        }, busy ? "翻译中…" : (tr ? "重新翻译" : "翻译本文")),
        tr ? el("button", {
          style: S.langGhost,
          onClick: function () { setLangOpen(false); setShowOriginal(function (v) { return !v; }); },
        }, showOriginal ? "查看译文" : "查看原文") : null
      ) : null
    );

    /* 译文状态：一条细提示行，不再占正文里的大块位置 */
    var trStatus = null;
    if (busy) {
      trStatus = el("div", { style: S.trStatus },
        el("span", { style: S.trDot }),
        "正在翻译…"
      );
    } else if (trErr) {
      trStatus = el("div", { style: S.trErr }, trErr);
    } else if (tr) {
      var langName = langLabel(tr.target_language || lang);
      trStatus = el("div", {
        style: Object.assign({}, S.trStatus, showOriginal ? { color: "inherit", opacity: 0.7 } : null),
      },
        el("span", { style: S.trDot }),
        el("span", null, (showOriginal ? "正在显示原文" : "正在显示译文") + (langName ? " · " + langName : "")),
        el("button", {
          style: S.trLink,
          onClick: function () { setShowOriginal(function (v) { return !v; }); },
        }, showOriginal ? "显示译文" : "显示原文"),
        el("button", {
          style: S.trLink,
          onClick: function () { doTranslate(tr.target_language || lang); },
        }, "重新翻译")
      );
    }

    var docKids = [
      el("div", { key: "head", style: S.readerHead },
        el("div", { style: S.readerByline },
          isMobile && detail.subscription_name ? meta(detail.subscription_name, "src") : null,
          isMobile && detail.subscription_name ? meta("·", "src-d") : null,
          detail.author ? meta(detail.author, "au") : null,
          detail.author ? meta("·", "au-d") : null,
          meta(fmtTime(detail), "tm"),
          minutes ? meta("·", "tm-d") : null,
          minutes ? meta("约 " + minutes + " 分钟", "mins") : null,
          detail.filter_kind === "ai" || detail.ai_filter_result === 1
            ? el("span", { style: S.aiBadge }, "历史 AI 已过滤")
            : detail.filter_kind === "score"
              ? el("span", { style: S.aiBadge },
                  "评分过滤 · " + (detail.total_score == null ? "-" : detail.total_score) +
                  "/" + (detail.filter_threshold == null ? "-" : detail.filter_threshold))
              : null,
          noteText ? el("span", { style: S.badgeSoft }, "有注解") : null
        ),
        el("h1", {
          style: Object.assign({}, S.readerTitle, isMobile ? { fontSize: 22 } : null),
        }, title),
        trStatus
      ),
      el("div", { key: "rule", style: S.readerRule }),
    ];

    // 视频站条目：用官方嵌入播放器，不直接播放 CDN 视频文件
    var embed = (detail && detail.video_embed) || current.video_embed || "";
    if (embed) {
      docKids.push(el("div", { key: "video", style: S.readerSection },
        showPlayer
          ? el("div", null,
              el("div", {
                style: {
                  display: "flex", alignItems: "center", justifyContent: "space-between",
                  gap: 8, marginBottom: 6,
                },
              },
                el("span", { style: { fontSize: 12, opacity: 0.6 } }, "官方嵌入播放器"),
                el("button", {
                  style: S.btn,
                  onClick: function () { setShowPlayer(false); },
                }, "收起播放器")
              ),
              el("iframe", {
                src: embed,
                title: "视频播放",
                allow: "autoplay; fullscreen; encrypted-media; picture-in-picture",
                allowFullScreen: true,
                referrerPolicy: "strict-origin-when-cross-origin",
                style: {
                  width: "100%", aspectRatio: "16 / 9", display: "block",
                  border: "1px solid rgba(127,127,127,.35)", borderRadius: 8,
                  background: "#000",
                },
              })
            )
          : el("div", { style: { display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" } },
              el("button", {
                style: Object.assign({}, S.btn, { fontSize: 13 }),
                onClick: function () { setShowPlayer(true); },
              }, "▶ 在面板播放视频"),
              el(InfoTip, {
                text: "使用站方嵌入播放器；无法播放或受地区限制时，点下方「在浏览器打开原文」。",
              })
            )
      ));
    }

    if (detailLoaded) {
      if (content) {
        docKids.push(el("div", {
          key: "ct", className: "airss-reader-body", style: S.readerBody,
          dangerouslySetInnerHTML: { __html: content },
        }));
      } else {
        docKids.push(el("p", { key: "nc", style: S.readerMuted },
          showingTr
            ? "译文为空，试试重新翻译。"
            : "这个源没有给正文，点下方「在浏览器打开原文」看全文。"));
      }
    } else {
      docKids.push(el("div", {
        key: "ld", role: "status", "aria-label": "正文加载中",
        style: { marginTop: 22, display: "flex", flexDirection: "column", gap: 10 },
      }, [100, 96, 88, 62].map(function (w, i) {
        return el("div", {
          key: i,
          style: { height: 12, width: w + "%", borderRadius: 6, background: "rgba(127,127,127,.14)" },
        });
      })));
    }

    docKids.push(el("div", {
      key: "notes",
      ref: function (node) { notesRef.current = node; },
    }, el(NotesEditor, {
      open: noteOpen,
      text: noteText,
      busy: noteBusy,
      hasNote: !!noteText,
      savedAt: noteSavedAt,
      onChange: setNoteText,
      onSave: saveNote,
      onClear: clearNote,
      onToggle: function () { toggleNotes(); },
    })));
    if (noteMsg) {
      docKids.push(el("div", { key: "nm", style: { marginTop: 8, fontSize: 12, opacity: 0.7 } }, noteMsg));
    }

    docKids.push(el("div", { key: "ft", style: S.readerFoot },
      detail.link ? el("a", {
        href: detail.link, target: "_blank", rel: "noreferrer",
        style: S.footLink,
      }, articleIcon("external", { size: 14 }), "在浏览器打开原文") : null,
      el(InfoTip, { text: "快捷键：T 翻译 · N 注解 · J/K 上下篇 · Esc 返回", label: "快捷键" })
    ));

    function navCard(dir) {
      var isPrev = dir < 0;
      var on = isPrev ? props.onPrev : props.onNext;
      var label = isPrev ? "上一篇" : "下一篇";
      var t = isPrev ? props.prevTitle : props.nextTitle;
      return el("button", {
        style: Object.assign(
          {}, S.readerNav, isPrev ? null : S.readerNavNext, on ? null : S.readerNavOff
        ),
        disabled: !on,
        onClick: on || undefined,
        title: label + (isPrev ? "（K）" : "（J）"),
      },
        el("span", { style: S.readerNavLabel },
          isPrev ? articleIcon("prev", { size: 11 }) : null,
          label,
          isPrev ? null : articleIcon("next", { size: 11 })
        ),
        el("span", { style: S.readerNavTitle }, t || (isPrev ? "已经是第一篇" : "已经是最后一篇"))
      );
    }
    if (props.onPrev || props.onNext) {
      docKids.push(el("div", { key: "nav", style: S.readerNavs }, navCard(-1), navCard(1)));
    }

    // 列表不显示重复；被合并的来源在正文之后列出来。
    if (detailLoaded && detail.duplicates && detail.duplicates.length) {
      docKids.push(el("div", { key: "dup", style: S.readerOther },
        el("div", { style: { fontSize: 12, opacity: 0.55, marginBottom: 8 } },
          "其他来源（" + detail.duplicates.length + "）"),
        el("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
          detail.duplicates.map(function (d) {
            return el("a", {
              key: "dup" + d.id,
              href: d.link || "#",
              target: "_blank",
              rel: "noreferrer",
              style: Object.assign({}, S.footLink, {
                whiteSpace: "normal", textAlign: "left", textDecoration: "underline",
              }),
              onClick: function (e) { e.stopPropagation(); },
            }, (d.subscription_name || "订阅 " + d.subscription_id) + " · " + (d.title || d.link || ""));
          })
        )
      ));
    }
    if (detailLoaded && detail.duplicate_of_article) {
      var canon = detail.duplicate_of_article;
      docKids.push(el("div", { key: "dupo", style: { marginTop: 14, fontSize: 12.5, opacity: 0.7 } },
        "该条重复自：",
        el("a", {
          href: canon.link || "#", target: "_blank", rel: "noreferrer",
          style: { color: "inherit" },
        }, (canon.subscription_name || "") + " · " + (canon.title || canon.link || ""))
      ));
    }

    return el("div", {
      style: Object.assign({}, S.readerOverlay, isMobile ? S.readerOverlayMobile : null),
      onClick: function (e) { if (e.target === e.currentTarget) props.onClose(); },
    },
      el("div", {
        style: Object.assign({}, S.readerPanel, isMobile ? S.readerPanelMobile : null),
      },
        langOpen ? el("div", {
          key: "mask", style: S.langPopMask,
          onClick: function () { setLangOpen(false); },
        }) : null,
        el("div", { style: Object.assign({}, S.readerBar, isMobile ? S.readerBarMobile : null) },
          el("div", { style: S.readerBarLeft },
            isMobile ? el("button", {
              style: S.readerHitMobile,
              onClick: props.onClose,
              title: "返回列表",
              "aria-label": "返回列表",
            }, el("span", { style: S.readerBackVisualMobile },
              articleIcon("back", { size: 15 }), "返回"))
              : iconButton("back", "返回列表（Esc）", props.onClose, 16),
            detail.subscription_name && !isMobile ? el("span", { style: S.readerSource },
              el("span", { style: S.readerFav }, (detail.subscription_name || "?").slice(0, 1)),
              el("span", { style: S.readerSrcName }, detail.subscription_name)
            ) : null
          ),
          el("div", { style: S.readerBarRight },
            !isMobile && props.onPrev ? iconButton("prev", "上一篇（K）", props.onPrev) : null,
            !isMobile && props.onNext ? iconButton("next", "下一篇（J）", props.onNext) : null,
            !isMobile ? el("span", { style: S.readerSep }) : null,
            translateControl,
            !isMobile ? iconButton("note", "注解（N）", function () { toggleNotes(); }) : null,
            !isMobile && props.renderActions ? props.renderActions(detail, { gap: 2 }) : null,
            isMobile ? el("button", {
              style: S.readerHitMobile,
              onClick: props.onClose,
              title: "关闭（Esc）",
              "aria-label": "关闭",
            }, el("span", { style: S.readerCloseVisualMobile },
              articleIcon("close", { size: 15 })))
              : iconButton("close", "关闭（Esc）", props.onClose)
          )
        ),
        el("div", { style: Object.assign({}, S.readerScroll, isMobile ? S.readerScrollMobile : null) },
          el("div", {
            style: Object.assign({}, S.readerDoc, isMobile ? { padding: "20px 4px 48px" } : null),
          }, docKids)
        ),
        isMobile ? el("div", { key: "bottom", style: S.readerBottom },
          el("div", { style: S.readerBottomActs },
            props.renderActions ? props.renderActions(detail, {
              gap: 0, flexWrap: "nowrap", flex: 1, justifyContent: "space-around",
            }) : null
          ),
          iconButton("note", "注解（N）", function () { toggleNotes(); }, 16)
        ) : null
      )
    );
  }

  /* 焦点页独立于 BoardPage 的列表状态；只通过 props 与现有路由/详情交互。 */
  function FocusPage(props) {
    props = props || {};
    var statePair = useState({ loading: true, data: null, error: "" });
    var focusState = statePair[0], setFocusState = statePair[1];
    var unreadFilter = useState(function () { return readStored("airss.focusUnread", "0") === "1"; });
    var unreadOnly = unreadFilter[0];
    var collapsePair = useState({});
    var collapsed = collapsePair[0], setCollapsed = collapsePair[1];
    var box = useState(function () {
      return {
        current: {
          alive: true, request: 0, data: null, nodes: {}, seen: {}, busy: {},
          collapsed: {}, lastY: null, suppressUntil: 0,
          markReports: null, scan: null,
        },
      };
    })[0];
    box.current.data = focusState.data;
    box.current.collapsed = collapsed;
    box.current.unreadOnly = unreadOnly;

    function reportRead(report) {
      return !!(report && (report.read || report.is_read || report.delivered));
    }

    function allEvents(groups) {
      var list = [];
      (groups || []).forEach(function (group) {
        (group.events || []).forEach(function (event) { list.push(event); });
      });
      return list;
    }

    function preserveViewport(preferredId) {
      var current = box.current;
      current.suppressUntil = Date.now() + 180;
      if (typeof window === "undefined") return;
      var host = current.host || window;
      var bounds = host === window
        ? { top: 0, bottom: window.innerHeight }
        : (function () {
            var rect = host.getBoundingClientRect();
            var top = rect.top + host.clientTop;
            return { top: top, bottom: top + host.clientHeight };
          })();
      var anchor = preferredId != null ? current.nodes[String(preferredId)] : null;
      var anchorRect = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null;
      if (!anchorRect || anchorRect.bottom <= bounds.top || anchorRect.top >= bounds.bottom) {
        anchor = null;
        anchorRect = null;
        Object.keys(current.nodes).some(function (id) {
          var node = current.nodes[id];
          if (!node || !node.getBoundingClientRect) return false;
          var rect = node.getBoundingClientRect();
          if (rect.bottom <= bounds.top || rect.top >= bounds.bottom) return false;
          anchor = node;
          anchorRect = rect;
          return true;
        });
      }
      if (!anchor || !anchorRect) return;
      var oldTop = anchorRect.top;
      var raf = window.requestAnimationFrame || function (fn) { return window.setTimeout(fn, 0); };
      raf(function () {
        raf(function () {
          if (!anchor || !anchor.getBoundingClientRect || !anchor.isConnected) return;
          var delta = anchor.getBoundingClientRect().top - oldTop;
          if (Math.abs(delta) <= 1) return;
          if (host === window) window.scrollBy(0, delta);
          else host.scrollTop += delta;
        });
      });
    }

    function syncCollapse(groups) {
      var current = box.current;
      var previousCollapsed = current.collapsed || {};
      var nextCollapsed = {};
      allEvents(groups).forEach(function (event) {
        var eventId = String(event.id);
        nextCollapsed[eventId] = previousCollapsed[eventId] !== false;
      });
      var changed = Object.keys(nextCollapsed).some(function (id) {
        return previousCollapsed[id] !== nextCollapsed[id];
      });
      if (current.data && changed) preserveViewport();
      current.collapsed = nextCollapsed;
      setCollapsed(nextCollapsed);
    }

    function loadFocus(silent) {
      var requestId = ++box.current.request;
      if (!silent) {
        setFocusState(function (previous) {
          return Object.assign({}, previous, { loading: !previous.data, error: "" });
        });
      }
      return fetchJSON(API + "/board/focus" + (box.current.unreadOnly ? "?unread_only=true" : ""))
        .then(function (data) {
          if (!box.current.alive || requestId !== box.current.request) return;
          syncCollapse(data.groups);
          setFocusState({ loading: false, data: data, error: "" });
        })
        .catch(function (error) {
          if (!box.current.alive || requestId !== box.current.request) return;
          setFocusState(function (previous) {
            return Object.assign({}, previous, {
              loading: false,
              error: (error && error.message) || "读取今日焦点失败",
            });
          });
        });
    }

    function updateReportsRead(ids, read) {
      var idSet = {};
      ids.forEach(function (id) { idSet[String(id)] = true; });
      setFocusState(function (previous) {
        if (!previous.data) return previous;
        var nextData = Object.assign({}, previous.data, {
          groups: previous.data.groups.map(function (group) {
            return Object.assign({}, group, {
              events: (group.events || []).map(function (event) {
                return Object.assign({}, event, {
                  reports: (event.reports || []).map(function (report) {
                    return idSet[String(report.id)]
                      ? Object.assign({}, report, { read: !!read, is_read: !!read })
                      : report;
                  }),
                });
              }),
            });
          }),
        });
        return Object.assign({}, previous, { data: nextData });
      });
    }

    function markReports(ids, eventId) {
      var unique = [];
      var seenIds = {};
      (ids || []).forEach(function (id) {
        if (id == null || seenIds[String(id)]) return;
        seenIds[String(id)] = true;
        unique.push(id);
      });
      if (!unique.length) return Promise.resolve();
      unique = unique.filter(function (id) { return !box.current.busy[String(id)]; });
      if (!unique.length) return Promise.resolve();
      unique.forEach(function (id) { box.current.busy[String(id)] = true; });
      updateReportsRead(unique, true);
      var imageGroup = box.current.data.groups.some(function (group) {
        return group.image && group.events.some(function (event) { return String(event.id) === String(eventId); });
      });
      return postJSON(API + "/board/read-many", { ids: unique, images: imageGroup })
        .then(function (response) {
          if (response && (response.ok === false || response.available === false)) {
            throw new Error("批量标记已读暂不可用");
          }
          unique.forEach(function (id) { delete box.current.busy[String(id)]; });
          if (eventId != null) delete box.current.seen[String(eventId)];
          return loadFocus(true);
        })
        .catch(function (error) {
          unique.forEach(function (id) { delete box.current.busy[String(id)]; });
          updateReportsRead(unique, false);
          setFocusState(function (previous) {
            return Object.assign({}, previous, {
              error: (error && error.message) || "标记已读失败",
            });
          });
          return loadFocus(true);
        });
    }

    function scanScroll() {
      var current = box.current;
      if (typeof window === "undefined") return;
      var host = current.host;
      if (!host) return;
      var y = host === window ? window.scrollY : host.scrollTop;
      var down = current.lastY != null && y > current.lastY + 1;
      current.lastY = y;
      var data = current.data;
      if (!data) return;
      if (!data.scroll_read) {
        current.seen = {};
        return;
      }
      if (Date.now() < current.suppressUntil) return;
      var bounds = host === window ? { top: 0, bottom: window.innerHeight } : host.getBoundingClientRect();
      var byId = {};
      allEvents(data.groups).forEach(function (event) { byId[event.id] = event; });
      Object.keys(current.nodes).forEach(function (id) {
        var node = current.nodes[id];
        if (!node || !node.getBoundingClientRect) return;
        var summary = node.querySelector(".airss-focus-summary");
        if (!summary) return;
        var rect = summary.getBoundingClientRect();
        var snapshot = current.seen[id];
        if (rect.bottom <= bounds.top && down && snapshot && snapshot.ids.length) {
          if (current.markReports) current.markReports(snapshot.ids, id);
          delete current.seen[id];
          return;
        }
        if (!snapshot && rect.bottom > bounds.top && rect.top < bounds.bottom) {
          var event = byId[id];
          if (!event) return;
          var unreadIds = (event.reports || []).filter(function (report) {
            return !reportRead(report);
          }).map(function (report) { return report.id; });
          if (unreadIds.length) current.seen[id] = { ids: unreadIds.slice() };
        }
      });
    }
    box.current.markReports = markReports;
    box.current.scan = scanScroll;

    useEffect(function () {
      var current = box.current;
      current.alive = true;
      // Desktop/Webapp 在路由容器内滚动，旧 dashboard 可能使用窗口。
      var parent = current.root.parentElement;
      while (parent && parent !== document.body && !/auto|scroll|overlay/.test(getComputedStyle(parent).overflowY)) {
        parent = parent.parentElement;
      }
      current.host = parent && parent !== document.body ? parent : window;
      loadFocus(true);
      var timer = window.setInterval(function () {
        if (!document.hidden) loadFocus(true);
      }, 30000);
      function onVisible() {
        if (!document.hidden) loadFocus(true);
      }
      function onScroll() {
        if (current.scan) current.scan();
      }
      document.addEventListener("visibilitychange", onVisible);
      window.addEventListener("focus", onVisible);
      current.host.addEventListener("scroll", onScroll, { passive: true });
      return function () {
        current.alive = false;
        current.request += 1;
        window.clearInterval(timer);
        document.removeEventListener("visibilitychange", onVisible);
        window.removeEventListener("focus", onVisible);
        current.host.removeEventListener("scroll", onScroll);
      };
    }, []);

    useEffect(function () {
      if (!focusState.data) return undefined;
      var raf = window.requestAnimationFrame || function (fn) { return window.setTimeout(fn, 0); };
      var id = raf(function () { if (box.current.scan) box.current.scan(); });
      return function () {
        if (window.cancelAnimationFrame) window.cancelAnimationFrame(id);
        else window.clearTimeout(id);
      };
    }, [focusState.data]);

    function toggleEvent(eventId) {
      preserveViewport(eventId);
      var next = Object.assign({}, box.current.collapsed);
      next[String(eventId)] = !next[String(eventId)];
      box.current.collapsed = next;
      setCollapsed(next);
    }

    function openArticle(item, images) {
      if (typeof props.onArticle === "function") props.onArticle(item, images);
      window.setTimeout(function () {
        if (box.current.alive) loadFocus(true);
      }, 700);
    }

    var data = focusState.data;
    var groups = data && Array.isArray(data.groups) ? data.groups : [];
    if (unreadOnly) {
      groups = groups.map(function (group) {
        return Object.assign({}, group, { events: group.events.filter(function (event) {
          return event.reports.some(function (report) { return !reportRead(report); });
        }) });
      });
    }
    var pending = data ? (Number(data.pending) || 0) : 0;
    var modelState = data && data.model_state ? data.model_state : "unknown";
    var eventsCount = allEvents(groups).length;
    var notices = [];
    if (data && !data.enabled) {
      notices.push(el("div", { key: "disabled", className: "airss-focus-notice", "data-tone": "warning" },
        "智能阅读尚未开启。开启后会从最近 24 小时符合条件的未读文章开始分析。 ",
        el("button", { type: "button", className: "airss-focus-btn", onClick: props.onSettings }, "前往设置")));
    } else if (data && modelState === "unavailable") {
      notices.push(el("div", { key: "model", className: "airss-focus-notice", "data-tone": "warning" },
        "请在 Hermes 辅助模型中配置 airss_reading 与 airss_summary。文章会保留在待分析队列，模型可用后继续处理。 ",
        el("button", { type: "button", className: "airss-focus-btn", onClick: props.onSettings }, "查看设置")));
    } else if (data && modelState === "unknown") {
      notices.push(el("div", { key: "unknown", className: "airss-focus-notice" },
        (pending ? "待分析 " + pending + " 篇；" : "") +
          "模型状态尚未确认。后台就绪后会开始分析，时间阅读不受影响。"));
    }
    if (data && data.enabled && pending > 0 && modelState !== "unavailable" && modelState !== "unknown") {
      notices.push(el("div", { key: "pending", className: "airss-focus-notice" },
        "待分析 " + pending + " 篇。攒批由所属 profile 的后台调度执行，不会因打开本页重复触发。"));
    }

    var groupNodes = groups.filter(function (group) { return group.events.length; }).map(function (group) {
      var eventNodes = (group.events || []).map(function (event) {
        var eventId = String(event.id);
        var reports = event.reports || [];
        var unread = reports.filter(function (report) { return !reportRead(report); });
        var isCollapsed = collapsed[eventId] !== false;
        var sources = Array.isArray(event.sources) ? event.sources.filter(function (source) {
          return typeof source === "string" && source;
        }) : [];
        if (!sources.length) {
          sources = reports.map(function (report) { return report.subscription_name || ""; })
            .filter(function (source, index, list) { return source && list.indexOf(source) === index; });
        }
        var sourceLine = [sources.join("、"), event.last_report_at && fmtDateValue(event.last_report_at)].filter(Boolean).join(" · ");
        return el("article", {
          key: eventId,
          className: "airss-focus-event",
          "data-read": unread.length ? "false" : "true",
          "data-airss-focus-event": eventId,
          ref: function (node) {
            if (node) box.current.nodes[eventId] = node;
            else delete box.current.nodes[eventId];
          },
        },
          el("div", { className: "airss-focus-event-head" },
            el("div", { className: "airss-focus-event-title" }, event.title || "（无标题）"),
            event.score != null ? el("span", { className: "airss-focus-score" }, Number(event.score) + " 分") : null
          ),
          event.summary ? el(FocusSummary, { text: event.summary, beforeToggle: function () { preserveViewport(eventId); } })
            : el("div", { className: "airss-focus-summary airss-focus-meta" }, "暂无事件概况"),
          sourceLine ? el("div", { className: "airss-focus-meta airss-focus-source", title: sourceLine }, sourceLine) : null,
          el("div", { className: "airss-focus-event-foot" },
            el("button", {
              type: "button", className: "airss-focus-btn", disabled: !reports.length,
              "aria-expanded": !isCollapsed,
              onClick: function () { toggleEvent(eventId); },
            }, (isCollapsed ? "› 相关报道 " : "⌄ 收起报道 ") + reports.length),
            el("span", { className: "airss-focus-meta" }, unread.length + " 未读"),
            unread.length ? el("button", {
              type: "button", className: "airss-focus-btn", style: { marginLeft: "auto" },
              onClick: function () {
                markReports(unread.map(function (report) { return report.id; }), eventId);
              },
            }, "全部标为已读") : null
          ),
          !isCollapsed ? el("div", { className: "airss-focus-reports" },
            reports.length ? reports.map(function (report) {
              return el("button", {
                key: report.id,
                type: "button",
                className: "airss-focus-report",
                onClick: function () { openArticle(report, !!group.image); },
              },
                el("span", { className: "airss-focus-report-title" }, report.title || "（无标题）"),
                el("span", { className: "airss-focus-report-info" },
                  report.subscription_name ? el("span", {
                    className: "airss-focus-meta airss-focus-report-source", title: report.subscription_name,
                  }, report.subscription_name) : null,
                  report.fetched_at ? el("span", { className: "airss-focus-meta" }, fmtDateValue(report.fetched_at)) : null,
                  el("span", { className: "airss-focus-report-state" }, reportRead(report) ? "已读" : "未读")
                )
              );
            }) : el("div", { className: "airss-focus-meta" }, "暂无可展开的独立报道")
          ) : null
        );
      });
      return el("section", { key: String(group.id), className: "airss-focus-group" },
        el("div", { className: "airss-focus-group-head" },
          el("span", { className: "airss-focus-group-name" }, group.name || ("分组 " + group.id)),
          el("span", { className: "airss-focus-group-count" }, (group.events || []).length + " 个焦点事件")
        ),
        el("div", { className: "airss-focus-grid" }, eventNodes)
      );
    });

    return el("div", { className: "airss-focus", ref: function (node) { box.current.root = node; } },
      el("div", { className: "airss-focus-head" },
        el("span", { className: "airss-focus-title" }, "今日焦点"),
        data ? el("span", { className: "airss-focus-status" },
          (data.enabled ? "智能阅读已开启" : "智能阅读未开启") + " · 待分析 " + pending + " · 事件 " + eventsCount) : null,
        el("div", { className: "airss-focus-actions" },
          el("label", { className: "airss-focus-btn", style: { display: "inline-flex", alignItems: "center", gap: 5 } },
            el("input", { type: "checkbox", checked: unreadOnly, onChange: function (e) {
              var checked = e.target.checked;
              box.current.seen = {};
              box.current.lastY = null;
              box.current.unreadOnly = checked;
              unreadFilter[1](checked);
              writeStored("airss.focusUnread", checked ? "1" : "0");
              loadFocus(false);
            } }), "仅看未读"),
          el("button", { type: "button", className: "airss-focus-btn", disabled: focusState.loading, onClick: function () { loadFocus(false); } },
            focusState.loading && !data ? "加载中…" : "刷新"),
          el("button", { type: "button", className: "airss-focus-btn", onClick: props.onBoard }, "展板"),
          el("button", { type: "button", className: "airss-focus-btn", onClick: props.onSettings }, "设置")
        )
      ),
      focusState.error ? el("div", { className: "airss-focus-error" }, focusState.error) : null,
      !data && focusState.loading ? el("div", { className: "airss-focus-notice" }, "正在读取今日焦点…") : null,
      data && data.available === false ? el("div", { className: "airss-focus-notice", "data-tone": "warning" },
        data.error || "airss 数据库暂不可用。请先在展板完成一次抓取或稍后刷新。",
        el("button", { type: "button", className: "airss-focus-btn", onClick: props.onBoard }, "前往展板")) : null,
      notices,
      data && data.available !== false && !eventsCount ? el("div", { className: "airss-focus-notice" },
        unreadOnly && data.enabled ? "暂无未读焦点，取消「仅看未读」可回看全部事件。" :
        pending ? "焦点正在积累；普通展板仍可按时间继续阅读。" : "最近 24 小时暂无焦点事件。你仍可前往展板阅读完整信息流。",
        " ", el("button", { type: "button", className: "airss-focus-btn", onClick: props.onBoard }, "打开展板")) : null,
      groupNodes
    );
  }

  function FocusSummary(props) {
    var expanded = useState(false);
    return el("button", {
      type: "button", className: "airss-focus-summary", "aria-expanded": expanded[0],
      title: expanded[0] ? "收起概况" : "查看完整概况",
      onClick: function () { props.beforeToggle(); expanded[1](!expanded[0]); },
    }, props.text);
  }

  function ReadingSettingsCard(props) {
    var reading = props.reading || {};
    var busyState = useState(false);
    var busy = busyState[0], setBusy = busyState[1];
    var savedState = useState(false);
    var saved = savedState[0], setSaved = savedState[1];
    var enabledState = useState(!!reading.enabled);
    var enabled = enabledState[0], setEnabled = enabledState[1];
    useEffect(function () { setEnabled(!!(props.reading || {}).enabled); }, [props.reading]);

    function save() {
      setBusy(true);
      setSaved(false);
      requestJSON("PUT", API + "/board/settings/reading", { enabled: !!enabled })
        .then(function (response) {
          if (response && response.ok === false) throw new Error("保存未完成");
          setSaved(true);
          if (props.onSaved) props.onSaved();
        })
        .catch(function (e) { props.onError("保存智能阅读开关失败：" + (e.message || e)); })
        .then(function () { setBusy(false); });
    }

    return el("div", { style: S.groupCard },
      el("div", { style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 15 } },
        "智能阅读",
        el(InfoTip, {
          text: "开启后启动评分候选收集、分组攒批评分、评分过滤与今日焦点刷新。" +
            "关闭后停止新的评分和焦点请求；未评分文章正常显示，已有评分仍用于过滤与智能排序。" +
            "重新开启不会重置首启时间边界，也不会无范围回填历史文章。",
        })
      ),
      el("div", { style: { display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" } },
        el("span", { style: S.label }, "启用智能阅读"),
        el("button", {
          type: "button",
          style: Object.assign({}, S.switchBtn, enabled ? S.switchOn : null),
          "aria-pressed": enabled ? "true" : "false",
          onClick: function () { setSaved(false); setEnabled(!enabled); },
        }, enabled ? "开" : "关"),
        el("span", { style: Object.assign({}, S.label, { marginLeft: 8 }) }, "滚动已读"),
        el("button", {
          type: "button",
          style: Object.assign({}, S.switchBtn, props.scrollRead ? S.switchOn : null),
          "aria-pressed": props.scrollRead ? "true" : "false",
          onClick: function () { props.onScrollRead(!props.scrollRead); },
        }, props.scrollRead ? "开" : "关"),
        el("button", { type: "button", style: S.btn, disabled: busy, onClick: save },
          busy ? "保存中…" : "保存开关"),
        saved ? el("span", { style: { fontSize: 12, opacity: 0.7 } }, "已保存") : null
      ),
      el("div", { style: S.note },
        "新文章始终立即可读；评分只处理未读、未推送的文章，不阻塞推送与每日总结。")
    );
  }

  function PromptReview(props) {
    var dialog = useState(function () { return { current: null }; })[0];
    var request = useState(function () { return { id: 0 }; })[0];
    var mode = useState("history"), history = mode[0] === "history";
    var result = useState(null), data = result[0];
    var busy = useState(false), error = useState("");
    var selected = useState(0), compare = useState(-1);
    var versions = data && data.versions || [];
    var candidate = history ? versions[selected[0]] && versions[selected[0]].prompt : data && data.preference;
    var emptyLabel = props.kind === "preference" ? "（未设置偏好）" : props.groupId ? "（继承全局）" : "（使用内置默认）";

    function close() {
      request.id++;
      dialog.current.close();
    }
    function load(suggestion) {
      var id = ++request.id;
      busy[1](true);
      error[1]("");
      var url = API + "/board/prompt-history?kind=" + props.kind + (props.groupId ? "&group_id=" + props.groupId : "");
      var pending = suggestion ? postJSON(API + "/board/preference-suggestion", {
        group_id: props.groupId, preference: props.value,
      }) : fetchJSON(url);
      pending.then(function (response) {
        if (id !== request.id || !dialog.current) return;
        if (!response || (suggestion ? !response.preference : !Array.isArray(response.versions))) {
          throw new Error("返回内容不可用，请重试");
        }
        result[1](response);
        if (!suggestion && response.versions.length > 1 && response.versions[0].prompt === props.value) selected[1](1);
        busy[1](false);
      }).catch(function (e) {
        if (id !== request.id || !dialog.current) return;
        error[1](e.message || String(e));
        busy[1](false);
      });
    }
    function open(view) {
      mode[1](view);
      selected[1](0); compare[1](-1);
      result[1](null); error[1](""); busy[1](false);
      dialog.current.showModal();
      if (view === "history") load(false);
    }
    function column(label, choice, text, allowDraft) {
      return el("div", { style: { minWidth: 0 } },
        el("div", { style: S.note }, label),
        history ? el("select", {
          "aria-label": label, style: Object.assign({}, S.smallSelect, { width: "100%" }), value: choice[0],
          onChange: function (e) { choice[1](Number(e.target.value)); },
        }, allowDraft ? el("option", { value: -1 }, "当前编辑内容") : null,
          versions.map(function (v, i) {
            return el("option", { key: i, value: i }, (i + 1) + " · " + new Date(v.saved_at).toLocaleString() + (v.prompt ? "" : " · 已清空"));
          })) : null,
        el("div", { style: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", lineHeight: 1.6, fontSize: 13,
          padding: 10, marginTop: 6, background: "rgba(127,127,127,.08)", maxHeight: "42vh", overflowY: "auto", borderRadius: 8 } }, text || emptyLabel)
      );
    }
    return el(React.Fragment, null,
      el("button", { type: "button", style: S.btn, disabled: props.disabled, onClick: function () { open("history"); } }, "历史版本"),
      props.kind === "preference" ? el("button", {
        type: "button", style: S.btn, disabled: props.disabled, onClick: function () { open("feedback"); },
      }, "根据反馈优化") : null,
      el("dialog", {
        ref: dialog, "aria-label": history ? "历史版本" : "根据反馈优化", onCancel: close,
        style: { margin: "auto", width: "min(860px, 94vw)", boxSizing: "border-box", padding: 18, maxHeight: "90vh",
          background: "var(--background, #1c1c1e)", color: "inherit", border: "1px solid rgba(127,127,127,.4)", borderRadius: 12 },
      },
        el("strong", null, (history ? "历史版本" : "根据反馈优化") + " · " + props.label),
        el("p", { style: S.note }, history ? "保留最近 10 个版本。恢复会替换编辑框内容，保存后生效。" :
          "生成时将本组最近抓取的喜欢、不感兴趣和收藏文章（每类最多 20 篇）的标题、反馈标记及当前偏好发给 airss_reading。确认回填并保存后才影响后续评分。"),
        busy[0] ? el("p", { role: "status" }, history ? "读取中…" : "正在分析阅读反馈…") : null,
        error[0] ? el("p", { role: "alert", style: S.errorNote }, error[0]) : null,
        history && data && !versions.length ? el("p", null, "暂无历史版本，修改并保存后会在这里记录。") : null,
        !history && data ? el("p", { style: S.note }, "喜欢 " + data.counts.liked + " · 不感兴趣 " + data.counts.disliked + " · 收藏 " + data.counts.starred) : null,
        typeof candidate === "string" ? el("div", { style: { display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,280px),1fr))" } },
          column(history ? "对比基准" : "当前偏好", compare, compare[0] < 0 ? props.value : versions[compare[0]].prompt, true),
          column(history ? "待恢复版本" : "建议偏好", selected, candidate, false)
        ) : null,
        el("div", { style: { display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 12 } },
          el("button", { type: "button", style: S.btn, onClick: close }, "取消"),
          !history && !data ? el("button", { type: "button", style: S.btn, disabled: busy[0], onClick: function () { load(true); } }, "生成建议") : null,
          typeof candidate === "string" ? el("button", {
            type: "button", style: S.btn, disabled: candidate === props.value,
            onClick: function () { close(); props.onChange(candidate); },
          }, history ? "恢复到编辑框" : "确认回填") : null
        )
      )
    );
  }

  function PromptRewrite(props) {
    var dialog = useState(function () { return { current: null }; })[0];
    var instruction = useState("");
    var busy = useState(false);
    var error = useState("");
    var undo = useState(null);
    var request = useState(function () { return { id: 0 }; })[0];
    var label = { score: "标题评分", summary: "每日总结", preference: "个人兴趣偏好" }[props.kind];

    function cancel() {
      request.id++;
      busy[1](false);
      dialog.current.close();
    }

    function submit() {
      if (busy[0] || !instruction[0].trim()) return;
      var id = ++request.id;
      busy[1](true);
      error[1]("");
      postJSON(API + "/board/prompt-rewrite", {
        kind: props.kind, instruction: instruction[0].trim(),
        prompt: props.value.trim() || props.fallback || "",
      }).then(function (data) {
        if (!dialog.current || id !== request.id) return;
        if (!data || typeof data.prompt !== "string" || !data.prompt.trim()) throw new Error("模型没有返回提示词");
        undo[1]({ before: props.value, after: data.prompt });
        props.onChange(data.prompt);
        instruction[1]("");
        cancel();
      }).catch(function (e) {
        if (!dialog.current || id !== request.id) return;
        error[1](e.message || String(e));
        busy[1](false);
      });
    }

    return el(React.Fragment, null,
      el("button", {
        type: "button", style: S.btn, disabled: props.disabled,
        onClick: function () { error[1](""); dialog.current.showModal(); },
      }, "AI 请求"),
      el(PromptReview, Object.assign({}, props, { label: label })),
      undo[0] && props.value === undo[0].after ? el("button", {
        type: "button", style: S.btn, disabled: props.disabled,
        onClick: function () { props.onChange(undo[0].before); undo[1](null); },
      }, "撤销 AI 修改") : null,
      el("dialog", {
        ref: dialog, "aria-label": "AI 请求 · " + label,
        onCancel: function (e) { e.preventDefault(); cancel(); },
        style: { margin: "auto", width: "min(480px, 90vw)", boxSizing: "border-box", padding: 18,
          background: "var(--background, #1c1c1e)", color: "inherit", border: "1px solid rgba(127,127,127,.4)", borderRadius: 12 },
      },
        el("strong", null, "AI 请求 · " + label),
        el("p", { style: S.note }, "将要求和当前内容发送给标题评分模型（airss_reading）。结果仅回填，需手动保存。"),
        el("textarea", {
          style: S.textarea, value: instruction[0], disabled: busy[0], "aria-label": "修改要求",
          placeholder: "请输入希望增加、删除或调整的内容…",
          onChange: function (e) { instruction[1](e.target.value); },
        }),
        error[0] ? el("div", { role: "alert", className: "airss-focus-error" }, error[0]) : null,
        el("div", { style: { display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 } },
          el("button", { type: "button", style: S.btn, onClick: cancel }, "取消"),
          el("button", { type: "button", style: S.btn, disabled: busy[0] || !instruction[0].trim(), onClick: submit },
            busy[0] ? "生成中…" : "生成并回填")
        )
      )
    );
  }

  function TitleScoringSettingsCard(props) {
    var reading = props.reading || {};
    var params = Object.assign({}, reading.params || {});
    var title = reading.title || {};
    var specs = [
      ["batch_size", "每批文章数量", 1, 500],
      ["max_wait_hours", "最长等待（小时）", 1, 168],
      ["min_batch", "超时最低文章数量", 1, 500],
      ["filter_min_score", "评分过滤最低分", 0, 100],
    ];
    var draftState = useState(function () {
      return specs.reduce(function (out, spec) {
        out[spec[0]] = String(params[spec[0]] == null ? "" : params[spec[0]]);
        return out;
      }, {});
    });
    var draft = draftState[0], setDraft = draftState[1];
    var promptState = useState(title.prompt || "");
    var prompt = promptState[0], setPrompt = promptState[1];
    var busyState = useState(false);
    var busy = busyState[0], setBusy = busyState[1];
    var savedState = useState("");
    var saved = savedState[0], setSaved = savedState[1];
    var errorState = useState("");
    var error = errorState[0], setError = errorState[1];

    useEffect(function () {
      setDraft(specs.reduce(function (out, spec) {
        out[spec[0]] = String(params[spec[0]] == null ? "" : params[spec[0]]);
        return out;
      }, {}));
      setPrompt((props.reading && props.reading.title && props.reading.title.prompt) || "");
    }, [props.reading]);

    function saveParams() {
      var values = {};
      try {
        specs.forEach(function (spec) {
          var raw = String(draft[spec[0]] || "").trim();
          var number = Number(raw);
          if (!raw || !isFinite(number) || Math.floor(number) !== number ||
              number < spec[2] || number > spec[3]) {
            throw new Error(spec[1] + "需为 " + spec[2] + "–" + spec[3] + " 的整数");
          }
          values[spec[0]] = number;
        });
        if (values.min_batch > values.batch_size) {
          throw new Error("超时最低文章数量不能超过每批文章数量");
        }
      } catch (validationError) {
        setError(validationError.message || "请检查评分参数");
        return;
      }
      setBusy(true); setSaved(""); setError("");
      requestJSON("PUT", API + "/board/settings/reading", { params: values })
        .then(function () { setSaved("参数已保存"); if (props.onSaved) props.onSaved(); })
        .catch(function (e) { setError("保存评分参数失败：" + (e.message || e)); })
        .then(function () { setBusy(false); });
    }

    function savePrompt() {
      setBusy(true); setSaved(""); setError("");
      postJSON(API + "/board/settings/reading/title-prompt", { prompt: String(prompt || "") })
        .then(function () { setSaved("提示词已保存"); if (props.onSaved) props.onSaved(); })
        .catch(function (e) { setError("保存评分提示词失败：" + (e.message || e)); })
        .then(function () { setBusy(false); });
    }

    return el("div", { style: S.groupCard },
      el("div", { style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 15 } },
        "标题评分",
        el(InfoTip, {
          text: "全局评分提示词定义文章价值标准；可在订阅源的分组设置中单独覆盖。" +
            "程序会自动附加个人兴趣偏好、近期事件索引、文章列表与 JSON 返回约束。" +
            "留空保存 = 恢复内置默认提示词。修改只影响后续评分批次。",
        })
      ),
      el("div", { style: Object.assign({}, S.note, { marginBottom: 4 }) },
        "当前提示词来源：" + ({ group: "分组自定义", global: "全局自定义", default: "内置默认" }[title.prompt_source] || "内置默认")),
      el("textarea", {
        style: Object.assign({}, S.textarea, { minHeight: 120 }),
        value: prompt,
        placeholder: "留空使用内置默认评分标准",
        onChange: function (e) { setPrompt(e.target.value); setSaved(""); },
      }),
      el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 } },
        el("button", { type: "button", style: S.btn, disabled: busy, onClick: savePrompt },
          busy ? "保存中…" : "保存全局评分提示词"),
        el(PromptRewrite, { kind: "score", value: prompt, fallback: title.default_prompt, disabled: busy,
          onChange: function (value) { setPrompt(value); setSaved(""); } }),
        el("button", {
          type: "button", style: S.btn,
          onClick: function () { setPrompt(""); setSaved(""); },
        }, "清空并恢复默认"),
        title.default_prompt ? el("details", null,
          el("summary", { style: { fontSize: 12, cursor: "pointer", opacity: 0.75 } }, "查看内置默认提示词"),
          el("pre", {
            style: {
              whiteSpace: "pre-wrap", fontSize: 12, lineHeight: 1.6, opacity: 0.8,
              border: "1px solid rgba(127,127,127,.3)", borderRadius: 8, padding: 10, marginTop: 6,
            },
          }, title.default_prompt)) : null
      ),
      el("div", { className: "airss-focus-settings-grid", style: { marginTop: 10 } },
        specs.map(function (spec) {
          return el("label", { key: spec[0], className: "airss-focus-field" },
            el("span", null, spec[1]),
            el("input", {
              className: "airss-focus-input", type: "number", step: 1,
              min: spec[2], max: spec[3], value: draft[spec[0]],
              onChange: function (e) {
                setDraft(function (prev) { return Object.assign({}, prev, { [spec[0]]: e.target.value }); });
                setSaved("");
              },
            })
          );
        })
      ),
      el("div", { style: S.note }, "分组可单独覆盖这四项参数；0 分的过滤阈值是有效覆盖值。"),
      error ? el("div", { style: S.errorNote, role: "alert" }, error) : null,
      el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 8 } },
        el("button", { type: "button", style: S.btn, disabled: busy, onClick: saveParams },
          busy ? "保存中…" : "保存全局评分参数"),
        saved ? el("span", { style: { fontSize: 12, opacity: 0.7 } }, saved) : null
      )
    );
  }

  function FocusSettingsCard(props) {
    var reading = props.reading || {};
    var params = Object.assign({}, reading.params || {});
    var specs = [
      ["focus_min_score", "焦点最低分", 0, 100],
      ["focus_max_events", "每组最大事件数量", 1, 50],
      ["focus_max_reports", "每事件概况参考文章数", 1, 5],
      ["focus_report_chars", "单篇正文参考字数", 1, 4000],
    ];
    var draftState = useState(function () {
      return specs.reduce(function (out, spec) {
        out[spec[0]] = String(params[spec[0]] == null ? "" : params[spec[0]]);
        return out;
      }, {});
    });
    var draft = draftState[0], setDraft = draftState[1];
    var busyState = useState(false);
    var busy = busyState[0], setBusy = busyState[1];
    var savedState = useState(false);
    var saved = savedState[0], setSaved = savedState[1];
    var errorState = useState("");
    var error = errorState[0], setError = errorState[1];

    useEffect(function () {
      setDraft(specs.reduce(function (out, spec) {
        out[spec[0]] = String(params[spec[0]] == null ? "" : params[spec[0]]);
        return out;
      }, {}));
    }, [props.reading]);

    function save() {
      var values = {};
      try {
        specs.forEach(function (spec) {
          var number = Number(String(draft[spec[0]] || "").trim());
          if (!isFinite(number) || Math.floor(number) !== number || number < spec[2] || number > spec[3]) {
            throw new Error(spec[1] + "需为 " + spec[2] + "–" + spec[3] + " 的整数");
          }
          values[spec[0]] = number;
        });
      } catch (validationError) {
        setError(validationError.message || "请检查焦点参数");
        return;
      }
      setBusy(true); setSaved(false); setError("");
      requestJSON("PUT", API + "/board/settings/reading", { params: values })
        .then(function () { setSaved(true); if (props.onSaved) props.onSaved(); })
        .catch(function (e) { setError("保存焦点设置失败：" + (e.message || e)); })
        .then(function () { setBusy(false); });
    }

    return el("div", { style: S.groupCard },
      el("div", { style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 15 } },
        "今日焦点",
        el(InfoTip, {
          text: "焦点参数仍为全局配置。事件聚合与概况生成使用 Hermes 辅助模型 airss_summary；" +
            "只有完成评分且达到最低分的文章才会进入候选，订阅源的「排除焦点总结」优先排除。",
        })
      ),
      el("div", { className: "airss-focus-settings-grid" },
        specs.map(function (spec) {
          return el("label", { key: spec[0], className: "airss-focus-field" },
            el("span", null, spec[1]),
            el("input", {
              className: "airss-focus-input", type: "number", step: 1,
              min: spec[2], max: spec[3], value: draft[spec[0]],
              onChange: function (e) {
                setDraft(function (prev) { return Object.assign({}, prev, { [spec[0]]: e.target.value }); });
                setSaved(false);
              },
            })
          );
        })
      ),
      error ? el("div", { style: S.errorNote, role: "alert" }, error) : null,
      el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 8 } },
        el("button", { type: "button", style: S.btn, disabled: busy, onClick: save },
          busy ? "保存中…" : "保存焦点设置"),
        saved ? el("span", { style: { fontSize: 12, opacity: 0.7 } }, "已保存") : null
      )
    );
  }

  function ImageLightbox(props) {
    var dialog = useState(function () { return { current: null }; })[0];
    var stage = useState(function () { return { current: null }; })[0];
    var zoomState = useState(100), zoom = zoomState[0], setZoom = zoomState[1];
    var failed = useState(false);
    var photos = props.items.filter(function (item) { return !!item.image; });
    var index = photos.findIndex(function (item) { return item.id === props.id; });
    var item = photos[index];

    useEffect(function () {
      var node = dialog.current;
      var previous = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      node.showModal();
      return function () { node.close(); document.body.style.overflow = previous; };
    }, []);
    useEffect(function () {
      var node = stage.current;
      node.scrollLeft = (node.scrollWidth - node.clientWidth) / 2;
      node.scrollTop = (node.scrollHeight - node.clientHeight) / 2;
    }, [zoom, props.id]);
    useEffect(function () {
      if (props.hasMore && !props.loading && index >= photos.length - 2) props.loadMore();
    }, [props.id, photos.length]);

    function step(delta) {
      var target = photos[index + delta];
      if (!target) return;
      setZoom(100);
      failed[1](false);
      props.onSelect(target);
    }
    function scale(delta) {
      setZoom(function (value) { return Math.max(50, Math.min(400, value + delta)); });
    }
    function onKey(e) {
      e.stopPropagation();
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "ArrowLeft") step(-1);
      else if (e.key === "ArrowRight") step(1);
      else if (e.key === "+" || e.key === "=") scale(25);
      else if (e.key === "-") scale(-25);
      else if (e.key === "0") setZoom(100);
      else return;
      e.preventDefault();
    }
    function control(title, text, action, disabled) {
      return el("button", {
        type: "button", title: title, "aria-label": title, disabled: disabled, onClick: action,
        style: Object.assign({}, S.iconBtn, { width: "auto", minWidth: 32, padding: "0 7px", opacity: disabled ? 0.35 : 1 }),
      }, text);
    }
    return el("dialog", {
      ref: dialog, "aria-label": "图片浏览", onKeyDown: onKey, onCancel: props.onClose,
      style: { margin: 0, width: "100%", height: "100%", maxWidth: "none", maxHeight: "none", padding: 0,
        border: 0, background: "#101114", color: "#f5f5f5", display: "flex", flexDirection: "column" },
    },
      el("div", { style: { display: "flex", gap: 10, alignItems: "center", padding: "10px 14px" } },
        el("span", { style: { flex: 1, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }, title: item.title }, item.title || "无标题"),
        el("span", { style: { fontSize: 13, opacity: 0.7 } }, (index + 1) + " / " + photos.length),
        control("关闭图片", "×", props.onClose)
      ),
      el("div", { ref: stage, style: { flex: 1, minHeight: 0, overflow: "auto", overscrollBehavior: "contain", display: "flex" } },
        failed[0] ? el("span", { style: { margin: "auto" } }, "图片加载失败，可打开文章查看。") : el("img", {
          key: item.id, src: item.image, alt: item.title || "图片", onError: function () { failed[1](true); },
          onDoubleClick: function () { setZoom(zoom === 100 ? 200 : 100); },
          style: { width: zoom + "%", height: zoom + "%", maxWidth: "none", maxHeight: "none", objectFit: "contain", flex: "none", margin: "auto" },
        })
      ),
      el("div", { style: { padding: "12px 6px", display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 6 } },
        control("上一张", "←", function () { step(-1); }, !index),
        control("缩小", "−", function () { scale(-25); }, zoom <= 50),
        control("重置缩放", zoom + "%", function () { setZoom(100); }),
        control("放大", "+", function () { scale(25); }, zoom >= 400),
        control("下一张", "→", function () { step(1); }, index === photos.length - 1),
        control(item.starred ? "取消收藏" : "收藏", item.starred ? "★ 已收藏" : "☆ 收藏", function () { props.onStar(item); }),
        control("打开文章", "文章", function () { props.onClose(); props.onOpen(item); })
      )
    );
  }

  function BoardPage() {
    var tabState = useState("focus"); // focus | board | images | subs | strategy | logs | settings
    var tab = tabState[0], setTab = tabState[1];
    var imagesMode = tab === "images";
    var readingTab = tab === "board" || imagesMode;

    var availState = useState(null);
    var available = availState[0], setAvailable = availState[1];
    var metaState = useState(null);
    var boardMeta = metaState[0], setBoardMeta = metaState[1];
    var countsState = useState({ total: 0, unread: 0, starred: 0, liked: 0, disliked: 0, filtered: 0 });
    var counts = countsState[0], setCounts = countsState[1];
    var groupsState = useState([]);
    var groups = groupsState[0], setGroups = groupsState[1];
    var subsState = useState([]);
    var subs = subsState[0], setSubs = subsState[1];
    var readingGroupsState = useState([]);
    var readingGroups = readingGroupsState[0], setReadingGroups = readingGroupsState[1];
    var readingSubsState = useState([]);
    var readingSubs = readingSubsState[0], setReadingSubs = readingSubsState[1];
    var readingState = useState({ enabled: false });
    var reading = readingState[0], setReading = readingState[1];

    var viewState = useState("unread");
    var view = viewState[0], setView = viewState[1];
    var imageViewState = useState("unread");
    var imageView = imageViewState[0], setImageView = imageViewState[1];
    var isMobile = useIsMobile();
    /* 视图记忆盒：按分组记住上次选的视图（写入时直接改这个对象） */
    var viewMapRef = useState(readViewMap)[0];
    var imageViewMapRef = useState(readImageViewMap)[0];
    var layoutState = useState(function () {
      return viewMapRef[viewScopeKey(null)] || readStored("airss.viewMode", "compact");
    });
    var layout = layoutState[0], setLayout = layoutState[1];
    var imageLayoutState = useState(function () {
      return imageViewMapRef[viewScopeKey(null)] || readStored("airss.imageViewMode", "card");
    });
    var imageLayout = imageLayoutState[0], setImageLayout = imageLayoutState[1];
    var imageSize = useState(function () {
      var saved = readStored("airss.imageSize", "medium");
      return ["small", "medium", "large"].indexOf(saved) >= 0 ? saved : "medium";
    });
    var lightbox = useState(null);
    var sortPreference = readStored("airss.sort", "");
    var sortState = useState(sortPreference === "smart" || sortPreference === "oldest"
      ? sortPreference : "newest");
    var sort = sortState[0], setSort = sortState[1];
    var imageSortState = useState(function () {
      return readStored("airss.imageSort", "newest") === "oldest" ? "oldest" : "newest";
    });
    var imageSort = imageSortState[0], setImageSort = imageSortState[1];
    var activeLayout = imagesMode ? imageLayout : layout;
    var masonryBox = useBoxWidth();
    var masonryRef = masonryBox[0], masonryWidth = masonryBox[1];
    var activeView = imagesMode ? imageView : view;
    var setActiveView = imagesMode ? setImageView : setView;
    var activeSort = imagesMode ? imageSort : sort;
    var activeGroups = imagesMode
      ? groups.filter(function (g) { return g.in_all === false || g.image; })
      : readingGroups;
    var activeSubs = imagesMode
      ? subs.filter(function (s) {
          var g = groups.filter(function (item) { return item.id === s.group_id; })[0];
          return !!g && (g.in_all === false || g.image);
        })
      : readingSubs;
    var scrollReadState = useState(readStored("airss.scrollRead", "1") !== "0");
    var scrollRead = scrollReadState[0], setScrollRead = scrollReadState[1];
    var autoReadState = useState(0);
    var autoReadCount = autoReadState[0], setAutoReadCount = autoReadState[1];
    var transLangState = useState(readStored("airss.translateLang", "zh-CN"));
    var transLang = transLangState[0], setTransLang = transLangState[1];

    /* ---- 翻译缓存 / 注解缓存 ---- */
    var transCacheState = useState({});
    var transCache = transCacheState[0], setTransCache = transCacheState[1];
    var notesCacheState = useState({});
    var notesCache = notesCacheState[0], setNotesCache = notesCacheState[1];
    var copiedState = useState(null);
    var copiedId = copiedState[0], setCopiedId = copiedState[1];
    var copiedTimer = useState(function () { return { id: null }; })[0];
    var expandState = useState(null);
    var expandedId = expandState[0], setExpandedId = expandState[1];
    var expandBodyState = useState({});
    var expandBody = expandBodyState[0], setExpandBody = expandBodyState[1];
    var groupState = useState(null);
    var groupId = groupState[0], setGroupId = groupState[1];
    var subState = useState(null);
    var subId = subState[0], setSubId = subState[1];
    var imageGroupState = useState(null);
    var imageGroupId = imageGroupState[0], setImageGroupId = imageGroupState[1];
    var imageSubState = useState(null);
    var imageSubId = imageSubState[0], setImageSubId = imageSubState[1];
    var activeGroupId = imagesMode ? imageGroupId : groupId;
    var activeSubId = imagesMode ? imageSubId : subId;
    var setActiveGroupId = imagesMode ? setImageGroupId : setGroupId;
    var setActiveSubId = imagesMode ? setImageSubId : setSubId;
    var qInState = useState("");
    var qInput = qInState[0], setQInput = qInState[1];
    var qState = useState("");
    var query = qState[0], setQuery = qState[1];

    /* 顶部工具栏浮层：同一时刻只开一个（下拉菜单 / 搜索 / 标记已读确认） */
    var uiState = useState({ searchOpen: false, menu: null, readAllOpen: false });
    var ui = uiState[0], setUi = uiState[1];

    function setUiPart(key, value) {
      setUi(function (prev) {
        var next = Object.assign({}, prev);
        next[key] = value;
        return next;
      });
    }

    /* 两个分区独立记忆视图；无设置时普通展板紧凑，图片页大图卡片。 */
    useEffect(function () {
      if (imagesMode) {
        setImageLayout(imageViewMapRef[viewScopeKey(imageGroupId)] || readStored("airss.imageViewMode", "card"));
      } else {
        setLayout(viewMapRef[viewScopeKey(groupId)] || readStored("airss.viewMode", "compact"));
      }
    }, [groupId, imageGroupId, imagesMode]);

    function changeLayout(v) {
      if (imagesMode) {
        setImageLayout(v);
        writeStored("airss.imageViewMode", v);
        imageViewMapRef[viewScopeKey(imageGroupId)] = v;
        writeStored(IMAGE_VIEW_BY_GROUP_KEY, JSON.stringify(imageViewMapRef));
      } else {
        setLayout(v);
        writeStored("airss.viewMode", v);
        viewMapRef[viewScopeKey(groupId)] = v;
        writeStored(VIEW_BY_GROUP_KEY, JSON.stringify(viewMapRef));
      }
    }

    function toggleScrollRead() {
      saveScrollRead(!scrollRead);
    }

    /* 滚动已读现在跟 profile 走（board_config），localStorage 只做首屏缓存。 */
    function saveScrollRead(next) {
      setScrollRead(next);
      writeStored("airss.scrollRead", next ? "1" : "0");
      requestJSON("PUT", API + "/board/settings/reading", { scroll_read: !!next })
        .then(function () {
          okMessage(next ? "已开启滚动已读" : "已关闭滚动已读");
        })
        .catch(function (e) {
          setScrollRead(!next);
          writeStored("airss.scrollRead", !next ? "1" : "0");
          configMessage("保存阅读设置失败：" + (e && e.message ? e.message : e));
        });
    }

    var itemsState = useState([]);
    var items = itemsState[0], setItems = itemsState[1];
    var totalState = useState(0);
    var total = totalState[0], setTotal = totalState[1];
    var hasMoreState = useState(true);
    var hasMore = hasMoreState[0], setHasMore = hasMoreState[1];
    var offState = useState(0);
    var offset = offState[0], setOffset = offState[1];
    var loadState = useState(false);
    var loading = loadState[0], setLoading = loadState[1];
    var errState = useState("");
    var loadErr = errState[0], setLoadErr = errState[1];

    var curState = useState(null);
    var current = curState[0], setCurrent = curState[1];
    var detState = useState(null);
    var detail = detState[0], setDetail = detState[1];

    var sumState = useState(null); // /board/strategy 的返回
    var summary = sumState[0], setSummary = sumState[1];
    var settingsState = useState(null); // /board/settings 的返回（全局参数）
    var settings = settingsState[0], setSettings = settingsState[1];

    /* ---- AI 日志页状态 ---- */
    var aiLogsState = useState([]);
    var aiLogs = aiLogsState[0], setAiLogs = aiLogsState[1];
    var aiLogTotalState = useState(0);
    var aiLogTotal = aiLogTotalState[0], setAiLogTotal = aiLogTotalState[1];
    var aiLogKindState = useState("all");
    var aiLogKind = aiLogKindState[0], setAiLogKind = aiLogKindState[1];
    var aiLogQueryState = useState("");
    var aiLogQuery = aiLogQueryState[0], setAiLogQuery = aiLogQueryState[1];
    var aiLogInputState = useState("");
    var aiLogInput = aiLogInputState[0], setAiLogInput = aiLogInputState[1];
    var aiLogSelState = useState(null);
    var aiLogSel = aiLogSelState[0], setAiLogSel = aiLogSelState[1];
    var aiLogDetailState = useState(null);
    var aiLogDetail = aiLogDetailState[0], setAiLogDetail = aiLogDetailState[1];
    var aiLogLoadingState = useState(false);
    var aiLogLoading = aiLogLoadingState[0], setAiLogLoading = aiLogLoadingState[1];
    var aiLogErrState = useState("");
    var aiLogErr = aiLogErrState[0], setAiLogErr = aiLogErrState[1];
    var sumLoadState = useState(false);
    var sumLoading = sumLoadState[0], setSumLoading = sumLoadState[1];
    var sumErrState = useState("");
    var sumErr = sumErrState[0], setSumErr = sumErrState[1];

    /* ---- 订阅配置编辑状态 ---- */
    var editIdState = useState(null);
    var editId = editIdState[0], setEditId = editIdState[1];
    var draftState = useState(null);
    var draft = draftState[0], setDraft = draftState[1];
    var addingState = useState(false);
    var adding = addingState[0], setAdding = addingState[1];
    var newDraftState = useState(emptySubDraft());
    var newDraft = newDraftState[0], setNewDraft = newDraftState[1];
    var saveBusyState = useState(false);
    var saveBusy = saveBusyState[0], setSaveBusy = saveBusyState[1];
    var batchGroupState = useState("");
    var batchGroup = batchGroupState[0], setBatchGroup = batchGroupState[1];
    var batchAiState = useState({ summary: "keep", scoring: "keep", focus: "keep" });
    var batchAi = batchAiState[0], setBatchAi = batchAiState[1];
    // Hermes 自带的右上角 toast（useToast + components.Toast）
    var toastApi = useToastHook();

    /* ---- 分组编辑状态 ---- */
    var groupEditState = useState(null);
    var groupEdit = groupEditState[0], setGroupEdit = groupEditState[1];
    var groupNameState = useState("");
    var groupName = groupNameState[0], setGroupName = groupNameState[1];
    var groupAddState = useState(false);
    var groupAdd = groupAddState[0], setGroupAdd = groupAddState[1];
    var groupNewState = useState("");
    var groupNew = groupNewState[0], setGroupNew = groupNewState[1];
    var groupSetState = useState(null); // 组件设置区展开的分组 id
    var groupSetId = groupSetState[0], setGroupSetId = groupSetState[1];

    // 给观察器用的可变引用盒（避免闭包抓到旧 state）
    var refBox = useState(function () { return { current: { scrollRead: {} } }; })[0];
    var loadGeneration = useState(function () { return { current: 0 }; })[0];
    var previewState = useState(null);
    var previewItem = previewState[0], setPreviewItem = previewState[1];
    var previewDetailState = useState(null);
    var previewDetail = previewDetailState[0], setPreviewDetail = previewDetailState[1];
    var hoverPreviewState = useState(null);
    var hoverPreview = hoverPreviewState[0], setHoverPreview = hoverPreviewState[1];
    var previewRequest = useState(function () { return { current: 0 }; })[0];
    var articleRequest = useState(function () { return { current: 0 }; })[0];
    var hoverTimer = useState(function () { return { current: null }; })[0];
    var metaRequest = useState(function () { return { current: 0 }; })[0];
    refBox.current.items = items;
    refBox.current.view = activeView;
    refBox.current.images = imagesMode;
    refBox.current.total = total;
    refBox.current.hasMore = hasMore;
    refBox.current.loading = loading;
    if (!refBox.current.scrollRead) refBox.current.scrollRead = {};
    refBox.current.listScope = JSON.stringify([
      tab, imagesMode, activeView, activeSort, activeGroupId, activeSubId, query, activeLayout,
    ]);

    function findScrollHost(node) {
      var parent = node && node.parentElement;
      while (parent && parent !== document.body) {
        var overflowY = window.getComputedStyle(parent).overflowY;
        if (/auto|scroll|overlay/.test(overflowY)) return parent;
        parent = parent.parentElement;
      }
      return window;
    }

    function viewportBounds(host) {
      if (!host || host === window) {
        return { top: 0, bottom: window.innerHeight || document.documentElement.clientHeight };
      }
      var rect = host.getBoundingClientRect();
      var top = rect.top + host.clientTop;
      return { top: top, bottom: top + host.clientHeight };
    }

    function captureBoardViewport() {
      if (typeof document === "undefined") return null;
      var host = findScrollHost(document.getElementById("airss-page"));
      var bounds = viewportBounds(host);
      var cards = document.querySelectorAll("[data-airss-card]");
      var anchors = [];
      for (var i = 0; i < cards.length && anchors.length < 12; i++) {
        var rect = cards[i].getBoundingClientRect();
        if (rect.bottom <= bounds.top || rect.top >= bounds.bottom) continue;
        anchors.push({ id: cards[i].getAttribute("data-airss-card"), top: rect.top });
      }
      return {
        host: host,
        top: host === window ? window.scrollY : host.scrollTop,
        anchors: anchors,
        scope: refBox.current.listScope,
      };
    }

    function restoreBoardViewport(snapshot, generation) {
      if (!snapshot || typeof window === "undefined") return;
      var raf = window.requestAnimationFrame || function (fn) { return window.setTimeout(fn, 0); };
      raf(function () {
        raf(function () {
          if (generation !== loadGeneration.current || snapshot.scope !== refBox.current.listScope) return;
          var host = snapshot.host;
          if (host !== findScrollHost(document.getElementById("airss-page"))) return;
          if (snapshot.keepTop) {
            refBox.current.suppressScrollReadUntil = Date.now() + 250;
            scrollBoardToTop();
            return;
          }
          // Do not pull the reader back to an old location if they kept
          // scrolling while the refresh request was in flight.
          var currentTop = host === window ? window.scrollY : host.scrollTop;
          if (Math.abs(currentTop - snapshot.top) > 1) return;
          var delta = null;
          for (var i = 0; i < snapshot.anchors.length; i++) {
            var anchor = snapshot.anchors[i];
            var node = document.querySelector('[data-airss-card="' + anchor.id + '"]');
            if (!node || !node.getBoundingClientRect) continue;
            delta = node.getBoundingClientRect().top - anchor.top;
            break;
          }
          refBox.current.suppressScrollReadUntil = Date.now() + 250;
          if (delta !== null && Math.abs(delta) > 1) {
            if (host === window) window.scrollBy(0, delta);
            else host.scrollTop += delta;
          } else if (delta === null) {
            if (host === window) window.scrollTo(0, snapshot.top);
            else host.scrollTop = snapshot.top;
          }
        });
      });
    }

    function loadMeta(silent) {
      var requestId = ++metaRequest.current;
      return fetchJSON(API + "/board/meta?images=" + (imagesMode ? "true" : "false"))
        .then(function (d) {
          if (requestId !== metaRequest.current) return d;
          setBoardMeta(d || null);
          setAvailable(!!d.available);
          if (d.available) {
            setCounts(d.counts || { total: 0, unread: 0, starred: 0, liked: 0, disliked: 0, filtered: 0 });
            setGroups(d.groups || []);
            setSubs(d.subscriptions || []);
            var allGroups = d.groups || [];
            var defaultReadingGroups = allGroups.filter(function (g) {
              return g.in_all !== false && !g.image;
            });
            var readingGroupIds = {};
            // The metadata endpoint returns reading_groups for its requested
            // partition. Keep the ordinary and image selectors independent.
            var nextReadingGroups = defaultReadingGroups;
            nextReadingGroups.forEach(function (g) { readingGroupIds[g.id] = true; });
            var nextReadingSubs = (d.subscriptions || []).filter(function (s) {
              return s.visible_in_panel !== false && readingGroupIds[s.group_id];
            });
            setReadingGroups(nextReadingGroups);
            setReadingSubs(nextReadingSubs);
            var imageGroupIds = {};
            allGroups.forEach(function (g) {
              if (g.in_all === false || g.image) imageGroupIds[g.id] = true;
            });
            var imageSubs = (d.subscriptions || []).filter(function (s) {
              return s.visible_in_panel !== false && imageGroupIds[s.group_id];
            });
            setGroupId(function (old) {
              return old == null || nextReadingGroups.some(function (g) { return g.id === old; }) ? old : null;
            });
            setSubId(function (old) {
              return old == null || nextReadingSubs.some(function (s) { return s.id === old; }) ? old : null;
            });
            setImageGroupId(function (old) {
              return old == null || allGroups.some(function (g) { return imageGroupIds[g.id] && g.id === old; }) ? old : null;
            });
            setImageSubId(function (old) {
              return old == null || imageSubs.some(function (s) { return s.id === old; }) ? old : null;
            });
            setReading(d.reading || { enabled: false });
            if (d.reading && d.reading.enabled && (!sortPreference || sortPreference === "smart")) setSort("smart");
            else if (!d.reading || !d.reading.enabled) {
              setSort(function (old) { return old === "smart" ? "newest" : old; });
            }
            if (d.reading && typeof d.reading.scroll_read === "boolean") {
              setScrollRead(d.reading.scroll_read);
              writeStored("airss.scrollRead", d.reading.scroll_read ? "1" : "0");
            }
          } else if (d.error) {
            configMessage(d.error);
          }
        })
        .catch(function (e) {
          if (requestId !== metaRequest.current) return;
          if (!silent) {
            setAvailable(false);
            configMessage("读取订阅配置失败：" + (e && e.message ? e.message : e));
          }
        });
    }

    function loadSummary() {
      setSumLoading(true);
      setSumErr("");
      return fetchJSON(API + "/board/strategy")
        .then(function (d) {
          setSummary(d || null);
          if (d) setAvailable(!!d.available);
          if (!d || !d.available) {
            setSumErr((d && (d.error || d.detail)) || "分组策略暂时读不到");
          }
        })
        .catch(function (e) {
          setSumErr("读取分组策略失败：" + (e && e.message ? e.message : e));
        })
        .then(function () { setSumLoading(false); });
    }

    function loadSettings() {
      return fetchJSON(API + "/board/settings")
        .then(function (d) {
          setSettings(d || null);
        })
        .catch(function () {});
    }

    function loadAiLogs(append) {
      setAiLogLoading(true);
      var off = append ? aiLogs.length : 0;
      var path = API + "/board/ai-logs?limit=50&offset=" + off;
      if (aiLogKind !== "all") path += "&kind=" + encodeURIComponent(aiLogKind);
      if (aiLogQuery) path += "&q=" + encodeURIComponent(aiLogQuery);
      return fetchJSON(path)
        .then(function (d) {
          if (!d || d.available === false) {
            setAiLogErr((d && (d.error || d.detail)) || "日志暂时读不到");
            return;
          }
          setAiLogErr("");
          setAiLogTotal(d.total || 0);
          var items = d.items || [];
          setAiLogs(function (prev) { return append ? prev.concat(items) : items; });
          if (!append) {
            if (items.length) selectAiLog(items[0]);
            else { setAiLogSel(null); setAiLogDetail(null); }
          }
        })
        .catch(function (e) { setAiLogErr(e.message || "读取 AI 日志失败"); })
        .then(function () { setAiLogLoading(false); });
    }

    function selectAiLog(item) {
      if (!item) return;
      setAiLogSel(item.id);
      setAiLogDetail(null);
      fetchJSON(API + "/board/ai-logs/" + item.id)
        .then(function (d) { if (d && d.available !== false) setAiLogDetail(d); })
        .catch(function () {});
    }

    function clearAiLogs() {
      if (!window.confirm("确定清空所有 AI 请求日志？此操作不可恢复。")) return;
      requestJSON("DELETE", API + "/board/ai-logs")
        .then(function () {
          okMessage("已清空 AI 日志");
          setAiLogs([]);
          setAiLogTotal(0);
          setAiLogSel(null);
          setAiLogDetail(null);
        })
        .catch(function (e) { configMessage("清空失败：" + e.message); });
    }

    function refreshConfig() {
      return Promise.all([loadMeta(), loadSummary(), loadSettings()]).catch(function () {});
    }

    function itemListPath(reset, useOff, loaded, smartCursor, smartVersion) {
      var params = [
        "view=" + encodeURIComponent(activeView),
        "sort=" + encodeURIComponent(activeSort),
        "limit=" + PAGE_SIZE,
        "images=" + (imagesMode ? "true" : "false"),
      ];
      if (activeGroupId !== null && activeGroupId !== undefined) params.push("group_id=" + activeGroupId);
      if (activeSubId !== null && activeSubId !== undefined) params.push("subscription_id=" + activeSubId);
      if (query) params.push("q=" + encodeURIComponent(query));
      if (activeSort === "smart") {
        if (!reset && smartCursor) params.push("smart_cursor=" + encodeURIComponent(smartCursor));
        if (reset && smartVersion != null) params.push("smart_version=" + smartVersion);
      // 时间排序保持兼容的 (fetched_at, id) 游标；空时间才回退 offset。
      } else if (!reset && useOff > 0) {
        var last = loaded[loaded.length - 1];
        if (last && last.fetched_at) {
          params.push("cursor_fetched_at=" + encodeURIComponent(last.fetched_at));
          params.push("cursor_id=" + last.id);
        } else {
          params.push("offset=" + useOff);
        }
      } else {
        params.push("offset=" + useOff);
      }
      return API + "/board/items?" + params.join("&");
    }

    var loadItems = useCallback(function (reset, off) {
      var useOff = reset ? 0 : (off || 0);
      var generation = ++loadGeneration.current;
      if (reset) {
        refBox.current.smartCursor = "";
      }
      setLoading(true);
      refBox.current.loading = true;
      setLoadErr("");
      return fetchJSON(itemListPath(
        reset, useOff, refBox.current.items || [], refBox.current.smartCursor || ""
      ))
        .then(function (d) {
          if (generation !== loadGeneration.current) return;
          setAvailable(!!d.available);
          var list = d.items || [];
          setTotal(d.total || 0);
          var nextSmartCursor = d.next_smart_cursor || "";
          refBox.current.smartVersion = d.version;
          refBox.current.smartCursor = nextSmartCursor;
          setHasMore(activeSort === "smart"
            ? !!nextSmartCursor
            : list.length >= PAGE_SIZE);
          setOffset(useOff + list.length);
          refBox.current.total = d.total || 0;
          refBox.current.hasMore = activeSort === "smart"
            ? !!nextSmartCursor : list.length >= PAGE_SIZE;
          refBox.current.offset = useOff + list.length;
          if (reset) {
            refBox.current.items = list;
            setItems(list);
          } else {
            var prev = refBox.current.items || [];
            var seen = {};
            prev.forEach(function (it) { seen[it.id] = true; });
            var nextItems = prev.concat(list.filter(function (it) { return !seen[it.id]; }));
            refBox.current.items = nextItems;
            setItems(nextItems);
          }
        })
        .catch(function (e) {
          if (generation !== loadGeneration.current) return;
          setLoadErr("加载失败：" + (e && e.message ? e.message : e));
        })
        .then(function () {
          if (generation === loadGeneration.current) {
            setLoading(false);
            refBox.current.loading = false;
          }
        });
    }, [activeView, activeGroupId, activeSubId, query, activeSort, imagesMode]);

    function reloadLoadedItems(silent, keepTop) {
      var targetCount = Math.max(PAGE_SIZE, (refBox.current.items || []).length);
      var generation = ++loadGeneration.current;
      var requestScope = refBox.current.listScope;
      var rows = [];
      var nextSmartCursor = "";
      var lastData = null;
      var viewport = null;
      if (!silent) setLoading(true);
      refBox.current.loading = true;
      setLoadErr("");

      function fetchPage() {
        var reset = rows.length === 0;
        var version = silent ? refBox.current.smartVersion : null;
        return fetchJSON(itemListPath(reset, rows.length, rows, nextSmartCursor, version))
          .then(function (d) {
            if (generation !== loadGeneration.current) return;
            if (silent && (!d || d.available === false)) return;
            lastData = d || {};
            var page = Array.isArray(lastData.items) ? lastData.items : [];
            rows = rows.concat(page);
            nextSmartCursor = lastData.next_smart_cursor || "";
            var more = activeSort === "smart" ? !!nextSmartCursor : page.length >= PAGE_SIZE;
            if (rows.length < targetCount && more && page.length) return fetchPage();

            // Capture immediately before applying results, not when the request
            // starts; the reader may continue scrolling while it is in flight.
            // An explicit tab refresh already reset the viewport; don't capture
            // the old article anchors and restore them over newly inserted rows.
            viewport = keepTop
              ? {
                  host: findScrollHost(document.getElementById("airss-page")),
                  scope: requestScope,
                  keepTop: true,
                }
              : captureBoardViewport();
            if (viewport) viewport.scope = requestScope;
            setAvailable(!!lastData.available);
            setTotal(lastData.total || 0);
            setHasMore(more);
            setOffset(rows.length);
            refBox.current.items = rows;
            refBox.current.total = lastData.total || 0;
            refBox.current.hasMore = more;
            refBox.current.offset = rows.length;
            refBox.current.smartCursor = nextSmartCursor;
            refBox.current.smartVersion = lastData.version;
            setItems(rows);
          });
      }

      return fetchPage()
        .catch(function (e) {
          if (generation === loadGeneration.current && !silent) {
            setLoadErr("加载失败：" + (e && e.message ? e.message : e));
          }
        })
        .then(function () {
          if (generation !== loadGeneration.current) return;
          if (!silent) setLoading(false);
          refBox.current.loading = false;
          restoreBoardViewport(viewport, generation);
        });
    }

    // Background sync updates counters/config only. Replacing list rows during
    // reading can insert new articles or reorder/filter cards as scores arrive.
    // Clicking the active board tab remains the explicit refresh path.
    refBox.current.syncRemote = function () {
      return loadMeta(true);
    };

    useEffect(function () { loadMeta(); loadSettings(); }, []);
    useEffect(function () { if (readingTab) loadItems(true); }, [loadItems, tab]);
    useEffect(function () {
      if (readingTab || (tab === "focus" && boardMeta)) loadMeta();
    }, [tab]);
    useEffect(function () { if (tab === "subs") loadSummary(); }, [tab]);
    useEffect(function () { if (tab === "settings") loadSettings(); }, [tab]);
    useEffect(function () {
      if (readingTab) return;
      setUi(function (prev) {
        if (!prev.menu && !prev.searchOpen && !prev.readAllOpen) return prev;
        return Object.assign({}, prev, { menu: null, searchOpen: false, readAllOpen: false });
      });
    }, [tab]);
    useEffect(function () {
      closePreview();
      setHoverPreview(null);
      if (readingTab) scrollBoardToTop();
      if (hoverTimer.current) {
        clearTimeout(hoverTimer.current);
        hoverTimer.current = null;
      }
    }, [tab, activeGroupId, activeSubId, activeView, activeSort, query]);
    useEffect(function () {
      if (!readingTab) return undefined;
      var stopped = false;
      var busy = false;
      function syncRemote() {
        if (stopped || busy || document.hidden || refBox.current.loading) return;
        var sync = refBox.current.syncRemote;
        if (typeof sync !== "function") return;
        busy = true;
        Promise.resolve(sync()).finally(function () { busy = false; });
      }
      function onVisibility() {
        if (!document.hidden) syncRemote();
      }
      var timer = window.setInterval(syncRemote, 30000);
      window.addEventListener("focus", syncRemote);
      document.addEventListener("visibilitychange", onVisibility);
      return function () {
        stopped = true;
        window.clearInterval(timer);
        window.removeEventListener("focus", syncRemote);
        document.removeEventListener("visibilitychange", onVisibility);
      };
    }, [readingTab, tab]);
    useEffect(function () {
      if (!ui.menu && !ui.searchOpen && !ui.readAllOpen) return undefined;
      function closeAll() {
        setUi(function (prev) {
          if (!prev.menu && !prev.searchOpen && !prev.readAllOpen) return prev;
          return Object.assign({}, prev, { menu: null, searchOpen: false, readAllOpen: false });
        });
      }
      function onDown(e) {
        if (e.target && e.target.closest && e.target.closest("[data-airss-pop]")) return;
        closeAll();
      }
      function onKey(e) { if (e.key === "Escape") closeAll(); }
      function onScroll(e) {
        // 菜单自身的滚动不算；页面滚动时浮层会离开触发按钮，直接收起
        if (e.target && e.target.closest && e.target.closest("[data-airss-pop]")) return;
        closeAll();
      }
      document.addEventListener("mousedown", onDown);
      document.addEventListener("keydown", onKey);
      window.addEventListener("scroll", onScroll, true);
      return function () {
        document.removeEventListener("mousedown", onDown);
        document.removeEventListener("keydown", onKey);
        window.removeEventListener("scroll", onScroll, true);
      };
    }, [ui.menu, ui.searchOpen, ui.readAllOpen]);
    useEffect(function () {
      if (tab === "logs") loadAiLogs(false);
    }, [tab, aiLogKind, aiLogQuery]);

    /* ---- 瀑布流：流末尾观察器自动加载下一页 ---- */
    useEffect(function () {
      if (!readingTab) return;
      var node = document.getElementById("airss-sentinel");
      if (!node || typeof IntersectionObserver === "undefined") return;
      var host = findScrollHost(document.getElementById("airss-page"));
      var obs = new IntersectionObserver(function (entries) {
        if (!entries[0].isIntersecting) return;
        var c = refBox.current;
        if (!c.loading && c.hasMore) {
          loadItems(false, c.items.length);
        }
      }, { root: host === window ? null : host, rootMargin: "600px" });
      obs.observe(node);
      return function () { obs.disconnect(); };
    }, [tab, items.length, total, hasMore, loadItems]);

    /* ---- 自动已读（可开关）：监听滚动容器，而不是 IntersectionObserver。
       卡片滚出视口顶部时标已读；滚到列表末尾停留时只标此刻仍在屏幕内的。
       队列与去重集合放在 refBox 里，列表翻页/重渲染时不会丢待提交的条目。 ---- */
    useEffect(function () {
      if (!readingTab || !scrollRead) return;
      if (activeView !== "unread" && activeView !== "all") return;
      var box = refBox.current;
      if (!box.scrollRead) box.scrollRead = {};
      // 切换分区后，旧定时器只能提交旧分区的 ID。
      var ar = { pending: {}, timer: null, dwell: null, lastTop: null, lastRun: 0 };
      box.auto = ar;
      var page = document.getElementById("airss-page");
      var host = findScrollHost(page);

      function findItem(id) {
        var list = box.items || [];
        for (var i = 0; i < list.length; i++) {
          if (list[i].id === id) return list[i];
        }
        return null;
      }

      function queue(id) {
        if (!id || box.scrollRead[id]) return;
        var item = findItem(id);
        if (!item || item.read) return;
        box.scrollRead[id] = true;
        ar.pending[id] = true;
        if (!ar.timer) ar.timer = setTimeout(flush, 400);
      }

      function flush() {
        ar.timer = null;
        var ids = Object.keys(ar.pending).map(Number);
        ar.pending = {};
        if (!ids.length) return;
        postJSON(API + "/board/read-many", { ids: ids, read: true, images: imagesMode })
          .then(function (response) {
            if (response && (response.ok === false || response.available === false)) {
              throw new Error("批量标记已读暂不可用");
            }
            ids.forEach(function (id) { delete box.scrollRead[id]; });
            if (box.auto !== ar || box.images !== imagesMode) return;
            if (response && response.marked !== ids.length) {
              return box.syncRemote();
            }
            applyReadLocal(ids, true);
            setAutoReadCount(function (n) { return n + ids.length; });
            // 用后端计数校正本地乐观更新
            loadMeta();
          })
          .catch(function (e) {
            // 失败时放回队列，下一次滚动重试；只提示一次，避免刷屏
            ids.forEach(function (id) { delete box.scrollRead[id]; });
            if (!box.autoErrorShown) {
              box.autoErrorShown = true;
              configMessage("自动标记已读失败：" + (e && e.message ? e.message : e));
            }
          });
      }

      function inView(card, bounds) {
        var r = card.getBoundingClientRect();
        return r.bottom > bounds.top && r.top < bounds.bottom;
      }

      function queueAbove(bounds) {
        ar.raf = null;
        var cards = document.querySelectorAll("[data-airss-card]");
        for (var i = 0; i < cards.length; i++) {
          var r = cards[i].getBoundingClientRect();
          if (r.bottom <= bounds.top) queue(Number(cards[i].getAttribute("data-airss-card")));
        }
      }

      function queueVisible(bounds) {
        var cards = document.querySelectorAll("[data-airss-card]");
        for (var i = 0; i < cards.length; i++) {
          if (inView(cards[i], bounds)) queue(Number(cards[i].getAttribute("data-airss-card")));
        }
      }

      function onScroll(e) {
        var target = e.target;
        // 只认「包住展板的外层滚动容器」或窗口；忽略文章弹层等页内滚动
        if (target !== document && target !== document.scrollingElement) {
          if (!page || target === page || !target.contains || !target.contains(page)) return;
        }
        var scrollElement = host === window
          ? (document.scrollingElement || document.documentElement) : host;
        var top = scrollElement && typeof scrollElement.scrollTop === "number"
          ? scrollElement.scrollTop : (window.scrollY || 0);
        var first = ar.lastTop === null;
        var down = !first && top > ar.lastTop + 1;
        ar.lastTop = top;
        if (first) return;
        if (Date.now() < (box.suppressScrollReadUntil || 0)) return;

        var bounds = viewportBounds(host);

        if (down) {
          // 直接算，不用 rAF：后台标签或某些容器里 rAF 可能被推迟。
          // 60ms 节流足够跟手，也避免每帧遍历大量卡片。
          var now = Date.now();
          if (!ar.lastRun || now - ar.lastRun > 60) {
            ar.lastRun = now;
            queueAbove(bounds);
          }
        }

        // 停在列表末尾：持续停留后只标此刻仍在屏幕内的未读
        var clientH = scrollElement && scrollElement.clientHeight
          ? scrollElement.clientHeight : (window.innerHeight || 0);
        var scrollH = scrollElement && scrollElement.scrollHeight
          ? scrollElement.scrollHeight : (document.body.scrollHeight || 0);
        var atBottom = top + clientH >= scrollH - 8;
        if (atBottom) {
          if (!ar.dwell) {
            ar.dwell = setTimeout(function () {
              ar.dwell = null;
              queueVisible(viewportBounds(host));
            }, BOTTOM_DWELL_MS);
          }
        } else if (ar.dwell) {
          clearTimeout(ar.dwell);
          ar.dwell = null;
        }
      }

      document.addEventListener("scroll", onScroll, true);
      return function () {
        document.removeEventListener("scroll", onScroll, true);
        if (ar.dwell) { clearTimeout(ar.dwell); ar.dwell = null; }
        box.auto = null;
        // 不清理 ar.timer / ar.pending：已入队的请求继续提交
      };
    }, [tab, activeView, scrollRead]);

    /* ---- 封面兜底：RSS 没给图的条目，按需解析并缓存封面与播放器。
       后端用 cover_pending 标记待解析条目；优先处理视口附近的卡片，
       最多三个并发。 ---- */
    useEffect(function () {
      if (!readingTab || activeLayout === "compact") return;
      var box = refBox.current;
      if (!box.coverTried) box.coverTried = {};
      if (!box.coverBusy) box.coverBusy = 0;
      var stopped = false;

      function requestCover(id) {
        if (box.coverBusy >= 3) {
          delete box.coverTried[id];
          return;
        }
        box.coverTried[id] = true;
        box.coverBusy += 1;
        postJSONWithJobPolling(API + "/board/items/" + id + "/cover", {})
          .then(function (d) {
            var patch = { cover_pending: false };
            if (d && d.image_url) patch.image = d.image_url;
            if (d && d.video_embed) patch.video_embed = d.video_embed;
            patchItem(id, patch);
          })
          .catch(function (e) {
            configMessage("获取封面失败：" + (e && e.message ? e.message : e));
          })
          .then(function () { box.coverBusy -= 1; });
      }

      function scan() {
        if (stopped) return;
        var cards = document.querySelectorAll("[data-airss-card]");
        var bounds = viewportBounds(findScrollHost(document.getElementById("airss-page")));
        var vh = bounds.bottom - bounds.top;
        var margin = Math.max(400, vh * 1.5);
        var picks = [];
        for (var i = 0; i < cards.length && picks.length < 6; i++) {
          var r = cards[i].getBoundingClientRect();
          if (r.bottom < bounds.top - margin || r.top > bounds.bottom + margin) continue;
          var id = Number(cards[i].getAttribute("data-airss-card"));
          if (!id || box.coverTried[id]) continue;
          var item = null;
          var list = box.items || [];
          for (var j = 0; j < list.length; j++) {
            if (list[j].id === id) { item = list[j]; break; }
          }
          if (!item || !item.cover_pending || item.image) continue;
          picks.push(id);
        }
        picks.forEach(requestCover);
      }

      var timer = setInterval(scan, 1200);
      var kick = setTimeout(scan, 300);
      return function () {
        stopped = true;
        clearInterval(timer);
        clearTimeout(kick);
      };
    }, [tab, items.length, activeLayout, activeView, activeGroupId, activeSubId, query]);

    /* ---- 快捷键 J/K 切换上下篇（T/N 在阅读弹层内处理） ---- */
    useEffect(function () {
      if (!readingTab) return;
      function onKey(e) {
        if (isTypingTarget(e.target)) return;
        var k = String(e.key || "").toLowerCase();
        if (k === "j") { e.preventDefault(); navigate(1); }
        else if (k === "k") { e.preventDefault(); navigate(-1); }
      }
      window.addEventListener("keydown", onKey);
      return function () { window.removeEventListener("keydown", onKey); };
    }, [tab, items, current]);

    /* ---- 就地更新（反馈/已读/收藏共用），不重拉列表 ---- */
    function patchItem(id, patch) {
      setItems(function (prev) {
        return prev.map(function (it) {
          return it.id === id ? Object.assign({}, it, patch) : it;
        });
      });
      setCurrent(function (cur) {
        return cur && cur.id === id ? Object.assign({}, cur, patch) : cur;
      });
      setDetail(function (det) {
        return det && det.id === id ? Object.assign({}, det, patch) : det;
      });
      setPreviewItem(function (item) {
        return item && item.id === id ? Object.assign({}, item, patch) : item;
      });
      setPreviewDetail(function (item) {
        return item && item.id === id ? Object.assign({}, item, patch) : item;
      });
    }

    function onFeedback(item, value, ev) {
      if (ev) ev.stopPropagation();
      var next = item.feedback === value ? 0 : value;
      postJSON(API + "/board/items/" + item.id + "/feedback", { value: next })
        .then(function (response) {
          if (response.ok === false) throw new Error("反馈暂不可用");
          patchItem(item.id, { feedback: next });
          if (refBox.current.images !== imagesMode) return;
          var liked = Number(next === 1) - Number(item.feedback === 1);
          var disliked = Number(next === -1) - Number(item.feedback === -1);
          setCounts(function (c) {
            return Object.assign({}, c, {
              liked: Math.max(0, (c.liked || 0) + liked),
              disliked: Math.max(0, (c.disliked || 0) + disliked),
            });
          });
          var view = refBox.current.view;
          if (((liked < 0 && view === "liked") || (disliked < 0 && view === "disliked")) &&
              refBox.current.items.some(function (it) { return it.id === item.id; })) {
            setItems(function (prev) { return prev.filter(function (it) { return it.id !== item.id; }); });
            setTotal(function (n) { return Math.max(0, n - 1); });
          }
        })
        .catch(function (e) { configMessage("反馈失败：" + (e.message || e)); });
    }

    function onStar(item, ev) {
      if (ev) ev.stopPropagation();
      var next = item.starred ? 0 : 1;
      postJSON(API + "/board/items/" + item.id + "/star", { value: next })
        .then(function (response) {
          if (response.ok === false) throw new Error("收藏暂不可用");
          patchItem(item.id, { starred: !!next });
          setCounts(function (c) {
            return Object.assign({}, c, { starred: Math.max(0, (c.starred || 0) + (next ? 1 : -1)) });
          });
        })
        .catch(function (e) { configMessage("更新收藏失败：" + (e.message || e)); });
    }

    function onCopyLink(item, ev) {
      if (ev) ev.stopPropagation();
      if (!item.link) return;
      copyText(item.link)
        .then(function () {
          setCopiedId(item.id);
          if (copiedTimer.id) clearTimeout(copiedTimer.id);
          copiedTimer.id = setTimeout(function () {
            setCopiedId(null);
            copiedTimer.id = null;
          }, 1600);
          okMessage("已复制链接");
        })
        .catch(function () {
          // 浏览器不允许自动复制时，把链接弹出让人手动复制
          try {
            window.prompt("复制链接（Ctrl/Cmd+C）", item.link);
          } catch (e) {}
          configMessage("浏览器不允许自动复制，已弹出链接供手动复制。");
        });
    }

    function markReadLocal(item, forImages) {
      if (item.read) return;
      postJSON(API + "/board/read-many", {
        ids: [item.id], read: true, images: !!forImages,
      })
        .then(function (response) {
          if (response && (response.ok === false || response.available === false)) {
            throw new Error("标记已读暂不可用");
          }
          applyReadLocal([item.id], true, item);
        })
        .catch(function () {});
    }

    function itemDetailPath(item, forImages) {
      return API + "/board/items/" + item.id + "?images=" + (forImages ? "true" : "false");
    }

    function openItem(item, forImages) {
      var imageScope = forImages === undefined ? imagesMode : !!forImages;
      var request = ++articleRequest.current;
      setCurrent(item);
      setDetail(null);
      fetchJSON(itemDetailPath(item, imageScope))
        .then(function (d) {
          if (request === articleRequest.current && d && d.available !== false && d.id) setDetail(d);
        })
        .catch(function () {});
      markReadLocal(item, imageScope);
    }

    function closeOverlay() {
      articleRequest.current += 1;
      setCurrent(null);
      setDetail(null);
    }

    function openPreview(item) {
      if (isMobile) {
        openItem(item, imagesMode);
        return;
      }
      var request = ++previewRequest.current;
      setPreviewItem(item);
      setPreviewDetail(null);
      markReadLocal(item, imagesMode);
      fetchJSON(itemDetailPath(item, imagesMode))
        .then(function (d) {
          if (request === previewRequest.current && d && d.available !== false && d.id === item.id) {
            setPreviewDetail(d);
          }
        })
        .catch(function () {
          if (request === previewRequest.current) setPreviewDetail({ id: item.id, content: "" });
        });
    }

    function closePreview() {
      previewRequest.current += 1;
      setPreviewItem(null);
      setPreviewDetail(null);
    }

    function currentSubName() {
      for (var i = 0; i < activeSubs.length; i++) {
        if (activeSubs[i].id === activeSubId) return activeSubs[i].name || ("订阅 " + activeSubId);
      }
      return "订阅 " + activeSubId;
    }

    function readAllScopeText() {
      var scope = [];
      if (activeGroupId !== null && activeGroupId !== undefined) {
        scope.push("分组「" + subGroupName(activeGroups, activeGroupId) + "」");
      }
      if (activeSubId !== null && activeSubId !== undefined) {
        scope.push("订阅「" + currentSubName() + "」");
      }
      if (query) scope.push("搜索「" + query + "」");
      if (activeView !== "all") {
        var viewLabel = { unread: "未读", starred: "收藏", liked: "喜欢", disliked: "不感兴趣", filtered: "已过滤" };
        scope.push(viewLabel[activeView] || activeView);
      }
      return (imagesMode ? "图片 · " : "阅读 · ") + (scope.length ? scope.join("、") : "全部订阅源");
    }

    function scopeUnreadCount() {
      var i;
      if (activeSubId !== null && activeSubId !== undefined) {
        for (i = 0; i < activeSubs.length; i++) {
          if (activeSubs[i].id === activeSubId) return activeSubs[i].unread || 0;
        }
        return 0;
      }
      if (activeGroupId !== null && activeGroupId !== undefined) {
        for (i = 0; i < activeGroups.length; i++) {
          if (activeGroups[i].id === activeGroupId) return activeGroups[i].unread || 0;
        }
        return 0;
      }
      return activeView === "unread" ? (counts.unread || 0) : 0;
    }

    function onReadAll() {
      setUiPart("readAllOpen", false);
      var body = { view: activeView, images: imagesMode };
      if (activeSubId !== null && activeSubId !== undefined) body.subscription_id = activeSubId;
      if (activeGroupId !== null && activeGroupId !== undefined) body.group_id = activeGroupId;
      if (query) body.q = query;
      postJSON(API + "/board/read-all", body)
        .then(function (d) {
          if (d && (d.ok === false || d.available === false)) {
            throw new Error("当前筛选暂不可标记已读");
          }
          okMessage("已标为已读 " + ((d && d.marked) || 0) + " 篇");
          loadMeta();
          if (activeView === "unread") reloadLoadedItems(false);
          else setItems(function (prev) {
            return prev.map(function (it) { return Object.assign({}, it, { read: true }); });
          });
        })
        .catch(function (e) {
          configMessage("标记已读失败：" + (e && e.message ? e.message : e));
        });
    }

    function onRefresh(keepTop) {
      return Promise.all([loadMeta(), reloadLoadedItems(false, keepTop === true)]);
    }

    /* ---- 订阅源页：手动更新（面板写请求，gateway 的 scheduler 真正抓取） ---- */
    var fetchState = useState({ busy: false, msg: "" });
    var fetchInfo = fetchState[0], setFetchInfo = fetchState[1];

    function onFetchAll() {
      if (fetchInfo.busy) return;
      setFetchInfo({ busy: true, msg: "已提交，等待 gateway 抓取…" });
      postJSONWithJobPolling(API + "/board/fetch-now")
        .then(function (d) {
          if (!d || d.ok === false) {
            throw new Error((d && (d.error || d.detail)) || "提交失败");
          }
          var msg = "抓取完成：新增 " + (d.total_new_articles || 0) + " 篇";
          if (d.failed) configMessage(msg + "，失败 " + d.failed + " 个订阅源");
          else okMessage(msg);
          refreshConfig();
        })
        .catch(function (e) {
          configMessage("抓取未完成：" + (e && e.message ? e.message : e));
        })
        .finally(function () { setFetchInfo({ busy: false, msg: "" }); });
    }

    /* 展板可能滚在某个祖先容器里，也可能滚在窗口上：两层都归零。 */
    function scrollBoardToTop() {
      var node = document.getElementById("airss-page");
      var parent = node;
      while (parent) {
        if (parent.scrollTop > 0) parent.scrollTop = 0;
        parent = parent.parentElement;
      }
      if (document.scrollingElement) document.scrollingElement.scrollTop = 0;
      window.scrollTo(0, 0);
    }

    /* 再点顶部「展板」（已在该页时）：回到顶部，并按当前筛选重拉首屏。
       未读视图会因此过滤掉本次浏览中已标已读的条目；其他页签照常切换。 */
    function onBoardTabClick(name) {
      if (name !== tab) {
        setTab(name);
        return;
      }
      if (name !== "board" && name !== "images") return;
      scrollBoardToTop();
      onRefresh(true);
    }

    /* ---- 列表视图内联展开：按需拉完整正文，不打开弹层 ---- */
    function toggleExpand(item, ev) {
      if (ev) ev.stopPropagation();
      if (expandedId === item.id) {
        setExpandedId(null);
        return;
      }
      setExpandedId(item.id);
      if (expandBody[item.id] !== undefined) return;
      fetchJSON(API + "/articles/" + item.id + "/full-content")
        .then(function (d) {
          setExpandBody(function (prev) {
            var next = Object.assign({}, prev);
            next[item.id] = d && d.content ? d.content : "";
            return next;
          });
        })
        .catch(function () {
          setExpandBody(function (prev) {
            var next = Object.assign({}, prev);
            next[item.id] = "";
            return next;
          });
        });
    }

    function applyReadLocal(ids, read, knownItem) {
      var picked = {};
      ids.forEach(function (id) { picked[id] = true; });
      var changed = 0;
      var found = {};
      (refBox.current.items || []).forEach(function (it) {
        if (picked[it.id]) {
          found[it.id] = true;
          if (!!it.read !== !!read) changed += 1;
        }
      });
      if (knownItem && picked[knownItem.id] && !found[knownItem.id] && !!knownItem.read !== !!read) changed += 1;
      var nextItems = (refBox.current.items || []).map(function (it) {
        return picked[it.id] ? Object.assign({}, it, { read: read }) : it;
      });
      refBox.current.items = nextItems;
      setItems(nextItems);
      setCurrent(function (cur) {
        return cur && picked[cur.id] ? Object.assign({}, cur, { read: read }) : cur;
      });
      setDetail(function (det) {
        return det && picked[det.id] ? Object.assign({}, det, { read: read }) : det;
      });
      setPreviewItem(function (item) {
        return item && picked[item.id] ? Object.assign({}, item, { read: read }) : item;
      });
      setPreviewDetail(function (item) {
        return item && picked[item.id] ? Object.assign({}, item, { read: read }) : item;
      });
      setCounts(function (c) {
        var delta = read ? -changed : changed;
        return Object.assign({}, c, { unread: Math.max(0, (c.unread || 0) + delta) });
      });
    }

    function onMarkUnread(item, ev) {
      if (ev) ev.stopPropagation();
      if (item.delivered) {
        configMessage("这篇文章已经推送过，展板按已读显示；推送状态不在面板修改范围内。");
        return;
      }
      postJSON(API + "/articles/batch-mark-read", {
        article_ids: [item.id], read: false, images: imagesMode,
      })
        .then(function () {
          if (refBox.current.scrollRead) delete refBox.current.scrollRead[item.id];
          if (refBox.current.auto) delete refBox.current.auto.pending[item.id];
          applyReadLocal([item.id], false, item);
          loadMeta();
        })
        .catch(function (e) {
          configMessage("标记未读失败：" + (e && e.message ? e.message : e));
        });
    }

    function cacheTranslation(id, payload) {
      setTransCache(function (prev) {
        var next = Object.assign({}, prev);
        next[id] = payload;
        return next;
      });
    }

    function cacheNote(id, payload) {
      setNotesCache(function (prev) {
        var next = Object.assign({}, prev);
        next[id] = payload;
        return next;
      });
    }

    /* ---- 上/下篇导航（J/K） ---- */
    function currentIndex() {
      if (!current) return -1;
      for (var i = 0; i < items.length; i++) {
        if (items[i].id === current.id) return i;
      }
      return -1;
    }

    function navigate(delta) {
      if (!items.length) return;
      var idx = currentIndex();
      var next = idx < 0 ? (delta > 0 ? 0 : items.length - 1) : idx + delta;
      if (next < 0 || next >= items.length) return;
      openItem(items[next]);
    }

    /* ---- 订阅配置（订阅源 / 总结 两页共用同一份状态） ---- */
    function patchSub(id, patch) {
      setSubs(function (prev) {
        return prev.map(function (s) {
          return s.id === id ? Object.assign({}, s, patch) : s;
        });
      });
      setSummary(function (prev) {
        if (!prev) return prev;
        var next = Object.assign({}, prev);
        if (Array.isArray(prev.subscriptions)) {
          next.subscriptions = prev.subscriptions.map(function (s) {
            return s.id === id ? Object.assign({}, s, patch) : s;
          });
        }
        if (prev.groups) {
          next.groups = prev.groups.map(function (g) {
            return Object.assign({}, g, {
              subscriptions: (g.subscriptions || []).map(function (s) {
                return s.id === id ? Object.assign({}, s, patch) : s;
              }),
            });
          });
        }
        return next;
      });
    }

    function applySub(sub) {
      if (!sub || !sub.id) return;
      patchSub(sub.id, sub);
    }

    function configMessage(text) { toastApi.showToast(text, "error"); }
    function okMessage(text) { toastApi.showToast(text, "success"); }

    function onToggleSummary(sub, ev) {
      if (ev) ev.stopPropagation();
      var next = !sub.ai_summary_enabled;
      postJSON(API + "/board/subscriptions/" + sub.id + "/summary", { enabled: next })
        .then(function () {
          patchSub(sub.id, { ai_summary_enabled: next });
          okMessage((next ? "已启用" : "已关闭") + "「" + (sub.name || "订阅") + "」的总结聚合");
          refreshConfig();
        })
        .catch(function (e) { configMessage("保存总结开关失败：" + e.message); });
    }

    function onToggleStop(sub, ev) {
      if (ev) ev.stopPropagation();
      var next = !sub.stop;
      postJSON(API + "/board/subscriptions/" + sub.id + "/stop", { stopped: next })
        .then(function () {
          patchSub(sub.id, { stop: next });
          okMessage((next ? "已暂停" : "已恢复") + "「" + (sub.name || "订阅") + "」抓取");
          refreshConfig();
        })
        .catch(function (e) { configMessage("保存抓取开关失败：" + e.message); });
    }

    function patchGroup(id, patch) {
      setGroups(function (prev) {
        return prev.map(function (g) {
          return g.id === id ? Object.assign({}, g, patch) : g;
        });
      });
    }

    /* 分组是否出现在「全部分组」聚合视图：纯展板设置，不影响抓取/推送。 */
    function onToggleGroupInAll(g, ev) {
      if (ev) ev.stopPropagation();
      var next = g.in_all === false;
      requestJSON("PUT", API + "/board/groups/" + g.id + "/panel", { in_all: next })
        .then(function () {
          patchGroup(g.id, { in_all: next });
          okMessage(next
            ? "「" + g.name + "」会出现在「全部分组」视图"
            : "「" + g.name + "」改为只在选中该分组时显示");
          loadMeta();
          loadItems(true);
        })
        .catch(function (e) { configMessage("保存分组设置失败：" + e.message); });
    }

    function onToggleVisibility(sub, ev) {
      if (ev) ev.stopPropagation();
      var next = sub.visible_in_panel === false;
      requestJSON("PUT", API + "/subscriptions/" + sub.id + "/visibility", {
        visible_in_panel: next,
      })
        .then(function () {
          patchSub(sub.id, { visible_in_panel: next });
          if (!next && subId === sub.id) setSubId(null);
          okMessage((next ? "已恢复" : "已隐藏") + "「" + (sub.name || "订阅") + "」在展板的显示");
          refreshConfig();
          loadItems(true);
        })
        .catch(function (e) { configMessage("保存显示开关失败：" + e.message); });
    }

    function beginEditSub(sub) {
      setEditId(sub.id);
      setDraft(draftFromSub(sub));
      setAdding(false);
    }

    function closeEditor() {
      setEditId(null);
      setDraft(null);
      setAdding(false);
      setNewDraft(emptySubDraft());
    }

    function setDraftField(key, value) {
      setDraft(function (prev) { return Object.assign({}, prev, { [key]: value }); });
    }

    function setNewDraftField(key, value) {
      setNewDraft(function (prev) { return Object.assign({}, prev, { [key]: value }); });
    }

    function subPayload(d) {
      return {
        name: String(d.name || "").trim(),
        url: String(d.url || "").trim(),
        interval: parseInt(d.interval, 10) || 5,
        source_group_id: parseInt(d.source_group_id, 10) || 1,
        cookies: String(d.cookies || ""),
        black_keyword: String(d.black_keyword || ""),
        content_to_remove: String(d.content_to_remove || ""),
        max_image_number: parseInt(d.max_image_number, 10) || 0,
        ai_summary_enabled: !!d.ai_summary_enabled,
        ai_filter_enabled: !!d.title_scoring_enabled,
        exclude_from_focus: !!d.exclude_from_focus,
        enable_proxy: !!d.enable_proxy,
        stop: !!d.stop,
        visible_in_panel: d.visible_in_panel !== false,
      };
    }

    function saveSub() {
      if (!draft) return;
      var payload = subPayload(draft);
      if (!payload.name || !payload.url) {
        configMessage("名称和 URL 不能为空");
        return;
      }
      setSaveBusy(true);
      requestJSON("PATCH", API + "/board/subscriptions/" + editId, payload)
        .then(function (d) {
          applySub(d.subscription);
          okMessage("已保存「" + payload.name + "」的订阅设置");
        })
        .then(function () {
          closeEditor();
          refreshConfig();
        })
        .catch(function (e) { configMessage("保存失败：" + e.message); })
        .then(function () { setSaveBusy(false); });
    }

    function deleteSub(sub) {
      var ok = window.confirm(
        "确定删除订阅「" + (sub.name || sub.url) + "」？\n" +
        "会同时删除该订阅的文章、接收端与展板已读/收藏记录，且无法恢复。"
      );
      if (!ok) return;
      requestJSON("DELETE", API + "/board/subscriptions/" + sub.id)
        .then(function (d) {
          okMessage("已删除「" + (sub.name || sub.url) + "」，清理 " + (d.deleted_articles || 0) + " 篇文章");
          if (editId === sub.id) closeEditor();
          refreshConfig();
        })
        .catch(function (e) { configMessage("删除失败：" + e.message); });
    }

    function applyBatchAI() {
      var payload = {};
      if (batchGroup) payload.group_id = Number(batchGroup);
      var mapping = {
        summary: "ai_summary_enabled",
        scoring: "ai_filter_enabled",
        focus: "exclude_from_focus",
      };
      Object.keys(mapping).forEach(function (key) {
        if (batchAi[key] === "on") payload[mapping[key]] = true;
        if (batchAi[key] === "off") payload[mapping[key]] = false;
      });
      if (Object.keys(payload).length === (batchGroup ? 1 : 0)) {
        configMessage("至少选择一个要开启或关闭的 AI 开关");
        return;
      }
      setSaveBusy(true);
      postJSON(API + "/board/subscriptions/batch-config", payload)
        .then(function (d) {
          okMessage("已更新 " + (d.updated || 0) + " 个订阅源");
          refreshConfig();
        })
        .catch(function (e) { configMessage("批量设置失败：" + e.message); })
        .then(function () { setSaveBusy(false); });
    }

    function beginAdd() {
      var d = emptySubDraft();
      if (groups.length) d.source_group_id = groups[0].id;
      setNewDraft(d);
      setAdding(true);
      setEditId(null);
      setDraft(null);
      setSubTrans({ target_language: "zh-CN", auto_translate: false, model: "" });
    }

    function saveNewSub() {
      var payload = subPayload(newDraft);
      if (!payload.name || !payload.url) {
        configMessage("名称和 URL 不能为空");
        return;
      }
      setSaveBusy(true);
      postJSON(API + "/board/subscriptions", payload)
        .then(function (d) {
          okMessage("已添加订阅「" + payload.name + "」");
          setAdding(false);
          setNewDraft(emptySubDraft());
          if (d.subscription) applySub(d.subscription);
        })
        .then(function () {
          refreshConfig();
        })
        .catch(function (e) { configMessage("添加失败：" + e.message); })
        .then(function () { setSaveBusy(false); });
    }

  function switchBtn(on, label, onClick) {
    return el("button", {
      style: Object.assign({}, S.switchBtn, {
        borderColor: on ? "rgba(60,160,80,.7)" : "rgba(127,127,127,.45)",
      }, on ? S.switchOn : null),
      onClick: onClick,
    }, label + (on ? " · 开" : " · 关"));
  }

    /* ---- 条目渲染 ---- */
    /* 文章操作改成图标按钮：语义靠 title/aria-label 保留，选中态用颜色区分 */
    function actionButtons(item, extraStyle) {
      var iconSize = isMobile ? 15 : 14;
      var btnStyle = isMobile ? S.fbIconMobile : null;

      function btn(key, opts) {
        return el("button", {
          key: key, type: "button",
          style: Object.assign({}, S.fbIcon, btnStyle, opts.active ? opts.onStyle : null),
          title: opts.title,
          "aria-label": opts.title,
          "aria-pressed": opts.pressed === undefined ? null : (opts.pressed ? "true" : "false"),
          onClick: opts.onClick,
        }, articleIcon(opts.icon, { size: iconSize, filled: opts.filled }));
      }

      return el("div", { style: Object.assign({}, S.fbActs, extraStyle || null) }, [
        btn("like", {
          icon: "like",
          title: item.feedback === 1 ? "已喜欢（点击取消）" : "喜欢",
          active: item.feedback === 1, onStyle: S.fbIconLike,
          pressed: item.feedback === 1,
          onClick: function (e) { onFeedback(item, 1, e); },
        }),
        btn("dislike", {
          icon: "dislike",
          title: item.feedback === -1 ? "已标记不感兴趣（点击取消）" : "不感兴趣",
          active: item.feedback === -1, onStyle: S.fbIconDislike,
          pressed: item.feedback === -1,
          onClick: function (e) { onFeedback(item, -1, e); },
        }),
        btn("star", {
          icon: "star",
          title: item.starred ? "已收藏（点击取消）" : "收藏",
          active: item.starred, onStyle: S.fbIconStar, filled: !!item.starred,
          pressed: !!item.starred,
          onClick: function (e) { onStar(item, e); },
        }),
        item.read && !item.delivered ? btn("unread", {
          icon: "unread",
          title: "标为未读",
          onClick: function (e) { onMarkUnread(item, e); },
        }) : null,
        item.link ? btn("link", {
          icon: copiedId === item.id ? "check" : "link",
          title: copiedId === item.id ? "已复制链接" : "复制文章链接",
          active: copiedId === item.id, onStyle: S.fbIconCopied,
          onClick: function (e) { onCopyLink(item, e); },
        }) : null,
        item.link ? el("a", {
          key: "open", href: item.link, target: "_blank", rel: "noopener noreferrer",
          style: Object.assign({}, S.fbIcon, btnStyle, { textDecoration: "none", boxSizing: "border-box" }),
          title: "在新页面打开原网页",
          "aria-label": "在新页面打开原网页",
          onClick: function (e) { e.stopPropagation(); },
        }, articleIcon("external", { size: iconSize })) : null,
      ]);
    }

    function metaBits(item) {
      var tr = transCache[item.id];
      var note = notesCache[item.id];
      return [
        el("span", { key: "s" }, item.subscription_name || ""),
        el("span", { key: "t" }, fmtTime(item)),
        item.delivered
          ? el("span", { key: "d", style: S.badgeSoft }, "已推送")
          : null,
        item.filter_kind === "ai" || item.ai_filter_result === 1
          ? el("span", { key: "ai", style: S.aiBadge, title: item.filter_reason || "" }, "历史 AI 已过滤")
          : item.filter_kind === "score"
            ? el("span", {
                key: "score-filter",
                style: S.aiBadge,
                title: item.filter_reason || "",
              }, "评分过滤 · " + (item.total_score == null ? "-" : item.total_score) +
                "/" + (item.filter_threshold == null ? "-" : item.filter_threshold))
            : null,
        item.filter_kind === "score"
          ? el("span", {
              key: "filter-reason",
              style: Object.assign({}, S.note, { flexBasis: "100%" }),
              title: item.filter_reason || "",
            }, "过滤原因：" + (item.filter_reason || "综合评分低于过滤阈值"))
          : null,
        tr ? el("span", { key: "tr", style: S.badgeTrans }, "已翻译") : null,
        note && note.note_text
          ? el("span", { key: "nt", style: S.badgeSoft }, "有注解")
          : null,
      ];
    }

    function unreadDot(item) {
      return el("span", {
        style: item.read ? Object.assign({}, S.dot, S.dotRead) : S.dot,
        title: item.read ? "已读" : "未读",
        "aria-label": item.read ? "已读" : "未读",
      });
    }

    function cardStyle(item, base) {
      return Object.assign({}, base, item.read ? { opacity: 0.6 } : null);
    }

    function scoreStateLabel(item) {
      var state = item.reading_state || item.score_state || "";
      if (state === "pending" || state === "waiting") return "待分析";
      if (state === "old" || state === "unscored") return "旧文";
      if (state === "scored" || item.total_score !== null && item.total_score !== undefined) {
        return item.level || (Number(item.total_score) + " 分");
      }
      return "未评分";
    }

    function renderScoreBreakdown(item) {
      var totalScore = item.total_score;
      var state = item.reading_state || item.score_state || "";
      var scored = state === "scored" || (totalScore !== null && totalScore !== undefined);
      return el("div", { style: { display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" } },
        el("span", { style: S.scoreBadge }, scoreStateLabel(item)),
        scored ? el("span", { style: S.note },
          "总分 " + totalScore + " · 内容 " + (item.content_score == null ? "—" : item.content_score) +
          " · 兴趣 " + (item.interest_score == null ? "—" : item.interest_score)) : null,
        (item.reason || item.reading_reason)
          ? el("span", { style: Object.assign({}, S.note, { flexBasis: "100%" }) }, item.reason || item.reading_reason)
          : null
      );
    }

    function startCompactHover(item) {
      if (isMobile) return;
      if (hoverTimer.current) clearTimeout(hoverTimer.current);
      hoverTimer.current = setTimeout(function () {
        hoverTimer.current = null;
        setHoverPreview(item);
      }, 420);
    }

    function stopCompactHover(item) {
      if (hoverTimer.current) {
        clearTimeout(hoverTimer.current);
        hoverTimer.current = null;
      }
      setHoverPreview(function (old) { return old && old.id === item.id ? null : old; });
    }

    function renderCompact(item) {
      var rowStyle = Object.assign({}, S.compactRow, item.read ? { opacity: 0.62 } : null);
      return el("div", {
        key: item.id,
        style: { position: "relative", minWidth: 0 },
        onMouseEnter: function () { startCompactHover(item); },
        onMouseLeave: function () { stopCompactHover(item); },
      },
        el("div", {
          style: rowStyle, "data-airss-card": item.id,
          onClick: function () { openPreview(item); },
          title: item.title || "(无标题)",
        },
          unreadDot(item),
          el("div", { style: S.compactTitle }, item.title || "(无标题)"),
          isMobile ? null : el("div", { style: S.compactMeta },
            el("span", null, item.subscription_name || ""),
            el("span", null, fmtTime(item)),
            el("span", { style: S.scoreBadge }, scoreStateLabel(item))
          )
        ),
        !isMobile && hoverPreview && hoverPreview.id === item.id
          ? el("div", { style: S.previewHover, role: "tooltip" },
              el("div", { style: { fontWeight: 650, marginBottom: 5 } }, item.title || "(无标题)"),
              el("div", { style: Object.assign({}, S.metaLine, { marginBottom: 5 }) }, metaBits(item)),
              renderScoreBreakdown(item))
          : null
      );
    }

    function showPhoto(item) {
      lightbox[1](item.id);
      markReadLocal(item, true);
    }

    function photoProps(item) {
      if (!imagesMode) return {};
      return {
        role: "button", tabIndex: 0, "aria-label": "查看大图：" + (item.title || "无标题"),
        onClick: function (e) { e.stopPropagation(); showPhoto(item); },
        onKeyDown: function (e) {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); showPhoto(item); }
        },
      };
    }

    function renderImageCard(item) {
      var title = item.title || "(无标题)";
      var clipped = { overflow: "hidden", whiteSpace: "nowrap", textOverflow: "ellipsis" };
      return el("div", {
        key: item.id, "data-airss-card": item.id,
        style: cardStyle(item, Object.assign({}, S.card, {
          boxSizing: "border-box", width: "100%", minWidth: 0,
        })),
        onClick: function () { openItem(item); },
      },
        item.image ? el("img", Object.assign(photoProps(item), {
          src: item.image, loading: "lazy", alt: "",
          style: {
            width: "100%", height: "auto", display: "block",
            background: "rgba(127,127,127,.08)", cursor: "zoom-in",
          },
        })) : el("div", {
          style: Object.assign({}, S.note, {
            width: "100%", aspectRatio: "16 / 9", display: "grid", placeItems: "center",
          }),
        }, item.cover_pending ? "加载封面…" : "暂无图片"),
        el("div", { style: Object.assign({}, S.cardBody, {
          boxSizing: "border-box", width: "100%", padding: "8px 7px", gap: 4,
        }) },
          el("div", { style: { display: "flex", gap: 5, alignItems: "center", height: 21 } },
            unreadDot(item), el("div", { title: title, style: Object.assign({}, S.cardTitle, clipped) }, title)),
          el("div", { style: Object.assign({}, S.metaLine, { height: 18, flexWrap: "nowrap", overflow: "hidden", whiteSpace: "nowrap" }) }, metaBits(item)),
          actionButtons(item, { flexWrap: "nowrap", gap: 2, overflowX: "auto", height: 30 })
        )
      );
    }

    function renderCard(item) {
      var children = [];
      if (item.image) {
        children.push(el("img", {
          key: "img", src: item.image, loading: "lazy", alt: "",
          style: { width: "100%", height: "auto", display: "block" },
        }));
      }
      children.push(el("div", {
        key: "b", style: S.cardBody,
      }, [
        el("div", {
          key: "h",
          style: { display: "flex", gap: 8, alignItems: "flex-start" },
        }, unreadDot(item), el("div", { style: S.cardTitle }, item.title || "(无标题)")),
        el("div", { key: "m", style: S.metaLine }, metaBits(item)),
        el("div", { key: "f", style: { marginTop: "auto", paddingTop: 4 } }, actionButtons(item)),
      ]));
      return el("div", {
        key: item.id, style: cardStyle(item, S.card), "data-airss-card": item.id,
        onClick: function () { openItem(item); },
      }, children);
    }

    function renderRow(item) {
      var expanded = expandedId === item.id;
      var body = expandBody[item.id];
      var row = el("div", {
        key: "row", style: cardStyle(item, S.row),
        "data-airss-card": item.id,
        onClick: function () { openItem(item); },
      },
        el("div", { style: { flex: 1, display: "flex", flexDirection: "column", gap: 6, minWidth: 0 } },
          el("div", { style: { display: "flex", gap: 8, alignItems: "flex-start" } },
            unreadDot(item),
            el("div", { style: S.cardTitle }, item.title || "(无标题)")),
          el("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } },
            el("div", { style: S.metaLine }, metaBits(item)),
            actionButtons(item, { marginLeft: "auto" }),
            el("button", {
              type: "button",
              style: Object.assign({}, S.fbIcon, isMobile ? S.fbIconMobile : null, {
                width: isMobile ? 30 : 22, background: "transparent", borderColor: "transparent",
              }),
              title: expanded ? "收起正文" : "展开正文",
              "aria-label": expanded ? "收起正文" : "展开正文",
              "aria-expanded": expanded ? "true" : "false",
              onClick: function (e) { toggleExpand(item, e); },
            }, articleIcon("chevron", {
              size: isMobile ? 15 : 14,
              style: {
                display: "block", transition: "transform .2s ease",
                transform: expanded ? "rotate(180deg)" : "none",
              },
            }))
          )
        )
      );
      if (!expanded) {
        return el("div", { key: item.id, style: { display: "flex", flexDirection: "column" } },
          row,
          el("div", {
            style: {
              maxHeight: 0, opacity: 0, overflow: "hidden",
              transition: "max-height .25s ease, opacity .2s ease",
            },
          })
        );
      }
      return el("div", { key: item.id, style: { display: "flex", flexDirection: "column" } },
        row,
        el("div", {
          style: {
            maxHeight: 4000, opacity: 1, overflow: "hidden",
            border: "1px solid rgba(127,127,127,.3)", borderTop: "none",
            borderRadius: "0 0 10px 10px", padding: "10px 14px",
            lineHeight: 1.7, wordBreak: "break-word",
            transition: "max-height .25s ease, opacity .2s ease",
          },
        },
          body === undefined
            ? el("span", { style: S.note }, "正文加载中…")
            : (body
                ? el("div", { dangerouslySetInnerHTML: { __html: body } })
                : el("span", { style: S.note }, "这个源没有给正文，点开文章看原文链接。"))
        )
      );
    }

    function renderMagazine(item) {
      return el("div", {
        key: item.id, style: cardStyle(item, S.magazineCard),
        "data-airss-card": item.id,
        onClick: function () { openItem(item); },
      },
        item.image ? el("img", Object.assign(photoProps(item), {
          src: item.image, loading: "lazy", alt: "", style: S.magazineImg,
        })) : null,
        el("div", {
          style: {
            padding: "10px 12px", display: "flex", flexDirection: "column",
            gap: 6, flex: 1, minWidth: 0,
          },
        },
          el("div", { style: { display: "flex", gap: 8, alignItems: "flex-start" } },
            unreadDot(item),
            el("div", { style: S.cardTitle }, item.title || "(无标题)")),
          el("div", { style: S.metaLine }, metaBits(item)),
          actionButtons(item)
        )
      );
    }

    function renderOverlay() {
      if (!current) return null;
      var idx = readingTab ? currentIndex() : -1;
      return el(ArticleOverlay, {
        key: "overlay-" + current.id,
        current: current,
        detail: detail,
        defaultLang: transLang,
        translationCache: transCache,
        translateSettings: (settings && settings.available) ? settings.translate : null,
        notesCache: notesCache,
        onClose: closeOverlay,
        onTranslation: cacheTranslation,
        onNoteSaved: cacheNote,
        onLangChange: function (v) {
          setTransLang(v);
          writeStored("airss.translateLang", v);
        },
        onPrev: idx > 0 ? function () { navigate(-1); } : null,
        onNext: idx >= 0 && idx < items.length - 1 ? function () { navigate(1); } : null,
        prevTitle: idx > 0 ? (items[idx - 1].title || "") : "",
        nextTitle: idx >= 0 && idx < items.length - 1 ? (items[idx + 1].title || "") : "",
        renderActions: actionButtons,
      });
    }

    function renderPreviewPane() {
      if (!previewItem) return null;
      var item = previewDetail && previewDetail.id === previewItem.id
        ? previewDetail : previewItem;
      var content = previewDetail && previewDetail.id === previewItem.id
        ? previewDetail.content : null;
      return el("aside", { style: S.previewPane, "aria-label": "文章预览" },
        el("div", { style: { display: "flex", alignItems: "flex-start", gap: 8, marginBottom: 10 } },
          el("div", { style: { flex: 1, minWidth: 0 } },
            el("h2", { style: { margin: "0 0 6px", fontSize: 19, lineHeight: 1.45 } }, item.title || "(无标题)"),
            el("div", { style: S.metaLine }, metaBits(item))),
          el("button", {
            type: "button", style: S.iconBtn, onClick: closePreview,
            title: "关闭预览", "aria-label": "关闭预览",
          }, toolbarIcon("close", 14))
        ),
        renderScoreBreakdown(item),
        item.image ? el("img", Object.assign(photoProps(item), {
          src: item.image, alt: "", loading: "lazy",
          style: { display: "block", maxWidth: "100%", maxHeight: 260, objectFit: "contain", margin: "10px auto", borderRadius: 8 },
        })) : null,
        el("div", { style: { margin: "10px 0" } }, actionButtons(item)),
        previewDetail && previewDetail.id === previewItem.id
          ? (content
              ? el("div", { className: "airss-reader-body", style: S.readerBody, dangerouslySetInnerHTML: { __html: content } })
              : el("div", { style: S.note }, "这个源没有提供正文。可打开原文链接继续阅读。"))
          : el("div", { style: S.note }, "正在加载正文…"),
        item.link ? el("div", { style: { marginTop: 12 } },
          el("a", { href: item.link, target: "_blank", rel: "noreferrer", style: { color: "inherit" } }, "在新标签打开原文 ↗")) : null
      );
    }

    /* ---- 展板页 ---- */
    function renderBoardTab() {
      var viewCapsule = el(ViewToggle, {
        value: activeLayout, onChange: changeLayout, compact: isMobile,
      });

      function toggleMenu(key, e) {
        var rect = e.currentTarget.getBoundingClientRect();
        setUi(function (prev) {
          var next = Object.assign({}, prev);
          if (prev.menu === key) {
            next.menu = null;
          } else {
            next.menu = key;
            next.searchOpen = false;
            next.menuTop = Math.round(rect.bottom + 6);
          }
          return next;
        });
      }

      function menuItem(key, label, count, selected, onPick, title) {
        return el("button", {
          key: key, type: "button", role: "option",
          "aria-selected": selected ? "true" : "false",
          title: title || "",
          style: Object.assign({}, S.ddMenuItem, selected ? S.ddMenuItemOn : null),
          onClick: function () {
            setUiPart("menu", null);
            onPick();
          },
        },
          el("span", {
            style: {
              display: "inline-flex", width: 14, flexShrink: 0,
              opacity: selected ? 1 : 0,
            },
          }, articleIcon("check", { size: 13 })),
          el("span", {
            style: {
              flex: 1, minWidth: 0, overflow: "hidden",
              textOverflow: "ellipsis", whiteSpace: "nowrap",
            },
          }, label),
          (count === null || count === undefined || count === "") ? null
            : el("span", { style: S.ddCount }, count)
        );
      }

      function menuStyle(right) {
        if (isMobile) {
          // 窄屏：菜单铺满宽度，用 fixed 避开任何祖先容器的裁剪
          return {
            position: "fixed", top: ui.menuTop || 0, left: 10, right: 10,
            minWidth: 0, maxWidth: "none", maxHeight: "60vh",
          };
        }
        return right ? { left: "auto", right: 0 } : null;
      }

      function dropdown(key, iconName, label, nodes, opts) {
        opts = opts || {};
        var open = ui.menu === key;
        return el("div", {
          key: key,
          style: Object.assign({}, S.dd,
            isMobile
              ? { maxWidth: 140, flexShrink: 0 }
              : { maxWidth: 220 }),
          "data-airss-pop": "1",
        },
          el("button", {
            type: "button",
            style: Object.assign({}, S.ddTrigger,
              isMobile ? { padding: "4px 6px", fontSize: 11, gap: 4 } : null,
              opts.plain ? { borderColor: "transparent", padding: "4px 8px", fontSize: 12.5 } : null,
              open ? S.ddTriggerOn : null),
            title: opts.title || label,
            "aria-haspopup": "listbox",
            "aria-expanded": open ? "true" : "false",
            onClick: function (e) { toggleMenu(key, e); },
          },
            (isMobile || !iconName) ? null
              : el("span", { style: S.ddIcon }, toolbarIcon(iconName, 13)),
            el("span", { style: S.ddLabel }, label),
            el("span", { style: S.ddChev }, articleIcon("chevron", { size: 10 }))
          ),
          open ? el("div", {
            style: Object.assign({}, S.ddMenu, menuStyle(opts.right)),
            role: "listbox",
          }, nodes) : null
        );
      }

      var sortDefs = imagesMode
        ? [["newest", "最新优先"], ["oldest", "最早优先"]]
        : (reading.enabled
          ? [["smart", "智能排序"], ["newest", "最新优先"], ["oldest", "最早优先"]]
          : [["newest", "最新优先"], ["oldest", "最早优先"]]);
      var sortMenu = sortDefs.map(function (sd) {
        return menuItem("o-" + sd[0], sd[1], null, activeSort === sd[0], function () {
          if (imagesMode) {
            setImageSort(sd[0]);
            writeStored("airss.imageSort", sd[0]);
          } else {
            setSort(sd[0]);
            writeStored("airss.sort", sd[0]);
          }
        });
      });

      var viewDefs = [
        ["unread", "未读", counts.unread],
        ["all", "全部", counts.total],
        ["starred", "收藏", counts.starred],
        ["liked", "喜欢", counts.liked],
        ["disliked", "不感兴趣", counts.disliked],
        ["filtered", "已过滤", counts.filtered],
      ];
      var viewLabel = "未读";
      var viewMenu = viewDefs.map(function (vd) {
        if (vd[0] === activeView) viewLabel = vd[1];
        return menuItem("v-" + vd[0], vd[1], vd[2], activeView === vd[0], function () {
          setActiveView(vd[0]);
        });
      });
      // 窄屏放不下独立的排序按钮，排序并进第一个下拉，省一行也省一个按钮
      if (isMobile) {
        viewMenu.push(el("div", {
          key: "sort-head",
          style: Object.assign({}, S.ddMenuHead, {
            marginTop: 4, paddingTop: 8,
            borderTop: "1px solid rgba(127,127,127,.28)",
          }),
        }, "排序"));
        viewMenu = viewMenu.concat(sortMenu);
      }

      var groupLabel = (activeGroupId === null || activeGroupId === undefined)
        ? "全部分组" : subGroupName(activeGroups, activeGroupId);
      var groupMenu = [menuItem("g-all", "全部分组", null, activeGroupId === null, function () {
        setActiveGroupId(null);
        setActiveSubId(null);
      }, imagesMode ? "只显示图片分组" : "不含被设为「不在全部分组」的图片分组")].concat(activeGroups.map(function (g) {
        return menuItem("g-" + g.id, g.name, g.unread || null, activeGroupId === g.id, function () {
          setActiveGroupId(g.id);
          setActiveSubId(null);
        }, imagesMode ? "图片分组" : "阅读分组");
      }));

      // 订阅源下拉按分组归类，和「订阅源」页的分组展示保持一致
      var visibleSubs = activeSubs.filter(function (s) {
        if (activeGroupId !== null && s.group_id !== activeGroupId) return false;
        // 隐藏的订阅不出现在选择器里，除非当前正选中它
        return s.visible_in_panel !== false || activeSubId === s.id;
      });
      var subMenu = [menuItem("s-all", "全部订阅源", null, activeSubId === null, function () {
        setActiveSubId(null);
      })];
      var seenGroup = {};
      activeGroups.forEach(function (g) {
        var members = visibleSubs.filter(function (s) { return s.group_id === g.id; });
        if (!members.length) return;
        seenGroup[g.id] = true;
        subMenu.push(el("div", { key: "sh-" + g.id, style: S.ddMenuHead }, g.name));
        members.forEach(function (s) {
          subMenu.push(menuItem("s-" + s.id, s.name, s.unread || null, activeSubId === s.id, function () {
            setActiveSubId(s.id);
          }));
        });
      });
      var orphans = visibleSubs.filter(function (s) { return !seenGroup[s.group_id]; });
      if (orphans.length) {
        subMenu.push(el("div", { key: "sh-orphan", style: S.ddMenuHead }, "其他分组"));
        orphans.forEach(function (s) {
          subMenu.push(menuItem("s-" + s.id, s.name, s.unread || null, activeSubId === s.id, function () {
            setActiveSubId(s.id);
          }));
        });
      }

      var subLabel = (activeSubId === null || activeSubId === undefined) ? "全部订阅源" : currentSubName();

      var sortNode = isMobile
        ? null
        : dropdown("sort", null, (sortDefs.filter(function (sd) { return sd[0] === activeSort; })[0] || sortDefs[0])[1], sortMenu, {
            title: "排序方式", right: true, plain: true,
          });

      var searchNode = el("span", {
        "data-airss-pop": "1",
        style: { display: "inline-flex", flexShrink: 0 },
      },
        el("button", {
          type: "button",
          style: Object.assign({}, S.iconBtn, (ui.searchOpen || query) ? S.iconBtnOn : null),
          title: query ? "搜索：" + query : "搜索标题 / 作者",
          "aria-label": "搜索",
          "aria-expanded": ui.searchOpen ? "true" : "false",
          onClick: function () {
            setUi(function (prev) {
              return Object.assign({}, prev, {
                menu: null, searchOpen: !prev.searchOpen,
              });
            });
          },
        }, toolbarIcon("search", 14))
      );

      function clearSearch() {
        setQInput("");
        setQuery("");
      }

      var searchPop = ui.searchOpen ? el("div", {
        style: Object.assign({}, S.searchPop,
          isMobile ? { left: 0, right: 0, width: "auto", maxWidth: "none" } : null),
        "data-airss-pop": "1",
      },
        el("div", { style: S.searchField },
          el("span", {
            style: { display: "inline-flex", opacity: 0.5, flexShrink: 0 },
          }, toolbarIcon("search", 13)),
          el("input", {
            value: qInput,
            autoFocus: true,
            placeholder: "搜索标题 / 作者",
            "aria-label": "搜索标题或作者",
            onChange: function (e) { setQInput(e.target.value); },
            onKeyDown: function (e) {
              if (e.key === "Enter") {
                setQuery(qInput);
                setUiPart("searchOpen", false);
              } else if (e.key === "Escape") {
                setUiPart("searchOpen", false);
              }
            },
            style: S.searchInput,
          }),
          (query || qInput) ? el("button", {
            type: "button",
            style: {
              display: "inline-flex", padding: 0, border: 0, background: "transparent",
              color: "inherit", opacity: 0.6, cursor: "pointer", flexShrink: 0,
            },
            title: "清除输入",
            onClick: clearSearch,
          }, toolbarIcon("close", 12)) : null
        ),
        el("div", { style: S.searchHint },
          el("span", null, "Enter 搜索 · Esc 关闭"),
          query ? el("button", {
            type: "button",
            style: Object.assign({}, S.linkBtn, { marginLeft: "auto" }),
            onClick: clearSearch,
          }, "清除筛选") : null
        )
      ) : null;

      var toolbar = el("div", {
        style: Object.assign({}, S.toolbarRow,
          isMobile ? {
            gap: 3, flexWrap: "nowrap", overflowX: "auto",
            WebkitOverflowScrolling: "touch",
          } : null),
      },
        dropdown("view", "filter", viewLabel, viewMenu, {
          title: (isMobile ? "筛选与排序：" : "筛选：") + viewLabel,
        }),
        dropdown("group", "folder", groupLabel, groupMenu, { title: "分组：" + groupLabel }),
        dropdown("sub", "rss", subLabel, subMenu, { title: "订阅源：" + subLabel }),
        searchNode,
        isMobile ? null : el("span", { style: { flex: 1, minWidth: 4 } }),
        sortNode,
        imagesMode && activeLayout === "card" ? el("select", {
          style: S.smallSelect, "aria-label": "图片尺寸（列宽）", title: "图片尺寸（列宽）", value: imageSize[0],
          onChange: function (e) {
            refBox.current.suppressScrollReadUntil = Date.now() + 400;
            imageSize[1](e.target.value);
            writeStored("airss.imageSize", e.target.value);
          },
        }, el("option", { value: "small" }, "小图"), el("option", { value: "medium" }, "中图"),
          el("option", { value: "large" }, "大图")) : null,
        viewCapsule
      );

      var toolbarWrap = el("div", { style: S.toolbarWrap }, toolbar, searchPop);

      var readCount = activeView === "unread" ? scopeUnreadCount() : 0;
      var readScope = readAllScopeText();
      var fab = el("div", {
        style: Object.assign({}, S.fabWrap, isMobile ? { right: 14, bottom: 14 } : null),
        "data-airss-pop": "1",
      },
        ui.readAllOpen ? el("div", { style: S.fabPanel },
          el("div", { style: { fontWeight: 700, marginBottom: 4 } }, "标记为已读"),
          el("div", { style: { opacity: 0.7, lineHeight: 1.55 } },
            "当前筛选：" + readScope +
            (readCount ? "，共 " + readCount + " 篇" : "") +
            "。含还没滚动加载的条目。"),
          el("div", {
            style: { display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 10 },
          },
            el("button", {
              style: S.btn,
              onClick: function () { setUiPart("readAllOpen", false); },
            }, "取消"),
            el("button", {
              style: Object.assign({}, S.btn, S.fabConfirm),
              onClick: onReadAll,
            }, "标为已读")
          )
        ) : null,
        el("button", {
          type: "button",
          style: Object.assign({}, S.fab, isMobile ? { height: 44, fontSize: 12.5 } : null),
          title: "把当前筛选下的文章标为已读",
          "aria-expanded": ui.readAllOpen ? "true" : "false",
          onClick: function () {
            setUi(function (prev) {
              return Object.assign({}, prev, {
                menu: null, searchOpen: false,
                readAllOpen: !prev.readAllOpen,
              });
            });
          },
        },
          articleIcon("check", { size: 15 }),
          el("span", null, "标记已读"),
          readCount ? el("span", { style: S.fabCount }, readCount) : null
        )
      );
      var main;
      if (available === false) {
        main = el("div", { style: S.empty },
          "airss 数据库还没生成（rss.db 不存在）。先让 airss 抓取一次，展板就会有数据。");
      } else if (loadErr) {
        main = el("div", { style: S.empty }, loadErr,
          el("div", { style: { marginTop: 10 } },
            el("button", { style: S.btn, onClick: onRefresh }, "重试")));
      } else if (!items.length && !loading) {
        main = el("div", { style: S.empty },
          activeView === "unread" ? (imagesMode ? "暂无未读图片。" : "暂无未读条目，都看完啦。")
            : activeView === "starred" ? "还没有收藏的条目。"
            : activeView === "liked" ? "没有标记为喜欢的条目。"
            : activeView === "disliked" ? "没有标记为不感兴趣的条目。"
            : activeView === "filtered" ? "没有低于过滤阈值的评分文章，也没有历史 AI 过滤记录。"
            : (imagesMode ? "没有符合条件的图片。" : "没有符合条件的条目。"));
      } else {
        var listNode;
        if (activeLayout === "compact") {
          listNode = el("div", {
            style: { display: "flex", flexDirection: "column", borderTop: "1px solid rgba(127,127,127,.17)" },
          }, items.map(renderCompact));
        } else if (activeLayout === "magazine") {
          listNode = el("div", {
            style: isMobile
              ? Object.assign({}, S.magazineGrid, { gridTemplateColumns: "1fr", gap: 12 })
              : S.magazineGrid,
          }, items.map(renderMagazine));
        } else if (activeLayout === "list") {
          listNode = el("div", { style: S.listWrap }, items.map(renderRow));
        } else {
          if (imagesMode) {
            var imageMinColumn = IMAGE_COLUMN_MIN[imageSize[0]] || IMAGE_COLUMN_MIN.medium;
            var imageColumns = masonryColumnCount(masonryWidth, imageMinColumn, IMAGE_GAP);
            var masonryCols = [];
            for (var col = 0; col < imageColumns; col++) masonryCols.push([]);
            items.forEach(function (item, idx) { masonryCols[idx % imageColumns].push(item); });
            listNode = el("div", {
              ref: masonryRef,
              style: { display: "flex", alignItems: "flex-start", gap: IMAGE_GAP },
            }, masonryCols.map(function (colItems, ci) {
              return el("div", {
                key: "masonry-col-" + ci,
                style: {
                  flex: "1 1 0", minWidth: 0,
                  display: "flex", flexDirection: "column", gap: IMAGE_GAP,
                },
              }, colItems.map(renderImageCard));
            }));
          } else {
            listNode = el("div", { style: S.grid }, items.map(renderCard));
          }
        }
        main = el("div", null,
          listNode,
          loading ? el("div", { style: S.empty }, "加载中…") : null
        );
      }

      var boardContent = previewItem && activeLayout === "compact" && !isMobile
        ? el("div", {
            style: {
              display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(300px, 42%)",
              gap: 12, alignItems: "start",
            },
          }, main, renderPreviewPane())
        : main;

      return el("div", null,
        toolbarWrap, boardContent,
        imagesMode && lightbox[0] != null && items.some(function (item) { return item.id === lightbox[0] && item.image; })
          ? el(ImageLightbox, {
              items: items, id: lightbox[0], onSelect: showPhoto, onStar: onStar, onOpen: openItem,
              onClose: function () { lightbox[1](null); }, hasMore: hasMore, loading: loading,
              loadMore: function () { loadItems(false, items.length); },
            }) : null,
        el("div", { id: "airss-sentinel", style: { height: 8 } }),
        items.length > 0 && autoReadCount
          ? el("div", { style: Object.assign({}, S.note, { textAlign: "center", padding: "6px 0 14px" }) },
              "本次已自动标 " + autoReadCount + " 篇已读")
          : null,
        fab
      );
    }

    /* ---- 订阅源页 ---- */
    function field(label, node, wide) {
      return el("label", { style: wide ? Object.assign({}, S.field, S.fieldWide) : S.field },
        el("span", { style: S.label }, label), node);
    }

    function check(label, checked, onChange) {
      return el("label", {
        style: { display: "flex", alignItems: "center", gap: 6, fontSize: 13 },
      },
        el("input", { type: "checkbox", checked: !!checked, onChange: onChange }),
        label
      );
    }

    function groupOptions(selected) {
      var options = groups.map(function (g) {
        return el("option", { key: g.id, value: String(g.id) }, g.name);
      });
      var has = groups.some(function (g) { return g.id === selected; });
      if (!has && selected) {
        options.unshift(el("option", { key: "missing", value: String(selected) },
          "分组 " + selected + "（不存在）"));
      }
      return options;
    }

    function renderSubEditor(sub, d, isNew) {
      // 新增表单写 newDraft，编辑表单写 draft；两者共用这套输入控件。
      var setField = isNew ? setNewDraftField : setDraftField;
      return el("div", {
        key: isNew ? "new-sub-editor" : "sub-editor-" + (sub && sub.id),
        style: Object.assign({}, S.subRow, {
          alignItems: "stretch", flexWrap: "nowrap", flexDirection: "column", gap: 12,
          borderColor: "rgba(80,140,220,.55)",
        }),
      },
        el("div", { style: { display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" } },
          el("span", { style: { fontWeight: 700, fontSize: 14 } },
            isNew ? "添加订阅" : "编辑订阅 · " + (sub.name || sub.id)),
          !isNew ? el("span", { style: S.note }, "ID " + sub.id) : null
        ),
        el("div", { style: S.formGrid },
          field("RSS URL", el("input", {
            style: S.input, type: "text", value: d.url,
            placeholder: "https://example.com/feed.xml",
            onChange: function (e) { setField("url", e.target.value); },
          }), true),
          field("名称", el("input", {
            style: S.input, type: "text", value: d.name,
            onChange: function (e) { setField("name", e.target.value); },
          })),
          field("所属分组", el("select", {
            style: S.input, value: String(d.source_group_id || 1),
            onChange: function (e) { setField("source_group_id", e.target.value); },
          }, groupOptions(Number(d.source_group_id || 1)))),
          field("抓取间隔（分钟）", el("input", {
            style: S.input, type: "number", min: 1, max: 10080, value: d.interval,
            onChange: function (e) { setField("interval", e.target.value); },
          }))
        ),
        el("div", { style: { display: "flex", gap: 14, flexWrap: "wrap" } },
          check("在展板显示", d.visible_in_panel !== false, function (e) {
            setField("visible_in_panel", e.target.checked);
          }),
          check("暂停抓取", d.stop, function (e) {
            setField("stop", e.target.checked);
          })
        ),
        el("div", {
          style: {
            border: "1px solid rgba(127,127,127,.3)", borderRadius: 10,
            padding: "10px 12px", display: "flex", flexDirection: "column", gap: 7,
          },
        },
          el("div", { style: { fontWeight: 600, fontSize: 13 } }, "AI 处理"),
          check("启用 AI 总结", d.ai_summary_enabled, function (e) {
            setField("ai_summary_enabled", e.target.checked);
          }),
          el("div", { style: S.note }, "根据所属分组的总结排期和提示词参与每日总结。"),
          check("参与标题评分", d.title_scoring_enabled, function (e) {
            setField("title_scoring_enabled", e.target.checked);
          }),
          el("div", { style: S.note },
            "开启后参与标题评分，并根据分组过滤最低分隐藏低分文章；关闭后不进行新评分。" +
            "未评分文章正常显示，不影响推送及每日总结。"),
          check("排除焦点总结", d.exclude_from_focus, function (e) {
            setField("exclude_from_focus", e.target.checked);
          }),
          el("div", { style: S.note },
            "不参与今日焦点事件聚合及概况生成。" +
            "不影响标题评分、阅读、推送和每日总结。")
        ),
        isNew
          ? null
          : el(SubscriberManager, {
              subscriptionId: sub.id,
              onChanged: function () { refreshConfig(); },
              onMessage: function (kind, text) { toastApi.showToast(text, kind === "ok" ? "success" : "error"); },
            }),
        el("details", null,
          el("summary", { style: { cursor: "pointer", fontSize: 13, opacity: 0.85 } },
            "高级设置 · 图片 / Cookies / 代理（翻译在「设置」页）"),
          el("div", {
            style: { display: "flex", flexDirection: "column", gap: 10, marginTop: 8 },
          },
            el("div", { style: S.formGrid },
              field("黑名单关键词", el("input", {
                style: S.input, type: "text", value: d.black_keyword,
                placeholder: "与插件 black_keyword 一致，可留空",
                onChange: function (e) { setField("black_keyword", e.target.value); },
              })),
              field("内容移除正则", el("input", {
                style: S.input, type: "text", value: d.content_to_remove,
                placeholder: "content_to_remove，可留空",
                onChange: function (e) { setField("content_to_remove", e.target.value); },
              })),
              field("最大图片数（0 = 不限）", el("input", {
                style: S.input, type: "number", min: 0, value: d.max_image_number,
                onChange: function (e) { setField("max_image_number", e.target.value); },
              })),
              field("Cookies", el("textarea", {
                style: Object.assign({}, S.textarea, { minHeight: 56, fontFamily: "monospace" }),
                value: d.cookies, placeholder: "cookies，可留空",
                onChange: function (e) { setField("cookies", e.target.value); },
              }), true)
            ),
            el("div", { style: { display: "flex", gap: 14, flexWrap: "wrap" } },
              check("抓取走代理", d.enable_proxy, function (e) {
                setField("enable_proxy", e.target.checked);
              })
            ),
          )
        ),
        el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap" } },
          el("button", {
            style: S.btn, disabled: saveBusy,
            onClick: isNew ? saveNewSub : saveSub,
          }, saveBusy ? "保存中…" : "保存"),
          el("button", { style: S.btn, onClick: closeEditor }, "取消"),
          !isNew && sub ? el("button", {
            style: S.dangerBtn, onClick: function () { deleteSub(sub); },
          }, "删除订阅") : null
        )
      );
    }

    /* ---- OPML 导入 / 导出 ---- */
    function submitOpml(content, filename) {
      setSaveBusy(true);
      postJSON(API + "/opml/import", { content: content })
        .then(function (d) {
          var parts = [
            "已从 " + (filename || "OPML") + " 导入 " +
            ((d && d.created) || []).length + " 个订阅",
          ];
          if (d && d.groups_created && d.groups_created.length) {
            parts.push("新建分组 " + d.groups_created.join("、"));
          }
          var skipped = (d && d.skipped) || [];
          if (skipped.length) {
            parts.push("跳过 " + skipped.length + " 个（已存在或格式不符）");
          }
          okMessage(parts.join("；"));
          refreshConfig();
        })
        .catch(function (e) {
          configMessage("OPML 导入失败：" + (e && e.message ? e.message : e));
        })
        .then(function () { setSaveBusy(false); });
    }

    function importOpmlFile() {
      var input = document.createElement("input");
      input.type = "file";
      input.accept = ".opml,.xml,text/xml,application/xml";
      input.onchange = function () {
        var file = input.files && input.files[0];
        if (!file) return;
        var reader = new FileReader();
        reader.onload = function () {
          submitOpml(String(reader.result || ""), file.name);
        };
        reader.onerror = function () { configMessage("读取 OPML 文件失败"); };
        reader.readAsText(file);
      };
      input.click();
    }

    function exportOpml() {
      fetchJSON(API + "/opml/export")
        .then(function (d) {
          if (!d || !d.ok || !d.opml) {
            throw new Error((d && d.error) || "没有可导出的订阅");
          }
          var blob = new Blob([d.opml], { type: "text/x-opml;charset=utf-8" });
          var url = URL.createObjectURL(blob);
          var a = document.createElement("a");
          a.href = url;
          a.download = d.filename || "airss-subscriptions.opml";
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
          okMessage("已导出 " + (d.count || 0) + " 个订阅");
        })
        .catch(function (e) {
          configMessage("OPML 导出失败：" + (e && e.message ? e.message : e));
        });
    }

    /* ---- 订阅列表（按分组折叠展示） ---- */
    function renderSubRow(s) {
      if (editId === s.id && draft) {
        return renderSubEditor(s, draft, false);
      }
      return el("div", { key: s.id, style: Object.assign({}, S.subRow, { marginBottom: 8 }) },
        el("div", { style: { flex: 1, minWidth: 240 } },
          el("div", { style: { fontWeight: 600, fontSize: 14, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" } },
            el("span", null, s.name || "(未命名)"),
            s.enable_proxy ? el("span", { style: S.srcBadge }, "代理") : null,
            s.ai_filter_enabled ? el("span", { style: S.badgeTrans }, "标题评分") : null,
            s.exclude_from_focus ? el("span", { style: S.badgeTrans }, "排除焦点") : null,
            s.unread ? el("span", { style: S.unreadBadge }, "未读 " + s.unread) : null,
            s.error_count > 0
              ? el("span", { style: S.aiBadge }, "失败 " + s.error_count + " 次")
              : null
          ),
          el("div", { style: S.note },
            "每 " + fmtInterval(s.interval) + " · 上次抓取 " +
            (fmtDateValue(s.last_fetch) || "还没抓过")),
          el("div", { style: { fontSize: 11, opacity: 0.5, wordBreak: "break-all" } }, s.url)
        ),
        el("div", { style: S.subActions },
          switchBtn(!s.stop, "抓取", function (e) { onToggleStop(s, e); }),
          switchBtn(s.ai_summary_enabled, "总结", function (e) { onToggleSummary(s, e); }),
          el(SubscriptionVisibilityToggle, {
            visible: s.visible_in_panel !== false,
            onToggle: function (e) { onToggleVisibility(s, e); },
          }),
          el("button", { style: S.btn, onClick: function () { beginEditSub(s); } }, "编辑")
        )
      );
    }

    function renderSubsTab() {
      if (available === false) {
        return el("div", { style: S.empty },
          "airss 数据库还没生成（rss.db 不存在）。");
      }
      var running = subs.filter(function (s) { return !s.stop; }).length;
      var summaryOn = subs.filter(function (s) { return s.ai_summary_enabled; }).length;
      var header = el("div", { style: Object.assign({}, S.header, { marginBottom: 4 }) },
        el("span", { style: S.title }, "订阅源设置"),
        el("span", { style: S.note }, "共 " + subs.length + " 个 · 抓取中 " + running + " · 总结聚合 " + summaryOn),
        el(InfoTip, {
          text: "订阅源只决定是否参与：AI 总结、标题评分、排除焦点三个开关互相独立。" +
            "排除焦点不影响标题评分、阅读、推送和每日总结；" +
            "排期、提示词、评分参数与过滤最低分在各分组设置中配置。" +
            "分组右侧可直接重命名或删除（删除仅限空分组，与 /rssgroup 命令一致）；" +
            "点「设置」可配置该分组的展板显示、评分与总结。",
        }),
        el("button", { style: S.btn, onClick: beginAdd }, "添加订阅"),
        el("button", { style: S.btn, onClick: beginAddGroup }, "添加分组"),
        el("button", { style: S.btn, onClick: importOpmlFile, disabled: saveBusy }, "导入 OPML"),
        el("button", { style: S.btn, onClick: exportOpml, disabled: saveBusy }, "导出 OPML"),
        el("button", {
          style: S.btn, onClick: onFetchAll, disabled: fetchInfo.busy,
          title: "请求 gateway 立即抓取全部未暂停的订阅源",
        }, fetchInfo.busy ? "抓取中…" : "更新全部"),
        el("button", { style: S.btn, onClick: refreshConfig }, "重新加载"),
        fetchInfo.msg ? el("span", { style: S.note }, fetchInfo.msg) : null
      );

      function batchSelect(label, key) {
        return el("label", { style: { display: "flex", gap: 5, alignItems: "center", fontSize: 12 } },
          el("span", { style: S.label }, label),
          el("select", {
            style: S.smallSelect,
            value: batchAi[key],
            onChange: function (e) {
              setBatchAi(function (prev) {
                return Object.assign({}, prev, { [key]: e.target.value });
              });
            },
          },
            el("option", { value: "keep" }, "不修改"),
            el("option", { value: "on" }, "开启"),
            el("option", { value: "off" }, "关闭")
          )
        );
      }

      var batchBar = el("div", {
        style: Object.assign({}, S.toolbar, { alignItems: "center", flexWrap: "wrap" }),
      },
        el("span", { style: { fontWeight: 600, fontSize: 13 } }, "批量 AI 开关"),
        el("select", {
          style: S.smallSelect,
          value: batchGroup,
          onChange: function (e) { setBatchGroup(e.target.value); },
        },
          el("option", { value: "" }, "全部分组"),
          groups.map(function (g) {
            return el("option", { key: "batch-" + g.id, value: String(g.id) }, g.name);
          })
        ),
        batchSelect("总结", "summary"),
        batchSelect("标题评分", "scoring"),
        batchSelect("排除焦点", "focus"),
        el("button", {
          style: S.btn, disabled: saveBusy, onClick: applyBatchAI,
        }, saveBusy ? "应用中…" : "应用"),
        el("span", { style: S.note }, "只改所选订阅源；不会按名称或分组名自动推断。")
      );

      // 按分组归类；没有订阅的分组也显示，方便挑分组添加
      var sections = [];
      var seen = {};
      groups.forEach(function (g) {
        seen[g.id] = true;
        sections.push({
          id: g.id,
          name: g.name,
          in_all: g.in_all !== false,
          items: subs.filter(function (s) { return s.group_id === g.id; }),
        });
      });
      subs.forEach(function (s) {
        if (seen[s.group_id]) return;
        seen[s.group_id] = true;
        sections.push({
          id: s.group_id,
          name: "分组 " + s.group_id,
          in_all: true,
          missing: true, // groups 表里没有这条：只读兜底，不能重命名/删除
          items: subs.filter(function (x) { return x.group_id === s.group_id; }),
        });
      });

      return el("div", null,
        header,
        batchBar,
        adding ? el("div", { style: { marginBottom: 12 } },
          renderSubEditor(null, newDraft, true)) : null,
        groupAdd ? el("div", { style: Object.assign({}, S.groupCard, { marginBottom: 12 }) },
          el("div", { style: { fontWeight: 700 } }, "新建分组"),
          el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap" } },
            el("input", {
              style: Object.assign({}, S.input, { flex: 1, minWidth: 220 }),
              value: groupNew, placeholder: "分组名称",
              onChange: function (e) { setGroupNew(e.target.value); },
              onKeyDown: function (e) { if (e.key === "Enter") saveNewGroup(); },
            }),
            el("button", { style: S.btn, onClick: saveNewGroup }, "创建"),
            el("button", { style: S.btn, onClick: function () { setGroupAdd(false); } }, "取消")
          )
        ) : null,
        !subs.length && !groups.length && !adding
          ? el("div", { style: S.empty }, "还没有订阅源，点上方「添加订阅」或「导入 OPML」创建。")
          : el("div", null, sections.map(function (g) {
              var unread = g.items.reduce(function (sum, s) { return sum + (s.unread || 0); }, 0);
              var paused = g.items.filter(function (s) { return s.stop; }).length;
              var open = groupSetId === g.id;
              return el(SubGroup, {
                key: "grp-" + g.id,
                name: g.name,
                nameNode: groupEdit === g.id ? renderGroupNameEditor(g) : null,
                meta: el("div", { style: S.groupMeta },
                  el("span", { style: S.note },
                    g.items.length + " 个订阅源" +
                    (unread ? " · 未读 " + unread : "") +
                    (paused ? " · 暂停 " + paused + " 个" : "") +
                    (g.in_all ? "" : " · 不在全部分组")),
                  g.missing ? null : renderGroupActions(g, g.items.length, true),
                  el("button", {
                    style: Object.assign({}, S.btn, {
                      padding: "1px 9px", fontSize: 12,
                      marginLeft: "auto",
                    }),
                    onClick: function () { setGroupSetId(open ? null : g.id); },
                  }, open ? "收起设置" : "设置")
                ),
                extra: open ? el("div", { style: S.groupSettings },
                  el("button", {
                    style: Object.assign({}, S.switchBtn, {
                      borderColor: g.in_all ? "rgba(60,160,80,.7)" : "rgba(127,127,127,.45)",
                    }, g.in_all ? S.switchOn : null),
                    onClick: function () { onToggleGroupInAll(g); },
                    title: "控制该分组是否出现在展板的「全部分组」视图",
                  }, g.in_all ? "全部分组 · 显示" : "全部分组 · 隐藏"),
                  el(InfoTip, {
                    text: "显示：该分组的文章会出现在「全部分组」视图和全局计数里；" +
                      "隐藏：只在选中该分组时显示，「全部分组」视图和全局未读计数不含它。",
                  }),
                  g.missing ? null : !summary || !summary.available
                    ? el("div", { style: S.note }, sumErr || "正在加载分组设置…")
                    : (summary.groups || []).filter(function (item) { return item.id === g.id; }).map(function (group) {
                        return el(StrategyGroupCard, {
                          key: "settings-" + group.id,
                          group: group,
                          defaultSummaryPrompt: summary.default_summary_prompt || "",
                        });
                      })
                ) : null,
              }, g.items.length
                ? g.items.map(renderSubRow)
                : el("div", { style: Object.assign({}, S.note, { padding: "2px 0 8px" }) },
                    "该分组还没有订阅源，可在编辑订阅时选择它。"));
            }))
      );
    }

    /* ---- 分组页（原「总结」页） ---- */
    function PromptEditor(props) {
      // props: {initial, kind, fallback, placeholder, onSave(text), saveLabel, draftKey}
      // 草稿存 refBox：父级重渲染导致组件重挂载时，未保存的输入不丢。
      var draftKey = props.draftKey || "prompt";
      var st = useState(function () {
        var d = refBox.current["draft:" + draftKey];
        return d !== undefined ? d : (props.initial || "");
      });
      var text = st[0], setText = st[1];
      var savedState = useState(false);
      var saved = savedState[0], setSaved = savedState[1];
      function change(value) {
        setText(value);
        refBox.current["draft:" + draftKey] = value;
        setSaved(false);
      }
      return el("div", null,
        el("textarea", {
          style: S.textarea, value: text,
          placeholder: props.placeholder || "",
          onChange: function (e) { change(e.target.value); },
        }),
        el("div", { style: { display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" } },
          el("button", {
            style: S.btn,
            onClick: function () {
              Promise.resolve(props.onSave(text.trim())).then(function () {
                delete refBox.current["draft:" + draftKey];
                setSaved(true);
              }).catch(function (e) {
                configMessage("保存失败：" + (e && e.message ? e.message : e));
              });
            },
          }, props.saveLabel || "保存"),
          el(PromptRewrite, { kind: props.kind, groupId: props.groupId, value: text, fallback: props.fallback, onChange: change }),
          props.onClear ? el("button", {
            style: S.btn,
            onClick: function () {
              Promise.resolve(props.onClear()).then(function () {
                if (refBox.current["draft:" + draftKey] === undefined || refBox.current["draft:" + draftKey] === text) {
                  delete refBox.current["draft:" + draftKey];
                  setText("");
                  setSaved(true);
                }
              })
                .catch(function (e) {
                  configMessage("恢复失败：" + (e && e.message ? e.message : e));
                });
            },
          }, "恢复上级/默认") : null,
          saved ? el("span", { style: { fontSize: 12, opacity: 0.7, alignSelf: "center" } }, "已保存") : null
        )
      );
    }

    function beginAddGroup() {
      setGroupAdd(true);
      setGroupNew("");
      setGroupEdit(null);
    }

    function saveNewGroup() {
      var name = String(groupNew || "").trim();
      if (!name) { configMessage("分组名称不能为空"); return; }
      postJSON(API + "/board/groups", { name: name, schedules: [] })
        .then(function () {
          okMessage("已添加分组「" + name + "」");
          setGroupAdd(false);
          setGroupNew("");
          refreshConfig();
        })
        .catch(function (e) { configMessage("添加分组失败：" + e.message); });
    }

    function beginRenameGroup(g) {
      setGroupEdit(g.id);
      setGroupName(g.name || "");
    }

    function saveGroupName(g) {
      var name = String(groupName || "").trim();
      if (!name) { configMessage("分组名称不能为空"); return; }
      requestJSON("PATCH", API + "/board/groups/" + g.id, { name: name })
        .then(function () {
          okMessage("已重命名分组为「" + name + "」");
          setGroupEdit(null);
          refreshConfig();
        })
        .catch(function (e) { configMessage("重命名失败：" + e.message); });
    }

    function deleteGroup(g) {
      if (!window.confirm("确定删除分组「" + g.name + "」？只有空分组可以删除。")) return;
      requestJSON("DELETE", API + "/board/groups/" + g.id)
        .then(function () {
          okMessage("已删除分组「" + g.name + "」");
          setGroupEdit(null);
          refreshConfig();
        })
        .catch(function (e) { configMessage("删除分组失败：" + e.message); });
    }

    /* 分组名称编辑器：订阅源页与分组页共用，保证两处重命名行为一致 */
    function renderGroupNameEditor(g) {
      return el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", flex: 1 } },
        el("input", {
          style: Object.assign({}, S.input, { flex: 1, minWidth: 180 }),
          value: groupName,
          placeholder: "分组名称",
          autoFocus: true,
          onChange: function (e) { setGroupName(e.target.value); },
          onKeyDown: function (e) {
            if (e.key === "Enter") saveGroupName(g);
            if (e.key === "Escape") setGroupEdit(null);
          },
        }),
        el("button", { style: S.btn, onClick: function () { saveGroupName(g); } }, "保存名称"),
        el("button", { style: S.btn, onClick: function () { setGroupEdit(null); } }, "取消")
      );
    }

    /* 分组操作按钮：重命名 + 删除（只有空分组可删，与命令 /rssgroup 一致） */
    function renderGroupActions(g, subCount, compact) {
      if (groupEdit === g.id) return null;
      var blocked = !!subCount;
      var size = compact ? { padding: "1px 9px", fontSize: 12 } : null;
      // 非空分组的删除按钮置灰但仍可点：点了给出与命令相同的提示，
      // 避免触屏设备拿不到 title 提示。
      var deleteStyle = blocked
        ? Object.assign({}, S.btn, { opacity: 0.45, cursor: "not-allowed" })
        : S.dangerBtn;
      return [
        el("button", {
          key: "rename",
          style: size ? Object.assign({}, S.btn, size) : S.btn,
          onClick: function () { beginRenameGroup(g); },
        }, "重命名"),
        el("button", {
          key: "delete",
          style: size ? Object.assign({}, deleteStyle, size) : deleteStyle,
          "aria-disabled": blocked ? "true" : "false",
          title: blocked
            ? "分组内还有 " + subCount + " 个订阅，先把订阅移到别的分组再删除"
            : "删除空分组",
          onClick: function () {
            if (blocked) {
              configMessage(
                "分组「" + g.name + "」还有 " + subCount + " 个订阅，" +
                "先把订阅移到别的分组再删除。"
              );
              return;
            }
            deleteGroup(g);
          },
        }, "删除分组"),
      ];
    }

    /* ---- 设置页（全局参数） ---- */
    function TranslateSettingsCard(props) {
      var s = props.settings || {};
      var st = useState(function () {
        return {
          target_language: s.target_language || "zh-CN",
          auto_translate: !!s.auto_translate,
          model: s.model || "",
        };
      });
      var t = st[0], setT = st[1];
      var savedSt = useState(false);
      var saved = savedSt[0], setSaved = savedSt[1];
      var busySt = useState(false);
      var busy = busySt[0], setBusy = busySt[1];
      var opts = LANGUAGES.slice();
      var hasLang = opts.some(function (l) { return l[0] === t.target_language; });
      if (!hasLang && t.target_language) opts.unshift([t.target_language, t.target_language]);

      function save() {
        setBusy(true);
        setSaved(false);
        requestJSON("PUT", API + "/board/settings/translate", {
          target_language: t.target_language || "zh-CN",
          auto_translate: !!t.auto_translate,
          model: String(t.model || "").trim(),
        })
          .then(function () {
            setSaved(true);
            loadSettings();
          })
          .catch(function (e) { configMessage("保存翻译设置失败：" + e.message); })
          .then(function () { setBusy(false); });
      }

      return el("div", { style: S.groupCard },
        el("div", { style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 15 } },
          "翻译设置",
          el(InfoTip, {
            text: "全局生效：文章详情页默认翻译成该语言；开启自动翻译后，打开文章即自动翻译。" +
              "翻译模型只覆盖模型名，provider / baseurl / apikey 仍由 Hermes 宿主决定；留空 = 跟随宿主默认。",
          })
        ),
        el("div", { style: { display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" } },
          el("span", { style: S.label }, "目标语言"),
          el("select", {
            style: S.smallSelect, value: t.target_language,
            onChange: function (e) {
              setT(function (prev) { return Object.assign({}, prev, { target_language: e.target.value }); });
            },
          }, opts.map(function (l) {
            return el("option", { key: l[0], value: l[0] }, l[1]);
          })),
          check("打开文章时自动翻译", t.auto_translate, function (e) {
            setT(function (prev) { return Object.assign({}, prev, { auto_translate: e.target.checked }); });
          })
        ),
        el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap" } },
          el("input", {
            style: Object.assign({}, S.input, { flex: 1, minWidth: 220 }),
            value: t.model, placeholder: "留空跟随宿主默认，例如 gpt-4.1-mini",
            onChange: function (e) {
              setT(function (prev) { return Object.assign({}, prev, { model: e.target.value }); });
            },
            onKeyDown: function (e) { if (e.key === "Enter") save(); },
          }),
          el("button", { style: S.btn, disabled: busy, onClick: save }, busy ? "保存中…" : "保存翻译设置"),
          saved ? el("span", { style: { fontSize: 12, opacity: 0.7, alignSelf: "center" } }, "已保存") : null
        )
      );
    }

    function RetentionSettingsCard(props) {
      var s = props.settings || {};
      var st = useState(function () {
        return {
          days: s.article_retention_days == null ? 30 : s.article_retention_days,
          keep: s.min_articles_per_subscription == null ? 0 : s.min_articles_per_subscription,
        };
      });
      var t = st[0], setT = st[1];
      var savedSt = useState(false);
      var saved = savedSt[0], setSaved = savedSt[1];
      var busySt = useState(false);
      var busy = busySt[0], setBusy = busySt[1];

      function save() {
        setBusy(true);
        setSaved(false);
        requestJSON("PUT", API + "/board/settings/retention", {
          article_retention_days: parseInt(t.days, 10) || 30,
          min_articles_per_subscription: parseInt(t.keep, 10) || 0,
        })
          .then(function () {
            setSaved(true);
            loadSettings();
          })
          .catch(function (e) { configMessage("保存清理设置失败：" + e.message); })
          .then(function () { setBusy(false); });
      }

      return el("div", { style: S.groupCard },
        el("div", { style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 15 } },
          "文章清理",
          el(InfoTip, {
            text: "每天 03:00 清理，按「抓取时间」计算，不看文章发布时间——" +
              "新抓到的旧视频/旧文章不会因为发布时间早而被立刻删掉。" +
              "两个条件同时满足才会删除：超过保留天数，且该订阅源内更新的文章数已达到「至少保留篇数」。" +
              "保留篇数内的文章永远不删，可作为 AI 去重的参考。",
          })
        ),
        el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" } },
          el("span", { style: S.label }, "保留天数"),
          el("input", {
            style: Object.assign({}, S.input, { width: 130 }),
            type: "number", min: 1, max: 3650,
            value: t.days,
            onChange: function (e) {
              setT(function (prev) { return Object.assign({}, prev, { days: e.target.value }); });
            },
          }),
          el("span", { style: Object.assign({}, S.note, { marginLeft: 4 }) }, "每个订阅源至少保留"),
          el("input", {
            style: Object.assign({}, S.input, { width: 130 }),
            type: "number", min: 0, max: 10000,
            value: t.keep,
            onChange: function (e) {
              setT(function (prev) { return Object.assign({}, prev, { keep: e.target.value }); });
            },
          }),
          el("span", { style: Object.assign({}, S.note, { marginLeft: 4 }) }, "篇（0 = 不设下限）")
        ),
        el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" } },
          el("button", { style: S.btn, disabled: busy, onClick: save }, busy ? "保存中…" : "保存清理设置"),
          saved ? el("span", { style: { fontSize: 12, opacity: 0.7 } }, "已保存") : null
        )
      );
    }

    /* ---- AI 日志页 ---- */
    function fmtLogTime(value) {
      if (!value) return "";
      return String(value).replace("T", " ").slice(0, 19);
    }

    function logScope(l) {
      if (l.group_name) return "分组 · " + l.group_name;
      if (l.subscription_name) return "订阅 · " + l.subscription_name;
      return "全局";
    }

    function logStats(l) {
      var parts = [];
      parts.push((l.article_count || 0) + " 篇");
      if (l.kind === "filter") parts.push("命中 " + (l.duplicate_count || 0));
      if (l.batch_index) parts.push("第 " + l.batch_index + " 批");
      return parts.join(" · ");
    }

    function logKindLabel(kind) {
      return ({
        summary: "总结",
        filter: "历史过滤",
        reading_score: "标题评分",
        reading_focus: "焦点概况",
      })[kind] || kind || "AI 请求";
    }

    function logKindStyle(kind) {
      return kind === "summary" || kind === "reading_focus" ? S.srcBadge : S.badgeTrans;
    }

    function LogBlock(props) {
      var st = useState(!!props.initialOpen);
      var open = st[0], setOpen = st[1];
      return el("div", { style: { display: "flex", flexDirection: "column", gap: 4 } },
        el("div", {
          style: {
            display: "flex", alignItems: "center", gap: 8,
            fontSize: 12, fontWeight: 600, opacity: 0.8,
          },
        },
          el("span", null, props.label),
          el("button", {
            style: { marginLeft: "auto", padding: "1px 8px", fontSize: 11 },
            onClick: function () { setOpen(!open); },
          }, open ? "收起" : "展开")
        ),
        el("pre", {
          style: {
            margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word",
            fontFamily: "monospace", fontSize: 12, lineHeight: 1.55,
            maxHeight: open ? 300 : 110, overflow: open ? "auto" : "hidden",
            border: "1px solid rgba(127,127,127,.3)", borderRadius: 8,
            padding: "8px 9px", background: "rgba(127,127,127,.08)",
          },
        }, props.text || "(空)")
      );
    }

    function renderLogsTab() {
      var kindChips = el("div", { style: { display: "flex", gap: 6, flexWrap: "wrap" } },
        [["all", "全部"], ["summary", "总结"], ["filter", "历史过滤"],
          ["reading_score", "标题评分"], ["reading_focus", "焦点概况"]].map(function (k) {
          return el("button", {
            key: k[0],
            style: Object.assign({}, S.chip, aiLogKind === k[0] ? S.chipOn : null),
            onClick: function () { setAiLogKind(k[0]); },
          }, k[1]);
        })
      );

      var header = el("div", { style: S.header },
        el("span", { style: S.title }, "AI 日志"),
        el("span", { style: S.note }, "共 " + aiLogTotal + " 条"),
        el(InfoTip, {
          text: "记录 AI 总结、标题评分、焦点概况与历史过滤请求（含失败），每次真实请求一行，只记请求内容，不记 API Key 与请求头。" +
            "标题评分使用 airss_reading，总结与焦点使用 airss_summary；本地评分过滤不产生模型请求。" +
            "日志保存在本地面板库，默认保留最近 7 天 / 500 条，可在「设置」页调整或关闭。",
        }),
        el("button", { style: S.btn, onClick: function () { loadAiLogs(false); } }, "刷新"),
        el("button", { style: S.dangerBtn, onClick: clearAiLogs }, "清空日志")
      );

      var filters = el("div", { style: S.toolbar },
        kindChips,
        el("input", {
          style: Object.assign({}, S.input, { flex: 1, minWidth: 180 }),
          value: aiLogInput,
          placeholder: "搜索模型 / 提示词 / 输出内容，回车确认",
          onChange: function (e) { setAiLogInput(e.target.value); },
          onKeyDown: function (e) {
            if (e.key === "Enter") setAiLogQuery(aiLogInput.trim());
          },
        }),
        el("button", {
          style: S.btn,
          onClick: function () { setAiLogQuery(aiLogInput.trim()); },
        }, "搜索"),
        (aiLogQuery || aiLogInput) ? el("button", {
          style: S.btn,
          onClick: function () { setAiLogInput(""); setAiLogQuery(""); },
        }, "清除搜索") : null
      );

      var listRows = aiLogs.map(function (l) {
        var selected = l.id === aiLogSel;
        return el("div", {
          key: l.id,
          style: {
            display: "flex", flexDirection: "column", gap: 3,
            padding: "8px 10px", cursor: "pointer",
            borderBottom: "1px solid rgba(127,127,127,.18)",
            background: selected ? "rgba(127,127,127,.16)" : "transparent",
            boxShadow: selected ? "inset 2px 0 0 rgba(80,140,220,.9)" : "none",
          },
          onClick: function () { selectAiLog(l); },
        },
          el("div", { style: { display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" } },
            el("span", { style: { fontFamily: "monospace", fontSize: 11, opacity: 0.7 } },
              fmtLogTime(l.created_at)),
            el("span", { style: logKindStyle(l.kind) }, logKindLabel(l.kind)),
            l.status !== "ok" ? el("span", { style: S.aiBadge }, "失败") : null
          ),
          el("div", {
            style: {
              fontSize: 12, overflow: "hidden", textOverflow: "ellipsis",
              whiteSpace: "nowrap", opacity: 0.9,
            },
            title: l.model || "",
          }, l.model || "(未记录模型)"),
          el("div", { style: { fontSize: 11, opacity: 0.65 } },
            logScope(l) + " · " + logStats(l))
        );
      });

      var listPane = el("div", {
        style: {
          maxHeight: 480, overflow: "auto",
          border: "1px solid rgba(127,127,127,.3)", borderRadius: 10,
        },
      },
        aiLogLoading && !aiLogs.length ? el("div", { style: S.empty }, "加载中…") : null,
        aiLogErr ? el("div", { style: Object.assign({}, S.errorNote, { margin: 10 }) }, aiLogErr) : null,
        !aiLogLoading && !aiLogErr && !aiLogs.length
          ? el("div", { style: S.empty }, "还没有 AI 请求记录。开启过滤、总结或智能阅读后会出现相应记录。")
          : null,
        listRows,
        aiLogs.length < aiLogTotal ? el("div", { style: { padding: 10, textAlign: "center" } },
          el("button", {
            style: S.btn, disabled: aiLogLoading,
            onClick: function () { loadAiLogs(true); },
          }, aiLogLoading ? "加载中…" : "加载更多")
        ) : null
      );

      var detailPane;
      if (!aiLogSel) {
        detailPane = el("div", { style: S.empty }, "左侧选择一条记录查看详情。");
      } else if (!aiLogDetail) {
        detailPane = el("div", { style: S.empty }, "加载中…");
      } else {
        var d = aiLogDetail;
        var statusNode = d.status === "ok"
          ? el("span", { style: S.badgeTrans }, "成功")
          : el("span", { style: S.aiBadge }, "失败");
        detailPane = el("div", {
          style: {
            display: "flex", flexDirection: "column", gap: 10, padding: "10px 12px",
            border: "1px solid rgba(127,127,127,.3)", borderRadius: 10,
            maxHeight: 480, overflow: "auto",
          },
        },
          el("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } },
            el("span", { style: logKindStyle(d.kind) }, logKindLabel(d.kind)),
            el("span", { style: { fontFamily: "monospace", fontSize: 13 } }, d.model || "(未记录模型)"),
            statusNode,
            d.kind === "filter" ? el(InfoTip, {
              text: "仅保留历史独立 AI 过滤记录；该服务已移除，不会再产生新的 filter 请求。",
            }) : d.kind === "reading_score" ? el(InfoTip, {
              text: "智能阅读标题评分日志只记录实际发出的批处理模型请求；没有可用模型或仍在攒批时不会生成请求日志。",
            }) : d.kind === "reading_focus" ? el(InfoTip, {
              text: "焦点概况日志记录实际生成或更新事件概况的模型调用；同一事件的缓存命中不会重复记日志。",
            }) : null,
            el("button", {
              style: Object.assign({}, S.btn, { marginLeft: "auto" }),
              onClick: function () {
                var payload = {
                  id: d.id, created_at: d.created_at, kind: d.kind,
                  provider: d.provider, model: d.model, status: d.status,
                  error: d.error, duration_ms: d.duration_ms,
                  group: d.group_name || null, subscription: d.subscription_name || null,
                  batch_index: d.batch_index, article_count: d.article_count,
                  duplicate_count: d.duplicate_count,
                  system_prompt: d.system_prompt, input: d.prompt, output: d.output,
                };
                copyText(JSON.stringify(payload, null, 2))
                  .then(function () { okMessage("已复制日志 JSON"); })
                  .catch(function () { configMessage("浏览器不允许自动复制"); });
              },
            }, "复制为 JSON")
          ),
          el("div", { style: { fontSize: 12, opacity: 0.7, display: "flex", gap: 10, flexWrap: "wrap" } },
            el("span", null, fmtLogTime(d.created_at)),
            d.provider ? el("span", null, "provider: " + d.provider) : null,
            el("span", null, "耗时 " + (((d.duration_ms || 0) / 1000).toFixed(1)) + "s"),
            el("span", null, logScope(d)),
            el("span", null, logStats(d)),
            d.truncated ? el("span", { style: S.aiBadge }, "内容已截断") : null
          ),
          d.error ? el("div", { style: S.errorNote }, d.error) : null,
          el(LogBlock, {
            key: "sys-" + d.id + "-" + (d.truncated ? "t" : "n"),
            label: "系统提示词", text: d.system_prompt, initialOpen: false,
          }),
          el(LogBlock, {
            key: "in-" + d.id,
            label: "输入", text: d.prompt, initialOpen: false,
          }),
          el(LogBlock, {
            key: "out-" + d.id,
            label: "输出", text: d.output,
            initialOpen: d.kind === "summary",
          })
        );
      }

      return el("div", null,
        header,
        filters,
        el("div", {
          style: {
            display: "grid",
            gridTemplateColumns: isMobile ? "1fr" : "minmax(220px, 320px) 1fr",
            gap: 10, alignItems: "start",
          },
        }, listPane, detailPane)
      );
    }

    function AILogSettingsCard(props) {
      var s = props.settings || {};
      var st = useState(function () {
        return {
          enabled: s.enabled !== false,
          retention_days: s.retention_days == null ? 7 : s.retention_days,
          max_entries: s.max_entries == null ? 500 : s.max_entries,
        };
      });
      var t = st[0], setT = st[1];
      var savedSt = useState(false);
      var saved = savedSt[0], setSaved = savedSt[1];
      var busySt = useState(false);
      var busy = busySt[0], setBusy = busySt[1];

      function save() {
        setBusy(true);
        setSaved(false);
        requestJSON("PUT", API + "/board/settings/ai-log", {
          enabled: !!t.enabled,
          retention_days: parseInt(t.retention_days, 10) || 7,
          max_entries: parseInt(t.max_entries, 10) || 0,
        })
          .then(function () { setSaved(true); loadSettings(); })
          .catch(function (e) { configMessage("保存日志设置失败：" + e.message); })
          .then(function () { setBusy(false); });
      }

      return el("div", { style: S.groupCard },
        el("div", { style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 15 } },
          "AI 请求日志",
          el(InfoTip, {
            text: "记录 AI 总结与主题过滤的请求时间、模型、系统提示词、输入与输出（含失败），供「AI 日志」页查看。" +
              "只记请求内容，不记录 API Key 与请求头；超长字段会截断保存。",
          })
        ),
        el("div", { style: { display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" } },
          check("启用日志", t.enabled, function (e) {
            setT(function (prev) { return Object.assign({}, prev, { enabled: e.target.checked }); });
          }),
          el("span", { style: S.label }, "保留天数"),
          el("input", {
            style: Object.assign({}, S.input, { width: 110 }),
            type: "number", min: 1, max: 3650, value: t.retention_days,
            onChange: function (e) {
              setT(function (prev) { return Object.assign({}, prev, { retention_days: e.target.value }); });
            },
          }),
          el("span", { style: S.label }, "最多条数"),
          el("input", {
            style: Object.assign({}, S.input, { width: 120 }),
            type: "number", min: 0, max: 20000, value: t.max_entries,
            onChange: function (e) {
              setT(function (prev) { return Object.assign({}, prev, { max_entries: e.target.value }); });
            },
          })
        ),
        el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" } },
          el("button", { style: S.btn, disabled: busy, onClick: save }, busy ? "保存中…" : "保存日志设置"),
          saved ? el("span", { style: { fontSize: 12, opacity: 0.7 } }, "已保存") : null
        )
      );
    }

    function renderSettingsTab() {
      if (available === false) {
        return el("div", { style: S.empty },
          (settings && settings.error) || "airss 数据库还没生成（rss.db 不存在）。");
      }
      if (!settings) return el("div", { style: S.empty }, "加载中…");
      if (!settings.available) {
        return el("div", { style: S.empty },
          el("div", null, settings.error || "全局设置暂时读不到，稍后刷新重试。"),
          el("div", { style: { marginTop: 10 } },
            el("button", { style: S.btn, onClick: loadSettings }, "重新加载")
          ));
      }
      return el("div", null,
        el("div", { style: S.header },
          el("span", { style: S.title }, "面板设置"),
          el("button", { style: S.btn, onClick: loadSettings }, "刷新")
        ),
        el(ReadingSettingsCard, {
          key: "rd", reading: settings.reading, scrollRead: scrollRead,
          onScrollRead: saveScrollRead,
          onSaved: function () { loadMeta(); loadSettings(); },
          onError: configMessage,
        }),
        el(TitleScoringSettingsCard, {
          key: "ts-" + JSON.stringify(settings.reading || {}),
          reading: settings.reading,
          onSaved: function () { loadSettings(); },
        }),
        el(FocusSettingsCard, {
          key: "fc-" + JSON.stringify(settings.reading || {}),
          reading: settings.reading,
          onSaved: function () { loadSettings(); },
        }),
        el("div", { style: S.groupCard },
          el("div", { style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 15 } },
            "每日总结 · 全局提示词",
            el(InfoTip, {
              text: "对没有分组自定义提示词的分组生效（可在订阅源的分组设置中覆盖）。留空保存 = 清除，回落到内置默认。",
            })
          ),
          el(PromptEditor, {
            key: "gp-" + (settings.summary_prompt ? "set" : "empty"),
            draftKey: "global-prompt",
            kind: "summary", fallback: settings.default_summary_prompt,
            initial: settings.summary_prompt || "",
            placeholder: "留空则使用内置默认提示词（资深资讯编辑日报格式）",
            saveLabel: "保存全局提示词",
            onSave: function (text) {
              return postJSON(API + "/board/summary/global-prompt", { prompt: text })
                .then(function () { loadSettings(); loadSummary(); });
            },
            onClear: function () {
              return postJSON(API + "/board/summary/global-prompt", { prompt: "" })
                .then(function () { loadSettings(); loadSummary(); });
            },
          }),
          settings.default_summary_prompt ? el("details", { key: "def", style: { marginTop: 4 } },
            el("summary", { style: { fontSize: 12, cursor: "pointer", opacity: 0.75 } }, "查看内置默认提示词"),
            el("pre", {
              style: {
                whiteSpace: "pre-wrap", fontSize: 12, lineHeight: 1.6, opacity: 0.8,
                border: "1px solid rgba(127,127,127,.3)", borderRadius: 8, padding: 10, marginTop: 6,
              },
            }, settings.default_summary_prompt)
          ) : null
        ),
        el(TranslateSettingsCard, {
          key: "tr-" + JSON.stringify(settings.translate || {}),
          settings: settings.translate,
        }),
        el(RetentionSettingsCard, {
          key: "rt-" + JSON.stringify(settings.retention || {}),
          settings: settings.retention,
        }),
        el(AILogSettingsCard, {
          key: "lg-" + JSON.stringify(settings.ai_log || {}),
          settings: settings.ai_log,
        })
      );
    }

    function StrategyGroupCard(props) {
      var g = props.group;
      var groupId = g.id;
      var globalParams = (summary && summary.reading && summary.reading.params) || {};
      var globalGroups = (summary && summary.reading && summary.reading.groups) || [];
      var self = globalGroups.filter(function (item) { return item.id === groupId; })[0] || g;
      var sourceLabel = { group: "分组自定义", global: "继承全局", default: "内置默认" };
      var summarySourceLabel = { group: "分组自定义", global: "继承全局", default: "内置默认" };

      var schedSt = useState(function () {
        var d = refBox.current["draft:sched-" + groupId];
        return d !== undefined ? d : (g.schedules || []).join(", ");
      });
      var schedText = schedSt[0], setSchedText = schedSt[1];
      var schedSavedSt = useState(false);
      var schedSaved = schedSavedSt[0], setSchedSaved = schedSavedSt[1];
      var prefSt = useState(function () {
        var d = refBox.current["draft:pref-" + groupId];
        return d !== undefined ? d : (g.preference || "");
      });
      var preference = prefSt[0], setPreference = prefSt[1];
      var prefSavedSt = useState(false);
      var prefSaved = prefSavedSt[0], setPrefSaved = prefSavedSt[1];
      var paramSt = useState(function () {
        var saved = {};
        ["batch_size", "max_wait_hours", "min_batch", "filter_min_score"].forEach(function (key) {
          var draft = refBox.current["draft:param-" + groupId + ":" + key];
          if (draft !== undefined) saved[key] = draft;
          else if (self.overrides && self.overrides[key] != null) saved[key] = self.overrides[key];
        });
        return saved;
      });
      var paramDraft = paramSt[0], setParamDraft = paramSt[1];
      var paramSavedSt = useState(false);
      var paramSaved = paramSavedSt[0], setParamSaved = paramSavedSt[1];
      var busySt = useState(false);
      var busy = busySt[0], setBusy = busySt[1];

      function updateParam(key, value) {
        setParamSaved(false);
        refBox.current["draft:param-" + groupId + ":" + key] = value;
        setParamDraft(function (prev) { return Object.assign({}, prev, { [key]: value }); });
      }

      function saveReading(payload, message) {
        setBusy(true);
        return requestJSON("PATCH", API + "/board/groups/" + groupId + "/reading", payload)
          .then(function (response) {
            if (response && response.ok === false) throw new Error("保存未完成");
            okMessage(message);
            loadSummary();
            return response;
          })
          .catch(function (e) {
            configMessage("保存分组策略失败：" + (e && e.message ? e.message : e));
            throw e;
          })
          .then(
            function (response) { setBusy(false); return response; },
            function (e) { setBusy(false); throw e; }
          );
      }

      function saveParams() {
        var fields = ["batch_size", "max_wait_hours", "min_batch", "filter_min_score"];
        var payload = {};
        try {
          fields.forEach(function (key) {
            var raw = paramDraft[key];
            if (raw === undefined || raw === null || String(raw).trim() === "") {
              payload[key] = null;
              return;
            }
            var number = Number(raw);
            if (!isFinite(number) || Math.floor(number) !== number) {
              throw new Error("参数必须是整数");
            }
            payload[key] = number;
          });
        } catch (e) {
          configMessage(e.message || "请检查分组参数");
          return;
        }
        saveReading(payload, "「" + g.name + "」的评分参数已保存")
          .then(function () {
            fields.forEach(function (key) { delete refBox.current["draft:param-" + groupId + ":" + key]; });
            setParamSaved(true);
          })
          .catch(function () {});
      }

      function restoreParams() {
        var payload = { reset: ["batch_size", "max_wait_hours", "min_batch", "filter_min_score"] };
        var fields = payload.reset;
        var drafts = {};
        fields.forEach(function (key) { drafts[key] = refBox.current["draft:param-" + groupId + ":" + key]; });
        saveReading(payload, "「" + g.name + "」已恢复继承全局参数")
          .then(function () {
            var cleared = [];
            fields.forEach(function (key) {
              var draftKey = "draft:param-" + groupId + ":" + key;
              if (refBox.current[draftKey] === drafts[key]) {
                delete refBox.current[draftKey];
                cleared.push(key);
              }
            });
            setParamDraft(function (current) {
              var remaining = Object.assign({}, current);
              cleared.forEach(function (key) { delete remaining[key]; });
              return remaining;
            });
            setParamSaved(true);
          })
          .catch(function () {});
      }

      function savePreference() {
        setBusy(true);
        return requestJSON("PATCH", API + "/board/groups/" + groupId + "/reading", {
          preference: String(preference || ""),
        })
          .then(function () {
            delete refBox.current["draft:pref-" + groupId];
            setPrefSaved(true);
            okMessage("已保存「" + g.name + "」的个人兴趣偏好");
            loadSummary();
          })
          .catch(function (e) { configMessage("保存兴趣偏好失败：" + (e && e.message ? e.message : e)); })
          .then(function () { setBusy(false); });
      }

      function clearPreference() {
        var draftKey = "draft:pref-" + groupId;
        var draft = refBox.current[draftKey];
        setBusy(true);
        return requestJSON("PATCH", API + "/board/groups/" + groupId + "/reading", { reset: ["preference"] })
          .then(function (response) {
            if (response && response.ok === false) throw new Error("清空未完成");
            if (refBox.current[draftKey] === draft) {
              delete refBox.current[draftKey];
              setPreference("");
              setPrefSaved(true);
            }
            okMessage("已清空「" + g.name + "」的个人兴趣偏好");
            loadSummary();
          })
          .catch(function (e) { configMessage("清空兴趣偏好失败：" + (e && e.message ? e.message : e)); })
          .then(function () { setBusy(false); });
      }

      function saveSummaryPrompt(text) {
        return postJSON(API + "/board/summary/group-prompt", { group_id: groupId, prompt: text })
          .then(function () { okMessage("已保存「" + g.name + "」的总结提示词"); loadSummary(); });
      }

      function resetSummaryPrompt() {
        return postJSON(API + "/board/summary/group-prompt", { group_id: groupId, prompt: "" })
          .then(function () { okMessage("「" + g.name + "」已恢复继承总结提示词"); loadSummary(); });
      }

      function saveSchedules() {
        var list = String(schedText || "").split(",").map(function (x) { return x.trim(); })
          .filter(function (x) { return x; });
        return postJSON(API + "/board/summary/group-schedules", { group_id: groupId, schedules: list })
          .then(function () {
            delete refBox.current["draft:sched-" + groupId];
            setSchedSaved(true);
            okMessage("已保存「" + g.name + "」的总结排期");
            loadSummary();
          })
          .catch(function (e) { configMessage("保存总结排期失败：" + (e && e.message ? e.message : e)); });
      }

      function numericField(key, label, minimum, maximum) {
        var value = paramDraft[key];
        var effective = (self.effective || globalParams || {})[key];
        return el("label", { key: key, className: "airss-focus-field" },
          el("span", null, label),
          el("input", {
            className: "airss-focus-input", type: "number", step: 1,
            min: minimum, max: maximum,
            value: value == null ? "" : String(value),
            placeholder: "继承全局（" + (effective == null ? "-" : effective) + "）",
            onChange: function (e) { updateParam(key, e.target.value); },
          })
        );
      }

      return el("div", { style: { width: "100%" } },
        el("div", { style: { borderTop: "1px solid rgba(127,127,127,.22)", margin: "10px 0" } }),
        el("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } },
          el("span", { style: { fontWeight: 700, fontSize: 14 } }, "标题评分")
        ),
        el("div", null,
          el("div", { style: Object.assign({}, S.note, { marginBottom: 4, display: "flex", alignItems: "center", gap: 6 }) },
            "评分提示词",
            el("span", { style: S.srcBadge }, "提示词来源：" + (sourceLabel[g.score_prompt_source] || "内置默认")),
            el(InfoTip, {
              text: "这里只定义什么样的文章有价值；个人兴趣偏好是独立输入。" +
                "留空或点「恢复全局」会继承「设置 · 标题评分」的全局提示词；全局也留空时使用内置默认。",
            })
          ),
          el(PromptEditor, {
            key: "score-" + groupId + "-" + (g.score_prompt ? "set" : "empty"),
            draftKey: "score-prompt-" + groupId,
            kind: "score", groupId: groupId, fallback: summary.reading.title.effective_prompt,
            initial: g.score_prompt || "",
            placeholder: g.effective_score_prompt || "留空继承全局评分提示词",
            saveLabel: "保存评分提示词",
            onSave: function (text) {
              return saveReading({ score_prompt: text }, "「" + g.name + "」的评分提示词已保存");
            },
            onClear: function () {
              return saveReading({ reset: ["score_prompt"] }, "「" + g.name + "」已恢复继承全局评分提示词");
            },
          }),
          el("details", { style: { marginTop: 4 } },
            el("summary", { style: { fontSize: 12, cursor: "pointer", opacity: 0.75 } }, "查看当前生效提示词"),
            el("pre", {
              style: {
                whiteSpace: "pre-wrap", fontSize: 12, lineHeight: 1.6, opacity: 0.8,
                border: "1px solid rgba(127,127,127,.3)", borderRadius: 8, padding: 10, marginTop: 6,
              },
            }, g.effective_score_prompt || "")
          )
        ),
        el("div", null,
          el("div", { style: Object.assign({}, S.note, { marginBottom: 4, display: "flex", alignItems: "center", gap: 6 }) },
            "个人兴趣偏好",
            el(InfoTip, { text: "定义你本人更关注哪些主题和内容；与评分标准相互独立，只影响后续评分批次。" })
          ),
          el("textarea", {
            style: Object.assign({}, S.textarea, { minHeight: 70 }),
            value: preference,
            placeholder: "例如：关注本地部署、自动化工具、AI Agent 和个人知识管理",
            onChange: function (e) {
              setPreference(e.target.value);
              refBox.current["draft:pref-" + groupId] = e.target.value;
              setPrefSaved(false);
            },
          }),
          el("div", { style: { display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" } },
            el("button", { type: "button", style: S.btn, disabled: busy, onClick: savePreference },
              busy ? "保存中…" : "保存兴趣偏好"),
            el(PromptRewrite, { kind: "preference", groupId: groupId, value: preference, disabled: busy,
              onChange: function (value) {
                setPreference(value);
                refBox.current["draft:pref-" + groupId] = value;
                setPrefSaved(false);
              } }),
            el("button", { type: "button", style: S.btn, disabled: busy, onClick: clearPreference }, "清空"),
            prefSaved ? el("span", { style: { fontSize: 12, opacity: 0.7, alignSelf: "center" } }, "已保存") : null
          )
        ),
        el("div", null,
          el("div", { style: S.note }, "每项参数可独立覆盖；留空即继承全局。过滤最低分 0 是有效值，不会被当作继承。"),
          el("div", { className: "airss-focus-settings-grid" },
            numericField("batch_size", "每批文章数量", 1, 500),
            numericField("max_wait_hours", "最长等待（小时）", 1, 168),
            numericField("min_batch", "超时最低文章数量", 1, 500),
            numericField("filter_min_score", "评分过滤最低分", 0, 100)
          ),
          el("div", { style: { display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" } },
            el("button", { type: "button", style: S.btn, disabled: busy, onClick: saveParams },
              busy ? "保存中…" : "保存评分参数"),
            el("button", { type: "button", style: S.btn, disabled: busy, onClick: restoreParams }, "恢复全局"),
            paramSaved ? el("span", { style: { fontSize: 12, opacity: 0.7, alignSelf: "center" } }, "已保存") : null
          )
        ),
        el("div", { style: { borderTop: "1px solid rgba(127,127,127,.22)", margin: "10px 0" } }),
        el("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } },
          el("span", { style: { fontWeight: 700, fontSize: 14 } }, "每日总结"),
          el("span", { style: S.note }, "已启用总结 " + (g.summary_enabled_count || 0) + " / " + (g.subscription_count || 0) + " 个订阅")
        ),
        el("div", null,
          el("div", { style: Object.assign({}, S.note, { marginBottom: 4, display: "flex", alignItems: "center", gap: 6 }) },
            "总结排期",
            el(InfoTip, { text: "逗号分隔，HH:MM 或 5 段 cron；留空 = 不定时总结，文章逐条推送。" })
          ),
          el("div", { style: { display: "flex", gap: 8, flexWrap: "wrap" } },
            el("input", {
              style: Object.assign({}, S.input, { flex: 1, minWidth: 220 }),
              value: schedText, placeholder: "如 08:00, 20:30",
              onChange: function (e) {
                setSchedText(e.target.value);
                refBox.current["draft:sched-" + groupId] = e.target.value;
                setSchedSaved(false);
              },
            }),
            el("button", { style: S.btn, onClick: saveSchedules }, "保存排期"),
            schedSaved ? el("span", { style: { fontSize: 12, opacity: 0.7, alignSelf: "center" } }, "已保存") : null
          )
        ),
        el("div", null,
          el("div", { style: Object.assign({}, S.note, { marginBottom: 4, display: "flex", alignItems: "center", gap: 6 }) },
            "总结提示词",
            el("span", { style: S.srcBadge }, "提示词来源：" + (summarySourceLabel[g.summary_prompt_source] || "内置默认"))
          ),
          el(PromptEditor, {
            key: "summary-" + groupId + "-" + (g.persona_prompt ? "set" : "empty"),
            draftKey: "group-prompt-" + groupId,
            kind: "summary", groupId: groupId, fallback: summary.global_summary_prompt || props.defaultSummaryPrompt,
            initial: g.persona_prompt || "",
            placeholder: "留空则使用面板全局提示词 / 内置默认",
            saveLabel: "保存总结提示词",
            onSave: saveSummaryPrompt,
            onClear: resetSummaryPrompt,
          }),
          props.defaultSummaryPrompt ? el("details", { style: { marginTop: 4 } },
            el("summary", { style: { fontSize: 12, cursor: "pointer", opacity: 0.75 } }, "查看内置默认总结提示词"),
            el("pre", {
              style: {
                whiteSpace: "pre-wrap", fontSize: 12, lineHeight: 1.6, opacity: 0.8,
                border: "1px solid rgba(127,127,127,.3)", borderRadius: 8, padding: 10, marginTop: 6,
              },
            }, props.defaultSummaryPrompt)
          ) : null
        )
      );
    }

    /* ---- 页面主体 ---- */
    var tabsBar = el("div", {
      style: isMobile
        ? Object.assign({}, S.tabs, {
            gap: 6, padding: "6px 0", flexWrap: "nowrap", overflowX: "auto",
            WebkitOverflowScrolling: "touch",
          })
        : S.tabs,
    },
      [["focus", "今日焦点"], ["board", "展板"], ["images", "图片"], ["subs", "订阅源"], ["logs", "AI 日志"], ["settings", "设置"]].map(function (td) {
        return el("button", {
          key: td[0],
          style: Object.assign({}, S.tab,
            isMobile ? { padding: "4px 12px", fontSize: 13, flexShrink: 0 } : { flexShrink: 0 },
            tab === td[0] ? S.tabOn : null),
          title: td[0] === "board" || td[0] === "images" ? "回到顶部并按当前筛选刷新" : "",
          onClick: function () { onBoardTabClick(td[0]); },
        }, td[1]);
      }),
      (tab === "board" || tab === "images") && !isMobile &&
      counts.unread > 0
        ? el("span", {
            style: Object.assign({}, S.unreadBadge, {
              alignSelf: "center", flexShrink: 0, marginLeft: 4,
            }),
          }, "未读 " + counts.unread)
        : null
    );

    var body = tab === "focus" ? el(FocusPage, {
        onBoard: function () { onBoardTabClick("board"); },
        onSettings: function () { setTab("settings"); },
        onArticle: openItem,
        meta: boardMeta, reading: reading, groups: readingGroups, counts: counts,
        isMobile: isMobile, onRefresh: loadMeta,
      })
      : readingTab ? renderBoardTab()
      : tab === "subs" ? renderSubsTab()
      : tab === "logs" ? renderLogsTab()
      : renderSettingsTab();

    return el("div", {
      id: "airss-page",
      style: isMobile ? Object.assign({}, S.page, { padding: "12px 10px" }) : S.page,
    },
      el("style", null, "#airss-page :not(button) { user-select: text; -webkit-user-select: text; }"),
      tabsBar,
      body,
      renderOverlay(),
      ToastComp ? el(ToastComp, { key: "toast", toast: toastApi.toast }) : null
    );
  }

export default {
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
