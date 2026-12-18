"""PR Development API (/api/v1/dev/…) and the integration extension's token-authenticated API (/api/v1/dev/ext/…)."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ..agent_prefs import AgentConfig
from ..deps import AppContext, get_ctx, require_auth, require_auth_mutating
from ..errors import ApiError, bad_request, not_found, unauthorized
from ..models import Job, Message, Thread
from ..sessions import ModelChoiceIn
from . import completion
from .agent import KINDS, sync_wiki_snapshot
from .service import DevService, dev_dict

router = APIRouter()


def _svc(ctx: AppContext) -> DevService:
    return DevService(ctx)


def _editor(ctx: AppContext):
    return ctx.extra["dev_editor"]


def _tasks(ctx: AppContext):
    return ctx.extra["dev_tasks"]


class DevCreateIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    host: str = Field("local", max_length=100)
    source_repo: str = Field("", max_length=4096)  # may be empty with clone_url
    mode: str = Field(pattern="^(branch|pr|folder)$")  # folder: work in the given checkout / folder itself
    clone_url: str | None = Field(None, max_length=2000)  # branch / pr: clone this into <work_dir>/src/<repo> first
    init_git: bool = True  # folder mode: make a folder that is not in a Git repository one (git init)
    branch: str | None = Field(None, max_length=200)
    base: str | None = Field(None, max_length=200)
    github_repo: str | None = Field(None, max_length=200)
    pr_number: int | None = None
    wiki_workspace_id: str | None = Field(None, max_length=36)
    settings: dict[str, Any] | None = None


class DevUpdateIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    wiki_workspace_id: str | None = Field(None, max_length=36)
    settings: dict[str, Any] | None = None


class CodeAnchorIn(BaseModel):
    """What a discussion is about: lines of a file (a selection, marked on those lines), or a whole file (no lines)."""
    root: str = Field("wt", pattern="^(wt|wiki)$")
    file: str = Field(min_length=1, max_length=4096)
    start_line: int | None = Field(None, ge=1)
    end_line: int | None = Field(None, ge=1)
    start_col: int | None = Field(None, ge=1)
    end_col: int | None = Field(None, ge=1)
    quote: str = Field("", max_length=20_000)
    language: str | None = Field(None, max_length=50)
    folder: bool = False  # `file` is a folder: a discussion about that folder


class AskIn(BaseModel):
    text: str = Field("", max_length=100_000)  # (empty: a message of its items only)
    kind: str = Field("ask", max_length=20)
    thread_id: str | None = Field(None, max_length=36)  # continue this conversation thread; default: a new one
    context: dict[str, Any] | None = None
    session_id: str | None = Field(None, max_length=36)
    anchor: CodeAnchorIn | None = None  # a new discussion about these lines
    model_choice: ModelChoiceIn | None = None  # another model / reasoning level for this discussion
    # a picture that goes with the question: a PDF page / area, or an image (data:image/png;base64,…)
    image: str | None = Field(None, max_length=17_000_000)
    # pictures pasted into the composer (data:image/…;base64 URLs), shown with the message
    images: list[Annotated[str, Field(max_length=17_000_000)]] = Field(default_factory=list, max_length=6)
    # the message's inputs in their order (annotations.MessageIn.items)
    items: Any = None
    answer_format: Literal["markdown", "html"] | None = None  # the form of the answers (annotations.MessageIn)
    # the agent of this turn (agent_prefs "development"): provider / model / reasoning level / extra instructions
    agent_config: AgentConfig | None = None


class DraftIn(BaseModel):
    paths: list[str] | None = Field(None, max_length=2000)  # a commit message for these files only
    agent_config: AgentConfig | None = None  # the agent of the draft (agent_prefs "commit" / "development")


class TaskFixIn(BaseModel):
    agent_config: AgentConfig | None = None


FEATURE = "development"
MODEL_KEYS = ("provider", "model", "variant")


def _action(cfg: Any, model_choice: Any = None) -> dict[str, str]:
    """An action's agent choice for a development task. A single agent: a team cannot work in a worktree, so an
    action naming one is refused (an empty system_id, "no team", is the single agent anyway). Only one of the legacy
    model_choice and agent_config may choose the agent / model (both: refused, neither is silently ignored)."""
    from .. import agent_prefs

    act = agent_prefs.config_dict(cfg)
    if act.get("system_id"):
        raise bad_request("PR Development runs a single agent: an agent system cannot work in a worktree",
                          "AGENT_SYSTEM_NOT_HERE")
    act.pop("system_id", None)
    if model_choice is not None and _picks_model(act):
        raise bad_request("choose the agent and model either in model_choice or in agent_config, not in both",
                          "AGENT_CHOICE_CONFLICT")
    return act


def _picks_model(action: dict[str, str]) -> bool:
    return any(k in action for k in MODEL_KEYS)


def _kept_choice(start: dict[str, Any], action: dict[str, str]) -> dict[str, str]:
    """What of a session's agent / model / level a partial action keeps: the agent unless the action names another one;
    the model too unless the action names a model; the level too unless the action names another model or a level. A
    model or level the session runs without stays cleared (""), never the preferences' (they are for new sessions)."""
    p = start.get("provider")
    if not p or action.get("provider", p) != p:
        return {}
    same_model = (action.get("model") or None) == (start.get("model") or None)
    if "model" in action and not same_model:
        return {"provider": p}  # another model: its level is the preferences' / its default (the old one was for the old)
    # kept as the session has them, "" for none (cleared: the preferences' model / level are not filled in again); the
    # model the session already runs, named again (also cleared again), changes nothing either
    kept = {"provider": p, "model": start.get("model") or ""}
    return kept | ({} if "variant" in action else {"variant": start.get("variant") or ""})


def _model_of(cfg: dict[str, str]) -> tuple[str | None, ...]:
    return tuple(cfg.get(k) or None for k in MODEL_KEYS)


def _resolved(ctx: AppContext, feature: str, action: dict[str, str], session_id: str | None) -> dict[str, str]:
    """The resolved configuration of a single-agent development job (see _team_notice for a preferred team)."""
    from .. import agent_prefs

    eff = agent_prefs.resolve(ctx, feature, session_id=session_id, action=action or None)
    return {k: v for k, v in eff.items() if k != "system_id"}


def _team_notice(ctx: AppContext, feature: str, action: dict[str, str]) -> str | None:
    """Why the preferences' team does not run this job (said in the response: a team is never dropped silently)."""
    from .. import agent_prefs

    if "system_id" in action or not agent_prefs.resolve(ctx, feature, action=action or None).get("system_id"):
        return None
    return ("Your preferences choose an agent system for this task, but PR Development runs a single agent in its "
            "worktree: the agent of your preferences answers instead.")


