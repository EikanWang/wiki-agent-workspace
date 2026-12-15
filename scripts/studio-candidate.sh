#!/usr/bin/env bash
# The Agent Studio MS1 candidate: the three Studio stores of a WAW server and the frozen manifests.
#
#   scripts/studio-candidate.sh stores         create the missing stores author-wiki, author-perf and diagnostic
#   scripts/studio-candidate.sh reset STORE    delete and re-create one store (fresh ids)
#   scripts/studio-candidate.sh status         the server, the three stores, their packs and projects
#   scripts/studio-candidate.sh manifest       write the manifests and print buildSha256 / catalogSha256
#   scripts/studio-candidate.sh build | start  (sandbox only) build the UI and config / serve it in the foreground
#
# Every store gets the same catalog: core plus every capability pack of this build. By default the target is the
# installed WAW service (its configuration: WAW_CONFIG or ~/.config/wiki-agent-workspace/config.toml), with the
# stores in <state_dir>/agent-studio/ and the manifests in <state_dir>/agent-studio/manifests/. Only files under
# <state_dir>/agent-studio/ are written. When the server is running, every store change goes through it.
#
# STUDIO_CANDIDATE=DIR selects a sandbox instead: its own config, UI build (DIR/dist), state and port
# (STUDIO_PORT, default 8790), for tests that must not touch the installed service.
set -euo pipefail
cd "$(dirname "$0")/.."
REPO=$(pwd)
PY="$REPO/.venv/bin/python"
STORES="author-wiki author-perf diagnostic"
SANDBOX=${STUDIO_CANDIDATE:-}
if [ -n "$SANDBOX" ]; then
  DIR=$SANDBOX
  PORT=${STUDIO_PORT:-8790}
  export WAW_CONFIG="$DIR/config.toml" WAW_STATE_DIR="$DIR/state"
fi
setting() { "$PY" -c "from backend.app.config import load_settings as l; s=l(); $1"; }

server_url() { setting 'h="127.0.0.1" if s.bind in ("0.0.0.0","::","") else s.bind; print(f"http://{h}:{s.port}")'; }
running() { curl -fsS --noproxy '*' --max-time 3 "$(server_url)/api/v1/health" >/dev/null 2>&1; }
studio() {
  if running; then "$PY" -m backend.app.studio --server auto "$@"; else "$PY" -m backend.app.studio "$@"; fi
}
available() { studio --store "$1" packs | "$PY" -c 'import json,sys; print(" ".join(json.load(sys.stdin)["available"]))'; }

make_store() {
  studio --store "$1" init >/dev/null
  # shellcheck disable=SC2046
  studio --store "$1" install-pack $(available "$1") >/dev/null
  studio --store "$1" packs
}

manifests_dir() { setting 'print(s.state_dir / "agent-studio" / "manifests")'; }
dist_dir() {
  if [ -n "$SANDBOX" ]; then echo "$DIR/dist"; else setting "print(s.frontend_dist or '$REPO/frontend/dist')"; fi
}

case "${1:-}" in
  build)
    [ -n "$SANDBOX" ] || { echo "the installed service's UI is built by scripts/install.sh (scripts/setup.sh); build is for STUDIO_CANDIDATE sandboxes" >&2; exit 2; }
    mkdir -p "$DIR/workspace" "$DIR/state"
    chmod 700 "$DIR"
    # bytecode left behind by a removed module never ships with the candidate
    "$PY" -c 'import pathlib; [p.unlink() for p in pathlib.Path("backend").rglob("__pycache__/*.pyc") if not (p.parent.parent / (p.name.split(".")[0] + ".py")).exists()]'
    (cd frontend && npx tsc -p tsconfig.json --noEmit && npx vite build --outDir "$DIR/dist" --emptyOutDir)
    if [ ! -f "$DIR/config.toml" ]; then
      umask 077
      cat >"$DIR/config.toml" <<EOF
[server]
bind = "127.0.0.1"
port = $PORT
state_dir = "$DIR/state"
frontend_dist = "$DIR/dist"

[workspace]
root = "$DIR/workspace"

[auth]
access_token = "$("$PY" -c 'import secrets; print(secrets.token_urlsafe(32))')"
server_secret = "$("$PY" -c 'import secrets; print(secrets.token_urlsafe(32))')"

[studio]
store = "author-wiki"
EOF
    fi
    "$0" manifest
    ;;
  stores)
    for s in $STORES; do
      if studio --store "$s" status 2>/dev/null | grep -q '"ready": true'; then echo "$s exists (use reset to re-create it)"; else make_store "$s"; fi
    done
    ;;
  reset)
    [ -n "${2:-}" ] || { echo "usage: $0 reset STORE" >&2; exit 2; }
    studio --store "$2" reset >/dev/null
    make_store "$2"
    ;;
  status)
    echo "server: $(server_url) ($(running && echo running || echo 'not running'); bind $(setting 'print(s.bind)'))"
    setting 'import sys; sys.exit(0 if s.bind in ("127.0.0.1","localhost","::1") else 1)' \
      || echo "note: the server binds a non-loopback address (informational; the installed service's bind is the owner's setting)"
    for s in $STORES; do
      echo "$s: $(studio --store "$s" status 2>&1)"
      echo "$s packs: $(studio --store "$s" packs 2>&1)"
      echo "$s projects: $(studio --store "$s" projects 2>&1)"
    done
    ;;
  manifest)
    "$PY" -m backend.app.studio manifest --out "${STUDIO_MANIFESTS:-$(manifests_dir)}" --dist "$(dist_dir)"
    ;;
  start)
    [ -n "$SANDBOX" ] || { echo "the installed service is started with scripts/service.sh start" >&2; exit 2; }
    [ -f "$DIR/config.toml" ] && [ -d "$DIR/dist" ] || { echo "run $0 build first" >&2; exit 1; }
    echo "Agent Studio candidate on http://127.0.0.1:$PORT (access token: $DIR/config.toml, [auth] access_token)"
    exec "$PY" -m backend.app.cli --config "$DIR/config.toml" serve
    ;;
  *)
    sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
