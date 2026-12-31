// nikke-tracker/dashboard/src/desktop-bootstrap.js
import * as ReactNS from "react";

// nikke-tracker/dashboard/src/sdk.js
var winSDK = typeof window !== "undefined" ? window.__HERMES_PLUGIN_SDK__ : null;
var React = winSDK ? winSDK.React : null;
var hooks = winSDK && winSDK.hooks || {};
var useState = hooks.useState || null;
var useEffect = hooks.useEffect || null;
var useMemo = hooks.useMemo || null;
var useRef = hooks.useRef || null;
var useCallback = hooks.useCallback || null;
var fetchJSON = winSDK && winSDK.fetchJSON ? winSDK.fetchJSON : () => Promise.reject(new Error("Hermes Plugin SDK transport not ready"));
var authedFetch = winSDK && winSDK.authedFetch ? winSDK.authedFetch : () => Promise.reject(new Error("Hermes Plugin SDK transport not ready"));
function __setDesktopReact(reactModule) {
  const ns = reactModule || {};
  const def = ns.default && typeof ns.default === "object" ? ns.default : null;
  const globalReact = typeof globalThis !== "undefined" ? globalThis.__HERMES_REACT__ : null;
  const pick = (name) => {
    if (typeof ns[name] === "function") return ns[name];
    if (def && typeof def[name] === "function") return def[name];
    if (globalReact && typeof globalReact[name] === "function") return globalReact[name];
    if (globalReact && globalReact.default && typeof globalReact.default[name] === "function") {
      return globalReact.default[name];
    }
    return null;
  };
  React = def || ns;
  useState = pick("useState") || useState;
  useEffect = pick("useEffect") || useEffect;
  useMemo = pick("useMemo") || useMemo;
  useRef = pick("useRef") || useRef;
  useCallback = pick("useCallback") || useCallback;
}
function __setDesktopTransport(transport) {
  if (transport && transport.fetchJSON) fetchJSON = transport.fetchJSON;
  if (transport && transport.authedFetch) authedFetch = transport.authedFetch;
}

// nikke-tracker/dashboard/src/desktop-bootstrap.js
__setDesktopReact(ReactNS);

// nikke-tracker/dashboard/src/desktop-entry.jsx
import * as ReactNS2 from "react";
import { ROUTES_AREA, SIDEBAR_NAV_AREA } from "@hermes/plugin-sdk";

// nikke-tracker/dashboard/src/api.js
var API = "/api/plugins/nikke-tracker";
async function call(path, init) {
  try {
    return await fetchJSON(API + path, init);
  } catch (err) {
    const error = new Error(err && err.message || "\u8BF7\u6C42\u5931\u8D25");
    error.status = err && err.status;
    error.body = err && err.body;
    throw error;
  }
}
var getBootstrap = () => call("/bootstrap");
var getDetail = (name) => call("/detail?name=" + encodeURIComponent(name));
var getTeams = () => call("/teams");
var renderNote = () => call("/render", { method: "POST" });
var saveGearBatch = (body) => call("/gear/batch", {
  method: "PUT",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body)
});
var saveMeta = (body) => call("/meta", {
  method: "PUT",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body)
});
var saveTarget = (body) => call("/target", {
  method: "PUT",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body)
});
var refreshEvaluation = (body) => call("/evaluation/refresh", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body)
});
var uploadPortrait = (name, dataUrl) => call("/portrait/upload", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name, data_url: dataUrl })
});
var addCharacter = (name) => call("/character", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name })
});
var removeCharacter = (name, rev) => call(
  "/character/" + encodeURIComponent(name) + "?confirm=1" + (rev ? "&rev=" + encodeURIComponent(rev) : ""),
  { method: "DELETE" }
);
var fetchPortrait = (name) => call("/portrait/fetch", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name })
});
var setFavorites = (favorites) => call("/state", {
  method: "PUT",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ favorites })
});
async function getPortraitBytes(key, version) {
  const suffix = version ? "?v=" + encodeURIComponent(version) : "";
  const res = await authedFetch(API + "/portrait/" + encodeURIComponent(key) + suffix);
  if (!res.ok) throw new Error("\u5934\u50CF\u4E0D\u53EF\u7528");
  return res.blob();
}

// nikke-tracker/dashboard/src/util.js
var TIER_ORDER = {
  T0: 0,
  "T0.5": 1,
  T1: 2,
  "T1.5": 3,
  T2: 4,
  T3: 5,
  T4: 6,
  "\u4ED3\u7BA1": 7
};
var TIER_OPTIONS = ["T0", "T0.5", "T1", "T1.5", "T2", "T3", "T4", "\u4ED3\u7BA1"];
function tierClass(tier) {
  const text = String(tier || "");
  if (!text) return "";
  if (text === "\u4ED3\u7BA1") return "bench";
  return text.replace(/\./g, "-").replace(/[^0-9A-Za-z-]/g, "");
}
var ELEMENT_COLORS = {
  \u706B: "#ff6b4a",
  \u6C34: "#4aa8ff",
  \u7535: "#c77dff",
  \u94C1: "#c9c9c9",
  \u98CE: "#5fd08a"
};
function elementColor(element) {
  return ELEMENT_COLORS[element] || "#8a8f98";
}
function tierRank(tier) {
  return tier in TIER_ORDER ? TIER_ORDER[tier] : 9;
}
function percent(score) {
  if (score === null || score === void 0) return null;
  return Math.round(Number(score) * 100);
}
function scoreColor(score) {
  if (score === null || score === void 0) return "#9aa0a6";
  if (score >= 0.85) return "#5fd08a";
  if (score >= 0.68) return "#64d6c0";
  if (score >= 0.5) return "#f2c14e";
  return "#9aa0a6";
}
function sortCharacters(list, mode) {
  const copy = [...list];
  const byName = (a, b) => a.name.localeCompare(b.name, "zh-Hans-CN");
  if (mode === "name") return copy.sort(byName);
  if (mode === "scoreAsc") {
    return copy.sort(
      (a, b) => (a.score === null ? 2 : 0) - (b.score === null ? 2 : 0) || (a.score ?? 0) - (b.score ?? 0) || byName(a, b)
    );
  }
  if (mode === "scoreDesc") {
    return copy.sort(
      (a, b) => (a.score === null ? 2 : 0) - (b.score === null ? 2 : 0) || (b.score ?? 0) - (a.score ?? 0) || byName(a, b)
    );
  }
  return copy.sort(
    (a, b) => tierRank(a.tier) - tierRank(b.tier) || (b.score ?? -1) - (a.score ?? -1) || byName(a, b)
  );
}
function favoriteQueue(list) {
  return list.filter((c) => c.favorite && c.owned).sort(
    (a, b) => tierRank(a.tier) - tierRank(b.tier) || (a.score ?? 1) - (b.score ?? 1) || a.name.localeCompare(b.name, "zh-Hans-CN")
  );
}
function affixQuality(meta, affix, value) {
  const max = meta && meta[affix] && meta[affix].max;
  if (!max || !value) return 0;
  return Math.max(0, Math.min(1, Number(value) / Number(max)));
}
function nearestTier(meta, affix, value) {
  const tiers = meta && meta[affix] && meta[affix].tiers || [];
  if (!value || !tiers.length) return null;
  let best = 1;
  let diff = Infinity;
  tiers.forEach((tv, index) => {
    const d = Math.abs(Number(tv) - Number(value));
    if (d < diff) {
      diff = d;
      best = index + 1;
    }
  });
  return best;
}
function summaryFromPayload(payload) {
  const diag = payload.diag || {};
  const character = payload.character || {};
  return {
    score: diag.score ?? null,
    grade: diag.grade || "",
    effective: diag.effective ?? 0,
    target_total: diag.target_total ?? 0,
    max_total: diag.max_total ?? 0,
    core_summary: diag.core_summary || "",
    priority: diag.priority || "",
    skills: character.skills || null,
    gear_levels: character.gear_levels || null,
    favorite: Boolean(payload.favorite)
  };
}
function cleanAdvice(text) {
  if (!text) return "";
  return String(text).replace(/有效词条\s*(\d+)\/\d+/g, "\u6709\u6548\u8BCD\u6761 $1");
}

// nikke-tracker/dashboard/src/portrait.jsx
var cache = /* @__PURE__ */ new Map();
var inflight = /* @__PURE__ */ new Map();
function Portrait({ name, element, portrait, className }) {
  const key = portrait && portrait.key;
  const version = portrait && portrait.version || 0;
  const cacheKey = key ? key + ":" + version : "";
  const hasCache = Boolean(portrait && portrait.has_cache);
  const [url, setUrl] = useState(() => {
    const hit = cacheKey ? cache.get(cacheKey) : null;
    return hit && hit.url ? hit.url : null;
  });
  useEffect(() => {
    let alive = true;
    if (!hasCache || !key) {
      setUrl(null);
      return void 0;
    }
    const hit = cache.get(cacheKey);
    if (hit && hit.url) {
      setUrl(hit.url);
      return void 0;
    }
    let pending = inflight.get(cacheKey);
    if (!pending) {
      pending = getPortraitBytes(key, version).then((blob) => {
        const objectUrl = URL.createObjectURL(blob);
        cache.set(cacheKey, { url: objectUrl });
        return objectUrl;
      }).finally(() => inflight.delete(cacheKey));
      inflight.set(cacheKey, pending);
    }
    pending.then((objectUrl) => {
      if (alive) setUrl(objectUrl);
    }).catch(() => {
      if (alive) setUrl(null);
    });
    return () => {
      alive = false;
    };
  }, [key, hasCache, version, cacheKey]);
  if (url) {
    return /* @__PURE__ */ React.createElement(
      "img",
      {
        className: className || "nt-portrait-img",
        src: url,
        alt: name,
        loading: "lazy",
        decoding: "async",
        draggable: false
      }
    );
  }
  const color = elementColor(element);
  return /* @__PURE__ */ React.createElement(
    "div",
    {
      className: "nt-portrait-fallback " + (className || ""),
      style: {
        background: "radial-gradient(circle at 50% 28%, " + color + "66 0%, " + color + "22 45%, #0b0f14 100%)"
      }
    },
    /* @__PURE__ */ React.createElement("span", { className: "nt-portrait-initial" }, String(name || "?").slice(0, 1))
  );
}

