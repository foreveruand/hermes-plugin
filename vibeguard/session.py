"""VibeGuard session state: fixed entity codes plus opaque placeholders.

Two kinds of masking live here:

* site/device names -> a fixed code from mapping.json (__VG_HIDDEN_S12__),
  the same everywhere and across restarts
* everything else matched by a keyword or a regex -> a session-scoped opaque
  placeholder (__VG_SECRET_<hash>__) that says nothing about the original

The placeholder is an HMAC over the original with a per-process secret, so the
same value keeps the same placeholder for the life of the process.  It never
retains the original's characters or category, which keeps a masked name from
looking like a plausible name the model could paraphrase.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from typing import Any, Dict, Optional, Tuple


class PlaceholderSession:
    """Per-conversation mapping: real <-> placeholder, plus the entity table."""

    CACHE_LIMIT = 512

    def __init__(self, prefix: str = "__VG_", secret: Optional[bytes] = None):
        self.prefix = prefix
        self.secret = secret if secret is not None else os.urandom(32)
        self.forward: Dict[str, str] = {}   # placeholder -> original
        self.reverse: Dict[str, str] = {}   # original -> placeholder
        self.entities: Any = None
        self._cache: Dict[str, Tuple[str, int]] = {}

    # ----------------------------------------------------------- placeholders
    def generate_placeholder(self, original: str) -> str:
        # The category is deliberately dropped: a placeholder like
        # __VG_COUNTY_... would leak what kind of thing was masked.
        h = hmac.new(self.secret, original.encode("utf-8"), hashlib.sha256)
        base = "%sSECRET_%s" % (self.prefix, h.hexdigest()[:12])
        candidate = base + "__"
        if candidate in self.forward and self.forward[candidate] != original:
            i = 1
            while "%s_%d__" % (base, i) in self.forward and self.forward["%s_%d__" % (base, i)] != original:
                i += 1
            candidate = "%s_%d__" % (base, i)
        return candidate

    def get_or_create(self, original: str) -> str:
        if original in self.reverse:
            return self.reverse[original]
        ph = self.generate_placeholder(original)
        self.forward[ph] = original
        self.reverse[original] = ph
        return ph

    def lookup(self, placeholder: str) -> Optional[str]:
        return self.forward.get(placeholder)

    def get_placeholder_regex(self) -> re.Pattern:
        escaped_prefix = re.escape(self.prefix)
        return re.compile(rf"{escaped_prefix}[A-Z0-9_]+_[0-9a-f]{{12}}(?:_\d+)?__")

    @property
    def has_secrets(self) -> bool:
        if self.forward:
            return True
        return bool(self.entities is not None and self.entities.count)

    # ------------------------------------------------------------------ cache
    def cache_key(self, text: str) -> str:
        return hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()

    def cache_get(self, text: str) -> Optional[Tuple[str, int]]:
        return self._cache.get(self.cache_key(text))

    def cache_put(self, text: str, masked: str, count: int) -> None:
        if len(self._cache) > self.CACHE_LIMIT:
            self._cache.clear()
        self._cache[self.cache_key(text)] = (masked, count)

    def cache_clear(self) -> None:
        self._cache.clear()
