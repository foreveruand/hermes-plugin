"""GameKee rating and evaluation integration for the NIKKE dashboard.

Two upstream sources are used:

  * the tier board (``/nikke/rating/tier``) whose data comes from
    ``POST https://www.gamekee.com/v1/entry/nikke-strength-list``
  * each character's evaluation tab (``/nikke/<content_id>?tab=pc``) whose
    structured advice comes from
    ``https://api-cdn.gamekee.com/wiki2.0/pro/1253/evaluation/<content_id>/eq.json``

The CDN sits behind Tencent EdgeOne.  Requests carrying the usual ``?v=``
cache-busting query, or bursts of requests, are answered with a 567 block
page, so this module:

  * never sends the version query (the URL is enough to get current data)
  * keeps a persistent per-host rate limit and a circuit breaker
  * caches raw payloads and only rewrites files when the parsed advice differs
"""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

try:  # pragma: no cover - the module is also imported from scripts via sys.path
    from . import nikke_db as db
except ImportError:  # pragma: no cover
    import nikke_db as db  # type: ignore

STRENGTH_URL = "https://www.gamekee.com/v1/entry/nikke-strength-list"
EVAL_URL = (
    "https://api-cdn.gamekee.com/wiki2.0/pro/1253/evaluation/{content_id}/eq.json"
)
TIER_PAGE = "https://www.gamekee.com/nikke/rating/tier"
SOURCE_PAGE = "https://www.gamekee.com/nikke/{content_id}?tab=pc"
NAME_MAP_PATH = db.PLUGIN_DIR / "references" / "gamekee_names.json"
_NAME_MAP_CACHE: tuple[tuple[str, int, int], dict[str, int]] | None = None

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "game-alias": "nikke",
    "game-id": "1253",
    # The CDN rejects requests whose Referer points at a deep page but accepts
    # the site root.  This is also the value a browser sends for XHRs from the
    # SPA, so it stays realistic.
    "Referer": "https://www.gamekee.com/",
}

RATING_LABELS = {
    1: "T0",
    2: "T0.5",
    3: "T1",
    4: "T1.5",
    5: "T2",
    6: "T3",
    7: "仓管",
}
EVAL_TIER_LABELS = {
    0: "T0",
    0.5: "T0.5",
    1: "T1",
    1.5: "T1.5",
    2: "T2",
    3: "T3",
    4: "T4",
    5: "T5",
}
TIER_OPTIONS = ["T0", "T0.5", "T1", "T1.5", "T2", "T3", "T4", "仓管"]
TIER_RANK = {label: idx for idx, label in enumerate(TIER_OPTIONS)}

ELEMENT_MAP = {
    "水冷": "水",
    "燃烧": "火",
    "铁甲": "铁",
    "电击": "电",
    "风压": "风",
}
WEAPON_MAP = {
    "发射器": "RL",
    "狙击步枪": "SR",
    "步枪": "AR",
    "冲锋枪": "SMG",
    "霰弹枪": "SG",
    "机枪": "MG",
}
BURST_MAP = {"一阶": "I", "二阶": "II", "三阶": "III", "通用": ""}

AFFIX_ALIASES = {
    "优越": "优越代码伤害",
    "优越代码": "优越代码伤害",
    "优越代码伤害": "优越代码伤害",
    "攻击": "攻击力",
    "攻击力": "攻击力",
    "装弹": "最大装弹数",
    "装弹数": "最大装弹数",
    "最大装弹": "最大装弹数",
    "最大装弹数": "最大装弹数",
    "暴击": "暴击率",
    "暴击率": "暴击率",
    "暴伤": "暴击伤害",
    "爆伤": "暴击伤害",
    "暴击伤害": "暴击伤害",
    "蓄伤": "蓄力伤害",
    "蓄力伤害": "蓄力伤害",
    "蓄速": "蓄力速度",
    "蓄力速度": "蓄力速度",
    "攻速": "攻击速度",
    "攻击速度": "攻击速度",
    "防御": "防御力",
    "防御力": "防御力",
    "体力": "最大体力",
    "最大体力": "最大体力",
    "命中": "命中率",
    "命中率": "命中率",
}

DEFAULT_SYNC_CONFIG: dict[str, Any] = {    "enabled": True,
    "interval_hours": 24.0,
    # www serves the tier board; api-cdn serves evaluations.  The CDN is much
    # stricter, so it gets its own, larger gap.
    "min_request_seconds": 8.0,
    "min_eval_seconds": 30.0,
    "max_evals_per_run": 3,
    "eval_tier_max": "T2",
    "daily_request_limit": 120,
}