// nikke-tracker/dashboard/src/wall.jsx
function Ring({ score, grade, size = 48, stroke = 4 }) {
  const pct = percent(score);
  if (pct === null) return null;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const filled = Math.max(0, Math.min(1, Number(score))) * circumference;
  return /* @__PURE__ */ React.createElement("div", { className: "nt-ring", title: "\u88C5\u5907\u6210\u578B\u5EA6 " + pct + "%" + (grade ? " \xB7 " + grade : "") }, /* @__PURE__ */ React.createElement("svg", { width: size, height: size, viewBox: "0 0 " + size + " " + size }, /* @__PURE__ */ React.createElement(
    "circle",
    {
      cx: size / 2,
      cy: size / 2,
      r: radius,
      fill: "none",
      stroke: "rgba(255,255,255,0.16)",
      strokeWidth: stroke
    }
  ), /* @__PURE__ */ React.createElement(
    "circle",
    {
      cx: size / 2,
      cy: size / 2,
      r: radius,
      fill: "none",
      stroke: scoreColor(score),
      strokeWidth: stroke,
      strokeDasharray: filled + " " + circumference,
      strokeLinecap: "round",
      transform: "rotate(-90 " + size / 2 + " " + size / 2 + ")"
    }
  )), /* @__PURE__ */ React.createElement("span", { className: "nt-ring-text" }, pct, "%"));
}
function TierBadge({ tier, trend }) {
  if (!tier) return null;
  const arrow = trend === 1 ? "\u2191" : trend === -1 ? "\u2193" : "";
  return /* @__PURE__ */ React.createElement(
    "span",
    {
      className: "nt-tier nt-tier-" + tierClass(tier),
      title: "\u68AF\u5EA6 " + tier + (trend === 1 ? " \xB7 \u672C\u671F\u4E0A\u5347" : trend === -1 ? " \xB7 \u672C\u671F\u4E0B\u964D" : "")
    },
    tier,
    arrow ? /* @__PURE__ */ React.createElement("em", { className: "nt-tier-trend" }, arrow) : null
  );
}
function CharacterCard({ character, onOpen, onToggleFavorite, opening }) {
  const c = character;
  const score = percent(c.score);
  return /* @__PURE__ */ React.createElement(
    "div",
    {
      className: "nt-card" + (c.owned ? "" : " is-unowned") + (opening ? " is-opening" : ""),
      role: "button",
      tabIndex: 0,
      onClick: () => {
        if (!opening) onOpen(c.name);
      },
      onKeyDown: (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          if (!opening) onOpen(c.name);
        }
      },
      title: c.owned ? cleanAdvice(c.priority) || c.role : "\u5C1A\u672A\u52A0\u5165\u770B\u677F\uFF0C\u70B9\u51FB\u4F1A\u81EA\u52A8\u52A0\u5165\u5E76\u6253\u5F00\u8BE6\u60C5"
    },
    /* @__PURE__ */ React.createElement("div", { className: "nt-card-art" }, /* @__PURE__ */ React.createElement(
      Portrait,
      {
        name: c.name,
        element: c.element,
        portrait: c.portrait,
        className: "nt-card-portrait"
      }
    ), /* @__PURE__ */ React.createElement("div", { className: "nt-card-shade" }), /* @__PURE__ */ React.createElement(TierBadge, { tier: c.tier, trend: c.ratings && c.ratings.trend }), c.owned ? /* @__PURE__ */ React.createElement(
      "button",
      {
        type: "button",
        className: "nt-star" + (c.favorite ? " is-on" : ""),
        "aria-label": c.favorite ? "\u53D6\u6D88\u6536\u85CF" : "\u6536\u85CF",
        title: c.favorite ? "\u53D6\u6D88\u6536\u85CF" : "\u52A0\u5165\u517B\u6210\u961F\u5217",
        onClick: (event) => {
          event.stopPropagation();
          onToggleFavorite(c.name, !c.favorite);
        }
      },
      c.favorite ? "\u2605" : "\u2606"
    ) : null, c.owned ? /* @__PURE__ */ React.createElement(Ring, { score: c.score, grade: c.grade }) : /* @__PURE__ */ React.createElement("span", { className: "nt-unowned-badge" }, "\u70B9\u51FB\u52A0\u5165"), opening ? /* @__PURE__ */ React.createElement("span", { className: "nt-opening" }, "\u52A0\u5165\u4E2D\u2026") : null, /* @__PURE__ */ React.createElement("span", { className: "nt-element-dot", style: { background: elementColor(c.element) } })),
    /* @__PURE__ */ React.createElement("div", { className: "nt-card-body" }, /* @__PURE__ */ React.createElement("div", { className: "nt-card-name", title: c.name }, c.name), /* @__PURE__ */ React.createElement("div", { className: "nt-card-meta" }, c.element, " \xB7 ", c.class, " \xB7 ", c.burst), /* @__PURE__ */ React.createElement("div", { className: "nt-card-foot" }, c.owned ? /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("span", { className: "nt-grade nt-grade-" + (c.grade || "unknown") }, c.grade || "\u2014"), /* @__PURE__ */ React.createElement("span", { className: "nt-affix-count" }, "\u8BCD\u6761 ", c.effective)) : /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, "\u70B9\u51FB\u52A0\u5165\u5E76\u67E5\u770B")))
  );
}
function Queue({ characters, onOpen }) {
  const queue = favoriteQueue(characters).slice(0, 5);
  if (!queue.length) {
    return /* @__PURE__ */ React.createElement("section", { className: "nt-queue nt-queue-empty" }, /* @__PURE__ */ React.createElement("div", { className: "nt-queue-title" }, "\u517B\u6210\u961F\u5217"), /* @__PURE__ */ React.createElement("div", { className: "nt-muted" }, "\u70B9\u5361\u7247\u5DE6\u4E0A\u89D2\u7684\u661F\u6807\uFF0C\u628A\u60F3\u7EC3\u7684\u89D2\u8272\u6392\u8FDB\u961F\u5217\u3002"));
  }
  return /* @__PURE__ */ React.createElement("section", { className: "nt-queue" }, /* @__PURE__ */ React.createElement("div", { className: "nt-queue-head" }, /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("div", { className: "nt-queue-title" }, "\u517B\u6210\u961F\u5217"), /* @__PURE__ */ React.createElement("div", { className: "nt-muted" }, "\u6309\u68AF\u5EA6\u548C\u88C5\u5907\u6210\u578B\u5EA6\u81EA\u52A8\u6392\u5E8F\uFF0C\u5148\u7EC3\u6700\u9700\u8981\u7684\u3002")), /* @__PURE__ */ React.createElement("span", { className: "nt-queue-count" }, queue.length, " \u540D")), /* @__PURE__ */ React.createElement("div", { className: "nt-queue-list" }, queue.map((c, index) => /* @__PURE__ */ React.createElement(
    "button",
    {
      key: c.name,
      type: "button",
      className: "nt-queue-item",
      onClick: () => onOpen(c.name)
    },
    /* @__PURE__ */ React.createElement("span", { className: "nt-queue-rank" }, index + 1),
    /* @__PURE__ */ React.createElement("span", { className: "nt-tier nt-tier-" + tierClass(c.tier) }, c.tier),
    /* @__PURE__ */ React.createElement("span", { className: "nt-queue-name" }, c.name),
    /* @__PURE__ */ React.createElement("span", { className: "nt-queue-score" }, percent(c.score), "%"),
    /* @__PURE__ */ React.createElement("span", { className: "nt-queue-arrow" }, "\u203A")
  ))));
}
function SkeletonCard() {
  return /* @__PURE__ */ React.createElement("div", { className: "nt-card nt-skeleton" }, /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-art" }), /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-line" }), /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-line short" }));
}
function Wall({ data, loading, error, onRetry, onOpen, openingName, onToggleFavorite, onRender, rendering }) {
  const [query, setQuery] = useState("");
  const [tier, setTier] = useState("all");
  const [element, setElement] = useState("all");
  const [clazz, setClazz] = useState("all");
  const [burst, setBurst] = useState("all");
  const [ownedOnly, setOwnedOnly] = useState(true);
  const [favOnly, setFavOnly] = useState(false);
  const [sort, setSort] = useState("tier");
  const characters = data && data.characters || [];
  const counts = useMemo(() => {
    const result = { all: characters.length };
    TIER_OPTIONS.forEach((tier2) => {
      result[tier2] = 0;
    });
    characters.forEach((c) => {
      if (result[c.tier] !== void 0) result[c.tier] += 1;
    });
    return result;
  }, [characters]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const list = characters.filter((c) => {
      if (ownedOnly && !c.owned) return false;
      if (favOnly && !c.favorite) return false;
      if (tier !== "all" && c.tier !== tier) return false;
      if (element !== "all" && c.element !== element) return false;
      if (clazz !== "all" && c.class !== clazz) return false;
      if (burst !== "all" && c.burst !== burst) return false;
      if (needle) {
        const haystack = [c.name, c.en, c.role, c.core_summary].filter(Boolean).join(" ").toLowerCase();
        if (!haystack.includes(needle)) return false;
      }
      return true;
    });
    return sortCharacters(list, sort);
  }, [characters, ownedOnly, favOnly, tier, element, clazz, burst, query, sort]);
  const resetFilters = () => {
    setQuery("");
    setTier("all");
    setElement("all");
    setClazz("all");
    setBurst("all");
    setOwnedOnly(true);
    setFavOnly(false);
    setSort("tier");
  };
  if (loading && !data) {
    return /* @__PURE__ */ React.createElement("div", { className: "nt-content" }, /* @__PURE__ */ React.createElement("div", { className: "nt-stats" }, [1, 2, 3, 4].map((n) => /* @__PURE__ */ React.createElement("div", { key: n, className: "nt-stat nt-skeleton-stat" }))), /* @__PURE__ */ React.createElement("div", { className: "nt-grid" }, Array.from({ length: 12 }).map((_, index) => /* @__PURE__ */ React.createElement(SkeletonCard, { key: index }))));
  }
  if (error && !data) {
    return /* @__PURE__ */ React.createElement("div", { className: "nt-content" }, /* @__PURE__ */ React.createElement("div", { className: "nt-error-card" }, /* @__PURE__ */ React.createElement("div", { className: "nt-error-title" }, "\u770B\u677F\u52A0\u8F7D\u5931\u8D25"), /* @__PURE__ */ React.createElement("pre", { className: "nt-error-detail" }, String(error.message || error)), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn", onClick: onRetry }, "\u91CD\u8BD5")));
  }
  const owned = counts.all ? data.counts.owned : 0;
  const avg = percent(data.average_score);
  return /* @__PURE__ */ React.createElement("div", { className: "nt-content" }, /* @__PURE__ */ React.createElement("div", { className: "nt-stats" }, /* @__PURE__ */ React.createElement("div", { className: "nt-stat" }, /* @__PURE__ */ React.createElement("span", { className: "nt-stat-value" }, owned, /* @__PURE__ */ React.createElement("small", null, "/", data.counts.targets)), /* @__PURE__ */ React.createElement("span", { className: "nt-stat-label" }, "\u5DF2\u62E5\u6709")), /* @__PURE__ */ React.createElement("div", { className: "nt-stat" }, /* @__PURE__ */ React.createElement("span", { className: "nt-stat-value" }, avg === null ? "\u2014" : avg + "%"), /* @__PURE__ */ React.createElement("span", { className: "nt-stat-label" }, "\u5E73\u5747\u88C5\u5907\u6210\u578B\u5EA6")), /* @__PURE__ */ React.createElement("div", { className: "nt-stat" }, /* @__PURE__ */ React.createElement("span", { className: "nt-stat-value" }, data.counts.favorites), /* @__PURE__ */ React.createElement("span", { className: "nt-stat-label" }, "\u6536\u85CF / \u961F\u5217")), /* @__PURE__ */ React.createElement("div", { className: "nt-stat" }, /* @__PURE__ */ React.createElement("span", { className: "nt-stat-value" }, filtered.length), /* @__PURE__ */ React.createElement("span", { className: "nt-stat-label" }, "\u5F53\u524D\u663E\u793A"))), /* @__PURE__ */ React.createElement(Queue, { characters, onOpen }), /* @__PURE__ */ React.createElement("div", { className: "nt-toolbar" }, /* @__PURE__ */ React.createElement("div", { className: "nt-search" }, /* @__PURE__ */ React.createElement("span", { className: "nt-search-icon" }, "\u2315"), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "nt-input",
      value: query,
      onChange: (event) => setQuery(event.target.value),
      placeholder: "\u641C\u7D22\u89D2\u8272 / \u82F1\u6587\u540D / \u5B9A\u4F4D",
      "aria-label": "\u641C\u7D22\u89D2\u8272"
    }
  )), /* @__PURE__ */ React.createElement("div", { className: "nt-chips", role: "group", "aria-label": "\u68AF\u5EA6\u7B5B\u9009" }, [
    ["all", "\u5168\u90E8", counts.all],
    ...TIER_OPTIONS.map((value) => [value, value, counts[value] || 0])
  ].filter(([value, , count]) => value === "all" || count > 0).map(([value, label, count]) => /* @__PURE__ */ React.createElement(
    "button",
    {
      key: value,
      type: "button",
      className: "nt-chip" + (tier === value ? " is-active" : ""),
      onClick: () => setTier(value)
    },
    label,
    " ",
    /* @__PURE__ */ React.createElement("span", { className: "nt-chip-count" }, count)
  ))), /* @__PURE__ */ React.createElement("select", { className: "nt-input nt-select", value: element, onChange: (event) => setElement(event.target.value), "aria-label": "\u5C5E\u6027" }, /* @__PURE__ */ React.createElement("option", { value: "all" }, "\u5168\u90E8\u5C5E\u6027"), ["\u706B", "\u6C34", "\u7535", "\u94C1", "\u98CE"].map((value) => /* @__PURE__ */ React.createElement("option", { key: value, value }, value))), /* @__PURE__ */ React.createElement("select", { className: "nt-input nt-select", value: clazz, onChange: (event) => setClazz(event.target.value), "aria-label": "\u804C\u4E1A" }, /* @__PURE__ */ React.createElement("option", { value: "all" }, "\u5168\u90E8\u804C\u4E1A"), ["\u706B\u529B\u578B", "\u8F85\u52A9\u578B", "\u9632\u5FA1\u578B"].map((value) => /* @__PURE__ */ React.createElement("option", { key: value, value }, value))), /* @__PURE__ */ React.createElement("select", { className: "nt-input nt-select", value: burst, onChange: (event) => setBurst(event.target.value), "aria-label": "\u7206\u88C2" }, /* @__PURE__ */ React.createElement("option", { value: "all" }, "\u5168\u90E8\u7206\u88C2"), ["I", "II", "III"].map((value) => /* @__PURE__ */ React.createElement("option", { key: value, value }, "\u7206\u88C2 ", value))), /* @__PURE__ */ React.createElement("select", { className: "nt-input nt-select", value: sort, onChange: (event) => setSort(event.target.value), "aria-label": "\u6392\u5E8F" }, /* @__PURE__ */ React.createElement("option", { value: "tier" }, "\u68AF\u5EA6\u4F18\u5148"), /* @__PURE__ */ React.createElement("option", { value: "scoreDesc" }, "\u6210\u578B\u5EA6 \u9AD8\u2192\u4F4E"), /* @__PURE__ */ React.createElement("option", { value: "scoreAsc" }, "\u6210\u578B\u5EA6 \u4F4E\u2192\u9AD8"), /* @__PURE__ */ React.createElement("option", { value: "name" }, "\u540D\u79F0")), /* @__PURE__ */ React.createElement("label", { className: "nt-check" }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: !ownedOnly, onChange: (event) => setOwnedOnly(!event.target.checked) }), "\u5168\u90E8\u56FE\u9274"), /* @__PURE__ */ React.createElement("label", { className: "nt-check" }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: favOnly, onChange: (event) => setFavOnly(event.target.checked) }), "\u53EA\u770B\u6536\u85CF"), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn nt-btn-ghost", onClick: onRender, disabled: rendering }, rendering ? "\u6E32\u67D3\u4E2D\u2026" : "\u540C\u6B65 nikke.md")), data.warnings && data.warnings.length > 0 ? /* @__PURE__ */ React.createElement("div", { className: "nt-warn-strip" }, "\u6709 ", data.warnings.length, " \u4E2A\u8FDB\u5EA6\u89D2\u8272\u5728\u76EE\u6807\u5E93\u4E2D\u627E\u4E0D\u5230\uFF0C\u5DF2\u8DF3\u8FC7\uFF1A", data.warnings.map((w) => w.name).join("\u3001")) : null, filtered.length === 0 ? /* @__PURE__ */ React.createElement("div", { className: "nt-empty" }, /* @__PURE__ */ React.createElement("div", { className: "nt-empty-title" }, "\u6CA1\u6709\u5339\u914D\u7684\u89D2\u8272"), /* @__PURE__ */ React.createElement("div", { className: "nt-muted" }, "\u6362\u4E2A\u7B5B\u9009\u6761\u4EF6\uFF0C\u6216\u628A\u300C\u5168\u90E8\u56FE\u9274\u300D\u6253\u5F00\u3002"), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn", onClick: resetFilters }, "\u6E05\u7A7A\u7B5B\u9009")) : /* @__PURE__ */ React.createElement("div", { className: "nt-grid" }, filtered.map((character) => /* @__PURE__ */ React.createElement(
    CharacterCard,
    {
      key: character.name,
      character,
      onOpen,
      opening: openingName === character.name,
      onToggleFavorite
    }
  ))), /* @__PURE__ */ React.createElement("div", { className: "nt-footnote" }, "\u8BCD\u6761\u767E\u5206\u6BD4\u7684\u6EE1\u503C\u4E0A\u9650\u89C1 ", /* @__PURE__ */ React.createElement("span", { className: "nt-mono" }, "references/affix_tiers.json"), "\uFF1B\u88C5\u5907\u5F3A\u5316\u7B49\u7EA7\u53EA\u5F71\u54CD\u767D\u503C\uFF0C\u4E0D\u53C2\u4E0E\u6D17\u6761\u5EFA\u8BAE\u3002"));
}

// nikke-tracker/dashboard/src/gear.jsx
var SLOT_LABELS = { head: "\u5934\u90E8", body: "\u8EAB\u8EAF", arm: "\u81C2\u90E8", leg: "\u817F\u90E8" };
var SLOT_KEYS = ["head", "body", "arm", "leg"];
function normalisePiece(piece) {
  const slots = (piece && piece.slots || []).slice(0, 3).map((row) => ({
    affix: row && row.affix || "",
    value: Number(row && row.value || 0),
    locked: Boolean(row && row.locked)
  }));
  while (slots.length < 3) slots.push({ affix: "", value: 0, locked: false });
  return {
    level: Math.max(0, Math.min(5, Number(piece && piece.level || 0))),
    slots
  };
}
function normaliseGear(gear) {
  const out = {};
  SLOT_KEYS.forEach((slot) => {
    out[slot] = normalisePiece(gear && gear[slot]);
  });
  return out;
}
function samePiece(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}
function pieceErrors(slot, piece, affixMeta) {
  return piece.slots.map((row, index) => {
    const label = SLOT_LABELS[slot] + "\u69FD" + (index + 1);
    const meta = affixMeta[row.affix] || {};
    const value = Number(row.value || 0);
    if (!row.affix && value > 0) return label + " \u6CA1\u6709\u8BCD\u6761\u65F6\u6570\u503C\u5FC5\u987B\u4E3A 0";
    if (row.affix && value <= 0) return label + " \u6570\u503C\u5FC5\u987B\u5927\u4E8E 0";
    if (row.affix && meta.max && value > Number(meta.max) + 0.01) {
      return label + " \u8D85\u8FC7\u4E0A\u9650 " + meta.max;
    }
    return "";
  });
}
function TierSelect({ affix, value, meta, onChange, disabled }) {
  const tiers = meta && meta.tiers || [];
  if (!tiers.length) {
    return /* @__PURE__ */ React.createElement(
      "input",
      {
        className: "nt-input nt-value-input",
        type: "number",
        step: "0.01",
        min: "0",
        value,
        disabled,
        onChange: (event) => onChange(event.target.value === "" ? 0 : Number(event.target.value)),
        "aria-label": "\u8BCD\u6761\u6570\u503C"
      }
    );
  }
  const tier = nearestTier({ [affix]: meta }, affix, value);
  const exact = tier !== null && Math.abs(Number(tiers[tier - 1]) - Number(value)) <= 5e-3;
  const current = !value ? "" : exact ? String(tier) : "custom";
  return /* @__PURE__ */ React.createElement(
    "select",
    {
      className: "nt-input nt-tier-select",
      value: current,
      disabled,
      onChange: (event) => {
        const raw = event.target.value;
        if (raw === "custom" || raw === "") return;
        onChange(Number(tiers[Number(raw) - 1]));
      },
      "aria-label": "\u8BCD\u6761\u9636\u6570"
    },
    !value ? /* @__PURE__ */ React.createElement("option", { value: "" }, "\u2014") : null,
    tiers.map((tierValue, index) => /* @__PURE__ */ React.createElement("option", { key: index, value: String(index + 1) }, index + 1, "\u9636 \xB7 ", tierValue, "%")),
    value > 0 && !exact ? /* @__PURE__ */ React.createElement("option", { value: "custom" }, "\u81EA\u5B9A\u4E49 ", value, "%") : null
  );
}
function PieceEditor({
  slot,
  piece,
  score,
  error,
  mainRecommended,
  subRecommended,
  affixMeta,
  affixOptions,
  onLevel,
  onRow,
  onAffix,
  disabled
}) {
  return /* @__PURE__ */ React.createElement("section", { className: "nt-piece" }, /* @__PURE__ */ React.createElement("header", { className: "nt-piece-head" }, /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("h3", null, SLOT_LABELS[slot]), /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, "Lv", piece.level, score === null || score === void 0 ? "" : " \xB7 \u5F53\u524D " + Math.round(score * 100) + "%")), /* @__PURE__ */ React.createElement("div", { className: "nt-level" }, /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "nt-input nt-level-input",
      type: "number",
      min: "0",
      max: "5",
      value: piece.level,
      disabled,
      onChange: (event) => onLevel(Math.max(0, Math.min(5, Number(event.target.value || 0)))),
      "aria-label": "\u88C5\u5907\u5F3A\u5316\u7B49\u7EA7"
    }
  ))), /* @__PURE__ */ React.createElement("div", { className: "nt-affix-list" }, piece.slots.map((row, index) => {
    const meta = affixMeta[row.affix] || {};
    const quality = affixQuality(affixMeta, row.affix, row.value);
    const isMain = mainRecommended.has(row.affix);
    const isSub = subRecommended.has(row.affix);
    return /* @__PURE__ */ React.createElement("div", { className: "nt-affix-row", key: index }, /* @__PURE__ */ React.createElement("div", { className: "nt-affix-kind" }, /* @__PURE__ */ React.createElement(
      "select",
      {
        className: "nt-input nt-affix-select",
        value: row.affix || "",
        disabled,
        onChange: (event) => onAffix(index, event.target.value),
        "aria-label": "\u69FD" + (index + 1) + " \u8BCD\u6761\u7C7B\u578B"
      },
      /* @__PURE__ */ React.createElement("option", { value: "" }, "\u65E0\u8BCD\u6761"),
      affixOptions.map((affix) => /* @__PURE__ */ React.createElement("option", { key: affix, value: affix }, affix))
    )), /* @__PURE__ */ React.createElement("div", { className: "nt-value-wrap" + (row.affix ? "" : " is-disabled") }, /* @__PURE__ */ React.createElement(
      TierSelect,
      {
        affix: row.affix,
        value: row.value,
        meta,
        disabled: disabled || !row.affix,
        onChange: (value) => onRow(index, { value })
      }
    )), /* @__PURE__ */ React.createElement(
      "button",
      {
        type: "button",
        className: "nt-lock" + (row.locked ? " is-on" : ""),
        onClick: () => onRow(index, { locked: !row.locked }),
        disabled,
        title: row.locked ? "\u5DF2\u9501\u5B9A\uFF0C\u70B9\u51FB\u89E3\u9501" : "\u672A\u9501\u5B9A\uFF0C\u70B9\u51FB\u9501\u5B9A",
        "aria-label": row.locked ? "\u89E3\u9501" : "\u9501\u5B9A"
      },
      row.locked ? "\u{1F512}" : "\u{1F513}"
    ), /* @__PURE__ */ React.createElement("div", { className: "nt-affix-live" }, row.affix ? /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("span", { className: "nt-quality-track" }, /* @__PURE__ */ React.createElement(
      "span",
      {
        style: {
          width: Math.round(quality * 100) + "%",
          background: quality >= 0.8 ? "#5fd08a" : quality >= 0.55 ? "#f2c14e" : "#ff7a6b"
        }
      }
    )), isMain ? /* @__PURE__ */ React.createElement("span", { className: "nt-reco" }, "\u4E3B") : null, isSub ? /* @__PURE__ */ React.createElement("span", { className: "nt-reco nt-reco-sub" }, "\u526F") : null) : /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, "\u7A7A\u69FD")));
  })), error ? /* @__PURE__ */ React.createElement("div", { className: "nt-inline-error" }, error) : null);
}
function GearBoard({ gear, diag, target, affixMeta, affixOptions, serverRev, onSave, disabled }) {
  const [drafts, setDrafts] = useState(() => normaliseGear(gear));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const baseline = useMemo(() => normaliseGear(gear), [JSON.stringify(gear || {})]);
  const dirtyRef = useRef(false);
  const scores = useMemo(() => {
    const out = {};
    (diag && diag.pieces || []).forEach((piece) => {
      out[piece.slot] = piece.score;
    });
    return out;
  }, [diag]);
  const mainRecommended = useMemo(
    () => new Set(
      (target && target.requirement && target.requirement.affixes || []).map((item) => item.affix)
    ),
    [target]
  );
  const subRecommended = useMemo(
    () => new Set(
      (target && target.requirement && target.requirement.sub_affixes || []).map((item) => item.affix)
    ),
    [target]
  );
  const dirtySlots = SLOT_KEYS.filter((slot) => !samePiece(drafts[slot], baseline[slot]));
  const dirty = dirtySlots.length > 0;
  dirtyRef.current = dirty;
  const errors = useMemo(() => {
    const bySlot = {};
    let first = "";
    SLOT_KEYS.forEach((slot) => {
      const list = pieceErrors(slot, drafts[slot], affixMeta);
      bySlot[slot] = list;
      if (!first) first = list.find(Boolean) || "";
    });
    return { bySlot, first };
  }, [drafts, affixMeta]);
  useEffect(() => {
    if (!dirtyRef.current) setDrafts(normaliseGear(gear));
  }, [serverRev]);
  const patchPiece = (slot, patch) => {
    setDrafts((previous) => ({ ...previous, [slot]: { ...previous[slot], ...patch } }));
  };
  const patchRow = (slot, index, patch) => {
    setDrafts((previous) => {
      const piece = previous[slot];
      return {
        ...previous,
        [slot]: {
          ...piece,
          slots: piece.slots.map(
            (row, rowIndex) => rowIndex === index ? { ...row, ...patch } : row
          )
        }
      };
    });
  };
  const changeAffix = (slot, index, affix) => {
    const tiers = affixMeta[affix] && affixMeta[affix].tiers || [];
    patchRow(slot, index, { affix, value: affix ? tiers[0] || 0 : 0 });
  };
  const reset = () => {
    setDrafts(normaliseGear(gear));
    setError("");
  };
  const submit = async () => {
    if (!dirty || errors.first || saving || disabled) return;
    setSaving(true);
    setError("");
    try {
      await onSave(drafts);
    } catch (err) {
      if (err && err.message) setError(err.message);
    } finally {
      setSaving(false);
    }
  };
  return /* @__PURE__ */ React.createElement("div", { className: "nt-gear" }, /* @__PURE__ */ React.createElement("div", { className: "nt-gear-bar" }, /* @__PURE__ */ React.createElement("div", { className: "nt-gear-state" }, /* @__PURE__ */ React.createElement("strong", null, "\u88C5\u5907\u8BCD\u6761"), /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, dirty ? dirtySlots.length + " \u4EF6\u672A\u4FDD\u5B58" : "\u5DF2\u4FDD\u5B58")), /* @__PURE__ */ React.createElement("div", { className: "nt-gear-actions" }, /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      className: "nt-btn nt-btn-ghost",
      onClick: reset,
      disabled: !dirty || saving
    },
    "\u64A4\u9500"
  ), /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      className: "nt-btn",
      onClick: submit,
      disabled: !dirty || Boolean(errors.first) || saving || disabled
    },
    saving ? "\u4FDD\u5B58\u4E2D\u2026" : "\u4FDD\u5B58\u56DB\u4EF6"
  ))), error ? /* @__PURE__ */ React.createElement("div", { className: "nt-inline-error" }, error) : null, /* @__PURE__ */ React.createElement("div", { className: "nt-pieces" }, SLOT_KEYS.map((slot) => /* @__PURE__ */ React.createElement(
    PieceEditor,
    {
      key: slot,
      slot,
      piece: drafts[slot],
      score: scores[slot],
      error: errors.bySlot[slot].find(Boolean) || "",
      mainRecommended,
      subRecommended,
      affixMeta,
      affixOptions,
      onLevel: (level) => patchPiece(slot, { level }),
      onRow: (index, patch) => patchRow(slot, index, patch),
      onAffix: (index, affix) => changeAffix(slot, index, affix),
      disabled: disabled || saving
    }
  ))));
}

