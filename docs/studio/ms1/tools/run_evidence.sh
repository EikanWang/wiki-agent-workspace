#!/usr/bin/env bash
# Produce the U01 receipts for the frozen candidate into docs/studio/ms1/receipts, then assemble TraceEvidence.csv
# and run the handoff's checker on it. Usage (from the repository root, on a clean tree at the candidate commit):
#   docs/studio/ms1/tools/run_evidence.sh [HANDOFF_ROOT]
# HANDOFF_ROOT defaults to the tracked handoff at requirements/20261215/Agent_Studio_V15_4; the candidate
# directory is the sandbox $STUDIO_CANDIDATE (default /tmp/opencode/agent-studio-ms1), built from the same clean commit
# with `STUDIO_CANDIDATE=DIR scripts/studio-candidate.sh build`, which writes its manifests to
# DIR/state/agent-studio/manifests. The installed service is never used here.
set -uo pipefail
cd "$(dirname "$0")/../../../.."
HANDOFF=${1:-$PWD/requirements/20261215/Agent_Studio_V15_4}
CAND=${STUDIO_CANDIDATE:-/tmp/opencode/agent-studio-ms1}
export STUDIO_CANDIDATE="$CAND"
MANIFESTS="$CAND/state/agent-studio/manifests"
OUT=docs/studio/ms1/receipts
TOOLS=docs/studio/ms1/tools
mkdir -p "$OUT"

echo "manifests"
cp "$MANIFESTS/build-manifest.json" "$MANIFESTS/catalog-manifest.json" "$OUT/"
if python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1]))["dirty"] else 1)' "$OUT/build-manifest.json"; then
  echo "the candidate was built from a dirty tree; rebuild it from a clean commit first" >&2
  exit 1
fi

echo "M0 reproduction"
"$TOOLS/m0_reproduce.sh" "$HANDOFF" "$CAND" >"$OUT/m0-transcript.txt" 2>&1

echo "first run (the sandbox candidate over HTTP, in its diagnostic store)"
PORT=$(python3 -c 'import tomllib,sys; print(tomllib.load(open(sys.argv[1],"rb"))["server"]["port"])' "$CAND/config.toml")
export STUDIO_PORT="$PORT"
up() { curl -fsS --noproxy '*' --max-time 3 "http://127.0.0.1:$PORT/api/v1/health" >/dev/null 2>&1; }
STARTED=
if ! up; then
  scripts/studio-candidate.sh start >"$CAND/first-run-server.log" 2>&1 &
  STARTED=$!
  for _ in $(seq 120); do up && break; kill -0 "$STARTED" 2>/dev/null || break; sleep 0.5; done
fi
if up && scripts/studio-candidate.sh status; then
  python3 -B "$TOOLS/first_run.py" --out "$OUT/first-run.txt" >/dev/null
  echo "[first run exit $?]"
else
  echo "the candidate server did not start (see $CAND/first-run-server.log)" >&2
  printf '# Agent Studio MS1 first-run record (U01)\n\n## Candidate build and stores\nthe candidate server did not start\n[exit 1]\n' >"$OUT/first-run.txt"
fi
if [ -n "$STARTED" ]; then
  kill "$STARTED" 2>/dev/null
  wait "$STARTED" 2>/dev/null
fi

echo "studio backend tests"
.venv/bin/python -m pytest tests/backend/test_studio_*.py tests/backend/test_schema_doc.py tests/backend/test_docs.py \
  tests/backend/test_skill_packages.py tests/backend/test_workflows*.py tests/backend/test_workflow_*.py -v --timeout 300 \
  -p no:cacheprovider --junitxml="$OUT/studio-pytest.xml" >"$OUT/studio-pytest.txt" 2>&1
echo "[exit $?]" >>"$OUT/studio-pytest.txt"

echo "studio browser tests (the candidate's UI build)"
(cd frontend && WAW_E2E_DIST="$CAND/dist" PLAYWRIGHT_JUNIT_OUTPUT_NAME="../$OUT/studio-e2e.xml" \
  npx playwright test agentstudio --reporter=list,junit) >"$OUT/studio-e2e.txt" 2>&1
echo "[exit $?]" >>"$OUT/studio-e2e.txt"

echo "assemble"
python3 -B "$TOOLS/assemble.py" "$HANDOFF"
