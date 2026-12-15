#!/usr/bin/env bash
# Produce the U01 receipts for the frozen candidate into docs/studio/ms1/receipts, then assemble TraceEvidence.csv
# and run the handoff's checker on it. Usage (from the repository root, on a clean tree at the candidate commit):
#   docs/studio/ms1/tools/run_evidence.sh [HANDOFF_ROOT]
# HANDOFF_ROOT defaults to /tmp/opencode/pkg/Agent_Studio_V15_4 (an unpacked copy of the handoff); the candidate
# directory is the sandbox $STUDIO_CANDIDATE (default /tmp/opencode/agent-studio-ms1), built from the same clean commit
# with `STUDIO_CANDIDATE=DIR scripts/studio-candidate.sh build`, which writes its manifests to
# DIR/state/agent-studio/manifests. The installed service is never used here.
set -uo pipefail
cd "$(dirname "$0")/../../../.."
HANDOFF=${1:-/tmp/opencode/pkg/Agent_Studio_V15_4}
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
