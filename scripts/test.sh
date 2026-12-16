#!/usr/bin/env bash
# Run the backend test suite (real git + tmux + fake agent executables) on parallel workers; add --e2e for the
# Playwright browser tests, split into shards that each start their own e2e server on their own port.
#
#   scripts/test.sh [-j N] [--e2e | --e2e-only] [--shards N] [PYTEST_ARGS…]   (test paths in PYTEST_ARGS: only those)
#     -j, --jobs N   pytest workers (default: $WAW_TEST_JOBS, else the number of CPUs up to 48; 1 = one process)
#     --e2e          also run the browser tests (they use frontend/dist: build it after UI changes)
#     --e2e-only     only the browser tests
#     --shards N     browser test shards (default: $WAW_E2E_SHARDS, else the number of CPUs / 4, at most one
#                    per group of specs; 1 = one server on port 8799, as `cd frontend && npx playwright test`)
#
# Each run keeps its temporary files (pytest's tmp_path, the e2e servers' folders) in a TMPDIR of its own: removed
# after a passing run, kept (and named) after a failure. Shard logs and reports go to test-results/e2e/.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/agent-env.sh; agent_env WAW_AGENT_NAME WAW_E2E_PORT_BASE  # an agent worktree: browser-test ports of its own
CPUS="$(nproc 2>/dev/null || echo 4)"
JOBS="${WAW_TEST_JOBS:-$(( CPUS < 48 ? CPUS : 48 ))}"
SHARDS="${WAW_E2E_SHARDS:-$(( CPUS / 4 < 1 ? 1 : CPUS / 4 ))}"
BACKEND=1
E2E=0
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --e2e) E2E=1 ;;
    --e2e-only) E2E=1; BACKEND=0 ;;
    -j|--jobs) JOBS="$2"; shift ;;
    -j*) JOBS="${1#-j}" ;;
    --jobs=*) JOBS="${1#--jobs=}" ;;
    --shards) SHARDS="$2"; shift ;;
    --shards=*) SHARDS="${1#--shards=}" ;;
    *) ARGS+=("$1") ;;
  esac
  shift
done

RUN_TMP="$(mktemp -d "${TMPDIR:-/tmp}/waw-test-XXXXXX")"
export TMPDIR="$RUN_TMP"
RC=0
SHARD_PIDS=()
finish() {
  if [ "${#SHARD_PIDS[@]}" -gt 0 ]; then kill -TERM "${SHARD_PIDS[@]}" 2>/dev/null || true; wait 2>/dev/null || true; fi
  if [ "$RC" = 0 ]; then
    chmod -R u+rwX "$RUN_TMP" 2>/dev/null || true  # some tests leave read-only folders
    rm -rf "$RUN_TMP" || true
  else
    echo "temporary files of this run kept in $RUN_TMP" >&2
  fi
}
trap finish EXIT
trap 'RC=130; exit 130' INT TERM

if [ "$BACKEND" = 1 ]; then
  PAR=()
  [ "$JOBS" -gt 1 ] && PAR=(-n "$JOBS" --dist worksteal)
  WHERE=(tests/backend)
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case "$a" in -*) ;; *) [ -e "${a%%::*}" ] && WHERE=() ;; esac  # test paths given: only those
  done
  .venv/bin/python -m pytest ${WHERE[@]+"${WHERE[@]}"} -q --timeout 120 --basetemp "$RUN_TMP/pytest" \
    ${PAR[@]+"${PAR[@]}"} ${ARGS[@]+"${ARGS[@]}"} || RC=1
fi

if [ "$E2E" = 1 ]; then
  if [ "$SHARDS" -le 1 ]; then
    # in an agent worktree, not the shared port 8799
    if [ -n "${WAW_AGENT_NAME:-}" ] && [ -z "${WAW_E2E_URL:-}" ]; then export WAW_E2E_URL="http://127.0.0.1:$WAW_E2E_PORT_BASE"; fi
    (cd frontend && npx playwright test) || RC=1
  else
    OUT="$PWD/test-results/e2e"
    rm -rf "$OUT"
    mkdir -p "$OUT"
    # every test, to check afterwards that the shards together ran all of them
    (cd frontend && PWTEST_CACHE_DIR="$RUN_TMP/pw-cache-list" npx playwright test --list --reporter=json) >"$OUT/list.json"
    mapfile -t PLAN < <(.venv/bin/python tests/frontend/shards.py plan "$SHARDS" "${WAW_E2E_PORT_BASE:-18800}")
    [ "${#PLAN[@]}" -gt 0 ] || { echo "shards.py planned no shards" >&2; RC=1; exit 1; }
    for line in "${PLAN[@]}"; do
      read -r _ _ filters <<<"$line"
      # Playwright given no spec or test location runs every test: such a shard would repeat the whole suite
      [ -n "$filters" ] || { echo "shards.py planned a shard without specs: $line" >&2; RC=1; exit 1; }
    done
    echo "browser tests: ${#PLAN[@]} shards, logs in $OUT/shard-*/log"
    i=0
    for line in "${PLAN[@]}"; do
      i=$((i + 1))
      read -r port _ filters <<<"$line"
      mkdir -p "$OUT/shard-$i"
      # a transform cache of its own: shards writing one cache at once can read a source map half written, and
      # then their test:line filters match nothing (the tests are left out without an error)
      # shellcheck disable=SC2086  # filters: one word per spec file or test location
      (cd frontend && WAW_E2E_URL="http://127.0.0.1:$port" PLAYWRIGHT_JSON_OUTPUT_NAME="$OUT/shard-$i/report.json" \
        PWTEST_CACHE_DIR="$RUN_TMP/pw-cache-$i" \
        exec npx playwright test --reporter=list,json --output="$OUT/shard-$i/artifacts" $filters) >"$OUT/shard-$i/log" 2>&1 &
      SHARD_PIDS+=("$!")
    done
    for i in "${!SHARD_PIDS[@]}"; do
      n=$((i + 1))
      log="$OUT/shard-$n/log"
      if wait "${SHARD_PIDS[$i]}"; then ok="passed"; else ok="FAILED"; RC=1; fi
      counts="$(grep -E '^ +[0-9]+ (passed|failed|flaky|skipped|did not run|interrupted)' "$log" | tr -s ' ' | paste -sd, - || true)"
      echo "  shard $n ($ok):${counts:- no summary} — $(read -r _ labels _ <<<"${PLAN[$i]}"; echo "${labels//,/ }")"
      if [ "$ok" = FAILED ]; then
        # the list reporter's failure details (numbered "  1) …" blocks), without the e2e server's own log lines
        awk '/^  [0-9]+\) /{p=1} p' "$log" | grep -v '^\[WebServer\]' | sed 's/^/    /'
      fi
    done
    SHARD_PIDS=()
    .venv/bin/python tests/frontend/shards.py check "$OUT" || RC=1
    .venv/bin/python tests/frontend/shards.py record "$OUT" || true
  fi
fi
exit "$RC"
