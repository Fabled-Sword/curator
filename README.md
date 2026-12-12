<img src="frontend/public/logo.svg" alt="" width="132" align="right" />

# Fabled Curator

<!-- overview:start -->
Self-hosted media curation — a gallery and ML auto-tagging for the art you
collect. Part of the FabledSword family.

Fabled Curator watches a folder. Whatever your downloader puts there, it
imports, files by artist and post, tags, and deduplicates, and then gives you
a gallery to browse it in instead of a folder full of images. Everyone signs
in, and other people see only the art you release to them.
<!-- overview:end -->

![The gallery: pictures grouped by month, each post's pages stacked on one tile](docs/screenshots/gallery.png)

<sub>The pictures in these screenshots are public-domain works by Hokusai,
Hiroshige, Monet, Homer and Cassatt from the
[Art Institute of Chicago](https://www.artic.edu/open-access/open-access-images)'s
open access collection (CC0), listed in
[`tools/demo-library/CREDITS.md`](tools/demo-library/CREDITS.md). The posts
that group them are made up.</sub>

## Requirements

- **Docker** with Compose v2.
- **~4 GB RAM** for the app, plus whatever Postgres needs for your library size.
- **Disk** for your media, plus several GB for ML model weights if you turn
  ML on.
- **No GPU required.** The ML worker runs on CPU — tagging and embedding are
  slower, and that is the whole difference. A GPU is only involved if you
  separately run the optional [GPU agent](#the-gpu-agent) on another machine.

## Install

```bash
git clone https://github.com/Fabled-Sword/curator.git
cd curator

cp .env.example .env
$EDITOR .env          # set DB_PASSWORD and SECRET_KEY

docker compose -f docker-compose.single.yml up -d
```

Then open <http://localhost:8080> and make the first account (see
[First run](#first-run)). New art arrives through `./media/import`: point your
downloader there (see [Importing](#importing)).

Fabled Curator runs as user and group 1000, not root. If someone else should
own `./config` and `./media/content` on the host, set `PUID` and `PGID` in `.env` to
that user's `id -u` and `id -g`. It gives those folders to that user when it
starts. `./media/import` is only read, so it keeps its owner. A file there that
belongs to another user may be copied into the library instead of hard-linked,
so give PUID and PGID the downloader's ids if you want links.

That runs three containers: Postgres, Redis, and Fabled Curator itself, which
holds the web app and every background worker lane. How much work each lane
takes on at once is a control on its row under **Settings → Status**, live,
with no restart.

**The `-f` is required, not decoration.** Compose auto-merges
`docker-compose.override.yml` when you leave it off, and that override builds
the images locally from source — the contributor path, not yours. Naming the
file explicitly skips the override and pulls the published `:latest` images,
the newest release. If you forget it, the symptom is a long build instead of a
quick pull.

**Spreading it across several hosts** (a Swarm, say) is what
`docker-compose.yml` is for: the same image run as five separate services —
`web`, `worker`, `scheduler`, `maintenance-long` and `ml-worker` — each of which
can be placed, scaled and rolled back on its own. Use it in place of the single
file everywhere below.

## Before you expose it

Fabled Curator is built to run on a private network over plain HTTP. It does
not generate certificates or redirect to HTTPS.

**Everyone signs in.** Every page and every API route needs an account, with
one exception: a share link's page, which shows its one collection or post to
whoever holds the link (see [Share links](#share-links)). The first account
becomes the admin, and the admin invites everyone else. Each account has a
role:

- **Admin**: everything, including Settings and People.
- **Editor**: sees the whole library; tags, arranges, deletes, writes posts
  and releases art, but can't change settings.
- **Viewer**: sees only what has been released to them, and saves pictures
  for sharing.

An admin can also turn tagging on for a viewer, or off for an editor.

Sign-in is there so you can let other people in with less than full control.
It is not hardening for the open internet: there is no two-factor sign-in and
no account lockout beyond a limit on failed attempts per address. So:

- Keep it on a LAN, a VPN, or a tunnel you control. Do not port-forward it.
- If people reach it from outside your network, put a reverse proxy with TLS
  in front, so passwords and session cookies never cross the internet in the
  clear. When the proxy reports HTTPS (`X-Forwarded-Proto`), the session
  cookie is marked Secure and HSTS is sent; over plain HTTP it does neither.
  Curator trusts one proxy in front of it by default; set the real number in
  Settings › People › Sign-in, which shows how many proxies your own request
  came through.

[SECURITY.md](SECURITY.md) covers the rest of the threat model.

## First run

The database schema is created automatically on first start — the web app runs
its migrations before serving. Nothing to initialise by hand.

**Make the first account within 15 minutes of starting Curator.** Until an
account exists, opening Curator shows a page that makes one, and that account
becomes the admin. Anyone who reaches the page first gets it, so it is only
open for 15 minutes after each start; the log says until when. If the time
passes, restart Curator and open the page again.

The admin is then walked through a short setup: the import folder, machine
learning and the GPU agent, and the off-site backup. Each step can be
skipped, and each is also in Settings. Invite everyone else from
**Settings → People**: choose their role and how long the link works, and send
them the link.

**Keep `./config/secrets` with your backups of `./config`.** The first time
you save an off-site backup destination (below), Fabled Curator creates a key
there, `credential_key.b64`, and seals the destination's secret key with it.
Fabled Curator's own backups leave that key out, so a stolen backup cannot
unlock your bucket. If a restore brings the database back without the key,
the backup settings say the saved secret key can't be opened: enter it again.

A few other things are worth knowing about the first few minutes:

- **ML tagging starts switched off, and nothing is downloaded at boot.** Give
  the ML lane a slot under **Settings → Status** and it fetches its model
  weights then — several GB from HuggingFace into `./config/models`, shown as a job
  under **Settings → Status** that you can watch and retry. Until it
  finishes, tagging is queued rather than broken, and the fetch only takes
  what is missing, so turning the lane off and on again does not refetch.
- **The gallery starts empty**, and that is the expected state. It fills as
  files arrive in the import folder, once **Watch this folder** is on under
  **Settings → Library**.
- **If you already have a library on disk**, put it under the import folder
  the same way a downloader would (below). On one mount it is linked rather
  than copied, so it costs no extra space.
- **Check Settings → Status** to confirm the workers are alive. Every long
  operation in Fabled Curator is a background job, so if the queues are not
  running, the UI will look like it is ignoring you rather than like it is
  broken.

Everything is configured from the Settings UI and stored in the database. There
is no config file to edit beyond the handful of bootstrap variables in `.env`.

## Importing

Everything comes in through one folder: `/media/import` inside the container,
`./media/import` on the host with the shipped compose files. Its settings are
under **Settings → Library → Import folder**.

- **Layout.** The top folder names the artist: `import/<artist>/…`. A file
  under `import/collections/<name>/` joins that collection instead and has no
  artist. Anything deeper is kept as it is.
- **Sidecars.** A file's metadata is a JSON file beside it named
  `<file>.<ext>.json`, in gallery-dl's shape: `category` (the platform), `id`
  (the post), `title`, `content`, `date`, `post_url`. Pictures from one post
  are joined into that post. A post record with no files (`_post.json`)
  arrives as a post on its own.
- **Watching.** With **Watch this folder** on, the folder is checked every 5
  minutes. A new file waits up to 2 minutes for its sidecar, then imports
  without one. A file whose sidecar changes later has its post's details
  updated, not imported twice.
- **Linked, not copied.** Fabled Curator never changes a file in the import
  folder. It hard-links each one into the library, which costs no space, when
  the import folder and the library share one mount: keep `content/` and
  `import/` under the one folder mounted at `/media`. Otherwise it copies. The
  card says which.
- **Clean-up.** **Remove imported files** takes a file out of the import folder
  a set number of days after it imported. A file still waiting, or one that
  failed, stays. Failed files are counted on the card, with a **Retry**.

![Settings › Import: the import folder, its watch and clean-up, and the last pickup](docs/screenshots/import-settings.png)

### From a Hydrus export folder

Hydrus can keep a folder up to date with a search's files under **file →
export folders**. Point one at a folder inside the import folder
(`import/<artist>/` or `import/collections/<name>/`) and have it write a tag
sidecar beside each file: a `.txt` with one tag per line, or a `.json`, named
`<file>.<ext>.txt` or `<file>.<ext>.json` (Hydrus's default naming; leave its
"remove file extension" option off).

Hydrus keeps its own copy, so the library's link is the second name for those
bytes, not a third copy. Its tags are not applied: turn on **Hydrus tags**
under **Settings → Features → Tagging → Sidecar tags** and they appear
among a picture's suggestions, marked as coming from Hydrus, for you to accept
or dismiss. A re-export that changes a file's tags updates those suggestions.

## What it does

- **Gallery and browsing.** Images, videos and multi-page works, organised by
  artist, tag, post and series. A newest-first feed of what just arrived as the
  front page, a random Showcase, a filterable gallery, a similarity-driven
  Explore view, and a page-turning reader for series that opens where you
  left off.
- **Folder import.** Reads files and the gallery-dl-style JSON sidecars any
  downloader writes beside them, so each picture keeps its post: title, text,
  date and where it came from. A Hydrus export folder works too, its tags
  offered as suggestions.
- **ML tagging.** Runs image models in-container to suggest tags, group
  characters, find near-duplicates and power similarity search. Suggestions are
  reviewable — it proposes, you confirm, and it learns which proposals you keep
  rejecting. It ships switched off: turn it on under Settings → Status when
  you want it, and it fetches its model weights then.
- **Find a picture you have.** Drop a picture on the gallery, or use **Find a
  picture** in its filter bar, to see whether the library has that file, a
  copy of it in another size, or pictures that look like it. The dropped
  file isn't kept. The look-alikes need search by description switched on.
- **Character pages.** Each character has a page with the pictures character
  matching uses as its references, who draws it and how often, and how many
  pictures were tagged by people and by the matcher. A wrong reference is
  taken off from there. Open one from a character tag's menu or its card in
  **Browse → Tags**.
- **Words in pictures.** With the GPU agent, Curator reads the text in
  every picture, so you can find a page by a line from it. Where the same
  picture came from several posts, such as a translated release, the copy in
  your language leads. See [Words in pictures](#words-in-pictures).
- **Deduplication and provenance.** Everything that arrives is hashed and
  deduplicated by content, and every file keeps a record of where it came
  from.
- **Releasing to others.** Viewers see only what you release to them: an
  artist, a collection or a post you write, to everyone or to a group, each
  from a date you choose. A read-only link shows one collection or post to
  anyone who has it, no account needed.
- **Maintenance.** Backups, library audits, thumbnail and embedding backfills,
  orphan cleanup — all from the UI, all as background jobs you can watch.

![A picture open in the viewer, with the post it came from and its tags](docs/screenshots/image.png)

### Showing your art to others

Admins and editors see the whole library. A viewer sees nothing until it is
released to them, so art goes out at the pace you choose: to a group first,
say, and to everyone a week later.

**Who.** A release goes to everyone signed in, to a group, or to one account.
Groups are named sets of accounts, kept under **Settings → People → Groups**;
an invite can name the groups the new account joins.

**From when.** Each release has a date. Leave it empty and it opens now; set a
later one and it opens by itself when that date passes, with nothing to run
then. Several releases on one thing are how early access works: a group from
today, everyone from next month.

**What.** A picture reaches a viewer through any of three things:

- **An artist.** The artist's **Management** tab has *Who can see this
  artist*. To release many at once, use **Release…** on **Browse → Artists**;
  it replaces each chosen artist's releases with the ones you pick.
- **A collection.** Its owner shares it from the collection's **Share**
  dialog: who can see it and from when, and who else may change it. A
  collection an editor or admin owns releases its pictures. One a viewer makes
  can be shared with chosen accounts, and shows them only what they could
  already see.
- **A post.** **Posts → New post**: a title, some words, the pictures (add them
  from a gallery selection) and a cover. *Who can see it* releases it like
  anything else, and a post released to a viewer shows its pictures too.

**What stays hidden.** **Keep from viewers**, in a picture's menu when it is
open large, hides that one picture from viewers whatever its artist,
collections and posts say. Editors and admins still see it.

**An artist's profile.** The top of an artist's **Management** tab holds its
profile: a bio, links (a shop, a social page, a Patreon), a banner and an
avatar, both chosen from the artist's own pictures. Anyone who can see the
artist sees the profile on the artist page, and the avatar on artist cards.
A banner-tagged picture can be the profile's banner, though the gallery keeps
it out; a picture kept from viewers can't be either. **Your own work** marks
the artist as yours: it is badged, and listed first for viewers on
**Browse → Artists** and Home. It changes nothing about who sees it.

**What a viewer sees.** Every page holds only what has reached them: the
gallery, Browse, tags, artists, search, suggestions and counts. Their front
page is **Home**: the posts released to them, newest first, and the artists
and collections that have just opened. To check what is out, open
**Settings → People → Releases → What viewers can see**, which lists every
release and how many pictures are kept from viewers.

**Pages still to come.** A series is the one place a viewer sees that there
is more. A page not released to them yet shows in its place as a heavily
blurred copy with a lock; a chapter with none of its pages released is one
locked card; a series with none released still appears, with a blurred
cover. The blur is made on the server, so the page itself never reaches
them. A picture kept from viewers isn't shown this way: it isn't coming. To
leave such pages out instead, turn off **Settings → Features → Series →
Show pages readers can't open yet**, or choose per series on its editing
screen.

### Share links

A share link shows one collection or one post to anyone who has it, read-only,
without an account. Make one from the **Links** section of a collection's
**Share** dialog (its owner, or **Links** above the collection for an editor
or admin it lets change it) or a post's editor (any editor or admin): give it
a name if you like, and choose how long it works, from one day to until you
turn it off. It is copied as it is made and shown only then; Curator keeps a
fingerprint of it, not the link itself, so a lost link is replaced by making
a new one.

What a link shows: the item's title, its text, and its pictures, each of which
opens large. It leaves out pictures kept from viewers and everything outside
the item. An item that is scheduled shows only its title and the date it
opens; one with no releases at all opens through its link straight away,
drafts included, because the link is how it is shared. Search engines are
asked not to list the page, and the link is not passed on to sites it links
to.

To stop a link, open the same **Links** section, choose **Turn it off** from
its menu, and confirm; the menu also changes how long it works. A link that
is turned off, has expired or never existed shows *This link doesn't work*.
A link can't be turned back on.

### Words in pictures

**Reading them.** Turn on **Settings → GPU & models → Read the text in
pictures**. It needs the [GPU agent](#the-gpu-agent): every still picture is
queued for it, and new pictures each hour after that. The first time the agent
reads one, it downloads its text reader (PP-OCRv5, about 180 MB, from
ModelScope), and while reading it uses about 6 GB of the card's memory. The
card shows how many pictures are read, how many have words, and which
languages were found. Under it, **Re-read Japanese pages with manga-ocr**
has the agent read again each line on a page named Japanese with a reader
made for Japanese comic lettering (a second download, about 450 MB from
Hugging Face, and 0.8 GB more of the card's memory).

**Finding them.** Type in the gallery's filter box and pick *words written in
the picture*. A picture matches when its text holds every word you typed, in
any case and in any order, and a word counts inside a longer one too, so
Japanese and Chinese, written without spaces, are found. It works alongside
every other filter and can be kept as a saved search. A viewer finds only
pictures released to them.

**Your language on top.** With **Stack posts and their copies** on, in the
gallery's layout menu, copies of the same picture from different posts, such
as an original and its translation, fold into one tile.
**Settings → Features → Posts → Preferred languages** is an ordered list; the
copy whose text is in the first language on it leads its stack, and without a
match the earliest copy does. A picture's language comes from the translation
service below, so this needs it set up.

**Translation service.** **Settings → Features → Posts → Post translation**
translates non-English post titles and descriptions, and names the language
of each picture's text. Point it at a self-hosted
[LibreTranslate](https://libretranslate.com) server run without an API key, or
any service that speaks its API, at the root or under `/v1`. Nothing is sent
anywhere until you set its URL.

### The GPU agent

Optional, and separate. If you have a desktop with a graphics card, you can run
an agent on it that leases ML jobs from Fabled Curator over HTTP, does them on
the GPU, and hands the results back. It never touches the database or Redis, so
it is safe to run somewhere the rest of the stack is not.

Run it for a burst of tagging, stop it to get your card back. It deploys from
`agent/docker-compose.yml`, not the main stack — see
[agent/README.md](agent/README.md).

## Backing up and restoring

Backups live under **Settings → Backups**. With nothing else set
up, the database is dumped nightly into `./config/backups`, which is on the
same disk as what it protects. Images and attachments are backed up only to an
off-site destination.

To keep a copy off the machine, set up an off-site destination on the same
screen: any S3-compatible bucket (MinIO, Garage, AWS S3, Backblaze B2) and a
key that may add and read objects. Each night Fabled Curator then sends the
database as a dated dump under `database/`, and every image and attachment
once, named by its fingerprint, under `media/`. It never deletes from the
bucket; the bucket's own retention thins old dumps. The dump goes uncompressed,
so it takes several times the room of a compressed one; in return, a
deduplicating tool that copies the bucket on (restic, borg) sends only what
changed since the night before, not the whole dump. The first copy of a large
library takes hours; a restart along the way carries on where it stopped
rather than starting over.

Once a week the bucket is checked against what was sent, and anything missing
goes again in the next run. When the newest database backup is more than a day
old or failed, or the check found files missing, the **Backups** row on
**Settings → Status** and the dot beside the brand turn amber and say why.

**Test a backup** proves a dump restores without touching your install: the dump
is loaded into a separate, temporary database on the same Postgres server,
every table is checked against the row counts recorded as the dump was taken,
the copy is brought up to this version, and then it is deleted. It needs about
as much free space on the database's disk as the database itself, while it
runs. A dump taken before counts were recorded is shown beside the live
database instead.

To rebuild after losing the server, start a fresh install (first boot as
above), enter the same destination, and under **Restore from the bucket** choose
a dump. The database is replaced, then every file is fetched back to its place
and checked against its fingerprint as it arrives; progress shows on the same
screen. **Fetch missing files** does only the second half, for a library that
lost files but kept its database.

If the web page isn't reachable, the same restore runs from a shell:

```bash
docker compose -f docker-compose.single.yml exec fabledcurator python -m backend.app.scripts.restore list
docker compose -f docker-compose.single.yml exec fabledcurator python -m backend.app.scripts.restore database --dump latest --yes
```

On the multi-service stack, the same commands run in the `web` service.

On an install with no destination saved yet, add `--endpoint`, `--bucket` and
`--access-key`, and put the secret key in `FC_BACKUP_SECRET_KEY` (or type it at
the prompt).

## Upgrading

```bash
docker compose -f docker-compose.single.yml pull
docker compose -f docker-compose.single.yml up -d
```

Migrations run automatically on start. Take a database backup first — Settings →
Maintenance has one — because the schema moves forward and does not move back.

**Upgrading from a release that ran as root:** on the first start, Curator
gives every file in `config/` and `media/content/` to PUID:PGID (default
1000:1000). On a large library that start takes a while, and later starts
skip it. If the owner can't be changed, for example on an NFS export that
maps root to nobody, Curator logs a warning and keeps running as root. Give
the host folders to the user yourself, then restart.

**Which build am I running?** The foot of Settings shows a version and a
channel, and `/api/health` returns the same two fields. Each release is tagged
with its version, as `vYYYY.MM.DD.HHMM`, and its images carry the same version
as a tag beside `:latest`; to stay on one release, put that tag in place of
`:latest` in the compose file.

## Troubleshooting

**Nobody can sign in as an admin.** The only admin forgot their password, or
every admin was disabled. Another admin can set a new password under
**Settings → People**. With no admin left to do it, use a shell in the
container:

```sh
docker compose -f docker-compose.single.yml exec fabledcurator python -m backend.app.scripts.account list
docker compose -f docker-compose.single.yml exec fabledcurator python -m backend.app.scripts.account reset-password <username> --admin
```

It asks for the new password, lets the account sign in again and, with
`--admin`, makes it an admin.

**The first-account page says the time has passed.** It is open for 15 minutes
after each start while no account exists. Restart Curator and open it again.

**The UI loads but nothing ever finishes.** The web app is up and the worker
lanes are not. **Settings → Status** shows each lane and whether it is
answering; `docker compose -f docker-compose.single.yml logs fabledcurator`
prefixes every line with the lane that wrote it. On the multi-service stack,
check that `worker`, `scheduler` and `ml-worker` are running, not restarting.

**`docker compose up` started building instead of pulling.** You left off
`-f`, so the dev override took over. See [Install](#install).

**A file in the import folder never imports.** Check that **Watch this
folder** is on under **Settings → Library**, and that the card says the folder
was found at its path inside the container. A file that failed is counted on
the same card, with a **Retry**.

**Someone else's posts are filed under an artist.** A shared channel brings in
other people's messages. When the post records say who posted them (Discord's
do), the artist's **Management** tab lists the posters under **Posters**. Tick the
ones that don't belong, preview, and confirm to remove their posts and the
pictures found only on them.

## Developing Fabled Curator

For local development, the dev override handles everything:

```bash
docker compose up -d          # note: no -f, so the override applies
```

That builds the images from source, turns on DEBUG logging, and exposes
Postgres and Redis on the host. No `.env` required.
[CONTRIBUTING.md](CONTRIBUTING.md) has the checks a change must pass and how
changes are taken.

Three deployable pieces:

| Piece | Built from | Image | Role |
| --- | --- | --- | --- |
| **Web / workers** | `Dockerfile` | `ghcr.io/fabled-sword/curator` | Quart API + the built Vue SPA in one image. `entrypoint.sh` picks the role: `web`, `worker`, `scheduler`, `ml-worker`, or `all` (every lane under supervisord, the single-container layout). The `maintenance-long` service is a second `worker` pinned to the long-running maintenance queue. |
| **GPU agent** | `agent/Dockerfile` | `ghcr.io/fabled-sword/curator-agent` | Optional desktop-GPU worker (`agent/`). Leases jobs over **HTTP only** — never touches the database or Redis. See `agent/README.md`. |
| **Data** | — | `pgvector/pgvector:pg16`, `redis:8-alpine` | Postgres with pgvector for embeddings; Redis as the Celery broker. |

Each image's version is derived, not chosen: the commit time of the newest
change to that image's *own* files, as `YYYY.MM.DD.HHMM` UTC. A change touching
only `agent/` re-versions the agent and leaves the web image alone.

## License

**GNU Affero General Public License v3.0** — see [LICENSE](LICENSE).

You may run, study, modify and redistribute this software. The condition is
reciprocity: if you distribute a modified version, or **run one as a network
service that other people use**, you must offer those users the corresponding
source under the same licence. That second clause (AGPL §13) is the reason this
licence rather than the GPL — for a self-hosted web application, "distribution"
otherwise never happens, and the obligation would never bite.

Running an unmodified copy for yourself, your household or your organisation
carries no obligation at all. Neither does modifying it privately. The licence
asks something of you only when you hand your modified version to others.

Contributions ship under the same licence — see [CONTRIBUTING](CONTRIBUTING.md).
Security reports: [SECURITY.md](SECURITY.md).
