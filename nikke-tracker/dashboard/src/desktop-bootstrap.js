// MUST be the first import of desktop-entry.jsx: ESM evaluates imports
// depth-first, and component modules run their module bodies during that
// traversal. Injecting React + hooks into sdk.js here — before index.jsx
// and its siblings are evaluated — guarantees no module body can observe
// an uninitialized React (the old entry-body injection ran too late and
// crashed on wall.jsx's module-level React.memo).
import * as ReactNS from "react";
import { __setDesktopReact } from "./sdk.js";

__setDesktopReact(ReactNS);
