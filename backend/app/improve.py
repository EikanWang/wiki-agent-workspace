"""Validate & Improve: the /improve API (docs/USER_GUIDE.md; contract and module notes in improve_sessions.py).

A target is a Studio project workflow, a Studio task force or a standalone versioned workflow, reached only through
`improve_targets` (access, snapshot, validation, isolated execution, apply). Studio targets act as the principal of
the request's `X-Studio-Token` (never stored). Mutations take an optional `requestId`: a repeat returns the first
answer, the same id with another body is `409 request_conflict`.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse

from . import improve_agent as agent, improve_eval as ev, improve_sessions as runner, improve_store as st
from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError

router = APIRouter(prefix="/improve")
TOKEN_HEADER = "x-studio-token"
MODES = ("discuss", "assisted", "autopilot")
SCHEDULE_MODES = ("evaluate", "discuss", "autopilot")


def _token(request: Request) -> str | None:
    return request.headers.get(TOKEN_HEADER) or None


def _app(request: Request):
    return request.app


def _c(request: Request):
    return request.app.state.ctx


def _project(request: Request) -> str | None:
    """The project of the agent preferences: the request's workspace, as for the Project Agent."""
    from .deps import scoped

    try:
        return scoped(_c(request), request).workspace_id or None
    except Exception:  # noqa: BLE001 - no workspace for this request: the global and feature preferences
        return None


def conflict(code: str, message: str, **details: Any) -> ApiError:
    return ApiError(409, code, message, details)


async def _target(request: Request, tid: str, access: str) -> tuple[dict[str, Any], dict[str, Any]]:
    t = await asyncio.to_thread(st.get_target, _c(request), tid)
    snap = await runner.snapshot(_app(request), t["ref"], _token(request), access, fresh=access != "read")
    if snap.get("title") and snap["title"] != t["title"]:
        t = await asyncio.to_thread(st.update_target, _c(request), tid, title=snap["title"])
    return t, snap


def _require_exists(snap: dict[str, Any]) -> None:
    if not snap.get("exists", True):
        raise conflict("target_missing", "the workflow or task force no longer exists")


RECEIPT_WAIT = 30.0  # seconds a repeated requestId waits for the first request's answer


async def _receipted(request: Request, scope: str, body: dict[str, Any], fn, status: int = 200):
    """Run `fn` once per requestId: the receipt is claimed atomically first, so a concurrent repeat waits for (and
    returns) the first answer instead of acting again; a request that fails releases its claim (it can be retried)."""
    ctx = _c(request)
    rid = body.get("requestId") if isinstance(body, dict) else None
    if rid is None:
        return JSONResponse(status_code=status, content=await fn())

    async def attempt():
        kind, code, hit = await asyncio.to_thread(st.receipt_claim, ctx, scope, rid, body)
        if kind != "new":
            return kind, code, hit
        try:
            out = await fn()
        except BaseException:
            await asyncio.to_thread(st.receipt_release, ctx, scope, rid)
            raise
        await asyncio.to_thread(st.receipt_put, ctx, scope, rid, body, status, out)
        return "done", status, out
    waited = 0.0
    while True:
        # the claim and the work it guards are one protected unit: a client that goes away while the claim commits
        # (or while the request runs) never strands a pending receipt, the answer (or the release) is recorded
        kind, code, hit = await runner.uncancellable(attempt())
        if kind == "done":
            return JSONResponse(status_code=code, content=hit)
        if waited >= RECEIPT_WAIT:
            raise conflict("request_in_progress", "a request with this requestId is still running: try again shortly")
        await asyncio.sleep(0.05)
        waited += 0.05


def _flag(body: dict[str, Any], key: str, default: bool = False) -> bool:
    """A boolean option: only a literal JSON true or false (a string "false" must never authorize anything)."""
    v = body.get(key, default)
    if v is None:
        return default
    if not isinstance(v, bool):
        raise ev.bad(f"{key}: true or false", location=key)
    return v


