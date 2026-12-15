#!/usr/bin/env bash
# The Agent Studio MS1 candidate: a separate UI build, state directory, config and port, so the deployed WAW
# (its frontend/dist, state directory and port) is never touched.
#
#   scripts/studio-candidate.sh build      build the UI into $DIR/dist, write $DIR/config.toml and the manifests
#   scripts/studio-candidate.sh stores     create the clean stores: author-wiki, author-perf, diagnostic
#   scripts/studio-candidate.sh start      serve the candidate on 127.0.0.1:$PORT (foreground)
#   scripts/studio-candidate.sh reset STORE   delete and re-create one store (packs re-installed)
#   scripts/studio-candidate.sh manifest   rewrite the manifests and print buildSha256 / catalogSha256
#
# DIR defaults to /tmp/opencode/agent-studio-ms1 (STUDIO_CANDIDATE overrides), PORT to 8790 (STUDIO_PORT).
set -euo pipefail
cd "$(dirname "$0")/.."
REPO=$(pwd)
DIR=${STUDIO_CANDIDATE:-/tmp/opencode/agent-studio-ms1}
PORT=${STUDIO_PORT:-8790}
PY="$REPO/.venv/bin/python"
export WAW_CONFIG="$DIR/config.toml" WAW_STATE_DIR="$DIR/state"
studio() { "$PY" -m backend.app.studio "$@"; }

packs_for() {
  case "$1" in
    author-wiki|diagnostic) echo wiki ;;
    *) echo "" ;;
  esac
}

make_store() {
  studio --store "$1" init >/dev/null
  local p
  p=$(packs_for "$1")
  if [ -n "$p" ]; then studio --store "$1" install-pack $p >/dev/null; fi
  studio --store "$1" packs
}

case "${1:-}" in
  build)
    mkdir -p "$DIR/workspace" "$DIR/state"
    chmod 700 "$DIR"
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
    for s in author-wiki author-perf diagnostic; do
      if studio --store "$s" status >/dev/null 2>&1; then echo "$s exists (use reset to re-create it)"; else make_store "$s"; fi
    done
    ;;
  reset)
    [ -n "${2:-}" ] || { echo "usage: $0 reset STORE" >&2; exit 2; }
    studio --store "$2" reset >/dev/null
    make_store "$2"
    ;;
  manifest)
    studio manifest --out "$DIR/manifests" --dist "$DIR/dist"
    ;;
  start)
    [ -f "$DIR/config.toml" ] && [ -d "$DIR/dist" ] || { echo "run $0 build first" >&2; exit 1; }
    echo "Agent Studio candidate on http://127.0.0.1:$PORT (access token: $DIR/config.toml, [auth] access_token)"
    exec "$PY" -m backend.app.cli --config "$DIR/config.toml" serve
    ;;
  *)
    sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
