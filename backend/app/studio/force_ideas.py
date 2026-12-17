"""Task force ideas: a saved discussion of a project with one of the host's agent CLIs about work for one task force,
and the mission drafts it produces (`force_idea`).

- A thread names the force and the agent CLI (provider, model, reasoning level) the user chose; the Project Agent's
  availability and provider checks apply (`planner.availability`, `planner._refusal`).
- `discuss` and `plan` are turns: the user's words go to the CLI (`force_idea_agent.answer`) outside the store's write
  lock, and the turn is recorded only when the thread is still at the version read (one turn at a time per thread).
  Nothing is stored for a failed turn. `plan` replaces the unlaunched drafts, keeps the launched ones, and pins the
  force as the library holds it now (its generation and the force's version).
- `save` replaces one unlaunched draft (normalized by `force_idea_agent.validate_draft`).
- `launch` starts the saved draft as a mission, in the same transaction that records the mission id on the draft: a
  draft is launched at most once, and `save` and `launch` are refused (`stale_generation`) once the library was saved
  again after the drafts were made (`stale`: another generation, or this force gone or changed); `plan` again.
- Only the user launches: an agent's answer is text and drafts, nothing else.
- A force with a fixed workflow (`orchestration: workflow`) has nothing to draft: `plan`, `save` and `launch` are
  refused (`workflow_fixed_plan`) with guidance to launch the objective from the Launch tab; `discuss` works. Hybrid
  drafts keep each task's `stage`.
Every POST carries a `requestId`; a replay returns the thread as it is now.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from ..errors import ApiError
from . import force_catalog, force_idea_agent, force_runtime as runtime, planner, service
from .force_idea_agent import DRAFTS as MAX_NEW_DRAFTS, MAX_DRAFTS, REPLY_LIMIT, TEXT_LIMIT
from .release import canonical
from .service import bad, conflict, missing

log = logging.getLogger(__name__)

ACTIONS = ("discuss", "plan", "save", "launch", "delete")
TURNS = ("discuss", "plan")
TITLE_LIMIT = 60
MAX_MESSAGES = 200
MAX_THREADS = 200  # per project; the list shows them all
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
PLAN_WORDS = "Draft missions from this discussion."

# (store file, thread id) -> (project, ticket) of the turns this process is answering, one at a time per thread.
# Registered and checked under the store's write lock (as project removal is), released when the turn ends.
RUNNING: dict[tuple[str, str], tuple[str, str]] = {}


def _slot(db, tid: str) -> tuple[str, str]:
    return str(service.store_file(db)), tid


def _busy(db, tid: str) -> bool:
    return _slot(db, tid) in RUNNING


def _release(slot: tuple[str, str], ticket: str) -> None:
    if RUNNING.get(slot, (None, None))[1] == ticket:
        RUNNING.pop(slot, None)


def _agent():
    return force_idea_agent


# ====================================================================== reading
def _force(lib: dict[str, Any], force_id: str) -> dict[str, Any] | None:
    return next((f for f in lib["forces"] if f["id"] == force_id), None)


def _row(db, actor: str, project: str, tid: Any):
    row = db.execute("SELECT * FROM force_idea WHERE thread_id=? AND project_id=?",
                     (tid if isinstance(tid, str) else "", project)).fetchone()
    if row is None or row["created_by"] != actor:
        raise missing("Task force discussion not found.")
    return row


def _summary(row) -> dict[str, Any]:
    return {"id": row["thread_id"], "title": row["title"], "forceId": row["force_id"], "provider": row["provider"],
            "model": row["model"], "variant": row["variant"], "updated": row["updated"]}


def _stale(row, generation: int, force: dict[str, Any] | None) -> bool:
    """Whether the library changed since the thread's drafts were made (any save, or this force gone or changed)."""
    return generation != row["generation"] or force is None or force["version"] != row["force_version"]


def _view(db, row) -> dict[str, Any]:
    body = json.loads(row["body"])
    generation, lib = force_catalog._stored(db, row["project_id"])
    return {**_summary(row), "version": row["version"], "generation": row["generation"],
            "forceVersion": row["force_version"],
            "stale": _stale(row, generation, _force(lib, row["force_id"])),
            "busy": _busy(db, row["thread_id"]), "instructions": body.get("instructions") or "",
            "messages": body.get("messages") or [], "drafts": body.get("drafts") or []}