async def _exact_session(svc: Any, base: Any, eff: dict[str, str], title: str) -> Any:
    """A session running exactly the resolved `eff`: `base` when it already does, else a new one. A model or reasoning
    level `eff` leaves out (or a preference clears) is the provider's default, never the app's default model filled in
    again (`session_for_model`'s "default" of the legacy model picker)."""
    from ..sessions import clean_model

    assert svc.ctx.providers is not None
    provider = eff.get("provider") or (base.provider if base is not None else None) or svc.ctx.providers.default_provider()
    if not provider:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
    svc.ctx.providers.get(provider)
    model, variant = clean_model(eff.get("model") or None, eff.get("variant") or None)
    if base is not None and (base.provider, base.model or None, base.variant or None) == (provider, model, variant):
        return base
    row = await svc._create_for_provider(provider, title)
    return svc.set_model(row.id, model, variant)


async def _agent_session(ctx: AppContext, feature: str, action: dict[str, str], base: Any, title: str) -> tuple[Any, dict[str, Any]]:
    """The session a one-off development job (a draft) runs in: `base` unless the action (or, without a base, the
    preferences) names another agent / model; and the job context that makes the runner apply and record it."""
    from ..sessions import SessionService

    svc = SessionService(ctx)
    sess, new = base, False
    if base is None or _picks_model(action):
        # what the action leaves out (a level alone, or the same agent with a level) stays as the conversation's
        # session has it, not as the preferences would give a new session
        start = {"provider": base.provider, "model": base.model, "variant": base.variant} if base is not None else {}
        want = {**_kept_choice(start, action), **action}
        sess = await _exact_session(svc, base, _resolved(ctx, feature, want, None), title)
        new = base is None or sess.id != base.id
    eff = _resolved(ctx, feature, action, sess.id)
    out: dict[str, Any] = {"_agent_feature": feature, "_agent_action": action, "_agent_effective": eff}
    if new:
        out["_agent_new"] = True
    return sess, out


def _turn_config(ctx: AppContext, job_id: str | None, action: dict[str, str], session_id: str | None) -> dict[str, Any] | None:
    """What a turn runs with: the runner's record of its job, else the configuration resolved for its session."""
    from ..review_agents import job_config

    got = job_config(ctx, job_id)
    if got is not None:
        return got
    return _resolved(ctx, FEATURE, action, session_id) if session_id else None


class CommitIn(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)
    paths: list[str] | None = None


class PushIn(BaseModel):
    force: bool = False  # replace the remote branch's history (with a lease)


class PrCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str = Field("", max_length=60_000)
    draft: bool = False


class TaskIn(BaseModel):
    kind: str = Field("build", pattern="^(build|test|custom)$")
    command: str | None = Field(None, max_length=8000)


class ExtensionsIn(BaseModel):
    host: str = Field("local", max_length=100)
    extensions: list[str] | None = None


# ---------------------------------------------------------------------- overview


@router.get("/dev/info")
def dev_info(ctx: AppContext = Depends(require_auth)):
    return {"editor": _editor(ctx).info(), "hosts": _svc(ctx).hosts(), "completion": completion.info(ctx.settings.development.completion),
            "default_extensions": list(ctx.settings.development.extensions), "kinds": list(KINDS)}


@router.get("/dev/workspaces")
def list_dev(archived: bool = Query(False), ctx: AppContext = Depends(require_auth)):
    return {"workspaces": _svc(ctx).list(include_archived=archived)}


