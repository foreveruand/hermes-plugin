"""Unit tests for RSSFetcher."""

import pytest
from plugins.airss.fetcher import RSSFetcher
from plugins.airss.media import content_images, provider_video, http_parts


def test_rsshub_url_building():
    fetcher = RSSFetcher(rsshub_url="https://my-rsshub.test", rsshub_key="secret123")
    url = fetcher.build_rsshub_url("/bilibili/user/video/12345")
    assert url.startswith("https://my-rsshub.test/bilibili/user/video/12345?code=")
    # code should be md5 of "/bilibili/user/video/12345secret123"
    import hashlib

    expected_code = hashlib.md5("/bilibili/user/video/12345secret123".encode()).hexdigest()
    assert f"code={expected_code}" in url


def test_rsshub_url_without_key():
    fetcher = RSSFetcher(rsshub_url="https://rsshub.app")
    url = fetcher.build_rsshub_url("/github/repos/NousResearch")
    assert url == "https://rsshub.app/github/repos/NousResearch"


def test_parse_entries_and_images():
    fetcher = RSSFetcher()
    entries = [
        {
            "id": "item-1",
            "title": "Test Title",
            "content": [{"value": '<p>Hello world <img src="https://img.test/pic.png"/></p>'}],
            "link": "https://example.com/item1",
            "author": "Alice",
        }
    ]
    articles = fetcher._parse_entries(entries)
    assert len(articles) == 1
    art = articles[0]
    assert art.title == "Test Title"
    assert art.author == "Alice"
    assert art.image_urls == ["https://img.test/pic.png"]


def test_content_images_unescapes_entities_and_video_poster():
    content = (
        '<p><img src="https://img.test/a.jpg?x=1&amp;y=2" /></p>'
        '<video poster="https://img.test/p?format=jpg&amp;name=orig" '
        'src="https://video.test/v.mp4"></video>'
    )
    assert content_images(content) == [
        "https://img.test/a.jpg?x=1&y=2",
        "https://img.test/p?format=jpg&name=orig",
    ]
    assert content_images("") == []
    # 视频文件不是图片；相对地址按文章链接补全
    assert content_images('<img src="https://cdn.test/v.mp4">') == []
    assert content_images('<img src="/cover.jpg">', "https://site.test/post/1") == [
        "https://site.test/cover.jpg"
    ]


def test_provider_video_patterns():
    # viewkey 有两种写法：纯十六进制，以及带 ph 前缀的老视频
    assert provider_video(http_parts(
        "https://www.pornhub.com/view_video.php?viewkey=0badc0de"
    )) == ("https://www.pornhub.com/embed/0badc0de", None)
    assert provider_video(http_parts(
        "https://www.pornhub.com/view_video.php?viewkey=phdeadbeef"
    )) == ("https://www.pornhub.com/embed/phdeadbeef", None)
    assert provider_video(http_parts("https://youtu.be/dQw4w9WgXcQ")) == (
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
        "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
    )
    assert provider_video(http_parts("https://example.com/watch/1")) == (None, None)
    assert provider_video(http_parts("javascript:alert(1)")) == (None, None)
