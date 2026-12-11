"""The workflow API under /api/workflows: the registry, versioned definitions (save, import, export, layout), runs
(fixture or live), their trace, events and the clock tick. One Engine per app (`ctx.extra["workflows"]`)."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import iso, new_id
from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import ApiError, bad_request, not_found
from ..models import (WfArtifact, WfDefinition, WfEvent, WfInvocation, WfLayout, WfOperation, WfRun, WfTrace,
                      WfTransition, WfWait)
from . import fixtures as fx
from .adapters import Adapters
from .definition import validate
from .engine import DefinitionError, Engine
from .live import live_adapters, live_status

log = logging.getLogger(__name__)
router = APIRouter()
TICK_SECONDS = 30
TEMPLATE_TITLES = {"wiki-evidence-review": "Wiki evidence review", "kernel-performance-optimization": "Kernel performance optimization"}
RESERVED = {"runs", "registry", "validate", "import", "templates", "events", "tick", "recover"}


# --------------------------------------------------------------------------- the engine of the app
def adapters_for_row(ctx: AppContext, row: WfRun) -> Adapters:
    """A run's adapters, rebuilt from what it saved (after a restart): its fixture world, or the live configuration."""
    if row.mode == "fixture":
        world = fx.make_world(row.fixture or "", json.loads(row.world_json) if row.world_json else None)
        return fx.adapters_for(row.fixture or "", world)
    return live_adapters(ctx, json.loads(row.adapter_json or "{}"))


def engine(ctx: AppContext) -> Engine:
    eng = ctx.extra.get("workflows")
    if eng is None:
        eng = ctx.extra["workflows"] = Engine(ctx.db, adapters_factory=lambda row: adapters_for_row(ctx, row))
    return eng


def _spawn(ctx: AppContext, coro) -> None:
    tasks: set = ctx.extra.setdefault("workflow_tasks", set())
    t = asyncio.ensure_future(coro)
    tasks.add(t)

    def done(t: asyncio.Task) -> None:
        tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.warning("workflow driver failed: %r", t.exception())
    t.add_done_callback(done)


async def _drive(ctx: AppContext, rid: str) -> str:
    eng = engine(ctx)
    with ctx.db.read() as s:
        row = s.get(WfRun, rid)
        auto = bool(row and row.mode == "fixture" and row.autopilot)
    return await (fx.autopilot_drive(eng, rid) if auto else eng.drive(rid))


async def start(ctx: AppContext) -> None:
    """At app start: resume runs from their checkpoints, then time out waits periodically."""
    eng = engine(ctx)
    try:
        out = await eng.recover()
        if out["resumed"] or out["matched"]:
            log.info("workflow runs recovered: %s", out)
    except Exception as exc:  # pragma: no cover
        log.warning("workflow recovery failed: %s", exc)

    gh = dict((getattr(ctx.settings, "workflows", {}) or {}).get("github") or {})
    poll_every = max(TICK_SECONDS, float(gh.get("poll_seconds", 120)))

    async def ticker() -> None:
        last_poll = 0.0
        while True:
            await asyncio.sleep(TICK_SECONDS)
            try:
                await eng.tick()
                now = asyncio.get_running_loop().time()
                if gh.get("poll", True) and now - last_poll >= poll_every:
                    last_poll = now
                    await _poll_live(ctx)
            except Exception as exc:  # pragma: no cover
                log.warning("workflow tick failed: %s", exc)
    ctx.extra["workflow_ticker"] = asyncio.ensure_future(ticker())


async def stop(ctx: AppContext) -> None:
    t = ctx.extra.pop("workflow_ticker", None)
    tasks = list(ctx.extra.get("workflow_tasks") or [])
    for x in ([t] if t else []) + tasks:
        x.cancel()
    await asyncio.gather(*([t] if t else []), *tasks, return_exceptions=True)


# --------------------------------------------------------------------------- definitions
def _problems_error(problems: list[dict[str, Any]]) -> ApiError:
    return bad_request("the definition is not valid: " + "; ".join(f"{p['path']}: {p['message']}" for p in problems[:3]),
                       "INVALID_DEFINITION", problems=problems)


def _canon(d: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in d.items() if k != "revision"}, sort_keys=True)


def _latest(s, wf_id: str) -> WfDefinition | None:
    return s.scalar(select(WfDefinition).where(WfDefinition.wf_id == wf_id).order_by(WfDefinition.revision.desc()).limit(1))


