#!/usr/bin/env bash
set -euo pipefail

# RUN AS AN ORDINARY USER, NOT ROOT.
#
# The container starts as root only to give Curator's folders to PUID:PGID
# (default 1000:1000), then runs this script again as that user, and
# everything below runs as it. Set them to the host user that should own the
# library.
#
# The first start after upgrading an install that ran as root changes the
# owner of every file in /config and /media/content that is not the user's
# yet, so on a large library that start takes a while. /config/.owner records
# that the walk finished, and later starts skip it; delete the file to walk
# again, or change PUID/PGID, which walks too.
#
# /media/import is left as it is: it belongs to whatever hands files over, and
# Curator only reads it. A file there owned by another user may be copied into
# the library rather than hard-linked (the kernel's protected_hardlinks); give
# PUID/PGID the downloader's ids to keep linking.
#
# When the owner cannot be changed (an NFS export that maps root to nobody, a
# read-only mount), Curator says so and stays root rather than start as a user
# that cannot write its own files. PUID=0 runs as root on purpose.
give_folders() {
  local owner="$1:$2"
  chown "$owner" /config /media/content || return 1
  if [ "$(cat /config/.owner 2>/dev/null)" = "$owner" ]; then
    return 0
  fi
  echo "[entrypoint] Giving /config and /media/content to $owner (once; a large library takes a while)"
  find /config /media/content \( ! -user "$1" -o ! -group "$2" \) \
    -exec chown -h "$owner" {} + || return 1
  printf '%s\n' "$owner" > /config/.owner && chown "$owner" /config/.owner
}

if [ "$(id -u)" = 0 ]; then
  PUID="${PUID:-1000}"
  PGID="${PGID:-1000}"
  mkdir -p /media/content /media/import \
    /config/thumbs /config/backups /config/secrets /config/cookies /config/models
  if [ "$PUID" = 0 ]; then
    echo "[entrypoint] PUID=0: running as root"
  elif give_folders "$PUID" "$PGID"; then
    # A home the user can write, and a name for tools that ask for one.
    export HOME=/tmp/curator-home USER=curator LOGNAME=curator
    mkdir -p "$HOME" && chown "$PUID:$PGID" "$HOME"
    # The container's stdout and stderr belong to root. supervisord opens
    # /dev/fd/1 again by name for each lane's output, which the user may do
    # only once it owns them.
    chown "$PUID:$PGID" /proc/self/fd/1 /proc/self/fd/2 2>/dev/null || true
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$0" "$@"
  else
    echo "[entrypoint] WARNING: could not give /config and /media/content to" \
      "$PUID:$PGID, so Curator is running as root. Give the host folders to" \
      "that user, or set PUID and PGID to the user that owns them." >&2
  fi
fi

# Defaults to the whole application (see the Dockerfile's CMD). Kept in step
# with that CMD deliberately: they are two doors to the same decision, and a
# disagreement between them would only show up as `docker run --entrypoint`
# behaving differently from `docker run`.
ROLE="${1:-all}"

# CELERY NODE NAME. Every celery role below starts with `-n $CELERY_NODENAME@%h`.
#
# Celery's default node name is `celery@<hostname>`, and in the single-
# container layout all four lanes share one hostname — so all four registered
# as the SAME node. celery's own words for it, observed on run 7319:
#
#   DuplicateNodenameWarning: Received multiple replies from node name:
#   celery@72adc5b706a7
#
# `inspect` then collapses four replies into one dict key and the last one
# wins, so three lanes read as absent and WHICH three varies per call:
#
#   lanes not answering: maintenance_long, ml, worker
#   lanes not answering: maintenance_long, scheduler, worker
#
# That is fatal twice over. The composite healthcheck can never pass, so the
# container is permanently unhealthy; and `pool_grow(destination=[hostname])`
# addresses a lane BY that name, so the UI dial and the autoscaler would have
# resized whichever lane happened to answer rather than the one asked for.
#
# The generated supervisord config sets this per lane. Unset — which is every
# service in the multi-service stack — it falls back to `celery`, exactly
# celery's own default, so `celery@$HOSTNAME` healthchecks there still work.
: "${CELERY_NODENAME:=celery}"

