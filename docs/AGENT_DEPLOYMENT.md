# Deployment runbook for AI agents

This runbook is for a coding agent (OpenCode, Codex, Claude Code…) asked to install, check, reconfigure, upgrade
or remove Wiki Agent Workspace on a Linux machine on a user's behalf. Every step is non-interactive, has a check
with a clear pass/fail result, and says when the human has to step in. Humans should read
[DEPLOYMENT.md](DEPLOYMENT.md) instead; it covers the same ground in more depth.

Contents: [Ground rules](#ground-rules) · [1 Decide the inputs](#1-decide-the-inputs) ·
[2 Preflight](#2-preflight) · [3 Install](#3-install) · [4 Verify](#4-verify) · [5 Hand over](#5-hand-over-to-the-human) ·
[6 Change the configuration](#6-change-the-configuration) · [7 Upgrade](#7-upgrade-and-roll-back) ·
[8 Optional features](#8-optional-features) · [9 Remote access](#9-remote-access) · [10 Uninstall](#10-uninstall) ·
[11 Failures and fixes](#11-failures-and-fixes) · [12 Done checklist](#12-done-checklist)

## Ground rules

1. **Run as the user who owns the wiki and the agent logins. Never as root.** The installer refuses root. Use
   `sudo` only to install system packages, and only when `sudo -n true` already works or the user has agreed to it.
2. **Never expose the server unauthenticated.** Keep `server.bind = "127.0.0.1"` unless the user asks for a
   LAN/VPN address or a reverse proxy (§9).
3. **The access token is a secret.** Show it to the user only, and never write it into commits, issues, shared
   logs or files other than the config file. Read it when you need it (§5) instead of copying it around.
4. **Don't touch the user's wiki contents.** Only the installer may create the wiki folder, and only when it does
   not exist yet. Never commit, reset or clean inside it.
5. **Keep the user's data.** Never delete `~/.local/share/wiki-agent-workspace` (the state directory) or
   `~/.config/wiki-agent-workspace` unless the user explicitly asks to uninstall *and* to delete data (§10).
6. **Don't hang on prompts.** Always pass `--yes` and every option explicitly. Logins (`opencode auth login`,
   `codex login`, `gh auth login`), sudo passwords, SSH passwords, host-key trust and the GitHub App creation are
   left to the human (§5).
7. **A successful exit code doesn't prove it works.** The installer only warns when the service doesn't come up.
   Always run the checks in §4.
8. Talk to the local server with `curl --noproxy '*'`. A corporate proxy must not handle `127.0.0.1`.

Paths used below (defaults):

| Name | Default | Overridden by |
| --- | --- | --- |
| code checkout (`$WAW_DIR`) | `~/wiki-agent-workspace` | installer `--dir` |
| config file | `~/.config/wiki-agent-workspace/config.toml` (0600: token, server secret) | `WAW_CONFIG` |
| state directory | `~/.local/share/wiki-agent-workspace` (database, snapshots, logs without systemd) | `--state-dir`, `server.state_dir` |
| service | systemd user unit `wiki-agent-workspace.service` | `WAW_SERVICE_NAME` |
| URL | `http://127.0.0.1:8765` | `--bind`, `--port` |

## 1. Decide the inputs

Ask the user only about the items marked *ask*. Use the defaults for everything else and say which defaults you
used.

| Input | Installer option | Default for an agent |
| --- | --- | --- |
| Wiki folder (Markdown files, usually a Git checkout) | `--workspace DIR` | *ask* if no config exists yet; `~/wiki` if the user doesn't care (created as a new Git repo) |
| Agent CLIs to install if missing | `--agents opencode,codex,claude\|all\|none` | `none` if `opencode` or `codex` is already on `PATH`, else *ask* (suggest `opencode`) |
| Optional features | `--with gh,office,dev\|all\|none` | `gh` if the user wants PR Review / PR Development, `office` for Word/PowerPoint/Visio layout, `dev` for PR Development's editor tools; else `none` |
| Port / bind address | `--port N`, `--bind ADDR` | `8765`, `127.0.0.1`; pick another port if 8765 is taken (§2) |
| System packages via sudo | `--no-system-packages` to forbid | allowed only if `sudo -n true` succeeds, else pass `--no-system-packages` (user-level Python/Node are installed instead) |
| Run as a service | `--no-service` to skip | install the service |
| Keep running after logout / start at boot | env `WAW_NO_LINGER=1` to refuse | on (the installer tries `loginctl enable-linger`) |

## 2. Preflight

```bash
uname -s                                   # must be Linux
[ "$(id -u)" -ne 0 ] && echo "not root: ok"
command -v git curl tmux python3 node npm  # what's missing gets installed (tmux and LibreOffice need sudo)
python3 -c 'import sys; print(sys.version_info >= (3, 11))'
sudo -n true 2>/dev/null && echo "passwordless sudo" || echo "no sudo: use --no-system-packages"
ss -ltn 2>/dev/null | grep -q ':8765 ' && echo "port 8765 busy: pass --port"
env | grep -i _proxy                       # behind a proxy these must be exported in the shell that installs
test -f ~/.config/wiki-agent-workspace/config.toml && echo "already installed: this is a re-run or an upgrade (§7)"
```

If the port is taken by an existing Wiki Agent Workspace (`curl -fsS --noproxy '*' http://127.0.0.1:8765/api/v1/health`
answers `{"status":"ok"}`), it is already installed. Don't install a second one: go to §4 or §7.

Behind a proxy, export `https_proxy`, `http_proxy` and `no_proxy` (e.g. `localhost,127.0.0.1`) **before**
installing. The installer, Git, pip and npm use them, and `scripts/service.sh install` writes them into the service
together with `PATH`, `HOME`, CA bundle variables, `CODEX_HOME` and `CLAUDE_CONFIG_DIR`.

## 3. Install

From a checkout of this repository (preferred when you are already working in one):

```bash
cd "$WAW_DIR"
scripts/install.sh --yes --workspace "$HOME/wiki" --agents none --with none
```

Without a checkout:

```bash
curl -fsSL https://raw.githubusercontent.com/EikanWang/wiki-agent-workspace/main/scripts/install.sh \
  | bash -s -- --yes --workspace "$HOME/wiki" --agents none --with none
```

Variants:

```bash
scripts/install.sh --yes --no-system-packages --workspace ~/wiki --agents opencode   # no sudo
scripts/install.sh --yes --workspace ~/wiki --with gh,dev --port 8800                # PR features, other port
WAW_NO_LINGER=1 scripts/install.sh --yes --workspace ~/wiki                          # stop when the user logs out
scripts/install.sh --yes --workspace ~/wiki --no-service                             # build only; start later
```

What it does, in order: prerequisites → clone to `--dir` (only outside a checkout) → wiki folder → agent CLIs →
optional tools → `scripts/setup.sh` (`.venv` from `requirements.lock`, `frontend/dist`, config + token, state
directory) → `scripts/service.sh install` → `scripts/doctor.sh --quick` → it prints the URL and the token. It takes
a few minutes, mostly `pip` and `npm`. Give the command a timeout of at least 15 minutes.

To keep the token out of a transcript that others will see, filter the output:
`scripts/install.sh … 2>&1 | sed -E 's/[A-Za-z0-9_-]{40,}/[redacted]/g'`.

The installer is idempotent. Re-running it keeps the config, the token and the data. Running it again is the
right fix for most broken installs.

Manual install, when the user wants each step separately:

```bash
git clone https://github.com/EikanWang/wiki-agent-workspace.git ~/wiki-agent-workspace && cd ~/wiki-agent-workspace
scripts/setup.sh --workspace /path/to/wiki    # never installs system packages; prints MISSING: lines and exits 1
scripts/service.sh install                    # or scripts/start.sh in the foreground
```

`scripts/setup.sh` options: `--port N --bind ADDR --state-dir DIR --default-provider opencode|codex
--codex-sandbox read-only|workspace-write|danger-full-access --show-token`. `WAW_PYTHON=/path/to/python3.12`
selects the interpreter.

## 4. Verify

Run all four checks. The deployment counts as done only if all of them pass.

```bash
cd "$WAW_DIR"

# 1. Service state: exit 0 = answering, 3 = not answering
scripts/service.sh status

# 2. Health (no login needed)
curl -fsS --noproxy '*' http://127.0.0.1:8765/api/v1/health; echo    # → {"status":"ok"}

# 3. Every feature: exit 0 = no "fail" (warnings are optional features or advice), 1 = problems
scripts/doctor.sh --json > /tmp/waw-doctor.json; echo "doctor exit $?"
.venv/bin/python - <<'EOF'
import json
for c in json.load(open("/tmp/waw-doctor.json")):
    if c["level"] != "ok":
        print(f'{c["level"]:4} {c["area"]}/{c["name"]}: {c["message"]}' + (f'  → {c["fix"]}' if c["fix"] else ""))
EOF

# 4. Authenticated smoke test: log in with the token, read /bootstrap (providers, terminals, wiki root)
URL=http://127.0.0.1:8765
TOKEN="$(.venv/bin/python -c 'from backend.app.config import load_settings; print(load_settings().access_token)')"
JAR="$(mktemp)"
curl -fsS --noproxy '*' -c "$JAR" -H "Origin: $URL" -H 'Content-Type: application/json' \
     -d "{\"token\":\"$TOKEN\"}" "$URL/api/v1/auth/login" -o /dev/null
curl -fsS --noproxy '*' -b "$JAR" "$URL/api/v1/bootstrap" > /tmp/waw-bootstrap.json
rm -f "$JAR"; unset TOKEN
.venv/bin/python - <<'EOF'
import json
d = json.load(open("/tmp/waw-bootstrap.json"))
print("wiki:", d["workspace"]["root"])
print("default agent:", d["default_provider"])
for name, p in d["providers"].items():
    print(f"  {name}: available={p['available']} {p.get('version') or ''} {p.get('error') or ''}")
print("terminals:", d["terminal_info"])
EOF
```

Doctor JSON entries look like `{"area": "core|server|agents|github|optional", "name": …, "level": "ok|warn|fail",
"message": …, "fix": …}`. Treat any `fail` as a blocker. Apply its `fix` and verify again. A `warn` is fine when it
belongs to a feature the user didn't ask for (LibreOffice, code-server, clangd, Claude Code, gh).

When `127.0.0.1:8765` isn't the address, use the printed URL. The doctor accepts `--url URL`.

## 5. Hand over to the human

Report: the URL, where the token is, what you installed, the warnings left, and the steps only the user can do.

- **Token:** `scripts/setup.sh --show-token` prints it again. That command also re-runs setup, which takes a
  minute. The quick way is
  `.venv/bin/python -c 'from backend.app.config import load_settings; print(load_settings().access_token)'`.
  The user pastes the token once at the login page. The cookie lasts 30 days and renews while in use.
- **From another computer:** `ssh -N -L 8765:127.0.0.1:8765 <user>@<host>`, then open `http://127.0.0.1:8765`.
- **Agent logins** (interactive, once): `opencode auth login`, `codex login`, `claude` (first run), `agy` (Google
  Antigravity, if used). If the agents take API keys from environment variables, the user can put the exports in a
  script and set `agents.env_script` (§6).
- **GitHub** (PR Review / PR Development): `gh auth login`. Then, in the app, account menu →
  **Set up “Continue with GitHub”…** → **Create** on GitHub. Signing in with **Continue with GitHub** as the `gh`
  account shows **Reviews**. Commits need `git config --global user.name` / `user.email`.
- **Machines** (develop or chat on another host over SSH): trusting host keys, installing keys with a password, and
  **Set up** all happen in the app's **Machines** view.

After the user logs an agent in, check it with `scripts/doctor.sh` (the agents section) or the §4 smoke test. If
an agent was installed *after* the service, run `scripts/service.sh install` again so the service gets the new
`PATH`.

## 6. Change the configuration

Every key and environment variable is described in [CONFIGURATION.md](CONFIGURATION.md). `config.example.toml` is
the annotated template.

```bash
cd "$WAW_DIR"
cp ~/.config/wiki-agent-workspace/config.toml ~/.config/wiki-agent-workspace/config.toml.bak   # stays 0600
$EDITOR ~/.config/wiki-agent-workspace/config.toml        # edit a TOML key in place; keep the file mode 0600
.venv/bin/python -m backend.app.cli print-config          # parses? effective values (secrets redacted)
scripts/service.sh restart                                # exits non-zero if the server does not come back
scripts/doctor.sh --quick
```

Rules:

- Don't regenerate or change `auth.access_token` / `auth.server_secret` unless asked. Changing them logs every
  browser out.
- Don't edit `~/.config/systemd/user/wiki-agent-workspace.service` by hand: `scripts/service.sh install`
  rewrites it. Re-run that from a shell with the right environment (it restarts only if the unit changed;
  terminals keep running). For extra environment variables, use a drop-in instead
  (`~/.config/systemd/user/wiki-agent-workspace.service.d/*.conf`, then `systemctl --user daemon-reload` and
  restart). Look at the existing drop-ins before you change anything.
- More wiki folders don't need configuration. The user adds them with **＋ Add folder** (or `[[workspaces]]`).
- Several instances on one host: give each its own `WAW_CONFIG`, `--port`, `--state-dir` and `WAW_SERVICE_NAME`.
  One instance with several folders is usually better.

Common edits:

| Goal | Change |
| --- | --- |
| Default agent | `[agents] default_provider = "opencode"` / `"codex"` / `"antigravity"`. A choice made in the app (account menu → **Default agent and model…**) takes precedence |
| API keys for the agents from a script | `[agents] env_script = "~/set_tokens.sh"` (the file must exist; doctor checks it) |
| Codex may / may not edit | `[agents.codex] sandbox = "workspace-write"` / `"read-only"` |
| OpenCode shared with the user's TUI | `[agents.opencode] mode = "server"`, `server_url = "http://127.0.0.1:4096"` (the user runs `opencode serve --port 4096`). Keep `"cli"` if machines are used |
| An SSH development / chat host | `[[development.hosts]]` with `name`, `ssh`, optional `via`, `work_dir` (or let the user add it in **Machines**) |
| AI inline completion in PR Development | `[development.completion]` `base_url`, `model`, `api_key_env` |

## 7. Upgrade and roll back

```bash
cd "$WAW_DIR"
git status --porcelain                        # must be empty, or ask the user about local changes
OLD="$(git rev-parse HEAD)"
# 1. back up the state (consistent while stopped)
scripts/service.sh stop
tar czf ~/waw-state-$(date +%F-%H%M).tar.gz -C ~/.local/share wiki-agent-workspace
cp -p ~/.config/wiki-agent-workspace/config.toml ~/waw-config-$(date +%F-%H%M).toml
# 2. update and rebuild (keeps config, token, data)
git pull --ff-only
scripts/install.sh --yes --no-service --workspace "$(.venv/bin/python -c 'from backend.app.config import load_settings; print(load_settings().workspace_root)')"
# 3. start (database migrations run automatically at startup) and verify (§4)
scripts/service.sh start
scripts/doctor.sh --quick
```

Agent Studio stores are not migrated at startup: after an upgrade that adds a Studio migration, a store shows
*migration required* until it is initialized, which only adds the new tables (data kept). Run, with the server up,
`.venv/bin/python -m backend.app.studio --server auto stores` to see them and
`.venv/bin/python -m backend.app.studio --server auto --store <name> init` for each one (or **Initialize** in the UI).

The backups contain the database and the token: keep them private (`chmod 600`) and tell the user where they are.
If the state directory is large, the user may prefer the API backup instead (account menu → **Download backup**,
or `/api/v1/export`, see [OPERATIONS.md](OPERATIONS.md#backup)). To roll back with it, run
`scripts/restore.sh <file>` with the server stopped and before the `git checkout` below, in place of the `mv` and
`tar xzf` lines. It keeps the secrets, caches and Repo Insights / AI Radar data, which are not in that backup.

If the server fails after the upgrade, check `scripts/service.sh logs` first. To roll back, restore *both* the
code and the data, because migrations only go forward:

```bash
scripts/service.sh stop
git checkout "$OLD" && scripts/setup.sh                       # (a detached HEAD at the old commit)
mv ~/.local/share/wiki-agent-workspace ~/.local/share/wiki-agent-workspace.failed-upgrade
tar xzf ~/waw-state-<stamp>.tar.gz -C ~/.local/share
scripts/service.sh start
```

Move the failed state directory aside rather than deleting it, and tell the user it is there. Terminals (tmux sessions) survive server restarts. Agent turns that were running are marked *interrupted*.

## 8. Optional features

| Feature | Install | Then |
| --- | --- | --- |
| PR Review, PR Development pull requests | `--with gh` (or the distro's `gh`) | human: `gh auth login` and the GitHub sign-in (§5) |
| Word / PowerPoint / Visio layout | `--with office` (needs sudo; LibreOffice Writer, Impress, Draw) | nothing |
| PR Development editor tools | `--with dev`: clangd (sudo), basedpyright (into `.venv`), code-server (`~/.local`) | nothing; the built-in editor works without them |
| Claude Code sessions in Agents | `--agents claude` | human: `claude` once |
| Large wikis (many folders) | `echo fs.inotify.max_user_watches=1048576 \| sudo tee /etc/sysctl.d/90-inotify-watches.conf && sudo sysctl --system` | `scripts/service.sh restart` |

Adding a feature later means running `scripts/install.sh --yes --with … --workspace …` again (from the checkout),
then `scripts/service.sh install` so the service picks up the new `PATH`.

## 9. Remote access

Only on request. Pick one:

- **SSH tunnel** (nothing to change): the user runs `ssh -N -L 8765:127.0.0.1:8765 user@host`.
- **LAN / VPN:** `[server] bind = "<that address>"` (plain HTTP; only on trusted networks).
- **HTTPS reverse proxy** (Caddy / nginx on the same host): proxy to `127.0.0.1:8765`, and set
  `cookie_secure = true`, `trusted_proxies = ["127.0.0.1"]`, `allowed_origins = ["https://<public name>"]`.
  WebSockets (`/api/v1/terminals/*/ws`, `/dev-editor/…`) and SSE (`/api/v1/events`, `/api/v1/jobs/*/events`) must
  not be buffered (nginx: `proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade;
  proxy_set_header Connection "upgrade"; proxy_buffering off;`). Set `gateway_auth = true` and
  `gateway_user_header` only behind a gateway that already authenticates the user.

Verify through the public URL: `/api/v1/health` answers, and a browser login works (cookies need HTTPS when
`cookie_secure = true`). Details: [DEPLOYMENT.md §9](DEPLOYMENT.md#9-remote-access).

## 10. Uninstall

Remove only what the user asked for. In increasing order of loss:

```bash
cd "$WAW_DIR"
scripts/service.sh uninstall                                                     # stop + remove the service
tmux -L "$(cat ~/.local/share/wiki-agent-workspace/tmux-socket)" kill-server     # the app's terminals (kills their processes)
rm -rf "$WAW_DIR"                                                                # code, .venv, UI build
rm -rf ~/.local/share/wiki-agent-workspace     # ONLY if asked: discussions, sessions, snapshots (offer a backup first)
rm -rf ~/.config/wiki-agent-workspace          # ONLY if asked: config and token
```

`loginctl disable-linger "$USER"` only if nothing else of the user's needs lingering (check
`ls ~/.config/systemd/user/` for other services first). The wiki folders, the agent CLIs and their logins are not
affected.

## 11. Failures and fixes

Check the doctor's `fix` field first, then `scripts/service.sh logs` (systemd journal, or
`<state_dir>/server.log` without systemd).

| Symptom | Cause / fix |
| --- | --- |
| `run this as the user who owns your wiki…, not as root` | switch to the user's account; never `sudo scripts/install.sh` |
| `MISSING: …` from setup.sh | install the named tool, or use `scripts/install.sh` (installs user-level Python / Node) |
| `could not find the Node.js download (no internet access?)` | export the proxy (§2), or install Node 20+ yourself |
| `pip` / `npm` errors behind a proxy or TLS inspection | export the proxy and the CA bundle (`SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `NODE_EXTRA_CA_CERTS`), re-run |
| doctor `Browser UI` fail / warn "older than frontend/src" | `scripts/setup.sh` (rebuilds `frontend/dist`) and restart |
| `systemd user services are not available here` | expected in containers / some HPC hosts: the server runs detached (pid file in the state dir). After a reboot run `scripts/service.sh start` (or a `@reboot` crontab line, with the user's consent) |
| service up but `✗ not answering` | `scripts/service.sh logs`; port in use → `--port`; bad TOML → `print-config` shows the error |
| `"unknown API route"` in the browser after an upgrade | the server is older than the UI: `scripts/service.sh restart` |
| doctor `Default agent` fail | install / log in to OpenCode or Codex, set `agents.default_provider`, restart |
| agents / `gh` work in the shell but not in the app | the service lacks `PATH` / proxy: `scripts/service.sh install` from that shell |
| `PROVIDER_AUTH_REQUIRED` in the app | human logs in to the agent again (§5) |
| doctor `tmux (terminals)` warn | install tmux 3.2+ (needs sudo); everything else works |
| doctor `inotify watches` warn / UI banner | raise `fs.inotify.max_user_watches` (§8), restart |
| doctor `Configuration` warn about the mode | `chmod 600 ~/.config/wiki-agent-workspace/config.toml` |

The app's main error codes and banners are listed in [OPERATIONS.md](OPERATIONS.md#troubleshooting).

## 12. Done checklist

- [ ] Running as the wiki's owner, not root; no world-readable secrets (`config.toml` mode 0600)
- [ ] `scripts/service.sh status` exit 0, `/api/v1/health` → `{"status":"ok"}`
- [ ] `scripts/doctor.sh` exit 0; every remaining `warn` explained to the user
- [ ] §4 smoke test: wiki root right, default agent `available=true` (or the user knows which login is missing)
- [ ] Bind address as agreed (`127.0.0.1` unless the user asked otherwise)
- [ ] The user has the URL, the way to get the token, and the list of human steps left (§5)
- [ ] For an upgrade: the backup paths, and the old commit to roll back to