// nikke-tracker/dashboard/src/detail.jsx
function TierBadge2({ tier, trend }) {
  if (!tier) return null;
  const arrow = trend === 1 ? "\u2191" : trend === -1 ? "\u2193" : "";
  return /* @__PURE__ */ React.createElement("span", { className: "nt-tier nt-tier-" + tierClass(tier), title: "\u68AF\u5EA6 " + tier }, tier, arrow ? /* @__PURE__ */ React.createElement("em", { className: "nt-tier-trend" }, arrow) : null);
}
function pieceScore(piece) {
  return Math.round((piece && piece.score ? piece.score : 0) * 100);
}
var DETAIL_CACHE = /* @__PURE__ */ new Map();
function storeDetail(payload) {
  if (payload && payload.character && payload.character.name) {
    DETAIL_CACHE.set(payload.character.name, payload);
  }
}
function cachedDetail(name, bootstrap) {
  const hit = DETAIL_CACHE.get(name);
  if (!hit) return null;
  if (bootstrap && (hit.rev !== bootstrap.rev || hit.targets_rev !== bootstrap.targets_rev)) {
    return null;
  }
  return hit;
}
function MetaEditor({ character, target, onSave, disabled }) {
  const [draft, setDraft] = useState(() => ({
    skills: (character.skills || [1, 1, 1]).slice(0, 3),
    collectible: character.collectible || "",
    notes: character.notes || ""
  }));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    setDraft({
      skills: (character.skills || [1, 1, 1]).slice(0, 3),
      collectible: character.collectible || "",
      notes: character.notes || ""
    });
    setError("");
  }, [JSON.stringify(character.skills), character.collectible, character.notes]);
  const dirty = JSON.stringify(draft.skills) !== JSON.stringify((character.skills || [1, 1, 1]).slice(0, 3)) || draft.collectible !== (character.collectible || "") || draft.notes !== (character.notes || "");
  const setSkill = (index, value) => {
    const next = [...draft.skills];
    next[index] = Math.max(1, Math.min(10, Number(value || 1)));
    setDraft({ ...draft, skills: next });
  };
  const submit = async () => {
    setSaving(true);
    setError("");
    try {
      await onSave(draft);
    } catch (err) {
      if (err && err.message) setError(err.message);
    } finally {
      setSaving(false);
    }
  };
  return /* @__PURE__ */ React.createElement("details", { className: "nt-meta-compact" }, /* @__PURE__ */ React.createElement("summary", null, /* @__PURE__ */ React.createElement("span", null, "\u6280\u80FD ", /* @__PURE__ */ React.createElement("strong", null, (character.skills || []).join(" / ") || "\u2014")), /* @__PURE__ */ React.createElement("span", null, "\u6536\u85CF\u54C1 ", /* @__PURE__ */ React.createElement("strong", null, character.collectible || "\u2014")), /* @__PURE__ */ React.createElement("span", null, "\u9B54\u65B9 ", /* @__PURE__ */ React.createElement("strong", null, target.cube || "\u2014")), /* @__PURE__ */ React.createElement("span", { className: "nt-meta-edit" }, dirty ? "\u6709\u672A\u4FDD\u5B58\u4FEE\u6539 \xB7 " : "", "\u7F16\u8F91")), /* @__PURE__ */ React.createElement("section", { className: "nt-panel nt-meta" }, /* @__PURE__ */ React.createElement("div", { className: "nt-panel-head" }, /* @__PURE__ */ React.createElement("h3", null, "\u6280\u80FD / \u6536\u85CF\u54C1"), /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, "\u76EE\u6807\u6280\u80FD ", (target.skills || []).join("/"))), /* @__PURE__ */ React.createElement("div", { className: "nt-meta-grid" }, /* @__PURE__ */ React.createElement("label", { className: "nt-field" }, /* @__PURE__ */ React.createElement("span", null, "\u6280\u80FD 1"), /* @__PURE__ */ React.createElement("input", { className: "nt-input", type: "number", min: "1", max: "10", value: draft.skills[0], onChange: (event) => setSkill(0, event.target.value) })), /* @__PURE__ */ React.createElement("label", { className: "nt-field" }, /* @__PURE__ */ React.createElement("span", null, "\u6280\u80FD 2"), /* @__PURE__ */ React.createElement("input", { className: "nt-input", type: "number", min: "1", max: "10", value: draft.skills[1], onChange: (event) => setSkill(1, event.target.value) })), /* @__PURE__ */ React.createElement("label", { className: "nt-field" }, /* @__PURE__ */ React.createElement("span", null, "\u7206\u88C2"), /* @__PURE__ */ React.createElement("input", { className: "nt-input", type: "number", min: "1", max: "10", value: draft.skills[2], onChange: (event) => setSkill(2, event.target.value) })), /* @__PURE__ */ React.createElement("label", { className: "nt-field" }, /* @__PURE__ */ React.createElement("span", null, "\u6536\u85CF\u54C1"), /* @__PURE__ */ React.createElement("input", { className: "nt-input", value: draft.collectible, onChange: (event) => setDraft({ ...draft, collectible: event.target.value }), placeholder: target.collectible || "\u672A\u8BB0\u5F55" }))), /* @__PURE__ */ React.createElement("label", { className: "nt-field nt-field-wide" }, /* @__PURE__ */ React.createElement("span", null, "\u5907\u6CE8"), /* @__PURE__ */ React.createElement("textarea", { className: "nt-input nt-textarea", value: draft.notes, onChange: (event) => setDraft({ ...draft, notes: event.target.value }), rows: 2, placeholder: "\u4F8B\u5982\uFF1A\u5148\u4E0D\u51B2 12 \u8BCD\u6761" })), error ? /* @__PURE__ */ React.createElement("div", { className: "nt-inline-error" }, error) : null, /* @__PURE__ */ React.createElement("div", { className: "nt-panel-foot" }, /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, dirty ? "\u6709\u672A\u4FDD\u5B58\u4FEE\u6539" : "\u5DF2\u4FDD\u5B58"), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn", onClick: submit, disabled: !dirty || saving || disabled }, saving ? "\u4FDD\u5B58\u4E2D\u2026" : "\u4FDD\u5B58\u4FE1\u606F"))));
}
function AdvicePanel({ diag }) {
  if (!diag) return null;
  const total = (diag.pieces || []).reduce((sum, piece) => sum + (piece.remaining_cost || 0), 0);
  return /* @__PURE__ */ React.createElement("section", { className: "nt-panel nt-advice" }, /* @__PURE__ */ React.createElement("div", { className: "nt-panel-head" }, /* @__PURE__ */ React.createElement("h3", null, "\u4E0B\u4E00\u6B65\u5EFA\u8BAE"), /* @__PURE__ */ React.createElement("span", null, diag.actions && diag.actions.length ? cleanAdvice(diag.actions[0]) : "\u6682\u65E0\u5EFA\u8BAE")), /* @__PURE__ */ React.createElement("details", { className: "nt-advice-details" }, /* @__PURE__ */ React.createElement("summary", null, "\u67E5\u770B\u5B8C\u6574\u5EFA\u8BAE\u4E0E\u9884\u7B97 \xB7 \u9884\u8BA1 ", total.toFixed(1), " \u77F3\u5934"), /* @__PURE__ */ React.createElement("div", { className: "nt-actions-list" }, (diag.actions || []).map((action, index) => /* @__PURE__ */ React.createElement("div", { className: "nt-action", key: index }, /* @__PURE__ */ React.createElement("span", { className: "nt-action-index" }, index + 1), /* @__PURE__ */ React.createElement("span", null, cleanAdvice(action))))), /* @__PURE__ */ React.createElement("div", { className: "nt-piece-advice" }, (diag.pieces || []).map((piece) => /* @__PURE__ */ React.createElement("details", { className: "nt-advice-piece", key: piece.slot }, /* @__PURE__ */ React.createElement("summary", null, /* @__PURE__ */ React.createElement("span", null, piece.label), /* @__PURE__ */ React.createElement("span", { className: "nt-advice-score" }, pieceScore(piece), "%"), piece.bad && piece.bad.length ? /* @__PURE__ */ React.createElement("span", { className: "nt-advice-gap" }, "\u7F3A\u53E3 ", piece.bad.length) : null, piece.remaining_cost ? /* @__PURE__ */ React.createElement("span", { className: "nt-advice-cost" }, piece.remaining_cost, " \u77F3\u5934") : null), (piece.issues || []).map((issue, index) => /* @__PURE__ */ React.createElement("div", { key: "i" + index, className: "nt-issue nt-issue-" + issue.severity }, issue.text)), (piece.steps || []).map((step, index) => /* @__PURE__ */ React.createElement("div", { key: "s" + index, className: "nt-step" }, "\xB7 ", step)), !(piece.issues || []).length && !(piece.steps || []).length ? /* @__PURE__ */ React.createElement("div", { className: "nt-muted" }, "\u6682\u65E0\u95EE\u9898") : null)))));
}
function TargetEditor({ target, affixOptions, onSave, onCancel, saving, onRefresh, refreshing }) {
  const requirement = target.requirement || {};
  const [tier, setTier] = useState(target.tier || "T2");
  const [skills, setSkills] = useState((target.skills || [10, 10, 10]).slice(0, 3));
  const [main, setMain] = useState((requirement.affixes || []).map((item) => item.affix));
  const [sub, setSub] = useState((requirement.sub_affixes || []).map((item) => item.affix));
  const [affixNote, setAffixNote] = useState(requirement.text || "");
  const [note, setNote] = useState(target.note || "");
  const [portraitName, setPortraitName] = useState(target.portrait_name || "");
  const [gamekeeName, setGamekeeName] = useState(target.gamekee_name || "");
  useEffect(() => {
    const nextRequirement = target.requirement || {};
    setTier(target.tier || "T2");
    setSkills((target.skills || [10, 10, 10]).slice(0, 3));
    setMain((nextRequirement.affixes || []).map((item) => item.affix));
    setSub((nextRequirement.sub_affixes || []).map((item) => item.affix));
    setAffixNote(nextRequirement.text || "");
    setNote(target.note || "");
    setGamekeeName(target.gamekee_name || "");
  }, [target.guide_updated, target.advice_status]);
  const setSkill = (index, value) => {
    const next = [...skills];
    next[index] = Math.max(1, Math.min(10, Number(value || 1)));
    setSkills(next);
  };
  const toggleMain = (affix) => {
    setMain(
      (previous) => previous.includes(affix) ? previous.filter((item) => item !== affix) : [...previous, affix]
    );
    setSub((previous) => previous.filter((item) => item !== affix));
  };
  const toggleSub = (affix) => {
    if (main.includes(affix)) return;
    setSub(
      (previous) => previous.includes(affix) ? previous.filter((item) => item !== affix) : [...previous, affix]
    );
  };
  const requirementText = target.requirement || {};
  const guideSource = target.guide_source === "gamekee" ? "GameKee \u8BC4\u6D4B" : target.guide_source === "gamekee_ratings" ? "GameKee \u8BC4\u5206\uFF08\u5EFA\u8BAE\u5F85\u6293\uFF09" : "\u4E00\u56FE\u6D41";
  return /* @__PURE__ */ React.createElement("section", { className: "nt-panel nt-target-editor" }, /* @__PURE__ */ React.createElement("div", { className: "nt-panel-head" }, /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("h3", null, "\u6821\u6838\u63A8\u8350\u517B\u6210"), /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, guideSource, target.guide_updated ? ` \xB7 ${target.guide_updated}` : "", target.rating_updated ? ` \xB7 \u8BC4\u5206 ${target.rating_updated}` : "")), /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      className: "nt-btn nt-btn-ghost",
      onClick: onRefresh,
      disabled: refreshing || saving,
      title: "\u4ECE GameKee \u89D2\u8272\u8BC4\u6D4B\u9875\u6293\u53D6\u6280\u80FD\u3001\u9B54\u65B9\u3001\u6536\u85CF\u54C1\u4E0E\u8BCD\u6761\u5EFA\u8BAE"
    },
    refreshing ? "\u6293\u53D6\u4E2D\u2026" : "GameKee \u66F4\u65B0\u517B\u6210\u5EFA\u8BAE"
  )), /* @__PURE__ */ React.createElement("div", { className: "nt-edit-grid" }, /* @__PURE__ */ React.createElement("label", { className: "nt-field" }, /* @__PURE__ */ React.createElement("span", null, "\u68AF\u5EA6"), /* @__PURE__ */ React.createElement("select", { className: "nt-input", value: tier, onChange: (event) => setTier(event.target.value) }, TIER_OPTIONS.map((value) => /* @__PURE__ */ React.createElement("option", { key: value, value }, value)))), ["\u6280\u80FD1", "\u6280\u80FD2", "\u7206\u88C2"].map((label, index) => /* @__PURE__ */ React.createElement("label", { className: "nt-field", key: label }, /* @__PURE__ */ React.createElement("span", null, label), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "nt-input",
      type: "number",
      min: "1",
      max: "10",
      value: skills[index],
      onChange: (event) => setSkill(index, event.target.value)
    }
  )))), /* @__PURE__ */ React.createElement("div", { className: "nt-edit-section" }, /* @__PURE__ */ React.createElement("div", { className: "nt-edit-label" }, "\u4E3B\u8BCD\u6761\uFF08\u4F18\u5148\u5237\uFF09"), /* @__PURE__ */ React.createElement("div", { className: "nt-pick-list" }, affixOptions.map((affix) => /* @__PURE__ */ React.createElement(
    "button",
    {
      key: affix,
      type: "button",
      className: "nt-pick" + (main.includes(affix) ? " is-main" : ""),
      onClick: () => toggleMain(affix)
    },
    affix
  )))), /* @__PURE__ */ React.createElement("div", { className: "nt-edit-section" }, /* @__PURE__ */ React.createElement("div", { className: "nt-edit-label" }, "\u526F\u8BCD\u6761\uFF08\u6709\u66F4\u597D\uFF09"), /* @__PURE__ */ React.createElement("div", { className: "nt-pick-list" }, affixOptions.map((affix) => /* @__PURE__ */ React.createElement(
    "button",
    {
      key: affix,
      type: "button",
      className: "nt-pick" + (sub.includes(affix) ? " is-sub" : ""),
      disabled: main.includes(affix),
      onClick: () => toggleSub(affix)
    },
    affix
  )))), /* @__PURE__ */ React.createElement("label", { className: "nt-field nt-field-wide" }, /* @__PURE__ */ React.createElement("span", null, "\u6821\u6838\u8BF4\u660E"), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "nt-input",
      value: affixNote,
      onChange: (event) => setAffixNote(event.target.value),
      placeholder: "\u4F8B\u5982\uFF1A\u4E3B: \u88C5\u5F391+ | \u526F: \u4F18\u8D8A/\u653B\u51FB"
    }
  )), /* @__PURE__ */ React.createElement("label", { className: "nt-field nt-field-wide" }, /* @__PURE__ */ React.createElement("span", null, "\u5934\u50CF\u540D\u79F0\uFF08\u56FE\u9274\u5339\u914D\u7528\uFF09"), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "nt-input",
      value: portraitName,
      onChange: (event) => setPortraitName(event.target.value),
      placeholder: "\u7559\u7A7A\u81EA\u52A8\u5339\u914D\uFF1B\u6293\u4E0D\u5230\u65F6\u586B GameKee \u4E2D\u6587\u540D\u6216 Prydwen \u82F1\u6587\u540D\uFF0C\u5982\u300C\u6E21\u9E26\u300D"
    }
  )), /* @__PURE__ */ React.createElement("label", { className: "nt-field nt-field-wide" }, /* @__PURE__ */ React.createElement("span", null, "GameKee \u540D\u79F0\uFF08\u8BC4\u6D4B\u5339\u914D\u7528\uFF09"), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "nt-input",
      value: gamekeeName,
      onChange: (event) => setGamekeeName(event.target.value),
      placeholder: "\u7559\u7A7A\u81EA\u52A8\u5339\u914D\uFF1B\u6293\u4E0D\u5230\u65F6\u586B GameKee \u89D2\u8272\u540D\uFF0C\u5982\u300C\u8FEA\u585E\u5C14\uFF1A\u51AC\u65E5\u751C\u5FC3\u300D"
    }
  )), /* @__PURE__ */ React.createElement("label", { className: "nt-field nt-field-wide" }, /* @__PURE__ */ React.createElement("span", null, "\u6765\u6E90 / \u5907\u6CE8"), /* @__PURE__ */ React.createElement(
    "textarea",
    {
      className: "nt-input nt-textarea",
      rows: 3,
      value: note,
      onChange: (event) => setNote(event.target.value)
    }
  )), /* @__PURE__ */ React.createElement("div", { className: "nt-panel-foot" }, /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn nt-btn-ghost", onClick: onCancel, disabled: saving }, "\u53D6\u6D88"), /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      className: "nt-btn",
      disabled: saving,
      onClick: () => onSave({
        tier,
        skills,
        affix_main: main,
        affix_sub: sub,
        affix_note: affixNote,
        note,
        portrait_name: portraitName,
        gamekee_name: gamekeeName
      })
    },
    saving ? "\u4FDD\u5B58\u4E2D\u2026" : "\u4FDD\u5B58\u6821\u6838"
  )));
}
function RatingsRow({ ratings }) {
  if (!ratings || !ratings.overall) return null;
  const fields = [
    ["overall", "\u7EFC\u5408"],
    ["push", "\u63A8\u56FE"],
    ["boss", "Boss"],
    ["pvp", "PVP"]
  ];
  return /* @__PURE__ */ React.createElement("div", { className: "nt-ratings", "aria-label": "GameKee \u89D2\u8272\u8BC4\u5206" }, fields.map(([key, label]) => /* @__PURE__ */ React.createElement("span", { key, className: "nt-rating" + (key === "overall" ? " is-overall" : "") }, /* @__PURE__ */ React.createElement("em", null, label), /* @__PURE__ */ React.createElement("strong", null, ratings[key] || "\u2014"))), ratings.trend === 1 ? /* @__PURE__ */ React.createElement("span", { className: "nt-rating-trend is-up" }, "\u2191") : null, ratings.trend === -1 ? /* @__PURE__ */ React.createElement("span", { className: "nt-rating-trend is-down" }, "\u2193") : null);
}
function TargetSummary({ target, onEdit, inline }) {
  const requirement = target && target.requirement || {};
  const main = requirement.affixes || [];
  const sub = requirement.sub_affixes || [];
  const mainText = requirement.no_requirement ? "\u65E0\u7279\u6B8A\u8981\u6C42" : main.length ? main.map((item) => item.text || item.affix).join(" / ") : requirement.known ? "\u2014" : "\u672A\u6821\u6838";
  const subText = sub.length ? sub.map((item) => item.text || item.affix).join(" / ") : "\u2014";
  return /* @__PURE__ */ React.createElement("div", { className: "nt-target-box" + (inline ? " is-inline" : "") }, /* @__PURE__ */ React.createElement("div", { className: "nt-target-head" }, /* @__PURE__ */ React.createElement("span", { className: "nt-target-title" }, "\u76EE\u6807\u57FA\u51C6"), target && target.guide_source === "gamekee" ? /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, "GameKee \u8BC4\u6D4B", target.guide_updated ? " " + target.guide_updated : "") : target && target.guide_source === "gamekee_ratings" ? /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, "GameKee \u8BC4\u5206", target.rating_updated ? " " + target.rating_updated : "") : target && target.guide_date ? /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, "\u4E00\u56FE\u6D41 ", target.guide_date) : null, target && target.gamekee_url ? /* @__PURE__ */ React.createElement("a", { className: "nt-src-link", href: target.gamekee_url, target: "_blank", rel: "noreferrer" }, "\u8BC4\u6D4B\u9875") : null, /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn nt-btn-ghost", onClick: onEdit }, "\u6821\u6838")), /* @__PURE__ */ React.createElement(RatingsRow, { ratings: target && target.ratings }), /* @__PURE__ */ React.createElement("div", { className: "nt-target-row" }, /* @__PURE__ */ React.createElement("span", null, "\u6838\u5FC3\u8BCD\u6761"), /* @__PURE__ */ React.createElement("strong", { className: requirement.no_requirement ? "nt-req-none" : "" }, mainText)), /* @__PURE__ */ React.createElement("div", { className: "nt-target-row" }, /* @__PURE__ */ React.createElement("span", null, "\u526F\u8BCD\u6761"), /* @__PURE__ */ React.createElement("strong", null, subText)), /* @__PURE__ */ React.createElement("div", { className: "nt-target-row" }, /* @__PURE__ */ React.createElement("span", null, "\u9B54\u65B9 / \u6536\u85CF\u54C1"), /* @__PURE__ */ React.createElement("strong", null, target && target.cube || "\u2014", " / ", target && target.collectible || "\u2014")), target && target.affix_note ? /* @__PURE__ */ React.createElement("div", { className: "nt-target-note", title: target.affix_note }, target.affix_note) : null);
}
function DetailModal({ title, onClose, actions, children }) {
  useEffect(() => {
    const onKey = (event) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = previous;
    };
  }, [onClose]);
  return /* @__PURE__ */ React.createElement(
    "div",
    {
      className: "nt-modal-overlay",
      onMouseDown: (event) => {
        if (event.target === event.currentTarget) onClose();
      }
    },
    /* @__PURE__ */ React.createElement("div", { className: "nt-modal", role: "dialog", "aria-modal": "true", "aria-label": title || "\u89D2\u8272\u8BE6\u60C5" }, /* @__PURE__ */ React.createElement("div", { className: "nt-modal-bar" }, /* @__PURE__ */ React.createElement("div", { className: "nt-modal-title" }, title || "\u89D2\u8272\u8BE6\u60C5"), /* @__PURE__ */ React.createElement("div", { className: "nt-modal-actions" }, actions, /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-modal-close", onClick: onClose, "aria-label": "\u5173\u95ED" }, "\xD7"))), /* @__PURE__ */ React.createElement("div", { className: "nt-modal-body" }, children))
  );
}
function Detail({ name, bootstrap, onClose, onSaved, onAdd, onFetchPortrait, onTargetSaved, onPortraitUploaded, onToggleFavorite, toast }) {
  const initial = cachedDetail(name, bootstrap);
  const [detail, setDetail] = useState(initial);
  const [loading, setLoading] = useState(!initial);
  const [error, setError] = useState(null);
  const [conflict, setConflict] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [adding, setAdding] = useState(false);
  const [fetchingPortrait, setFetchingPortrait] = useState(false);
  const [editingTarget, setEditingTarget] = useState(false);
  const [savingTarget, setSavingTarget] = useState(false);
  const [refreshingAdvice, setRefreshingAdvice] = useState(false);
  const [uploadingPortrait, setUploadingPortrait] = useState(false);
  const fileInputRef = useRef(null);
  const load = () => {
    setLoading(true);
    setError(null);
    getDetail(name).then((next) => {
      setDetail(next);
      setConflict(false);
    }).catch((err) => setError(err)).finally(() => setLoading(false));
  };
  useEffect(() => {
    const hit = cachedDetail(name, bootstrap);
    if (hit) {
      setDetail(hit);
      setLoading(false);
      setError(null);
      setConflict(false);
      return;
    }
    load();
  }, [name]);
  useEffect(() => {
    if (detail) storeDetail(detail);
  }, [detail]);
  useEffect(() => {
    if (!editingTarget) return;
    const node = document.getElementById("nt-target-editor");
    if (node && node.scrollIntoView) node.scrollIntoView({ block: "nearest" });
  }, [editingTarget]);
  const wallItem = useMemo(() => {
    const list = bootstrap && bootstrap.characters || [];
    const canonical = detail && detail.character && detail.character.name || name;
    return list.find((item) => item.name === canonical) || null;
  }, [bootstrap, name, detail]);
  if (loading && !detail) {
    return /* @__PURE__ */ React.createElement(DetailModal, { title: name, onClose }, /* @__PURE__ */ React.createElement("div", { className: "nt-detail-skeleton" }, /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-art" }), /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-line" }), /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-line short" })));
  }
  if (error && !detail) {
    return /* @__PURE__ */ React.createElement(DetailModal, { title: name, onClose }, /* @__PURE__ */ React.createElement("div", { className: "nt-error-card" }, /* @__PURE__ */ React.createElement("div", { className: "nt-error-title" }, "\u8BE6\u60C5\u52A0\u8F7D\u5931\u8D25"), /* @__PURE__ */ React.createElement("pre", { className: "nt-error-detail" }, String(error.message || error)), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn", onClick: load }, "\u91CD\u8BD5")));
  }
  if (!detail) return null;
  const character = detail.character || {};
  const target = detail.target || {};
  const diag = detail.diag;
  const owned = Boolean(detail.owned);
  const isFavorite = Boolean(detail.favorite);
  const canEdit = Boolean(detail.rev);
  const portrait = wallItem && wallItem.portrait;
  const handleToggleFavorite = async () => {
    const previous = isFavorite;
    const next = !isFavorite;
    setDetail((state) => ({ ...state, favorite: next }));
    const ok = await onToggleFavorite(character.name, next);
    if (ok === false) {
      setDetail((state) => ({ ...state, favorite: previous }));
    }
  };
  const handleSaveGear = async (pieces) => {
    try {
      const payload = await saveGearBatch({ name: character.name, pieces, rev: detail.rev });
      setDetail((previous) => ({
        ...previous,
        rev: payload.rev,
        character: payload.character,
        target: payload.target,
        diag: payload.diag,
        owned: payload.owned,
        favorite: payload.favorite
      }));
      if (onSaved) onSaved(payload);
      const render = payload.render;
      if (render && render.ok) {
        toast(render.changed ? "\u5DF2\u4FDD\u5B58\u5E76\u540C\u6B65 nikke.md" : "\u5DF2\u4FDD\u5B58\uFF08Markdown \u65E0\u53D8\u5316\uFF09", "ok");
      } else {
        toast("\u5DF2\u4FDD\u5B58\uFF0C\u4F46\u6E32\u67D3\u5931\u8D25\uFF1A" + (render && render.error || "\u672A\u77E5\u9519\u8BEF"), "warn");
      }
    } catch (err) {
      if (err.status === 409) {
        setConflict(true);
        toast("\u6570\u636E\u5DF2\u88AB\u5176\u4ED6\u9875\u9762\u66F4\u65B0\uFF0C\u8BF7\u5148\u5237\u65B0\u8BE6\u60C5", "warn");
      } else {
        toast(err.message || "\u4FDD\u5B58\u5931\u8D25", "error");
      }
      throw err;
    }
  };
  const handleSaveMeta = async (patch) => {
    try {
      const payload = await saveMeta({ name: character.name, ...patch, rev: detail.rev });
      setDetail((previous) => ({
        ...previous,
        rev: payload.rev,
        character: payload.character,
        target: payload.target,
        diag: payload.diag,
        owned: payload.owned,
        favorite: payload.favorite
      }));
      if (onSaved) onSaved(payload);
      const render = payload.render;
      toast(render && render.ok ? "\u5DF2\u4FDD\u5B58\u5E76\u540C\u6B65 nikke.md" : "\u5DF2\u4FDD\u5B58\uFF0C\u4F46\u6E32\u67D3\u5931\u8D25", render && render.ok ? "ok" : "warn");
    } catch (err) {
      if (err.status === 409) {
        setConflict(true);
        toast("\u6570\u636E\u5DF2\u88AB\u5176\u4ED6\u9875\u9762\u66F4\u65B0\uFF0C\u8BF7\u5148\u5237\u65B0\u8BE6\u60C5", "warn");
      } else {
        toast(err.message || "\u4FDD\u5B58\u5931\u8D25", "error");
      }
      throw err;
    }
  };
  const handleRemove = async () => {
    if (!window.confirm("\u786E\u5B9A\u628A\u300C" + character.name + "\u300D\u79FB\u51FA\u770B\u677F\uFF1F\u8FDB\u5EA6\u6570\u636E\u4F1A\u88AB\u5220\u9664\u3002")) return;
    setRemoving(true);
    try {
      await removeCharacter(character.name, detail.rev);
      toast("\u5DF2\u79FB\u51FA\u770B\u677F", "ok");
      onClose(true);
    } catch (err) {
      toast(err.message || "\u79FB\u51FA\u5931\u8D25", "error");
    } finally {
      setRemoving(false);
    }
  };
  const handleAdd = async () => {
    setAdding(true);
    try {
      await onAdd(character.name);
      load();
    } catch (err) {
      toast(err.message || "\u52A0\u5165\u5931\u8D25", "error");
    } finally {
      setAdding(false);
    }
  };
  const handleFetchPortrait = async () => {
    setFetchingPortrait(true);
    try {
      await onFetchPortrait(character.name, true);
    } finally {
      setFetchingPortrait(false);
    }
  };
  const handleSaveTarget = async (patch) => {
    setSavingTarget(true);
    try {
      const payload = await saveTarget({
        name: character.name,
        ...patch,
        targets_rev: detail.targets_rev
      });
      setDetail((previous) => ({
        ...previous,
        rev: payload.rev,
        targets_rev: payload.targets_rev,
        character: payload.character,
        target: payload.target,
        diag: payload.diag,
        owned: payload.owned,
        favorite: payload.favorite
      }));
      setEditingTarget(false);
      if (onTargetSaved) onTargetSaved(payload);
      const render = payload.render;
      toast(
        render && render.ok ? "\u63A8\u8350\u4FE1\u606F\u5DF2\u6821\u6838\u5E76\u540C\u6B65 nikke.md" : "\u63A8\u8350\u4FE1\u606F\u5DF2\u4FDD\u5B58\uFF0C\u4F46 Markdown \u6E32\u67D3\u5931\u8D25",
        render && render.ok ? "ok" : "warn"
      );
    } catch (err) {
      toast(err.message || "\u6821\u6838\u4FDD\u5B58\u5931\u8D25", "error");
    } finally {
      setSavingTarget(false);
    }
  };
  const handleRefreshAdvice = async () => {
    if (!window.confirm("\u4ECE GameKee \u91CD\u65B0\u6293\u53D6\u4F1A\u8986\u76D6\u8BE5\u89D2\u8272\u5F53\u524D\u7684\u517B\u6210\u5EFA\u8BAE\uFF0C\u7EE7\u7EED\uFF1F")) return;
    setRefreshingAdvice(true);
    try {
      const payload = await refreshEvaluation({
        name: character.name,
        targets_rev: detail.targets_rev
      });
      setDetail((previous) => ({
        ...previous,
        rev: payload.rev,
        targets_rev: payload.targets_rev,
        character: payload.character,
        target: payload.target,
        diag: payload.diag,
        owned: payload.owned,
        favorite: payload.favorite
      }));
      if (onTargetSaved) onTargetSaved(payload);
      const render = payload.render;
      toast(
        render && render.ok ? "\u5DF2\u66F4\u65B0 GameKee \u517B\u6210\u5EFA\u8BAE\u5E76\u540C\u6B65 nikke.md" : "\u5DF2\u66F4\u65B0\uFF0C\u4F46 Markdown \u6E32\u67D3\u5931\u8D25",
        render && render.ok ? "ok" : "warn"
      );
    } catch (err) {
      if (err.status === 409) {
        setConflict(true);
        toast("\u76EE\u6807\u5E93\u5DF2\u88AB\u5176\u4ED6\u9875\u9762\u66F4\u65B0\uFF0C\u8BF7\u5237\u65B0\u540E\u518D\u66F4\u65B0\u5EFA\u8BAE", "warn");
      } else {
        toast(err.message || "GameKee \u66F4\u65B0\u5931\u8D25", "error");
      }
    } finally {
      setRefreshingAdvice(false);
    }
  };
  const handlePortraitFile = (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > 8 * 1024 * 1024) {
      toast("\u56FE\u7247\u4E0D\u80FD\u8D85\u8FC7 8MB", "warn");
      return;
    }
    const reader = new FileReader();
    reader.onload = async () => {
      setUploadingPortrait(true);
      try {
        const result = await uploadPortrait(character.name, String(reader.result || ""));
        toast("\u5934\u50CF\u5DF2\u66F4\u65B0", "ok");
        if (onPortraitUploaded) await onPortraitUploaded(result);
      } catch (err) {
        toast(err.message || "\u5934\u50CF\u4E0A\u4F20\u5931\u8D25", "error");
      } finally {
        setUploadingPortrait(false);
      }
    };
    reader.readAsDataURL(file);
  };
  return /* @__PURE__ */ React.createElement(
    DetailModal,
    {
      title: character.name,
      onClose,
      actions: /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement(
        "button",
        {
          type: "button",
          className: "nt-btn nt-btn-ghost" + (isFavorite ? " is-fav" : ""),
          onClick: handleToggleFavorite
        },
        isFavorite ? "\u2605 \u5DF2\u6536\u85CF" : "\u2606 \u52A0\u5165\u961F\u5217"
      ), owned ? /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn nt-btn-danger", onClick: handleRemove, disabled: removing }, removing ? "\u79FB\u51FA\u4E2D\u2026" : "\u79FB\u51FA\u770B\u677F") : null, !portrait || !portrait.has_cache ? /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn nt-btn-ghost", onClick: handleFetchPortrait, disabled: fetchingPortrait }, fetchingPortrait ? "\u6293\u53D6\u4E2D\u2026" : "\u8865\u5934\u50CF") : null, /* @__PURE__ */ React.createElement(
        "button",
        {
          type: "button",
          className: "nt-btn nt-btn-ghost",
          onClick: () => fileInputRef.current && fileInputRef.current.click(),
          disabled: uploadingPortrait
        },
        uploadingPortrait ? "\u4E0A\u4F20\u4E2D\u2026" : "\u4E0A\u4F20\u5934\u50CF"
      ), /* @__PURE__ */ React.createElement(
        "input",
        {
          ref: fileInputRef,
          type: "file",
          accept: "image/png,image/jpeg,image/webp",
          className: "nt-file-hidden",
          onChange: handlePortraitFile
        }
      ))
    },
    /* @__PURE__ */ React.createElement("section", { className: "nt-hero" }, /* @__PURE__ */ React.createElement("div", { className: "nt-hero-art" }, /* @__PURE__ */ React.createElement(Portrait, { name: character.name, element: character.element, portrait, className: "nt-hero-portrait" })), /* @__PURE__ */ React.createElement("div", { className: "nt-hero-info" }, /* @__PURE__ */ React.createElement("div", { className: "nt-hero-title" }, /* @__PURE__ */ React.createElement(TierBadge2, { tier: character.tier, trend: target.ratings && target.ratings.trend }), /* @__PURE__ */ React.createElement("h2", null, character.name), /* @__PURE__ */ React.createElement("span", { className: "nt-muted" }, character.element, " / ", character.class, " \xB7 \u7206\u88C2 ", character.burst, " \xB7 ", character.weapon)), /* @__PURE__ */ React.createElement(RatingsRow, { ratings: target.ratings }), owned ? /* @__PURE__ */ React.createElement("div", { className: "nt-compact-score" }, "\u517B\u6210\u5EA6 ", /* @__PURE__ */ React.createElement("strong", null, diag && percent(diag.score) !== null ? percent(diag.score) + "%" : "\u2014"), /* @__PURE__ */ React.createElement("span", null, "\u6709\u6548\u8BCD\u6761 ", diag ? diag.effective : 0, " \u6761")) : /* @__PURE__ */ React.createElement("div", { className: "nt-add-box" }, /* @__PURE__ */ React.createElement("p", null, "\u8FD9\u4E2A\u89D2\u8272\u8FD8\u6CA1\u6709\u52A0\u5165\u770B\u677F\u3002\u70B9\u5361\u7247\u65F6\u4F1A\u81EA\u52A8\u52A0\u5165\uFF1B\u76F4\u63A5\u6253\u5F00\u8BE6\u60C5\u65F6\u4E5F\u53EF\u4EE5\u5728\u8FD9\u91CC\u52A0\u5165\u3002\u52A0\u5165\u540E\u4EE5\u6280\u80FD 1/1/1\u3001\u7A7A\u88C5\u5907\u5F00\u59CB\uFF0C\u4E0D\u4F1A\u81EA\u52A8\u586B\u76EE\u6807\u7B49\u7EA7\u3002"), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn", onClick: handleAdd, disabled: adding }, adding ? "\u52A0\u5165\u4E2D\u2026" : "\u52A0\u5165\u770B\u677F")), /* @__PURE__ */ React.createElement("details", { className: "nt-target-details" }, /* @__PURE__ */ React.createElement("summary", null, "\u57F9\u517B\u4F9D\u636E\u4E0E\u76EE\u6807"), /* @__PURE__ */ React.createElement(TargetSummary, { target, inline: true, onEdit: () => setEditingTarget(true) })), target.eval && (target.eval.summary || (target.eval.teams || []).length) ? /* @__PURE__ */ React.createElement("details", { className: "nt-eval-box" }, /* @__PURE__ */ React.createElement("summary", null, "GameKee \u8BC4\u6D4B\u6458\u8981", target.eval.tags && target.eval.tags.length ? /* @__PURE__ */ React.createElement("span", { className: "nt-eval-tags" }, target.eval.tags.map((tag) => /* @__PURE__ */ React.createElement("span", { key: tag, className: "nt-eval-tag" }, tag))) : null), target.eval.summary ? /* @__PURE__ */ React.createElement("p", null, target.eval.summary) : null, target.eval.skills && target.eval.skills.basic && target.eval.skills.basic.length ? /* @__PURE__ */ React.createElement("div", { className: "nt-eval-skills" }, "\u6280\u80FD\uFF1A", target.eval.skills.basic.join("/"), target.eval.skills.transition && target.eval.skills.transition.length ? " \u2192 " + target.eval.skills.transition.join("/") : "", target.eval.skills.final && target.eval.skills.final.length ? " \u2192 " + target.eval.skills.final.join("/") : "") : null, (target.eval.teams || []).length ? /* @__PURE__ */ React.createElement("div", { className: "nt-eval-teams" }, target.eval.teams.map((team, index) => /* @__PURE__ */ React.createElement("div", { key: index, className: "nt-eval-team" }, /* @__PURE__ */ React.createElement("strong", null, team.title || "\u63A8\u8350\u914D\u961F"), /* @__PURE__ */ React.createElement("span", null, (team.members || []).join(" / ")), team.note ? /* @__PURE__ */ React.createElement("em", null, team.note) : null))) : null) : null)),
    conflict ? /* @__PURE__ */ React.createElement("div", { className: "nt-conflict" }, /* @__PURE__ */ React.createElement("span", null, "\u6570\u636E\u5DF2\u88AB\u5176\u4ED6\u9875\u9762\u66F4\u65B0\u3002\u5237\u65B0\u4F1A\u653E\u5F03\u4F60\u5F53\u524D\u672A\u4FDD\u5B58\u7684\u4FEE\u6539\u3002"), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn nt-btn-ghost", onClick: load }, "\u5237\u65B0\u8BE6\u60C5")) : null,
    editingTarget ? /* @__PURE__ */ React.createElement("div", { id: "nt-target-editor" }, /* @__PURE__ */ React.createElement(
      TargetEditor,
      {
        target,
        affixOptions: detail.affix_options || bootstrap && bootstrap.affix_options || [],
        onSave: handleSaveTarget,
        onCancel: () => setEditingTarget(false),
        saving: savingTarget,
        onRefresh: handleRefreshAdvice,
        refreshing: refreshingAdvice
      }
    )) : null,
    owned ? /* @__PURE__ */ React.createElement("div", { className: "nt-detail-content" }, /* @__PURE__ */ React.createElement(MetaEditor, { character, target, onSave: handleSaveMeta, disabled: Boolean(conflict) || !canEdit }), /* @__PURE__ */ React.createElement(AdvicePanel, { diag }), /* @__PURE__ */ React.createElement(
      GearBoard,
      {
        key: character.name,
        gear: character.gear,
        diag,
        target,
        affixMeta: detail.affix_meta || bootstrap && bootstrap.affix_meta || {},
        affixOptions: detail.affix_options || bootstrap && bootstrap.affix_options || [],
        serverRev: detail.rev,
        onSave: handleSaveGear,
        disabled: Boolean(conflict) || !canEdit
      }
    )) : null
  );
}

// nikke-tracker/dashboard/src/teams.jsx
function Block({ block }) {
  if (block.type === "heading") {
    const Tag = "h" + Math.min(6, Math.max(2, block.level || 2));
    return /* @__PURE__ */ React.createElement(Tag, { className: "nt-md-h nt-md-h" + (block.level || 2) }, block.text);
  }
  if (block.type === "paragraph") {
    return /* @__PURE__ */ React.createElement("p", { className: "nt-md-p" }, block.text);
  }
  if (block.type === "list") {
    return /* @__PURE__ */ React.createElement("ul", { className: "nt-md-list" }, (block.items || []).map((item, index) => /* @__PURE__ */ React.createElement("li", { key: index }, item)));
  }
  if (block.type === "table") {
    return /* @__PURE__ */ React.createElement("div", { className: "nt-md-table-wrap" }, /* @__PURE__ */ React.createElement("table", { className: "nt-md-table" }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, (block.headers || []).map((cell, index) => /* @__PURE__ */ React.createElement("th", { key: index }, cell)))), /* @__PURE__ */ React.createElement("tbody", null, (block.rows || []).map((row, rowIndex) => /* @__PURE__ */ React.createElement("tr", { key: rowIndex }, row.map((cell, cellIndex) => /* @__PURE__ */ React.createElement("td", { key: cellIndex }, cell)))))));
  }
  return null;
}
function TeamDoc({ doc, tone }) {
  if (!doc) return null;
  return /* @__PURE__ */ React.createElement("article", { className: "nt-team-doc nt-team-" + tone }, tone === "solo" ? /* @__PURE__ */ React.createElement("div", { className: "nt-team-banner" }, "\u5355\u4EBA\u7A81\u51FB\u6BCF\u8D5B\u5B63\u6362 Boss\uFF0C\u5C5E\u6027\u548C\u5F31\u70B9\u5FC5\u987B\u6309\u5F53\u5B63\u516C\u544A\u6838\u5BF9\uFF1B\u672C\u9875\u662F\u5F53\u524D\u6280\u80FD\u91CC\u7684\u8D5B\u5B63\u8BB0\u5F55\uFF0C\u4E0D\u4FDD\u8BC1\u4ECD\u7136\u6709\u6548\u3002") : null, (doc.blocks || []).length ? (doc.blocks || []).map((block, index) => /* @__PURE__ */ React.createElement(Block, { key: index, block })) : /* @__PURE__ */ React.createElement("pre", { className: "nt-raw" }, doc.raw || "\u6682\u65E0\u5185\u5BB9"), /* @__PURE__ */ React.createElement("footer", { className: "nt-team-foot" }, "\u6765\u6E90 ", /* @__PURE__ */ React.createElement("span", { className: "nt-mono" }, doc.source), doc.updated ? /* @__PURE__ */ React.createElement("span", null, " \xB7 \u6587\u4EF6\u66F4\u65B0 ", doc.updated.slice(0, 16).replace("T", " ")) : null));
}
function Teams({ data, loading, error, onRetry }) {
  const [tab, setTab] = useState("interception");
  if (loading && !data) {
    return /* @__PURE__ */ React.createElement("div", { className: "nt-content" }, /* @__PURE__ */ React.createElement("div", { className: "nt-detail-skeleton" }, /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-line" }), /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-line short" }), /* @__PURE__ */ React.createElement("div", { className: "nt-skeleton-line" })));
  }
  if (error && !data) {
    return /* @__PURE__ */ React.createElement("div", { className: "nt-content" }, /* @__PURE__ */ React.createElement("div", { className: "nt-error-card" }, /* @__PURE__ */ React.createElement("div", { className: "nt-error-title" }, "\u914D\u961F\u53C2\u8003\u52A0\u8F7D\u5931\u8D25"), /* @__PURE__ */ React.createElement("pre", { className: "nt-error-detail" }, String(error.message || error)), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-btn", onClick: onRetry }, "\u91CD\u8BD5")));
  }
  return /* @__PURE__ */ React.createElement("div", { className: "nt-content nt-teams" }, /* @__PURE__ */ React.createElement("div", { className: "nt-team-tabs", role: "tablist" }, /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      role: "tab",
      "aria-selected": tab === "interception",
      className: "nt-team-tab" + (tab === "interception" ? " is-active" : ""),
      onClick: () => setTab("interception")
    },
    "\u5F02\u5E38\u62E6\u622A"
  ), /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      role: "tab",
      "aria-selected": tab === "solo",
      className: "nt-team-tab" + (tab === "solo" ? " is-active" : ""),
      onClick: () => setTab("solo")
    },
    "\u5355\u4EBA\u7A81\u51FB"
  )), tab === "interception" ? /* @__PURE__ */ React.createElement(TeamDoc, { doc: data && data.interception, tone: "interception" }) : /* @__PURE__ */ React.createElement(TeamDoc, { doc: data && data.solo_raid, tone: "solo" }));
}