def save_definition(ctx: AppContext, d: Any, layout: dict[str, Any] | None, source: str) -> dict[str, Any]:
    """Validate and store `d`: a new revision when its content differs from the latest one (the revision is assigned)."""
    if not isinstance(d, dict):
        raise _problems_error([{"path": "", "message": "a definition is a JSON object"}])
    if d.get("id") in RESERVED:
        raise _problems_error([{"path": "id", "message": f"{d['id']!r} is reserved"}])
    with ctx.db.write() as s:
        last = _latest(s, str(d.get("id") or ""))
        rev = (last.revision + 1) if last else int(d.get("revision") or 1) if isinstance(d.get("revision"), int) else 1
        d = dict(d, revision=rev)
        p = validate(d, engine(ctx).registry)
        if p.errors:
            raise _problems_error(p.errors)
        created = True
        if last is not None and _canon(json.loads(last.definition_json)) == _canon(d):
            d, created = json.loads(last.definition_json), False
        else:
            s.add(WfDefinition(id=new_id(), wf_id=d["id"], revision=d["revision"], title=d.get("title"),
                               definition_json=json.dumps(d), source=source))
        if layout is not None:
            _put_layout(s, d["id"], layout)
    return {"definition": d, "created": created, "warnings": p.warnings}


def _put_layout(s, wf_id: str, layout: dict[str, Any]) -> None:
    row = s.get(WfLayout, wf_id)
    if row is None:
        s.add(WfLayout(wf_id=wf_id, layout_json=json.dumps(layout)))
    else:
        row.layout_json = json.dumps(layout)


def load_definition(ctx: AppContext, wf_id: str, revision: int | None = None) -> dict[str, Any]:
    with ctx.db.read() as s:
        q = select(WfDefinition).where(WfDefinition.wf_id == wf_id)
        row = s.scalar(q.where(WfDefinition.revision == revision)) if revision else _latest(s, wf_id)
        if row is None:
            raise not_found(f"no workflow {wf_id!r}" + (f" revision {revision}" if revision else ""), "NO_WORKFLOW")
        return json.loads(row.definition_json)