def overview(db, actor: str, project: str) -> dict[str, Any]:
    runtime.require(db, actor, project, "read")
    rows = db.execute("SELECT thread_id,title,force_id,provider,model,variant,updated FROM force_idea "
                      "WHERE project_id=? AND created_by=? ORDER BY updated DESC, rowid DESC LIMIT ?",
                      (project, actor, MAX_THREADS))
    return {"threads": [_summary(r) for r in rows]}


def thread(db, actor: str, project: str, tid: str) -> dict[str, Any]:
    runtime.require(db, actor, project, "read")
    return _view(db, _row(db, actor, project, tid))


def _store(db, row, body: dict[str, Any], **cols: Any) -> None:
    cols = {"version": row["version"] + 1, "updated": max(service.now(), row["updated"]), **cols,
            "body": canonical(body)}
    db.execute(f"UPDATE force_idea SET {', '.join(k + '=?' for k in cols)} WHERE thread_id=?",
               (*cols.values(), row["thread_id"]))


# ====================================================================== checks
def _key(body: Any) -> None:
    if not isinstance(body, dict):
        raise bad("body must be an object")
    if body.get("requestId") is None:
        raise bad("A requestId is required.", location="requestId")


def _int(body: dict[str, Any], key: str, what: str) -> int:
    v = body.get(key)
    if type(v) is not int:
        raise bad(f"{key} is the {what} you read", location=key)
    return v


def _version(row, body: dict[str, Any]) -> None:
    if _int(body, "version", "version of the discussion") != row["version"]:
        raise conflict("The discussion was changed elsewhere. Reload it and apply your edits again.", "stale_version",
                       version=row["version"])


def _current(db, project: str, body: dict[str, Any], force_id: str) -> tuple[int, dict[str, Any]]:
    """The library generation (it must be the one the client read) and the force `force_id` in it."""
    generation, lib = force_catalog._stored(db, project)
    if _int(body, "generation", "generation of the task forces") != generation:
        raise conflict("The task forces were changed elsewhere. Reload them and try again.", "stale_generation",
                       generation=generation)
    force = _force(lib, force_id)
    if force is None:
        raise conflict("This task force is no longer in the library.", "force_missing")
    return generation, force


def _not_busy(db, tid: str) -> None:
    if _busy(db, tid):
        raise conflict("The agent is still answering in this discussion.", "idea_busy")


def _text(body: dict[str, Any], required: bool) -> str:
    text = body.get("text", "")
    if text is None:
        text = ""
    if not isinstance(text, str) or len(text) > TEXT_LIMIT:
        raise bad(f"A message is text of at most {TEXT_LIMIT:,} characters.", location="text")
    if required and not text.strip():
        raise bad("Write a message first.", location="text")
    return text.strip()


def _draft(body: dict[str, Any], drafts: list[dict[str, Any]]) -> dict[str, Any]:
    did = body.get("draft")
    d = next((d for d in drafts if d["id"] == did), None) if isinstance(did, str) else None
    if d is None:
        raise missing("This mission draft is not in the discussion.", "draft_missing")
    if d.get("mission"):
        raise conflict("This draft was launched already.", "draft_launched", mission=d["mission"])
    return d


def _not_fixed(db, row) -> None:
    """Refuse drafting, saving and launching once the thread's force (as the library holds it now) runs a fixed
    workflow: checked before any stale refusal, since drafting again cannot help; the objective goes to Launch."""
    _, lib = force_catalog._stored(db, row["project_id"])
    if force_idea_agent.fixed(_force(lib, row["force_id"])):
        raise conflict(force_idea_agent.FIXED, "workflow_fixed_plan")


def _fresh(db, row) -> dict[str, Any]:
    """The force of the thread and the library generation, both exactly as when its drafts were made."""
    generation, lib = force_catalog._stored(db, row["project_id"])
    force = _force(lib, row["force_id"])
    if _stale(row, generation, force):
        raise conflict("The task forces changed since these drafts were made. Draft the missions again.",
                       "stale_generation", generation=generation)
    return {"generation": generation, "force": force}


