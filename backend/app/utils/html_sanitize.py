"""Backend HTML sanitization for scraped Post.description.

Provenance descriptions come from gallery-dl (untrusted third-party HTML).
We render them via v-html in the UI sub-slice, so they MUST be sanitized
server-side to a tight allowlist. nh3 (Rust/ammonia bindings) is used;
bleach is deprecated upstream and intentionally not used.
"""

import html
import json
import re

import nh3

# A faithful-but-safe set: enough to reproduce the SEMANTIC look of a scraped
# post body (headings, lists, quotes, code, inline images, links, line breaks +
# inline emphasis) without layout-injection wrappers. `div`/`span` are
# deliberately NOT allowed — their text is preserved by nh3 and they only carry
# source-site layout/styling we don't want to import (a test pins this).
ALLOWED_TAGS = {
    "p", "a", "br", "em", "strong", "b", "i", "u", "s",
    "ul", "ol", "li", "blockquote",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr",
    "pre", "code", "img", "figure", "figcaption",
}
ALLOWED_ATTRIBUTES = {
    "a": {"href", "title", "target"},
    "img": {"src", "alt", "title", "width", "height"},
}
# http/https for hotlinked source images today; relative URLs (e.g. a local
# `/api/...` src once inline images are captured) pass through nh3 untouched.
ALLOWED_URL_SCHEMES = {"http", "https"}


def sanitize_post_html(raw: str | None) -> str | None:
    """Return sanitized HTML, or None for null/empty/whitespace input.

    - keeps only ALLOWED_TAGS / ALLOWED_ATTRIBUTES
    - only http/https hrefs survive (javascript: etc. dropped)
    - <script> content removed entirely
    - all <a> get rel="noopener noreferrer" (nh3 default link_rel)
    - never raises
    """
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    return nh3.clean(
        stripped,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer",
        clean_content_tags={"script", "style"},
    )


# nh3 emits attributes double-quoted, so a single `src="..."` capture is enough
# to read/rewrite inline-image sources on already-sanitized markup.
_IMG_SRC_RE = re.compile(r'(<img\b[^>]*?\bsrc=")([^"]*)(")', re.IGNORECASE)


def extract_img_srcs(html: str | None) -> list[str]:
    """The raw `src` values of every <img> in `html`, in document order, deduped
    (first kept). Returned EXACTLY as they appear (still entity-escaped) so a
    caller can match them back for verbatim substitution."""
    if not html:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for _pre, src, _post in _IMG_SRC_RE.findall(html):
        if src and src not in seen:
            seen.add(src)
            out.append(src)
    return out


def rewrite_img_srcs(html: str | None, replace: dict[str, str]) -> str | None:
    """Swap each <img src> whose raw (as-in-HTML) value is a key in `replace`
    with the mapped value; others are left untouched. Used to point a post body's
    inline images at locally-served copies. Operates only on src
    values of already-sanitized markup, so the result stays within the allowlist.
    Returns `html` unchanged when it or `replace` is empty."""
    if not html or not replace:
        return html

    def _sub(m: re.Match) -> str:
        pre, src, post = m.group(1), m.group(2), m.group(3)
        return f"{pre}{replace.get(src, src)}{post}"

    return _IMG_SRC_RE.sub(_sub, html)


# SubscribeStar wraps each picture in a post's text in a figure whose
# `data-trix-attachment` JSON names the file by `uploadId`. The picture's own
# src is a resized, signed preview that no stored file was fetched from, so
# the upload id is the only way to find our copy.
_TRIX_FIGURE_RE = re.compile(
    r"""<figure\b[^>]*?\bdata-trix-attachment\s*=\s*(["'])(.*?)\1[^>]*>(.*?)</figure>""",
    re.IGNORECASE | re.DOTALL,
)
_ANY_IMG_SRC_RE = re.compile(
    r"""<img\b[^>]*?\bsrc\s*=\s*(["'])(.*?)\1""", re.IGNORECASE | re.DOTALL,
)


def picture_uploads(raw: str | None) -> dict[str, str]:
    """The platform's file id for each picture in a post's RAW HTML that names
    one, keyed by the picture's src with entities decoded. Read it before
    sanitizing: the sanitizer drops the attribute that carries the id."""
    if not raw:
        return {}
    found: dict[str, str] = {}
    for _quote, attachment, inner in _TRIX_FIGURE_RE.findall(raw):
        try:
            upload = json.loads(html.unescape(attachment)).get("uploadId")
        except (ValueError, AttributeError):
            continue
        if isinstance(upload, bool) or not isinstance(upload, (int, str)) or not str(upload):
            continue
        for _q, src in _ANY_IMG_SRC_RE.findall(inner):
            src = html.unescape(src).strip()
            if src:
                found.setdefault(src, str(upload))
    return found
