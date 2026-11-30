from __future__ import annotations

import json
from pathlib import Path

import pytest

import nikke_core as core


STRENGTH = {
    "code": 0,
    "data": [
        {
            "content_id": 1001,
            "name": "测试甲：新形态",
            "level": "SSR",
            "dm": "燃烧",
            "wq": "步枪",
            "zy": "火力型",
            "jd": "三阶",
            "tier": 1,
            "push": 2,
            "boss": 1,
            "pvp": 4,
            "change": 1,
        },
        {
            "content_id": 1002,
            "name": "测试乙",
            "level": "SR",
            "dm": "水冷",
            "wq": "机枪",
            "zy": "辅助型",
            "jd": "二阶",
            "tier": 7,
            "push": 7,
            "boss": 6,
            "pvp": 6,
            "change": 0,
        },
        {
            "content_id": 1003,
            "name": "小红帽",
            "level": "SSR",
            "dm": "铁甲",
            "wq": "狙击步枪",
            "zy": "火力型",
            "jd": "三阶",
            "tier": 3,
            "push": 3,
            "boss": 2,
            "pvp": 3,
            "change": -1,
        },
    ],
}

EVAL = {
    "content": json.dumps(
        {
            "style1": {
                "evaluationNew": {
                    "activeMode": "PVE",
                    "summary": "测试角色简评。",
                    "headerTag": "测试卡池",
                    "headerContent": "抽卡建议。",
                    "tier": 0.5,
                    "scorePush": 1,
                    "scoreSolo": 0.5,
                    "scorePvp": 2,
                    "tags": ["多面手"],
                    "modes": {
                        "PVE": {
                            "skill": {
                                "basic": ["4", "4", "4"],
                                "transition": ["7", "7", "7"],
                                "final": ["10", "10", "10"],
                            },
                            "recommendations": [
                                {"key": "collection", "name": "SR15 （高）优先"},
                                {"key": "cube", "items": [{"name": "战术巨熊魔方（补弹）"}]},
                            ],
                            "equipments": {
                                "coreAffix": "优越代码*4 攻击力*4",
                                "optionalAffix": "最大装弹数（1-2） 暴击/爆伤（越多越好）",
                                "recommendedPanel": "80%优越 + 40%攻击",
                            },
                            "teams": [
                                {
                                    "title": "测试队",
                                    "members": [{"name": "测试甲：新形态"}, {"name": "测试乙"}],
                                    "note": "仅用于测试",
                                }
                            ],
                        },
                        "PVP": {"skill": {"basic": [], "transition": [], "final": []}},
                    },
                }
            }
        },
        ensure_ascii=False,
    )
}


