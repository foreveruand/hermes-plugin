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

        # 总结模型命令已弃用，统一走 Hermes 辅助模型。
        set_model = await handlers.cmd_rss_group("model %d gpt-4.1-mini" % gid)
        assert "弃用" in set_model
        assert (await db.get_group(gid)).summary_model is None
        assert "弃用" in await handlers.cmd_rss_group("model 999 m")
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


class _FakePlatform:
    def __init__(self, value):
        self.value = value


class _FakeSource:
    """替身：插件的命令处理器只按属性读取会话来源。"""

    def __init__(self, platform="telegram", chat_id="628000001", thread_id=""):
        self.platform = _FakePlatform(platform)
        self.chat_id = chat_id
        self.thread_id = thread_id


@pytest.mark.asyncio
async def test_rssadd_binds_calling_session(tmp_path):
    db, handlers = await _handlers(tmp_path)
    try:
        reply = await handlers.cmd_rss_add(
            "https://example.com/new-feed.xml 测试订阅",
            source=_FakeSource(chat_id="628000001"),
        )
        assert "成功添加订阅" in reply
        assert "telegram:628000001" in reply

        sub = await db.get_subscription_by_url("https://example.com/new-feed.xml")
        assert sub is not None
        assert await db.get_subscriber(sub.id, "telegram:628000001") is not None

        # 话题/子频道：UMO 带上 thread_id
        await handlers.cmd_rss_add(
            "https://example.com/thread-feed.xml 话题订阅",
            source=_FakeSource(chat_id="-100123", thread_id="42"),
        )
        thread_sub = await db.get_subscription_by_url("https://example.com/thread-feed.xml")
        assert await db.get_subscriber(thread_sub.id, "telegram:-100123:42") is not None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_rssadd_without_messaging_source_does_not_bind(tmp_path):
    db, handlers = await _handlers(tmp_path)
    try:
        # CLI 没有 source；local 平台也不是消息接收端。
        for args, source in (
            ("https://example.com/cli-feed.xml CLI 订阅", None),
            ("https://example.com/local-feed.xml 本机订阅", _FakeSource(platform="local")),
        ):
            reply = await handlers.cmd_rss_add(args, source=source)
            assert "成功添加订阅" in reply
            assert "推送接收端" not in reply

        for url in ("https://example.com/cli-feed.xml", "https://example.com/local-feed.xml"):
            sub = await db.get_subscription_by_url(url)
            assert await db.get_subscribers(sub.id) == []
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_rssadd_existing_subscription_binds_once(tmp_path):
    db, handlers = await _handlers(tmp_path)
    try:
        await handlers.cmd_rss_add("https://example.com/existing-feed.xml 已有订阅")
        sub = await db.get_subscription_by_url("https://example.com/existing-feed.xml")

        source = _FakeSource(chat_id="628000002")
        first = await handlers.cmd_rss_add(
            "https://example.com/existing-feed.xml", source=source
        )
        assert "该订阅源已存在" in first
        assert "已把当前会话绑定为推送接收端" in first
        assert await db.get_subscriber(sub.id, "telegram:628000002") is not None

        # 已绑定后重复添加只提示已存在，不重复插入
        second = await handlers.cmd_rss_add(
            "https://example.com/existing-feed.xml", source=source
        )
        assert "该订阅源已存在" in second
        assert "已把当前会话绑定" not in second
        assert len(await db.get_subscribers(sub.id)) == 1
    finally:
        await db.close()
