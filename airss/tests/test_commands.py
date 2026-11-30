"""Unit tests for airss slash command handlers（分组相关）。

分组删除规则与面板 /board/groups、工具 rss_group 必须一致：
默认分组不可删，非空分组不可删（订阅的 source_group_id 没有外键约束）。
"""

import pytest
from plugins.airss.commands import RSSCommandHandlers
from plugins.airss.config import AIRSSConfig
from plugins.airss.database import Database
from plugins.airss.fetcher import RSSFetcher
from plugins.airss.models import RSSSubscription
from plugins.airss.scheduler import RSSScheduler


async def _handlers(tmp_path):
    db = Database(tmp_path / "test_commands.db")
    await db.init_db()
    config = AIRSSConfig()
    fetcher = RSSFetcher()
    scheduler = RSSScheduler(None, db, fetcher, config)
    return db, RSSCommandHandlers(db, scheduler, fetcher, config)


@pytest.mark.asyncio
async def test_rssgroup_rename(tmp_path):
    db, handlers = await _handlers(tmp_path)
    try:
        added = await handlers.cmd_rss_group("add 财经 08:00")
        assert "已添加分组" in added
        gid = (await db.get_all_groups())[-1].id

        renamed = await handlers.cmd_rss_group("rename %d 财经日报" % gid)
        assert "重命名" in renamed
        group = await db.get_group(gid)
        assert group.name == "财经日报"
        # 重命名只改名称，排期保持原样
        assert group.schedules == ["08:00"]

        missing = await handlers.cmd_rss_group("rename 999 无此分组")
        assert "未找到" in missing

        empty = await handlers.cmd_rss_group("rename %d   " % gid)
        assert "用法" in empty

        bad = await handlers.cmd_rss_group("rename abc 名称")
        assert "用法" in bad

        # 总结模型：设置 / 用 default 清除 / 非法 ID
        set_model = await handlers.cmd_rss_group("model %d gpt-4.1-mini" % gid)
        assert "gpt-4.1-mini" in set_model
        assert (await db.get_group(gid)).summary_model == "gpt-4.1-mini"

        cleared = await handlers.cmd_rss_group("model %d default" % gid)
        assert "清除" in cleared
        assert (await db.get_group(gid)).summary_model is None

        assert "未找到" in await handlers.cmd_rss_group("model 999 m")
        assert "用法" in await handlers.cmd_rss_group("model abc m")
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_rssgroup_delete_guard(tmp_path):
    db, handlers = await _handlers(tmp_path)
    try:
        await handlers.cmd_rss_group("add 待删分组")
        gid = (await db.get_all_groups())[-1].id

        await db.add_subscription(
            RSSSubscription(
                name="组内订阅",
                url="https://example.com/group-feed.xml",
                source_group_id=gid,
            )
        )
        blocked = await handlers.cmd_rss_group("del %d" % gid)
        assert "还有 1 个订阅" in blocked
        assert await db.get_group(gid) is not None

        sub = await db.get_subscription_by_url("https://example.com/group-feed.xml")
        await db.delete_subscription(sub.id)

        removed = await handlers.cmd_rss_group("del %d" % gid)
        assert "已成功删除" in removed
        assert await db.get_group(gid) is None

        # 默认分组与不存在的分组都不应被删掉
        assert "不能删除默认分组" in await handlers.cmd_rss_group("del 1")
        assert "未找到" in await handlers.cmd_rss_group("del 999")
    finally:
        await db.close()