// nikke-tracker/dashboard/src/index.jsx
function App() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [view, setView] = useState("wall");
  const [detailName, setDetailName] = useState(null);
  const [openingName, setOpeningName] = useState(null);
  const [teams, setTeams] = useState(null);
  const [teamsLoading, setTeamsLoading] = useState(false);
  const [teamsError, setTeamsError] = useState(null);
  const [toasts, setToasts] = useState([]);
  const [rendering, setRendering] = useState(false);
  const toast = useCallback((message, tone) => {
    const id = Date.now() + Math.random();
    setToasts((previous) => [...previous, { id, message, tone: tone || "ok" }]);
    window.setTimeout(() => {
      setToasts((previous) => previous.filter((item) => item.id !== id));
    }, 3600);
  }, []);
  const loadBootstrap = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const next = await getBootstrap();
      setData(next);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, []);
  const patchCharacter = useCallback((name, patch) => {
    setData((previous) => {
      if (!previous) return previous;
      return {
        ...previous,
        characters: previous.characters.map(
          (character) => character.name === name ? { ...character, ...patch } : character
        )
      };
    });
  }, []);
  const applyPayload = useCallback((payload) => {
    setData((previous) => {
      if (!previous) return previous;
      const summary = summaryFromPayload(payload);
      const nextFavorites = payload.favorite ? Array.from(/* @__PURE__ */ new Set([...previous.favorites || [], payload.character.name])) : (previous.favorites || []).filter((item) => item !== payload.character.name);
      return {
        ...previous,
        rev: payload.rev,
        targets_rev: payload.targets_rev || previous.targets_rev,
        favorites: nextFavorites,
        counts: {
          ...previous.counts,
          favorites: nextFavorites.length,
          owned: payload.created ? (previous.counts.owned || 0) + 1 : previous.counts.owned
        },
        characters: previous.characters.map(
          (character) => character.name === payload.character.name ? { ...character, ...summary, owned: true } : character
        )
      };
    });
  }, []);
  const refreshPortrait = useCallback(async (name, notify) => {
    try {
      const result = await fetchPortrait(name);
      if (result && result.portrait && result.portrait.has_cache) {
        if (notify) toast(result.fetched ? "\u5934\u50CF\u5DF2\u8865\u4E0A" : "\u5934\u50CF\u5DF2\u5C31\u7EEA", "ok");
        patchCharacter(result.name || name, { portrait: result.portrait });
      } else if (notify && result && !result.fetched) {
        toast("\u672A\u627E\u5230\u5934\u50CF\uFF0C\u53EF\u5728\u300C\u6821\u6838\u300D\u91CC\u586B\u5199\u5934\u50CF\u540D\u79F0", "warn");
      }
      return result;
    } catch (err) {
      if (notify) toast(err.message || "\u5934\u50CF\u6293\u53D6\u5931\u8D25", "warn");
      return null;
    }
  }, [patchCharacter, toast]);
  useEffect(() => {
    loadBootstrap();
  }, [loadBootstrap]);
  const openDetail = async (name) => {
    const character = data && data.characters.find((item) => item.name === name);
    if (character && !character.owned) {
      setOpeningName(name);
      try {
        const payload = await addCharacter(name);
        toast("\u5DF2\u81EA\u52A8\u52A0\u5165\u770B\u677F", "ok");
        storeDetail(payload);
        applyPayload(payload);
        setDetailName(payload.character.name);
        refreshPortrait(payload.character.name, false);
      } catch (err) {
        toast(err.message || "\u81EA\u52A8\u52A0\u5165\u5931\u8D25", "error");
        setDetailName(name);
      } finally {
        setOpeningName(null);
      }
      return;
    }
    setDetailName(name);
    if (character && character.owned && (!character.portrait || !character.portrait.has_cache)) {
      refreshPortrait(name, false);
    }
  };
  const closeDetail = (refresh) => {
    setDetailName(null);
    if (refresh) loadBootstrap();
  };
  const toggleFavorite = async (name, next) => {
    if (!data) return;
    const current = data.favorites || [];
    const nextFavorites = next ? Array.from(/* @__PURE__ */ new Set([...current, name])) : current.filter((item) => item !== name);
    setData((previous) => ({
      ...previous,
      favorites: nextFavorites,
      characters: previous.characters.map(
        (character) => character.name === name ? { ...character, favorite: next } : character
      )
    }));
    try {
      await setFavorites(nextFavorites);
      return true;
    } catch (err) {
      setData((previous) => ({
        ...previous,
        favorites: current,
        characters: previous.characters.map(
          (character) => character.name === name ? { ...character, favorite: !next } : character
        )
      }));
      toast(err.message || "\u6536\u85CF\u5931\u8D25", "error");
      return false;
    }
  };
  const handleTargetSaved = async () => {
    await loadBootstrap();
  };
  const handlePortraitUploaded = (result) => {
    if (result && result.portrait) {
      patchCharacter(result.name || detailName, { portrait: result.portrait });
    }
  };
  const handleSaved = (payload) => {
    applyPayload(payload);
  };
  const handleAdd = async (name) => {
    const payload = await addCharacter(name);
    toast("\u5DF2\u52A0\u5165\u770B\u677F", "ok");
    storeDetail(payload);
    applyPayload(payload);
    setDetailName(payload.character.name);
    refreshPortrait(payload.character.name, false);
    return payload;
  };
  const handleRender = async () => {
    setRendering(true);
    try {
      const result = await renderNote();
      toast(
        result.ok ? result.changed ? "\u5DF2\u540C\u6B65 nikke.md" : "Markdown \u65E0\u53D8\u5316" : "\u6E32\u67D3\u5931\u8D25\uFF1A" + (result.error || ""),
        result.ok ? "ok" : "warn"
      );
      if (result.ok) loadBootstrap();
    } catch (err) {
      toast(err.message || "\u6E32\u67D3\u5931\u8D25", "error");
    } finally {
      setRendering(false);
    }
  };
  const showTeams = async () => {
    setDetailName(null);
    setView("teams");
    if (teams || teamsLoading) return;
    setTeamsLoading(true);
    setTeamsError(null);
    try {
      const next = await getTeams();
      setTeams(next);
    } catch (err) {
      setTeamsError(err);
    } finally {
      setTeamsLoading(false);
    }
  };
  const showWall = () => {
    setDetailName(null);
    setView("wall");
  };
  const isWall = view === "wall";
  const isTeams = view === "teams";
  return /* @__PURE__ */ React.createElement("div", { className: "nt-root" }, /* @__PURE__ */ React.createElement("header", { className: "nt-topbar" }, /* @__PURE__ */ React.createElement("div", { className: "nt-brand" }, /* @__PURE__ */ React.createElement("h1", null, "NIKKE \u517B\u6210"), /* @__PURE__ */ React.createElement("p", null, "\u88C5\u5907\u8BCD\u6761 \xB7 \u6D17\u6761\u5EFA\u8BAE \xB7 \u914D\u961F\u901F\u67E5")), /* @__PURE__ */ React.createElement("nav", { className: "nt-nav" }, /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      className: "nt-nav-btn" + (isWall ? " is-active" : ""),
      onClick: showWall
    },
    "\u89D2\u8272\u5899"
  ), /* @__PURE__ */ React.createElement(
    "button",
    {
      type: "button",
      className: "nt-nav-btn" + (isTeams ? " is-active" : ""),
      onClick: showTeams
    },
    "\u914D\u961F\u901F\u67E5"
  ), /* @__PURE__ */ React.createElement("button", { type: "button", className: "nt-nav-btn", onClick: loadBootstrap, disabled: loading }, loading ? "\u5237\u65B0\u4E2D\u2026" : "\u5237\u65B0"))), isWall ? /* @__PURE__ */ React.createElement(
    Wall,
    {
      data,
      loading,
      error,
      onRetry: loadBootstrap,
      onOpen: openDetail,
      openingName,
      onToggleFavorite: toggleFavorite,
      onRender: handleRender,
      rendering
    }
  ) : null, isTeams ? /* @__PURE__ */ React.createElement(Teams, { data: teams, loading: teamsLoading, error: teamsError, onRetry: showTeams }) : null, detailName ? /* @__PURE__ */ React.createElement(
    Detail,
    {
      key: detailName,
      name: detailName,
      bootstrap: data,
      onClose: closeDetail,
      onSaved: handleSaved,
      onAdd: handleAdd,
      onFetchPortrait: refreshPortrait,
      onTargetSaved: handleTargetSaved,
      onPortraitUploaded: handlePortraitUploaded,
      onToggleFavorite: toggleFavorite,
      toast
    }
  ) : null, /* @__PURE__ */ React.createElement("div", { className: "nt-toasts", "aria-live": "polite" }, toasts.map((item) => /* @__PURE__ */ React.createElement("div", { key: item.id, className: "nt-toast nt-toast-" + item.tone }, item.message))));
}
if (typeof window !== "undefined" && window.__HERMES_PLUGINS__ && typeof window.__HERMES_PLUGINS__.register === "function") {
  window.__HERMES_PLUGINS__.register("nikke-tracker", App);
}

