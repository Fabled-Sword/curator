"""SubscribeStar: the sidecar's `id` is the attachment's and `post_id` the
post's, which is why the default post-id chain tries `post_id` first. Its
`url` is the file's address, so the permalink is built from `post_id`."""

from .base import PlatformInfo, str_id_value


def derive_post_url(data: dict) -> str | None:
    pid = str_id_value(data.get("post_id"))
    if pid:
        return f"https://www.subscribestar.com/posts/{pid}"
    return None


INFO = PlatformInfo(key="subscribestar", name="SubscribeStar", derive_post_url=derive_post_url)
