# Notes for AI agents

Wiki Agent Workspace is a self-hosted, single-user web app (FastAPI backend in `backend/app/`, React + Vite UI in
`frontend/`) that runs as the user's own Linux account. It reads the user's wikis and drives their agent CLIs.

## Asked to install, configure, upgrade or remove it?

Follow [docs/AGENT_DEPLOYMENT.md](docs/AGENT_DEPLOYMENT.md). It gives the non-interactive commands, the checks
that prove the install works, and the steps only the human can do (agent / GitHub logins, sudo, host keys). The
short version:

```bash
scripts/install.sh --yes --workspace ~/wiki --agents none --with none   # never as root; idempotent
scripts/service.sh status && scripts/doctor.sh                         # both exit 0 = deployed
```

Never expose the server on a public interface. Never print the access token into shared output. Never delete the
state directory (`~/.local/share/wiki-agent-workspace`) unless the user explicitly asks.

## Asked to change the code?

- **Work in a worktree of your own.** Other agents may be changing this repository at the same time. Unless a
  `.env.agent` file is at the root of your checkout (then you are already in one), start every feature or fix with
  `scripts/agent-worktree.sh new <short-task-name>` from the main checkout. Then do all the work in the folder it
  prints on its last line. In OpenCode, move the session there (`tools.opencode.session.move`). Elsewhere, `cd`
  into it and use its paths. Don't edit the main checkout, and don't touch other agents' worktrees
  (`scripts/agent-worktree.sh list`). Skip this only for read-only questions, or when the user says to work in
  place.
- Before you report back, commit on your `agent/<name>` branch, then `git rebase <base>`. The base is
  `WAW_AGENT_BASE` in `.env.agent`. Resolve any conflicts yourself, run the tests and checks below, and give the
  branch name. Don't merge into the base branch or remove the worktree unless the user asks. The server and tests
  of the worktree use its own port and state dir automatically. Never print `scripts/agent-worktree.sh token`
  output into shared logs.
- Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (module map, request / turn flow, security boundaries, dev
  workflow). [DESIGN.md](DESIGN.md) is the behavioural specification.
- Backend tests: `scripts/test.sh` (pytest with real Git and tmux, and fake agent CLIs from `tests/fakes/`; no
  credentials needed). Browser tests: `scripts/test.sh --e2e` (Playwright against the production build).
- Checks: `.venv/bin/ruff check --select F,E9 backend tests` and
  `cd frontend && npx tsc --noEmit -p tsconfig.json --noUnusedLocals --noUnusedParameters`.
- Schema change: edit `backend/app/models.py`, add the next hand-written migration in
  `backend/migrations/versions/`, and document every table and column in `docs/SCHEMA.md`
  (`tests/backend/test_schema_doc.py` enforces it).
- Config change: add the key to `config.example.toml` and describe it in `docs/CONFIGURATION.md`, together with
  any new `WAW_*` variable (`tests/backend/test_docs.py` enforces it and checks relative links in the docs).
- User-visible change: update `docs/USER_GUIDE.md`.
- Commit messages are one descriptive line: the feature, then what changed for the user.

## Test independence (mandatory for implementation agents)

- Every new or modified case must pass alone, in any order and alongside other tests. Create prerequisites in
  the test or a per-test fixture. Share helpers and immutable inputs only. Clean up even on failure. Wait for
  observable conditions instead of sleeping. Never serialize tests, reduce parallelism or add retries to hide a race.
- pytest: use `tmp_path`, `monkeypatch` and function-scoped fixtures. Isolate databases, Git workspaces, ports,
  tmux sessions and process discovery. Avoid mutable globals and fixed resource names outside the test sandbox.
- Playwright: a new context still shares server state. Create unique data per case; prefer independent specs.
  Don't extend legacy serial chains. Use `// e2e shard split` only at an independent boundary.
- Before reporting, run `scripts/check-test-isolation.sh` in addition to the normal suites. For changes to shared
  helpers, also run their consumers individually. Fix failures before handoff. Report standalone, sequential and
  parallel results, any skipped checks or shared resources, and confirm parallelism was preserved.
