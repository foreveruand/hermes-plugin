"""Jev（TypeSafe 决策模型）连接配置解析。

jev-approvals 插件已经持有 Jev 的凭据与端点：环境变量 TYPESAFE_API_KEY /
OPENROUTER_API_KEY，以及接通 `auxiliary.approval` 时 profile 配置里的
base_url。这里复用同一份配置，避免在 airss 里重复填写 key 和地址。

解析优先级（从高到低）：
  1. airss 自身 ai_config 里的显式覆盖（ai_filter_decision_*）；
  2. Hermes profile 配置 auxiliary.approval（provider 为 typesafe-jev 时）；
  3. jev-approvals 插件设置（plugins.entries.jev-approvals.settings）；
  4. 环境变量 / profile .env；
  5. 内置默认（OpenRouter 路由）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

OPENROUTER_BASE = "https://openrouter.ai/api/alpha"
TYPESAFE_BASE = "https://api.typesafe.ai/v1"
JEV_PROVIDER = "typesafe-jev"
_PLUGIN_ID = "jev-approvals"


def _host(base_url: str) -> str:
    try:
        return (urlparse(base_url or "").hostname or "").lower()
    except ValueError:
        return ""


def _is_openrouter(host: str) -> bool:
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _is_typesafe(host: str) -> bool:
    return host == "api.typesafe.ai" or host.endswith(".typesafe.ai")


def _read_config() -> Dict[str, Any]:
    try:
        from hermes_cli.config import load_config_readonly

        return load_config_readonly() or {}
    except Exception:
        return {}


def _plugin_setting(key: str) -> str:
    try:
        entries = ((_read_config().get("plugins") or {}).get("entries") or {})
        settings = (entries.get(_PLUGIN_ID) or {}).get("settings") or {}
        return str(settings.get(key) or "").strip()
    except Exception:
        return ""


def _env(name: str, profile_dir: Optional[Path] = None) -> str:
    """按 Hermes 的优先级取值：.env 优先于 shell 导出，再退回直接读文件。"""
    if not name:
        return ""
    try:
        from hermes_cli.config import get_env_value_prefer_dotenv

        value = str(get_env_value_prefer_dotenv(name) or "").strip()
        if value:
            return value
    except Exception:
        pass
    value = (os.environ.get(name) or "").strip()
    if value:
        return value
    if profile_dir:
        try:
            for line in (profile_dir / ".env").read_text(
                encoding="utf-8", errors="ignore"
            ).splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, raw = line.split("=", 1)
                if key.strip() != name:
                    continue
                return raw.strip().strip("'\"")
        except OSError:
            pass
    return ""


def _strip_decision_suffix(url: str) -> str:
    """旧配置可能带完整决策路径（/decisions、/systemone），还原成 base_url。"""
    url = (url or "").rstrip("/")
    for suffix in ("/decisions", "/systemone"):
        if url.endswith(suffix):
            return url[: -len(suffix)]
    return url


def _normalize_base_url(url: str) -> str:
    """按 host 归一化 base_url。

    已知聚合商（OpenRouter / TypeSafe 直连）的 base_url 是根地址，旧配置可能
    误填了完整决策路径，先剥掉再统一拼接；自定义 Jev 兼容端点的约定是
    base_url 就是完整决策地址，保留原路径——否则 `.../v1/systemone` 会被剥成
    `.../v1` 后直接 POST，得到 404。
    """
    url = (url or "").strip()
    if not url:
        return ""
    host = _host(url)
    if _is_openrouter(host) or _is_typesafe(host):
        return _strip_decision_suffix(url)
    return url.rstrip("/")


def resolve_jev_settings(
    ai_config: Optional[Dict[str, Any]] = None,
    profile_dir: Optional[Path] = None,
    model_override: str = "",
    base_url_override: str = "",
) -> Dict[str, str]:
    """返回 {base_url, endpoint, api_key, model, host, key_env}。

    base_url_override / model_override 来自 Hermes auxiliary.airss_filter
    （首选）；取不到再回退旧的 ai_filter_decision_* 配置与 jev-approvals。
    取不到 key 时 api_key 为空，由调用方决定是报错还是跳过。
    """
    ai_config = ai_config or {}
    cfg = _read_config()
    aux = (cfg.get("auxiliary") or {}).get("approval") or {}
    provider = str(aux.get("provider") or "").strip().lower()
    approval_wired = provider in (JEV_PROVIDER, "jev")

    base_url = _normalize_base_url(base_url_override)
    if not base_url:
        base_url = _normalize_base_url(
            str(ai_config.get("ai_filter_decision_url") or "").strip()
        )
    if not base_url and approval_wired:
        base_url = _normalize_base_url(str(aux.get("base_url") or "").strip())
    if not base_url:
        base_url = _normalize_base_url(_plugin_setting("base_url"))
    if not base_url:
        base_url = OPENROUTER_BASE

    host = _host(base_url)
    if _is_openrouter(host):
        endpoint = base_url.rstrip("/") + "/decisions"
        default_env = "OPENROUTER_API_KEY"
        default_model = "~typesafe/jev-latest"
    elif _is_typesafe(host):
        endpoint = base_url.rstrip("/") + "/systemone"
        default_env = "TYPESAFE_API_KEY"
        default_model = "jev-latest"
    else:
        # 自定义的 Jev 兼容端点：base_url 就是完整决策地址。
        endpoint = base_url
        default_env = "TYPESAFE_API_KEY"
        default_model = ""

    model = str(model_override or "").strip()
    if not model:
        model = str(ai_config.get("ai_filter_decision_model") or "").strip()
    if not model and approval_wired:
        model = str(aux.get("model") or "").strip()
    if not model:
        model = default_model

    api_key = str(ai_config.get("ai_filter_decision_key") or "").strip()
    key_env = _plugin_setting("key_env") or default_env
    if not api_key:
        api_key = _env(key_env, profile_dir)
    if not api_key and _is_openrouter(host):
        api_key = _env("OPENROUTER_API_KEY", profile_dir)
    if not api_key and (not host or _is_typesafe(host)):
        api_key = _env("TYPESAFE_API_KEY", profile_dir)

    return {
        "base_url": base_url,
        "endpoint": endpoint,
        "api_key": api_key,
        "model": model,
        "host": host,
        "key_env": key_env,
    }
