"""FastAPI application factory and entry points."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from . import annotations, chats, commits, diffs, documents, locks, previews, reviews, search, sessions, workspaces
from .agents.jobs import JobManager
from .agents.registry import ProviderRegistry
from .auth import AuthManager
from .config import Settings, ensure_state_dir, load_settings
from .db import Database
from .deps import AppContext, get_ctx, require_auth
from .errors import ApiError, api_error_handler, unauthorized, unexpected_error_handler
from .events import EventBus
from .gitinfo import git_info
from .idempotency import IdempotencyMiddleware
from .terminal import manager as terminal
from .terminal.tmux import Tmux

log = logging.getLogger("waw")


class TokenLogger(logging.Filter):
    """Defensive: never let the access token or cookie values reach log lines."""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for s in self.secrets:
            if s in msg:
                record.msg = msg.replace(s, "[redacted]")
                record.args = ()
                msg = record.msg
        return True


def _configure_logging(settings: Settings) -> None:
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("alembic").setLevel(logging.WARNING)
    flt = TokenLogger([settings.access_token, settings.server_secret])
    for name in ("", "uvicorn", "uvicorn.access", "uvicorn.error", "waw"):
        logging.getLogger(name).addFilter(flt)
    # uvicorn access logs would include query strings; the API never carries tokens in URLs.


# ---------------------------------------------------------------------- auth/bootstrap routes

core = APIRouter()


class LoginIn(BaseModel):
    token: str


@core.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, ctx: AppContext = Depends(get_ctx)):
    client_host = request.client.host if request.client else None
    ctx.auth.check_origin(request.headers, client_host, required=False)
    if not ctx.auth.verify_access_token(body.token):
        raise unauthorized("invalid access token")
    csrf, expires = ctx.auth.create_login(response, request)
    return {"csrf_token": csrf, "expires_at": expires}


@core.post("/auth/logout")
def logout(request: Request, response: Response, ctx: AppContext = Depends(get_ctx)):
    ctx.auth.authenticate_request(request, response, mutating=True)
    ctx.auth.logout(request, response)
    return {"ok": True}


@core.get("/health")
def health():
    return {"status": "ok"}


@core.get("/bootstrap")
async def bootstrap(request: Request, ctx: AppContext = Depends(require_auth)):
    assert ctx.providers and ctx.terminals and ctx.documents
    caps = await ctx.providers.summary()
    git = ctx.documents.git_summary(await asyncio.to_thread(git_info, ctx.documents.root))
    # `git status` in every folder: off the event loop, once
    folders = await asyncio.to_thread(ctx.workspaces.list) if ctx.workspaces else []
    return {
        "workspace": {"id": ctx.workspace_id, "root": str(ctx.documents.root), "name": next((w["name"] for w in folders if w["id"] == ctx.workspace_id), ctx.documents.root.name) if ctx.workspaces else ctx.documents.root.name, "git": git},
        "workspaces": folders,
        "named_workspaces": ctx.workspaces.named_list() if ctx.workspaces else {"workspaces": [], "current": ""},
        "default_provider": ctx.providers.default_provider(),
        "providers": caps,
        "terminals": ctx.terminals.list(),
        "terminal_info": ctx.terminals.info(),
        "office_info": ctx.office.info() if ctx.office else {"available": False, "install_hint": None, "max_bytes": 0},
        "settings": {
            "codex_sandbox": ctx.settings.provider("codex").sandbox,
            "opencode_mode": ctx.settings.provider("opencode").mode,
            "max_document_bytes": ctx.settings.max_document_bytes,
            "watcher_error": ctx.watcher.error if ctx.watcher else None,
        },
        "watcher": ctx.watcher.status() if ctx.watcher else None,
        "csrf_token": ctx.auth.csrf_token_for_request(request),
        "identity": ctx.auth.identity_for_request(request),
        "default_provider_warning": (None if ctx.providers.default_provider() else
                                     "No agent provider detected (opencode/codex). Reader and terminal work; set agents.default_provider in the config file to enable discussions."),
    }


@core.get("/events")
async def global_events(request: Request, ctx: AppContext = Depends(require_auth)):
    assert ctx.events
    q = ctx.events.subscribe("global")

    async def gen():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    return
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield f"event: {ev.get('type', 'message')}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            ctx.events.unsubscribe("global", q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@core.get("/export")
def export_state(ctx: AppContext = Depends(require_auth)):
    """Backup: a tar.gz of the SQLite database and app-managed snapshots (no tokens). AI Radar's people (the owner's
    private monitoring) and their private discussions are left out."""
    import io
    import tarfile

    from .radar import people

    buf = io.BytesIO()
    private = people.private_chat_files(ctx)
    with ctx.db.write():  # hold the write lock for a consistent copy
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            db_copy = ctx.settings.state_dir / "backup.sqlite3"
            import sqlite3

            src = sqlite3.connect(str(ctx.settings.db_path))
            dst = sqlite3.connect(str(db_copy))
            src.backup(dst)
            people.scrub_export(dst)
            dst.execute("VACUUM")  # (the removed rows leave no trace in free pages)
            dst.close()
            src.close()
            tar.add(db_copy, arcname="workspace.sqlite3")
            db_copy.unlink(missing_ok=True)
            if ctx.settings.snapshots_dir.exists():
                snaps = ctx.settings.snapshots_dir

                def keep(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
                    rel = info.name[len("snapshots"):].lstrip("/")
                    return None if rel and (snaps / rel).resolve() in private else info

                tar.add(snaps, arcname="snapshots", filter=keep)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/gzip",
                             headers={"Content-Disposition": 'attachment; filename="wiki-agent-workspace-backup.tar.gz"'})


# ---------------------------------------------------------------------- app factory


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    _configure_logging(settings)
    if not settings.access_token or not settings.server_secret:
        raise SystemExit("Access token/server secret missing. Run `scripts/setup.sh` first (or set WAW_ACCESS_TOKEN).")
    ensure_state_dir(settings)
    db = Database(settings.db_path)
    db.migrate()
    auth = AuthManager(settings, db)
    ctx = AppContext(settings=settings, db=db, auth=auth)
    bus = EventBus()
    ctx.events = bus
    reg = workspaces.WorkspaceRegistry(settings, db, bus)
    reg.load()
    ctx.workspaces = reg
    # the unscoped context points at the primary root (routes get a per-request scoped copy, see deps.scoped)
    primary = reg.primary
    ctx.documents, ctx.locks, ctx.watcher = primary.docs, primary.locks, primary.watcher
    ctx.workspace_id, ctx.workspace_root = primary.id, primary.root
    from .agents.base import configure_env_script, configure_key_files, set_added_key_files, set_auto_switch
    from .kv import kv_get

    configure_env_script(settings.agent_env_script, settings.agent_key_retry_minutes)
    configure_key_files(settings.agent_key_files, settings.agent_key_switch_command, settings.agent_key_target,
                        settings.agent_key_models)
    set_auto_switch(kv_get(ctx, "agent_key_auto_switch", True) is not False)
    if settings.agent_key_switch_command:
        edits = kv_get(ctx, "agent_key_files", []) or []
        if isinstance(edits, list):  # Older versions saved just the added paths.
            edits = {"added": edits}
        set_added_key_files(edits.get("added", []), edits.get("removed"))
    ctx.providers = ProviderRegistry(settings)
    ctx.providers.defaults = kv_get(ctx, "agent_defaults", {}) or {}
    ctx.jobs = JobManager(db, ctx.providers, bus, primary.root, settings.provider("codex").sandbox)
    ctx.jobs.registry = reg
    ctx.jobs.locks = primary.locks
    ctx.jobs.documents = primary.docs
    tmux = Tmux(settings)
    ctx.terminals = terminal.TerminalManager(db, tmux, bus, primary.root)
    ctx.terminals.scope = lambda: (reg.current, reg.current_is_default())

    def _rewire(r: workspaces.WorkspaceRegistry) -> None:
        """After switching named workspaces: process-wide defaults follow the new primary folder."""
        p = r.primary
        ctx.documents, ctx.locks, ctx.watcher = p.docs, p.locks, p.watcher
        ctx.workspace_id, ctx.workspace_root = p.id, p.root
        ctx.jobs.locks, ctx.jobs.documents, ctx.jobs.workspace = p.locks, p.docs, p.root
        ctx.terminals.default_cwd = p.root

    reg.on_switch = _rewire
    from .office import OfficeRenderer

    ctx.office = OfficeRenderer(settings)
    from .social_login import apply_saved

    apply_saved(settings)  # keys from the one-click "Continue with GitHub" setup
    from .machines.registry import MachineRegistry

    ctx.extra["machines"] = MachineRegistry(ctx)  # the app's own machines join [[development.hosts]] (DevSettings.host)
    ctx.extra["machines"].load()
    ctx.jobs.machines = ctx.extra["machines"]
    from .studio import sources as studio_sources

    studio_sources.MACHINES = ctx.extra["machines"]  # Agent Studio Sources on a machine (`<machine>:/path`)
    from .machines import rtmux

    ctx.terminals.remote_for = lambda name: rtmux.for_machine(ctx.extra["machines"].dev, name, tmux.socket, settings.tmux_history_limit)
    from .development.editor import EditorManager
    from .development.tasks import TaskRunner

    ctx.extra["dev_editor"] = EditorManager(ctx)
    from . import gh_limits
    from .github_hub import _files_memo

    _files_memo.clear()  # (a new app: nothing remembered from another one)
    gh_limits.configure(settings.state_dir, settings.gh_rate)  # GitHub rate-limit state, shared with the other processes of this data folder
    ctx.extra["dev_tasks"] = TaskRunner(ctx)
    from .machines.jobs import MachineJobs

    ctx.extra["machine_jobs"] = MachineJobs(ctx)
    from .machines.recipes import Recipes

    ctx.extra["recipes"] = Recipes(ctx)
    from .machines.bench import Bench

    ctx.extra["bench"] = Bench(ctx)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        n = ctx.jobs.mark_interrupted()
        if n:
            log.info("marked %d unfinished jobs as interrupted", n)
        ctx.extra["dev_tasks"].mark_interrupted()
        ctx.extra["machine_jobs"].mark_interrupted()
        resumed = ctx.extra["dev_tasks"].resume()  # commands still running in tmux on a machine
        if resumed:
            log.info("following %d commands still running on machines", resumed)
        ctx.extra["bench"].reconcile()
        rec = ctx.terminals.reconcile()
        log.info("terminal reconcile: %s", rec)
        try:
            caps = await ctx.providers.refresh()
            for name, c in caps.items():
                log.info("provider %s: available=%s version=%s %s", name, c.available, c.version, c.error or "")
        except Exception as exc:  # pragma: no cover
            log.warning("provider detection failed: %s", exc)
        reg.start_all()
        from .insights import scheduler as insights_scheduler

        insights_scheduler.start(ctx)  # the daily runs (off for each repository until turned on)
        from .radar import scheduler as radar_scheduler

        radar_scheduler.start(ctx)  # AI Radar's daily fetch and digest (off until turned on)
        search.start(ctx)  # the text of Word / PowerPoint / PDF files for the folder search
        from .workflows import routes as workflow_routes

        await workflow_routes.start(ctx)  # workflow runs resume from their checkpoints; waits time out
        from .studio import routes as studio_routes

        await studio_routes.start(ctx)  # Agent Studio stores: interrupted launches complete, runs resume
        from . import improve_sessions

        await improve_sessions.start(app)  # Validate & Improve: interrupted sessions fail; the schedule
        from . import engineering_queue

        await engineering_queue.start(app)  # Engineering: interrupted GitHub actions held; runs followed again
        try:
            yield
        finally:
            await engineering_queue.stop(app)
            await improve_sessions.stop(app)
            await studio_routes.stop(ctx)
            await workflow_routes.stop(ctx)
            await search.stop(ctx)
            await insights_scheduler.stop()
            await radar_scheduler.stop()
            await reg.stop_all()
            await ctx.extra["dev_editor"].shutdown()
            await ctx.extra["dev_tasks"].shutdown()
            await ctx.extra["machine_jobs"].shutdown()
            n = await ctx.jobs.shutdown()
            if n:
                log.info("marked %d running jobs as interrupted at shutdown", n)
            db.checkpoint()
            db.engine.dispose()

    app = FastAPI(title="Wiki Agent Workspace", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ctx = ctx
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        errs = exc.errors()
        first = errs[0] if errs else {}
        where = ".".join(str(x) for x in first.get("loc", ()) if x not in ("body", "query", "path"))
        msg = f"malformed request: {where + ': ' if where else ''}{first.get('msg', '')}".rstrip(": ") if first else "malformed request"
        return JSONResponse(status_code=400, content={"error": {"code": "VALIDATION_ERROR", "message": msg,
                                                                "details": {"errors": json.loads(json.dumps(exc.errors(), default=str))}}})

    api = APIRouter(prefix="/api/v1")
    api.include_router(core)
    from . import social_login

    api.include_router(social_login.router)
    from . import ui_state

    api.include_router(ui_state.router)
    from . import github_hub

    api.include_router(github_hub.router)
    from . import evidence

    api.include_router(evidence.router)
    from . import gh_monitors

    api.include_router(gh_monitors.router)
    from . import batch_review

    api.include_router(batch_review.router)
    from . import review_learning

    api.include_router(review_learning.router)
    from . import review_skills

    api.include_router(review_skills.router)
    api.include_router(documents.router)
    from . import uploads

    api.include_router(uploads.router)
    api.include_router(chats.router)
    api.include_router(annotations.router)
    from . import html_answers

    api.include_router(html_answers.router)
    from . import renderings

    api.include_router(renderings.router)
    api.include_router(sessions.router)
    api.include_router(previews.router)
    api.include_router(diffs.router)
    api.include_router(locks.router)
    api.include_router(commits.router)
    api.include_router(reviews.router)
    api.include_router(workspaces.router)
    api.include_router(terminal.router)
    from .development import proxy as dev_proxy
    from .development import routes as dev_routes

    from .development import lsp as dev_lsp

    dev_lsp.configure(settings.development.language_servers)

    api.include_router(dev_routes.router)
    api.include_router(dev_lsp.router)
    from .machines import routes as machine_routes

    api.include_router(machine_routes.router)
    from .machines import bench_routes

    api.include_router(bench_routes.router)
    from . import skills as skills_mod

    api.include_router(skills_mod.router)
    from . import localfs

    api.include_router(localfs.router)
    from . import local_chat

    api.include_router(local_chat.router)
    from . import machine_chat

    api.include_router(machine_chat.router)
    from . import refs

    api.include_router(refs.router)
    api.include_router(search.router)
    from . import dashboard

    api.include_router(dashboard.router)
    from . import conversations

    api.include_router(conversations.router)
    from . import agent_systems

    api.include_router(agent_systems.router)
    from . import agent_prefs

    api.include_router(agent_prefs.router)
    from . import instructions

    api.include_router(instructions.router)
    from .workflows import routes as workflow_routes

    api.include_router(workflow_routes.router)
    from .studio import routes as studio_routes

    api.include_router(studio_routes.router)
    from .workflows import library as workflow_library

    api.include_router(workflow_library.router)
    from .workflows import agents as workflow_agents

    api.include_router(workflow_agents.router)
    from .workflows.native import hostmodel as workflow_hostmodel

    api.include_router(workflow_hostmodel.router)
    from . import skill_packages

    api.include_router(skill_packages.router)
    from . import skill_verification

    api.include_router(skill_verification.router)
    from . import monitor

    api.include_router(monitor.router)
    from .insights import routes as insights_routes

    api.include_router(insights_routes.router)
    from .radar import routes as radar_routes

    api.include_router(radar_routes.router)
    from . import todos

    api.include_router(todos.router)
    from . import improve

    api.include_router(improve.router)
    from . import engineering

    api.include_router(engineering.router)
    app.include_router(api)
    app.include_router(dev_proxy.router)  # /dev-editor/<id>/… (the editor, through the app's login)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith("/dev-editor/"):
            # the proxied editor keeps its own CSP; the proxy itself allows framing by this app only
            resp.headers.setdefault("Referrer-Policy", "same-origin")
            return resp
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        # PDFs shown by the app's own viewer frames (PDF files, Office layout view) may be framed by this origin only;
        # everything else refuses framing
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN" if request.url.path in FRAMEABLE_PATHS else "DENY")
        if not request.url.path.startswith("/api/"):
            resp.headers.setdefault("Content-Security-Policy",
                                    "default-src 'self'; img-src 'self' data: blob: https: http:; style-src 'self' 'unsafe-inline'; "
                                    "script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        return resp

    app.add_middleware(IdempotencyMiddleware, db=db)

    _mount_frontend(app, settings)
    return app


FRAMEABLE_PATHS = {"/api/v1/raw", "/api/v1/office/pdf"}


def _frontend_dist(settings: Settings) -> Path | None:
    if settings.frontend_dist and settings.frontend_dist.exists():
        return settings.frontend_dist
    cand = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    return cand if cand.exists() else None


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    import mimetypes

    mimetypes.add_type("application/manifest+json", ".webmanifest")  # the site icon manifest
    dist = _frontend_dist(settings)

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str, request: Request):
        if full_path.startswith("api/"):
            raise ApiError(404, "NOT_FOUND", "unknown API route")
        if dist is None:
            return JSONResponse(status_code=503, content={"error": {"code": "FRONTEND_NOT_BUILT", "message": "frontend not built; run scripts/setup.sh (npm run build in frontend/)", "details": {}}})
        target = (dist / full_path).resolve() if full_path else dist / "index.html"
        if full_path and dist.resolve() in target.parents and target.is_file():
            return FileResponse(target)
        return FileResponse(dist / "index.html")


def run() -> None:  # pragma: no cover - process entry point
    import uvicorn

    settings = load_settings()
    app = create_app(settings)
    uvicorn.run(app, host=settings.bind, port=settings.port, log_level=settings.log_level.lower(), proxy_headers=bool(settings.trusted_proxies),
                forwarded_allow_ips=",".join(settings.trusted_proxies) if settings.trusted_proxies else None, ws_ping_interval=20, ws_ping_timeout=20,
                timeout_graceful_shutdown=10)  # live event streams never end: stop waiting for them


app: FastAPI | None = None

if __name__ == "__main__":  # pragma: no cover
    run()