def _layout(ctx: AppContext, wf_id: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        row = s.get(WfLayout, wf_id)
        return json.loads(row.layout_json) if row else {}


class SaveIn(BaseModel):
    definition: dict[str, Any]
    layout: dict[str, Any] | None = None


class ImportIn(BaseModel):
    bundle: dict[str, Any]  # a definition, or an export {"definition", "layout"}


class ValidateIn(BaseModel):
    definition: Any


class LayoutIn(BaseModel):
    layout: dict[str, Any]


@router.get("/workflows")
def list_workflows(ctx: AppContext = Depends(require_auth)):
    with ctx.db.read() as s:
        rows = s.execute(select(WfDefinition.wf_id, func.max(WfDefinition.revision)).group_by(WfDefinition.wf_id)).all()
        out = []
        for wf_id, rev in rows:
            d = s.scalar(select(WfDefinition).where(WfDefinition.wf_id == wf_id, WfDefinition.revision == rev))
            runs = s.scalar(select(func.count()).select_from(WfRun).where(WfRun.wf_id == wf_id)) or 0
            out.append({"id": wf_id, "revision": rev, "title": d.title if d else None, "runs": runs,
                        "updated": iso(d.created_at) if d else None})
    return {"workflows": sorted(out, key=lambda w: w["id"]),
            "templates": [{"id": t, "title": fx.template(t).get("title") or TEMPLATE_TITLES.get(t, t)}
                          for t in sorted(p.stem for p in fx.TEMPLATES_DIR.glob("*.json"))],
            "fixtures": [{"name": k, "workflow": v["workflow"], "title": v["title"], "inputs": fx.inputs_for(k)}
                         for k, v in fx.FIXTURES.items()],
            "live": live_status(ctx.settings)}


@router.get("/workflows/registry")
def get_registry(ctx: AppContext = Depends(require_auth)):
    return engine(ctx).registry.describe()


@router.post("/workflows/validate")
def validate_definition(body: ValidateIn, ctx: AppContext = Depends(require_auth)):
    p = validate(body.definition, engine(ctx).registry)
    return {"valid": not p.errors, "errors": p.errors, "warnings": p.warnings}


@router.post("/workflows/import", status_code=201)
def import_definition(body: ImportIn, ctx: AppContext = Depends(require_auth_mutating)):
    b = body.bundle
    d, layout = (b["definition"], b.get("layout")) if "definition" in b and "nodes" not in b else (b, None)
    return save_definition(ctx, d, layout if isinstance(layout, dict) else None, "import")


@router.post("/workflows/templates/{tid}", status_code=201)
def install_template(tid: str, ctx: AppContext = Depends(require_auth_mutating)):
    if not (fx.TEMPLATES_DIR / f"{tid}.json").is_file():
        raise not_found(f"no template {tid!r}", "NO_TEMPLATE")
    return save_definition(ctx, fx.template(tid), None, "template")


@router.get("/workflows/{wf_id}")
def get_workflow(wf_id: str, revision: int | None = None, ctx: AppContext = Depends(require_auth)):
    d = load_definition(ctx, wf_id, revision)
    with ctx.db.read() as s:
        revs = [{"revision": r.revision, "source": r.source, "created": iso(r.created_at)}
                for r in s.scalars(select(WfDefinition).where(WfDefinition.wf_id == wf_id).order_by(WfDefinition.revision))]
    p = validate(d, engine(ctx).registry)
    return {"definition": d, "layout": _layout(ctx, wf_id), "revisions": revs, "errors": p.errors, "warnings": p.warnings}


@router.put("/workflows/{wf_id}")
def put_workflow(wf_id: str, body: SaveIn, ctx: AppContext = Depends(require_auth_mutating)):
    if body.definition.get("id") != wf_id:
        raise bad_request("the definition's id is not the workflow's", "ID_MISMATCH")
    return save_definition(ctx, body.definition, body.layout, "editor")


@router.put("/workflows/{wf_id}/layout")
def put_layout(wf_id: str, body: LayoutIn, ctx: AppContext = Depends(require_auth_mutating)):
    load_definition(ctx, wf_id)
    with ctx.db.write() as s:
        _put_layout(s, wf_id, body.layout)
    return {"ok": True}


@router.get("/workflows/{wf_id}/export")
def export_workflow(wf_id: str, revision: int | None = None, ctx: AppContext = Depends(require_auth)):
    return {"definition": load_definition(ctx, wf_id, revision), "layout": _layout(ctx, wf_id)}


@router.delete("/workflows/{wf_id}")
def delete_workflow(wf_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    with ctx.db.write() as s:
        for r in s.scalars(select(WfDefinition).where(WfDefinition.wf_id == wf_id)):
            s.delete(r)
        lay = s.get(WfLayout, wf_id)
        if lay is not None:
            s.delete(lay)
    return {"ok": True}  # runs keep their pinned definition


# --------------------------------------------------------------------------- runs
class StartIn(BaseModel):
    mode: Literal["fixture", "live"] = "fixture"
    fixture: str | None = Field(None, max_length=64)
    revision: int | None = None
    inputs: dict[str, Any] | None = None  # live runs (fixtures use their own seeded inputs)
    autopilot: bool = True  # fixtures: the synthetic world merges PRs and delivers its events by itself


@router.post("/workflows/{wf_id}/runs", status_code=201)
async def start_run(wf_id: str, body: StartIn, wait: bool = False, ctx: AppContext = Depends(require_auth_mutating)):
    d = load_definition(ctx, wf_id, body.revision)
    eng = engine(ctx)
    try:
        if body.mode == "fixture":
            name = body.fixture or next((k for k, v in fx.FIXTURES.items() if v["workflow"] == wf_id), None)
            if name not in fx.FIXTURES:
                raise bad_request(f"no fixture {body.fixture!r} for {wf_id}", "NO_FIXTURE")
            if fx.FIXTURES[name]["workflow"] != wf_id:
                raise bad_request(f"the fixture {name} runs {fx.FIXTURES[name]['workflow']}", "WRONG_FIXTURE")
            rid = fx.start_fixture(eng, name, d, autopilot=body.autopilot)  # type: ignore[arg-type]
        else:
            ad = live_adapters(ctx, {"workflow": wf_id})
            rid = eng.start(d, body.inputs or {}, mode="live", adapters=ad, adapter_spec={"workflow": wf_id})
    except DefinitionError as exc:
        raise _problems_error(exc.problems)
    except ValueError as exc:
        raise bad_request(str(exc), "BAD_RUN")
    if wait:
        await _drive(ctx, rid)
    else:
        _spawn(ctx, _drive(ctx, rid))
    return run_summary(ctx, rid)


def _row(r: WfRun) -> dict[str, Any]:
    return {"id": r.id, "workflow": r.wf_id, "revision": r.revision, "mode": r.mode, "fixture": r.fixture,
            "synthetic": r.mode == "fixture", "label": f"fixture · {r.fixture} · synthetic data" if r.mode == "fixture" else "live",
            "status": r.status, "exitReason": r.exit_reason, "errorCode": r.error_code, "error": r.error,
            "loop": r.loop_node, "node": r.node, "iteration": r.iteration, "attempt": r.attempt, "autopilot": bool(r.autopilot),
            "created": iso(r.created_at), "updated": iso(r.updated_at), "finished": iso(r.finished_at)}


def run_summary(ctx: AppContext, rid: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        r = s.get(WfRun, rid)
        if r is None:
            raise not_found("no such run", "NO_RUN")
        return _row(r)


@router.get("/workflows/runs/list")
def list_runs(workflow: str | None = None, limit: int = Query(50, le=500), ctx: AppContext = Depends(require_auth)):
    with ctx.db.read() as s:
        q = select(WfRun).order_by(WfRun.created_at.desc()).limit(limit)
        if workflow:
            q = q.where(WfRun.wf_id == workflow)
        return {"runs": [_row(r) for r in s.scalars(q)]}


def _j(v: str | None) -> Any:
    return json.loads(v) if v else None


@router.get("/workflows/runs/{rid}")
def get_run(rid: str, ctx: AppContext = Depends(require_auth)):
    with ctx.db.read() as s:
        r = s.get(WfRun, rid)
        if r is None:
            raise not_found("no such run", "NO_RUN")
        out = _row(r) | {
            "definition": _j(r.definition_json), "resolved": _j(r.resolved_json), "inputs": _j(r.inputs_json),
            "state": _j(r.state_json), "output": _j(r.output_json),
            "transitions": [{"seq": t.seq, "at": iso(t.at), "kind": t.kind, "loop": t.loop_node, "iteration": t.iteration,
                             "node": t.node, "handler": t.handler, "attempt": t.attempt, "opId": t.op_id, "outcome": t.outcome,
                             "route": _j(t.route_json), "patch": sorted((_j(t.patch_json) or {}).keys()),
                             "decision": _j(t.decision_json), "note": t.note}
                            for t in s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq))],
            "artifacts": [{"id": a.id, "kind": a.kind, "ref": a.ref, "url": a.url, "version": a.version, "iteration": a.iteration,
                           "node": a.node, "opId": a.op_id, "data": _j(a.data_json)}
                          for a in s.scalars(select(WfArtifact).where(WfArtifact.run_id == rid).order_by(WfArtifact.created_at))],
            "waits": [{"id": w.id, "node": w.node, "iteration": w.iteration, "event": w.event_type, "correlation": _j(w.correlation_json),
                       "deadline": w.deadline, "status": w.status, "eventId": w.event_id, "opId": w.op_id}
                      for w in s.scalars(select(WfWait).where(WfWait.run_id == rid).order_by(WfWait.created_at))],
            "events": [{"id": e.id, "type": e.type, "status": e.status, "deliveries": e.deliveries, "note": e.note,
                        "payload": _j(e.payload_json), "received": iso(e.received_at)}
                       for e in s.scalars(select(WfEvent).where((WfEvent.run_id == rid) | (WfEvent.channel == f"fixture:{rid}"))
                                          .order_by(WfEvent.received_at))],
            "operations": [{"opId": o.op_id, "node": o.node, "iteration": o.iteration, "status": o.status, "attempts": o.attempts,
                            "external": _j(o.external_json)}
                           for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid).order_by(WfOperation.created_at))],
            "invocations": [{"id": i.id, "node": i.node, "iteration": i.iteration, "attempt": i.attempt, "role": i.role,
                             "skill": i.skill_ref, "skillSha256": i.skill_sha256, "tools": _j(i.tools_json),
                             "artifacts": _j(i.artifacts_json), "authz": _j(i.authz_json), "outcome": i.outcome}
                            for i in s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid).order_by(WfInvocation.created_at))],
        }
        if r.mode == "fixture" and r.world_json:
            w = json.loads(r.world_json)
            out["world"] = {"kind": w.get("kind"), "variant": w.get("variant"), "clock": w.get("clock"),
                            "prs": list((w.get("prs") or {}).values()), "sources": {k: len(v) for k, v in (w.get("sources") or {}).items()},
                            "published": len(w.get("published") or [])}
    return out