// nikke-tracker/dashboard/src/styles.css
var styles_default = '/* NIKKE dashboard plugin \u2014 scoped styles. All selectors are nt-* to avoid\n   touching the host shell. Theme variables come from the dashboard. */\n\n.nt-root {\n  --nt-bg: var(--background, #041c1c);\n  --nt-fg: var(--midground, #ffe6cb);\n  --nt-muted: color-mix(in srgb, var(--midground, #ffe6cb) 56%, transparent);\n  --nt-border: color-mix(in srgb, var(--midground, #ffe6cb) 16%, transparent);\n  --nt-border-strong: color-mix(in srgb, var(--midground, #ffe6cb) 30%, transparent);\n  --nt-card: color-mix(in srgb, var(--midground, #ffe6cb) 5%, var(--background, #041c1c));\n  --nt-card-2: color-mix(in srgb, var(--midground, #ffe6cb) 8%, var(--background, #041c1c));\n  --nt-accent: #64d6c0;\n  --nt-danger: #ff7a6b;\n  --nt-radius: var(--radius-lg, 12px);\n  --nt-mono: var(--theme-font-mono, ui-monospace, monospace);\n  color: var(--nt-fg);\n  font-family: var(--theme-font-sans, system-ui, sans-serif);\n  background:\n    radial-gradient(900px 420px at 12% -10%, rgba(100, 214, 192, 0.08), transparent 60%),\n    radial-gradient(800px 360px at 88% 0%, rgba(181, 140, 255, 0.06), transparent 55%);\n  padding: 18px clamp(14px, 2.4vw, 32px) 56px;\n  max-width: 1520px;\n  margin: 0 auto;\n  min-height: 100%;\n  box-sizing: border-box;\n}\n\n.nt-root *,\n.nt-root *::before,\n.nt-root *::after {\n  box-sizing: border-box;\n}\n\n.nt-root button,\n.nt-root input,\n.nt-root select,\n.nt-root textarea {\n  font: inherit;\n}\n\n.nt-root button:focus-visible,\n.nt-root input:focus-visible,\n.nt-root select:focus-visible,\n.nt-root textarea:focus-visible {\n  outline: 2px solid color-mix(in srgb, var(--nt-accent) 70%, transparent);\n  outline-offset: 1px;\n}\n\n.nt-mono {\n  font-family: var(--nt-mono);\n}\n\n.nt-muted {\n  color: var(--nt-muted);\n  font-size: 11px;\n  line-height: 1.5;\n}\n\n.nt-topbar {\n  display: flex;\n  justify-content: space-between;\n  align-items: flex-end;\n  gap: 16px;\n  flex-wrap: wrap;\n  padding: 4px 0 14px;\n  border-bottom: 1px solid var(--nt-border);\n  margin-bottom: 16px;\n}\n\n.nt-brand h1 {\n  margin: 0;\n  font-size: clamp(22px, 2.4vw, 32px);\n  letter-spacing: 0.04em;\n  font-weight: 650;\n}\n\n.nt-brand p {\n  margin: 3px 0 0;\n  color: var(--nt-muted);\n  font-size: 11px;\n  letter-spacing: 0.14em;\n}\n\n.nt-nav {\n  display: flex;\n  gap: 6px;\n  flex-wrap: wrap;\n}\n\n.nt-nav-btn {\n  border: 1px solid var(--nt-border);\n  background: rgba(0, 0, 0, 0.16);\n  color: var(--nt-muted);\n  border-radius: 8px;\n  padding: 7px 12px;\n  cursor: pointer;\n  font-size: 12px;\n  letter-spacing: 0.04em;\n  transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;\n}\n\n.nt-nav-btn:hover {\n  color: var(--nt-fg);\n  border-color: var(--nt-border-strong);\n}\n\n.nt-nav-btn.is-active {\n  color: var(--nt-fg);\n  border-color: color-mix(in srgb, var(--nt-accent) 55%, transparent);\n  background: color-mix(in srgb, var(--nt-accent) 12%, transparent);\n}\n\n.nt-content {\n  padding-bottom: 20px;\n}\n\n.nt-stats {\n  display: grid;\n  grid-template-columns: repeat(4, minmax(0, 1fr));\n  gap: 10px;\n  margin: 2px 0 14px;\n}\n\n.nt-stat {\n  background: var(--nt-card);\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  padding: 11px 14px;\n  display: flex;\n  flex-direction: column;\n  gap: 2px;\n  min-width: 0;\n}\n\n.nt-stat-value {\n  font-family: var(--nt-mono);\n  font-size: clamp(20px, 2.2vw, 28px);\n  line-height: 1.1;\n  letter-spacing: -0.02em;\n}\n\n.nt-stat-value small {\n  font-size: 0.55em;\n  opacity: 0.55;\n}\n\n.nt-stat-label {\n  font-size: 10px;\n  color: var(--nt-muted);\n  letter-spacing: 0.12em;\n  white-space: nowrap;\n  overflow: hidden;\n  text-overflow: ellipsis;\n}\n\n.nt-queue {\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  background:\n    linear-gradient(120deg, color-mix(in srgb, var(--nt-accent) 10%, transparent), transparent 55%),\n    var(--nt-card);\n  padding: 13px 15px;\n  margin: 0 0 14px;\n}\n\n.nt-queue-empty {\n  display: flex;\n  gap: 14px;\n  align-items: baseline;\n  flex-wrap: wrap;\n}\n\n.nt-queue-title {\n  font-size: 13px;\n  font-weight: 600;\n  letter-spacing: 0.04em;\n}\n\n.nt-queue-head {\n  display: flex;\n  justify-content: space-between;\n  gap: 12px;\n  align-items: flex-start;\n}\n\n.nt-queue-count {\n  font-family: var(--nt-mono);\n  font-size: 11px;\n  color: var(--nt-accent);\n  border: 1px solid color-mix(in srgb, var(--nt-accent) 40%, transparent);\n  border-radius: 999px;\n  padding: 2px 8px;\n  white-space: nowrap;\n}\n\n.nt-queue-list {\n  display: grid;\n  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));\n  gap: 7px;\n  margin-top: 10px;\n}\n\n.nt-queue-item {\n  display: flex;\n  align-items: center;\n  gap: 7px;\n  background: rgba(0, 0, 0, 0.18);\n  border: 1px solid var(--nt-border);\n  border-radius: 8px;\n  padding: 7px 9px;\n  color: inherit;\n  cursor: pointer;\n  text-align: left;\n  min-width: 0;\n  transition: border-color 0.15s ease, background 0.15s ease;\n}\n\n.nt-queue-item:hover {\n  border-color: var(--nt-border-strong);\n  background: rgba(0, 0, 0, 0.26);\n}\n\n.nt-queue-rank {\n  width: 18px;\n  height: 18px;\n  border-radius: 50%;\n  background: rgba(255, 255, 255, 0.08);\n  font-family: var(--nt-mono);\n  font-size: 10px;\n  display: grid;\n  place-items: center;\n  flex: 0 0 auto;\n  color: var(--nt-muted);\n}\n\n.nt-queue-item .nt-tier {\n  font-size: 9px;\n  padding: 2px 5px;\n}\n\n.nt-queue-name {\n  flex: 1;\n  min-width: 0;\n  overflow: hidden;\n  text-overflow: ellipsis;\n  white-space: nowrap;\n  font-size: 12px;\n}\n\n.nt-queue-score {\n  font-family: var(--nt-mono);\n  font-size: 11px;\n  color: var(--nt-accent);\n  white-space: nowrap;\n}\n\n.nt-queue-arrow {\n  color: var(--nt-muted);\n  font-size: 15px;\n  line-height: 1;\n}\n\n.nt-toolbar {\n  display: flex;\n  flex-wrap: wrap;\n  gap: 8px;\n  align-items: center;\n  margin: 0 0 14px;\n}\n\n.nt-search {\n  position: relative;\n  flex: 1 1 230px;\n  min-width: 190px;\n}\n\n.nt-search .nt-input {\n  width: 100%;\n  padding-left: 30px;\n}\n\n.nt-search-icon {\n  position: absolute;\n  left: 10px;\n  top: 50%;\n  transform: translateY(-50%);\n  color: var(--nt-muted);\n  font-size: 16px;\n  pointer-events: none;\n}\n\n.nt-input {\n  background: rgba(0, 0, 0, 0.22);\n  border: 1px solid var(--nt-border);\n  border-radius: 7px;\n  color: var(--nt-fg);\n  padding: 7px 9px;\n  font-size: 12px;\n  min-height: 36px;\n  transition: border-color 0.15s ease, box-shadow 0.15s ease;\n}\n\n.nt-input::placeholder {\n  color: color-mix(in srgb, var(--nt-muted) 80%, transparent);\n}\n\n.nt-input:focus {\n  border-color: color-mix(in srgb, var(--nt-accent) 55%, transparent);\n  box-shadow: 0 0 0 2px color-mix(in srgb, var(--nt-accent) 16%, transparent);\n  outline: none;\n}\n\n.nt-select {\n  min-width: 106px;\n  cursor: pointer;\n}\n\n.nt-chips {\n  display: flex;\n  gap: 4px;\n  flex-wrap: wrap;\n}\n\n.nt-chip {\n  border: 1px solid var(--nt-border);\n  background: rgba(0, 0, 0, 0.14);\n  color: var(--nt-muted);\n  border-radius: 999px;\n  padding: 5px 9px;\n  font-size: 11px;\n  cursor: pointer;\n  transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;\n}\n\n.nt-chip:hover {\n  color: var(--nt-fg);\n  border-color: var(--nt-border-strong);\n}\n\n.nt-chip.is-active {\n  color: var(--nt-fg);\n  border-color: color-mix(in srgb, var(--nt-accent) 50%, transparent);\n  background: color-mix(in srgb, var(--nt-accent) 14%, transparent);\n}\n\n.nt-chip-count {\n  font-family: var(--nt-mono);\n  font-size: 9px;\n  opacity: 0.6;\n}\n\n.nt-check {\n  display: flex;\n  align-items: center;\n  gap: 5px;\n  font-size: 11px;\n  color: var(--nt-muted);\n  white-space: nowrap;\n  cursor: pointer;\n}\n\n.nt-check input {\n  accent-color: var(--nt-accent);\n}\n\n.nt-btn {\n  border: 1px solid color-mix(in srgb, var(--nt-accent) 45%, transparent);\n  background: color-mix(in srgb, var(--nt-accent) 16%, transparent);\n  color: var(--nt-fg);\n  border-radius: 7px;\n  padding: 7px 11px;\n  font-size: 12px;\n  cursor: pointer;\n  transition: background 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;\n}\n\n.nt-btn:hover:not(:disabled) {\n  background: color-mix(in srgb, var(--nt-accent) 24%, transparent);\n  border-color: color-mix(in srgb, var(--nt-accent) 65%, transparent);\n}\n\n.nt-btn:disabled {\n  opacity: 0.45;\n  cursor: not-allowed;\n}\n\n.nt-btn-ghost {\n  background: rgba(0, 0, 0, 0.16);\n  border-color: var(--nt-border);\n  color: var(--nt-muted);\n}\n\n.nt-btn-ghost:hover:not(:disabled) {\n  color: var(--nt-fg);\n  border-color: var(--nt-border-strong);\n  background: rgba(0, 0, 0, 0.25);\n}\n\n.nt-btn-ghost.is-fav {\n  color: #f2c14e;\n  border-color: #f2c14e66;\n}\n\n.nt-btn-danger {\n  border-color: color-mix(in srgb, var(--nt-danger) 45%, transparent);\n  color: #ffb0a6;\n  background: color-mix(in srgb, var(--nt-danger) 10%, transparent);\n}\n\n.nt-btn-danger:hover:not(:disabled) {\n  background: color-mix(in srgb, var(--nt-danger) 18%, transparent);\n  border-color: color-mix(in srgb, var(--nt-danger) 70%, transparent);\n}\n\n.nt-grid {\n  display: grid;\n  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));\n  gap: 13px;\n}\n\n.nt-card {\n  position: relative;\n  display: flex;\n  flex-direction: column;\n  background: var(--nt-card);\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  overflow: hidden;\n  cursor: pointer;\n  min-width: 0;\n  transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;\n}\n\n.nt-card:hover {\n  transform: translateY(-3px);\n  border-color: color-mix(in srgb, var(--nt-accent) 38%, var(--nt-border));\n  box-shadow: 0 14px 32px rgba(0, 0, 0, 0.38);\n}\n\n.nt-card:focus-visible {\n  outline: 2px solid color-mix(in srgb, var(--nt-accent) 70%, transparent);\n  outline-offset: 2px;\n}\n\n.nt-card-art {\n  position: relative;\n  aspect-ratio: 3 / 4;\n  overflow: hidden;\n  background: #0b0f14;\n}\n\n.nt-card-portrait {\n  width: 100%;\n  height: 100%;\n  object-fit: cover;\n  display: block;\n}\n\n.nt-card-shade {\n  position: absolute;\n  inset: 0;\n  background: linear-gradient(180deg, transparent 44%, rgba(0, 0, 0, 0.62) 100%);\n  pointer-events: none;\n}\n\n.nt-tier {\n  font-family: var(--nt-mono);\n  font-size: 10px;\n  font-weight: 700;\n  letter-spacing: 0.08em;\n  padding: 3px 6px;\n  border-radius: 5px;\n  line-height: 1;\n  display: inline-flex;\n  align-items: center;\n  white-space: nowrap;\n}\n\n.nt-card-art > .nt-tier {\n  position: absolute;\n  top: 7px;\n  right: 7px;\n  z-index: 2;\n  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.4);\n}\n\n.nt-tier-T0 {\n  background: #f2c14e;\n  color: #1a1206;\n}\n\n.nt-tier-T1 {\n  background: #b58cff;\n  color: #160b26;\n}\n\n.nt-tier-T2 {\n  background: #6fb6ff;\n  color: #06131f;\n}\n\n.nt-tier-T0-5 {\n  background: #e7b95a;\n  color: #1a1206;\n}\n\n.nt-tier-T1-5 {\n  background: #9c7be0;\n  color: #12081f;\n}\n\n.nt-tier-T3 {\n  background: #6f8fa8;\n  color: #060f16;\n}\n\n.nt-tier-T4 {\n  background: #6b7378;\n  color: #f2f4f6;\n}\n\n.nt-tier-bench {\n  background: #4a5056;\n  color: #e8eaed;\n}\n\n.nt-tier-trend {\n  font-style: normal;\n  margin-left: 2px;\n  font-size: 9px;\n  opacity: 0.9;\n}\n\n.nt-ratings {\n  display: flex;\n  flex-wrap: wrap;\n  gap: 6px;\n  align-items: center;\n  margin: 6px 0 2px;\n}\n\n.nt-rating {\n  display: inline-flex;\n  align-items: baseline;\n  gap: 4px;\n  padding: 2px 7px;\n  border-radius: 999px;\n  border: 1px solid rgba(255, 255, 255, 0.1);\n  background: rgba(255, 255, 255, 0.035);\n  font-size: 11px;\n}\n\n.nt-rating em {\n  font-style: normal;\n  color: var(--nt-muted);\n  font-size: 10px;\n}\n\n.nt-rating strong {\n  font-family: var(--nt-mono);\n  font-weight: 700;\n}\n\n.nt-rating.is-overall {\n  border-color: rgba(242, 193, 78, 0.35);\n  background: rgba(242, 193, 78, 0.09);\n}\n\n.nt-rating-trend.is-up {\n  color: #5fd08a;\n  font-weight: 700;\n}\n\n.nt-rating-trend.is-down {\n  color: #ff7a7a;\n  font-weight: 700;\n}\n\n.nt-src-link {\n  color: var(--nt-accent, #6fb6ff);\n  font-size: 11px;\n  text-decoration: none;\n}\n\n.nt-src-link:hover {\n  text-decoration: underline;\n}\n\n.nt-eval-box {\n  margin-top: 10px;\n  border: 1px solid rgba(255, 255, 255, 0.08);\n  border-radius: 10px;\n  padding: 8px 10px;\n  background: rgba(255, 255, 255, 0.025);\n}\n\n.nt-eval-box > summary {\n  cursor: pointer;\n  font-size: 12px;\n  font-weight: 600;\n  color: var(--nt-fg);\n}\n\n.nt-eval-box p {\n  margin: 8px 0 4px;\n  font-size: 12px;\n  line-height: 1.6;\n  color: var(--nt-muted);\n  white-space: pre-wrap;\n}\n\n.nt-eval-tags {\n  display: inline-flex;\n  flex-wrap: wrap;\n  gap: 4px;\n  margin-left: 8px;\n}\n\n.nt-eval-tag {\n  padding: 1px 6px;\n  border-radius: 999px;\n  background: rgba(111, 182, 255, 0.12);\n  color: #8fc6ff;\n  font-size: 10px;\n  font-weight: 500;\n}\n\n.nt-eval-skills {\n  font-size: 11px;\n  color: var(--nt-muted);\n  margin: 4px 0;\n}\n\n.nt-eval-teams {\n  display: grid;\n  gap: 6px;\n  margin-top: 6px;\n}\n\n.nt-eval-team {\n  display: grid;\n  gap: 2px;\n  padding: 6px 8px;\n  border-radius: 8px;\n  background: rgba(255, 255, 255, 0.03);\n  font-size: 11px;\n}\n\n.nt-eval-team strong {\n  color: var(--nt-fg);\n}\n\n.nt-eval-team em {\n  font-style: normal;\n  color: var(--nt-muted);\n  font-size: 10px;\n  line-height: 1.5;\n  white-space: pre-wrap;\n}\n\n.nt-star {\n  position: absolute;\n  top: 6px;\n  left: 6px;\n  z-index: 3;\n  width: 29px;\n  height: 29px;\n  border-radius: 50%;\n  border: 1px solid rgba(255, 255, 255, 0.2);\n  background: rgba(0, 0, 0, 0.4);\n  color: rgba(255, 255, 255, 0.82);\n  font-size: 15px;\n  line-height: 1;\n  display: grid;\n  place-items: center;\n  cursor: pointer;\n  backdrop-filter: blur(4px);\n  transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;\n}\n\n.nt-star:hover {\n  background: rgba(0, 0, 0, 0.6);\n}\n\n.nt-star.is-on {\n  color: #f2c14e;\n  border-color: rgba(242, 193, 78, 0.5);\n  background: rgba(0, 0, 0, 0.58);\n}\n\n.nt-ring {\n  position: absolute;\n  right: 7px;\n  bottom: 7px;\n  z-index: 2;\n  width: 48px;\n  height: 48px;\n  display: grid;\n  place-items: center;\n}\n\n.nt-ring svg {\n  position: absolute;\n  inset: 0;\n}\n\n.nt-ring-text {\n  position: relative;\n  font-family: var(--nt-mono);\n  font-size: 11px;\n  font-weight: 700;\n  text-shadow: 0 1px 4px #000;\n}\n\n.nt-unowned-badge {\n  position: absolute;\n  left: 7px;\n  bottom: 9px;\n  z-index: 2;\n  font-size: 10px;\n  color: rgba(255, 255, 255, 0.82);\n  background: rgba(0, 0, 0, 0.5);\n  border: 1px solid rgba(255, 255, 255, 0.2);\n  border-radius: 4px;\n  padding: 2px 5px;\n}\n\n.nt-element-dot {\n  position: absolute;\n  left: 9px;\n  bottom: 10px;\n  width: 8px;\n  height: 8px;\n  border-radius: 50%;\n  z-index: 2;\n  box-shadow: 0 0 8px currentColor;\n}\n\n.nt-card.is-unowned .nt-element-dot {\n  bottom: 10px;\n}\n\n.nt-card-body {\n  padding: 8px 9px 9px;\n  display: flex;\n  flex-direction: column;\n  gap: 2px;\n  min-width: 0;\n}\n\n.nt-card-name {\n  font-size: 13px;\n  font-weight: 600;\n  white-space: nowrap;\n  overflow: hidden;\n  text-overflow: ellipsis;\n}\n\n.nt-card-meta {\n  font-size: 10px;\n  color: var(--nt-muted);\n  white-space: nowrap;\n  overflow: hidden;\n  text-overflow: ellipsis;\n}\n\n.nt-card-foot {\n  display: flex;\n  justify-content: space-between;\n  gap: 5px;\n  align-items: center;\n  font-size: 10px;\n  color: var(--nt-muted);\n  margin-top: 1px;\n}\n\n.nt-grade {\n  border: 1px solid var(--nt-border);\n  border-radius: 3px;\n  padding: 0 4px;\n  white-space: nowrap;\n}\n\n.nt-grade-\u6BD5\u4E1A,\n.nt-grade-\u8FBE\u6807 {\n  color: #5fd08a;\n  border-color: rgba(95, 208, 138, 0.4);\n}\n\n.nt-grade-\u6210\u578B {\n  color: #64d6c0;\n  border-color: rgba(100, 214, 192, 0.4);\n}\n\n.nt-grade-\u8FC7\u6E21 {\n  color: #f2c14e;\n  border-color: rgba(242, 193, 78, 0.4);\n}\n\n.nt-affix-count {\n  font-family: var(--nt-mono);\n  white-space: nowrap;\n}\n\n.nt-card.is-unowned {\n  opacity: 0.56;\n}\n\n.nt-card.is-unowned .nt-card-portrait,\n.nt-card.is-unowned .nt-portrait-fallback {\n  filter: grayscale(0.9);\n}\n\n.nt-card.is-unowned:hover {\n  opacity: 0.82;\n}\n\n.nt-portrait-fallback {\n  display: flex;\n  align-items: center;\n  justify-content: center;\n  width: 100%;\n  height: 100%;\n  min-height: 100%;\n  overflow: hidden;\n}\n\n.nt-portrait-initial {\n  font-family: var(--theme-font-display, var(--theme-font-sans, sans-serif));\n  font-size: clamp(28px, 4vw, 54px);\n  opacity: 0.62;\n  text-shadow: 0 2px 14px rgba(0, 0, 0, 0.45);\n}\n\n.nt-skeleton {\n  pointer-events: none;\n}\n\n.nt-skeleton-art {\n  aspect-ratio: 3 / 4;\n  background: linear-gradient(90deg, rgba(255, 255, 255, 0.04), rgba(255, 255, 255, 0.1), rgba(255, 255, 255, 0.04));\n  background-size: 200% 100%;\n  animation: nt-shimmer 1.5s infinite;\n}\n\n.nt-skeleton-line {\n  height: 10px;\n  margin: 9px 10px;\n  border-radius: 4px;\n  background: linear-gradient(90deg, rgba(255, 255, 255, 0.04), rgba(255, 255, 255, 0.1), rgba(255, 255, 255, 0.04));\n  background-size: 200% 100%;\n  animation: nt-shimmer 1.5s infinite;\n}\n\n.nt-skeleton-line.short {\n  width: 55%;\n}\n\n.nt-skeleton-stat {\n  height: 62px;\n  opacity: 0.55;\n}\n\n@keyframes nt-shimmer {\n  0% { background-position: 200% 0; }\n  100% { background-position: -200% 0; }\n}\n\n.nt-error-card,\n.nt-empty {\n  border: 1px solid var(--nt-border);\n  background: var(--nt-card);\n  border-radius: var(--nt-radius);\n  padding: 20px;\n  display: flex;\n  flex-direction: column;\n  gap: 10px;\n  align-items: flex-start;\n  max-width: 640px;\n  margin: 20px auto;\n}\n\n.nt-error-title,\n.nt-empty-title {\n  font-size: 15px;\n  font-weight: 600;\n}\n\n.nt-error-detail {\n  margin: 0;\n  white-space: pre-wrap;\n  color: #ffb0a6;\n  font-family: var(--nt-mono);\n  font-size: 11px;\n  line-height: 1.5;\n  max-height: 180px;\n  overflow: auto;\n}\n\n.nt-warn-strip {\n  border: 1px solid rgba(242, 193, 78, 0.35);\n  background: rgba(242, 193, 78, 0.08);\n  color: #f2d98e;\n  border-radius: 7px;\n  padding: 7px 10px;\n  font-size: 11px;\n  margin-bottom: 12px;\n}\n\n.nt-footnote {\n  margin-top: 18px;\n  color: var(--nt-muted);\n  font-size: 10px;\n  line-height: 1.6;\n}\n\n/* detail */\n.nt-detail-top {\n  display: flex;\n  justify-content: space-between;\n  gap: 10px;\n  align-items: center;\n  margin: 2px 0 12px;\n}\n\n.nt-back {\n  border: 0;\n  background: transparent;\n  color: var(--nt-muted);\n  cursor: pointer;\n  padding: 5px 0;\n  font-size: 12px;\n}\n\n.nt-back:hover {\n  color: var(--nt-fg);\n}\n\n.nt-detail-actions {\n  display: flex;\n  gap: 6px;\n  flex-wrap: wrap;\n}\n\n.nt-hero {\n  display: grid;\n  grid-template-columns: 210px minmax(0, 1fr);\n  gap: 18px;\n  background: var(--nt-card);\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  padding: 14px;\n  margin-bottom: 13px;\n}\n\n.nt-hero-art {\n  position: relative;\n  aspect-ratio: 3 / 4;\n  border-radius: 9px;\n  overflow: hidden;\n  background: #0b0f14;\n}\n\n.nt-hero-portrait {\n  width: 100%;\n  height: 100%;\n  object-fit: cover;\n  display: block;\n}\n\n.nt-hero-info {\n  display: flex;\n  flex-direction: column;\n  gap: 7px;\n  min-width: 0;\n}\n\n.nt-hero-title {\n  display: flex;\n  align-items: center;\n  gap: 9px;\n  flex-wrap: wrap;\n}\n\n.nt-hero-title h2 {\n  margin: 0;\n  font-size: clamp(20px, 2vw, 28px);\n  letter-spacing: 0.02em;\n}\n\n.nt-role {\n  font-size: 12px;\n  color: var(--nt-muted);\n  line-height: 1.5;\n}\n\n.nt-hero-stats {\n  display: flex;\n  gap: 16px;\n  align-items: center;\n  margin-top: 2px;\n  flex-wrap: wrap;\n}\n\n.nt-hero-score {\n  flex: 0 0 auto;\n}\n\n.nt-big-ring {\n  position: relative;\n  width: 116px;\n  height: 116px;\n  display: grid;\n  place-items: center;\n}\n\n.nt-big-ring svg {\n  position: absolute;\n  inset: 0;\n}\n\n.nt-big-ring-text {\n  position: relative;\n  display: flex;\n  flex-direction: column;\n  align-items: center;\n  line-height: 1.05;\n}\n\n.nt-big-ring-text strong {\n  font-family: var(--nt-mono);\n  font-size: 24px;\n}\n\n.nt-big-ring-text span {\n  font-size: 10px;\n  color: var(--nt-muted);\n}\n\n.nt-hero-facts {\n  display: grid;\n  grid-template-columns: repeat(2, minmax(150px, 1fr));\n  gap: 7px 18px;\n  flex: 1;\n  min-width: 0;\n}\n\n.nt-hero-facts > div {\n  display: flex;\n  flex-direction: column;\n  gap: 1px;\n  min-width: 0;\n}\n\n.nt-hero-facts span {\n  font-size: 10px;\n  color: var(--nt-muted);\n  letter-spacing: 0.08em;\n}\n\n.nt-hero-facts strong {\n  font-size: 13px;\n  font-weight: 600;\n  white-space: nowrap;\n  overflow: hidden;\n  text-overflow: ellipsis;\n}\n\n.nt-hero-facts em {\n  font-size: 10px;\n  color: var(--nt-muted);\n  font-style: normal;\n}\n\n.nt-priority {\n  color: #f2c14e !important;\n  white-space: normal !important;\n  line-height: 1.45;\n}\n\n.nt-add-box {\n  border: 1px dashed var(--nt-border-strong);\n  border-radius: 9px;\n  padding: 11px 12px;\n  background: rgba(0, 0, 0, 0.14);\n  display: flex;\n  flex-direction: column;\n  gap: 9px;\n  align-items: flex-start;\n}\n\n.nt-add-box p {\n  margin: 0;\n  font-size: 12px;\n  color: var(--nt-muted);\n  line-height: 1.55;\n}\n\n.nt-target-box {\n  display: grid;\n  grid-template-columns: repeat(auto-fit, minmax(235px, 1fr));\n  gap: 4px 18px;\n  border: 1px solid var(--nt-border);\n  border-radius: 9px;\n  padding: 10px 13px;\n  margin-bottom: 13px;\n  background: rgba(0, 0, 0, 0.12);\n}\n\n.nt-target-row {\n  display: flex;\n  gap: 7px;\n  font-size: 11px;\n  line-height: 1.55;\n  min-width: 0;\n}\n\n.nt-target-row span {\n  color: var(--nt-muted);\n  flex: 0 0 88px;\n}\n\n.nt-target-row strong {\n  font-weight: 500;\n  min-width: 0;\n}\n\n.nt-req-none {\n  color: #5fd08a !important;\n}\n\n.nt-target-note {\n  grid-column: 1 / -1;\n  font-size: 10px;\n  color: var(--nt-muted);\n  border-top: 1px dashed var(--nt-border);\n  padding-top: 5px;\n  margin-top: 3px;\n  line-height: 1.5;\n}\n\n.nt-detail-grid {\n  display: grid;\n  grid-template-columns: minmax(0, 1.55fr) minmax(290px, 1fr);\n  gap: 13px;\n  align-items: start;\n}\n\n.nt-pieces {\n  display: grid;\n  grid-template-columns: repeat(2, minmax(0, 1fr));\n  gap: 11px;\n}\n\n.nt-side {\n  display: flex;\n  flex-direction: column;\n  gap: 11px;\n  min-width: 0;\n}\n\n.nt-piece,\n.nt-panel {\n  background: var(--nt-card);\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  padding: 11px;\n  min-width: 0;\n}\n\n.nt-piece-head,\n.nt-panel-head {\n  display: flex;\n  justify-content: space-between;\n  gap: 8px;\n  align-items: center;\n  margin-bottom: 8px;\n}\n\n.nt-panel-head {\n  align-items: baseline;\n}\n\n.nt-piece-head h3,\n.nt-panel-head h3 {\n  margin: 0;\n  font-size: 13px;\n  letter-spacing: 0.05em;\n  font-weight: 600;\n}\n\n.nt-level {\n  display: flex;\n  align-items: center;\n  gap: 4px;\n}\n\n.nt-level-input {\n  width: 48px;\n  min-height: 29px;\n  padding: 2px 4px;\n  text-align: center;\n  font-family: var(--nt-mono);\n  font-size: 12px;\n}\n\n.nt-icon-btn {\n  width: 27px;\n  height: 29px;\n  border-radius: 5px;\n  border: 1px solid var(--nt-border);\n  background: rgba(0, 0, 0, 0.18);\n  color: var(--nt-fg);\n  cursor: pointer;\n  font-size: 15px;\n  line-height: 1;\n}\n\n.nt-icon-btn:hover {\n  border-color: var(--nt-border-strong);\n}\n\n.nt-affix-list {\n  display: flex;\n  flex-direction: column;\n  gap: 6px;\n}\n\n.nt-affix-row {\n  display: grid;\n  grid-template-columns: minmax(100px, 1.2fr) 104px 30px minmax(64px, 0.8fr);\n  gap: 5px;\n  align-items: center;\n}\n\n.nt-affix-kind,\n.nt-value-wrap {\n  min-width: 0;\n}\n\n.nt-affix-select {\n  width: 100%;\n  min-width: 0;\n  font-size: 11px;\n  padding: 5px 5px;\n  min-height: 32px;\n}\n\n.nt-value-wrap {\n  position: relative;\n  display: flex;\n  align-items: center;\n}\n\n.nt-value-input {\n  width: 100%;\n  text-align: right;\n  padding: 5px 18px 5px 5px;\n  min-height: 32px;\n  font-family: var(--nt-mono);\n  font-size: 11px;\n}\n\n.nt-tier-select {\n  width: 100%;\n  min-width: 0;\n  min-height: 32px;\n  padding: 5px 4px;\n  font-size: 11px;\n  cursor: pointer;\n}\n\n.nt-percent {\n  position: absolute;\n  right: 5px;\n  font-size: 9px;\n  color: var(--nt-muted);\n  pointer-events: none;\n}\n\n.nt-value-wrap.is-disabled {\n  opacity: 0.4;\n}\n\n.nt-lock {\n  width: 30px;\n  height: 32px;\n  border-radius: 5px;\n  border: 1px solid var(--nt-border);\n  background: rgba(0, 0, 0, 0.18);\n  cursor: pointer;\n  font-size: 12px;\n  line-height: 1;\n  filter: grayscale(1);\n  opacity: 0.65;\n}\n\n.nt-lock.is-on {\n  filter: none;\n  opacity: 1;\n  border-color: rgba(242, 193, 78, 0.55);\n  background: rgba(242, 193, 78, 0.1);\n}\n\n.nt-affix-live {\n  display: flex;\n  align-items: center;\n  gap: 4px;\n  min-width: 0;\n  font-size: 9px;\n}\n\n.nt-tier-label {\n  font-family: var(--nt-mono);\n  font-size: 9px;\n  padding: 1px 3px;\n  border: 1px solid var(--nt-border);\n  border-radius: 3px;\n  white-space: nowrap;\n  color: var(--nt-muted);\n}\n\n.nt-tier-label.is-blue {\n  color: #6fb6ff;\n  border-color: rgba(111, 182, 255, 0.4);\n}\n\n.nt-tier-label.is-black {\n  color: #f2c14e;\n  border-color: rgba(242, 193, 78, 0.4);\n  background: rgba(242, 193, 78, 0.07);\n}\n\n.nt-quality-num {\n  font-family: var(--nt-mono);\n  color: var(--nt-muted);\n  min-width: 26px;\n  text-align: right;\n}\n\n.nt-quality-track {\n  flex: 1;\n  height: 4px;\n  background: rgba(255, 255, 255, 0.08);\n  border-radius: 2px;\n  overflow: hidden;\n  min-width: 15px;\n}\n\n.nt-quality-track > span {\n  display: block;\n  height: 100%;\n  border-radius: 2px;\n}\n\n.nt-reco {\n  color: #f2c14e;\n  border: 1px solid rgba(242, 193, 78, 0.35);\n  border-radius: 3px;\n  padding: 0 2px;\n  font-size: 8px;\n  white-space: nowrap;\n}\n\n.nt-reco-sub {\n  color: #6fb6ff;\n  border-color: rgba(111, 182, 255, 0.35);\n}\n\n.nt-inline-error {\n  margin-top: 7px;\n  color: #ffb0a6;\n  background: rgba(255, 122, 107, 0.08);\n  border: 1px solid rgba(255, 122, 107, 0.25);\n  border-radius: 5px;\n  padding: 4px 6px;\n  font-size: 10px;\n  line-height: 1.45;\n}\n\n.nt-piece-foot,\n.nt-panel-foot {\n  display: flex;\n  justify-content: space-between;\n  gap: 8px;\n  align-items: center;\n  margin-top: 9px;\n  padding-top: 7px;\n  border-top: 1px dashed var(--nt-border);\n  font-size: 10px;\n  color: var(--nt-muted);\n}\n\n.nt-piece-actions {\n  display: flex;\n  gap: 5px;\n}\n\n.nt-piece-actions .nt-btn,\n.nt-panel-foot .nt-btn {\n  padding: 5px 8px;\n  font-size: 11px;\n}\n\n.nt-actions-list {\n  display: flex;\n  flex-direction: column;\n  gap: 4px;\n}\n\n.nt-action {\n  display: flex;\n  gap: 7px;\n  font-size: 11px;\n  line-height: 1.5;\n  background: rgba(0, 0, 0, 0.13);\n  border-radius: 5px;\n  padding: 5px 7px;\n}\n\n.nt-action-index {\n  width: 16px;\n  height: 16px;\n  border-radius: 50%;\n  background: var(--nt-accent);\n  color: #062018;\n  font-family: var(--nt-mono);\n  font-size: 10px;\n  display: grid;\n  place-items: center;\n  flex: 0 0 auto;\n  margin-top: 1px;\n}\n\n.nt-piece-advice {\n  display: flex;\n  flex-direction: column;\n  gap: 4px;\n  margin-top: 9px;\n}\n\n.nt-advice-piece {\n  border: 1px solid var(--nt-border);\n  border-radius: 5px;\n  padding: 5px 7px;\n  font-size: 10px;\n}\n\n.nt-advice-piece summary {\n  display: flex;\n  gap: 5px;\n  align-items: center;\n  cursor: pointer;\n  color: var(--nt-muted);\n  line-height: 1.4;\n}\n\n.nt-advice-piece summary span:first-child {\n  color: var(--nt-fg);\n  font-weight: 600;\n}\n\n.nt-advice-score {\n  margin-left: auto;\n  font-family: var(--nt-mono);\n}\n\n.nt-advice-gap,\n.nt-advice-cost {\n  border: 1px solid var(--nt-border);\n  border-radius: 3px;\n  padding: 0 3px;\n  white-space: nowrap;\n}\n\n.nt-issue {\n  margin-top: 4px;\n  padding: 3px 5px;\n  border-left: 2px solid var(--nt-border);\n  font-size: 10px;\n  line-height: 1.45;\n}\n\n.nt-issue-error {\n  border-left-color: #ff7a6b;\n  color: #ffb0a6;\n}\n\n.nt-issue-warn {\n  border-left-color: #f2c14e;\n  color: #f2d98e;\n}\n\n.nt-issue-info {\n  border-left-color: #6fb6ff;\n  color: #a8d1ff;\n}\n\n.nt-step {\n  margin-top: 3px;\n  color: var(--nt-muted);\n  font-size: 10px;\n  line-height: 1.45;\n}\n\n.nt-meta-grid {\n  display: grid;\n  grid-template-columns: repeat(3, minmax(0, 1fr));\n  gap: 7px;\n}\n\n.nt-field {\n  display: flex;\n  flex-direction: column;\n  gap: 3px;\n  font-size: 10px;\n  color: var(--nt-muted);\n  min-width: 0;\n}\n\n.nt-field-wide {\n  grid-column: 1 / -1;\n  margin-top: 7px;\n}\n\n.nt-textarea {\n  resize: vertical;\n  min-height: 46px;\n  line-height: 1.45;\n}\n\n.nt-conflict {\n  display: flex;\n  justify-content: space-between;\n  gap: 9px;\n  align-items: center;\n  background: rgba(242, 193, 78, 0.09);\n  border: 1px solid rgba(242, 193, 78, 0.38);\n  border-radius: 7px;\n  padding: 7px 9px;\n  margin-bottom: 11px;\n  font-size: 11px;\n  color: #f2d98e;\n}\n\n.nt-detail-skeleton {\n  max-width: 520px;\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  padding: 12px;\n}\n\n/* teams */\n.nt-team-tabs {\n  display: flex;\n  gap: 5px;\n  margin-bottom: 11px;\n}\n\n.nt-team-tab {\n  border: 1px solid var(--nt-border);\n  background: rgba(0, 0, 0, 0.14);\n  color: var(--nt-muted);\n  border-radius: 7px;\n  padding: 6px 11px;\n  cursor: pointer;\n  font-size: 12px;\n}\n\n.nt-team-tab.is-active {\n  color: var(--nt-fg);\n  border-color: color-mix(in srgb, var(--nt-accent) 50%, transparent);\n  background: color-mix(in srgb, var(--nt-accent) 12%, transparent);\n}\n\n.nt-team-doc {\n  background: var(--nt-card);\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  padding: 14px 16px;\n  max-width: 1120px;\n}\n\n.nt-team-banner {\n  border: 1px solid rgba(242, 193, 78, 0.35);\n  background: rgba(242, 193, 78, 0.07);\n  color: #f2d98e;\n  border-radius: 6px;\n  padding: 7px 9px;\n  font-size: 11px;\n  line-height: 1.5;\n  margin-bottom: 8px;\n}\n\n.nt-md-h2 {\n  font-size: 17px;\n  margin: 14px 0 7px;\n  letter-spacing: 0.02em;\n}\n\n.nt-md-h3 {\n  font-size: 14px;\n  margin: 12px 0 6px;\n}\n\n.nt-md-p {\n  font-size: 12px;\n  line-height: 1.65;\n  color: var(--nt-muted);\n  margin: 5px 0;\n}\n\n.nt-md-list {\n  margin: 5px 0;\n  padding-left: 18px;\n  font-size: 12px;\n  line-height: 1.6;\n  color: var(--nt-muted);\n}\n\n.nt-md-list li {\n  margin: 2px 0;\n}\n\n.nt-md-table-wrap {\n  overflow-x: auto;\n  margin: 7px 0;\n  border: 1px solid var(--nt-border);\n  border-radius: 6px;\n}\n\n.nt-md-table {\n  border-collapse: collapse;\n  width: 100%;\n  font-size: 11px;\n  line-height: 1.5;\n}\n\n.nt-md-table th,\n.nt-md-table td {\n  border-bottom: 1px solid var(--nt-border);\n  border-right: 1px solid var(--nt-border);\n  padding: 5px 7px;\n  text-align: left;\n  vertical-align: top;\n}\n\n.nt-md-table th {\n  background: rgba(255, 255, 255, 0.05);\n  font-weight: 600;\n  white-space: nowrap;\n}\n\n.nt-md-table tr:nth-child(even) td {\n  background: rgba(255, 255, 255, 0.02);\n}\n\n.nt-md-table tr:last-child td {\n  border-bottom: 0;\n}\n\n.nt-md-table th:last-child,\n.nt-md-table td:last-child {\n  border-right: 0;\n}\n\n.nt-team-foot {\n  margin-top: 12px;\n  padding-top: 7px;\n  border-top: 1px dashed var(--nt-border);\n  color: var(--nt-muted);\n  font-size: 10px;\n}\n\n.nt-raw {\n  white-space: pre-wrap;\n  font-family: var(--nt-mono);\n  font-size: 10px;\n  line-height: 1.5;\n  color: var(--nt-muted);\n  max-height: 60vh;\n  overflow: auto;\n}\n\n/* toasts */\n.nt-toasts {\n  position: fixed;\n  right: 18px;\n  bottom: 18px;\n  z-index: 1000;\n  display: flex;\n  flex-direction: column;\n  gap: 7px;\n  pointer-events: none;\n  max-width: min(380px, calc(100vw - 36px));\n}\n\n.nt-toast {\n  background: #0b1418;\n  border: 1px solid var(--nt-border);\n  border-left: 3px solid var(--nt-accent);\n  border-radius: 7px;\n  padding: 8px 11px;\n  font-size: 11px;\n  line-height: 1.5;\n  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);\n  color: var(--nt-fg);\n}\n\n.nt-toast-error {\n  border-left-color: #ff7a6b;\n}\n\n.nt-toast-warn {\n  border-left-color: #f2c14e;\n}\n\n@media (max-width: 1100px) {\n  .nt-detail-grid {\n    grid-template-columns: 1fr;\n  }\n}\n\n@media (max-width: 760px) {\n  .nt-root {\n    padding: 12px 12px 40px;\n  }\n\n  .nt-stats {\n    grid-template-columns: repeat(2, minmax(0, 1fr));\n  }\n\n  .nt-grid {\n    grid-template-columns: repeat(2, minmax(0, 1fr));\n    gap: 9px;\n  }\n\n  .nt-hero {\n    grid-template-columns: 1fr;\n  }\n\n  .nt-hero-art {\n    width: min(210px, 62vw);\n  }\n\n  .nt-hero-stats {\n    gap: 10px;\n  }\n\n  .nt-big-ring {\n    width: 102px;\n    height: 102px;\n  }\n\n  .nt-hero-facts {\n    grid-template-columns: 1fr;\n  }\n\n  .nt-pieces {\n    grid-template-columns: 1fr;\n  }\n\n  .nt-affix-row {\n    grid-template-columns: minmax(95px, 1.2fr) 76px 30px;\n    grid-template-areas:\n      "kind value lock"\n      "live live live";\n  }\n\n  .nt-affix-kind { grid-area: kind; }\n  .nt-value-wrap { grid-area: value; }\n  .nt-lock { grid-area: lock; }\n  .nt-affix-live { grid-area: live; padding-top: 1px; }\n\n  .nt-meta-grid {\n    grid-template-columns: repeat(2, minmax(0, 1fr));\n  }\n\n  .nt-toolbar {\n    gap: 6px;\n  }\n\n  .nt-search {\n    flex-basis: 100%;\n  }\n\n  .nt-toasts {\n    right: 10px;\n    bottom: 10px;\n  }\n}\n\n@media (max-width: 420px) {\n  .nt-grid {\n    gap: 7px;\n  }\n\n  .nt-card-name {\n    font-size: 12px;\n  }\n\n  .nt-card-meta {\n    font-size: 9px;\n  }\n\n  .nt-card-foot {\n    font-size: 9px;\n  }\n\n  .nt-ring {\n    width: 42px;\n    height: 42px;\n  }\n\n  .nt-ring-text {\n    font-size: 10px;\n  }\n}\n/* floating detail */\n.nt-modal-overlay {\n  position: fixed;\n  inset: 0;\n  z-index: 900;\n  display: flex;\n  align-items: flex-start;\n  justify-content: center;\n  padding: 4vh 16px;\n  overflow-y: auto;\n  background: rgba(0, 0, 0, 0.62);\n  backdrop-filter: blur(5px);\n}\n\n.nt-modal {\n  width: min(1120px, 96vw);\n  max-height: 92vh;\n  display: flex;\n  flex-direction: column;\n  overflow: hidden;\n  background: var(--nt-bg);\n  border: 1px solid var(--nt-border-strong);\n  border-radius: 14px;\n  box-shadow: 0 30px 80px rgba(0, 0, 0, 0.55);\n}\n\n.nt-modal-bar {\n  position: sticky;\n  top: 0;\n  z-index: 3;\n  display: flex;\n  justify-content: space-between;\n  align-items: center;\n  gap: 10px;\n  padding: 10px 14px;\n  border-bottom: 1px solid var(--nt-border);\n  background: color-mix(in srgb, var(--nt-bg) 88%, #000);\n}\n\n.nt-modal-title {\n  min-width: 0;\n  font-size: 13px;\n  font-weight: 600;\n  letter-spacing: 0.04em;\n  white-space: nowrap;\n  overflow: hidden;\n  text-overflow: ellipsis;\n}\n\n.nt-modal-actions {\n  display: flex;\n  gap: 6px;\n  align-items: center;\n  justify-content: flex-end;\n  flex-wrap: wrap;\n}\n\n.nt-modal-close {\n  width: 30px;\n  height: 30px;\n  border-radius: 50%;\n  border: 1px solid var(--nt-border);\n  background: rgba(0, 0, 0, 0.18);\n  color: var(--nt-fg);\n  cursor: pointer;\n  font-size: 18px;\n  line-height: 1;\n  display: grid;\n  place-items: center;\n}\n\n.nt-modal-close:hover {\n  border-color: var(--nt-border-strong);\n}\n\n.nt-modal-body {\n  min-height: 0;\n  padding: 14px;\n  overflow-y: auto;\n}\n\n.nt-modal .nt-hero {\n  margin-top: 0;\n}\n\n.nt-opening {\n  position: absolute;\n  inset: 0;\n  z-index: 4;\n  display: flex;\n  align-items: center;\n  justify-content: center;\n  background: rgba(0, 0, 0, 0.56);\n  color: #fff;\n  font-size: 12px;\n  letter-spacing: 0.1em;\n  backdrop-filter: blur(2px);\n}\n\n.nt-card.is-opening {\n  cursor: progress;\n}\n\n.nt-card.is-unowned .nt-element-dot {\n  left: 70px;\n  bottom: 12px;\n}\n\n@media (max-width: 760px) {\n  .nt-modal-overlay {\n    padding: 0;\n  }\n\n  .nt-modal {\n    width: 100%;\n    height: 100dvh;\n    max-height: 100dvh;\n    border: 0;\n    border-radius: 0;\n  }\n\n  .nt-modal-bar {\n    padding: 9px 10px;\n  }\n\n  .nt-modal-body {\n    padding: 10px;\n  }\n}\n.nt-target-head {\n  grid-column: 1 / -1;\n  display: flex;\n  justify-content: space-between;\n  align-items: center;\n  gap: 8px;\n  padding-bottom: 6px;\n  margin-bottom: 2px;\n  border-bottom: 1px dashed var(--nt-border);\n}\n\n.nt-target-title {\n  font-size: 11px;\n  font-weight: 600;\n  letter-spacing: 0.08em;\n  color: var(--nt-muted);\n}\n\n.nt-target-editor {\n  margin-bottom: 13px;\n}\n\n.nt-edit-grid {\n  display: grid;\n  grid-template-columns: 90px repeat(3, minmax(0, 1fr));\n  gap: 7px;\n  margin-bottom: 9px;\n}\n\n.nt-edit-section {\n  margin-top: 9px;\n}\n\n.nt-edit-label {\n  font-size: 10px;\n  color: var(--nt-muted);\n  letter-spacing: 0.08em;\n  margin-bottom: 5px;\n}\n\n.nt-pick-list {\n  display: flex;\n  flex-wrap: wrap;\n  gap: 4px;\n}\n\n.nt-pick {\n  border: 1px solid var(--nt-border);\n  background: rgba(0, 0, 0, 0.14);\n  color: var(--nt-muted);\n  border-radius: 999px;\n  padding: 4px 8px;\n  font-size: 10px;\n  cursor: pointer;\n}\n\n.nt-pick:hover:not(:disabled) {\n  color: var(--nt-fg);\n  border-color: var(--nt-border-strong);\n}\n\n.nt-pick.is-main {\n  color: #1a1206;\n  background: #f2c14e;\n  border-color: #f2c14e;\n}\n\n.nt-pick.is-sub {\n  color: #06131f;\n  background: #6fb6ff;\n  border-color: #6fb6ff;\n}\n\n.nt-pick:disabled {\n  opacity: 0.35;\n  cursor: not-allowed;\n}\n\n.nt-file-hidden {\n  display: none;\n}\n\n@media (max-width: 760px) {\n  .nt-edit-grid {\n    grid-template-columns: repeat(2, minmax(0, 1fr));\n  }\n}\n\n/* ---------------------------------------------------------------------------\n * v2: hide native number spinners, batched gear toolbar, inline target box\n * ------------------------------------------------------------------------- */\n.nt-root input[type="number"] {\n  appearance: textfield;\n  -moz-appearance: textfield;\n}\n\n.nt-root input[type="number"]::-webkit-outer-spin-button,\n.nt-root input[type="number"]::-webkit-inner-spin-button {\n  -webkit-appearance: none;\n  margin: 0;\n}\n\n.nt-gear {\n  display: flex;\n  flex-direction: column;\n  gap: 11px;\n  min-width: 0;\n}\n\n.nt-gear-bar {\n  display: flex;\n  align-items: center;\n  justify-content: space-between;\n  gap: 10px;\n  flex-wrap: wrap;\n  background: var(--nt-card);\n  border: 1px solid var(--nt-border);\n  border-radius: var(--nt-radius);\n  padding: 9px 12px;\n}\n\n.nt-gear-state {\n  display: flex;\n  align-items: center;\n  gap: 9px;\n  font-size: 12px;\n}\n\n.nt-gear-actions {\n  display: flex;\n  gap: 7px;\n}\n\n.nt-hero {\n  align-items: start;\n}\n\n.nt-target-box.is-inline {\n  grid-template-columns: repeat(2, minmax(0, 1fr));\n  gap: 2px 16px;\n  margin: 0;\n  padding: 9px 11px;\n  margin-top: auto;\n}\n\n.nt-target-box.is-inline .nt-target-head {\n  justify-content: flex-start;\n}\n\n.nt-target-box.is-inline .nt-target-head .nt-btn {\n  margin-left: auto;\n}\n\n.nt-target-box.is-inline .nt-target-note {\n  white-space: normal;\n  overflow: hidden;\n  display: -webkit-box;\n  -webkit-line-clamp: 2;\n  -webkit-box-orient: vertical;\n}\n\n@media (max-width: 760px) {\n  .nt-target-box.is-inline {\n    grid-template-columns: minmax(0, 1fr);\n  }\n}\n\n/* Compact character detail; colors follow the host dashboard theme. */\n.nt-modal .nt-hero {\n  grid-template-columns: 76px minmax(0, 1fr);\n  gap: 13px;\n  padding: 12px;\n  margin-bottom: 8px;\n}\n.nt-modal .nt-hero-art { width: 76px; aspect-ratio: 3 / 4; }\n.nt-modal .nt-hero-title h2 { font-size: 20px; }\n.nt-modal .nt-hero-info { gap: 5px; }\n.nt-compact-score { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; color: var(--nt-muted); font-size: 12px; }\n.nt-compact-score strong { color: var(--nt-fg); font-size: 16px; }\n.nt-target-details, .nt-advice-details { color: var(--nt-muted); font-size: 12px; }\n.nt-target-details summary, .nt-advice-details summary { cursor: pointer; padding: 4px 0; }\n.nt-target-details .nt-target-box { margin-top: 6px; background: var(--nt-card); }\n.nt-detail-content { display: flex; flex-direction: column; gap: 9px; min-width: 0; }\n.nt-meta-compact { border: 1px solid var(--nt-border); border-radius: var(--nt-radius); background: var(--nt-card); }\n.nt-meta-compact > summary { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 18px; padding: 9px 12px; cursor: pointer; color: var(--nt-muted); font-size: 12px; list-style: none; }\n.nt-meta-compact > summary::-webkit-details-marker { display: none; }\n.nt-meta-compact > summary strong { color: var(--nt-fg); margin-left: 4px; }\n.nt-meta-edit { margin-left: auto; color: var(--nt-accent); }\n.nt-meta-compact .nt-meta { border: 0; border-top: 1px solid var(--nt-border); border-radius: 0; background: transparent; }\n.nt-advice { padding: 9px 12px; border-left: 3px solid var(--nt-accent); }\n.nt-advice > .nt-panel-head { justify-content: flex-start; align-items: baseline; margin: 0; }\n.nt-advice > .nt-panel-head h3 { flex: none; }\n.nt-advice-details .nt-actions-list { margin-top: 6px; }\n.nt-gear-bar { background: transparent; border: 0; border-radius: 0; padding: 3px 0; }\n.nt-piece { padding: 9px 11px; }\n.nt-piece-head { padding-bottom: 6px; border-bottom: 1px solid var(--nt-border); }\n.nt-affix-select, .nt-tier-select, .nt-value-input, .nt-lock { background: var(--nt-card-2); color: var(--nt-fg); }\n@media (max-width: 760px) {\n  .nt-modal .nt-hero { grid-template-columns: 60px minmax(0, 1fr); }\n  .nt-modal .nt-hero-art { width: 60px; }\n}\n';

