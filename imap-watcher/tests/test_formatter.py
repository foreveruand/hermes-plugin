from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from formatter import build_notification


def _email(content_type: str, body: str) -> bytes:
    return f"Content-Type: {content_type}; charset=utf-8\r\n\r\n{body}".encode("utf-8")


def test_plain_text_is_escaped_and_rich_table_is_present():
    result = build_notification(
        "Demo | Mail", "INBOX", "Sender <user@example.com>", "A < B", "now",
        _email("text/plain", '<script>alert("x")</script> & goodbye'),
    )
    assert "| --- | --- |" in result
    assert "Demo \\| Mail" in result
    assert "&lt;script&gt;" in result and "<script>" not in result
    assert "摘要" not in result and "blockquote" not in result


def test_html_keeps_safe_links_and_emphasis_and_skips_hidden_content():
    result = build_notification(
        "Demo", "INBOX", "user@example.com", "HTML", "now",
        _email("text/html", '<div style="DISPLAY:none !important">hidden <b>child</b></div>'
               '<div aria-hidden="true">hidden too</div><p>Hello <strong>friend</strong>. '
               '<a href="https://example.com/path?a=1&amp;b=2">visit</a></p>'
               '<a href="javascript:alert(1)">unsafe link</a><script>secret</script>'),
    )
    assert "**friend**" in result
    assert "[visit](https://example.com/path?a=1&b=2)" in result
    assert "unsafe link" in result and "javascript:" not in result
    assert "hidden" not in result and "secret" not in result


def test_marketing_padding_is_removed_without_removing_emoji_joiners():
    padding = "&zwnj;&nbsp;" * 250
    result = build_notification(
        "Demo", "INBOX", "user@example.com", "Marketing", "now",
        _email("text/html", f'<span style="display:none">preview{padding}</span>'
               f'<div>{padding}</div><p>Hello 👩‍💻</p>'),
    )
    assert "preview" not in result
    assert "\u200c" not in result
    assert "👩‍💻" in result
    assert "\n\n\n" not in result


def test_html_paragraphs_stay_separate_with_long_tracking_links():
    url = "https://example.com/" + "a" * 1400
    html = "".join(f'<p>Paragraph {i}: <a href="{url}">link</a></p>' for i in range(14))
    result = build_notification("Demo", "INBOX", "user@example.com", "HTML", "now",
                                _email("text/html", html))

    assert len(result) > 8000
    assert result.count(url) == 14
    assert ")\n\nParagraph 1:" in result
    assert "<details" not in result and "blockquote" not in result


def test_html_line_breaks_stay_within_their_paragraph():
    result = build_notification("Demo", "INBOX", "user@example.com", "HTML", "now",
                                _email("text/html", "<p>first<br>second</p><p>third</p>"))
    assert "first\nsecond\n\nthird" in result


def test_multipart_prefers_html_and_ignores_attachments():
    raw = (
        b"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=example\r\n\r\n"
        b"--example\r\nContent-Type: multipart/alternative; boundary=alt\r\n\r\n"
        b"--alt\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nplain alternative\r\n"
        b"--alt\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<b>HTML alternative</b>\r\n"
        b"--alt--\r\n--example\r\nContent-Type: text/plain; name=note.txt\r\n"
        b"Content-Disposition: attachment; filename=note.txt\r\n\r\nattachment content\r\n"
        b"--example--\r\n"
    )
    result = build_notification("Demo", "INBOX", "user@example.com", "Mixed", "now", raw)
    assert "**HTML alternative**" in result
    assert "plain alternative" not in result and "attachment content" not in result


def test_verification_code_empty_body_and_long_body():
    labeled = build_notification("Demo", "INBOX", "user@example.com", "Login", "now",
                                 _email("text/plain", "Your verification code is 482913."))
    ordinary = build_notification("Demo", "INBOX", "user@example.com", "Receipt", "now",
                                  _email("text/plain", "Order reference 482913."))
    empty = build_notification("Demo", "INBOX", "user@example.com", "Empty", "now", b"")
    long_body = "Hello " * 1000 + "the end"
    long_result = build_notification("Demo", "INBOX", "user@example.com", "Long", "now",
                                     _email("text/plain", long_body))
    assert "| 验证码 | `482913` |" in labeled
    assert "验证码" not in ordinary
    assert "（无正文内容）" in empty
    assert "the end" in long_result and len(long_result) > 4000
    assert "摘要" not in long_result and "blockquote" not in long_result


def test_code_and_markdown_injection_are_safe():
    result = build_notification("Demo", "INBOX", "user@example.com", "X | injected", "now",
                                _email("text/html", '<p>[fake](https://bad.example)</p>'
                                       '<pre><code>one ` two\nthree</code></pre>'))
    assert "X \\| injected" in result
    assert "\\[fake\\]\\(https://bad\\.example\\)" in result
    assert "```\none ` two\nthree\n```" in result


def test_optional_limit_and_attachment_only():
    result = build_notification("Demo", "INBOX", "user@example.com", "Long", "now",
                                _email("text/plain", "😀 & <tag> " * 1000), limit=420)
    assert len(result.encode("utf-16-le")) // 2 <= 420
    assert result.endswith("…")
    tiny = build_notification("Demo", "INBOX", "user@example.com", "Tiny", "now", b"", limit=72)
    assert len(tiny.encode("utf-16-le")) // 2 <= 72
    attachment = (b'Content-Type: text/plain; name="note.txt"\r\n'
                  b'Content-Disposition: attachment; filename="note.txt"\r\n\r\nattachment content')
    assert "（无正文内容）" in build_notification("Demo", "INBOX", "user@example.com", "A", "now", attachment)


def test_verification_label_with_date_is_not_a_code():
    result = build_notification("Demo", "INBOX", "user@example.com", "Update", "now",
                                _email("text/plain", "验证码是2024年发出的通知。"))
    assert "| 验证码 |" not in result
