"""Who is calling, and whether the request arrived over HTTPS, from behind a
reverse proxy.

Curator serves plain HTTP. TLS, when there is any, ends at a reverse proxy in
front of it, which reports the client's address in X-Forwarded-For and the
original scheme in X-Forwarded-Proto. Anyone can send those headers, so only
the entry written by a proxy Curator trusts is believed: the one
`trusted_proxy_hops` places in from the right (Settings › People; 0 believes
none).

Read the client's address and the scheme only through here.
"""

from __future__ import annotations

from quart import request


def trusted_entry(header: str, hops: int) -> str | None:
    """The `hops`-th entry from the right of a forwarding header, its leftmost
    entry when the header is shorter than that, or None when no proxy is
    trusted or there is no header.

    The leftmost entry of a short header is the one the first proxy wrote, so a
    hop count set for a longer road still reads a shorter road correctly."""
    if hops <= 0:
        return None
    entries = [part.strip() for part in header.split(",") if part.strip()]
    if not entries:
        return None
    return entries[-min(hops, len(entries))]


def proxies_seen() -> int:
    """How many proxies wrote this request's X-Forwarded-For: one entry each.
    Settings shows it beside the trusted hop count as a hint for setting it;
    a client can add entries of its own, so nothing else relies on it."""
    header = request.headers.get("X-Forwarded-For", "")
    return len([part for part in header.split(",") if part.strip()])


def client_ip(hops: int) -> str:
    entry = trusted_entry(request.headers.get("X-Forwarded-For", ""), hops)
    return (entry or request.remote_addr or "unknown")[:64]


def is_https(hops: int) -> bool:
    """True when the connection itself is TLS, or the trusted proxy says the
    client used https. Curator never redirects to https on this; it only turns
    on what makes sense over HTTPS, such as the Secure cookie flag."""
    if request.scheme == "https":
        return True
    entry = trusted_entry(request.headers.get("X-Forwarded-Proto", ""), hops)
    return (entry or "").lower() == "https"
