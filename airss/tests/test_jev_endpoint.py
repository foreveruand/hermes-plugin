"""Jev 决策端点归一化：自定义端点的完整路径不能被当成 base_url 剥掉。

直接按路径加载 jev.py，避免 airss 包初始化拉入 aiohttp/aiosqlite 等运行时依赖。
"""

import importlib.util
from pathlib import Path


def _load_jev():
    path = Path(__file__).resolve().parents[1] / "jev.py"
    spec = importlib.util.spec_from_file_location("airss_jev_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _resolve(monkeypatch, *, aux_provider="typesafe-jev", aux_base_url="",
             aux_model="", override_url="", override_model=""):
    jev = _load_jev()
    monkeypatch.setattr(jev, "_read_config", lambda: {
        "auxiliary": {"approval": {
            "provider": aux_provider,
            "base_url": aux_base_url,
            "model": aux_model,
        }},
        "plugins": {"entries": {}},
    })
    monkeypatch.setattr(jev, "_env", lambda name, profile_dir=None: "test-key")
    return jev.resolve_jev_settings(
        {},
        model_override=override_model,
        base_url_override=override_url,
    )


def test_custom_endpoint_keeps_full_decision_path(monkeypatch):
    """自定义 host 的 base_url 就是完整决策地址：复用 approval 时不能剥掉 /systemone。"""
    settings = _resolve(
        monkeypatch,
        aux_base_url="https://api.example.com/provider/v1/systemone",
        aux_model="typesafe/jev",
    )
    assert settings["host"] == "api.example.com"
    assert settings["endpoint"] == "https://api.example.com/provider/v1/systemone"
    assert settings["model"] == "typesafe/jev"


def test_custom_override_keeps_full_decision_path(monkeypatch):
    settings = _resolve(
        monkeypatch,
        aux_base_url="https://api.example.com/provider/v1/systemone",
        override_url="https://api.example.com/provider/v1/systemone",
        override_model="typesafe/jev",
    )
    assert settings["endpoint"] == "https://api.example.com/provider/v1/systemone"


def test_typesafe_full_path_is_still_normalized(monkeypatch):
    """已知聚合商仍按 base_url + /systemone 拼接，兼容旧配置里的完整路径。"""
    settings = _resolve(
        monkeypatch,
        aux_base_url="https://api.typesafe.ai/v1/systemone",
    )
    assert settings["endpoint"] == "https://api.typesafe.ai/v1/systemone"


def test_openrouter_full_path_is_still_normalized(monkeypatch):
    settings = _resolve(
        monkeypatch,
        aux_base_url="https://openrouter.ai/api/alpha/decisions",
    )
    assert settings["endpoint"] == "https://openrouter.ai/api/alpha/decisions"


if __name__ == "__main__":
    class _MonkeyPatch:
        def __init__(self):
            self._undo = []

        def setattr(self, obj, name, value):
            self._undo.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)

        def undo(self):
            for obj, name, old in reversed(self._undo):
                setattr(obj, name, old)
            self._undo.clear()

    for _test in (
        test_custom_endpoint_keeps_full_decision_path,
        test_custom_override_keeps_full_decision_path,
        test_typesafe_full_path_is_still_normalized,
        test_openrouter_full_path_is_still_normalized,
    ):
        _mp = _MonkeyPatch()
        try:
            _test(_mp)
        finally:
            _mp.undo()
        print(f"ok {_test.__name__}")
