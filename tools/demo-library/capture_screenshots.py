"""Capture the README screenshots from a seeded demo Curator.

    python capture_screenshots.py BASE_URL OUT_DIR

Signs in as the account seed_demo.py made and writes:
- gallery.png: the gallery;
- image.png: one picture open, with its tags and the post it came from;
- import-settings.png: Settings > Library, the import folder's card.

Runs in mcr.microsoft.com/playwright/python (see README.md here).
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

USER, PASSWORD = "demo", "demo-password"
VIEWPORT = {"width": 1440, "height": 900}


def main(base: str, out: Path) -> None:
    base = base.rstrip("/")
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport=VIEWPORT, device_scale_factor=1,
                                  color_scheme="dark")
        page = ctx.new_page()
        resp = page.request.post(f"{base}/api/auth/login",
                                 data={"username": USER, "password": PASSWORD})
        if resp.status != 200:
            raise SystemExit(f"sign-in failed: {resp.status} {resp.text()}")

        page.goto(f"{base}/gallery")
        page.wait_for_function(
            "document.querySelectorAll('.fc-gallery-item img.is-loaded').length >= 12")
        page.wait_for_timeout(1500)
        page.screenshot(path=out / "gallery.png")

        # A tile holding a post's pictures opens the post; a picture in it
        # opens the viewer. The first post with three pages makes a full one.
        stacks = page.request.get(f"{base}/api/gallery/scroll?stack=1&limit=100").json()
        post = next(i["post_id"] for i in stacks["images"] if len(i["stack_ids"]) >= 3)
        page.goto(f"{base}/gallery?post_id={post}")
        page.wait_for_function(
            "document.querySelectorAll('.fc-gallery-item img.is-loaded').length >= 3")
        page.locator(".fc-gallery-item").first.click()
        page.wait_for_selector(".fc-viewer")
        page.wait_for_timeout(2500)
        page.screenshot(path=out / "image.png")
        page.keyboard.press("Escape")

        page.goto(f"{base}/settings?tab=library")
        page.get_by_text("Import folder").first.wait_for()
        page.wait_for_timeout(1500)
        page.screenshot(path=out / "import-settings.png")
        browser.close()
    print(f"wrote screenshots to {out}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], Path(sys.argv[2]))
