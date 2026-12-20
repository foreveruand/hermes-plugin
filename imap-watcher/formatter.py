"""Safe RichMessage Markdown formatting for IMAP email notifications.

This module deliberately uses only the Python standard library. Email content is
untrusted: only a small set of formatting elements and HTTP(S) links survive,
and message text is escaped before being sent.
"""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
from html import escape, unescape
from html.parser import HTMLParser
import re
from urllib.parse import quote, urlsplit


_TRUNCATION_MARK = "…"
_TOKEN_RE = re.compile(r"<[^>]*>|&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]+);|[\s\S]", re.I)
_TAG_RE = re.compile(r"^<\s*(/?)\s*([a-z][a-z0-9:-]*)\b[^>]*>$", re.I)
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK_TAGS = {
    "address", "article", "aside", "div", "dl", "dt", "dd", "fieldset", "figcaption",
    "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
    "blockquote", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table", "tbody",
    "td", "tfoot", "th", "thead", "tr", "ul",
}
_IGNORED_TAGS = {"head", "iframe", "noembed", "noframes", "noscript", "object", "script", "style", "svg", "template"}


def _utf16_len(text: str) -> int:
    """Return the UTF-16 code-unit length used by Telegram's message limit."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def _truncate_text(text: str, max_units: int) -> str:
    """Shorten plain text without splitting a Unicode code point."""
    if max_units <= 0:
        return ""
    if _utf16_len(text) <= max_units:
        return text
    mark_units = _utf16_len(_TRUNCATION_MARK)
    if max_units <= mark_units:
        return _TRUNCATION_MARK[:max_units]
    budget = max_units - mark_units
    output: list[str] = []
    used = 0
    for char in text:
        units = _utf16_len(char)
        if used + units > budget:
            break
        output.append(char)
        used += units
    return "".join(output).rstrip() + _TRUNCATION_MARK


def _clean_inline(value: object, max_units: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    # Header-like values must not create synthetic lines in the notification.
    text = "".join(char for char in text if ord(char) >= 32 and not 0x7F <= ord(char) <= 0x9F)
    return _truncate_text(text, max_units)


def _decode_part(part) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        payload = part.get_payload()
        if isinstance(payload, str):
            return payload
        if not isinstance(payload, bytes):
            return ""
    if isinstance(payload, str):
        return payload
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except (LookupError, UnicodeError):
        return payload.decode("utf-8", errors="replace")


def _safe_http_url(value: str | None) -> str | None:
    if not value:
        return None
    url = value.strip()
    if (
        len(url) > 2048
        or "\\" in url
        or any(char.isspace() for char in url)
        or any(ord(char) < 32 or ord(char) == 127 for char in url)
    ):
        return None
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None
        # Force validation of malformed ports/IPv6 literals as well.
        _ = parsed.port
    except ValueError:
        return None
    return url


def _style_tags(style: str) -> list[str]:
    """Translate only simple, Telegram-supported CSS emphasis to HTML tags."""
    declarations: dict[str, str] = {}
    for declaration in style.split(";"):
        if ":" not in declaration:
            continue
        key, value = declaration.split(":", 1)
        declarations[key.strip().lower()] = value.strip().lower()

    tags: list[str] = []
    weight = declarations.get("font-weight", "")
    if weight in {"bold", "bolder"} or (
        weight.isdigit() and len(weight) <= 4 and int(weight) >= 600
    ):
        tags.append("b")
    if declarations.get("font-style") in {"italic", "oblique"}:
        tags.append("i")
    decoration = " ".join(
        declarations.get(key, "")
        for key in ("text-decoration", "text-decoration-line")
    )
    if "underline" in decoration.split():
        tags.append("u")
    if "line-through" in decoration.split():
        tags.append("s")
    return tags


class _EmailHTMLRenderer(HTMLParser):
    """Convert untrusted email HTML to a safe Telegram HTML fragment."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.output: list[str] = []
        self.plain: list[str] = []
        # Source tag, emitted close tags in output order, whether it's a block.
        self.stack: list[tuple[str, tuple[str, ...], bool]] = []
        self.ignored: list[str] = []

    def _newline(self, *, paragraph: bool = False) -> None:
        if not self.plain:
            return
        ending = "".join(self.plain[-2:])
        if ending.endswith("\n\n") or (ending.endswith("\n") and not paragraph):
            return
        newline = "\n\n" if paragraph and not ending.endswith("\n") else "\n"
        if newline:
            self.output.append(newline)
            self.plain.append(newline)

    def _start(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self.ignored:
            if tag not in _VOID_TAGS:
                self.ignored.append(tag)
            return
        attributes = dict(attrs)
        style = attributes.get("style") or ""
        hidden = (
            "hidden" in attributes
            or (attributes.get("aria-hidden") or "").lower() == "true"
            or re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!important\s*)?(?:;|$)", style, re.I)
        )
        if tag in _IGNORED_TAGS or hidden:
            if tag not in _VOID_TAGS:
                self.ignored.append(tag)
            return

        if tag in _BLOCK_TAGS:
            self._newline(paragraph=True)
        if tag == "br":
            self._newline()
            return
        if tag == "hr":
            self.output.append("\n")
            self.plain.append("\n")
            return
        if tag == "img":
            alt = attributes.get("alt") or ""
            if alt:
                self.output.append(escape(alt))
                self.plain.append(alt)
            return
        if tag == "li":
            self.output.append("• ")
            self.plain.append("• ")

        emitted: list[str] = []
        if tag in {"b", "strong"}:
            emitted = ["b"]
        elif tag in {"i", "em"}:
            emitted = ["i"]
        elif tag in {"u", "ins"}:
            emitted = ["u"]
        elif tag in {"s", "strike", "del"}:
            emitted = ["s"]
        elif tag == "code":
            emitted = ["code"]
        elif tag == "pre":
            emitted = ["pre"]
        elif tag == "a":
            href = _safe_http_url(attributes.get("href"))
            if href:
                emitted = [f'a href="{escape(href, quote=True)}"']
        elif tag in {"span", "font", "p", "div", "td", "th"}:
            emitted = _style_tags(attributes.get("style") or "")
        elif re.fullmatch(r"h[1-6]", tag):
            emitted = ["b"]

        open_elements = [close[2:-1] for _, closes, _ in self.stack for close in closes]
        if "code" in open_elements or ("pre" in open_elements and tag != "code"):
            emitted = []
        for element in emitted:
            self.output.append(f"<{element}>")
        closes = tuple(
            f"</{element.split(' ', 1)[0]}>" for element in reversed(emitted)
        )
        self.stack.append((tag, closes, tag in _BLOCK_TAGS))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _VOID_TAGS:
            self._start(tag, attrs)
            return
        self._start(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.ignored:
            for index in range(len(self.ignored) - 1, -1, -1):
                if self.ignored[index] == tag:
                    del self.ignored[index:]
                    break
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                entries = self.stack[index:]
                del self.stack[index:]
                for _source_tag, closes, _is_block in reversed(entries):
                    self.output.extend(closes)
                if entries[-1][2]:
                    self._newline(paragraph=True)
                return

    def handle_data(self, data: str) -> None:
        if self.ignored or not data:
            return
        normalized = re.sub(r"(?:[\u200b\u200c\ufeff][ \u00a0]*){2,}", " ", data)
        in_pre = any(source == "pre" for source, _, _ in self.stack)
        if not in_pre:
            normalized = re.sub(r"[\t\r\n\f \u00a0]+", " ", normalized)
        normalized = "".join(
            char for char in normalized
            if char in "\n\t" or ord(char) >= 32 and not 0x7F <= ord(char) <= 0x9F
        )
        # Indentation between HTML blocks is not a visible line. Checking the
        # text stream also handles intervening opening or closing style tags.
        if not in_pre and (not self.plain or self.plain[-1].endswith("\n")):
            normalized = normalized.lstrip(" \t\u00a0")
        if normalized:
            self.output.append(escape(normalized))
            self.plain.append(normalized)

    def handle_entityref(self, name: str) -> None:
        # Usually handled by convert_charrefs; retaining this makes malformed
        # or unusual references visible as escaped text, never as markup.
        self.handle_data(unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self.handle_data(unescape(f"&#{name};"))

    def finish(self) -> tuple[str, str]:
        # Close any elements left open by malformed email HTML.
        for _source_tag, closes, _is_block in reversed(self.stack):
            self.output.extend(closes)
        fragment = re.sub(r"\n{3,}", "\n\n", "".join(self.output)).strip("\n")
        text = "".join(self.plain).replace("\r", "\n")
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n[ \t]+", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return fragment, text


def _extract_body(raw_email: bytes) -> tuple[str, str]:
    """Return a Telegram-safe body fragment and its plain-text equivalent."""
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw_email)
    except Exception:
        return "", ""

    plain_parts: list[str] = []
    html_parts: list[str] = []
    def inline_text_parts(part):
        try:
            if part.get_content_disposition() == "attachment" or part.get_filename():
                return
            content_type = part.get_content_type().lower()
            # Never descend into attached messages, whose nested body is an
            # attachment payload rather than the notification's body.
            if content_type == "message/rfc822":
                return
            if part.is_multipart():
                payload = part.get_payload()
                if isinstance(payload, list):
                    for child in payload:
                        yield from inline_text_parts(child)
                return
            if part.get_content_maintype().lower() != "text":
                return
            if content_type not in {"text/plain", "text/html"}:
                return
            yield content_type, _decode_part(part)
        except Exception:
            return

    for content_type, content in inline_text_parts(message):
        if not content:
            continue
        if content_type == "text/plain":
            plain_parts.append(content)
        else:
            html_parts.append(content)

    # HTML is preferred when present so legitimate formatting and links survive;
    # plain text remains a fallback for broken or empty HTML alternatives.
    if html_parts:
        renderer = _EmailHTMLRenderer()
        try:
            renderer.feed("\n".join(html_parts))
            renderer.close()
            fragment, text = renderer.finish()
            if text:
                return fragment, text
        except Exception:
            pass

    if plain_parts:
        text = "\n".join(plain_parts).replace("\r\n", "\n").replace("\r", "\n")
        text = "".join(
            char for char in text
            if char in "\n\t" or ord(char) >= 32 and not 0x7F <= ord(char) <= 0x9F
        )
        text = re.sub(r"(?:[\u200b\u200c\ufeff][ \u00a0]*){2,}", " ", text)
        text = re.sub(r"[ \t\u00a0]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return escape(text), text
    return "", ""


def _markdown_text(text: str) -> str:
    """Escape untrusted text for Markdown and prevent raw HTML interpretation."""
    text = escape(text, quote=False)
    return re.sub(r"([\\`*_{}\[\]()#+.!|>~\-])", r"\\\1", text)


class _MarkdownRenderer(HTMLParser):
    """Convert the sanitized email fragment into RichMessage Markdown."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.output: list[str] = []
        self.stack: list[tuple[str, str]] = []
        self.code_depth = 0
        self.code_text: list[str] = []
        self.code_block = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        closing = ""
        if tag == "a":
            href = _safe_http_url(dict(attrs).get("href"))
            if href:
                self.output.append("[")
                closing = "](" + quote(href, safe=":/?#[]@!$&'*+,;=%-._~") + ")"
        elif tag in {"b", "i", "s"} and not self.code_depth:
            marker = {"b": "**", "i": "*", "s": "~~"}[tag]
            self.output.append(marker)
            closing = marker
        elif tag in {"code", "pre"}:
            if not self.code_depth:
                self.code_text = []
                self.code_block = tag == "pre"
            self.code_depth += 1
        self.stack.append((tag, closing))

    def handle_endtag(self, tag: str) -> None:
        if not self.stack:
            return
        source, closing = self.stack.pop()
        if source in {"code", "pre"}:
            self.code_depth -= 1
            if not self.code_depth:
                text = "".join(self.code_text)
                runs = re.findall(r"`+", text)
                fence = "`" * max(3 if self.code_block else 1, max(map(len, runs), default=0) + 1)
                if self.code_block:
                    self.output.append(f"\n{fence}\n{text}\n{fence}\n")
                else:
                    self.output.append(f"{fence} {text} {fence}")
        self.output.append(closing)

    def handle_data(self, data: str) -> None:
        if self.code_depth:
            self.code_text.append(data)
        else:
            self.output.append(_markdown_text(data))


def _html_to_markdown(fragment: str) -> str:
    renderer = _MarkdownRenderer()
    renderer.feed(fragment)
    renderer.close()
    return "".join(renderer.output)


_CODE_VALUE = r"([A-Za-z0-9]{4,10})(?![A-Za-z0-9])"
_CODE_PATTERNS = (
    re.compile(
        r"(?:验证码|校验码|动态码|一次性密码|安全码)"
        r"(?:[ \t]*(?:为|是))?[ \t]*[:：=]?[ \t]*" + _CODE_VALUE,
        re.I,
    ),
    re.compile(
        r"(?:\bverification\s+code\b|\bsecurity\s+code\b|"
        r"\bone[- ]time\s+(?:code|password)\b|\blogin\s+code\b|"
        r"\bauthentication\s+code\b|\bOTP\b)"
        r"(?:[ \t]+is)?[ \t]*[:：=]?[ \t]*" + _CODE_VALUE,
        re.I,
    ),
)


def _detect_explicit_code(text: str) -> str | None:
    """Detect a code only when a clear verification-code label is adjacent."""
    for pattern in _CODE_PATTERNS:
        for match in pattern.finditer(text):
            code = match.group(1)
            if not any(char.isdigit() for char in code):
                continue
            if code.isdigit() and not 4 <= len(code) <= 8:
                continue
            tail = text[match.end(1):match.end(1) + 16]
            # Reject likely years/dates and space-grouped phone/code numbers.
            if code.isdigit() and re.match(r"(?:年|[-/][0-9]{1,2}(?:\b|[-/]))", tail):
                continue
            if re.match(r"[ \t]+[0-9]", tail):
                continue
            return code
    return None


def _truncate_html(message: str, limit: int) -> str:
    """Truncate serialized Telegram HTML without splitting tags or entities."""
    if limit <= 0:
        return ""
    if _utf16_len(message) <= limit:
        return message

    chunks: list[str] = []
    stack: list[str] = []
    used = 0
    truncated = False
    for token in _TOKEN_RE.findall(message):
        next_stack = list(stack)
        tag_match = _TAG_RE.match(token) if token.startswith("<") else None
        if tag_match:
            closing, tag = tag_match.groups()
            tag = tag.lower()
            if closing:
                for index in range(len(next_stack) - 1, -1, -1):
                    if next_stack[index] == tag:
                        del next_stack[index:]
                        break
            elif not token.rstrip().endswith("/>") and tag not in _VOID_TAGS:
                next_stack.append(tag)

        token_units = _utf16_len(token)
        closure_units = sum(_utf16_len(f"</{tag}>") for tag in reversed(next_stack))
        reserve = _utf16_len(_TRUNCATION_MARK)
        if used + token_units + closure_units + reserve > limit:
            truncated = True
            break
        chunks.append(token)
        used += token_units
        stack = next_stack

    result = "".join(chunks)
    if truncated:
        result += "".join(f"</{tag}>" for tag in reversed(stack)) + _TRUNCATION_MARK
    return result


def build_notification(
    name: str,
    folder: str,
    sender: str,
    subject: str,
    date_display: str,
    raw_email: bytes,
    limit: int | None = None,
) -> str:
    """Build Markdown for Hermes' Telegram RichMessage delivery path."""
    body_html, body_text = _extract_body(raw_email if isinstance(raw_email, bytes) else b"")
    name_text = _clean_inline(name, 80)
    folder_text = _clean_inline(folder, 80)
    sender_text = _clean_inline(sender, 140)
    subject_text = _clean_inline(subject, 180)
    date_text = _clean_inline(date_display, 56)
    otp = _detect_explicit_code(body_text)
    message = (
        f"📬 **新邮件提醒【{_markdown_text(name_text)}】**\n\n"
        f"**{_markdown_text(subject_text)}**\n\n"
        "| 邮件信息 | 内容 |\n| --- | --- |\n"
        f"| 发件人 | {_markdown_text(sender_text)} |\n"
        f"| 时间 | {_markdown_text(date_text)} |\n"
        f"| 文件夹 | {_markdown_text(folder_text)} |"
    )
    if otp:
        message += f"\n| 验证码 | `{otp}` |"
    if limit is not None:
        try:
            max_units = max(0, int(limit))
        except (TypeError, ValueError, OverflowError):
            max_units = 0
        if _utf16_len(message) + 2 >= max_units:
            return _truncate_text(message, max_units)
        budget = max_units - _utf16_len(message) - 2
        if _utf16_len(_html_to_markdown(body_html) if body_html else "（无正文内容）") > budget:
            original_html = body_html
            html_budget = budget
            while html_budget:
                body_html = _truncate_html(original_html, html_budget)
                if _utf16_len(_html_to_markdown(body_html)) <= budget:
                    break
                html_budget //= 2
    body = _html_to_markdown(body_html) if body_html else "（无正文内容）"
    if limit is not None and _utf16_len(body) > budget:
        body = _truncate_text(body, budget)
    return message + "\n\n" + body


__all__ = ["build_notification"]
