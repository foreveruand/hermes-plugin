"""VibeGuard pattern building and builtin definitions."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

try:
    from . import mapping as mapping_module
except ImportError:
    import mapping as mapping_module


BUILTIN_PATTERNS: Dict[str, Dict[str, str]] = {
    "email": {
        "pattern": r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
        "flags": "i",
    },
    "china_phone": {
        "pattern": r"(?<!\d)1[3-9]\d{9}(?!\d)",
        "flags": "",
    },
    "china_id": {
        "pattern": r"(?<!\d)\d{17}[\dXx](?!\d)",
        "flags": "",
    },
    "uuid": {
        "pattern": r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}",
        "flags": "",
    },
    "ipv4": {
        "pattern": r"(?<!\d)(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)(?!\d)",
        "flags": "",
    },
    "mac": {
        "pattern": r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}",
        "flags": "i",
    },
}


@dataclass
class PatternSet:
    keywords: List[str] = field(default_factory=list)
    regex: List[re.Pattern] = field(default_factory=list)
    exclude: Set[str] = field(default_factory=set)
    entities: Optional[Any] = None


def build_pattern_set(patterns_cfg: Dict[str, Any] | None, config: Dict[str, Any] | None = None) -> PatternSet:
    raw = patterns_cfg if isinstance(patterns_cfg, dict) else {}

    keywords_list: List[str] = []
    regex_list: List[re.Pattern] = []
    exclude_set: Set[str] = set()

    for item in raw.get("keywords", []):
        if isinstance(item, dict):
            value = str(item.get("value", ""))
        elif isinstance(item, str):
            value = item
        else:
            continue
        if value:
            keywords_list.append(value)

    builtins = raw.get("builtin", ["email", "china_phone", "china_id", "ipv4"])
    if isinstance(builtins, list):
        for b_name in builtins:
            rule = BUILTIN_PATTERNS.get(str(b_name).lower())
            if rule:
                flags = re.IGNORECASE if "i" in rule.get("flags", "") else 0
                regex_list.append(re.compile(rule["pattern"], flags))

    # The category of a rule is accepted for config compatibility but ignored:
    # every regex match becomes the same opaque placeholder.
    for item in raw.get("regex", []):
        if isinstance(item, dict):
            pattern = str(item.get("pattern", ""))
            flag_str = str(item.get("flags", ""))
            flags = re.IGNORECASE if "i" in flag_str else 0
            if pattern:
                try:
                    regex_list.append(re.compile(pattern, flags))
                except re.error:
                    pass

    for ex in raw.get("exclude", []):
        if isinstance(ex, str) and ex:
            exclude_set.add(ex)

    entities = mapping_module.load(config) if config else None
    if entities is not None and keywords_list:
        # A place name beats a device name: drop every surface carrying a keyword.
        entities.set_keywords(set(keywords_list))
    return PatternSet(keywords=keywords_list, regex=regex_list, exclude=exclude_set,
                      entities=entities)