def _body(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ev.bad("the request body must be a JSON object")
    return body


# ====================================================================== views
async def target_view(request: Request, t: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    ctx = _c(request)
    counts = await asyncio.to_thread(st.counts, ctx, t["id"])
    sess = await asyncio.to_thread(st.sessions, ctx, t["id"], 1)
    a = agent.availability(ctx)
    ex = snap.get("execution") or {}
    return {"id": t["id"], "ref": t["ref"], "title": snap.get("title") or t["title"],
            "exists": bool(snap.get("exists", True)), "current": snap.get("current"),
            "execution": {"available": bool(ex.get("available")), "kind": ex.get("kind"), "reason": ex.get("reason"),
                          "notes": list(ex.get("notes") or [])},
            "agent": a | {"settings": agent.choice(ctx, t.get("agent") or {}, project=_project(request)),
                          "custom": bool(agent.saved(t.get("agent"))), "saved": agent.saved(t.get("agent")),
                          "configuredProvider": agent.configured_provider(ctx, a["providers"]),
                          # what a scheduled session would start with now: the schedule's saved workspace (the
                          # request's for a target without a schedule)
                          "scheduleSettings": agent.choice(ctx, t.get("agent") or {}, project=(
                              (t.get("schedule") or {}).get("project") if t.get("schedule") else _project(request)))},
            "counts": counts,
            "lastSession": st.session_summary(sess[0]) if sess else None, "schedule": t.get("schedule"),
            "created": t["created"], "updated": t["updated"]}


def _summary(t: dict[str, Any], counts: dict[str, int], last: dict[str, Any] | None, exists: bool) -> dict[str, Any]:
    return {"id": t["id"], "ref": t["ref"], "title": t["title"], "exists": exists, "counts": counts,
            "lastSession": st.session_summary(last) if last else None, "schedule": t.get("schedule"),
            "updated": t["updated"]}


# ====================================================================== targets
@router.post("/targets")
async def open_target(request: Request, body: dict[str, Any] = Body(...), ctx: AppContext = Depends(require_auth_mutating)):
    ref = ev.ref_of(_body(body).get("ref"))
    snap = await runner.snapshot(_app(request), ref, _token(request), "read", fresh=True)
    t = await asyncio.to_thread(st.open_target, _c(request), ref, snap.get("title") or "")
    return await target_view(request, t, snap)


@router.get("/targets")
async def list_targets(request: Request, kind: str | None = None, store: str | None = None,
                       project: str | None = None, ctx: AppContext = Depends(require_auth)):
    c = _c(request)
    rows = await asyncio.to_thread(st.list_targets, c, kind, store, project)

    async def one(t):
        try:
            snap = await runner.snapshot(_app(request), t["ref"], _token(request), "read")
        except ApiError:
            return None  # a target the principal may not read is not listed
        counts = await asyncio.to_thread(st.counts, c, t["id"])
        last = await asyncio.to_thread(st.sessions, c, t["id"], 1)
        return _summary(t, counts, last[0] if last else None, bool(snap.get("exists", True)))
    got = await asyncio.gather(*(one(t) for t in rows))
    return {"targets": [g for g in got if g is not None]}


@router.get("/targets/{tid}")
async def get_target(tid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    t, snap = await _target(request, tid, "read")
    return await target_view(request, t, snap)


@router.put("/targets/{tid}/agent")
async def set_agent(tid: str, request: Request, body: dict[str, Any] = Body(...),
                    ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        return await _set_agent(request, tid, body)
    return await _receipted(request, f"{tid}:agent", body, go)


async def _set_agent(request: Request, tid: str, body: dict[str, Any]) -> dict[str, Any]:
    """The target's own agent settings, replacing the earlier ones: an explicit agent CLI ({provider, model, variant},
    an empty model or level being the provider's default; provider "" is the configured default agent CLI) and/or
    instructions; `{}` goes back to the preferences."""
    t, snap = await _target(request, tid, "edit")
    cfg = agent.config_of({k: v for k, v in body.items() if k != "requestId"}, "agent")
    if ("model" in cfg or "variant" in cfg) and "provider" not in cfg:
        raise ev.bad("a model or reasoning level needs the provider it is for", "model_needs_provider", "provider")
    pick: dict[str, str] = {}
    if "provider" in cfg:
        a = agent.availability(_c(request))
        if cfg["provider"] and cfg["provider"] not in a["providers"]:
            raise agent.unavailable_provider(cfg["provider"], a["providers"], "provider")
        pick = {"provider": cfg["provider"], "model": cfg.get("model", ""), "variant": cfg.get("variant", "")}
    if "instructions" in cfg:
        pick["instructions"] = cfg["instructions"]
    t = await asyncio.to_thread(st.update_target, _c(request), tid, agent=pick)
    st.publish(_c(request), tid, "target")
    return await target_view(request, t, snap)


# ====================================================================== discussion
@router.get("/targets/{tid}/messages")
async def get_messages(tid: str, request: Request, after: int = 0, before: int | None = None, limit: int = 500,
                       ctx: AppContext = Depends(require_auth)):
    await _target(request, tid, "read")
    c = _c(request)
    msgs, more = await asyncio.to_thread(st.messages, c, tid, max(0, after), max(1, min(limit, 500)), before)
    return {"messages": msgs, "more": more, "pending": await asyncio.to_thread(st.pending_reply, c, tid)}


@router.post("/targets/{tid}/messages", status_code=202)
async def post_message(tid: str, request: Request, body: dict[str, Any] = Body(...),
                       ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        t, snap = await _target(request, tid, "edit")
        _require_exists(snap)
        c = _c(request)
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > agent.TEXT_LIMIT:
            raise ev.bad(f"text: 1 to {agent.TEXT_LIMIT} characters", location="text")
        mode = body.get("mode", "discuss")
        if mode not in ("discuss", "find-gaps"):
            raise ev.bad("mode: discuss or find-gaps", location="mode")
        act = agent.action_of(body)
        a = agent.availability(c)
        if not a["available"]:
            raise conflict("agent_unavailable", a["reason"] or "no agent CLI can answer on this host")
        pick = agent.choice(c, t.get("agent") or {}, act, _project(request))
        user, rep = await asyncio.to_thread(st.ask_agent, c, tid, mode, text.strip(), {"agent": pick, "ask": text.strip()})
        await asyncio.to_thread(st.touch, c, tid)
        st.publish(c, tid, "message")
        runner.spawn(_app(request), runner.reply(_app(request), t, rep["id"], mode, text.strip(), snap, pick))
        return {"user": user, "reply": rep}
    return await _receipted(request, f"{tid}:message", body, go, 202)


@router.post("/messages/{mid}/retry", status_code=202)
async def retry_message(mid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                        ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        c = _c(request)
        m = await asyncio.to_thread(st.get_message, c, mid)
        t, snap = await _target(request, m["targetId"], "edit")
        if m["role"] != "agent" or m["status"] != "failed" or m["mode"] == "session":
            raise conflict("not_retryable", "only a failed agent reply of the discussion can be retried")
        act = agent.action_of(body)
        a = agent.availability(c)
        if not a["available"]:
            raise conflict("agent_unavailable", a["reason"] or "no agent CLI can answer on this host")
        # the agent the message was sent with, unless the retry chooses another (over the settings now)
        pick = (agent.choice(c, t.get("agent") or {}, act, _project(request)) if act
                else agent.frozen(m.get("agent")) or agent.choice(c, t.get("agent") or {}, None, _project(request)))
        out, ask = await asyncio.to_thread(st.claim_retry, c, mid)
        out = await asyncio.to_thread(st.update_message, c, mid, data={"agent": pick})
        runner.spawn(_app(request), runner.reply(_app(request), t, mid, m["mode"], ask, snap, pick))
        st.publish(c, t["id"], "message")
        return out
    return await _receipted(request, f"{mid}:retry", body, go, 202)


# ====================================================================== cases
@router.get("/targets/{tid}/cases")
async def get_cases(tid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    _, snap = await _target(request, tid, "read")
    return {"cases": await asyncio.to_thread(st.cases, _c(request), tid, runner.current_digest(snap),
                                             runner.current_version(snap))}


@router.post("/targets/{tid}/cases", status_code=201)
async def add_case(tid: str, request: Request, body: dict[str, Any] = Body(...),
                   ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        t, snap = await _target(request, tid, "edit")
        c = _c(request)
        kind = t["ref"]["kind"]
        if body.get("fromMessage") is not None:
            m = await asyncio.to_thread(st.get_message, c, str(body["fromMessage"]))
            idx = body.get("index", 0)
            sug = m.get("suggestedCases") or []
            if m["targetId"] != tid or not isinstance(idx, int) or not 0 <= idx < len(sug):
                raise ev.bad("fromMessage/index: a suggested case of this target's discussion", location="index")
            draft = ev.case_draft(kind, {**sug[idx], "holdout": _flag(body, "holdout")})
            source = {"kind": "agent", "messageId": m["id"]}
        elif body.get("fromRun") is not None:
            _require_exists(snap)
            rid = body["fromRun"]
            if not isinstance(rid, str) or not 0 < len(rid) <= 128:
                raise ev.bad("fromRun: a run or mission id", location="fromRun")
            got = await asyncio.to_thread(runner.targets().import_run, _app(request), t["ref"], _token(request), rid)
            got = dict(got or {})
            source = dict(got.pop("source", None) or {"kind": "run", "runId": rid})
            source.setdefault("kind", "run")
            source.setdefault("runId", rid)
            if not got.get("criteria"):
                observed = (source.get("observed") or {}).get("status") if isinstance(source.get("observed"), dict) \
                    else None
                if observed not in ev.STATUSES:
                    raise ev.bad("the run has no criteria to import and no observed status: add criteria yourself",
                                 location="criteria")
                got["criteria"] = [{"kind": "status", "expected": observed}]
            if body.get("title"):
                got["title"] = body["title"]
            got["holdout"] = _flag(body, "holdout", bool(got.get("holdout", False)))
            draft = ev.case_draft(kind, got)
        else:
            draft = ev.case_draft(kind, {k: v for k, v in body.items() if k != "requestId"})
            source = {"kind": "user"}
        out = await asyncio.to_thread(st.add_case, c, tid, draft, source)
        await asyncio.to_thread(st.touch, c, tid)
        st.publish(c, tid, "case")
        return out
    return await _receipted(request, f"{tid}:case", body, go, 201)


async def _case_target(request: Request, cid: str, access: str):
    case = await asyncio.to_thread(st.get_case, _c(request), cid)
    t, snap = await _target(request, case["targetId"], access)
    return case, t, snap


@router.put("/cases/{cid}")
async def put_case(cid: str, request: Request, body: dict[str, Any] = Body(...),
                   ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        case, t, _ = await _case_target(request, cid, "edit")
        gen = body.get("generation")
        if not isinstance(gen, int) or isinstance(gen, bool):
            raise ev.bad("generation: the generation of the case you edited", location="generation")
        draft = ev.case_draft(t["ref"]["kind"], {k: v for k, v in body.items() if k not in ("generation", "requestId")},
                              case)
        out = await asyncio.to_thread(st.update_case, _c(request), cid, gen, draft)
        st.publish(_c(request), t["id"], "case")
        return out
    return await _receipted(request, f"{cid}:edit", body, go)


@router.delete("/cases/{cid}")
async def delete_case(cid: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    _, t, _ = await _case_target(request, cid, "edit")
    await asyncio.to_thread(st.delete_case, _c(request), cid)
    st.publish(_c(request), t["id"], "case")
    return {"ok": True}


@router.get("/cases/{cid}/results")
async def get_case_results(cid: str, request: Request, limit: int = 20, ctx: AppContext = Depends(require_auth)):
    await _case_target(request, cid, "read")
    return {"results": await asyncio.to_thread(st.case_results, _c(request), cid, max(1, min(limit, 200)))}


# ====================================================================== sessions
def _selected(cases: list[dict[str, Any]], body: dict[str, Any], evaluate: bool) -> tuple[list[str], list[str]]:
    live = [c for c in cases if c["enabled"]]
    by = {c["id"]: c for c in live}
    asked = body.get("caseIds")
    if asked is not None:
        if not isinstance(asked, list) or not all(isinstance(i, str) for i in asked):
            raise ev.bad("caseIds: a list of case ids", location="caseIds")
        unknown = [i for i in asked if i not in by]
        if unknown:
            raise ev.bad(f"caseIds: no enabled case {unknown[0]}", location="caseIds")
        if not evaluate and any(by[i]["holdout"] for i in asked):
            raise ev.bad("caseIds: holdouts are never trained on; they are added to the final check by themselves",
                         location="caseIds")
    holdouts = [c["id"] for c in live if c["holdout"]]
    if evaluate:
        picked = list(dict.fromkeys(asked)) if asked is not None else [c["id"] for c in live if not c["holdout"]]
        train = [i for i in picked if not by[i]["holdout"]]
        hold = [i for i in picked if by[i]["holdout"]]
        if _flag(body, "includeHoldouts"):
            hold = list(dict.fromkeys(hold + holdouts))
    else:
        train = list(dict.fromkeys(asked)) if asked is not None else [c["id"] for c in live if not c["holdout"]]
        hold = holdouts
    if len(train) > runner.MAX_TRAINING:
        raise ev.bad(f"at most {runner.MAX_TRAINING} training cases per session", "too_many_cases", "caseIds")
    if len(hold) > runner.MAX_HOLDOUTS:
        raise ev.bad(f"at most {runner.MAX_HOLDOUTS} holdouts per session", "too_many_cases", "caseIds")
    return train, hold


async def create_session(app, t: dict[str, Any], token, body: dict[str, Any], *, trigger: str = "user",
                         snap: dict[str, Any] | None = None, evaluate: bool = False,
                         candidate: dict[str, Any] | None = None, project: str | None = None) -> dict[str, Any]:
    """Create and start a session. Its agent (`body.agent` over the target's settings now, see
    `improve_agent.choice`) is frozen on it for every turn and judged run until it ends, continuations included."""
    ctx = app.state.ctx
    act = agent.action_of(body)
    snap = snap or await runner.snapshot(app, t["ref"], token, "run", fresh=True)
    _require_exists(snap)
    mode = "evaluate" if evaluate or candidate else body.get("mode")
    if mode not in MODES + ("evaluate",):
        raise ev.bad("mode: discuss, assisted or autopilot", location="mode")
    n = body.get("maxIterations", 3)
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= runner.MAX_ITERATIONS:
        raise ev.bad(f"maxIterations: 1 to {runner.MAX_ITERATIONS}", location="maxIterations")
    goal = body.get("goal") or ""
    if not isinstance(goal, str) or len(goal) > 4000:
        raise ev.bad("goal: at most 4000 characters", location="goal")
    cases = await asyncio.to_thread(st.cases, ctx, t["id"])
    train, hold = _selected(cases, {**body, "includeHoldouts": True} if candidate else body, mode == "evaluate")
    if mode == "evaluate" and not train + hold:
        raise conflict("no_cases", "there is no enabled case to evaluate")
    if mode != "evaluate" and not train:
        raise conflict("no_cases", "an improvement session needs at least one enabled training (non-holdout) case")
    by = {c["id"]: c for c in cases}
    picked = [by[i] for i in train + hold]
    budget_mode = "candidate" if candidate else mode
    pick = agent.choice(ctx, t.get("agent") or {}, act, project)
    cached: Any = ()
    if candidate is not None:  # the candidate check reuses the valid baseline results of this version (same judge)
        cached = set(runner.reusable(await asyncio.to_thread(
            st.baseline_results, ctx, t["id"], runner.current_digest(snap) or "",
            {i: by[i]["generation"] for i in train + hold}, runner.current_version(snap)), by, pick))
    runs, turns = runner.needs([by[i] for i in train], [by[i] for i in hold], budget_mode, cached)
    if runs > runner.MAX_CASE_RUNS:
        raise ev.bad(f"this session needs at least {runs} case runs, more than the limit of {runner.MAX_CASE_RUNS}: "
                     "select fewer cases", "too_many_cases", "caseIds")
    if turns > runner.MAX_AGENT_TURNS:
        raise ev.bad(f"this session needs at least {turns} agent turns (judged criteria take one per run), more than "
                     f"the limit of {runner.MAX_AGENT_TURNS}: select fewer cases with judged criteria",
                     "too_many_cases", "caseIds")
    ex = snap.get("execution") or {}
    data: dict[str, Any] = {"base": snap.get("current"), "caseIds": train, "holdoutIds": hold, "goal": goal.strip(),
                            "progress": {"done": 0, "total": len(train) + len(hold)}, "stage": "baseline",
                            "trigger": trigger, "cases": runner.case_marks(picked),
                            "reserve": runner.reserve_for(picked, mode), "agent": pick}
    if not ex.get("available"):
        if mode != "discuss":
            raise conflict("execution_unavailable", ex.get("reason") or "cases cannot be executed for this target")
        data["skipBaseline"] = True
        data["progress"] = {"done": 0, "total": 0}
    if mode != "evaluate":
        a = agent.availability(ctx)
        if not a["available"]:
            raise conflict("agent_unavailable", a["reason"] or "no agent CLI can answer on this host")
    if candidate is not None:
        data |= {"stage": "candidate", "candidateId": candidate["id"]}
    s = await asyncio.to_thread(st.create_session, ctx, t["id"], mode, trigger, n, data)
    await asyncio.to_thread(st.touch, ctx, t["id"])
    st.publish(ctx, t["id"], "session")
    await runner.start_session(app, t, token, s["id"])
    return await asyncio.to_thread(st.session_view, ctx, s["id"])


@router.post("/targets/{tid}/evaluate", status_code=202)
async def evaluate(tid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        t, snap = await _target(request, tid, "run")
        return await create_session(_app(request), t, _token(request), body, snap=snap, evaluate=True,
                                    project=_project(request))
    return await _receipted(request, f"{tid}:evaluate", body, go, 202)


@router.post("/targets/{tid}/sessions", status_code=202)
async def new_session(tid: str, request: Request, body: dict[str, Any] = Body(...),
                      ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        t, snap = await _target(request, tid, "run")
        if body.get("mode") not in MODES:
            raise ev.bad("mode: discuss, assisted or autopilot", location="mode")
        return await create_session(_app(request), t, _token(request), body, snap=snap, project=_project(request))
    return await _receipted(request, f"{tid}:session", body, go, 202)


@router.get("/targets/{tid}/sessions")
async def list_sessions(tid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    await _target(request, tid, "read")
    return {"sessions": [st.session_summary(s) for s in await asyncio.to_thread(st.sessions, _c(request), tid)]}


async def _session_target(request: Request, sid: str, access: str):
    s = await asyncio.to_thread(st.get_session, _c(request), sid)
    t, snap = await _target(request, s["targetId"], access)
    return s, t, snap


@router.get("/sessions/{sid}")
async def get_session(sid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    await _session_target(request, sid, "read")
    return await asyncio.to_thread(st.session_view, _c(request), sid)


@router.post("/sessions/{sid}/continue")
async def continue_session(sid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                           ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        s, t, _ = await _session_target(request, sid, "run")
        if body.get("agent") is not None:
            raise ev.bad("a session keeps the agent it was started with: start a new session to use another",
                         "agent_frozen", "agent")
        if s["status"] != "awaiting_user":
            raise conflict("not_awaiting", "the session is not waiting for you")
        g = body.get("guidance") or ""
        if not isinstance(g, str) or len(g) > 4000:
            raise ev.bad("guidance: at most 4000 characters", location="guidance")
        a = agent.availability(_c(request))
        if not a["available"]:
            raise conflict("agent_unavailable", a["reason"] or "no agent CLI can answer on this host")
        claimed = await asyncio.to_thread(st.update_session, _c(request), sid, status="queued",
                                          data={"guidance": g.strip()}, expect=("awaiting_user",))
        if claimed is None:
            raise conflict("not_awaiting", "the session is not waiting for you")
        await runner.start_session(_app(request), t, _token(request), sid)
        return await asyncio.to_thread(st.session_view, _c(request), sid)
    return await _receipted(request, f"{sid}:continue", body, go)


@router.post("/sessions/{sid}/stop")
async def stop_session(sid: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    s, t, _ = await _session_target(request, sid, "run")
    c = _c(request)
    if s["status"] in st.ACTIVE:
        if not runner.request_stop(_app(request), sid):
            await asyncio.to_thread(runner._finish, c, sid, "stopped", {"verdict": "error", "summary": "Stopped by you."},
                                    None, st.ACTIVE)
        else:
            for _ in range(100):
                await asyncio.sleep(0.05)
                if (await asyncio.to_thread(st.get_session, c, sid))["status"] not in st.ACTIVE:
                    break
        st.publish(c, t["id"], "session")
    return await asyncio.to_thread(st.session_view, c, sid)


# ====================================================================== candidates
FINAL_STATES = ("applied", "discarded", "stale", "invalid", "applying")


def verification(c: dict[str, Any], cases: list[dict[str, Any]], current: dict[str, Any] | None) -> dict[str, Any]:
    """Whether a candidate may be applied as verified: a complete final check (training and holdouts) on the
    target's current version and current cases, without regressions or cases that could not be compared."""
    reasons = []
    chk = c.get("checked") or {}
    if c["state"] not in ("recommended", "evaluated") or not chk:
        reasons.append("it has not had a complete final check (training cases and holdouts)")
    else:
        if not chk.get("complete"):
            reasons.append("its final check did not run every case")
        if not runner.same_base({"digest": chk.get("base"), "version": chk.get("version")}, current):
            reasons.append("its final check was on another version of the target")
        changed = runner.cases_changed(chk.get("cases") or {}, cases)
        added = [x["id"] for x in cases if x["enabled"] and x["id"] not in (chk.get("cases") or {})]
        if changed or added:
            reasons.append(f"the cases changed since its final check ({len(changed)} edited, removed, disabled or "
                           f"moved; {len(added)} added)")
    if c.get("regressions"):
        reasons.append(f"it breaks {len(c['regressions'])} case(s) that passed before")
    if c.get("unsure"):
        reasons.append(f"{len(c['unsure'])} case(s) gave an error or an unknown verdict and could not be compared")
    return {"verified": not reasons, "reasons": reasons}


async def _with_verification(request: Request, tid: str, cands: list[dict[str, Any]], snap) -> list[dict[str, Any]]:
    cases = await asyncio.to_thread(st.cases, _c(request), tid)
    cur = snap.get("current") if snap.get("exists", True) else None
    return [c | {"verification": verification(c, cases, cur)} for c in cands]


async def _fresh_state(request: Request, cands: list[dict[str, Any]], snap: dict[str, Any],
                       ref: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Candidates of another base than the target's current version are stale (marked so once seen). Marking is
    permanent, so it is decided on a fresh snapshot only: a cached one may predate the version a candidate was made
    on (which then looks like another base)."""
    if any(c["state"] not in FINAL_STATES and not runner.is_current(snap, c["base"]) for c in cands):
        snap = await runner.snapshot(_app(request), ref, _token(request), "read", fresh=True)
    out = []
    for c in cands:
        if c["state"] not in FINAL_STATES and not runner.is_current(snap, c["base"]):
            c = (await asyncio.to_thread(st.update_candidate, _c(request), c["id"], "stale")) | (
                {"definition": c["definition"]} if "definition" in c else {})
        out.append(c)
    return out, snap


@router.get("/targets/{tid}/candidates")
async def list_candidates(tid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    t, snap = await _target(request, tid, "read")
    cands, snap = await _fresh_state(request, await asyncio.to_thread(st.candidates, _c(request), tid), snap,
                                     t["ref"])
    cands = await _with_verification(request, tid, cands, snap)
    keys = ("id", "sessionId", "iteration", "state", "base", "digest", "summary", "score", "final", "regressions",
            "fixed", "unsure", "verification", "applied", "created")
    return {"candidates": [{k: c[k] for k in keys} for c in cands]}


async def _candidate_target(request: Request, cid: str, access: str):
    c = await asyncio.to_thread(st.get_candidate, _c(request), cid)
    t, snap = await _target(request, c["targetId"], access)
    cs, snap = await _fresh_state(request, [c], snap, t["ref"])
    c = cs[0]
    return (await _with_verification(request, t["id"], [c], snap))[0], t, snap


@router.get("/candidates/{cid}")
async def get_candidate(cid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    c, _, _ = await _candidate_target(request, cid, "read")
    return c


@router.post("/candidates/{cid}/evaluate", status_code=202)
async def evaluate_candidate(cid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                             ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        c, t, snap = await _candidate_target(request, cid, "run")
        if c["state"] in FINAL_STATES:
            raise conflict("stale_target" if c["state"] == "stale" else "not_applicable",
                           f"the candidate is {c['state']}", current=snap.get("current"))
        return await create_session(_app(request), t, _token(request), body, snap=snap, candidate=c,
                                    project=_project(request))
    return await _receipted(request, f"{cid}:evaluate", body, go, 202)


@router.post("/candidates/{cid}/apply")
async def apply_candidate(cid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                          ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        c, t, snap = await _candidate_target(request, cid, "apply")
        _require_exists(snap)
        cur = snap.get("current") or {}
        exp = body.get("expectedDigest")
        if c["state"] == "stale" or not runner.is_current(snap, c["base"]) or (
                exp is not None and exp != c["base"].get("digest")):
            raise conflict("stale_target", "the target changed since this candidate was made: evaluate the cases on "
                           "the current version and improve it again", current=cur)
        if c["state"] in FINAL_STATES:
            raise conflict("not_applicable", f"the candidate is {c['state']}")
        accept, overwrite = _flag(body, "acceptRisk"), _flag(body, "overwriteDraft")
        ver = c["verification"]
        if not ver["verified"] and not accept:
            raise conflict("not_verified", "the candidate is not verified: " + "; ".join(ver["reasons"]),
                           regressions=c["regressions"], reasons=ver["reasons"])
        confirmed = body.get("draftToken")
        if confirmed is not None and (not isinstance(confirmed, str) or not 0 < len(confirmed) <= 500):
            raise ev.bad("draftToken: the draftToken of the draft you agreed to replace", location="draftToken")
        # what the adapter may replace: nothing (a draft saved after this check is then refused by the adapter, in
        # its write transaction), the exact draft the user confirmed (its token), or, when the adapter gives no
        # token for the pending draft, that draft on the user's literal overwriteDraft: true
        replace: bool | str = False
        if cur.get("draftPending"):
            actual = cur.get("draftToken")
            if not overwrite:
                raise conflict("draft_pending", "the target has unsaved draft changes that applying would replace",
                               current=cur)
            if isinstance(actual, str) and actual:
                if confirmed != actual:
                    raise conflict("draft_pending", "the draft changed after you allowed replacing it: review it, "
                                   "then allow replacing it again" if confirmed else
                                   "confirm the draft you replace: send its draftToken", current=cur)
                replace = actual
            else:
                replace = True
        note = body.get("note") or f"Validate & Improve: {c['summary'] or c['id']}"
        if not isinstance(note, str) or len(note) > 500:
            raise ev.bad("note: at most 500 characters", location="note")
        app, token, cc = _app(request), _token(request), _c(request)

        async def write() -> tuple[dict[str, Any], Any]:
            # reserved first: while it is applied, no discard, stale marking, session or second apply can change it.
            # Inside the protected write: a cancellation while the reservation commits still settles it below
            if not await asyncio.to_thread(st.reserve_candidate, cc, cid, c["state"]):
                raise conflict("not_applicable", "the candidate changed meanwhile (discarded, stale or being applied)")
            try:
                diags = await asyncio.to_thread(runner.targets().validate, app, t["ref"], token, c["definition"])
                errs = [d for d in diags or [] if isinstance(d, dict) and d.get("severity") == "error"]
                if errs:
                    raise conflict("invalid_candidate", "the candidate is not valid on the current version",
                                   diagnostics=errs)
                applied = await asyncio.to_thread(runner.targets().apply, app, t["ref"], token, c["definition"],
                                                  c["base"], replace, note)
            except BaseException:
                await asyncio.to_thread(st.settle_candidate, cc, cid, None)
                raise
            info = {"at": st.now(), "version": (applied or {}).get("version"), "label": (applied or {}).get("label"),
                    "digest": (applied or {}).get("digest"), "verified": ver["verified"],
                    "acceptedRisk": not ver["verified"]}
            out = await asyncio.to_thread(st.settle_candidate, cc, cid, info)
            await asyncio.to_thread(st.stale_others, cc, t["id"], c["base"].get("digest") or "", cid)
            await asyncio.to_thread(st.add_history, cc, t["id"], "applied", candidateId=cid, sessionId=c["sessionId"],
                                    version=info["version"],
                                    summary=f"Applied: {c['summary'] or cid} → {info['label']}")
            runner.forget(t["ref"])
            st.publish(cc, t["id"], "candidate")
            return out, applied
        # the write and its record finish even if the request is cancelled: the reservation is only released with
        # the outcome (applied, or back to its state when the apply failed), never while the adapter still writes
        out, applied = await runner.uncancellable(write())
        snap2 = await runner.snapshot(app, t["ref"], token, "read", fresh=True)
        st.publish(cc, t["id"], "candidate")
        return {"candidate": out | {"definition": c["definition"]}, "applied": applied,
                "target": await target_view(request, t, snap2)}
    return await _receipted(request, f"{cid}:apply", body, go)


@router.post("/candidates/{cid}/discard")
async def discard_candidate(cid: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    c, t, _ = await _candidate_target(request, cid, "edit")
    if c["state"] in ("applied", "applying"):
        raise conflict("not_applicable", "an applied candidate stays in the history" if c["state"] == "applied"
                       else "the candidate is being applied")
    out = await asyncio.to_thread(st.update_candidate, _c(request), cid, "discarded")
    if out["state"] != "discarded":
        raise conflict("not_applicable", f"the candidate is {out['state']}")
    st.publish(_c(request), t["id"], "candidate")
    return out


# ====================================================================== history
@router.get("/targets/{tid}/history")
async def get_history(tid: str, request: Request, limit: int = 50, ctx: AppContext = Depends(require_auth)):
    await _target(request, tid, "read")
    return {"entries": await asyncio.to_thread(st.history, _c(request), tid, max(1, min(limit, 500)))}


# ====================================================================== schedule
def _is_owner(request: Request, ref: dict[str, str]) -> bool:
    token = _token(request)
    if ref["kind"] == "workflow" or not token:
        return True
    from .studio import routes as studio_routes, service

    h = studio_routes._host(_c(request), ref["store"])
    return h.session.read(service.principal_for_token, token) == service.OWNER


@router.put("/targets/{tid}/schedule")
async def put_schedule(tid: str, request: Request, body: dict[str, Any] = Body(...),
                       ctx: AppContext = Depends(require_auth_mutating)):
    body = _body(body)

    async def go():
        return await _put_schedule(request, tid, body)
    return await _receipted(request, f"{tid}:schedule", body, go)


async def _put_schedule(request: Request, tid: str, body: dict[str, Any]) -> dict[str, Any]:
    t, snap = await _target(request, tid, "run")
    if not await asyncio.to_thread(_is_owner, request, t["ref"]):
        raise ApiError(403, "access_denied", "only the local owner schedules Validate & Improve")
    en, hours = body.get("enabled", True), body.get("everyHours", 24)
    mode, n = body.get("mode", "evaluate"), body.get("maxIterations", 3)
    if not isinstance(en, bool):
        raise ev.bad("enabled: true or false", location="enabled")
    if not isinstance(hours, (int, float)) or isinstance(hours, bool) or not 1 <= hours <= 720:
        raise ev.bad("everyHours: 1 to 720", location="everyHours")
    if mode not in SCHEDULE_MODES:
        raise ev.bad("mode: evaluate, discuss or autopilot", location="mode")
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= runner.MAX_ITERATIONS:
        raise ev.bad(f"maxIterations: 1 to {runner.MAX_ITERATIONS}", location="maxIterations")
    old = t.get("schedule") or {}
    sch = {"enabled": en, "everyHours": hours, "mode": mode, "maxIterations": n,
           "nextAt": st.now() + hours * 3600 if en else None, "lastAt": old.get("lastAt"),
           "lastSessionId": old.get("lastSessionId"), "lastSkip": old.get("lastSkip"),
           "project": _project(request)}  # (scheduled sessions use the agent settings of this project when they start)
    t = await asyncio.to_thread(st.update_target, _c(request), tid, schedule=sch)
    await asyncio.to_thread(st.add_history, _c(request), tid, "schedule",
                            summary=f"Schedule {'on' if en else 'off'}: {mode} every {hours} h")
    st.publish(_c(request), tid, "target")
    return await target_view(request, t, snap)


@router.delete("/targets/{tid}/schedule")
async def delete_schedule(tid: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    t, snap = await _target(request, tid, "run")
    if not await asyncio.to_thread(_is_owner, request, t["ref"]):
        raise ApiError(403, "access_denied", "only the local owner schedules Validate & Improve")
    t = await asyncio.to_thread(st.update_target, _c(request), tid, schedule=None)
    await asyncio.to_thread(st.add_history, _c(request), tid, "schedule", summary="Schedule removed")
    st.publish(_c(request), tid, "target")
    return await target_view(request, t, snap)