@router.get("/workflows/runs/{rid}/traces")
def get_traces(rid: str, ctx: AppContext = Depends(require_auth)):
    """The raw assembled inputs and replies of each agent invocation (private; test instrumentation and debugging)."""
    with ctx.db.read() as s:
        if s.get(WfRun, rid) is None:
            raise not_found("no such run", "NO_RUN")
        rows = s.execute(select(WfTrace, WfInvocation).join(WfInvocation, WfInvocation.id == WfTrace.invocation_id)
                         .where(WfTrace.run_id == rid).order_by(WfInvocation.created_at)).all()
        return {"traces": [{"invocation": i.id, "role": i.role, "node": i.node, "iteration": i.iteration,
                            "requests": _j(t.request_json), "replies": _j(t.replies_json)} for t, i in rows]}


class EventIn(BaseModel):
    type: str = Field(..., max_length=64)
    payload: dict[str, Any]


@router.post("/workflows/events")
async def post_event(body: EventIn, ctx: AppContext = Depends(require_auth_mutating)):
    """A live event (e.g. a GitHub merge forwarded by a webhook relay)."""
    try:
        return await engine(ctx).deliver_event(body.type, body.payload, "live")
    except ValueError as exc:
        raise bad_request(str(exc), "UNKNOWN_EVENT")