# RECORD THE ROLE, for the image's own HEALTHCHECK to read.
#
# The container is the only thing that knows what it was asked to run, and
# before this every compose and stack file had to restate it as a healthcheck
# of its own. The Dockerfile now declares one check that dispatches on this.
#
# Written ONCE, by the outermost invocation. The `all` role starts the other
# roles through this same script under supervisord, and those children must
# not overwrite the container's role with their own — a lane starting would
# turn the composite check into a web-only one, silently. FC_ROLE is exported,
# so a child sees it set and skips.
#
# Best effort: a read-only /tmp is not a reason to refuse to boot. The
# healthcheck treats a missing file as "nothing to check" rather than as a
# failure, for the same reason.
if [ -z "${FC_ROLE:-}" ]; then
  export FC_ROLE="$ROLE"
  printf '%s\n' "$ROLE" > "${FC_ROLE_FILE:-/tmp/fc-role}" 2>/dev/null || true
fi

# CURATOR'S TWO FOLDERS.
#
# /media is the content folder: content/ (the library) and import/ (where a
# downloader hands off new files). Both sit under one mount so an import can
# hard-link a file into the library instead of copying it: the kernel refuses
# a link between two bind mounts, even of one filesystem. A downloader can
# mount the same host folder and link into import/ the same way.
#
# /config holds Curator's own working files: thumbnails, database backups,
# the credential key, cookies and ML model weights.
#
# Each folder is created when missing.
mkdir -p /media/content /media/import \
  /config/thumbs /config/backups /config/secrets /config/cookies /config/models

# WAIT FOR POSTGRES AND REDIS before doing anything that needs them.
#
# Swarm has no ordering primitive — it ignores `depends_on` entirely — so
# every service in a stack starts at once and this container races its own
# database on every cold deploy.
#
# The multi-service stack hid how sharp that is: a `web` task that failed
# `alembic upgrade head` against a still-initialising Postgres simply died,
# and Swarm restarted it until it worked. Consolidation removes that. Each
# supervisord program gets `startretries=3`, so three quick failures put the
# program in FATAL and leave it there — supervisord keeps running, the
# container keeps running, and the application never starts. It would present
# as a permanently unhealthy container whose image was fine and whose
# database merely took twenty seconds to come up.
#
# Skipped for `shell`, which exists precisely for the case where something
# else is broken and you want a prompt rather than a gate.
case "$ROLE" in
  shell|bash) ;;
  *) python -m backend.app.scripts.wait_for_deps ;;
esac

# WAIT FOR THE SCHEMA in the lanes. web migrates the database before it
# serves; the lanes start at the same moment and would otherwise read tables
# a fresh install doesn't have yet. See wait_for_schema's docstring.
case "$ROLE" in
  worker|scheduler|ml-worker) python -m backend.app.scripts.wait_for_schema ;;
esac
shift || true

