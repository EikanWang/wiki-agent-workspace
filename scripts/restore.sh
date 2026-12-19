#!/usr/bin/env bash
# Put a backup (account menu → Download backup, or /api/v1/export) back into the app's state directory.
#
#   scripts/service.sh stop
#   scripts/restore.sh ~/Downloads/wiki-agent-workspace-backup.tar.gz
#   scripts/service.sh start
#
# It replaces what the backup holds (the database, the snapshots, the Agent Studio stores, the skills…) and keeps
# the rest (tokens and keys, caches, AI Radar's people…); what it replaces is moved to before-restore-<time>-<id>/
# in the state directory. It refuses while the server runs, and checks the whole archive before it changes anything.
# See docs/OPERATIONS.md#restore.
#
# Environment: WAW_CONFIG (another config file), WAW_SERVICE_NAME (default wiki-agent-workspace; one per instance),
# WAW_NO_SYSTEMD=1.
set -euo pipefail
die() { echo "error: $*" >&2; exit 1; }
if [ "$#" -ne 1 ] || [ -z "$1" ]; then sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2; fi
ARCHIVE="$1"
case "$ARCHIVE" in /*) ;; *) ARCHIVE="$PWD/$ARCHIVE" ;; esac  # (before the cd below)
cd "$(dirname "$0")/.."
. scripts/agent-env.sh; agent_env  # in an agent worktree (scripts/agent-worktree.sh): its own config, port and state
NAME="${WAW_SERVICE_NAME:-wiki-agent-workspace}"
[ -x .venv/bin/python ] || die "run scripts/install.sh (or scripts/setup.sh) first"
[ -f "$ARCHIVE" ] || die "no such file: $ARCHIVE"

py() { .venv/bin/python -c "$1"; }
STATE_DIR="$(py 'from backend.app.config import load_settings; print(load_settings().state_dir)')"
URL="$(py 'from backend.app.config import load_settings as l; s=l(); h="127.0.0.1" if s.bind in ("0.0.0.0","::","") else s.bind; print(f"http://{h}:{s.port}")')"
PID="$STATE_DIR/$NAME.pid"

# The server must be stopped: the restore itself also refuses while a process has one of the app's databases open.
STOP="stop it first (scripts/service.sh stop)"
if curl -fsS --noproxy '*' --max-time 3 "$URL/api/v1/health" >/dev/null 2>&1; then
  die "a server answers at $URL: $STOP"
fi
if [ -z "${WAW_NO_SYSTEMD:-}" ] && command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet "$NAME.service" 2>/dev/null; then
  die "the service $NAME is running: $STOP"
fi
if [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  die "the server runs in the background (pid $(cat "$PID")): $STOP"
fi
exec .venv/bin/python -m backend.app.cli restore "$ARCHIVE"
