#!/bin/sh
set -eu

# The agent runs as an ordinary user, not root. The container starts as root
# only to give the model volume (HF_HOME) to PUID:PGID (default 1000:1000),
# then runs the agent as that user. The GPU needs no root: the NVIDIA
# Container Toolkit hands the container device files any user can open.
#
# When the owner cannot be changed, the agent says so and stays root rather
# than start as a user that cannot write its models. PUID=0 runs as root.
if [ "$(id -u)" = 0 ]; then
  PUID="${PUID:-1000}"
  PGID="${PGID:-1000}"
  MODELS="${HF_HOME:-/models}"
  mkdir -p "$MODELS"
  if [ "$PUID" = 0 ]; then
    echo "[entrypoint] PUID=0: running as root"
  elif find "$MODELS" \( ! -user "$PUID" -o ! -group "$PGID" \) \
         -exec chown -h "$PUID:$PGID" {} +; then
    # A home the user can write, for tools that keep settings in one.
    export HOME=/tmp/agent-home USER=agent LOGNAME=agent
    mkdir -p "$HOME"
    chown "$PUID:$PGID" "$HOME"
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$0" "$@"
  else
    echo "[entrypoint] WARNING: could not give $MODELS to $PUID:$PGID," \
      "so the agent is running as root." >&2
  fi
fi

exec "$@"
