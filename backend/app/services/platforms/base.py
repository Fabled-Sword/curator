"""PlatformInfo, the sidecar-reading defaults, and small helpers.

Each platform module declares an INFO, optionally with a `derive_post_url`
for a sidecar whose `url` names the file rather than the post. Adding a
platform: a new module here, plus its import in `__init__.py`.
"""

from collections.abc import Callable
from dataclasses import dataclass

# Sidecar parsing defaults. Per-platform PlatformInfo entries can
# override these by setting `external_post_id_keys=` /
# `description_keys=`. Most don't need to — the defaults already cover
# every platform FC supports.
#
# external_post_id chain: `post_id` MUST come before `id` because
# SubscribeStar gallery-dl puts the per-attachment id in `id` and the
# actual post id in `post_id`; picking `id` first fragments
# multi-image SubscribeStar posts into N Post rows. Patreon has
# no `post_id` so `id` still wins for it; HF uses `index`, Discord
# uses `message_id` — all reached via the remaining chain entries.
# (Banked 2026-05-27 during the sidecar audit.)
DEFAULT_EXTERNAL_POST_ID_KEYS: tuple[str, ...] = (
    "post_id", "id", "index", "message_id",
)

# Description body chain: Discord's gallery-dl extractor uses `message`
# (no `content`); appended to the chain so Discord posts surface body
# text.
DEFAULT_DESCRIPTION_KEYS: tuple[str, ...] = (
    "content", "description", "caption", "message",
)


@dataclass(frozen=True)
class PlatformInfo:
    key: str
    name: str
    # Sidecar parsing overrides. None means the module default above; a
    # platform sets one only when its sidecar shape genuinely differs.
    external_post_id_keys: tuple[str, ...] | None = None
    description_keys: tuple[str, ...] | None = None
    # The post's permalink from its sidecar, for a platform whose `url` field
    # names the file rather than the post. None trusts the bare `url`.
    derive_post_url: Callable[[dict], str | None] | None = None


def str_id_value(v) -> str | None:
    """Coerce a JSON scalar id into a non-empty string, rejecting bool
    (Python's bool is an int subclass so `isinstance(True, int)` is
    True; without this guard a sidecar with `"id": true` would produce
    external_post_id="True")."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (str, int)) and str(v).strip():
        return str(v).strip()
    return None


def str_field(v) -> str | None:
    """Same idea as str_id_value but for plain string fields (no int
    coercion)."""
    if isinstance(v, str) and v.strip():
        return v.strip()
    return None
