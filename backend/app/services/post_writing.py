"""A post's body, as its author writes it, rendered to safe HTML.

The author writes plain text:

- a blank line starts a new paragraph, and a single line break stays one;
- **bold** and *italic*;
- [link text](https://example.com), and bare http(s) addresses become links.

Everything else is text. The body is HTML-escaped before any markup is
added, so nothing the author types becomes a tag or an attribute, and a link
goes only to an http or https address. Links open in a new tab, without
passing on where the reader came from.
"""

from __future__ import annotations

import html
import re

_PARAGRAPHS = re.compile(r"\n\s*\n")
# [text](url): url is http(s), with no spaces, closing parenthesis or `*`
# (which would read as emphasis inside the address).
_NAMED_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)*]+)\)")
# A bare address; punctuation that ends a sentence isn't part of it. It is
# found in the already-escaped text, so `&` appears in it only as `&amp;` (an
# ampersand) or `&#x27;` (an apostrophe, which addresses may hold), and it ends
# at a quote, `<` or `>` (escaped as `&quot;`, `&lt;`, `&gt;`) or at a held
# named link, as in `"see https://example.com"`.
_BARE_LINK = re.compile(r"\bhttps?://(?:&amp;|&#x27;|[^\s&*\x00])*[^\s&*\x00.,;:!?)\]]")
# Named links wait as \x00N\x00 while bare addresses are found, so neither
# links inside the other.
_HELD = re.compile(r"\x00(\d+)\x00")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_ITALIC = re.compile(r"(?<![*\w])\*(?=\S)(.+?)(?<=\S)\*(?![*\w])")
_SPACES = re.compile(r"\s+")


def _link(url: str, text: str) -> str:
    return f'<a href="{url}" target="_blank" rel="noopener noreferrer nofollow">{text}</a>'


def _inline(text: str) -> str:
    """One paragraph's escaped text with its links, bold and italic."""
    out = html.escape(text, quote=True)
    named: list[str] = []

    def keep(match: re.Match) -> str:
        named.append(_link(match.group(2), match.group(1)))
        return f"\x00{len(named) - 1}\x00"

    out = _NAMED_LINK.sub(keep, out)
    out = _BARE_LINK.sub(lambda m: _link(m.group(0), m.group(0)), out)
    out = _HELD.sub(lambda m: named[int(m.group(1))], out)
    out = _BOLD.sub(r"<strong>\1</strong>", out)
    out = _ITALIC.sub(r"<em>\1</em>", out)
    return out.replace("\n", "<br>")


def render_body(body: str) -> str:
    """The body as HTML paragraphs; empty for an empty body."""
    text = (body or "").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    return "".join(f"<p>{_inline(p.strip())}</p>" for p in _PARAGRAPHS.split(text) if p.strip())


def excerpt(body: str, limit: int = 240) -> str:
    """The body's opening as one line of plain text, for a list: links read
    as their text, emphasis marks dropped, cut at a word with "…" when it
    runs past `limit` characters. It is text, not HTML: the page escapes it."""
    text = _NAMED_LINK.sub(r"\1", (body or "").replace("\x00", ""))
    text = _ITALIC.sub(r"\1", _BOLD.sub(r"\1", text))
    text = _SPACES.sub(" ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0] or text[:limit]
    return cut.rstrip(" ,;:.!?") + "…"
