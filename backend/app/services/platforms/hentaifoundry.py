"""Hentai Foundry: the sidecar has no `url` (`src` is the image), so the
permalink is built from `user` and `index`."""

from .base import PlatformInfo, str_field, str_id_value


def derive_post_url(data: dict) -> str | None:
    user = str_field(data.get("user")) or str_field(data.get("artist"))
    idx = str_id_value(data.get("index"))
    if user and idx:
        return f"https://www.hentai-foundry.com/pictures/user/{user}/{idx}"
    return None


INFO = PlatformInfo(
    key="hentaifoundry", name="Hentai Foundry", derive_post_url=derive_post_url,
)