def _validated(force: dict[str, Any], objective: Any, tasks: Any) -> dict[str, Any]:
    got = _agent().validate_draft(force, objective, tasks)
    return {"objective": got["objective"], "tasks": got["tasks"]}


# ====================================================================== create
def create(db, actor: str, project: str, body: Any, agent: dict[str, str] | None = None) -> dict[str, Any]:
    """A new discussion about force `forceId` (library `generation`) answered by {provider, model, variant}, or by
    `agent`, the choice resolved over the Studio preferences (`planner.agent_choice`: its instructions are kept
    with the discussion)."""
    runtime.require(db, actor, project, "run")
    _key(body)
    force_id = body.get("forceId")
    if not (isinstance(force_id, str) and ID.fullmatch(force_id)):
        raise bad("Choose a saved task force.", location="forceId")
    src = agent if agent is not None else body
    provider, model, variant = src.get("provider"), src.get("model") or "", src.get("variant") or ""
    instructions = (agent or {}).get("instructions") or ""
    if not isinstance(provider, str) or not provider or len(provider) > 40:
        raise bad("Choose the agent CLI that answers (provider).", location="provider")
    if not isinstance(model, str) or len(model) > 120 or any(c.isspace() for c in model):
        raise bad("model is a model identifier without spaces (empty: the provider's default)", location="model")
    if not isinstance(variant, str) or len(variant) > 40:
        raise bad("invalid reasoning level", location="variant")
    from ..sessions import clean_model
    _, variant = clean_model(model, variant)

    def make():
        generation, force = _current(db, project, body, force_id)
        probs = planner._refusal(provider)
        if probs:
            raise conflict(probs[0]["message"], probs[0]["code"], diagnostics=probs)
        n = db.execute("SELECT count(*) FROM force_idea WHERE project_id=?", (project,)).fetchone()[0]
        if n >= MAX_THREADS:
            raise conflict(f"A project keeps at most {MAX_THREADS} task force discussions. Delete one you no longer "
                           "need first.", "too_many_threads")
        tid = "fi_" + service.new_id()[:16]
        t = service.now()
        db.execute("INSERT INTO force_idea(thread_id,project_id,created_by,force_id,force_version,title,provider,model,"
                   "variant,generation,version,created,updated,body) VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?,?)",
                   (tid, project, actor, force_id, force["version"], "New discussion", provider, model, variant or "",
                    generation, t, t, canonical({"messages": [], "drafts": [],
                                                 **({"instructions": instructions} if instructions else {})})))
        return {"id": tid}

    ref = service.receipt(db, actor, "force-idea:" + project, body.get("requestId"),
                          service.strip_key(body), make)
    return thread(db, actor, project, ref["id"])


# ====================================================================== turns
class _New(Exception):
    pass


def _never():
    raise _New


def _scope(tid: str) -> str:
    return "force-idea:" + tid


def _payload(project: str, tid: str, body: dict[str, Any]) -> list[Any]:
    return [project, tid, service.strip_key(body)]


def _prepare(db, actor: str, project: str, tid: str, body: dict[str, Any], action: str,
             ticket: str) -> dict[str, Any]:
    """Under the write lock: the thread when `body.requestId` was answered already ({done}), else the turn ticketed
    ({view, catalog, words}: the thread before the user's message, the library now, the user's words)."""
    runtime.require(db, actor, project, "run")
    row = _row(db, actor, project, tid)
    try:
        service.receipt(db, actor, _scope(tid), body.get("requestId"), _payload(project, tid, body), _never)
        return {"done": thread(db, actor, project, tid)}
    except _New:
        pass
    _not_busy(db, tid)
    _version(row, body)
    if action == "plan":
        _not_fixed(db, row)
    _current(db, project, body, row["force_id"])
    view = _view(db, row)
    words = _text(body, required=action == "discuss" or not view["messages"])
    if len(view["messages"]) + 2 > MAX_MESSAGES:
        raise conflict(f"A discussion keeps at most {MAX_MESSAGES} messages. Start a new discussion.",
                       "too_many_messages")
    if action == "plan" and sum(1 for d in view["drafts"] if d.get("mission")) + 1 > MAX_DRAFTS:
        raise conflict(f"A discussion keeps at most {MAX_DRAFTS} drafts. Start a new discussion.", "too_many_drafts")
    probs = planner._refusal(row["provider"])
    if probs:
        raise conflict(probs[0]["message"], probs[0]["code"], diagnostics=probs)
    view.pop("busy", None)
    catalog = force_catalog.catalog(db, actor, project)
    RUNNING[_slot(db, tid)] = (project, ticket)  # last: nothing after it can fail before the commit
    return {"view": view, "catalog": catalog, "words": words, "slot": _slot(db, tid)}


