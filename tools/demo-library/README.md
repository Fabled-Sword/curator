# Demo library

The README's screenshots come from a throwaway Curator filled with a demo
library of 69 public-domain works by five painters: Katsushika Hokusai,
Utagawa Hiroshige, Claude Monet, Winslow Homer and Mary Cassatt. They come
from the [Art Institute of Chicago](https://www.artic.edu/open-access/open-access-images)'s
open access collection, released under CC0; [CREDITS.md](CREDITS.md) lists
each one with its page on artic.edu.

The works are real; the posts that group them are not. Each post is a few
works from one series, so the gallery has multi-page posts to stack, and the
post dates are made up.

## Retaking the screenshots

From the repository root, with Docker:

```bash
python3 tools/demo-library/make_demo_library.py /tmp/curator-demo   # needs Pillow and the internet
export DEMO_DIR=/tmp/curator-demo
docker compose -p curator-demo -f tools/demo-library/compose.yml up -d
docker compose -p curator-demo -f tools/demo-library/compose.yml run --rm deps
docker compose -p curator-demo -f tools/demo-library/compose.yml run --rm shoot
cp /tmp/curator-demo/shots/*.png docs/screenshots/
docker compose -p curator-demo -f tools/demo-library/compose.yml --profile shoot down -v
```

- `make_demo_library.py` downloads the works listed in its `WORKS` table and
  writes the import folder (JPEGs and their gallery-dl-style sidecars),
  `tags.json` and `CREDITS.md`. It checks that the museum marks every work
  public domain and stops if one isn't. Copy `CREDITS.md` here when you
  change the list.
- `compose.yml` runs Postgres, Redis and Curator on an internal network:
  nothing reaches the internet and no port opens on the host. Set
  `CURATOR_IMAGE` to shoot a build other than `:latest`.
- `deps` fetches the Playwright Python package into a volume. With the
  download above, it is one of the two steps that need the internet.
- `shoot` runs `seed_demo.py`, which makes the first account, imports the
  library and tags it, then `capture_screenshots.py`, which writes
  `gallery.png`, `image.png` and `import-settings.png` to `$DEMO_DIR/shots`.

Start from an empty `DEMO_DIR` and a fresh stack (`down -v` removes the
database): the first account can only be made within 15 minutes of Curator
starting.

Before committing new shots, look at each one: no host names, no real
people's names other than the painters, and nothing from a real library.
Chromium's PNGs carry no EXIF.
