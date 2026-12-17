#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/agent-env.sh
agent_env WAW_AGENT_BASE WAW_E2E_PORT_BASE
exec .venv/bin/python scripts/check_test_isolation.py "${1:-${WAW_AGENT_BASE:-main}}"