async def poll_merge(ctx: AppContext, rid: str) -> dict[str, Any]:
    """Ask GitHub whether the Optimization PR a run waits for is merged; a merge is delivered as a live event (or as
    the run's own fixture event)."""
    eng = engine(ctx)
    run = eng.load(rid)
    if run.status != "waiting":
        raise bad_request("the run is not waiting", "NOT_WAITING")
    hist = run.state.get("prHistory") or []
    if not hist:
        raise bad_request("the run waits for no PR", "NOT_WAITING")
    ad = eng.adapters(rid)
    pr = await ad.github.get_pr(run.inputs["repository"], hist[-1]["optimizationPr"]["id"])  # type: ignore[union-attr]
    if pr.get("state") != "merged":
        return {"merged": False, "pr": pr}
    res = await eng.deliver_event("pull_request.merged", {"repository": run.inputs["repository"], "targetBranch": pr["base"],
                                                         "optimizationPrId": pr["id"], "head": pr["head"],
                                                         "mergedCommit": pr["mergedCommit"]}, run.channel)
    return {"merged": True, "pr": pr, **res}


@router.post("/workflows/runs/{rid}/poll")
async def poll_run(rid: str, ctx: AppContext = Depends(require_auth_mutating)):
    """Check the merge now (live runs are also checked every `[workflows.github] poll_seconds`)."""
    return await poll_merge(ctx, rid)


async def _poll_live(ctx: AppContext) -> None:
    with ctx.db.read() as s:
        rids = list(s.scalars(select(WfRun.id).where(WfRun.mode == "live", WfRun.status == "waiting")))
    for rid in rids:
        try:
            await poll_merge(ctx, rid)
        except ApiError:
            pass
        except Exception as exc:  # pragma: no cover - GitHub unreachable: the next poll tries again
            log.info("workflow merge poll of %s: %s", rid, exc)


class FixtureActIn(BaseModel):
    action: Literal["merge", "push", "advance_clock", "continue"]
    seconds: float = 0
    sha: str = Field("", max_length=80)


@router.post("/workflows/runs/{rid}/fixture")
async def fixture_action(rid: str, body: FixtureActIn, ctx: AppContext = Depends(require_auth_mutating)):
    """The synthetic world's controls for a fixture run without autopilot: merge or push the waiting PR, move the clock."""
    eng = engine(ctx)
    run = eng.load(rid)
    if run.mode != "fixture":
        raise bad_request("only fixture runs have a synthetic world", "NOT_FIXTURE")
    world = eng.adapters(rid).world
    out: dict[str, Any] = {}
    if body.action in ("merge", "push"):
        if not isinstance(world, fx.PerfWorld) or (pr := world.waiting_pr(eng, rid)) is None:
            raise bad_request("the run waits for no PR", "NOT_WAITING")
        if body.action == "push":
            world.push(pr, body.sha or f"{world.data['prs'][str(pr)]['head']}-amended")
        else:
            out = await eng.deliver_event("pull_request.merged", world.merge(pr), run.channel)
    elif body.action == "advance_clock":
        world.clock.advance(max(0.0, body.seconds))
        out = {"moved": await eng.tick()}
    else:
        out = {"status": await _drive(ctx, rid)}
    return run_summary(ctx, rid) | {"result": out}


@router.post("/workflows/tick")
async def tick(ctx: AppContext = Depends(require_auth_mutating)):
    return {"moved": await engine(ctx).tick()}


@router.post("/workflows/recover")
async def recover(ctx: AppContext = Depends(require_auth_mutating)):
    return await engine(ctx).recover()
