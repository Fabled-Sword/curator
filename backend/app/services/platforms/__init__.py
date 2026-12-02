"""The platforms Curator knows how to read sidecars from.

Each platform's module says how its sidecar names a post (its id keys and
description keys) and how to build the post's permalink. Adding a platform:
a new `<platform>.py` here declaring an INFO, plus its entry in PLATFORMS.
"""

from .base import (
    DEFAULT_DESCRIPTION_KEYS,
    DEFAULT_EXTERNAL_POST_ID_KEYS,
    PlatformInfo,
)
from .discord import INFO as _DISCORD
from .hentaifoundry import INFO as _HENTAIFOUNDRY
from .patreon import INFO as _PATREON
from .subscribestar import INFO as _SUBSCRIBESTAR

PLATFORMS: dict[str, PlatformInfo] = {
    info.key: info
    for info in (
        _PATREON,
        _SUBSCRIBESTAR,
        _HENTAIFOUNDRY,
        _DISCORD,
    )
}


def known_platform_keys() -> frozenset[str]:
    return frozenset(PLATFORMS.keys())


def to_dict(info: PlatformInfo) -> dict:
    """A platform for /api/platforms: its key and display name."""
    return {"key": info.key, "name": info.name}


def external_post_id_keys_for(platform: str | None) -> tuple[str, ...]:
    """Resolve the external_post_id lookup chain for a given platform,
    falling back to the module default when the platform isn't
    registered or hasn't overridden the chain."""
    info = PLATFORMS.get(platform) if platform else None
    if info is not None and info.external_post_id_keys is not None:
        return info.external_post_id_keys
    return DEFAULT_EXTERNAL_POST_ID_KEYS


def description_keys_for(platform: str | None) -> tuple[str, ...]:
    """Resolve the description body lookup chain for a given platform."""
    info = PLATFORMS.get(platform) if platform else None
    if info is not None and info.description_keys is not None:
        return info.description_keys
    return DEFAULT_DESCRIPTION_KEYS


__all__ = [
    "PLATFORMS",
    "PlatformInfo",
    "description_keys_for",
    "external_post_id_keys_for",
    "known_platform_keys",
    "to_dict",
]
