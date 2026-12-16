# Sourced by the scripts, from the root of the checkout. In a worktree made by scripts/agent-worktree.sh, .env.agent
# gives this checkout its own config file (port, state dir, scratch wiki), service name and browser-test ports, so
# agents working in several worktrees at once never share a server, a database or a tmux server.
# `agent_env` exports them (only the variables named, when given); variables already set in the environment win.
agent_env() {
  [ -f .env.agent ] || return 0
  local k v
  while IFS='=' read -r k v; do
    case "$k" in WAW_[A-Z_]*) ;; *) continue ;; esac
    if [ "$#" -gt 0 ]; then
      case " $* " in *" $k "*) ;; *) continue ;; esac
    fi
    [ -n "${!k:-}" ] || export "$k=$v"
  done < .env.agent
}
