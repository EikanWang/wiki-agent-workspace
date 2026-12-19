"""Job manager: runs app-driven agent turns, serializes jobs per agent session, persists
events with monotonically increasing `seq`, and fans them out to SSE subscribers.
"""

from __future__ import annotations

import asyncio
import json
import re
import logging
from pathlib import Path
from typing import Any, AsyncIterator

from .. import agent_dispatch
from ..db import Database, iso, new_id, utcnow
from ..errors import ApiError, conflict, not_found
from ..events import EventBus
from ..models import AgentSession, Job, JobEvent, Message
from .base import AgentAdapter, AgentEvent, ProviderError, SubprocessTurn, TurnContext, TurnHandle
from . import base as agents_base
from .registry import ProviderRegistry

log = logging.getLogger("waw.jobs")

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-_]")

def _missing_attachments(context: dict[str, Any]) -> str | None:
    """What is wrong when a file attached to a queued turn (a picture sent with its message, the image discussed …)
    is no longer there when it runs; None when they all are."""
    gone = [Path(str(p)).name for p in context.get("attachments") or [] if not Path(str(p)).is_file()]
    if not gone:
        return None
    return (f"{len(gone)} file{'s' if len(gone) > 1 else ''} attached to this turn {'are' if len(gone) > 1 else 'is'} no longer "
            f"stored ({', '.join(gone[:5])}{', …' if len(gone) > 5 else ''}): send the message again")


