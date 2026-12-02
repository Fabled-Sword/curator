"""Discord: the sidecar's `url` is the attachment's CDN address, so the
message permalink is built from the (server, channel, message) ids. It opens
only for members of that server. The body is in `message`, which the default
description chain already reads."""

from .base import PlatformInfo, str_id_value


def derive_post_url(data: dict) -> str | None:
    sid = str_id_value(data.get("server_id"))
    cid = str_id_value(data.get("channel_id"))
    mid = str_id_value(data.get("message_id"))
    if sid and cid and mid:
        return f"https://discord.com/channels/{sid}/{cid}/{mid}"
    return None


INFO = PlatformInfo(key="discord", name="Discord", derive_post_url=derive_post_url)
