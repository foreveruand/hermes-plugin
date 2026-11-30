"""Unit tests for AirssToolHandlers."""

import pytest
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.fetcher import RSSFetcher
from plugins.airss.scheduler import RSSScheduler
from plugins.airss.tools import AirssToolHandlers, register_all_tools


@pytest.mark.asyncio
async def test_tools_crud(tmp_path):
    db = Database(tmp_path / "test_tools.db")
    await db.init_db()

    config = AIRSSConfig()
    fetcher = RSSFetcher()
    scheduler = RSSScheduler(None, db, fetcher, config)
    handlers = AirssToolHandlers(db, scheduler, fetcher, config)

    # 1. Add subscription tool
    res_add = await handlers.handle_rss_subscription(
        action="add",
        url="https://test.com/rss.xml",
        name="Test Feed",
        interval=10,
    )
    assert res_add["success"] is True
    sub_id = res_add["subscription_id"]
    assert sub_id > 0

    # 2. List subscriptions tool
    res_list = await handlers.handle_rss_subscription(action="list")
    assert res_list["success"] is True
    assert res_list["count"] == 1

    # 3. Set config tool
    res_cfg = await handlers.handle_rss_subscription(
        action="set_config",
        subscription_id=sub_id,
        key="stop",
        value="true",
    )
    assert res_cfg["success"] is True

    # 4. Group tool
    res_group = await handlers.handle_rss_group(
        action="add",
        name="News Group",
        schedules=["09:00"],
    )
    assert res_group["success"] is True
    group_id = res_group["group_id"]

    res_groups = await handlers.handle_rss_group(action="list")
    assert res_groups["success"] is True
    assert len(res_groups["groups"]) == 2  # default (1) + new

    # 5. Subscriber tool
    res_suber = await handlers.handle_rss_subscriber(
        action="add",
        subscription_id=sub_id,
        umo="telegram:999999",
        config={"only_title": True},
    )
    assert res_suber["success"] is True

    # 6. RSSHub path tool
    res_fetch = await handlers.handle_rss_fetch(rsshub_path="/bilibili/ranking")
    assert res_fetch["success"] is True
    assert "rsshub.app/bilibili/ranking" in res_fetch["rsshub_url"]

    # 7. 分组重命名与删除规则：空名拒绝、非空分组不可删
    res_rename = await handlers.handle_rss_group(
        action="update", group_id=group_id, name="  "
    )
    assert res_rename["success"] is False
    res_rename = await handlers.handle_rss_group(
        action="update", group_id=group_id, name="Renamed Group"
    )
    assert res_rename["success"] is True
    assert (await db.get_group(group_id)).name == "Renamed Group"

    res_model = await handlers.handle_rss_group(
        action="update", group_id=group_id, summary_model=" gpt-4.1-mini "
    )
    assert res_model["success"] is True
    assert (await db.get_group(group_id)).summary_model == "gpt-4.1-mini"
    res_model_clear = await handlers.handle_rss_group(
        action="update", group_id=group_id, summary_model=""
    )
    assert res_model_clear["success"] is True
    assert (await db.get_group(group_id)).summary_model is None

    moved = await handlers.handle_rss_subscription(
        action="set_config", subscription_id=sub_id, key="source_group_id", value=group_id
    )
    assert moved["success"] is True
    res_del_busy = await handlers.handle_rss_group(action="delete", group_id=group_id)
    assert res_del_busy["success"] is False
    assert "subscription" in res_del_busy["error"]

    moved_back = await handlers.handle_rss_subscription(
        action="set_config", subscription_id=sub_id, key="source_group_id", value=1
    )
    assert moved_back["success"] is True
    res_del_missing = await handlers.handle_rss_group(action="delete", group_id=999)
    assert res_del_missing["success"] is False
    res_del_default = await handlers.handle_rss_group(action="delete", group_id=1)
    assert res_del_default["success"] is False
    res_del = await handlers.handle_rss_group(action="delete", group_id=group_id)
    assert res_del["success"] is True
    assert await db.get_group(group_id) is None

    await db.close()