class JobManager:
    def __init__(self, db: Database, providers: ProviderRegistry, bus: EventBus, workspace: Path, codex_sandbox: str):
        self.db = db
        self.providers = providers
        self.bus = bus
        self.workspace = workspace
        self.codex_sandbox = codex_sandbox
        self._locks: dict[str, asyncio.Lock] = {}
        self._handles: dict[str, TurnHandle] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._cancel_requested: set[str] = set()
        self._pending_permissions: dict[str, dict[str, Any]] = {}
        self._on_complete: dict[str, Any] = {}
        self._external_cancel: dict[str, Any] = {}  # job id → how to stop an external job's work
        self._key_notes: dict[str, str] = {}  # job id → what switching API keys did, added to its error
        self._team_state: dict[str, dict[str, Any]] = {}  # job id → its team run (agent_dispatch.team_runner)
        self._team_specs: dict[str, Any] = {}  # job id → the team its caller checked (agent_dispatch.TeamSpec)
        self._shutting_down = False
        self.locks = None       # LockService of the primary root, set by main
        self.documents = None   # DocumentService of the primary root, set by main
        self.registry = None    # WorkspaceRegistry: resolves each session's root folder
        self.machines = None    # MachineRegistry: what remote turns get from this server (machines.envfwd)
        self.ctx = None         # AppContext (agent preferences, teams); else the machine registry's (agent_dispatch)
        self._foreign: set[str] = set()  # jobs whose turn runs another provider than their session's: never bound to it

    # ------------------------------------------------------------------ startup
    def mark_interrupted(self) -> int:
        """Jobs that were not finished when the server last stopped are `interrupted`."""
        n = 0
        with self.db.write() as s:
            rows = s.query(Job).filter(Job.status.in_(["queued", "running", "waiting_provider_permission"])).all()
            for j in rows:
                j.status = "interrupted"
                j.error_code = "INTERRUPTED"
                j.error_message = "server restarted while the job was in progress"
                j.finished_at = utcnow()
                if j.agent_message_id:
                    m = s.get(Message, j.agent_message_id)
                    if m and m.status not in TERMINAL:
                        m.status = "interrupted"
                self._append_event_locked(s, j.id, "failed", {"code": "INTERRUPTED", "message": j.error_message, "status": "interrupted"})
                n += 1
        return n

    async def shutdown(self, timeout: float = 5.0) -> int:
        """Server stop: terminate app-owned child processes and settle their jobs as `interrupted`.

        The user did not cancel these turns, so they are not recorded as `cancelled`; nothing is
        re-run automatically on restart (DESIGN §16). Returns the number of interrupted jobs."""
        self._shutting_down = True
        tasks = list(self._tasks.values())
        affected = set(self._tasks.keys())
        for job_id, handle in list(self._handles.items()):
            self._cancel_requested.add(job_id)
            try:
                await handle.cancel()
            except Exception:  # pragma: no cover - best effort
                log.debug("cancel during shutdown failed for %s", job_id, exc_info=True)
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=timeout)
            for t in pending:
                t.cancel()
        n = 0
        with self.db.write() as s:
            for job_id in affected:
                j = s.get(Job, job_id)
                if j is None or j.status in ("completed", "failed", "interrupted"):
                    continue
                j.status = "interrupted"
                j.error_code = "INTERRUPTED"
                j.error_message = "server stopped while the job was in progress"
                j.finished_at = j.finished_at or utcnow()
                if j.agent_message_id:
                    m = s.get(Message, j.agent_message_id)
                    if m and m.status not in ("completed", "failed"):
                        m.status = "interrupted"
                n += 1
        return n

    # ------------------------------------------------------------------ events
    def _append_event_locked(self, s, job_id: str, etype: str, payload: dict[str, Any]) -> dict[str, Any]:
        last = s.query(JobEvent.seq).filter_by(job_id=job_id).order_by(JobEvent.seq.desc()).first()
        seq = (last[0] if last else 0) + 1
        ev = JobEvent(job_id=job_id, seq=seq, type=etype, payload_json=json.dumps(payload, ensure_ascii=False))
        s.add(ev)
        s.flush()
        return {"seq": seq, "type": etype, "payload": payload, "created_at": iso(ev.created_at), "job_id": job_id}

    def _emit(self, job_id: str, etype: str, payload: dict[str, Any]) -> None:
        with self.db.write() as s:
            ev = self._append_event_locked(s, job_id, etype, payload)
        self.bus.publish(f"job:{job_id}", ev)
        self.bus.publish("global", {"type": "job_event", "job_id": job_id, "event_type": etype, "seq": ev["seq"],
                                    "status": payload.get("status"), "thread_id": payload.get("thread_id")})

    async def stream(self, job_id: str, after: int) -> AsyncIterator[dict[str, Any]]:
        q = self.bus.subscribe(f"job:{job_id}")
        try:
            with self.db.read() as s:
                job = s.get(Job, job_id)
                if job is None:
                    raise not_found("job not found", "JOB_NOT_FOUND")
                rows = s.query(JobEvent).filter(JobEvent.job_id == job_id, JobEvent.seq > after).order_by(JobEvent.seq).all()
            last = after
            for r in rows:
                last = r.seq
                yield {"seq": r.seq, "type": r.type, "payload": json.loads(r.payload_json), "created_at": iso(r.created_at), "job_id": job_id}
            if rows and rows[-1].type in ("completed", "failed", "cancelled"):
                return
            with self.db.read() as s:
                job = s.get(Job, job_id)
                if job and job.status in TERMINAL:
                    # replay anything that landed between the query and the subscription
                    with self.db.read() as s2:
                        rows = s2.query(JobEvent).filter(JobEvent.job_id == job_id, JobEvent.seq > last).order_by(JobEvent.seq).all()
                    for r in rows:
                        yield {"seq": r.seq, "type": r.type, "payload": json.loads(r.payload_json), "created_at": iso(r.created_at), "job_id": job_id}
                    return
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield {"seq": last, "type": "heartbeat", "payload": {}, "job_id": job_id}
                    continue
                if ev["seq"] <= last:
                    continue
                last = ev["seq"]
                yield ev
                if ev["type"] in ("completed", "failed", "cancelled"):
                    return
        finally:
            self.bus.unsubscribe(f"job:{job_id}", q)

    # ------------------------------------------------------------------ enqueue
    def enqueue_turn(self, *, session_id: str, thread_id: str | None, prompt: str, context: dict[str, Any],
                     agent_message_id: str | None, kind: str = "turn", cwd: Path | None = None,
                     on_complete=None) -> str:
        job_id = new_id()
        ctx = dict(context)
        if cwd is not None:
            ctx["_cwd"] = str(cwd)
        claimed = agent_dispatch.claim_spec(ctx)  # (in memory only: never stored with the job)
        ctx = agent_dispatch.prepare(self, session_id=session_id, kind=kind, context=ctx)
        spec = agent_dispatch.bind_spec(ctx, claimed)  # (fails closed: a checked team is never checked again)
        with self.db.write() as s:
            s.add(Job(id=job_id, session_id=session_id, thread_id=thread_id, kind=kind, status="queued", prompt=prompt,
                      context_json=json.dumps(ctx, ensure_ascii=False), agent_message_id=agent_message_id))
        if on_complete is not None:
            self._on_complete[job_id] = on_complete
        if (agent_dispatch.config_of(ctx) or {}).get("dispatch") == "team":
            team_state: dict[str, Any] = {}
            self._team_state[job_id] = team_state
            if spec is not None:
                self._team_specs[job_id] = spec
            self._external_cancel[job_id] = lambda: agent_dispatch.team_stop(team_state)
        self._emit(job_id, "queued", {"status": "queued", "thread_id": thread_id, "session_id": session_id})
        self._tasks[job_id] = asyncio.get_running_loop().create_task(self._run(job_id))
        return job_id

    def _lock_for(self, session_id: str) -> asyncio.Lock:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = self._locks[session_id] = asyncio.Lock()
        return lock

    # ------------------------------------------------------------------ external jobs
    def enqueue_external(self, *, session_id: str, thread_id: str | None, prompt: str, context: dict[str, Any],
                         agent_message_id: str | None, kind: str, runner, cancel, on_complete=None) -> str:
        """A job whose work is done elsewhere (an agent system's run answering a discussion): `runner(emit)` reports
        its progress through `emit(type, payload)` and returns (status, text, error code, error message); `cancel()`
        stops the work. It does not take the session's lock (the work runs its own turns) and runs no CLI itself. Its agent
        preferences (agent_dispatch tags) are resolved and kept as for a turn; one that cannot be resolved fails the job
        before `runner` starts. `on_complete(job_id)` is awaited once the job has settled."""
        job_id = new_id()
        context = dict(context)
        claimed = agent_dispatch.claim_spec(context)  # (the work is the caller's own run of it: only recorded)
        context = agent_dispatch.prepare(self, session_id=session_id, kind=kind, context=context)
        agent_dispatch.bind_external_spec(context, claimed)
        cfg = agent_dispatch.config_of(context)
        if cfg is not None:
            cfg.pop("dispatch", None)  # the work is the team's own run
        with self.db.write() as s:
            s.add(Job(id=job_id, session_id=session_id, thread_id=thread_id, kind=kind, status="queued", prompt=prompt,
                      context_json=json.dumps(context, ensure_ascii=False), agent_message_id=agent_message_id))
        self._external_cancel[job_id] = cancel
        if on_complete is not None:
            self._on_complete[job_id] = on_complete
        self._emit(job_id, "queued", {"status": "queued", "thread_id": thread_id, "session_id": session_id})
        self._tasks[job_id] = asyncio.get_running_loop().create_task(self._run_external(job_id, runner))
        return job_id

    async def _run_external(self, job_id: str, runner) -> None:
        try:
            await self._run_external_settled(job_id, runner)
        finally:
            self._team_state.pop(job_id, None)
            self._team_specs.pop(job_id, None)
            cb = self._on_complete.pop(job_id, None)
            if cb is not None:
                try:
                    await cb(job_id)
                except Exception:  # pragma: no cover
                    log.exception("on_complete for %s failed", job_id)

    async def _run_external_settled(self, job_id: str, runner) -> None:
        with self.db.read() as s:
            job = s.get(Job, job_id)
            assert job is not None
            done, error = job.status in TERMINAL, json.loads(job.context_json or "{}").get("_agent_error")
        if done:  # cancelled while queued
            self._tasks.pop(job_id, None)
            self._external_cancel.pop(job_id, None)
            self._cancel_requested.discard(job_id)
            return
        if error:
            self._tasks.pop(job_id, None)
            self._external_cancel.pop(job_id, None)
            self._fail_unresolved(job_id, error)
            return
        with self.db.write() as s:
            job = s.get(Job, job_id)
            assert job is not None
            job.status = "running"
            job.started_at = utcnow()
            thread_id, kind = job.thread_id, job.kind
            if job.agent_message_id:
                m = s.get(Message, job.agent_message_id)
                if m:
                    m.status = "running"
        self._emit(job_id, "running", {"status": "running", "thread_id": thread_id})
        try:
            status, text, code, message = await runner(lambda etype, payload: self._emit(job_id, etype, payload))
        except asyncio.CancelledError:
            status, text, code, message = "cancelled", "", "CANCELLED", "stopped"
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("external job %s crashed", job_id)
            status, text, code, message = "failed", "", "INTERNAL_ERROR", str(exc)[:500]
        finally:
            self._tasks.pop(job_id, None)
            self._external_cancel.pop(job_id, None)
            self._cancel_requested.discard(job_id)
        if status == "completed":
            self._finish(job_id, "completed", None, None, text)
            self._emit(job_id, "completed", {"status": "completed", "text": text, "thread_id": thread_id, "kind": kind})
        elif status == "cancelled":
            self._finish(job_id, "cancelled", "CANCELLED", message or "cancelled by user", text)
            self._emit(job_id, "cancelled", {"status": "cancelled", "text": text, "thread_id": thread_id})
        else:
            self._finish(job_id, "failed", code or "FAILED", message or "failed", text)
            self._emit(job_id, "failed", {"status": "failed", "code": code or "FAILED", "message": message or "failed", "text": text,
                                         "thread_id": thread_id, "hint": "See the run in Agent Studio → Teams; ask again to retry."})

    # ------------------------------------------------------------------ run
    def _fail_unresolved(self, job_id: str, error: dict[str, Any]) -> None:
        code, msg = str(error.get("code") or "AGENT_PREFS_FAILED"), str(error.get("message") or "the agent preferences could not be applied")
        with self.db.read() as s:
            job = s.get(Job, job_id)
            thread_id = job.thread_id if job else None
        self._finish(job_id, "failed", code, msg, "")
        self._emit(job_id, "failed", {"status": "failed", "code": code, "message": msg, "thread_id": thread_id,
                                     "hint": "Check the agent preferences of this task (account menu → Default agent and model…), then retry."})

    def _team_job(self, job_id: str, context: dict[str, Any], cfg: dict[str, Any]):
        """The runner of a job its agent preferences give to a team (agent_dispatch), or None: it cannot, and the job
        failed (never done by one agent instead)."""
        with self.db.read() as s:
            job = s.get(Job, job_id)
            assert job is not None
            sess = s.get(AgentSession, job.session_id)
            kind, prompt, ws = job.kind, job.prompt, (sess.workspace_id if sess is not None else None)
        app = agent_dispatch.app_context(self)
        why = agent_dispatch.team_job_ok(cfg, kind, context)
        if why is None and app is None:
            why = "teams are not available: the app is not ready"
        if why:
            self._fail_unresolved(job_id, {"code": "TEAM_NOT_SUPPORTED", "message": why})
            return None
        root, locks_svc = self._root_and_locks(ws)
        cwd = Path(context["_cwd"]) if context.get("_cwd") else None
        read_only = bool(context.get("_read_only"))
        doc_path = context.get("document_path")
        lock = locks_svc.covering(doc_path) if locks_svc is not None and doc_path else None
        try:
            given = self._team_specs.pop(job_id, None)
            if given is None and (cfg.get("team_run") or {}).get("checked"):  # (its spec is gone: a restart)
                raise ApiError(409, "TEAM_SPEC_INVALID", "the team checked for this job is no longer valid; start it again")
            if given is not None:  # checked by the caller (before its own preparation): not resolved again
                spec = agent_dispatch.checked_spec(given, cfg, read_only=read_only or bool(lock))
            else:
                spec = agent_dispatch.team_spec(app, cfg, read_only=read_only or bool(lock))
        except ApiError as exc:
            self._fail_unresolved(job_id, {"code": exc.code, "message": exc.message})
            return None
        if spec["kind"] != "system":
            self._fail_unresolved(job_id, {"code": "TEAM_NOT_SUPPORTED", "message": "Studio workflows answer wiki discussions and Wiki chats only"})
            return None
        if lock:
            self._emit(job_id, "notice", {"message": f"{doc_path} is locked; every agent of the team runs read-only for this job"})
        self._record_team(job_id, spec, checked=given is not None)
        state = self._team_state.setdefault(job_id, {})
        gone = _missing_attachments(context)
        if gone:
            self._fail_unresolved(job_id, {"code": "ATTACHMENT_MISSING", "message": gone})
            return None
        attachments = [str(p) for p in context.get("attachments", [])]
        return agent_dispatch.team_runner(app, spec, agent_dispatch.with_instructions(prompt, cfg),
                                          title=f"{cfg.get('feature') or kind}: {spec['name']}",
                                          workdir=agent_dispatch.team_workdir(cwd, root), attachments=attachments, state=state)

    def _record_team(self, job_id: str, spec: dict[str, Any], *, checked: bool) -> None:
        """Keeps on the job the team that does it, as the run's snapshot has it (agent_dispatch.team_receipt)."""
        with self.db.write() as s:
            job = s.get(Job, job_id)
            if job is None:
                return
            c = json.loads(job.context_json or "{}")
            if isinstance(c.get("agent_config"), dict):
                c["agent_config"]["team_run"] = agent_dispatch.team_receipt(spec, checked=checked)
                job.context_json = json.dumps(c, ensure_ascii=False)

    async def _run(self, job_id: str) -> None:
        with self.db.read() as s:
            job = s.get(Job, job_id)
            assert job is not None
            s.get(AgentSession, job.session_id)
            session_id = job.session_id
            context = json.loads(job.context_json or "{}")
        cfg = agent_dispatch.config_of(context)
        if context.get("_agent_error") or (cfg or {}).get("dispatch") == "team":
            # (no session lock: a team runs its own sessions; a preference that cannot be applied runs nothing)
            with self.db.read() as s:
                cur = s.get(Job, job_id)
                terminal = cur is None or cur.status in TERMINAL
            if not terminal:
                if context.get("_agent_error"):
                    self._fail_unresolved(job_id, context["_agent_error"])
                else:
                    runner = self._team_job(job_id, context, cfg or {})
                    if runner is not None:
                        return await self._run_external(job_id, runner)
            self._tasks.pop(job_id, None)
            self._external_cancel.pop(job_id, None)
            self._team_state.pop(job_id, None)
            self._team_specs.pop(job_id, None)
            self._cancel_requested.discard(job_id)
            cb = self._on_complete.pop(job_id, None)
            if cb is not None:
                try:
                    await cb(job_id)
                except Exception:  # pragma: no cover
                    log.exception("on_complete for %s failed", job_id)
            return
        lock = self._lock_for(session_id)
        if lock.locked():
            log.info("job %s waiting for session %s", job_id, session_id)
            self._emit(job_id, "waiting", {"status": "queued", "message": "waiting for session: another job is using this agent session"})
        async with lock:
            log.info("job %s acquired session %s (cancel requested=%s)", job_id, session_id, job_id in self._cancel_requested)
            try:
                if job_id in self._cancel_requested:
                    self._cancel_requested.discard(job_id)
                    with self.db.read() as s:
                        cur = s.get(Job, job_id)
                    if cur is not None and cur.status not in TERMINAL:  # not already finished by cancel()
                        self._finish(job_id, "cancelled", "CANCELLED", "cancelled before it started", "")
                        self._emit(job_id, "cancelled", {"status": "cancelled"})
                else:
                    await self._run_locked(job_id)
            except Exception as exc:  # pragma: no cover - defensive
                log.exception("job %s crashed", job_id)
                self._finish(job_id, "failed", "INTERNAL_ERROR", str(exc)[:500], "")
                self._emit(job_id, "failed", {"status": "failed", "code": "INTERNAL_ERROR", "message": "unexpected error running the job"})
            finally:
                log.info("job %s released session %s", job_id, session_id)
                self._handles.pop(job_id, None)
                self._foreign.discard(job_id)
                self._cancel_requested.discard(job_id)
                self._pending_permissions.pop(job_id, None)
                self._tasks.pop(job_id, None)
                cb = self._on_complete.pop(job_id, None)
                if cb is not None:
                    try:
                        await cb(job_id)
                    except Exception:  # pragma: no cover
                        log.exception("on_complete for %s failed", job_id)

    async def _run_locked(self, job_id: str) -> None:
        with self.db.write() as s:
            job = s.get(Job, job_id)
            assert job is not None
            session = s.get(AgentSession, job.session_id)
            assert session is not None
            job.status = "running"
            job.started_at = utcnow()
            if job.agent_message_id:
                m = s.get(Message, job.agent_message_id)
                if m:
                    m.status = "running"
            sess_id = session.id
            provider = session.provider
            native_id = session.native_id
            display_name = session.display_name
            model, variant = session.model, session.variant
            session_ws = session.workspace_id
            prompt = job.prompt
            context = json.loads(job.context_json or "{}")
            thread_id = job.thread_id
            kind = job.kind
        cfg = agent_dispatch.config_of(context)
        if cfg is not None:  # this turn only: the session keeps its own agent and model
            own = provider
            provider, model, variant, foreign = agent_dispatch.turn_choice(cfg, provider, model, variant)
            prompt = agent_dispatch.with_instructions(prompt, cfg)
            if foreign:
                native_id = None  # (the session's conversation belongs to its own CLI)
                self._foreign.add(job_id)
                self._emit(job_id, "notice", {"message": f"this task runs with {provider} (its agent preferences) in a new conversation; "
                                                         f"the session's own agent, {own}, is unchanged"})
        self._emit(job_id, "running", {"status": "running", "provider": provider, "native_session_id": native_id, "model": model, "variant": variant})

        used_key: str | None = None  # the API key (key file or env script) the turn runs with
        mode: str | None = None
        adapter: AgentAdapter | None = None
        root: Path | None = None
        remote = None
        try:
            adapter = self.providers.get(provider)
            caps = await self.providers.capabilities(provider)
            mode = caps.mode
            if not caps.available and not context.get("_remote"):  # a remote turn runs the machine's own CLI
                raise ProviderError("PROVIDER_UNAVAILABLE", caps.error or f"{provider} is not available")
            cwd = Path(context["_cwd"]) if context.get("_cwd") else None
            root, locks_svc = self._root_and_locks(session_ws)
            lock = None
            doc_path = context.get("document_path")
            if locks_svc is not None and doc_path and kind == "turn":
                lock = locks_svc.covering(doc_path)
            sandbox = self.codex_sandbox if provider == "codex" else None
            if context.get("_read_only") and provider in ("codex", "antigravity"):
                sandbox = "read-only"  # e.g. PR priority: the agent only reads
            if lock:
                prompt = (prompt + "\n\nIMPORTANT: The user has LOCKED this document" + (f" (reason: {lock['reason']})" if lock.get("reason") else "")
                          + ". It is read-only for you: answer the question, but do NOT modify this file or anything under "
                          + (lock["path"] or "the workspace") + ". If asked to edit, explain that the path is locked instead.")
                if provider in ("codex", "antigravity"):
                    sandbox = "read-only"
                self._emit(job_id, "notice", {"message": f"{doc_path} is locked; the agent runs read-only for this turn" + (" (Codex sandbox read-only)" if provider == "codex" else " (Antigravity plan mode)" if provider == "antigravity" else "")})
            pre_sha = None
            if lock:
                try:
                    pre_sha = self._sha_of(doc_path, root)
                except Exception:
                    pre_sha = None
            skill_roots: list[Path] = []
            skill_deny: list[str] = []
            if kind in ("turn", "review", "preview"):
                prompt, skill_roots, skill_deny = self._with_skills(prompt, root, cwd, context)
            isolate = context.get("_isolate") if context.get("_isolate") in ("instructions", "full") else None
            if isinstance(context.get("_instructions"), list):
                from .. import instructions

                prompt = instructions.with_instructions(self.db, sess_id, native_id, [str(p) for p in context["_instructions"]], prompt)
            if isolate:
                from .. import instructions

                why = instructions.limits(provider, mode, bool(context.get("_remote")))
                if why:
                    self._emit(job_id, "notice", {"message": why})
            remote = None
            if context.get("_remote"):  # PR Development on an SSH host: the provider CLI runs there, in the worktree
                from ..development.targets import RemoteExec

                if caps.mode == "server":
                    raise ProviderError("PROVIDER_UNAVAILABLE", "OpenCode server mode cannot run turns on an SSH host; "
                                        "use agents.opencode.mode = \"cli\" (or Codex) for remote development workspaces")
                r = context["_remote"]
                remote = RemoteExec(list(r["ssh_prefix"]), dict(r.get("bins") or {}), str(r.get("cwd") or ""),
                                    pre=str(r.get("pre") or ""))
                if provider == "opencode" and r.get("skill_dirs"):
                    from ..skills import opencode_env

                    remote.env = {"OPENCODE_CONFIG_CONTENT": opencode_env([Path(x) for x in r["skill_dirs"]], {})["OPENCODE_CONFIG_CONTENT"]}
                if r.get("machine"):
                    await self._remote_setup(remote, str(r["machine"]), provider)
            gone = _missing_attachments(context)
            if gone:  # (the turn never runs without a file it was given)
                raise ProviderError("ATTACHMENT_MISSING", gone)
            attachments = [Path(p) for p in context.get("attachments", [])]
            if caps.mode == "server" and provider == "opencode":
                from ..message_inputs import IMAGES_UNSUPPORTED, sent_pictures

                if sent_pictures(attachments):  # (its HTTP API gets the text only: never leave them out silently)
                    raise ProviderError("IMAGES_UNSUPPORTED", IMAGES_UNSUPPORTED)
            if remote and attachments:  # pictures go with the turn: copied to the host, where the CLI reads them
                attachments = await self._remote_attachments(remote, attachments, job_id)
            turn = TurnContext(prompt=prompt, workspace=root, native_session_id=native_id,
                               title=display_name or (doc_path and f"Wiki: {doc_path}"),
                               cwd=cwd, sandbox=sandbox, model=model, variant=variant,
                               attachments=attachments,
                               remote=remote, skill_roots=[] if remote else skill_roots, skill_deny=[] if remote else skill_deny,
                               path=[Path(p) for p in context.get("_path") or []] if not remote else [],
                               network=bool(context.get("_network")), writable=[Path(p) for p in context.get("_writable") or []],
                               web_search=bool(context.get("_web_search")), isolate=isolate)
            used_key = agents_base.active_key()
            if job_id in self._cancel_requested:  # stopped while the turn was being prepared: nothing is started
                self._finish(job_id, "cancelled", "CANCELLED", "cancelled before it started", "")
                self._emit(job_id, "cancelled", {"status": "cancelled", "thread_id": thread_id})
                return
            handle = await adapter.resume_turn(turn)
            if turn.path and isinstance(handle, SubprocessTurn):
                handle.prepend_path(turn.path)
        except ProviderError as exc:
            if await self._switch_key(job_id, used_key, mode, exc.code, exc.message, worked=False,
                                      model=model, adapter=adapter, root=root, remote=remote is not None):
                return await self._run_locked(job_id)
            msg = exc.message
            if (note := self._key_notes.pop(job_id, None)):
                msg = f"{msg}\n\n{note}"
            self._finish(job_id, "failed", exc.code, msg, "")
            self._emit(job_id, "failed", {"status": "failed", "code": exc.code, "message": _ANSI.sub("", msg), "thread_id": thread_id})
            return

        self._handles[job_id] = handle
        if job_id in self._cancel_requested:  # stopped while the turn was starting: cancel() found no handle yet
            try:
                await handle.cancel()  # (stops what the adapter started; a CLI not started yet never starts)
            except Exception:  # pragma: no cover - the job settles as cancelled all the same
                log.debug("cancel after start failed for %s", job_id, exc_info=True)
            self._finish(job_id, "cancelled", "CANCELLED", "cancelled before it started", "")
            self._emit(job_id, "cancelled", {"status": "cancelled", "thread_id": thread_id})
            return
        texts: dict[str, str] = {}
        order: list[str] = []
        final: AgentEvent | None = None
        worked = False  # the agent answered or acted: a re-run with another key could repeat it
        events = handle.events()
        try:
            async for ev in events:
                if ev.type == "started":
                    nid = ev.payload.get("native_session_id")
                    if nid:
                        self._bind_native_id(job_id, nid)
                    self._emit(job_id, "started", {"status": "running", "native_session_id": nid})
                elif ev.type == "delta":
                    worked = True
                    pid = ev.payload.get("part_id", "t")
                    if pid not in texts:
                        order.append(pid)
                        texts[pid] = ""
                    if ev.payload.get("replace"):
                        texts[pid] = ev.payload.get("text", "")
                    else:
                        texts[pid] += ev.payload.get("text", "")
                    self._emit(job_id, "delta", {"part_id": pid, "text": ev.payload.get("text", ""), "replace": bool(ev.payload.get("replace"))})
                elif ev.type == "tool_activity":
                    worked = True
                    self._emit(job_id, "tool_activity", ev.payload)
                elif ev.type == "turn_model":
                    self._emit(job_id, "turn_model", ev.payload)
                elif ev.type == "notice":
                    self._emit(job_id, "notice", ev.payload)
                elif ev.type == "permission_request":
                    worked = True
                    req = dict(ev.payload)
                    req["job_id"] = job_id
                    self._pending_permissions[job_id] = req
                    with self.db.write() as s:
                        j = s.get(Job, job_id)
                        if j:
                            j.status = "waiting_provider_permission"
                            j.pending_permission_json = json.dumps(req, ensure_ascii=False)
                    payload = {**req, "status": "waiting_provider_permission"}
                    if not req.get("relay_supported"):
                        payload["message"] = ("The provider asked for a permission that this mode cannot relay. "
                                              "Answer it in the provider's own terminal, or use the terminal tab to continue.")
                    self._emit(job_id, "permission_request", payload)
                elif ev.type in ("completed", "failed", "cancelled"):
                    final = ev
                    break
        except Exception as exc:  # adapter bug or transport failure
            log.exception("adapter failure in job %s", job_id)
            final = AgentEvent("failed", {"code": "PROVIDER_FAILED", "message": f"adapter error: {exc.__class__.__name__}"})
        finally:
            # We leave the loop on the terminal event; close the generator now so the adapter runs its
            # cleanup (process wait, transport close) deterministically instead of at garbage collection.
            try:
                await events.aclose()
            except Exception:  # pragma: no cover - adapter cleanup must never mask the result
                log.debug("closing adapter event stream for job %s failed", job_id, exc_info=True)

        text = final.payload.get("text") if final and final.type == "completed" else None
        if text is None:
            text = "".join(texts[p] for p in order)
        if final is None:
            final = AgentEvent("failed", {"code": "PROVIDER_FAILED", "message": "the provider ended without a result"})
        if lock and pre_sha is not None:
            try:
                post_sha = self._sha_of(doc_path, root)
            except Exception:
                post_sha = pre_sha
            if post_sha != pre_sha:
                # Never revert silently (DESIGN §14); make the violation loud and traceable.
                warning = f"{doc_path} is locked but was modified during this agent turn. Review the diff and revert with Git if unwanted."
                self._emit(job_id, "lock_violation", {"path": doc_path, "before_sha256": pre_sha, "after_sha256": post_sha,
                                                      "message": warning})
                self.bus.publish("global", {"type": "lock_violation", "path": doc_path, "job_id": job_id, "message": warning})
        if final.type == "completed":
            self._finish(job_id, "completed", None, None, text)
            self._emit(job_id, "completed", {"status": "completed", "text": text, "thread_id": thread_id, "kind": kind})
        elif final.type == "cancelled":
            self._finish(job_id, "cancelled", "CANCELLED", "cancelled by user", text)
            self._emit(job_id, "cancelled", {"status": "cancelled", "text": text, "thread_id": thread_id})
        else:
            code = final.payload.get("code", "PROVIDER_FAILED")
            msg = _ANSI.sub("", final.payload.get("message", "provider failed"))
            if await self._switch_key(job_id, used_key, mode, code, msg, worked=worked or bool(text),
                                      model=model, adapter=adapter, root=root, remote=remote is not None):
                return await self._run_locked(job_id)
            if (note := self._key_notes.pop(job_id, None)):
                msg = f"{msg}\n\n{note}"
            self._finish(job_id, "failed", code, msg, text)
            self._emit(job_id, "failed", {"status": "failed", "code": code, "message": msg, "text": text, "thread_id": thread_id,
                                         "hint": self._hint_for(code, provider)})
            self._mark_session_from_failure(job_id, code)

    def skill_folders(self, root: Path | None, cwd: Path | None, context: dict[str, Any]) -> list[Path]:
        """Folders whose skills a turn should have: its working folder and session folder, the projects the request
        names (`_skill_folders`: the file / folder a chat is about, dev worktree / checkout / wiki, a PR's local
        checkout — each with its project root), the reference folders of this discussion (`_ref_folders`), every open
        folder and every connected folder (repositories' local checkouts, PR repositories' wikis)."""
        from ..skills import connected_folders

        folders = self.own_skill_folders(root, cwd, context)
        for p in [*([rt.root for rt in self.registry.runtimes.values()] if self.registry is not None else []),
                  *connected_folders(self.db)]:
            if p is not None and p not in folders:
                folders.append(p)
        return folders

    def own_skill_folders(self, root: Path | None, cwd: Path | None, context: dict[str, Any]) -> list[Path]:
        """The turn's own folders, whose skills a chat gets by default: those the request names (`_skill_folders`),
        its working and session folder, and the reference folders of this discussion (`_ref_folders`)."""
        folders: list[Path] = []
        for p in [*[Path(x) for x in context.get("_skill_folders") or []], cwd, root, *[Path(x) for x in context.get("_ref_folders") or []]]:
            if p is not None and p not in folders:
                folders.append(p)
        return folders

    async def _remote_attachments(self, remote: Any, files: list[Path], job_id: str) -> list[Path]:
        """Local pictures of a turn copied to the SSH host (~/.cache/wiki-agent-workspace/attachments/<job>/<n>/): their
        paths there, each with its own file name (the prompt names a picture by it: message_inputs.prompt_section)."""
        import shlex

        out: list[Path] = []
        for f in files:
            name = shlex.quote(f.name)
            script = (f'd="$HOME/.cache/wiki-agent-workspace/attachments/{job_id}/{len(out)}"; umask 077 && mkdir -p "$d" && '
                      f'cat > "$d"/{name} && printf %s "$d"/{name}')
            proc = await asyncio.create_subprocess_exec(*remote.ssh_prefix, "sh -c " + shlex.quote(script), stdin=asyncio.subprocess.PIPE,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                so, se = await asyncio.wait_for(proc.communicate(f.read_bytes()), timeout=120)
            except TimeoutError:
                proc.kill()
                raise ProviderError("ATTACHMENT_COPY_FAILED", "copying a picture to the host timed out")
            if proc.returncode != 0 or not so.strip():
                raise ProviderError("ATTACHMENT_COPY_FAILED", f"could not copy a picture to the host: {se.decode(errors='replace').strip()[:300]}")
            out.append(Path(so.decode().strip()))
        return out

    async def _remote_setup(self, remote: Any, machine: str, provider: str) -> None:
        """A turn on a machine: its CLI must be there (as of the last probe); it gets the variables the machine is
        given from this server (a 0600 file, sourced then deleted) and the opencode settings setup copied there."""
        if self.machines is None:
            return
        from ..development.targets import TargetError, sh_path, target_for
        from ..machines import envfwd

        try:
            caps = json.loads(self.machines.row(machine).capabilities_json or "null") or {}
        except Exception:
            caps = {}
        tool = (caps.get("tools") or {}).get(provider)
        if tool is not None and not tool.get("ok"):
            raise ProviderError("PROVIDER_UNAVAILABLE", f"{provider} is not installed on {machine} (as of its last probe): "
                                f"install it with Machines → {machine} → Set up, or probe the machine again")
        if tool and tool.get("version"):
            remote.versions[provider] = str(tool["version"])
        try:
            t = target_for(self.machines.dev, machine)
            if provider == "opencode":
                cfg = sh_path(t.host.work_dir, "opencode/opencode.json")
                remote.pre += f"if [ -f {cfg} ]; then OPENCODE_CONFIG={cfg}; export OPENCODE_CONFIG; fi; "
            remote.env_file = await envfwd.push(t) or ""
        except TargetError as exc:
            raise ProviderError(exc.code, exc.message)

    def _with_skills(self, prompt: str, root: Path | None, cwd: Path | None,
                     context: dict[str, Any]) -> tuple[str, list[Path], list[str]]:
        """(the prompt with its skills list, the skill folders OpenCode loads for the turn, the SKILL.md files the
        turn must not use although its CLI may find them by itself)."""
        from .. import skills as sk

        if "_skill_list" in context:
            # an agent of an agent system: only the skills it was given, already listed in its prompt
            return prompt, [], []
        remote = context.get("_remote")
        if remote:
            # on an SSH host: the skills of every connected folder were copied there (`skill_map`: local skill folder →
            # its copy); the worktree's own skills load natively
            mapping = remote.get("skill_map") or {}
            found = sk.discover_in_roots([Path(x) for x in mapping])
            section = sk.prompt_section(found, mapping)
            return (prompt + "\n\n" + section if section else prompt), [], []
        choice = context.get("_skill_choice")
        if isinstance(choice, dict):
            # a chat: the skills of its own folders, or exactly those ticked for it (`paths`)
            try:
                own = self.own_skill_folders(root, cwd, context)
                offered = sk.offered(own, self.skill_folders(root, cwd, context))
            except Exception:  # pragma: no cover - never fail a turn over skill discovery
                log.exception("skill discovery failed")
                return prompt, [], []
            chosen = choice.get("paths") if isinstance(choice.get("paths"), list) else None
            given = sk.ticked(offered, chosen)
            if chosen is None:
                section = sk.prompt_section(given, chosen=True)
                return (prompt + "\n\n" + section if section else prompt), sk.skill_roots(own), []
            ids = {sk.skill_id(s["path"]) for s in given}
            # (unticked skills of its own folders: its CLI may find them by itself)
            off = [s for s in offered if s["own"] and s not in given]
            section = sk.prompt_section(given, chosen=True, unchosen=off)
            deny = [s["path"] for s in off if sk.skill_id(s["path"]) not in ids]
            return (prompt + "\n\n" + section if section else prompt), [Path(s["path"]).parent for s in given], deny
        folders = self.skill_folders(root, cwd, context)
        try:
            found = sk.discover(folders)
        except Exception:  # pragma: no cover - never fail a turn over skill discovery
            log.exception("skill discovery failed")
            return prompt, [], []
        section = sk.prompt_section(found)
        return (prompt + "\n\n" + section if section else prompt), sk.skill_roots(folders), []

    def _root_and_locks(self, workspace_id: str | None):
        """Root folder and lock service of the session's workspace (multi-root windows)."""
        if self.registry is not None and workspace_id and workspace_id in self.registry.runtimes:
            rt = self.registry.runtimes[workspace_id]
            return rt.root, rt.locks
        return self.workspace, self.locks

    def _sha_of(self, rel: str, root: Path | None = None) -> str | None:
        import hashlib

        p = (root or self.workspace) / rel
        if not p.is_file():
            return None
        return hashlib.sha256(p.read_bytes()).hexdigest()

    async def _switch_key(self, job_id: str, used: str | None, mode: str | None, code: str | None, message: str | None,
                          worked: bool, model: str | None = None, adapter: AgentAdapter | None = None,
                          root: Path | None = None, remote: bool = False) -> bool:
        """The turn failed because its API key cannot run agents (several keys configured): the server switches to the
        next key itself, from the provider's error — key files: [agents] key_switch_command with the next file, env
        scripts: the next script. True: run the turn again with it (the agent had not answered or acted yet). Left
        alone: turns whose model the keys are not for (key_models); with env scripts, OpenCode server mode (`opencode
        serve` has its own environment); with key files, turns on an SSH machine (it has its own key)."""
        kmode = agents_base.key_mode()
        if (used is None or kmode is None or job_id in self._cancel_requested or not agents_base.is_key_failure(code, message)
                or (kmode == "scripts" and mode == "server") or (kmode == "files" and remote)):
            return False
        if model is None and adapter is not None and agents_base.key_status()["models"]:
            try:
                model = (await adapter.default_model(root)).get("model")
            except Exception:  # pragma: no cover - the provider's default stays unknown
                model = None
        if not agents_base.key_applies(model):
            return False
        if kmode == "files" and agents_base.auto_switch():
            self._emit(job_id, "notice", {"message": f"{agents_base.key_label(used)} cannot run agents: switching to the next API key"})
        switched = await agents_base.switch_key(used, message or code or "")
        if switched is None:
            if not agents_base.auto_switch():
                self._key_notes[job_id] = ("Automatic switching is off. Choose another API key in the account menu → "
                                           "Default agent and model… → API keys.")
            elif len(agents_base.key_status()["keys"]) > 1 or kmode == "files":
                self._key_notes[job_id] = ("No other API key is usable now (each failed recently or was refused); a failed key is "
                                           f"tried again {agents_base.KEY_RETRY_AFTER / 60:g} minutes after its failure. Add or fix a key, "
                                           "then choose it in the account menu → Default agent and model… → API keys.")
            return False
        old, new = switched
        if worked:
            self._key_notes[job_id] = f"{old} cannot run agents; the next turns use {new}. Ask again to continue."
            self._emit(job_id, "notice", {"message": f"{old} cannot run agents: switched to {new} for the next turns"})
            return False
        self._emit(job_id, "notice", {"message": f"{old} cannot run agents ({(message or code or '').strip()[:160]}): "
                                                 f"switched to {new}, running the turn again"})
        return True

    @staticmethod
    def _hint_for(code: str, provider: str) -> str:
        if code == "PROVIDER_AUTH_REQUIRED":
            return f"Log in to {provider} in the terminal tab (same OS user), then retry."
        if code == "SESSION_NOT_FOUND":
            return "The provider no longer has this session. Link another session or start a new one."
        if code == "SESSION_BUSY":
            return "The session is busy (possibly an interactive TUI). Finish/exit it, or explicitly choose a new session."
        if code == "PROVIDER_UNAVAILABLE":
            return "Check the provider installation/configuration; the reader and terminal remain usable."
        if code == "PERMISSION_RELAY_UNSUPPORTED":
            return "Respond in the provider's terminal, or switch OpenCode to server mode to relay permissions."
        return "Retry explicitly, or continue in the terminal."

    def _bind_native_id(self, job_id: str, native_id: str) -> None:
        if job_id in self._foreign:  # another provider's conversation: never the session's
            return
        with self.db.write() as s:
            job = s.get(Job, job_id)
            if not job:
                return
            sess = s.get(AgentSession, job.session_id)
            if not sess:
                return
            if sess.native_id is None:
                dup = s.query(AgentSession).filter_by(provider=sess.provider, native_id=native_id, workspace_id=sess.workspace_id).one_or_none()
                if dup is not None and dup.id != sess.id:
                    # extremely unlikely: provider reused an id we already track; keep both consistent
                    sess.native_id = None
                    sess.status = "unavailable"
                    return
                sess.native_id = native_id
            sess.status = "ready"

    def _mark_session_from_failure(self, job_id: str, code: str) -> None:
        if code not in ("SESSION_NOT_FOUND",) or job_id in self._foreign:
            return
        with self.db.write() as s:
            job = s.get(Job, job_id)
            if job:
                sess = s.get(AgentSession, job.session_id)
                if sess:
                    sess.status = "missing"

    def _finish(self, job_id: str, status: str, code: str | None, message: str | None, text: str) -> None:
        # CLIs colour their errors for terminals ("\x1b[91mError:"); store plain text
        message = _ANSI.sub("", message) if message else message
        with self.db.write() as s:
            job = s.get(Job, job_id)
            if not job:
                return
            job.status = status
            job.error_code = code
            job.error_message = message
            job.finished_at = utcnow()
            job.pending_permission_json = None
            if job.agent_message_id:
                m = s.get(Message, job.agent_message_id)
                if m:
                    m.status = status
                    m.content = text if status == "completed" or text else (message or "")

    # ------------------------------------------------------------------ cancel / permissions
    async def cancel(self, job_id: str) -> dict[str, Any]:
        with self.db.read() as s:
            job = s.get(Job, job_id)
        if job is None:
            raise not_found("job not found", "JOB_NOT_FOUND")
        if job.status in TERMINAL:
            return {"job_id": job_id, "status": job.status}
        stop = self._external_cancel.get(job_id)
        if stop is not None:  # its work stops; the job settles as cancelled when it has
            self._cancel_requested.add(job_id)
            stop()
            return {"job_id": job_id, "status": "cancelling"}
        self._cancel_requested.add(job_id)
        handle = self._handles.get(job_id)
        if handle is not None:
            await handle.cancel()
            return {"job_id": job_id, "status": "cancelling"}
        if job.status == "queued":
            # Still waiting for the session lock: finish immediately; _run() will skip it.
            self._finish(job_id, "cancelled", "CANCELLED", "cancelled before it started", "")
            self._emit(job_id, "cancelled", {"status": "cancelled", "thread_id": job.thread_id})
            return {"job_id": job_id, "status": "cancelled"}
        return {"job_id": job_id, "status": job.status}

    async def permission_decision(self, job_id: str, request_id: str, decision: str) -> dict[str, Any]:
        pending = self._pending_permissions.get(job_id)
        if pending is None or pending.get("request_id") != request_id:
            raise conflict("PERMISSION_STALE", "no pending permission request with that id for this job")
        if not pending.get("relay_supported"):
            raise ApiError(409, "PERMISSION_RELAY_UNSUPPORTED", "this provider mode cannot relay permission decisions; answer in the terminal")
        options = pending.get("options") or []
        if options and decision not in options:
            raise ApiError(400, "INVALID_DECISION", f"decision must be one of {options}")
        handle = self._handles.get(job_id)
        if handle is None:
            raise conflict("PERMISSION_STALE", "job is no longer running")
        try:
            await handle.respond_permission(request_id, decision)
        except ProviderError as exc:
            if exc.code == "PERMISSION_STALE":
                raise conflict("PERMISSION_STALE", exc.message)
            raise ApiError(502, exc.code, exc.message)
        self._pending_permissions.pop(job_id, None)
        with self.db.write() as s:
            j = s.get(Job, job_id)
            if j and j.status == "waiting_provider_permission":
                j.status = "running"
                j.pending_permission_json = None
        self._emit(job_id, "running", {"status": "running", "message": f"permission {request_id}: {decision}"})
        return {"job_id": job_id, "status": "running"}

    def get(self, job_id: str) -> dict[str, Any]:
        with self.db.read() as s:
            job = s.get(Job, job_id)
            if job is None:
                raise not_found("job not found", "JOB_NOT_FOUND")
            return job_dict(job)

    async def settle(self, job_ids, timeout: float = 120.0) -> bool:
        """Waits until the jobs `job_ids` have settled (their process ended, their callbacks ran). False: some still run
        after `timeout` seconds."""
        tasks = [t for j in job_ids if j and (t := self._tasks.get(j)) is not None and t is not asyncio.current_task()]
        if not tasks:
            return True
        _, pending = await asyncio.wait(tasks, timeout=timeout)
        if pending:
            log.warning("%d child jobs still running after %.0f s", len(pending), timeout)
        return not pending

    def active_count(self) -> int:
        return len(self._tasks)


def job_dict(job: Job) -> dict[str, Any]:
    try:
        cfg = json.loads(job.context_json or "{}").get("agent_config")
    except (ValueError, AttributeError):
        cfg = None
    return {
        "id": job.id, "session_id": job.session_id, "thread_id": job.thread_id, "kind": job.kind, "status": job.status,
        "error_code": job.error_code, "error_message": job.error_message, "agent_message_id": job.agent_message_id,
        "pending_permission": json.loads(job.pending_permission_json) if job.pending_permission_json else None,
        "created_at": iso(job.created_at), "started_at": iso(job.started_at), "finished_at": iso(job.finished_at),
        "agent_config": cfg if isinstance(cfg, dict) else None,  # the agent preferences it ran with (None: older jobs)
    }
