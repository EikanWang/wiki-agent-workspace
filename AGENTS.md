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