case "$ROLE" in
  web)
    # The healthcheck reads this marker and stays healthy while the pid in it
    # is alive: web does not answer until the migration ends, and a container
    # killed for that would roll the migration back and start it over.
    MIGRATING="${FC_MIGRATING_FILE:-/tmp/fc-migrating}"
    echo "[entrypoint] Running alembic upgrade head"
    printf '%s\n' "$$" > "$MIGRATING" 2>/dev/null || true
    if ! alembic upgrade head; then
      rm -f "$MIGRATING"
      exit 1
    fi
    rm -f "$MIGRATING"
    echo "[entrypoint] Starting hypercorn on :8080"
    # create_app is a factory — the `()` tells hypercorn to call it once
    # and serve the returned Quart (ASGI) app, rather than treating the
    # function itself as the application (which it then mis-invokes as WSGI).
    # Default 4 workers (was 2): each worker is one asyncio loop, and a large
    # file download occupies its worker for the transfer — 2 was too few once the
    # GPU agent + the browser's thumbnail grid hit /thumbs concurrently (they
    # queued behind each other). Env-tunable via HYPERCORN_WORKERS.
    exec hypercorn \
      --bind 0.0.0.0:8080 \
      --workers "${HYPERCORN_WORKERS:-4}" \
      --access-logfile - \
      "backend.app:create_app()"
    ;;

  worker)
    QUEUES="${CELERY_QUEUES:-default,import,thumbnail}"
    CONCURRENCY="${CELERY_CONCURRENCY:-2}"
    echo "[entrypoint] Starting Celery worker queues=$QUEUES concurrency=$CONCURRENCY"
    exec celery -A backend.app.celery_app:celery worker \
      -n "${CELERY_NODENAME:-celery}@%h" \
      --loglevel=info \
      -Q "$QUEUES" \
      --concurrency="$CONCURRENCY"
    ;;

  scheduler)
    QUEUES="${CELERY_QUEUES:-maintenance,scan}"
    # Honours CELERY_CONCURRENCY like the `worker` role does. It was hardcoded
    # to 1, which was harmless while only compose started this lane and set no
    # concurrency for it — but the generated supervisord config passes one, and a value silently ignored at boot would leave the
    # lane at 1 until the reconcile sweep noticed, with nothing saying why.
    CONCURRENCY="${CELERY_CONCURRENCY:-1}"
    echo "[entrypoint] Starting Celery beat+worker queues=$QUEUES concurrency=$CONCURRENCY"
    exec celery -A backend.app.celery_app:celery worker \
      -n "${CELERY_NODENAME:-celery}@%h" \
      --beat \
      --loglevel=info \
      -Q "$QUEUES" \
      --concurrency="$CONCURRENCY"
    ;;

  ml-worker)
    # NO MODEL DOWNLOAD HERE. This used to run
    # download_models before celery started, which made every boot of this
    # role reach HuggingFace for ~3.5GB. The app fetches at runtime only
    # for a feature that is "optional and clearly off" — so the fetch moved to
    # the moment the operator ENABLES the lane, where it is visible, retryable
    # and attributable, instead of being a silent precondition of starting.
    #
    # The worker therefore starts with no model present, which is correct: it
    # is not consuming the ml queue until the lane is enabled, and enabling it
    # is what enqueues ensure_models.
    QUEUES="${CELERY_QUEUES:-ml}"
    CONCURRENCY="${CELERY_CONCURRENCY:-1}"
    echo "[entrypoint] Starting ML Celery worker queues=$QUEUES concurrency=$CONCURRENCY"
    exec celery -A backend.app.celery_app:celery worker \
      -n "${CELERY_NODENAME:-celery}@%h" \
      --loglevel=info \
      -Q "$QUEUES" \
      --concurrency="$CONCURRENCY"
    ;;

  all)
    # The single-container layout: hypercorn plus one
    # celery process per lane, under supervisord, in one container beside
    # Postgres and Redis.
    #
    # The config is GENERATED from services/worker_lanes.LANES rather than
    # checked in, so the processes this container runs and the lanes the
    # application believes in cannot disagree — see the generator's docstring
    # for why a static .conf would have been a fifth copy of the queue names.
    #
    # supervisord is PID 1 here and never reads the database. Every lane boots
    # at its LANES default; the reconcile sweep raises it to whatever the
    # operator stored, within one tick. That ordering is deliberate: settings
    # adjust a baseline that already works, and can never prevent a boot.
    CONF="${SUPERVISOR_CONF:-/tmp/supervisord.conf}"
    echo "[entrypoint] Generating $CONF from the lane table"
    python -m backend.app.scripts.gen_supervisord > "$CONF"
    echo "[entrypoint] Starting supervisord (web + worker lanes)"
    exec supervisord -c "$CONF"
    ;;

  shell|bash)
    exec /bin/bash "$@"
    ;;

  alembic)
    exec alembic "$@"
    ;;

  *)
    echo "[entrypoint] Unknown role: $ROLE" >&2
    echo "[entrypoint] Valid roles: all | web | worker | scheduler | maintenance_long | ml | ml-worker | shell | alembic" >&2
    exit 1
    ;;
esac
