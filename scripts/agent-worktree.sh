#!/usr/bin/env bash
# One isolated checkout per agent task, so several agents can change this repository at the same time.
#
#   scripts/agent-worktree.sh new NAME [--base REF] [--workspace DIR] [--no-setup]
#       a Git worktree on a new branch agent/NAME (from REF, default the branch of the main checkout), with its own
#       .venv, frontend build, config file, port, state dir, service name and browser-test ports (.env.agent).
#       The wiki it serves is a scratch Git folder in its state dir unless --workspace is given.
#       Prints the worktree's path on the last line.
#   scripts/agent-worktree.sh list              the agent worktrees: branch, port, changes, commits ahead / behind
#   scripts/agent-worktree.sh path NAME         the worktree's folder
#   scripts/agent-worktree.sh env NAME          its variables as `export` lines (eval "$(… env NAME)")
#   scripts/agent-worktree.sh token NAME        its access token (for the human: do not paste into shared output)
#   scripts/agent-worktree.sh rm NAME [--force] stop its server and tmux, remove the worktree and its state dir, and
#                                               the branch when merged (--force: also with uncommitted changes)
#
# Environment: WAW_AGENT_WORKTREES (where worktrees go, default <main checkout>-agents next to it),
# WAW_AGENT_STATE_ROOT (their state dirs, default ~/.local/share/waw-agents). The main checkout, its config and its
# state dir (~/.local/share/wiki-agent-workspace) are never touched.
set -euo pipefail
cd "$(dirname "$0")/.."

die() { echo "error: $*" >&2; exit 1; }

MAIN="$(git worktree list --porcelain | sed -n '1s/^worktree //p')"
COMMON="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
WT_ROOT="${WAW_AGENT_WORKTREES:-$(dirname "$MAIN")/$(basename "$MAIN")-agents}"
STATE_ROOT="${WAW_AGENT_STATE_ROOT:-$HOME/.local/share/waw-agents}"
PORT_FIRST=8801

valid_name() { [[ "$1" =~ ^[a-z0-9][a-z0-9._-]{0,39}$ ]] || die "NAME must be 1-40 of a-z 0-9 . _ - (got '$1')"; }

# every agent worktree: "<name> <path>"
agent_worktrees() {
  git worktree list --porcelain | sed -n 's/^worktree //p' | while read -r p; do
    if [ -f "$p/.env.agent" ]; then echo "$(env_get "$p" WAW_AGENT_NAME) $p"; fi
  done
}
env_get() { sed -n "s/^$2=//p" "$1/.env.agent" 2>/dev/null | head -1; }
wt_path() {
  local p
  p="$(agent_worktrees | awk -v n="$1" '$1 == n { sub(/^[^ ]+ /, ""); print; exit }')"
  [ -n "$p" ] || die "no agent worktree named '$1' (see: scripts/agent-worktree.sh list)"
  echo "$p"
}
port_free() {
  python3 -c 'import socket,sys
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try: s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError: sys.exit(1)' "$1"
}

cmd_new() {
  local name="" base="" workspace="" setup=1
  while [ $# -gt 0 ]; do
    case "$1" in
      --base) base="$2"; shift ;;
      --workspace) workspace="$2"; shift ;;
      --no-setup) setup=0 ;;
      -*) die "unknown option $1" ;;
      *) [ -z "$name" ] || die "one NAME only"; name="$1" ;;
    esac
    shift
  done
  [ -n "$name" ] || die "usage: scripts/agent-worktree.sh new NAME [--base REF] [--workspace DIR] [--no-setup]"
  valid_name "$name"
  [ -n "$base" ] || base="$(git -C "$MAIN" symbolic-ref --quiet --short HEAD || git -C "$MAIN" rev-parse HEAD)"
  git rev-parse --verify --quiet "$base^{commit}" >/dev/null || die "unknown base '$base'"
  local branch="agent/$name" wt="$WT_ROOT/$name" state="$STATE_ROOT/$name"
  git show-ref --verify --quiet "refs/heads/$branch" && die "branch $branch exists already (another name, or: git branch -d $branch)"
  [ -e "$wt" ] && die "$wt exists already"

  # the port is picked and the worktree made under a lock: two agents starting at once never get the same port
  exec 9>"$COMMON/waw-agent-worktrees.lock"
  flock 9
  local used port
  used=" $(agent_worktrees | while read -r _ p; do env_get "$p" WAW_AGENT_PORT; done | tr '\n' ' ') "
  port=$PORT_FIRST
  while [[ "$used" == *" $port "* ]] || ! port_free "$port"; do
    port=$((port + 1))
    [ "$port" -lt 8900 ] || die "no free port in $PORT_FIRST-8899"
  done
  mkdir -p "$WT_ROOT"
  git worktree add --quiet -b "$branch" "$wt" "$base"
  cat > "$wt/.env.agent" <<EOF
