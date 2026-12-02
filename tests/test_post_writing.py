"""A post's plain text rendered to HTML (services/post_writing.py): only
paragraphs, line breaks, bold, italic and http(s) links come out as markup,
and nothing the author types becomes a tag or an attribute."""

from backend.app.services.post_writing import excerpt, render_body

_LINK = 'target="_blank" rel="noopener noreferrer nofollow"'


def test_paragraphs_and_line_breaks():
    assert render_body("one\ntwo\n\n\nthree\r\n") == "<p>one<br>two</p><p>three</p>"
    assert render_body("   \n\n ") == ""
    assert render_body(None) == ""


def test_bold_and_italic():
    assert render_body("**big** and *slanted*") == (
        "<p><strong>big</strong> and <em>slanted</em></p>"
    )
    assert render_body("2 * 3 * 4") == "<p>2 * 3 * 4</p>", "a lone star is text"


def test_links_go_only_to_http_addresses():
    assert render_body("[my shop](https://example.com/shop)") == (
        f'<p><a href="https://example.com/shop" {_LINK}>my shop</a></p>'
    )
    assert render_body("see https://example.com/a.") == (
        f'<p>see <a href="https://example.com/a" {_LINK}>https://example.com/a</a>.</p>'
    ), "a sentence's full stop isn't part of the address"
    assert render_body("[x](javascript:alert(1))") == "<p>[x](javascript:alert(1))</p>"


def test_nothing_typed_becomes_markup():
    out = render_body('<script>alert(1)</script> <img src=x onerror="y">')
    assert "<script" not in out and "<img" not in out
    assert out == (
        "<p>&lt;script&gt;alert(1)&lt;/script&gt; &lt;img src=x onerror=&quot;y&quot;&gt;</p>"
    )
    # A quote ends an address, so it can't close the href and start an attribute.
    out = render_body('https://example.com/"onmouseover="x')
    assert out == (
        f'<p><a href="https://example.com/" {_LINK}>https://example.com/</a>'
        "&quot;onmouseover=&quot;x</p>"
    )


def test_a_quote_or_bracket_around_an_address_stays_outside_its_link():
    def bare(url: str) -> str:
        return f'<a href="{url}" {_LINK}>{url}</a>'

    shop = "https://example.com/shop"
    assert render_body(f'see "{shop}".') == f"<p>see &quot;{bare(shop)}&quot;.</p>"
    assert render_body(f"see '{shop}'") == f"<p>see &#x27;{bare(shop)}&#x27;</p>"
    assert render_body(f"<{shop}>") == f"<p>&lt;{bare(shop)}&gt;</p>"
    wiki = "https://example.org/wiki/O&#x27;Neill"
    assert render_body("https://example.org/wiki/O'Neill") == f"<p>{bare(wiki)}</p>", (
        "an apostrophe inside an address is part of it"
    )
    query = "https://example.com/?a=1&amp;b=2"
    assert render_body("https://example.com/?a=1&b=2") == f"<p>{bare(query)}</p>"
    assert render_body("https://a.example/[x](https://b.example)") == (
        f'<p>{bare("https://a.example/")}<a href="https://b.example" {_LINK}>x</a></p>'
    ), "an address written against a named link stops where the named link starts"


def test_an_excerpt_is_plain_text_cut_at_a_word():
    assert excerpt("Hi **you**,\n\nsee [my shop](https://example.com).") == (
        "Hi you, see my shop."
    )
    assert excerpt("one two three four", limit=12) == "one two…"
    assert excerpt("<b>x</b>") == "<b>x</b>", "text, escaped by the page that shows it"
    assert excerpt(None) == ""
