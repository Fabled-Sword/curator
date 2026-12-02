"""Fill a fresh Fabled Curator with the demo library and tag it.

    python seed_demo.py BASE_URL TAGS_JSON

Run against a Curator whose import folder holds what make_demo_library.py
wrote. It makes the first account (`demo`, password `demo-password`), marks
the setup guide done, turns on the import folder's watch and starts an
import, waits for every picture in TAGS_JSON
to arrive with a thumbnail, then puts each picture's tags on it. Standard
library only, so it runs in any Python 3 image.

Needs a database nobody has signed up on: the first account can only be made
within 15 minutes of Curator starting.
"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

USER, PASSWORD = "demo", "demo-password"


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(req, timeout=30) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, raw.decode(errors="replace")


def wait_for(what: str, check, timeout: float = 600, every: float = 3):
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        if time.monotonic() > deadline:
            raise SystemExit(f"timed out waiting for {what}")
        time.sleep(every)


def all_images(c: Client) -> list[dict]:
    out, cursor = [], None
    while True:
        path = "/api/gallery/scroll?limit=200" + (
            f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        status, body = c.call("GET", path)
        if status != 200:
            return out
        out += body["images"]
        cursor = body.get("next_cursor")
        if not cursor:
            return out


def main(base: str, tags_path: str) -> None:
    wanted: dict[str, list[str]] = json.load(open(tags_path))
    c = Client(base)

    def up():
        try:
            return c.call("GET", "/api/health")[0] == 200
        except OSError:
            return False

    wait_for("Curator to answer", up, timeout=300)

    status, body = c.call("POST", "/api/auth/register", {"username": USER, "password": PASSWORD})
    if status == 403:
        status, body = c.call("POST", "/api/auth/login", {"username": USER, "password": PASSWORD})
    if status != 200:
        raise SystemExit(f"could not sign in: {status} {body}")
    c.call("POST", "/api/auth/setup-guide/done")

    # Watch the folder, as the README tells a new install to, then scan now
    # rather than waiting for the watch's next pass.
    status, body = c.call("PATCH", "/api/settings/import", {"import_watch_enabled": True})
    if status != 200:
        raise SystemExit(f"could not turn on the watch: {status} {body}")
    status, body = c.call("POST", "/api/import/trigger", {"mode": "quick"})
    if status != 202:
        raise SystemExit(f"import did not start: {status} {body}")

    def arrived():
        imgs = all_images(c)
        ready = [i for i in imgs if i["sha256"] in wanted and i.get("thumbnail_url")]
        print(f"  {len(ready)}/{len(wanted)} pictures imported with thumbnails")
        return imgs if len(ready) >= len(wanted) else None

    images = wait_for("the import", arrived, every=5)

    tag_ids: dict[str, int] = {}
    for name in sorted({t for ts in wanted.values() for t in ts}):
        status, body = c.call("POST", "/api/tags", {"name": name, "kind": "general"})
        if status not in (200, 201):
            raise SystemExit(f"could not make tag {name!r}: {status} {body}")
        tag_ids[name] = body["id"]
    for img in images:
        for name in wanted.get(img["sha256"], []):
            status, body = c.call("POST", f"/api/images/{img['id']}/tags", {"tag_id": tag_ids[name]})
            if status != 204:
                raise SystemExit(f"could not tag image {img['id']}: {status} {body}")
    print(f"tagged {len(images)} pictures with {len(tag_ids)} tags")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