def _answer_of(got: Any, action: str, force: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """The agent's {text, drafts}, checked again: no drafts for a discussion turn, 1..8 valid drafts for a plan."""
    if not isinstance(got, dict) or not isinstance(got.get("text"), str) or not isinstance(got.get("drafts"), list):
        raise ApiError(502, "idea_invalid_answer", "The agent's answer was not the form asked for.")
    text = got["text"].strip()[:REPLY_LIMIT] or "(no answer)"
    if action == "discuss":
        return text, []
    if force_idea_agent.fixed(force):
        raise conflict(force_idea_agent.FIXED, "workflow_fixed_plan")
    if not 1 <= len(got["drafts"]) <= MAX_NEW_DRAFTS:
        raise ApiError(502, "idea_invalid_answer", f"The agent drafted {len(got['drafts'])} missions "
                       f"(1 to {MAX_NEW_DRAFTS} were asked for). Ask again.")
    drafts = []
    for d in got["drafts"]:
        try:
            if not isinstance(d, dict):
                raise bad("a draft is an object")
            drafts.append(_validated(force, d.get("objective"), d.get("tasks")))
        except ApiError as exc:
            raise ApiError(502, "idea_invalid_answer", f"The agent drafted an invalid mission: {exc.message}") from None
    return text, drafts


def _record(db, actor: str, project: str, tid: str, body: dict[str, Any], action: str, words: str,
            got: Any) -> dict[str, Any]:
    def make():
        runtime.require(db, actor, project, "run")
        row = _row(db, actor, project, tid)
        _version(row, body)
        generation, force = _current(db, project, body, row["force_id"])
        reply, new = _answer_of(got, action, force)
        stored = json.loads(row["body"])
        used = {"provider": row["provider"], "model": row["model"], "variant": row["variant"],
                "instructions": stored.get("instructions") or ""}
        messages = (stored.get("messages") or []) + [
            {"role": "user", "text": words or PLAN_WORDS},
            {"role": "assistant", "text": reply, "agent": {k: v for k, v in used.items() if v}}]
        drafts = stored.get("drafts") or []
        cols: dict[str, Any] = {}
        if action == "plan":
            kept = [d for d in drafts if d.get("mission")]
            if len(kept) + len(new) > MAX_DRAFTS:
                raise conflict(f"A discussion keeps at most {MAX_DRAFTS} drafts. Start a new discussion.",
                               "too_many_drafts")
            drafts = kept + [{"id": "d_" + service.new_id()[:16], **d} for d in new]
            cols = {"generation": generation, "force_version": force["version"]}
        if not any(m["role"] == "user" for m in stored.get("messages") or []) and words:
            title = " ".join(words.split())
            cols["title"] = title[:TITLE_LIMIT] + ("…" if len(title) > TITLE_LIMIT else "")
        _store(db, row, {**stored, "messages": messages, "drafts": drafts}, **cols)
        return {"id": tid}

    service.receipt(db, actor, _scope(tid), body.get("requestId"), _payload(project, tid, body), make)
    return {**thread(db, actor, project, tid), "busy": False}  # this turn's registration ends once it is recorded


async def _worker(box: dict[str, Any], ticket: str, fn, *args) -> Any:
    """`fn(*args)` in a worker thread. Cancelling the caller does not stop the worker: the turn's registration
    (`box["slot"]`, set by the worker once it registered) is kept until the worker finished, then released."""
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        def done(f: asyncio.Future) -> None:
            if not f.cancelled():
                f.exception()  # retrieved: a late failure is the cancelled turn's, not an unhandled one
            if box.get("slot") is not None:
                _release(box["slot"], ticket)
        task.add_done_callback(done)
        raise


async def turn(ctx: Any, session: Any, actor: str, project: str, tid: str, body: dict[str, Any]) -> dict[str, Any]:
    """A `discuss` or `plan` turn: answered by the thread's CLI with no store lock held, then recorded."""
    action, ticket, box = body["action"], service.new_id(), {}

    def prepare(db):
        out = _prepare(db, actor, project, tid, body, action, ticket)
        box["slot"] = out.get("slot")  # None for a replay: nothing was registered
        return out

    try:
        got = await _worker(box, ticket, session.write, prepare)
    except asyncio.CancelledError:
        raise
    except BaseException:
        if box.get("slot") is not None:  # registered, then the commit failed
            _release(box["slot"], ticket)
        raise
    if "done" in got:
        return got["done"]
    try:
        answer = await _agent().answer(ctx, got["view"], got["catalog"], action, got["words"])
    except BaseException as exc:
        _release(box["slot"], ticket)  # nothing runs in a worker: the turn ends here, cancelled or failed
        if isinstance(exc, ApiError) or not isinstance(exc, Exception):
            raise
        log.warning("task force idea turn failed: %r", exc)
        raise ApiError(502, "idea_agent_failed", "The agent could not answer: " +
                       (str(exc) or type(exc).__name__)[:500]) from None
    try:
        out = await _worker(box, ticket, session.write, _record, actor, project, tid, body, action, got["words"],
                            answer)
    except asyncio.CancelledError:
        raise  # still recording: `_worker` releases the registration once the worker finished
    except BaseException:
        _release(box["slot"], ticket)
        raise
    _release(box["slot"], ticket)
    return out


# ====================================================================== save / launch / delete
def change(db, actor: str, project: str, tid: str, body: dict[str, Any]) -> dict[str, Any]:
    """`save` {draft, objective, tasks}, `launch` {draft} or `delete`, each at `version`. Deleting removes the
    conversation and its drafts only: missions launched from it stay."""
    action = body.get("action")
    runtime.require(db, actor, project, "run" if action == "launch" else "edit")

    def make():
        row = _row(db, actor, project, tid)
        _not_busy(db, tid)
        if action == "delete":
            _version(row, body)
            db.execute("DELETE FROM force_idea WHERE thread_id=?", (tid,))
            return {"deleted": tid}
        stored = json.loads(row["body"])
        drafts = stored.get("drafts") or []
        d = _draft(body, drafts)
        _version(row, body)
        _not_fixed(db, row)
        now = _fresh(db, row)
        if action == "save":
            d.update(_validated(now["force"], body.get("objective"), body.get("tasks")))
            _store(db, row, stored)
            return {"id": tid}
        saved = _validated(now["force"], d["objective"], d["tasks"])
        mission = runtime.change(db, actor, project, None, {
            "forceId": row["force_id"], "generation": now["generation"], **saved})
        d["mission"] = mission["id"]
        _store(db, row, stored)
        return {"id": tid, "mission": mission["id"]}

    ref = service.receipt(db, actor, _scope(tid), body.get("requestId"), _payload(project, tid, body), make)
    if action == "delete":
        return {"deleted": ref["deleted"]}
    out = thread(db, actor, project, tid)
    if ref.get("mission"):
        out["mission"] = ref["mission"]
    return out


async def act(ctx: Any, h: Any, actor: str, project: str, tid: str, body: Any) -> dict[str, Any]:
    _key(body)
    action = body.get("action")
    if action not in ACTIONS:
        raise bad("action is one of " + ", ".join(ACTIONS), location="action")
    if action in TURNS:
        return await turn(ctx, h.session, actor, project, tid, body)
    out = await asyncio.to_thread(h.session.write, change, actor, project, tid, body)
    if out.get("mission"):
        runtime.wake(ctx, h, project, out["mission"])
    return out


# ====================================================================== project removal
def remove_project(db, project: str) -> None:
    store = str(service.store_file(db))
    if any(s == store and p == project for (s, _), (p, _) in list(RUNNING.items())):
        raise conflict("Wait for the task force discussion to finish before removing this project.", "project_busy")
    db.execute("DELETE FROM force_idea WHERE project_id=?", (project,))