_BACKOFF_SECONDS = (1800, 7200, 28800, 86400)


# ---------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------
class GameKeeError(Exception):
    """Base error; the dashboard maps it to a 400/503 response."""


class GameKeeBlocked(GameKeeError):
    """The CDN/WAF refused the request; the circuit breaker is open."""

    def __init__(self, retry_after: float, message: str = ""):
        self.retry_after = max(0.0, float(retry_after))
        super().__init__(message or "GameKee 访问被拦截，已进入冷却")


class GameKeeRateLimited(GameKeeError):
    """A polite local rate limit, not an upstream block."""

    def __init__(self, retry_after: float, message: str = ""):
        self.retry_after = max(0.0, float(retry_after))
        super().__init__(message or "GameKee 请求过快，请稍后再试")


class GameKeeNotFound(GameKeeError):
    """The upstream has no such content (for example a removed evaluation)."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def iso_now(ts: float | None = None) -> str:
    moment = datetime.fromtimestamp(ts, timezone.utc) if ts is not None else datetime.now(timezone.utc)
    return moment.isoformat(timespec="seconds")


def parse_iso(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def _seconds_until(value: Any, now: float) -> float:
    stamp = parse_iso(value)
    if stamp is None:
        return 0.0
    return max(0.0, stamp.timestamp() - now)


def norm_name(text: Any) -> str:
    """Normalise a character name for matching across the two GameKee views.

    GameKee itself mixes full/half-width colons (``红莲：弑神`` vs
    ``红莲:弑神``) and the one-image guide adds decorators such as
    ``【珍藏品】``.  Everything punctuation-ish is dropped so both sides meet.
    """
    value = str(text or "").strip().lower()
    value = value.replace("：", ":").replace("（", "(").replace("）", ")")
    value = re.sub(r"\[(?:珍藏品|改称)[^\]]*\]", "", value)
    value = value.replace("珍藏品", "").replace("改称", "")
    return re.sub(r"[\s:·・\-_()\[\]【】/]+", "", value)


def load_name_map() -> dict[str, int]:
    """Curated ``一图流 custom name -> GameKee content_id`` overrides.

    The bundled one-image guide uses nicknames (``重装白雪``, ``人妻D``,
    ``坡鸦``) that do not normalise to GameKee's official names.  Keeping the
    ids in a small data file avoids piling alias heuristics into the matcher.
    """
    global _NAME_MAP_CACHE
    path = NAME_MAP_PATH
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {}
    if _NAME_MAP_CACHE is not None and _NAME_MAP_CACHE[0] == key:
        return _NAME_MAP_CACHE[1]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    out: dict[str, int] = {}
    if isinstance(raw, dict):
        for name, value in raw.items():
            try:
                out[str(name)] = int(value)
            except (TypeError, ValueError):
                continue
    _NAME_MAP_CACHE = (key, out)
    return out


def _text(value: Any, limit: int = 0) -> str:
    text = str(value or "").replace("\u200b", "").strip()
    text = re.sub(r"[ \t]+", " ", text)
    if limit and len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _collection_short(value: Any) -> str:
    text = _text(value)
    match = re.match(r"(SR\s*\d{1,2}|SSR|SR|R)\b", text, re.I)
    return match.group(1).replace(" ", "").upper() if match else text


def _dedupe(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def tier_rank(tier: Any) -> int:
    return TIER_RANK.get(str(tier or ""), len(TIER_OPTIONS))


def strength_label(value: Any) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return _text(value)
    return RATING_LABELS.get(number, "")


def eval_label(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _text(value)
    if number in EVAL_TIER_LABELS:
        return EVAL_TIER_LABELS[number]
    if number in RATING_LABELS:
        return RATING_LABELS[number]
    return str(value)


def canonical_affix(text: Any) -> str:
    value = str(text or "").strip().replace(" ", "").replace("\u3000", "")
    value = re.sub(r"[（(].*?[）)]", "", value)
    value = re.sub(r"(增加|提升|提高|\+)$", "", value)
    value = value.rstrip("%％")
    if value in AFFIX_ALIASES:
        return AFFIX_ALIASES[value]
    return db.canonical_affix(value)


def parse_affix_spec(text: Any) -> tuple[list[str], dict[str, int]]:
    """Parse ``优越代码*4 攻击力*4`` / ``最大装弹数（1-2） 暴击/爆伤``.

    Returns the canonical affix list plus per-affix target counts.  Fragments
    without a recognisable affix are ignored; callers keep the original text
    for display.
    """
    value = str(text or "").replace("×", "*").replace("＊", "*").strip()
    if not value:
        return [], {}
    affixes: list[str] = []
    counts: dict[str, int] = {}
    for raw in re.split(r"[\s、,，;；]+", value):
        part = raw.strip(" .。:：")
        if not part:
            continue
        if any(word in part for word in ("无需", "不用", "不带", "任意", "越多越好")) and not re.search(r"\d", part):
            # "暴击/爆伤（越多越好）" still names affixes; "无需装弹" does not.
            if "/" not in part and "暴" not in part:
                continue
        count = 1
        match = re.search(r"\*\s*(\d+)", part)
        if match:
            count = max(1, min(12, int(match.group(1))))
            part = re.sub(r"\*\s*\d+", "", part)
        range_match = re.search(r"[（(]\s*(\d+)\s*[-~至]\s*(\d+)", part)
        if range_match:
            count = max(1, min(12, int(range_match.group(2))))
        base = re.sub(r"[（(].*?[）)]", "", part).strip()
        for piece in base.split("/"):
            affix = canonical_affix(piece)
            if affix not in db.DEFAULT_AFFIX_SCALE:
                continue
            if affix not in affixes:
                affixes.append(affix)
            counts[affix] = max(counts.get(affix, 0), count)
    return affixes, counts


def _number_list(value: Any) -> list[int]:
    out: list[int] = []
    for item in value or []:
        try:
            number = int(float(str(item).strip()))
        except (TypeError, ValueError):
            continue
        if 1 <= number <= 10:
            out.append(number)
    return out[:3]


def _first_nonempty(*values: Any) -> list[int]:
    for value in values:
        parsed = _number_list(value)
        if parsed:
            return parsed
    return []


# ---------------------------------------------------------------------------
# persistent state / rate limiting
# ---------------------------------------------------------------------------
class GameKeeStore:
    """Owns the state, ratings cache and evaluation cache on disk."""

    STATE_FILE = "gamekee_state.json"
    RATINGS_FILE = "gamekee_ratings.json"
    EVAL_DIR = "gamekee_eval"
    SCHEDULER_LOCK = ".gamekee.lock"
    STATE_LOCK = ".gamekee_state.lock"

    def __init__(self, data_dir: Path | None = None, *, clock: Callable[[], float] = time.time):
        self.data_dir = Path(data_dir) if data_dir else db.data_dir()
        self.clock = clock
        self._lock = threading.RLock()

    # -- paths ---------------------------------------------------------
    @property
    def state_path(self) -> Path:
        return self.data_dir / self.STATE_FILE

    @property
    def ratings_path(self) -> Path:
        return self.data_dir / self.RATINGS_FILE

    @property
    def eval_dir(self) -> Path:
        return self.data_dir / self.EVAL_DIR

    def eval_path(self, content_id: Any) -> Path:
        return self.eval_dir / (re.sub(r"[^0-9A-Za-z_-]", "", str(content_id)) + ".json")

    # -- io ------------------------------------------------------------
    @staticmethod
    def _read(path: Path, default: Any) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except Exception:
            return default

    @staticmethod
    def _write(path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def load_state(self) -> dict[str, Any]:
        raw = self._read(self.state_path, {})
        if not isinstance(raw, dict):
            raw = {}
        raw.setdefault("schema_version", 1)
        raw.setdefault("last_run", "")
        raw.setdefault("last_success", "")
        raw.setdefault("next_due", "")
        raw.setdefault("last_error", "")
        raw.setdefault("blocked_until", "")
        raw.setdefault("block_reason", "")
        raw.setdefault("block_count", 0)
        raw.setdefault("pending_eval", [])
        raw.setdefault("hosts", {})
        raw.setdefault("requests", {"date": "", "count": 0})
        raw.setdefault("stats", {})
        if not isinstance(raw["pending_eval"], list):
            raw["pending_eval"] = []
        if not isinstance(raw["hosts"], dict):
            raw["hosts"] = {}
        return raw

    def save_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            self._write(self.state_path, state)

    def load_ratings(self) -> dict[str, Any]:
        raw = self._read(self.ratings_path, {})
        if not isinstance(raw, dict):
            return {"schema_version": 1, "fetched_at": "", "items": {}}
        raw.setdefault("schema_version", 1)
        raw.setdefault("fetched_at", "")
        raw.setdefault("items", {})
        if not isinstance(raw["items"], dict):
            raw["items"] = {}
        return raw

    def save_ratings(self, data: dict[str, Any]) -> None:
        with self._lock:
            self._write(self.ratings_path, data)

    def load_eval(self, content_id: Any) -> dict[str, Any] | None:
        raw = self._read(self.eval_path(content_id), None)
        return raw if isinstance(raw, dict) else None

    def save_eval(self, content_id: Any, data: dict[str, Any]) -> None:
        with self._lock:
            self._write(self.eval_path(content_id), data)

    # -- rate limit ----------------------------------------------------
    def blocked_for(self, now: float | None = None) -> float:
        state = self.load_state()
        return _seconds_until(state.get("blocked_until"), self.clock() if now is None else now)

    def next_allowed(self, host: str, gap: float, now: float | None = None) -> float:
        moment = self.clock() if now is None else now
        state = self.load_state()
        until = _seconds_until(state.get("blocked_until"), moment)
        entry = (state.get("hosts") or {}).get(host) or {}
        last = parse_iso(entry.get("last_request"))
        if last is not None:
            until = max(until, last.timestamp() + max(0.0, gap) - moment)
        return max(0.0, until)

    def wait_for_slot(
        self,
        host: str,
        gap: float,
        *,
        allow_wait: bool,
        daily_limit: int,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        with self._lock:
            state = self.load_state()
            now = self.clock()
            blocked = _seconds_until(state.get("blocked_until"), now)
            if blocked > 0:
                raise GameKeeBlocked(blocked)
            today = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
            requests = state.get("requests") or {}
            if requests.get("date") != today:
                requests = {"date": today, "count": 0}
            if daily_limit and int(requests.get("count", 0)) >= int(daily_limit):
                tomorrow = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                raise GameKeeRateLimited(max(1.0, tomorrow.timestamp() - now), "GameKee 每日请求额度已用完")
            entry = (state.get("hosts") or {}).get(host) or {}
            last = parse_iso(entry.get("last_request"))
            wait = 0.0
            if last is not None:
                wait = max(0.0, last.timestamp() + max(0.0, gap) - now)
            if wait > 0:
                if not allow_wait:
                    raise GameKeeRateLimited(wait)
                if wait > 90:
                    raise GameKeeRateLimited(wait)
                sleeper(wait)
                now = self.clock()
            # Jitter keeps repeated daily runs from lining up.
            jitter = random.uniform(0.0, 0.2) * max(0.0, gap)
            if jitter > 0.2 and allow_wait:
                sleeper(jitter)
            requests["count"] = int(requests.get("count", 0)) + 1
            state["requests"] = requests
            hosts = state.setdefault("hosts", {})
            hosts[host] = {**(hosts.get(host) or {}), "last_request": iso_now(self.clock())}
            self.save_state(state)

    def note_success(self, host: str) -> None:
        with self._lock:
            state = self.load_state()
            hosts = state.setdefault("hosts", {})
            hosts[host] = {**(hosts.get(host) or {}), "last_success": iso_now(self.clock())}
            state["blocked_until"] = ""
            state["block_reason"] = ""
            state["block_count"] = 0
            self.save_state(state)

    def note_block(self, reason: str) -> float:
        with self._lock:
            state = self.load_state()
            count = int(state.get("block_count", 0) or 0)
            delay = _BACKOFF_SECONDS[min(count, len(_BACKOFF_SECONDS) - 1)]
            until = self.clock() + delay
            state["block_count"] = count + 1
            state["blocked_until"] = iso_now(until)
            state["block_reason"] = _text(reason, 300)
            self.save_state(state)
            return delay


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------
class GameKeeClient:
    def __init__(
        self,
        store: GameKeeStore | None = None,
        *,
        config: dict[str, Any] | None = None,
        fetcher: Callable[..., tuple[bytes, dict[str, str]]] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        timeout: float = 25.0,
    ):
        self.config = {**DEFAULT_SYNC_CONFIG, **(config or {})}
        self.store = store or GameKeeStore(clock=clock)
        self.clock = clock
        self.sleeper = sleeper
        self.timeout = timeout
        self.fetcher = fetcher or self._urlopen

    @staticmethod
    def _urlopen(url: str, *, method: str, data: bytes | None, headers: dict[str, str], timeout: float):
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(6 * 1024 * 1024)
                return body, {k.lower(): v for k, v in response.headers.items()}
        except urllib.error.HTTPError as exc:
            body = exc.read(1024 * 1024) if exc.fp else b""
            return body, {"status": str(exc.code), "content-type": exc.headers.get("content-type", "")}

    def _request(
        self,
        url: str,
        *,
        host: str,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        gap: float,
        allow_wait: bool,
    ) -> bytes:
        self.store.wait_for_slot(
            host,
            gap,
            allow_wait=allow_wait,
            daily_limit=int(self.config.get("daily_request_limit") or 0),
            sleeper=self.sleeper,
        )
        headers = dict(BASE_HEADERS)
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            raw, meta = self.fetcher(url, method=method, data=payload, headers=headers, timeout=self.timeout)
        except Exception as exc:  # network errors are retried once below
            raw, meta = b"", {"error": str(exc)}
        status = str(meta.get("status") or meta.get("code") or "")
        if status in ("567", "403", "429") or _looks_blocked(raw):
            delay = self.store.note_block(f"HTTP {status or 'block'} {url}")
            raise GameKeeBlocked(delay, f"GameKee 拦截了请求（HTTP {status or 'block'}），已暂停 {int(delay // 60)} 分钟")
        if status and status.startswith("5"):
            # One polite retry for transient upstream errors.
            self.sleeper(45.0)
            raw, meta = self.fetcher(url, method=method, data=payload, headers=headers, timeout=self.timeout)
            status = str(meta.get("status") or meta.get("code") or "")
            if status in ("567", "403", "429") or _looks_blocked(raw):
                delay = self.store.note_block(f"HTTP {status} {url}")
                raise GameKeeBlocked(delay)
        if status == "404":
            raise GameKeeNotFound(f"GameKee 没有这个条目: {url}")
        if status and not status.startswith("2"):
            raise GameKeeError(f"GameKee 返回 HTTP {status}: {url}")
        self.store.note_success(host)
        return raw

    def fetch_strength(self, *, allow_wait: bool = True) -> list[dict[str, Any]]:
        host = urllib.parse.urlparse(STRENGTH_URL).hostname or "www.gamekee.com"
        raw = self._request(
            STRENGTH_URL,
            host=host,
            method="POST",
            body={},
            gap=float(self.config.get("min_request_seconds") or 8),
            allow_wait=allow_wait,
        )
        doc = _decode_json(raw)
        if isinstance(doc, dict) and doc.get("code") not in (0, "0", None):
            raise GameKeeError(
                f"GameKee 评测榜接口返回 code={doc.get('code')}: {_text(doc.get('msg'), 120)}"
            )
        return parse_strength(doc)

    def fetch_eval(self, content_id: Any, *, allow_wait: bool = True) -> dict[str, Any] | None:
        cid = str(content_id or "").strip()
        if not cid.isdigit():
            raise GameKeeError(f"无效的 GameKee content_id: {content_id!r}")
        host = urllib.parse.urlparse(EVAL_URL).hostname or "api-cdn.gamekee.com"
        try:
            raw = self._request(
                EVAL_URL.format(content_id=cid),
                host=host,
                gap=float(self.config.get("min_eval_seconds") or 30),
                allow_wait=allow_wait,
            )
        except GameKeeNotFound:
            return None
        doc = _decode_json(raw)
        if isinstance(doc, dict) and doc.get("code") not in (0, "0", None):
            raise GameKeeError(
                f"GameKee 评测接口返回 code={doc.get('code')}: {_text(doc.get('msg'), 120)}"
            )
        return parse_eval(doc, content_id=cid)


def _looks_blocked(raw: bytes) -> bool:
    if not raw:
        return False
    head = raw[:2048].lower()
    return b"edgeone" in head or b"restricted access" in head or b"security policy" in head


# ---------------------------------------------------------------------------
# parsers
# ---------------------------------------------------------------------------
def _decode_json(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw or "")
    text = text.lstrip("\ufeff").strip()
    if not text:
        return None
    return json.loads(text)


def parse_strength(raw: Any) -> list[dict[str, Any]]:
    doc = _decode_json(raw)
    items = doc.get("data") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise GameKeeError("GameKee 评测榜格式异常")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in items:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("content_id") or "").strip()
        name = _text(row.get("name"))
        if not cid.isdigit() or not name or cid in seen:
            continue
        seen.add(cid)
        ratings = {
            "overall": strength_label(row.get("tier")),
            "push": strength_label(row.get("push")),
            "boss": strength_label(row.get("boss")),
            "pvp": strength_label(row.get("pvp")),
        }
        out.append(
            {
                "content_id": int(cid),
                "name": name,
                "level": _text(row.get("level")),
                "element": ELEMENT_MAP.get(_text(row.get("dm") or row.get("attr")), _text(row.get("dm") or row.get("attr"))),
                "class": _text(row.get("zy")),
                "burst": BURST_MAP.get(_text(row.get("jd")), _text(row.get("jd"))),
                "weapon": WEAPON_MAP.get(_text(row.get("wq")), _text(row.get("wq"))),
                "company": _text(row.get("qy")),
                "squad": _text(row.get("bd")),
                "icon": _text(row.get("icon")),
                "ratings": ratings,
                "trend": int(row.get("change") or 0),
                "raw": {
                    "tier": row.get("tier"),
                    "push": row.get("push"),
                    "boss": row.get("boss"),
                    "pvp": row.get("pvp"),
                },
            }
        )
    return out


def parse_eval(raw: Any, *, content_id: str = "") -> dict[str, Any] | None:
    doc = _decode_json(raw)
    if not isinstance(doc, dict):
        return None
    inner = doc.get("content")
    if isinstance(inner, str):
        inner = _decode_json(inner)
    if not isinstance(inner, dict):
        return None
    evaluation: dict[str, Any] | None = None
    for value in inner.values():
        if isinstance(value, dict) and isinstance(value.get("evaluationNew"), dict):
            evaluation = value["evaluationNew"]
            break
    if evaluation is None:
        return None

    modes_raw = evaluation.get("modes") if isinstance(evaluation.get("modes"), dict) else {}
    modes = {str(k): _parse_mode(v) for k, v in modes_raw.items() if isinstance(v, dict)}
    active = _text(evaluation.get("activeMode"))
    # Advice is PVE-oriented by default; PVP values are often empty.
    mode_name = ""
    for candidate in ("PVE", active, "PVP"):
        if candidate and candidate in modes and _mode_has_advice(modes[candidate]):
            mode_name = candidate
            break
    if not mode_name and modes:
        mode_name = next(iter(modes))
    mode = modes.get(mode_name) or _parse_mode({})

    return {
        "content_id": content_id,
        "fetched_at": iso_now(),
        "source_url": SOURCE_PAGE.format(content_id=content_id) if content_id else "",
        "active_mode": active,
        "mode": mode_name or "PVE",
        "summary": _text(evaluation.get("summary"), 1200),
        "header_tag": _text(evaluation.get("headerTag"), 200),
        "header_content": _text(evaluation.get("headerContent"), 600),
        "tags": [_text(x, 40) for x in (evaluation.get("tags") or []) if _text(x)][:8],
        "tier": eval_label(evaluation.get("tier")),
        "scores": {
            "overall": eval_label(evaluation.get("tier")),
            "push": eval_label(evaluation.get("scorePush")),
            "boss": eval_label(evaluation.get("scoreSolo")),
            "pvp": eval_label(evaluation.get("scorePvp")),
        },
        "skills": mode.get("skills") or {},
        "skills_target": mode.get("skills_target") or [],
        "collection": mode.get("collection") or "",
        "collection_label": mode.get("collection_label") or "",
        "cube": mode.get("cube") or "",
        "cubes": mode.get("cubes") or [],
        "core_affix": mode.get("core_affix") or "",
        "optional_affix": mode.get("optional_affix") or "",
        "panel": mode.get("panel") or "",
        "affix_main": mode.get("affix_main") or [],
        "affix_targets": mode.get("affix_targets") or {},
        "affix_sub": mode.get("affix_sub") or [],
        "teams": mode.get("teams") or [],
        "modes": modes,
    }


def _mode_has_advice(mode: dict[str, Any]) -> bool:
    return bool(
        (mode.get("skills_target") or [])
        or mode.get("core_affix")
        or mode.get("cube")
        or mode.get("collection")
    )


def _parse_mode(raw: dict[str, Any]) -> dict[str, Any]:
    skill = raw.get("skill") if isinstance(raw.get("skill"), dict) else {}
    basic = _number_list(skill.get("basic"))
    transition = _number_list(skill.get("transition"))
    final = _number_list(skill.get("final"))
    skills_target = final or transition or basic

    collection = ""
    collection_label = ""
    cube = ""
    cubes: list[str] = []
    for item in raw.get("recommendations") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "")
        if key == "collection":
            collection_label = _text(item.get("name"), 80)
            collection = _collection_short(collection_label)
        elif key == "cube":
            names = [_text(entry.get("name"), 80) for entry in (item.get("items") or []) if isinstance(entry, dict)]
            cubes = [name for name in names if name]
            cube = cubes[0] if cubes else ""

    equipment = raw.get("equipments") if isinstance(raw.get("equipments"), dict) else {}
    core_affix = _text(equipment.get("coreAffix"), 300)
    optional_affix = _text(equipment.get("optionalAffix"), 300)
    panel = _text(equipment.get("recommendedPanel"), 300)
    main, counts = parse_affix_spec(core_affix)
    sub, _ = parse_affix_spec(optional_affix)

    teams: list[dict[str, Any]] = []
    for team in raw.get("teams") or []:
        if not isinstance(team, dict):
            continue
        members = [
            _text(member.get("name"), 60)
            for member in (team.get("members") or [])
            if isinstance(member, dict) and _text(member.get("name"))
        ]
        if not members:
            continue
        teams.append(
            {
                "title": _text(team.get("title"), 80),
                "members": members[:6],
                "note": _text(team.get("note"), 240),
            }
        )
        if len(teams) >= 8:
            break

    return {
        "skills": {"basic": basic, "transition": transition, "final": final},
        "skills_target": skills_target,
        "collection": collection,
        "collection_label": collection_label,
        "cube": cube,
        "cubes": cubes,
        "core_affix": core_affix,
        "optional_affix": optional_affix,
        "panel": panel,
        "affix_main": main,
        "affix_targets": counts,
        "affix_sub": [affix for affix in sub if affix not in main],
        "teams": teams,
    }


# ---------------------------------------------------------------------------
# merge helpers (pure; the dashboard owns the actual file writes)
# ---------------------------------------------------------------------------
def build_new_target(item: dict[str, Any], *, advice_pending: bool, today: str) -> dict[str, Any]:
    ratings = item.get("ratings") or {}
    overall = ratings.get("overall") or "T3"
    note = (
        f"来源: GameKee 角色评测榜 /nikke/rating/tier | 综合 {overall} | "
        f"推图 {ratings.get('push') or '—'} / Boss {ratings.get('boss') or '—'} / "
        f"PVP {ratings.get('pvp') or '—'}"
    )
    if advice_pending:
        note += " | 养成建议待抓取"
    else:
        note += " | 未自动抓取评测（T3/仓管）"
    return {
        "name": item["name"],
        "en": "",
        "aliases": [],
        "tier": overall,
        "element": item.get("element") or "",
        "class": item.get("class") or "",
        "burst": item.get("burst") or "",
        "weapon": item.get("weapon") or "",
        "role": item.get("class") or "",
        "skills": [1, 1, 1],
        "affix_priority": [],
        "affix_targets": {},
        "affix_targets_max": {},
        "cube": "",
        "collectible": "",
        "note": note,
        "affix_main": [],
        "affix_sub": [],
        "affix_note": "",
        "ratings": {**ratings, "trend": item.get("trend", 0), "content_id": item.get("content_id")},
        "rating_updated": today,
        "gamekee_content_id": item.get("content_id"),
        "gamekee_name": item.get("name", ""),
        "guide_source": "gamekee_ratings",
        "advice_status": "pending" if advice_pending else "none",
        "target_affix_count": 0,
        "no_requirement": False,
    }


def update_target_ratings(target: dict[str, Any], item: dict[str, Any], today: str) -> bool:
    """Apply the tier-board snapshot to one target; returns True when changed."""
    ratings = item.get("ratings") or {}
    previous = target.get("ratings") or {}
    payload = {
        **ratings,
        "trend": item.get("trend", 0),
        "content_id": item.get("content_id"),
        "name": item.get("name", ""),
    }
    changed = previous != payload
    was = target.get("tier")
    target["ratings"] = payload
    target["rating_updated"] = today
    target["gamekee_content_id"] = item.get("content_id")
    target["gamekee_name"] = item.get("name", "")
    if target.get("tier_source") != "manual":
        target["tier"] = ratings.get("overall") or target.get("tier")
    return changed or was != target.get("tier")


def apply_evaluation(
    target: dict[str, Any],
    parsed: dict[str, Any],
    *,
    today: str,
    replace_note: bool = False,
) -> bool:
    """Write structured advice from one evaluation page into a target entry."""
    main = list(parsed.get("affix_main") or [])
    sub = [affix for affix in (parsed.get("affix_sub") or []) if affix not in main]
    counts = dict(parsed.get("affix_targets") or {})
    priority = _dedupe([*main, *sub])
    before = {
        "skills": target.get("skills"),
        "cube": target.get("cube"),
        "collectible": target.get("collectible"),
        "affix_main": target.get("affix_main"),
        "affix_sub": target.get("affix_sub"),
        "affix_note": target.get("affix_note"),
        "affix_priority": target.get("affix_priority"),
        "advice_status": target.get("advice_status"),
    }

    skills = parsed.get("skills_target") or []
    if skills:
        target["skills"] = [int(x) for x in skills][:3]
    if parsed.get("cube"):
        target["cube"] = parsed["cube"]
    collection = parsed.get("collection") or ""
    if collection and collection not in ("无需", "不带"):
        target["collectible"] = collection
    target["affix_main"] = main
    target["affix_sub"] = sub
    target["affix_targets"] = counts
    target["affix_targets_max"] = dict(counts)
    target["affix_priority"] = priority
    panel = parsed.get("panel") or parsed.get("optional_affix") or ""
    target["affix_note"] = _text(panel, 300)
    target["target_affix_count"] = sum(counts.values()) or (8 if priority else 0)
    target["no_requirement"] = not (main or sub)
    target["advice_status"] = "done"
    target["guide_source"] = "gamekee"
    target["guide_updated"] = today
    if parsed.get("tags") and (not target.get("role") or target.get("role") == target.get("class")):
        target["role"] = " / ".join(parsed["tags"][:3])
    target["gamekee_content_id"] = parsed.get("content_id") or target.get("gamekee_content_id")
    if parsed.get("content_id"):
        target["gamekee_url"] = SOURCE_PAGE.format(content_id=parsed["content_id"])
    target["eval"] = {
        "summary": parsed.get("summary", ""),
        "header_tag": parsed.get("header_tag", ""),
        "header_content": parsed.get("header_content", ""),
        "tags": parsed.get("tags", []),
        "teams": parsed.get("teams", []),
        "mode": parsed.get("mode", "PVE"),
        "source_url": parsed.get("source_url", ""),
        "updated": today,
        "skills": parsed.get("skills") or {},
        "collection": parsed.get("collection_label", ""),
        "cube": parsed.get("cube", ""),
        "cubes": parsed.get("cubes", []),
        "core_affix": parsed.get("core_affix", ""),
        "optional_affix": parsed.get("optional_affix", ""),
        "score": parsed.get("scores") or {},
    }
    if replace_note or not target.get("note"):
        ratings = target.get("ratings") or {}
        target["note"] = (
            f"来源: GameKee 评测 /nikke/{parsed.get('content_id')} | "
            f"综合 {ratings.get('overall') or parsed.get('tier') or '—'} | "
            f"推图 {ratings.get('push') or parsed.get('scores', {}).get('push') or '—'} / "
            f"Boss {ratings.get('boss') or parsed.get('scores', {}).get('boss') or '—'} / "
            f"PVP {ratings.get('pvp') or parsed.get('scores', {}).get('pvp') or '—'}"
        )
        if parsed.get("summary"):
            target["note"] += " | " + _text(parsed["summary"], 600)

    after = {
        "skills": target.get("skills"),
        "cube": target.get("cube"),
        "collectible": target.get("collectible"),
        "affix_main": target.get("affix_main"),
        "affix_sub": target.get("affix_sub"),
        "affix_note": target.get("affix_note"),
        "affix_priority": target.get("affix_priority"),
        "advice_status": target.get("advice_status"),
    }
    return before != after


def advice_allowed(overall: str, max_tier: str) -> bool:
    return tier_rank(overall) <= tier_rank(max_tier)


def ratings_snapshot(items: list[dict[str, Any]], today: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "source": TIER_PAGE,
        "fetched_at": iso_now(),
        "updated": today,
        "count": len(items),
        "items": {str(item["content_id"]): item for item in items},
    }


__all__ = [
    "DEFAULT_SYNC_CONFIG",
    "EVAL_URL",
    "GameKeeBlocked",
    "GameKeeClient",
    "GameKeeError",
    "GameKeeNotFound",
    "GameKeeRateLimited",
    "GameKeeStore",
    "RATING_LABELS",
    "SOURCE_PAGE",
    "STRENGTH_URL",
    "TIER_OPTIONS",
    "TIER_PAGE",
    "TIER_RANK",
    "advice_allowed",
    "apply_evaluation",
    "build_new_target",
    "canonical_affix",
    "iso_now",
    "norm_name",
    "parse_affix_spec",
    "parse_eval",
    "parse_strength",
    "ratings_snapshot",
    "tier_rank",
    "update_target_ratings",
]