@pytest.fixture()
def gk(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    bundled = Path(__file__).resolve().parents[1] / "references" / "targets.json"
    targets = tmp_path / "targets.json"
    targets.write_bytes(bundled.read_bytes())
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NIKKE_DATA_DIR", str(data))
    monkeypatch.setenv("NIKKE_TARGETS_PATH", str(targets))
    monkeypatch.setenv("NIKKE_VAULT_PATH", str(vault))
    core.modules().db.invalidate_targets_cache()
    core.set_gamekee_config({})
    yield {"data": data, "targets": targets}
    core.modules().db.invalidate_targets_cache()


def test_parse_strength_maps_tiers_and_attributes():
    items = core.gamekee.parse_strength(STRENGTH)
    assert [item["name"] for item in items] == ["测试甲：新形态", "测试乙", "小红帽"]
    first = items[0]
    assert first["ratings"] == {"overall": "T0", "push": "T0.5", "boss": "T0", "pvp": "T1.5"}
    assert first["element"] == "火"
    assert first["burst"] == "III"
    assert first["weapon"] == "AR"
    assert first["trend"] == 1


def test_parse_eval_extracts_advice():
    parsed = core.gamekee.parse_eval(EVAL, content_id="1001")
    assert parsed is not None
    assert parsed["mode"] == "PVE"
    assert parsed["skills_target"] == [10, 10, 10]
    assert parsed["collection"] == "SR15"
    assert parsed["cube"] == "战术巨熊魔方（补弹）"
    assert parsed["affix_main"] == ["优越代码伤害", "攻击力"]
    assert parsed["affix_targets"] == {"优越代码伤害": 4, "攻击力": 4}
    assert parsed["affix_sub"] == ["最大装弹数", "暴击率", "暴击伤害"]
    assert parsed["panel"] == "80%优越 + 40%攻击"
    assert parsed["teams"][0]["title"] == "测试队"


def test_parse_affix_spec_handles_counts_and_ranges():
    main, counts = core.gamekee.parse_affix_spec("优越代码*4 攻击力*4")
    assert main == ["优越代码伤害", "攻击力"]
    assert counts == {"优越代码伤害": 4, "攻击力": 4}
    main, counts = core.gamekee.parse_affix_spec("最大装弹数（1-2） 暴击/爆伤（越多越好）")
    assert main == ["最大装弹数", "暴击率", "暴击伤害"]
    assert counts["最大装弹数"] == 2
    assert core.gamekee.parse_affix_spec("无需装弹 优先保证8词条") == ([], {})


def test_merge_adds_all_and_keeps_legacy_advice(gk):
    core.modules().db.invalidate_targets_cache()
    doc = core.modules().db.load_targets()
    red = core.modules().db.resolve_target("小红帽", doc)
    before_skills = list(red["skills"])
    before_cube = red["cube"]

    changed, added, queue, updated = core._merge_ratings(
        doc, core.gamekee.parse_strength(STRENGTH), core.gamekee_config(), "2026-11-28"
    )
    assert changed is True
    assert "测试甲：新形态" in added
    assert "测试乙" in added  # all board entries are added to the wall
    assert "小红帽" not in added
    # T0/T0.5 new entries queue an evaluation; T3/仓管 do not.
    assert "1001" in queue
    assert "1002" not in queue
    red = core.modules().db.resolve_target("小红帽", doc)
    assert red["tier"] == "T1"
    assert red["ratings"]["overall"] == "T1"
    assert list(red["skills"]) == before_skills  # one-image advice untouched
    assert red["cube"] == before_cube
    assert red.get("advice_status") not in ("done", "pending")


def test_merge_does_not_overwrite_manual_tier(gk):
    core.modules().db.invalidate_targets_cache()
    doc = core.modules().db.load_targets()
    red = core.modules().db.resolve_target("小红帽", doc)
    red["tier"] = "T0"
    red["tier_source"] = "manual"
    core._write_targets_doc(doc)
    core.modules().db.invalidate_targets_cache()
    doc = core.modules().db.load_targets()
    core._merge_ratings(doc, core.gamekee.parse_strength(STRENGTH), core.gamekee_config(), "2026-11-28")
    red = core.modules().db.resolve_target("小红帽", doc)
    assert red["tier"] == "T0"
    assert red["ratings"]["overall"] == "T1"


def test_apply_evaluation_writes_advice():
    target = {
        "name": "测试甲：新形态",
        "skills": [1, 1, 1],
        "affix_priority": [],
        "affix_main": [],
        "affix_sub": [],
        "affix_note": "",
        "note": "来源: GameKee 角色评测榜",
        "cube": "",
        "collectible": "",
        "advice_status": "pending",
    }
    parsed = core.gamekee.parse_eval(EVAL, content_id="1001")
    assert parsed is not None
    assert core.gamekee.apply_evaluation(target, parsed, today="2026-11-28", replace_note=True) is True
    assert target["skills"] == [10, 10, 10]
    assert target["cube"] == "战术巨熊魔方（补弹）"
    assert target["collectible"] == "SR15"
    assert target["affix_main"] == ["优越代码伤害", "攻击力"]
    assert target["advice_status"] == "done"
    assert target["guide_source"] == "gamekee"
    assert target["eval"]["source_url"].endswith("/1001?tab=pc")
    assert target["note"].startswith("来源: GameKee 评测")


def test_rate_limit_and_block_circuit(gk):
    gamekee = core.gamekee
    store = gamekee.GameKeeStore(data_dir=gk["data"], clock=lambda: 1000.0)
    store.wait_for_slot("www.gamekee.com", 8, allow_wait=False, daily_limit=100)
    with pytest.raises(gamekee.GameKeeRateLimited):
        store.wait_for_slot("www.gamekee.com", 8, allow_wait=False, daily_limit=100)
    delay = store.note_block("HTTP 567")
    assert delay == 1800
    assert store.blocked_for(now=1000.0) == 1800
    with pytest.raises(gamekee.GameKeeBlocked):
        store.wait_for_slot("www.gamekee.com", 8, allow_wait=False, daily_limit=100)


class _FakeClient:
    def __init__(self, *args, **kwargs):
        pass

    def fetch_strength(self, **kwargs):
        return core.gamekee.parse_strength(STRENGTH)

    def fetch_eval(self, content_id, **kwargs):
        return core.gamekee.parse_eval(EVAL, content_id=str(content_id))


def test_sync_runs_offline_and_drains_queue(gk, monkeypatch):
    monkeypatch.setattr(core.gamekee, "GameKeeClient", _FakeClient)
    result = core.sync_gamekee(force=True, config={"max_evals_per_run": 1})
    assert result["ok"] is True
    assert result["ratings"] == 3
    assert "测试甲：新形态" in result["added"]
    assert result["evals_done"] == 1
    ratings = json.loads((gk["data"] / "gamekee_ratings.json").read_text(encoding="utf-8"))
    assert ratings["count"] == 3
    core.modules().db.invalidate_targets_cache()
    doc = core.modules().db.load_targets()
    new = next(item for item in doc["characters"] if item["name"] == "测试甲：新形态")
    assert new["advice_status"] == "done"
    assert new["skills"] == [10, 10, 10]
    # T3 entry stays without advice.
    low = next(item for item in doc["characters"] if item["name"] == "测试乙")
    assert low["advice_status"] == "none"
    # The second run is not due.
    assert core.sync_gamekee()["skipped"] == "not_due"


def test_refresh_evaluation_updates_one_target(gk, monkeypatch):
    monkeypatch.setattr(core.gamekee, "GameKeeClient", _FakeClient)
    core.sync_gamekee(force=True, config={"max_evals_per_run": 0})
    result = core.refresh_evaluation("测试甲：新形态")
    target = result["target"]
    assert target["advice_status"] == "done"
    assert target["skills"] == [10, 10, 10]
    assert target["affix_main"] == ["优越代码伤害", "攻击力"]
    assert (gk["data"] / "gamekee_eval" / "1001.json").is_file()
