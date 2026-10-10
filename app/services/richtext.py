"""Normalise editor HTML into Telegram-safe HTML.

Telegram's parse_mode=HTML accepts only a strict tag set and uses literal
newlines (not <br>) for line breaks. Anything else must be stripped, or Telegram
rejects the message with 400 — and stripping unknown tags also removes any XSS
vectors before the text is rendered back in the panel.

Kept: b, i, u, s, a[href], code, pre, blockquote (with common aliases folded in).
Block boundaries (p/div/br) become newlines; every other tag is dropped but its
text is kept.
"""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser

# editor/alias tag -> canonical Telegram tag
_TAG_MAP = {
    "b": "b", "strong": "b",
    "i": "i", "em": "i",
    "u": "u", "ins": "u",
    "s": "s", "strike": "s", "del": "s",
    "code": "code",
    "pre": "pre",
    "blockquote": "blockquote",
    "a": "a",
}
_BLOCK = {"p", "div", "li"}  # produce a newline boundary
_MAX_LEN = 4096  # Telegram message hard limit (visible text)

# Placeholder for a script's image position in its content. Survives sanitizing
# (a plain char), splits the message into text-before / photo / text-after.
SCRIPT_IMAGE_MARKER = "￼"


def _safe_href(href: str) -> str | None:
    href = (href or "").strip()
    low = href.lower()
    if low.startswith(("http://", "https://", "tg://", "mailto:")):
        return href
    return None


class _Telegramiser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._open: list[str] = []  # canonical tags we actually emitted
        self._skip = 0  # depth inside script/style — drop their text entirely

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag == "br":
            self.out.append("\n")
            return
        if tag in _BLOCK:
            self._newline()
            return
        canon = _TAG_MAP.get(tag)
        if canon is None:
            return  # drop unknown tag, keep its text
        if canon == "a":
            href = _safe_href(dict(attrs).get("href") or "")
            if not href:
                return  # a link without a valid href is just text
            self.out.append(f'<a href="{escape(href, quote=True)}">')
            self._open.append("a")
        else:
            self.out.append(f"<{canon}>")
            self._open.append(canon)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if tag in _BLOCK:
            self._newline()
            return
        canon = _TAG_MAP.get(tag)
        if canon is None or canon not in self._open:
            return
        # close nested tags up to and including this one (keeps output well-formed)
        buffer: list[str] = []
        while self._open:
            top = self._open.pop()
            self.out.append(f"</{top}>")
            if top == canon:
                break
            buffer.append(top)
        for reopened in reversed(buffer):  # reopen the ones we prematurely closed
            self.out.append(f"<{reopened}>")
            self._open.append(reopened)

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.out.append(escape(data, quote=False))

    def _newline(self) -> None:
        if self.out and not self.out[-1].endswith("\n"):
            self.out.append("\n")

    def close_all(self) -> str:
        while self._open:
            self.out.append(f"</{self._open.pop()}>")
        return "".join(self.out)


def sanitize_telegram_html(html: str | None) -> str:
    """Editor HTML → Telegram-safe HTML. Idempotent on already-clean input."""
    if not html:
        return ""
    parser = _Telegramiser()
    parser.feed(html)
    result = parser.close_all().strip("\n")
    # Collapse 3+ blank lines and clamp length (leave room; tags don't count much).
    while "\n\n\n" in result:
        result = result.replace("\n\n\n", "\n\n")
    return result[: _MAX_LEN * 2]


def html_to_plain(html: str | None) -> str:
    """Strip all tags for previews / first_text / the Google Sheet."""
    if not html:
        return ""
    text: list[str] = []

    class _Stripper(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == "br" or tag in _BLOCK:
                text.append("\n")

        def handle_data(self, data):
            text.append(data)

    p = _Stripper(convert_charrefs=True)
    p.feed(html)
    return "".join(text).replace(SCRIPT_IMAGE_MARKER, "").strip()