@router.post("/dev/workspaces", status_code=201)
async def create_dev(body: DevCreateIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _svc(ctx).create(body)


@router.get("/dev/workspaces/{dev_id}")
def get_dev(dev_id: str, ctx: AppContext = Depends(require_auth)):
    return dev_dict(_svc(ctx).get(dev_id), ctx)


@router.patch("/dev/workspaces/{dev_id}")
async def update_dev(dev_id: str, body: DevUpdateIn, ctx: AppContext = Depends(require_auth_mutating)):
    out = _svc(ctx).update(dev_id, body)
    row = _svc(ctx).get(dev_id)
    if _editor(ctx).status(dev_id)["state"] == "running":
        await _editor(ctx).write_workspace_file(row)  # the running editor reloads its workspace settings
    return out


@router.delete("/dev/workspaces/{dev_id}")
async def archive_dev(dev_id: str, remove_worktree: bool = Query(False), force: bool = Query(False),
                      purge: bool = Query(False), ctx: AppContext = Depends(require_auth_mutating)):
    """Archive (default), or with purge=true clear everything the workspace has locally (see purge_dev)."""
    if purge:
        return await purge_dev(ctx, dev_id)
    return await _svc(ctx).archive(dev_id, remove_worktree, force)


async def purge_dev(ctx: AppContext, dev_id: str) -> dict[str, Any]:
    """Clear everything local of a workspace: its terminals, build / test runs and logs, its conversation with the
    agent (discussions, jobs, the hidden document), its settings, and — for an app-made worktree — the worktree, its
    local branch and the app's refs. A folder opened directly is never deleted (only the app's refs in it). Nothing
    changes on GitHub; the agents' own sessions (OpenCode / Codex) are kept."""
    import shutil
    from pathlib import Path as _P

    from ..kv import kv_get
    from ..models import AnchorHistory, DevTaskRun, DevWorkspace, Document, DocumentVersion, JobEvent, KvSetting, Preview, ReadingState, ReviewMark
    from .service import dev_doc_path, dev_snapshot_path

    svc = _svc(ctx)
    row = svc.get(dev_id)
    with ctx.db.read() as s:
        tids = [t.id for t in s.query(Thread.id).filter_by(document_id=row.document_id)] if row.document_id else []
        busy = s.query(Job).filter(Job.thread_id.in_(tids), Job.status.in_(("queued", "running", "waiting_for_session",
                                                                           "waiting_provider_permission"))).count() if tids else 0
    if busy:
        raise ApiError(409, "DEV_BUSY", "an agent turn of this workspace is running: wait for it (or cancel it) first")
    editor = ctx.extra.get("dev_editor")
    if editor:
        await editor.stop(dev_id)
    removed: list[str] = []
    if ctx.terminals is not None:
        for tid in kv_get(ctx, _dev_terms_key(dev_id), []):
            try:
                ctx.terminals.close(tid)
            except Exception:  # noqa: BLE001 - already gone
                pass
    if row.worktree_path:
        t = svc.target(row)
        repo = row.source_repo if row.mode != "folder" else row.worktree_path
        refs = [f"refs/waw/pushed/{row.branch}", *([f"refs/waw/pr/{row.pr_number}"] if row.pr_number else [])]
        if row.mode != "folder":
            rc, _, err = await t.git(row.source_repo, ["worktree", "remove", "--force", row.worktree_path], timeout=300)
            if rc != 0 and await t.is_dir(row.worktree_path):
                raise ApiError(400, "WORKTREE_REMOVE_FAILED", f"git worktree remove failed: {err.strip()[:300]}")
            await t.git(row.source_repo, ["worktree", "prune"])
            removed.append(f"worktree {row.worktree_path}")
            # the workspace's local branch (a PR's waw/pr-N, or the new branch made for it) — unless checked out elsewhere
            rc, _, _ = await t.git(row.source_repo, ["branch", "-D", "--", row.branch])
            if rc == 0:
                removed.append(f"branch {row.branch}")
        for ref in refs:
            exists = (await t.git(repo, ["rev-parse", "--verify", "--quiet", ref]))[0] == 0
            if exists and (await t.git(repo, ["update-ref", "-d", ref]))[0] == 0:
                removed += [ref]
    with ctx.db.write() as s:
        for run in s.query(DevTaskRun).filter_by(dev_id=dev_id).all():
            try:
                _P(run.log_path).unlink(missing_ok=True)
            except OSError:
                pass
            s.delete(run)
        if tids:
            jobs = [j.id for j in s.query(Job.id).filter(Job.thread_id.in_(tids))]
            if jobs:
                s.query(JobEvent).filter(JobEvent.job_id.in_(jobs)).delete(synchronize_session=False)
                s.query(Job).filter(Job.id.in_(jobs)).delete(synchronize_session=False)
            s.query(AnchorHistory).filter(AnchorHistory.thread_id.in_(tids)).delete(synchronize_session=False)
            s.query(Message).filter(Message.thread_id.in_(tids)).delete(synchronize_session=False)
            s.query(Thread).filter(Thread.id.in_(tids)).delete(synchronize_session=False)
            from ..message_inputs import forget

            forget(s, tids)  # (what their messages were sent with)
        for key in (_dev_terms_key(dev_id), _fs_key(dev_id)):
            kv = s.get(KvSetting, key)
            if kv is not None:
                s.delete(kv)
        d = s.get(DevWorkspace, dev_id)
        doc_id = d.document_id if d else None
        doc_ws = (s.get(Document, doc_id).workspace_id if doc_id and s.get(Document, doc_id) else None)
        if d is not None:
            s.delete(d)
        s.flush()
        if doc_id:
            for model in (ReadingState, ReviewMark, DocumentVersion, Preview):
                s.query(model).filter(model.document_id == doc_id).delete(synchronize_session=False)
            doc = s.get(Document, doc_id)
            if doc is not None:
                s.delete(doc)
    rt = ctx.workspaces.runtimes.get(doc_ws) if doc_ws and ctx.workspaces is not None else None
    snap_root = rt.docs.snapshots_dir if rt else ctx.settings.state_dir / "snapshots"
    for tid in tids:  # its discussions' inputs and pasted pictures (once they are gone)
        shutil.rmtree(snap_root / "attachments" / tid, ignore_errors=True)
    if doc_id:
        shutil.rmtree(snap_root / doc_id, ignore_errors=True)  # its versions
        stub = dev_snapshot_path(snap_root, dev_doc_path(dev_id))
        if stub is not None:
            stub.unlink(missing_ok=True)
    if ctx.events:
        ctx.events.publish("global", {"type": "dev_changed", "dev_id": dev_id})
    return {"purged": dev_id, "removed": removed}


@router.post("/dev/workspaces/{dev_id}/wiki-snapshot")
async def refresh_wiki(dev_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    return await sync_wiki_snapshot(ctx, _svc(ctx).get(dev_id), force=True)


# ---------------------------------------------------------------------- editor


@router.post("/dev/workspaces/{dev_id}/editor/start")
async def editor_start(dev_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    return await _editor(ctx).start(dev_id)


@router.post("/dev/workspaces/{dev_id}/editor/stop")
async def editor_stop(dev_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    return await _editor(ctx).stop(dev_id)


@router.post("/dev/workspaces/{dev_id}/editor/restart")
async def editor_restart(dev_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    return await _editor(ctx).restart(dev_id)


@router.get("/dev/extensions")
def extensions_state(host: str = Query("local"), ctx: AppContext = Depends(require_auth)):
    return _editor(ctx).install_state(host)


@router.post("/dev/extensions", status_code=202)
async def install_extensions(body: ExtensionsIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _editor(ctx).install_language_support(body.host, body.extensions)


# ---------------------------------------------------------------------- agent


async def ask(ctx: AppContext, dev_id: str, body: AskIn) -> dict[str, Any]:
    """A turn in the workspace's conversation (a thread of its hidden document), in a new or an existing thread."""
    from ..annotations import MessageIn, ThreadCreateIn, ThreadService
    from dataclasses import replace

    row = _svc(ctx).get(dev_id)
    if body.kind not in KINDS:
        raise bad_request(f"kind must be one of {', '.join(KINDS)}", "INVALID_KIND")
    action = _action(body.agent_config, body.model_choice)
    if body.image:
        body.context = {**(body.context or {}), "_images": [_save_image(ctx, body.image)]}
    if not row.document_id or ctx.workspaces is None:
        raise ApiError(409, "DEV_NOT_READY", "this workspace has no conversation")
    with ctx.db.read() as s:
        from ..models import Document

        doc = s.get(Document, row.document_id)
    if doc is None:
        raise not_found("conversation not found", "DOCUMENT_NOT_FOUND")
    rt = ctx.workspaces.get(doc.workspace_id)
    scoped = replace(ctx, documents=rt.docs, locks=rt.locks, watcher=rt.watcher, workspace_id=rt.id, workspace_root=rt.root)
    svc = ThreadService(scoped)
    if body.thread_id:
        with ctx.db.read() as s:
            t = s.get(Thread, body.thread_id)
        if t is None or t.document_id != doc.id:
            raise not_found("thread not found", "THREAD_NOT_FOUND")
        out = await svc.add_message(body.thread_id, MessageIn(text=body.text, session_id=body.session_id, dev_kind=body.kind,
                                                               dev_context=body.context, model_choice=body.model_choice, images=body.images,
                                                               items=body.items, answer_format=body.answer_format, agent_config=action or None),
                                    feature=FEATURE)
        out["thread_id"] = body.thread_id
        out.setdefault("agent_config", _turn_config(ctx, out.get("job_id"), action, out.get("session_id")))
        a = _json_target(t)
        if a and a.get("file") and (body.model_choice is not None or _picks_model(action)
                                    or not file_sessions(ctx, dev_id).get(f"{a.get('root') or 'wt'}:{a['file']}")):
            set_file_session(ctx, dev_id, a.get("root") or "wt", a["file"], out["session_id"])
        return out
    _, _, sha = rt.docs.current_content(doc)
    context = dict(body.context or {})
    if body.anchor is not None:
        a = body.anchor
        context.setdefault("file", a.file)
        context.setdefault("language", a.language)
        if a.folder:
            context["folder"] = a.file
            context.pop("file", None)
        elif a.start_line:
            context.setdefault("selection", {"start_line": a.start_line, "end_line": a.end_line or a.start_line, "text": a.quote})
        else:  # about the whole file: its content goes with the first turn
            context["whole_file"] = True
            files = [f for f in context.get("files") or [] if isinstance(f, dict)]
            if not any(f.get("root", "wt") == a.root and f.get("path") == a.file for f in files):
                context["files"] = [{"root": a.root, "path": a.file}, *files]
    session_id = body.session_id
    if body.anchor is not None and not session_id:
        # each file has its own agent session: discussions about a file continue in it ("new" the first time)
        session_id = file_session(ctx, dev_id, body.anchor.root, body.anchor.file) or "new"
    out = await svc.create_thread(doc.id, ThreadCreateIn(version_sha256=sha, question=body.text, whole_document=True,
                                                         session_id=session_id,
                                                         dev_kind=body.kind, dev_context=context, model_choice=body.model_choice,
                                                         images=body.images, items=body.items, answer_format=body.answer_format,
                                                         agent_config=action or None), feature=FEATURE)
    out.setdefault("agent_config", _turn_config(ctx, out.get("job_id"), action, out.get("session_id")))
    if body.anchor is not None:
        import json as _json

        set_file_session(ctx, dev_id, body.anchor.root, body.anchor.file, out["session_id"])

        with ctx.db.write() as s:
            t = s.get(Thread, out["thread_id"])
            if t is not None:
                t.target_json = _json.dumps({"kind": "code", **body.anchor.model_dump()}, ensure_ascii=False)
    return out


def _save_image(ctx: AppContext, data_url: str) -> str:
    """Store a picture sent with a question; its path is attached to the agent's turn."""
    import base64
    import re as _re

    from ..db import new_id

    m = _re.match(r"^data:image/(png|jpeg|webp|gif);base64,(.+)$", data_url, _re.S)
    if not m:
        raise bad_request("image must be a data:image/png|jpeg|webp|gif;base64 URL", "INVALID_IMAGE")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except ValueError:
        raise bad_request("invalid image data", "INVALID_IMAGE")
    d = ctx.settings.snapshots_dir / "attachments" / f"dev-{new_id()}"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"image.{'jpg' if m.group(1) == 'jpeg' else m.group(1)}"
    p.write_bytes(raw)
    return str(p)


def _json_target(t: Thread) -> dict[str, Any] | None:
    import json as _json

    try:
        v = _json.loads(t.target_json) if t.target_json else None
    except ValueError:
        return None
    return v if isinstance(v, dict) and v.get("kind") == "code" else None


def _fs_key(dev_id: str) -> str:
    return f"dev_file_sessions:{dev_id}"


def file_sessions(ctx: AppContext, dev_id: str) -> dict[str, str]:
    """{"<root>:<path>": session id} — the agent session of each file's discussions."""
    from ..kv import kv_get

    v = kv_get(ctx, _fs_key(dev_id), {})
    return {k: x for k, x in v.items() if isinstance(x, str)} if isinstance(v, dict) else {}


def file_session(ctx: AppContext, dev_id: str, root: str, path: str) -> str | None:
    """The file's session; else the session of its latest discussion (discussions from before sessions per file)."""
    from ..models import AgentSession, DevWorkspace

    sid = file_sessions(ctx, dev_id).get(f"{root}:{path}")
    with ctx.db.read() as s:
        if sid and s.get(AgentSession, sid) is not None:
            return sid
        row = s.get(DevWorkspace, dev_id)
        if row is None or not row.document_id:
            return None
        for t in s.query(Thread).filter_by(document_id=row.document_id).order_by(Thread.updated_at.desc()).all():
            a = _json_target(t)
            if a and a.get("file") == path and (a.get("root") or "wt") == root and t.last_session_id:
                return t.last_session_id
    return None


def set_file_session(ctx: AppContext, dev_id: str, root: str, path: str, session_id: str | None) -> None:
    from ..kv import kv_put

    m = file_sessions(ctx, dev_id)
    key = f"{root}:{path}"
    if session_id:
        m[key] = session_id
    else:
        m.pop(key, None)
    kv_put(ctx, _fs_key(dev_id), m)


class FileSessionIn(BaseModel):
    root: str = Field("wt", pattern="^(wt|wiki)$")
    file: str = Field(min_length=1, max_length=4096)
    session_id: str | None = Field(None, max_length=36)  # an app session id, "new" (a fresh one), or None (forget)
    agent_config: AgentConfig | None = None  # "new": the agent / model of the fresh session (default: the preferences)


@router.put("/dev/workspaces/{dev_id}/file-session")
async def put_file_session(dev_id: str, body: FileSessionIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Choose the agent session of a file's discussions (its next new discussion uses it)."""
    from ..sessions import SessionService, session_dict

    row = _svc(ctx).get(dev_id)
    sid = body.session_id
    if sid == "new":
        assert ctx.providers is not None
        cur = file_session(ctx, dev_id, body.root, body.file)
        ss = SessionService(ctx)
        # the agent of development's preferences (or the action's); the file's previous session's model carries
        # over (same agent) unless the preferences or the action name one
        action = _action(body.agent_config)
        eff = _resolved(ctx, FEATURE, action, None)
        provider = eff.get("provider") or ctx.providers.default_provider()
        if not provider:
            raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
        from ..sessions import on_machine

        with on_machine(row.host != "local"):
            sess = await ss.create_for_provider(provider, f"Dev: {row.name} · {body.file.split('/')[-1]}",
                                                inherit_from=ss.get(cur) if cur else None)
        if _picks_model(action) or _model_of(eff) != _model_of(_resolved(ctx, "*", {}, None)):
            if (sess.model, sess.variant) != (eff.get("model"), eff.get("variant")):
                sess = ss.set_model(sess.id, eff.get("model"), eff.get("variant"))
        sid = sess.id
    elif sid:
        SessionService(ctx).get(sid)  # 404 if unknown
    set_file_session(ctx, dev_id, body.root, body.file, sid)
    if not sid:
        return {"session": None}
    return {"session": session_dict(SessionService(ctx).get(sid))}


@router.post("/dev/workspaces/{dev_id}/ask", status_code=201)
async def ask_route(dev_id: str, body: AskIn, ctx: AppContext = Depends(require_auth_mutating)):
    from ..sessions import on_machine

    with on_machine(_svc(ctx).get(dev_id).host != "local"):
        return await ask(ctx, dev_id, body)


@router.get("/dev/workspaces/{dev_id}/conversation")
def conversation(dev_id: str, ctx: AppContext = Depends(require_auth)):
    """The workspace's discussion threads (newest last), with messages."""
    from ..annotations import thread_dict

    row = _svc(ctx).get(dev_id)
    out: list[dict[str, Any]] = []
    with ctx.db.read() as s:
        threads = s.query(Thread).filter_by(document_id=row.document_id).order_by(Thread.created_at).all()
        for t in threads:
            msgs = s.query(Message).filter_by(thread_id=t.id).order_by(Message.created_at).all()
            jobs = {m.id: j for m in msgs if m.job_id and (j := s.get(Job, m.job_id)) is not None}
            out.append(thread_dict(s, t, msgs, jobs, ctx.settings.snapshots_dir))
    keys = {f"{(a.get('root') or 'wt')}:{a['file']}" for t in out if (a := t.get("target")) and a.get("kind") == "code" and a.get("file")}
    fs = file_sessions(ctx, dev_id)
    for k in keys - set(fs):
        root, _, path = k.partition(":")
        sid = file_session(ctx, dev_id, root, path)
        if sid:
            fs[k] = sid
    return {"threads": out, "document_id": row.document_id, "file_sessions": fs}


@router.post("/dev/workspaces/{dev_id}/draft", status_code=202)
async def draft(dev_id: str, what: str = Query(pattern="^(commit|pr)$"), body: DraftIn | None = None,
                ctx: AppContext = Depends(require_auth_mutating)):
    """Let the agent draft a commit message or a pull request description from the real diff (a job, no thread)."""
    from ..sessions import SessionService

    svc = _svc(ctx)
    row = svc.get(dev_id)
    if what == "commit":
        paths = (body.paths if body else None) or None
        if paths:  # only the files that go into the commit
            parts = [(await svc.diff(dev_id, p))["diff"] for p in paths[:200]]
            d = {"diff": "".join(parts)}
        else:
            d = await svc.diff(dev_id)
        if not d["diff"].strip():
            raise ApiError(409, "NOTHING_TO_COMMIT", "there are no changes")
        prompt = ("Write a Git commit message for the following changes. Rules: first line a concise imperative subject of at most "
                  "72 characters; a blank line; then a short body explaining what changed and why, based only on the diff. Output "
                  "ONLY the message.\n\n```diff\n" + d["diff"][:60000] + "\n```")
    else:
        t = svc.target(row)
        base = row.base_ref or "HEAD~1"
        _, log_text, _ = await t.git(row.worktree_path, ["log", "--format=%s%n%b", f"{base}..HEAD"])
        _, diff_text, _ = await t.git(row.worktree_path, ["diff", "--no-color", f"{base}...HEAD"])
        prompt = ("Write a GitHub pull request title and description for these commits. Output exactly: the title on the first "
                  "line, a blank line, then a Markdown description (what and why, how it was tested, notes for reviewers). Base it "
                  "only on the commits and the diff.\n\nCommits:\n" + log_text[:20000] + "\n\n```diff\n" + diff_text[:50000] + "\n```")
    sess_svc = SessionService(ctx)
    session_id = None
    with ctx.db.read() as s:
        t = s.query(Thread).filter_by(document_id=row.document_id).order_by(Thread.updated_at.desc()).first()
        session_id = t.last_session_id if t else None
    base = None
    if session_id:
        try:
            base = sess_svc.get(session_id)
        except ApiError:
            base = None
    if ctx.providers is None or (base is None and not ctx.providers.default_provider()):
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
    from ..sessions import on_machine

    # a commit message is the "commit" feature's (as in Changes), a PR description development's; the conversation's
    # latest session answers unless the draft's agent names another agent / model
    feature = "commit" if what == "commit" else FEATURE
    action = _action(body.agent_config if body else None)
    with on_machine(row.host != "local"):
        sess, agent = await _agent_session(ctx, feature, action, base, f"Dev drafts: {row.name}")
    from .agent import dev_turn

    _, extra = await dev_turn(ctx, row, question="draft", kind="ask", context=None, prior=None)
    assert ctx.jobs is not None
    job_id = ctx.jobs.enqueue_turn(session_id=sess.id, thread_id=None, prompt=prompt,
                                   context={k: v for k, v in extra.items() if k in ("_cwd", "_remote", "dev_id")} | {"dev_draft": what} | agent,
                                   agent_message_id=None, kind="dev_draft")
    out = {"job_id": job_id, "session_id": sess.id, "agent_config": agent["_agent_effective"]}
    notice = _team_notice(ctx, feature, action)
    return out | ({"agent_notice": notice} if notice else {})


# ---------------------------------------------------------------------- git / PR


@router.get("/dev/workspaces/{dev_id}/status")
async def git_status(dev_id: str, ctx: AppContext = Depends(require_auth)):
    return await _svc(ctx).status(dev_id)


@router.get("/dev/workspaces/{dev_id}/diff")
async def git_diff(dev_id: str, path: str | None = Query(None), ctx: AppContext = Depends(require_auth)):
    return await _svc(ctx).diff(dev_id, path)


@router.get("/dev/workspaces/{dev_id}/compare")
async def git_compare(dev_id: str, base: str = Query("HEAD", max_length=250), target: str = Query("worktree", max_length=250),
                      commit: str | None = Query(None, max_length=250), path: str | None = Query(None, max_length=4096),
                      ctx: AppContext = Depends(require_auth)):
    """The Changes view: changed files between two states, each with its unified diff (see DevService.compare)."""
    return await _svc(ctx).compare(dev_id, base=base, target=target, commit=commit, path=path)


class BranchIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    create: bool = True  # a new branch (from the current one, or `start`); false: switch to an existing one
    start: str | None = Field(None, max_length=250)


@router.get("/dev/repos")
def dev_repos(ctx: AppContext = Depends(require_auth)):
    """GitHub repositories you develop here, with a local checkout of each when known."""
    return {"repos": _svc(ctx).known_repos()}


@router.get("/dev/my-prs")
async def dev_my_prs(repo: str | None = Query(None, max_length=200), source: str | None = Query(None, max_length=4096),
                     state: str = Query("open", pattern="^(open|closed|merged|all)$"), ctx: AppContext = Depends(require_auth)):
    """Your pull requests in a repository (or the repository of a local checkout), each with its workspaces here."""
    return await _svc(ctx).my_prs(repo, source, state)


def _pr_args(owner: str, name: str, number: int) -> str:
    from .service import _REPO

    repo = f"{owner}/{name}"
    if not _REPO.match(repo) or number < 1:
        raise ApiError(400, "INVALID_REPO", "give the pull request as owner/name and number")
    return repo


@router.get("/dev/prs/{owner}/{name}/{number}")
async def dev_pr_info(owner: str, name: str, number: int, ctx: AppContext = Depends(require_auth)):
    """A pull request's state (OPEN, CLOSED, MERGED), title, branches."""
    from . import service

    repo = _pr_args(owner, name, number)
    m = await service.fetch_pr_meta(repo, number)
    return {"repo": repo, "number": number, "state": m.get("state") or "OPEN", "title": m.get("title"), "url": m.get("url"),
            "head": m.get("headRefName"), "base": m.get("baseRefName")}


class PrStateIn(BaseModel):
    action: str = Field(pattern="^(close|reopen)$")
    comment: str | None = Field(None, max_length=60_000)  # posted with the change


@router.post("/dev/prs/{owner}/{name}/{number}/state")
async def dev_pr_state(owner: str, name: str, number: int, body: PrStateIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Close or reopen a pull request (its branch and your workspaces stay)."""
    from . import service

    repo = _pr_args(owner, name, number)
    await service.set_pr_state(repo, number, body.action, (body.comment or "").strip() or None)
    from .. import github_cache, github_hub  # PR Review's copies of it are out of date now

    github_hub._pr_cache.pop(f"{repo}#{number}".lower(), None)
    github_cache.mark_stale(ctx, f"{repo}#{number}")
    for r in _svc(ctx).list():
        if (r.get("github_repo") or "").lower() == repo.lower() and r.get("pr_number") == number and ctx.events:
            ctx.events.publish("global", {"type": "dev_changed", "dev_id": r["id"]})
    return {"repo": repo, "number": number, "state": "CLOSED" if body.action == "close" else "OPEN"}


class CheckoutPrIn(BaseModel):
    number: int = Field(ge=1)


@router.post("/dev/workspaces/{dev_id}/checkout-pr")
async def dev_checkout_pr(dev_id: str, body: CheckoutPrIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _svc(ctx).checkout_pr(dev_id, body.number)


@router.get("/dev/workspaces/{dev_id}/branches")
async def git_branches(dev_id: str, ctx: AppContext = Depends(require_auth)):
    return await _svc(ctx).branches(dev_id)


@router.post("/dev/workspaces/{dev_id}/branch")
async def git_branch(dev_id: str, body: BranchIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _svc(ctx).branch(dev_id, body.name, body.create, body.start)


@router.get("/dev/workspaces/{dev_id}/refs")
async def git_refs(dev_id: str, ctx: AppContext = Depends(require_auth)):
    return await _svc(ctx).refs(dev_id)


@router.post("/dev/workspaces/{dev_id}/base/fetch")
async def git_refresh_base(dev_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    """Fetch the latest base branch (what the branch's diff is against)."""
    return await _svc(ctx).refresh_base(dev_id)


@router.get("/dev/workspaces/{dev_id}/compare/file")
async def git_file_at(dev_id: str, path: str = Query(min_length=1, max_length=4096), ref: str = Query("worktree", max_length=250),
                      ctx: AppContext = Depends(require_auth)):
    """A file's lines in the worktree or at a commit: more context around a change."""
    return await _svc(ctx).file_at(dev_id, path, ref)


@router.post("/dev/workspaces/{dev_id}/commit")
async def git_commit(dev_id: str, body: CommitIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _svc(ctx).commit(dev_id, body.message, body.paths)


@router.post("/dev/workspaces/{dev_id}/push")
async def git_push(dev_id: str, body: PushIn | None = None, ctx: AppContext = Depends(require_auth_mutating)):
    return await _svc(ctx).push(dev_id, force=bool(body and body.force))


@router.post("/dev/workspaces/{dev_id}/pull-request", status_code=201)
async def pr_create(dev_id: str, body: PrCreateIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _svc(ctx).create_pr(dev_id, body.title, body.body, body.draft)


@router.get("/dev/workspaces/{dev_id}/checks")
async def pr_checks(dev_id: str, ctx: AppContext = Depends(require_auth)):
    return await _svc(ctx).checks(dev_id)


# ---------------------------------------------------------------------- tasks


@router.get("/dev/workspaces/{dev_id}/tasks")
def list_tasks(dev_id: str, ctx: AppContext = Depends(require_auth)):
    _svc(ctx).get(dev_id)
    return {"runs": _tasks(ctx).list(dev_id)}


@router.post("/dev/workspaces/{dev_id}/tasks", status_code=201)
async def start_task(dev_id: str, body: TaskIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _tasks(ctx).start(dev_id, body.kind, body.command)


@router.get("/dev/tasks/{run_id}/log")
def task_log(run_id: str, offset: int = Query(0, ge=0), ctx: AppContext = Depends(require_auth)):
    return _tasks(ctx).read_log(run_id, offset)


@router.post("/dev/tasks/{run_id}/cancel")
async def task_cancel(run_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    return await _tasks(ctx).cancel(run_id)


@router.post("/dev/tasks/{run_id}/fix", status_code=201)
async def task_fix(run_id: str, body: TaskFixIn | None = None, ctx: AppContext = Depends(require_auth_mutating)):
    """Ask the agent to fix what made this run fail (its output goes with the request)."""
    tr = _tasks(ctx)
    r = tr.get(run_id)
    return await ask(ctx, r.dev_id, AskIn(text=f"The {r.kind} command failed. Find the cause and fix it, then run it again.",
                                          kind="fix", context={"task_command": r.command, "task_output": tr.tail(run_id)},
                                          agent_config=body.agent_config if body else None))


# ---------------------------------------------------------------------- the integration extension (token auth)


def ext_auth(dev_id: str, request: Request, ctx: AppContext = Depends(get_ctx)) -> AppContext:
    """The editor's integration extension: `Authorization: Bearer <token>` handed to its code-server process at start.
    Never accepted with cookies (the extension has none); the token dies with the editor process."""
    h = request.headers.get("authorization", "")
    token = h[7:] if h.lower().startswith("bearer ") else ""
    if not _editor(ctx).check_token(dev_id, token):
        raise unauthorized("invalid editor token")
    return ctx


@router.get("/dev/ext/{dev_id}/info")
def ext_info(dev_id: str, ctx: AppContext = Depends(ext_auth)):
    row = _svc(ctx).get(dev_id)
    return {"id": row.id, "name": row.name, "branch": row.branch, "pr_number": row.pr_number, "github_repo": row.github_repo,
            "completion": completion.info(ctx.settings.development.completion), "kinds": list(KINDS)}


@router.post("/dev/ext/{dev_id}/ask", status_code=201)
async def ext_ask(dev_id: str, body: AskIn, ctx: AppContext = Depends(ext_auth)):
    return await ask(ctx, dev_id, body)


@router.get("/dev/ext/{dev_id}/jobs/{job_id}")
def ext_job(dev_id: str, job_id: str, ctx: AppContext = Depends(ext_auth)):
    with ctx.db.read() as s:
        j = s.get(Job, job_id)
        if j is None or f'"dev_id": "{dev_id}"' not in (j.context_json or ""):
            raise not_found("job not found", "JOB_NOT_FOUND")
        m = s.get(Message, j.agent_message_id) if j.agent_message_id else None
        return {"status": j.status, "text": m.content if m else None, "error": j.error_message, "thread_id": j.thread_id}


class CompleteIn(BaseModel):
    language: str = Field("", max_length=50)
    path: str = Field("", max_length=1000)
    prefix: str = Field("", max_length=100_000)
    suffix: str = Field("", max_length=50_000)


@router.post("/dev/ext/{dev_id}/complete")
async def ext_complete(dev_id: str, body: CompleteIn, ctx: AppContext = Depends(ext_auth)):
    return await completion.complete(ctx.settings.development.completion, language=body.language, path=body.path,
                                     prefix=body.prefix, suffix=body.suffix)


# ---------------------------------------------------------------------- the web editor


class FileWriteIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    text: str = Field(max_length=6 * 1024 * 1024)
    base_sha256: str | None = Field(None, max_length=64)
    create: bool = False


class PathIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    new_path: str | None = Field(None, max_length=4096)


class StatIn(BaseModel):
    root: str = Field("wt", pattern="^(wt|wiki)$")
    paths: list[str] = Field(default_factory=list, max_length=200)


def _files(ctx: AppContext, dev_id: str):
    from .files import DevFiles

    return DevFiles(ctx, dev_id)


@router.get("/dev/workspaces/{dev_id}/roots")
async def file_roots(dev_id: str, ctx: AppContext = Depends(require_auth)):
    return {"roots": await _files(ctx, dev_id).roots()}


@router.get("/dev/workspaces/{dev_id}/fs/list")
async def file_list(dev_id: str, root: str = Query("wt"), path: str = Query(""), ctx: AppContext = Depends(require_auth)):
    return {"items": await _files(ctx, dev_id).list_dir(root, path)}


@router.get("/dev/workspaces/{dev_id}/fs/all")
async def file_all(dev_id: str, root: str = Query("wt"), ctx: AppContext = Depends(require_auth)):
    return {"files": await _files(ctx, dev_id).all_files(root)}


@router.get("/dev/workspaces/{dev_id}/fs/file")
async def file_read(dev_id: str, root: str = Query("wt"), path: str = Query(...), ctx: AppContext = Depends(require_auth)):
    return await _files(ctx, dev_id).read(root, path)


INLINE_TYPES = {".pdf": "application/pdf"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
               ".svg": "image/svg+xml", ".bmp": "image/bmp", ".ico": "image/x-icon"}


@router.get("/dev/workspaces/{dev_id}/fs/raw")
async def file_raw(dev_id: str, root: str = Query("wt"), path: str = Query(...), ctx: AppContext = Depends(require_auth)):
    """An image or PDF of the worktree / wiki, for the editor's viewers (other types are sent as an attachment)."""
    from fastapi.responses import Response

    _, data = await _files(ctx, dev_id).read_bytes(root, path, max_size=200 * 1024 * 1024)
    ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path else ""
    ctype = IMAGE_TYPES.get(ext) or INLINE_TYPES.get(ext)
    headers = {"Cache-Control": "private, max-age=60", "X-Content-Type-Options": "nosniff"}
    if ctype == "image/svg+xml":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    if not ctype:
        headers["Content-Disposition"] = "attachment"
    return Response(content=data, media_type=ctype or "application/octet-stream", headers=headers)


@router.put("/dev/workspaces/{dev_id}/fs/file")
async def file_write(dev_id: str, body: FileWriteIn, ctx: AppContext = Depends(require_auth_mutating)):
    out = await _files(ctx, dev_id).write(body.path, body.text, body.base_sha256, create=body.create)
    if ctx.events:
        ctx.events.publish("global", {"type": "dev_changed", "dev_id": dev_id, "file": body.path})
    return out


@router.post("/dev/workspaces/{dev_id}/fs/mkdir")
async def file_mkdir(dev_id: str, body: PathIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _files(ctx, dev_id).mkdir(body.path)


@router.post("/dev/workspaces/{dev_id}/fs/rename")
async def file_rename(dev_id: str, body: PathIn, ctx: AppContext = Depends(require_auth_mutating)):
    if not body.new_path:
        raise bad_request("new_path is required", "INVALID_PATH")
    return await _files(ctx, dev_id).rename(body.path, body.new_path)


@router.post("/dev/workspaces/{dev_id}/fs/delete")
async def file_delete(dev_id: str, body: PathIn, ctx: AppContext = Depends(require_auth_mutating)):
    return await _files(ctx, dev_id).delete(body.path)


@router.post("/dev/workspaces/{dev_id}/fs/stat")
async def file_stat(dev_id: str, body: StatIn, ctx: AppContext = Depends(require_auth)):
    return {"sha256": await _files(ctx, dev_id).stat_many(body.root, body.paths)}


class BlameIn(BaseModel):
    root: str = Field("wt", pattern="^(wt|wiki)$")
    path: str = Field(min_length=1, max_length=4096)
    line: int = Field(ge=1)
    text: str | None = Field(None, max_length=6 * 1024 * 1024)  # the editor's text when it has unsaved changes


@router.get("/dev/workspaces/{dev_id}/fs/git")
async def file_git(dev_id: str, root: str = Query("wt", pattern="^(wt|wiki)$"), path: str = Query(""), ctx: AppContext = Depends(require_auth)):
    """Whether a file of the worktree / wiki is in a Git working tree (the editor offers Blame then)."""
    return await _files(ctx, dev_id).git_repo(root, path)


@router.post("/dev/workspaces/{dev_id}/fs/blame")
async def file_blame(dev_id: str, body: BlameIn, ctx: AppContext = Depends(require_auth)):
    """Who last changed a line of a file and in which commit (git blame of that line, on the workspace's host)."""
    return await _files(ctx, dev_id).blame(body.root, body.path, body.line, body.text)


@router.get("/dev/workspaces/{dev_id}/fs/search")
async def file_search(dev_id: str, q: str = Query(..., max_length=1000), root: str = Query("wt"), regex: bool = Query(False),
                      case: bool = Query(False), glob: str | None = Query(None, max_length=200), ctx: AppContext = Depends(require_auth)):
    return await _files(ctx, dev_id).search(root, q, regex=regex, case=case, glob=glob or None)


@router.get("/dev/workspaces/{dev_id}/lsp-info")
async def lsp_info_route(dev_id: str, ctx: AppContext = Depends(require_auth)):
    from .lsp import lsp_info

    return await lsp_info(ctx, dev_id)


@router.post("/dev/workspaces/{dev_id}/complete")
async def web_complete(dev_id: str, body: CompleteIn, ctx: AppContext = Depends(require_auth_mutating)):
    """AI inline completion for the web editor (the same model as the VS Code extension's)."""
    _svc(ctx).get(dev_id)
    return await completion.complete(ctx.settings.development.completion, language=body.language, path=body.path,
                                     prefix=body.prefix, suffix=body.suffix)


@router.get("/dev/workspaces/{dev_id}/skills")
async def dev_skills(dev_id: str, ctx: AppContext = Depends(require_auth)):
    """The skills the agent of this workspace gets: worktree, checkout, reference wiki and every open folder."""
    from .. import skills as sk
    from .agent import local_skill_folders

    svc = _svc(ctx)
    row = svc.get(dev_id)
    t = svc.target(row)
    folders = local_skill_folders(ctx, row)
    note = None if t.is_local else (f"Copied to {t.name} (read-only) before each turn; the worktree's own skills load "
                                    "there natively.")
    return {"skills": sk.discover(folders), "folders": [str(f) for f in folders], "note": note}


# ---------------------------------------------------------------------- terminals in the worktree


def _dev_terms_key(dev_id: str) -> str:
    return f"dev_terminals:{dev_id}"


@router.get("/dev/workspaces/{dev_id}/terminals")
def dev_terminals(dev_id: str, ctx: AppContext = Depends(require_auth)):
    """The workspace's terminals (tmux tabs that survive reloads and restarts; also listed in the Terminal view)."""
    from ..kv import kv_get

    _svc(ctx).get(dev_id)
    assert ctx.terminals is not None
    ids = kv_get(ctx, _dev_terms_key(dev_id), [])
    live = [t for t in ctx.terminals.list() if t["id"] in ids and t["state"] != "closed"]
    return {"terminals": live}


@router.post("/dev/workspaces/{dev_id}/terminals", status_code=201)
async def dev_terminal_create(dev_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    """A new shell in the worktree: on this server, or an ssh login on the workspace's host that starts there."""
    from pathlib import Path as _P

    from ..kv import kv_get, kv_put

    svc = _svc(ctx)
    row, t = svc._ready(dev_id)
    assert ctx.terminals is not None
    n = len(dev_terminals(dev_id, ctx)["terminals"]) + 1
    label = f"{row.name[:30]}{f' {n}' if n > 1 else ''}"
    if t.is_local:
        term = await asyncio.to_thread(ctx.terminals.create, row.worktree_path, label)
    elif await asyncio.to_thread(ctx.terminals.remote_ready, t.name):  # in the host's own tmux: survives disconnects and restarts
        term = await asyncio.to_thread(ctx.terminals.create_remote, t.name, row.worktree_path, f"{label} ({t.name})")
    else:
        from ..machines import envfwd
        from .targets import TargetError

        try:
            env_file = await envfwd.push(t)
        except TargetError as exc:
            raise ApiError(502 if exc.code == "DEV_HOST_UNREACHABLE" else 400, exc.code, exc.message)
        argv, _, _ = t.spawn_argv(["sh", "-c", 'exec "${SHELL:-sh}" -l'], row.worktree_path, None, ssh_opts=["-tt"],
                                  env_file=env_file)
        # the remote login shell starts in the worktree; tmux runs the ssh command (shell-quoted argv)
        assert all(isinstance(a, str) for a in argv)
        term = await asyncio.to_thread(ctx.terminals.create, str(_P.home()), f"{label} ({t.name})", command=argv)
    ids = [i for i in kv_get(ctx, _dev_terms_key(dev_id), []) if isinstance(i, str)] + [term["id"]]
    kv_put(ctx, _dev_terms_key(dev_id), ids[-20:])
    return term


# ---------------------------------------------------------------------- navigation without a language server


class NavIn(BaseModel):
    root: str = Field("wt", pattern="^(wt|wiki)$")
    path: str = Field(min_length=1, max_length=4096)
    word: str = Field("", max_length=300)
    language: str = Field("", max_length=50)
    line_text: str = Field("", max_length=20_000)
    col: int = Field(1, ge=1)


@router.post("/dev/workspaces/{dev_id}/nav/definition")
async def nav_definition(dev_id: str, body: NavIn, ctx: AppContext = Depends(require_auth)):
    from .nav import Nav

    return {"locations": await Nav(_files(ctx, dev_id)).definition(body.root, body.path, body.word, body.language, body.line_text, body.col)}


@router.post("/dev/workspaces/{dev_id}/nav/references")
async def nav_references(dev_id: str, body: NavIn, ctx: AppContext = Depends(require_auth)):
    from .nav import Nav

    return {"locations": await Nav(_files(ctx, dev_id)).references(body.root, body.word, body.language)}


class UmlIn(BaseModel):
    root: str = Field("wt", pattern="^(wt|wiki)$")
    name: str = Field(min_length=1, max_length=200)
    path: str | None = Field(None, max_length=4096)  # the file it was asked from: its definition there wins
    parts: list[str] | None = Field(None, max_length=4)  # class / parents / children / users; default: all
    tests: bool = False  # also test classes / files (left out by default)
    at_path: str | None = Field(None, max_length=4096)  # the class's definition when already known (no search)
    at_line: int | None = Field(None, ge=1)


@router.post("/dev/workspaces/{dev_id}/uml")
async def uml_diagram(dev_id: str, body: UmlIn, ctx: AppContext = Depends(require_auth)):
    """A UML class diagram around a class: its members, parent classes, derived classes and users (or some of them)."""
    from .files import norm_rel
    from .uml import PARTS, Uml

    parts = set(body.parts or PARTS)
    if not parts <= set(PARTS):
        raise bad_request(f"parts are {', '.join(PARTS)}", "INVALID_PARTS")
    at = (norm_rel(body.at_path), body.at_line) if body.at_path and body.at_line else None
    return await Uml(_files(ctx, dev_id)).diagram(body.root, body.name.strip(), body.path, parts, at, body.tests)


class GraphIn(BaseModel):
    kind: str = Field(pattern="^(calls|deps|op|impact|sequence)$")
    root: str = Field("wt", pattern="^(wt|wiki)$")
    name: str | None = Field(None, max_length=200)  # calls: the function; op: the operator (`add` or `add.Tensor`)
    path: str | None = Field(None, max_length=4096)  # calls: the file it was asked from; deps: the file
    parts: list[str] | None = Field(None, max_length=2)  # calls: callers / callees; default: both
    tests: bool = False  # also tests (left out by default)
    at_path: str | None = Field(None, max_length=4096)  # calls: the function's definition when already known
    at_line: int | None = Field(None, ge=1)
    depth: int = Field(2, ge=1, le=4)  # sequence: how many levels of calls to follow


@router.post("/dev/workspaces/{dev_id}/graph")
async def graph(dev_id: str, body: GraphIn, ctx: AppContext = Depends(require_auth)):
    """Diagrams besides the UML one: a call graph, include / import dependencies, a PyTorch operator's path, or the
    impact of the workspace's changes (see graphs.py)."""
    from .files import norm_rel
    from .graphs import Graphs

    g = Graphs(_files(ctx, dev_id))
    name = (body.name or "").strip()
    if body.kind == "calls":
        parts = set(body.parts or ("callers", "callees"))
        if not parts <= {"callers", "callees"}:
            raise bad_request("parts are callers, callees", "INVALID_PARTS")
        at = (norm_rel(body.at_path), body.at_line) if body.at_path and body.at_line else None
        return await g.calls(body.root, name, body.path, at, body.tests, parts)
    if body.kind == "sequence":
        at = (norm_rel(body.at_path), body.at_line) if body.at_path and body.at_line else None
        return await g.sequence(body.root, name, body.path, at, body.depth, body.tests)
    if body.kind == "deps":
        if not body.path:
            raise bad_request("path is required", "INVALID_PATH")
        return await g.deps(body.root, norm_rel(body.path), body.tests)
    if body.kind == "op":
        return await g.op(body.root, name)
    row = _svc(ctx).get(dev_id)
    return await g.impact("wt", row.base_ref or "HEAD~1", body.tests)
