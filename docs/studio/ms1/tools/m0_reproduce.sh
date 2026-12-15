#!/usr/bin/env bash
# MS1-A01 (F01, F02): reproduce M0 in a disposable directory from the handoff's bootstrap, separately from the
# candidate, and print a transcript. Usage: m0_reproduce.sh HANDOFF_ROOT CANDIDATE_DIR [PORT]
# The candidate check only reads the candidate's stores (status / doctor); nothing is bootstrapped over it.
set -uo pipefail
HANDOFF=$1
CAND=$2
PORT=${3:-8797}
REPO=$(cd "$(dirname "$0")/../../../.." && pwd)
M0=$(mktemp -d /tmp/opencode/m0-XXXXXX)
export STUDIO_DB="$M0/var/m0.sqlite3"
step() { printf '\n## %s\n' "$*"; }
run() { printf '$ %s\n' "$*"; "$@"; printf '[exit %s]\n' "$?"; }
serve_start() { (cd "$M0" && exec python3 manage.py serve --port "$PORT") >"$M0/serve.log" 2>&1 & SERVER=$!; sleep 1.5; head -1 "$M0/serve.log"; }
serve_stop() { kill "$SERVER"; wait "$SERVER" 2>/dev/null; echo "[server $SERVER stopped]"; }

echo "# M0 reproduction transcript"
echo "handoff: $HANDOFF"
echo "disposable M0: $M0"
echo "python: $(python3 --version), sqlite: $(python3 -c 'import sqlite3; print(sqlite3.sqlite_version)')"
step "F01 bootstrap into an empty directory"
run python3 -B "$HANDOFF/reference/baseline/V13/bootstrap.py" "$M0"
echo "generated source files: $(cd "$M0" && find . -type f -not -path './var/*' | wc -l)"
(cd "$M0" && find . -type f -not -path './var/*' | sort)
step "F01 bootstrap refuses a non-empty directory (never over a candidate)"
run python3 -B "$HANDOFF/reference/baseline/V13/bootstrap.py" "$M0"
cd "$M0"
step "F01 doctor"
run python3 manage.py doctor
step "F01 two initializations"
run python3 manage.py init
run python3 manage.py init
run python3 manage.py status
step "F01 the M0 test suite"
python3 -m unittest discover -s tests -v 2>&1 | tail -14
step "F02 key first with 7, then two restarts"
run python3 manage.py enqueue --key first --value 7
serve_start; sleep 1; serve_stop
ID=$(python3 manage.py enqueue --key first --value 7 | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
run python3 manage.py read "$ID"
serve_start; serve_stop
serve_start; serve_stop
run python3 manage.py read "$ID"
step "F02 identical replay returns the same id; reuse with 8 conflicts"
run python3 manage.py enqueue --key first --value 7
run python3 manage.py enqueue --key first --value 8
step "F02 the browser probe (Playwright, Chromium headless) is visible through the CLI"
serve_start
BROWSER=$(node "$REPO/docs/studio/ms1/tools/m0_browser.cjs" "http://127.0.0.1:$PORT/" 12)
echo "browser: $BROWSER"
serve_stop
BID=$(echo "$BROWSER" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
run python3 manage.py read "$BID"
step "Candidate (separate): stores at migration 007, read only"
cd "$REPO"
for s in author-wiki author-perf diagnostic; do
  WAW_CONFIG="$CAND/config.toml" WAW_STATE_DIR="$CAND/state" .venv/bin/python -m backend.app.studio --store "$s" status
  printf '%s projects: ' "$s"
  WAW_CONFIG="$CAND/config.toml" WAW_STATE_DIR="$CAND/state" .venv/bin/python -m backend.app.studio --store "$s" projects
done
WAW_CONFIG="$CAND/config.toml" WAW_STATE_DIR="$CAND/state" .venv/bin/python -m backend.app.studio --store diagnostic doctor
echo
echo "# end"