// nikke-tracker/dashboard/src/desktop-entry.jsx
var React2 = ReactNS2.default || ReactNS2;
var API_PREFIX = "/api/plugins/nikke-tracker";
var activeCtx = null;
function stripPrefix(path) {
  const text = String(path || "");
  return text.startsWith(API_PREFIX) ? text.slice(API_PREFIX.length) || "/" : text;
}
function restOptions(init) {
  const opts = {};
  if (init && init.method) opts.method = init.method;
  if (init && init.body !== void 0 && init.body !== null) {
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
    const error = new Error(err && err.message || "\u8BF7\u6C42\u5931\u8D25");
    error.status = err && (err.status !== void 0 ? err.status : err.code);
    error.body = err && (err.body !== void 0 ? err.body : err.detail);
    throw error;
  });
}
async function desktopAuthedFetch(path) {
  if (!activeCtx) throw new Error("nikke-tracker desktop context not ready");
  const rel = stripPrefix(path);
  const separator = rel.includes("?") ? "&" : "?";
  const data = await activeCtx.rest(rel + separator + "format=base64");
  const dataUrl = data && data.data_url;
  if (!dataUrl) throw new Error("\u5934\u50CF\u4E0D\u53EF\u7528");
  const comma = dataUrl.indexOf(",");
  const meta = dataUrl.slice(0, comma);
  const mimeMatch = /data:([^;,]+)/.exec(meta);
  const mime = data && data.content_type || mimeMatch && mimeMatch[1] || "image/png";
  const binary = atob(dataUrl.slice(comma + 1));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return {
    ok: true,
    blob: async () => new Blob([bytes], { type: mime })
  };
}
var desktop_entry_default = {
  id: "nikke-tracker",
  name: "NIKKE \u517B\u6210",
  register(ctx) {
    activeCtx = ctx;
    __setDesktopTransport({ fetchJSON: desktopFetchJSON, authedFetch: desktopAuthedFetch });
    const styleId = "nikke-tracker-desktop-css";
    if (typeof document !== "undefined" && !document.getElementById(styleId)) {
      const tag = document.createElement("style");
      tag.id = styleId;
      tag.textContent = styles_default;
      (document.head || document.body).appendChild(tag);
      ctx.onDispose(() => tag.remove());
    }
    ctx.registerMany([
      {
        id: "page",
        area: ROUTES_AREA,
        data: { path: "/nikke" },
        render: () => React2.createElement(
          "div",
          { style: { height: "100%", minHeight: 0, overflowY: "auto" } },
          React2.createElement(App)
        )
      },
      {
        id: "nav",
        area: SIDEBAR_NAV_AREA,
        data: { path: "/nikke", label: "NIKKE \u517B\u6210", codicon: "star" }
      }
    ]);
  }
};
export {
  desktop_entry_default as default
};
