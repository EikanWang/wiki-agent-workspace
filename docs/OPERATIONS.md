# Operations: logs, backup, restore, moving, troubleshooting

## Logs

`scripts/service.sh logs [-f]` shows the log of the background server (systemd user service: the journal;
otherwise `<state_dir>/server.log`); `scripts/start.sh` in the foreground logs to stdout (uvicorn access log + app
log). Logs never include the access token, cookies, document contents or terminal output.

**First step for any problem:** `scripts/doctor.sh` — it checks the installation, the running server, the agents,
GitHub and the optional features, and prints the fix for each problem (`--json` for scripts). Then
`scripts/service.sh status` / `restart`.

Startup lines worth knowing:

```
terminal reconcile: {'live': 1, 'exited': 0, 'discovered': 0, 'tmux_available': True, 'error': None}
provider opencode: available=True version=1.18.31
provider codex: available=True version=codex-cli 0.155.1
filesystem watcher ready for /path/to/wiki          # may take up to ~1 min on large trees
job <id> waiting for session <id> / acquired / released
workspace root … no longer exists; relocating …     # only after you moved the wiki checkout
```

## What is where

| Data | Location | Notes |
| --- | --- | --- |
| Discussions, sessions, jobs, reading state, review marks, terminal tabs, logins | `<state_dir>/workspace.sqlite3` (+ `-wal`, `-shm` while running) | schema: [SCHEMA.md](SCHEMA.md) |
| Exact bytes of every document version referenced by discussions/previews | `<state_dir>/snapshots/<document_id>/<sha256>.md`, `<state_dir>/snapshots/previews/<preview_id>.md` | |
| Other app-made copies | `<state_dir>/snapshots/`: `attachments/` (files attached to questions), `chats/<folder id>/`, `github/<owner>/<repo>/` (PR copies opened in the reader, CI logs), `dev/`, `radar/` (AI Radar items) | in the backup |
| Agent Studio stores | `<state_dir>/agent-studio/<store>.sqlite3` (+ `-wal`, `-shm` while running), beside `<store>.sqlite3.packages/` (the Skill revisions the store materialised), `<store>.sqlite3.principals.json` (its principals' tokens, mode 0600) and `<store>.sqlite3.secrets/` (the local secrets you wrote there) | the databases are in the backup; the packages (rebuilt when needed), tokens and secrets are not |
| Skills | `<state_dir>/agent-systems/skills/` (the app's own skills, made in Teams), `<state_dir>/skill-library/` (published Skill revisions and their model checks), `<state_dir>/skill-packages/` (Skill drafts) | in the backup |
| Work folders of agents | `<state_dir>/agent-systems/runs/<run>/` (the shared folder of a Teams run), `<state_dir>/task-forces/<store>/<mission>/` (an Agent Studio mission's work folders) | the agents' working files; not in the backup |
| Text extracted from Word / PowerPoint / Visio / PDF for search | `<state_dir>/search/` (`index.sqlite3`, `text/`) | cache; refilled in the background |
| PR Review cache | `<state_dir>/github-cache/` (or the folder set in ⚙ → Cache) | private repository data: mode 0700 / 0600; capped (2048 MB by default) |
| GitHub quota shared between server processes | `<state_dir>/github-rate.json`, `github-rate.lock` | safe to delete while stopped |
| Repo Insights and AI Radar data | `<state_dir>/insights/`, `<state_dir>/radar/` (or their `data_dir` setting), `<state_dir>/radar-people/` (People: private, mode 0700); keys in `<state_dir>/insights-secrets.json` (mode 0600) | summaries, reports, fetched items, app-owned clones; not in the backup |
| PR Development on this server | `<state_dir>/dev/`: `worktrees/` (or `[development] worktrees_dir`), `src/` (clones), `logs/`, `run/`, `code-server/` (editor profile), `vsix/` | worktrees hold uncommitted work; not in the backup |
| Temporary work folders | `<state_dir>/previews/` (preview copies of a folder), `<state_dir>/priority-work/`, `<state_dir>/workflow-sandbox/` (the scratch folders of workflow and Agent Studio agent calls), `<state_dir>/export-…/` (during an export) | |
| Background server without systemd | `<state_dir>/server.log`, `<state_dir>/<WAW_SERVICE_NAME>.pid` | |
| Layout-view renders (PDFs of Office files) and LibreOffice profiles | `<state_dir>/renders/`, `<state_dir>/lo-profiles/` | cache, capped by `[office] cache_mb`; safe to delete at any time; not in backups. Contains rendered copies of your documents: same confidentiality as the wiki |
| App-owned tmux socket name / config | `<state_dir>/tmux-socket`, `<state_dir>/tmux.conf` | socket lives in `/tmp/tmux-<uid>/<name>` |
| Config incl. secrets | `~/.config/wiki-agent-workspace/config.toml` (or `WAW_CONFIG`) | mode 0600 |
| Code, Python venv, built UI | the repository (`.venv/`, `frontend/dist/`) | rebuildable with `scripts/setup.sh` |
| Folders added in the UI | `workspaces` table in the database | no config entry needed; removing a folder keeps its data |
| Keys of the one-click GitHub sign-in setup | `<state_dir>/github-signin.json` (mode 0600) | client ID/secret of the GitHub App it created and the allowed account; `config.toml` `[auth.github]` wins; delete to undo |
| Named workspaces (sets of folders) | `named_workspaces` table; terminal tabs reference them | deleting one keeps folders, data and running terminals |
| Your wiki | `workspace.root` | the app only writes there when you explicitly ask an agent to edit, or apply a preview |
| Provider transcripts | OpenCode's store / `~/.codex/sessions` | independent copies; the app keeps its own Q&A text |
| SSH machines, recipes, benchmark definitions and results | `machines`, `machine_recipes`, `bench_defs`, `bench_runs` tables | machines of `[[development.hosts]]` are only in the config file |
| SSH keys the app logs in with | the server user's `~/.ssh/` | **Create key** in the Machines view writes an ed25519 key there |
| Host keys trusted in the app | `<state_dir>/ssh/known_hosts` | not in the API backup: copy it too, or trust the keys again |
| Shared SSH connections | `<state_dir>/ssh/cm/` (or `/tmp/waw-ssh-<uid>-…` when that path is too long for a socket) | sockets; safe to delete (connections are made again) |
| Logs of machine setup jobs; downloads sent to machines without internet | `<state_dir>/machines/logs/`, `<state_dir>/cache/tools/` | the cache is safe to delete |
| A/B benchmark worktrees while they run | `<state_dir>/bench/<id>/` here, `<work_dir>/bench/<id>/` on a machine | removed after the run |
| On a machine (`work_dir`, default `~/.cache/wiki-agent-workspace`) | `bin/`, `tools/` (setup), `env.sh` (recipes' environment), `recipes/`, `runs/<id>/` (logs of builds, tests, benchmarks), `run/` (short-lived 0600 env files), `src/` (clones), `wiki/` (read-only snapshots), `opencode/` | deleting it is undone by **Set up** again; worktrees there are lost |

## Backup

**While running** — consistent snapshot via the API (also **Download backup** in the account menu, top right):

```bash
# log in once and keep the cookie jar
curl -s -c jar -H 'origin: http://127.0.0.1:8765' -H 'content-type: application/json' \
     -d "{\"token\":\"$(grep access_token ~/.config/wiki-agent-workspace/config.toml | cut -d'"' -f2)\"}" \
     http://127.0.0.1:8765/api/v1/auth/login >/dev/null
curl -s -b jar http://127.0.0.1:8765/api/v1/export -o waw-backup-$(date +%F).tar.gz
```
The archive contains `workspace.sqlite3` (a consistent `sqlite3 .backup` copy), `snapshots/`, the same kind of copy
of each Agent Studio store (`agent-studio/<store>.sqlite3`) and the skills (`agent-systems/skills/`,
`skill-library/`, `skill-packages/`). Each database is consistent in itself; they are copied one after the other. The
archive has no config, no secrets files (Agent Studio's principal tokens and `.secrets/` included), no caches (a
store's `.packages/` are made again when needed), no Repo Insights / AI Radar data, no work folders (worktrees, Teams
runs' shared folders, `task-forces/`, `workflow-sandbox/`) and no `ssh/known_hosts`. The app goes on working while it
is made: only the copy of `workspace.sqlite3` holds up the app's writes, for as long as copying that file takes. It
is made in a temporary folder of the state directory (`export-…`, removed when the download starts), so that disk
needs about the archive's size free. AI Radar's **People** (the
owner's private monitoring) are stripped from the database copy — the people, their fetch state and marks, and the
private discussions of their posts (documents, threads, messages, jobs and their snapshot files) — so a backup never
carries them; copy `<state_dir>/radar-people/` yourself if you want them.

**While stopped** — just copy the folder: `tar czf waw-backup.tar.gz -C ~/.local/share wiki-agent-workspace`.
A clean stop checkpoints the write-ahead log, so `workspace.sqlite3` alone is complete; include the `-wal` file
anyway if you copy a running instance by hand.

Also back up the config file (token + server secret) if you want logins to survive a restore.

## Restore

```bash
scripts/service.sh stop                               # or Ctrl-C
mkdir -p ~/.local/share/wiki-agent-workspace
tar xzf waw-backup-2026-11-05.tar.gz -C ~/.local/share/wiki-agent-workspace   # workspace.sqlite3, snapshots/, agent-studio/, the skill folders
scripts/service.sh start                              # or scripts/start.sh
```
Migrations run automatically if the backup came from an older version. Agent Studio's principal tokens are not in the
backup: `.venv/bin/python -m backend.app.studio --server auto --store <name> init` gives a restored store new ones
(and keeps its data).

## Moving or cloning an installation

The state directory is self-contained and all internal references are relative to it.

1. Stop the server.
2. Copy the state directory (`cp -a` / `rsync -a`) to its new place, and the config file if changing machines.
3. In the config set `server.state_dir` (and `workspace.root` if the wiki moved).
4. Start. Documents, discussions, reading positions, versions and *Recent* are back.

Rules the app applies when `workspace.root` (the primary folder) differs from what the database knows:

- Old root **no longer exists** and it was the only folder → its workspace record is relocated to the new root
  (logged). Document identities and discussions follow the moved checkout.
- Otherwise (old root still exists, or several folders are known) → a new workspace record is created; the other
  folder's data stays untouched and reappears when that folder is configured or added again.

Additional folders added from the UI are stored by absolute path. If such a folder moved, it is listed as *missing*
in the file tree: remove it and add the new location (its old discussions stay attached to the old record), or move
the folder back.

Terminals: on the **same host**, the tmux socket name travels with the folder (`tmux-socket`), so live sessions
reattach after the move. On another host, running processes obviously don't move; tabs show `exited` and can be
dismissed.

## Routine maintenance

- Database size grows with discussions and job events (a few KB per turn) and with snapshots (one copy of a
  document per distinct version it was seen in). Nothing is auto-deleted. Prune with SQL if ever needed (delete
  `job_events` of old completed jobs; snapshots not referenced by `document_versions.snapshot_ref` or
  `previews.proposed_snapshot_ref` can be removed).
- `idempotency_keys` are purged after 24 h automatically; `login_sessions` on logout or expiry.
- Caches clean themselves: renders are capped by `[office] cache_mb`; the PR Review cache drops PRs closed or merged
  more than 7 days ago, then the oldest, to stay under its cap (⚙ → Cache). `renders/`, `search/` and `github-cache/`
  can be deleted while the server is stopped.
- Inspect data directly: `sqlite3 ~/.local/share/wiki-agent-workspace/workspace.sqlite3` (see queries in
  [SCHEMA.md](SCHEMA.md)). Prefer the API or a stopped server for writes.

## GitHub API quota

`GET /api/v1/github/rate` shows the quota, what waits and the top consumers; the log lines are `waw.github.rate`. Details: [GITHUB_RATE_LIMITS.md](GITHUB_RATE_LIMITS.md).

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Browser can't reach `http://host:8765` from another machine | Server binds to `127.0.0.1` by default. Use an SSH tunnel, or set `server.bind = "0.0.0.0"` and restart. Check `ss -ltn \| grep 8765` and the host firewall. |
| A machine shows **unreachable** right after several **Host keys** scans or failed checks, then recovers | OpenSSH 9.8+ servers briefly shut out an address that opens many connections without logging in (`PerSourcePenalties`; `penalty:` in the server's log). Wait a minute and **Check** again. The app keeps its own scans to a minimum. |
| **host key changed** | The machine (or a bastion) presents another key than the one trusted. If it was reinstalled, compare the new fingerprint under **Host keys** and **Trust** it; otherwise stop and ask its administrator. Config-file hosts: `ssh-keygen -R <host>` and log in once in a terminal. |
| **login refused** | The key is not in the machine's `authorized_keys`: **Install key**. For a config-file host, `ssh <host> true` in a terminal shows what ssh does. |
| `HOSTKEY_MISMATCH` when trusting keys | The host presented other keys between the scan and **Trust**. Check the fingerprints again. |
| `HOSTKEY_SCAN_FAILED` | `ssh-keyscan` could not read the host's keys (host down, wrong port, a bastion on the way unreachable). The message has ssh's reason. |
| `MACHINE_READ_ONLY` | The machine comes from `[[development.hosts]]`: edit it in the config file; accept its host key with `ssh <host>` once in a terminal. |
| `NO_SSH_KEY` on **Install key** | The server user has no key in `~/.ssh`: create one in the Machines view first. |
| `SSH_OPTION_NOT_ALLOWED` | Only some `ssh -o` options can be set for a machine added in the app; the message lists them. Others go into `~/.ssh/config` or a `[[development.hosts]]` entry (`ssh_args`). |
| `MACHINE_UNREACHABLE` / `DEV_HOST_UNREACHABLE` | ssh to the machine failed; the message has ssh's last line. **Check** it in the Machines view (see **host key changed** / **login refused**). |
| `MACHINE_NOT_FOUND` / `DEV_HOST_UNKNOWN` | The machine was removed or renamed. Add it again in the Machines view, or pick another one for the workspace. |
| `MACHINE_IN_USE` | Development workspaces on it, or machines reached through it (`via`), still use it; the message names them. Remove or archive those first. |
| `MACHINE_IS_BASTION` | Bastions are only passed through: open folders, probe and set up the machines behind them. |
| `WIKI_NOT_OPEN` / `WIKI_SNAPSHOT_FAILED` | A PR Development workspace on an SSH host needs its reference wiki folder open in this window to copy it there; open the folder, or read the copy error in the message. |
| `EDITOR_UNAVAILABLE` / `EDITOR_START_TIMEOUT` | code-server is not installed (on the host: **Machines → Set up**), or did not start within 90 s; the message has the end of its log (`<state_dir>/dev/logs/editor-<id>.log`). The web editor works without it. |
| `TMUX_UNAVAILABLE` | tmux is missing on the server (or on the machine, for a machine's terminal). Install tmux 3.2+. |
| `MACHINE_BUSY` when starting a build or test | A benchmark holds that machine (`exclusive = true`, the default). Wait for it or stop it in **Benchmarks**. |
| A benchmark run says a metric was not found | The JSON path or regex matched nothing in the output: **Output** in the run shows what the command printed between the `@@waw-bench` marks. |
| Set up fails at a recipe | Its log (Set up → the job) shows the script's output; **Run** runs that recipe again after a fix. Package installs need password-less sudo; otherwise the job shows the command for an administrator. |
| Commands to a machine hang after it was rebooted or its network changed | A stale shared connection: editing the machine (or deleting `<state_dir>/ssh/cm/`) closes it. |
| GitHub / `gh` / agent errors like "could not connect", "timed out", "certificate" only when the app runs them (fine in your shell) | The systemd service lacks your proxy, CA certificates or `PATH`. Run `scripts/service.sh install` again from a shell that has them; it writes them into the service and restarts it (see DEPLOYMENT §4). |
| Browser shows a proxy "Access Denied" page | The browser sent the private address through a corporate proxy. Add the host/IP to the proxy bypass (`no_proxy`) list, or use the tunnel. |
| `403 ORIGIN_NOT_ALLOWED` / `CSRF_INVALID` | Browser `Origin` doesn't match the `Host` the server sees (reverse proxy rewriting Host, or different hostname/port). Add the public origin to `allowed_origins`, set `trusted_proxies` so `X-Forwarded-Host` is honoured, or open the UI via the same URL the API uses. |
| Login works, then immediately logged out behind HTTPS | `cookie_secure` mismatch or proxy not forwarding cookies. Set `cookie_secure = true` for HTTPS, `false` for plain HTTP. |
| "tmux is not installed" banner; no terminals | Install tmux 3.2+ and restart. Reader and discussions work regardless. |
| Terminal tab shows `(exited)` | The shell ended (`exit`, crash, host reboot). Dismiss it with `×` / **Clear exited** and create a new one. Never auto-replaced, by design. |
| Ctrl+T / Ctrl+W / Ctrl+N open or close browser tabs instead of reaching the terminal | Browsers reserve these in normal tabs; pages cannot override them. Use **⛶ Full screen** (keyboard capture in Chrome/Edge; hold Esc to leave), **Keys ▾**, or sticky **Ctrl** then the key. |
| Terminal shows garbled non-ASCII | Server locale is not UTF-8 and no UTF-8 locale exists on the host (`locale -a`). Install one (e.g. `C.UTF-8`); the UI banner reports which locale is used. |
| "inotify watch limit … exhausted" banner (more likely with several folders: each folder has its own watcher) | Raise `fs.inotify.max_user_watches` (see DEPLOYMENT.md §1). Manual refresh (`↻`) keeps working meanwhile. |
| "filesystem watcher process exited; use manual refresh" (builds before 2026-11-06) | A large change batch arriving in pieces was mistaken for an exit under uvloop. Fixed: the watcher reads partial batches and restarts itself if its process really dies (log: `filesystem watcher … lost …; restarting`). On an old build, restart the server. |
| After a restart the old server process is still running (`pgrep -fa "backend.app.cli serve"` shows two), with its file watchers (builds before 2026-11-08) | Browsers keep a live event stream open, and the server waited for it forever on shutdown. Fixed: shutdown waits at most 10 s, then closes open streams (browsers reconnect). On an old build: `kill` the old PID, then its `multiprocessing` children. Always wait for the old process to exit before starting the new one. |
| "filesystem watcher stopped after 5 restarts" | The watcher process keeps dying. See `server.log` for the reason (`lost: … exit code`); fix it and restart the server. `↻` works meanwhile. |
| Tree shows "Could not refresh" / "cannot reach the server", or ↻ seemed to spin forever (builds before 2026-11-07) | The browser could not reach the server (network, proxy) or, on older builds, the tree flooded it: every file change reloaded every folder ever expanded, including deleted ones (`server.log` full of `GET /api/v1/files … 404`). Fixed: only visible, changed folders reload. Reload the page once; old remembered folders are forgotten automatically. |
| `FILE_NOT_FOUND: <path> not found` right after loading the page (builds before 2026-11-08) | The app reopened a document remembered by an old build without its folder, inside another folder. Fixed: only the folder's own last document or tabs are reopened, and ones that no longer exist are dropped quietly. Reload once. |
| No **Reviews** icon in the sidebar | It is shown only to the server's owner signed in with **Continue with GitHub** (the account `gh auth status` shows on the server). Token logins never see it. If `gh` is logged out, run `gh auth login` and restart. |
| Reviews: "N PR(s) are hidden … SAML single sign-on" | Your `gh` token is not authorized for an organization that enforces SAML SSO. Run `gh auth refresh -h github.com` (or grant access on github.com → Settings → Applications → GitHub CLI), then ↻. |
| Reviews: "GitHub's rate limit is reached" | The queue uses GitHub's search API (30 requests/min); wait a minute. The list is cached 2 min and ↻ within 10 s reuses it. |
| `GH_RATE_LIMITED`: "GitHub API limit: the last N core requests are kept for your own actions; it can go on at HH:MM (UTC+8)" or "GitHub's rate limit is reached; it resets at HH:MM (UTC+8)" | The server keeps the last 2% of each hourly quota (at least 20; 100 of 5000) for your own actions, and waits by itself when the reset is at most 90 s away. Wait until the time shown. |
| `GH_AUTH` / `GH_UNREACHABLE` | The server's `gh` is not logged in (`gh auth login` in a terminal), or the server cannot reach GitHub (network, proxy: see the service row above). |
| `GH_BUSY` / `GH_TIMEOUT` | GitHub answered HTTP 502 or did not answer in time (large queries). Try again; the review list retries with smaller pages by itself. |
| `GH_UNCERTAIN` | A change (comment, review, merge, PR…) got no clear answer from GitHub. Check on GitHub whether it was done before trying again. |
| `PR_EXISTS` | The branch already has an open pull request (Commit panel), or the PR Development workspace already belongs to one. |
| `NOT_GITHUB_OWNER` | Pull requests and Reviews are only for the server's owner signed in with **Continue with GitHub** (see the Reviews row above). |
| Agent review: "the answer has no waw-review block" | The agent answered without the machine-readable comment list (some models ignore it). Ask again, or ask it explicitly to end with the `waw-review` block; nothing was added. |
| "The file watcher is still indexing" banner for a long time | Very large trees (tens of thousands of directories, e.g. `node_modules`, corpora) take a while to register; use `↻` meanwhile. Excluded automatically: `.git`, `node_modules`, `.codex`, `.opencode`, `__pycache__`. |
| Discussion fails with `PROVIDER_AUTH_REQUIRED` | The provider's own login expired or is missing. Log in **in the Terminal tab as the same user** (`opencode auth login` / `codex login`), then **Retry**. The exact provider message is shown. |
| `SESSION_NOT_FOUND` | The provider no longer has that session (deleted/compacted/another machine). Link another session or start a new one from the header; the question is kept. |
| `SESSION_BUSY` / "waiting for session" | Another turn (possibly your interactive TUI) is using that session. Finish it, or answer with a new session. |
| `PROVIDER_UNAVAILABLE` | Executable not found or `--version` fails; the bootstrap error text names the path checked. Fix `agents.<provider>.bin` or PATH for the service user. |
| Codex turn fails with "sandbox read-only" | `agents.codex.sandbox` is `read-only`; set `workspace-write` if you want app-driven edits. |
| Preview: `PREVIEW_UNAVAILABLE` | Workspace too large to copy (512 MiB cap) or provider mode without isolation. Use the direct-edit flow. |
| Apply preview → `409 DOCUMENT_VERSION_CONFLICT` | The file changed after the preview was generated; the newer change was preserved. Refresh and generate a new preview. |
| Selection popover doesn't appear | It appears ~350 ms after releasing the mouse on a non-empty selection inside the document; on touch devices use the native selection then **Ask** / **Ask about selection**. |
| Startup fails with `FOREIGN KEY constraint failed` / `_alembic_tmp_*` table present | An older build ran a SQLite table-rebuild migration with foreign keys on and was interrupted. Current builds run migrations with the pragma off and drop the leftover temp table automatically; just restart. Data is intact (the failed step was rolled back). |
| `Address already in use` at start | Another instance (or something else) uses the port: `ss -ltnp \| grep 8765`; change `server.port`. |
| Jobs show `interrupted` after a restart | Expected: the server stopped while they were running. They are never re-run automatically; click **Retry**. |
| Terminal copy shows "The browser blocked the clipboard" | On plain `http://` (not localhost) a clipboard write needs a recent click/key press. Click **Copy now** in the note or the toolbar **Copy** button; serve over HTTPS (or an SSH tunnel to localhost) to avoid it. |
| Editor: "The file was changed on disk after you started editing" | Someone (agent, terminal, Git) changed the file since you opened the editor. Choose *Overwrite with mine* or *Discard mine, reload*; *Copy my text* keeps your version on the clipboard. |
| `NOT_EDITABLE` | Only Markdown and text/source files can be edited in the browser; Word, PowerPoint and PDF are read-only. |
| `PUSH_REJECTED` | The remote branch has commits you don't have. **Push** never forces: `git pull --rebase` (or merge) in the terminal, then push again. In PR Development, if you rewrote the branch's history yourself (rebase / amend / squash), use **Force push**. |
| `PUSH_STALE` | A PR Development **Force push** was refused because someone else pushed to the branch since it was last pushed or fetched there; nothing was overwritten. Fetch and look at their commits, then rebase onto them. |
| `FORCE_PUSH_PROTECTED` | Force push to the base branch (`main` / `master`) of a workspace that isn't a PR is refused. |
| `PUSH_AUTH` | `git push` was refused by the remote's authentication. Fix credentials/SSH keys in the terminal (`gh auth login`, `ssh -T git@github.com`, credential helper). |
| `GH_UNAVAILABLE` / `NOT_GITHUB` | Pull requests need the GitHub CLI logged in (`gh auth login`) and an `origin` on github.com. |
| `GIT_IDENTITY_MISSING` | Set `git config --global user.name` / `user.email` for the server user; commits are made with that identity. |
| `423 PATH_LOCKED` | The file or a parent folder is locked (🔒). Unlock it in the tree or header, or use your terminal (locks never restrict the shell). |
| `lock_violation` event in a discussion | An app-driven agent turn modified a locked file anyway (OpenCode CLI mode cannot be sandboxed by the app). Review the diff; revert with Git if unwanted. Codex turns on locked files run read-only. |
| "The selected text could not be located…" (`INVALID_ANCHOR`) | The offsets sent by the browser did not match the current file and the quote plus its surrounding context could not be located uniquely (e.g. the passage is repeated verbatim and the file changed while the question box was open). Refresh the document and reselect. |
| `PATH_ESCAPES_WORKSPACE` | Only raised for *writes* through a symlink that points outside the workspace (reads through such links are allowed and flagged in the tree). Edit the real target in your terminal. |
| `UNSUPPORTED_FORMAT` when opening | The reader opens Markdown, text/source, PDF, Word, PowerPoint, Visio and OpenDocument files. Other files are listed with their icon for orientation. |
| `RENDER_FAILED` | The Text view could not parse the Word/PowerPoint/Visio file (corrupt, password-protected, or not Office Open XML). Try the **Layout** view. |
| Layout view: "LibreOffice is not installed" | Install it (DEPLOYMENT.md §1) or set `[office] soffice`, then restart. The Text view works meanwhile. |
| Layout view: "could not be shown" / "did not finish within … s" | LibreOffice failed on this file (damaged, password-protected) or took longer than `[office] timeout`. `server.log` has the reason (`waw.office`). **Try again** re-runs it; raise `timeout` for huge decks. |
| Layout view stays on "Waiting for another document" | `[office] max_parallel` conversions are already running; it starts when one finishes. |
| Layout view: "the file is … MiB" | Above `[office] max_bytes`. Raise it if the server has the memory. |
| `WORKSPACE_NOT_OPEN` / folder shown as *missing* | The folder was removed from the window or no longer exists on disk. Add it again with **＋** in the file tree (data comes back), or remove the stale entry. |
| `ALREADY_OPEN` when adding a folder | That folder (or the same resolved path) is already one of the window's folders. |
| `WRONG_WORKSPACE` | A request tried to read a document through another folder; reload the page (the browser had a stale folder selection). |
| `LAST_WORKSPACE` | The window needs at least one folder: add another before closing this one. Closing a folder of `config.toml` is remembered; **＋** opens it again. |
| `413 DOCUMENT_TOO_LARGE` | The file (or the text saved) is above `[workspace] max_document_bytes` (20 MiB). Raise it, or use the terminal. |
| `410 TERMINAL_GONE` | The terminal's tmux session no longer exists (ended, or the tmux server was killed). Dismiss the tab and create a new one. |
| Lost the access token | `scripts/setup.sh --show-token`. To rotate: edit `auth.access_token` (any random string), restart, log in again. |
