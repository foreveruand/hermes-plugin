// Host SDK access without bundling React.
//
// Two hosts share this module:
// - Web dashboard: the SDK lives on window.__HERMES_PLUGIN_SDK__ at load.
// - Desktop/Webapp: there is no window SDK; desktop-entry.jsx imports the
//   real React from the runtime "react" shim and injects it (plus a
//   ctx.rest-backed transport) through the setters below before register()
//   runs. Exports are live bindings, so components importing them see the
//   injected values by the time they render.

const winSDK =
  typeof window !== "undefined" ? window.__HERMES_PLUGIN_SDK__ : null;

let SDK = winSDK || null;
let React = winSDK ? winSDK.React : null;
const hooks = (winSDK && winSDK.hooks) || {};
let useState = hooks.useState || null;
let useEffect = hooks.useEffect || null;
let useMemo = hooks.useMemo || null;
let useRef = hooks.useRef || null;
let useCallback = hooks.useCallback || null;

function cn(...parts) {
  const util = SDK && SDK.utils && SDK.utils.cn;
  if (util) return util(...parts);
  return parts.filter(Boolean).join(" ");
}

let fetchJSON =
  winSDK && winSDK.fetchJSON
    ? winSDK.fetchJSON
    : () => Promise.reject(new Error("Hermes Plugin SDK transport not ready"));
let authedFetch =
  winSDK && winSDK.authedFetch
    ? winSDK.authedFetch
    : () => Promise.reject(new Error("Hermes Plugin SDK transport not ready"));

// Desktop entry point: inject the runtime React (and hooks) once at module
// load. Only the named hooks this plugin uses are read. Each hook is picked
// from whichever shape the host hands over — module namespace, its default
// export, or the __HERMES_REACT__ global the loader installs — because the
// shim's named exports and default do not always carry the same members.
function __setDesktopReact(reactModule) {
  const ns = reactModule || {};
  const def = ns.default && typeof ns.default === "object" ? ns.default : null;
  const globalReact =
    typeof globalThis !== "undefined" ? globalThis.__HERMES_REACT__ : null;
  const pick = (name) => {
    if (typeof ns[name] === "function") return ns[name];
    if (def && typeof def[name] === "function") return def[name];
    if (globalReact && typeof globalReact[name] === "function") return globalReact[name];
    if (
      globalReact &&
      globalReact.default &&
      typeof globalReact.default[name] === "function"
    ) {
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

// Desktop entry point: replace the transport with ctx.rest-backed versions
// (called from register(ctx), so the closures capture the plugin context).
function __setDesktopTransport(transport) {
  if (transport && transport.fetchJSON) fetchJSON = transport.fetchJSON;
  if (transport && transport.authedFetch) authedFetch = transport.authedFetch;
}

export {
  SDK,
  React,
  useState,
  useEffect,
  useMemo,
  useRef,
  useCallback,
  cn,
  fetchJSON,
  authedFetch,
  __setDesktopReact,
  __setDesktopTransport,
};