WAW_AGENT_NAME=$name
WAW_AGENT_BASE=$base
WAW_AGENT_PORT=$port
WAW_CONFIG=$state/config.toml
WAW_SERVICE_NAME=waw-agent-$name
WAW_E2E_PORT_BASE=$((18800 + (port - 8800) * 100))
EOF
  flock -u 9

  mkdir -p "$state"
  if [ -z "$workspace" ]; then
    workspace="$state/wiki"
    if [ ! -d "$workspace/.git" ]; then
      mkdir -p "$workspace"
      printf '# Scratch wiki of the agent worktree %s\n' "$name" > "$workspace/README.md"
      git -C "$workspace" init --quiet
      git -C "$workspace" add README.md
      git -C "$workspace" -c user.name=waw -c user.email=waw@localhost commit --quiet -m "Scratch wiki"
    fi
  fi
  echo "==> $wt on $branch (from $base), port $port, state $state"
  if [ -n "$(git -C "$MAIN" status --porcelain --untracked-files=no)" ]; then
    echo "note: the main checkout has uncommitted changes; the new worktree starts from the last commit of $base"
  fi
  if [ "$setup" = 1 ]; then
    # setup.sh prints a new access token: keep it out of the output (an agent's transcript); `token NAME` shows it
    (cd "$wt" && WAW_CONFIG="$state/config.toml" scripts/setup.sh --workspace "$workspace" --port "$port" \
      --state-dir "$state") | awk -v n="$name" '
        /^Access token/ { print "Access token: in the config file (scripts/agent-worktree.sh token " n ")"; skip = 1; next }
        skip && /^  / { next }
        { skip = 0; print }'
  else
    echo "skipped setup: run scripts/setup.sh --workspace $workspace --port $port --state-dir $state in the worktree"
  fi
  echo "$wt"
}

cmd_list() {
  local any=0
  while read -r name p; do
    [ -n "$name" ] || continue
    any=1
    local branch base port changes ab up="stopped"
    branch="$(git -C "$p" symbolic-ref --quiet --short HEAD || echo detached)"
    base="$(env_get "$p" WAW_AGENT_BASE)"
    port="$(env_get "$p" WAW_AGENT_PORT)"
    changes="$(git -C "$p" status --porcelain | wc -l)"
    ab="$(git rev-list --left-right --count "$base...$branch" 2>/dev/null | awk '{print "+" $2 " -" $1}')"
    curl -fsS --noproxy '*' --max-time 1 "http://127.0.0.1:$port/api/v1/health" >/dev/null 2>&1 && up="running"
    printf '%-20s %-28s :%-5s %-8s %3s changed  %s vs %s  %s\n' "$name" "$branch" "$port" "$up" "$changes" "${ab:-?}" "$base" "$p"
  done < <(agent_worktrees)
  [ "$any" = 1 ] || echo "no agent worktrees (make one: scripts/agent-worktree.sh new NAME)"
}

cmd_env() {
  local p k v
  p="$(wt_path "$1")"
  while IFS='=' read -r k v; do
    [[ "$k" == WAW_* ]] && printf 'export %s=%q\n' "$k" "$v"
  done < "$p/.env.agent"
}

cmd_token() {
  local p
  p="$(wt_path "$1")"
  (cd "$p" && WAW_CONFIG="$(env_get "$p" WAW_CONFIG)" .venv/bin/python -c \
    'from backend.app.config import load_settings; print(load_settings().access_token)')
}

cmd_rm() {
  local name="" force=0
  while [ $# -gt 0 ]; do
    case "$1" in --force) force=1 ;; -*) die "unknown option $1" ;; *) name="$1" ;; esac
    shift
  done
  [ -n "$name" ] || die "usage: scripts/agent-worktree.sh rm NAME [--force]"
  valid_name "$name"
  local p cfg state branch
  p="$(wt_path "$name")"
  [ "$p" != "$MAIN" ] || die "refusing to remove the main checkout"
  if [ "$force" = 0 ] && [ -n "$(git -C "$p" status --porcelain)" ]; then
    die "$p has uncommitted changes (commit them, or rm --force to drop them)"
  fi
  cfg="$(env_get "$p" WAW_CONFIG)"
  state="$(dirname "$cfg")"
  branch="$(git -C "$p" symbolic-ref --quiet --short HEAD || true)"
  if [ -x "$p/.venv/bin/python" ]; then
    (cd "$p" && scripts/service.sh uninstall >/dev/null 2>&1) || true
  fi
  if [ -f "$state/tmux-socket" ] && command -v tmux >/dev/null 2>&1; then
    tmux -L "$(cat "$state/tmux-socket")" kill-server 2>/dev/null || true
  fi
  if [ "$force" = 1 ]; then git worktree remove --force "$p"; else git worktree remove "$p"; fi
  # only a state dir this script made: <state root>/<name>
  if [ "$state" = "$STATE_ROOT/$name" ] && [ -d "$state" ]; then
    chmod -R u+rwX "$state" 2>/dev/null || true
    rm -rf "$state"
  fi
  echo "removed $p"
  if [ -n "$branch" ]; then
    if git branch -d "$branch" >/dev/null 2>&1; then echo "deleted the merged branch $branch"
    else echo "kept the branch $branch (not merged; delete with: git branch -D $branch)"; fi
  fi
}

cmd="${1:-}"
shift || true
case "$cmd" in
  new) cmd_new "$@" ;;
  list|ls) cmd_list ;;
  path) [ $# = 1 ] || die "usage: path NAME"; wt_path "$1" ;;
  env) [ $# = 1 ] || die "usage: env NAME"; cmd_env "$1" ;;
  token) [ $# = 1 ] || die "usage: token NAME"; cmd_token "$1" ;;
  rm|remove) cmd_rm "$@" ;;
  *) sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p}' "$0"; [ -z "$cmd" ] || [ "$cmd" = help ] || exit 2 ;;
esac
