"""The workflow API under /api/workflows: the registry, versioned definitions (save, import, export, layout), runs
(fixture or live), their trace, events and the clock tick. One Engine per app (`ctx.extra["workflows"]`)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import iso, new_id
from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import ApiError, bad_request, not_found
from ..models import (WfArtifact, WfDefinition, WfEvent, WfIntent, WfInvocation, WfLayout, WfOperation, WfRun,
                      WfTrace, WfTransition, WfWait)
from . import fixtures as fx
from . import fixtures4 as fx4
from . import schema as schemas
from .adapters import Adapters
from .definition import parse, prepare, validate
from .engine import DefinitionError, Engine
from .registry import CURRENT_RELEASE, LEGACY_RELEASE
from .live import live_adapters, live_status
from .native import profile as fxp
from .native import service as native

log = logging.getLogger(__name__)
router = APIRouter()
TICK_SECONDS = 30
TEMPLATE_TITLES = {"wiki-evidence-review": "Wiki evidence review", "kernel-performance-optimization": "Kernel performance optimization"}
RESERVED = {"runs", "registry", "validate", "import", "templates", "events", "tick", "recover", "schemas"}


# --------------------------------------------------------------------------- the engine of the app
def catalogue(name: str | None = None, release: str | None = None):
    """The fixture catalogue of a fixture name or a registry release: reference@4's (`fixtures4`), or the legacy
    reference@1 one (`fixtures`) that runs pinned to the schema-1 templates keep using."""
    if name is not None:
        return fxp if name in fxp.FIXTURES else fx4 if name in fx4.FIXTURES else fx
    if release in native_releases():
        return fxp
    return fx if release == LEGACY_RELEASE else fx4


def native_releases() -> set[str]:
    return set(fxp.METADATA)


def is_native(d: dict[str, Any]) -> bool:
    return d.get("schemaVersion") in (3, 4)


def _svc(exc: native.ServiceError) -> ApiError:
    return ApiError(exc.status, exc.code, str(exc), {"problems": exc.problems} if exc.problems else {})


def adapters_for_row(ctx: AppContext, row: WfRun) -> Adapters:
    """A run's adapters, rebuilt from what it saved (after a restart): its fixture world, or the live configuration."""
    if row.mode == "fixture":
        cat = catalogue(row.fixture or "")
        world = cat.make_world(row.fixture or "", json.loads(row.world_json) if row.world_json else None)
        return cat.adapters_for(row.fixture or "", world)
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
    """Validate and store `d`: a new revision when its content differs from the latest one (the revision is assigned).
    A schema-1 definition is resolved once against the compatibility manifest and stored (and exported) as schema 2."""
    if not isinstance(d, dict):
        raise _problems_error([{"path": "", "message": "a definition is a JSON object"}])
    if d.get("id") in RESERVED:
        raise _problems_error([{"path": "id", "message": f"{d['id']!r} is reserved"}])
    with ctx.db.write() as s:
        last = _latest(s, str(d.get("id") or ""))
        rev = (last.revision + 1) if last else int(d.get("revision") or 1) if isinstance(d.get("revision"), int) else 1
        d = dict(d, revision=rev)
        d, p = prepare(d, engine(ctx).releases)  # schema 1 is resolved once here; what is stored is schema 2
        if p.errors:
            raise _problems_error(p.errors)
        created = True
        if last is not None and _canon(json.loads(last.definition_json)) == _canon(d):
            d, created = json.loads(last.definition_json), False
        else:
            s.add(WfDefinition(id=new_id(), wf_id=d["id"], revision=d["revision"], title=d.get("title"),
                               definition_json=json.dumps(d), source=source))
        if layout is not None:
            _put_layout(s, d["id"], layout, d)
    return {"definition": d, "created": created, "warnings": p.warnings}


def node_paths(d: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for k, n in (d.get("nodes") or {}).items():
        out.add(k)
        if isinstance(n, dict) and isinstance(n.get("nodes"), dict):
            out |= {f"{k}.{c}" for c in n["nodes"]}
    return out


def _put_layout(s, wf_id: str, layout: dict[str, Any], d: dict[str, Any] | None = None) -> None:
    """Store the canvas layout (positions keyed by node path, tagged with the workflow id and the revision it was drawn
    for). It is not part of the definition: changing it never creates a revision."""
    if d is None:
        last = _latest(s, wf_id)
        d = json.loads(last.definition_json) if last else {}
    paths = node_paths(d)
    nodes = {k: {"x": float(v["x"]), "y": float(v["y"])} for k, v in (layout.get("nodes") or {}).items()
             if k in paths and isinstance(v, dict) and isinstance(v.get("x"), (int, float)) and isinstance(v.get("y"), (int, float))}
    lay: dict[str, Any] = {"workflow": wf_id, "revision": d.get("revision"), "nodes": nodes}
    if is_native(d):  # data nodes: folded, and the collection rows / fields pinned on the canvas (layout only)
        ids = set(d.get("data") or {})
        lay["data"] = {k: {"folded": bool(v.get("folded", True)),
                           "pinned": [str(x)[:64] for x in (v.get("pinned") or [])][:200] if isinstance(v.get("pinned"), list) else [],
                           **({"x": float(v["x"]), "y": float(v["y"])} if isinstance(v.get("x"), (int, float))
                              and isinstance(v.get("y"), (int, float)) else {})}
                       for k, v in (layout.get("data") or {}).items() if k in ids and isinstance(v, dict)}
    row = s.get(WfLayout, wf_id)
    if row is None:
        s.add(WfLayout(wf_id=wf_id, layout_json=json.dumps(lay)))
    else:
        row.layout_json = json.dumps(lay)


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
    bundle: dict[str, Any] | None = None  # a definition, an export {"definition", "layout"} or a project
    text: str | None = Field(None, max_length=2_000_000)  # the same as JSON text (a key given twice is then an error)


class ValidateIn(BaseModel):
    definition: Any = None
    text: str | None = Field(None, max_length=2_000_000)


def _from_text(text: str) -> Any:
    d, p = parse(text)
    if p.errors:
        raise _problems_error(p.errors)
    return d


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
            "templates": [{"id": t, "title": fx.template(t).get("title") or TEMPLATE_TITLES.get(t, t),
                           "registry": fx.template(t).get("registry")}
                          for t in sorted(p.stem for p in fx.TEMPLATES_DIR.glob("*.json"))]
                         + [{"id": fxp.WORKFLOW, "title": "Profile analysis (native, schema 4)", "registry": "profile-demo@1",
                             "native": True}],
            "fixtures": [_fixture_info(cat, k, v) for cat in (fx4, fxp, fx) for k, v in cat.FIXTURES.items()],
            "releases": sorted(engine(ctx).releases), "currentRelease": CURRENT_RELEASE,
            "live": live_status(ctx.settings)}


def legacy_actions(name: str) -> list[str]:
    perf = fx.FIXTURES.get(name, {}).get("workflow") == "kernel-performance-optimization"
    return ["merge", "push", "advance_clock", "continue"] if perf else ["advance_clock", "continue"]


def _fixture_info(cat, k: str, v: dict[str, Any]) -> dict[str, Any]:
    rel = LEGACY_RELEASE if cat is fx else "profile-demo@*" if cat is fxp else CURRENT_RELEASE
    acts = cat.actions(k) if cat is not fx else legacy_actions(k)
    inputs = cat.inputs_for(k)
    if cat is fxp:  # the restricted trace reference is not shown in the catalogue
        inputs = native.seen(engine_releases()["profile-demo@1"], inputs["profile"], "KernelProfile", "author")
        inputs = {**cat.inputs_for(k), "profile": inputs}
    return {"name": k, "workflow": v["workflow"], "title": v["title"], "inputs": inputs, "release": rel,
            "legacy": cat is fx, "native": cat is fxp, "expected": v.get("expected"), "actions": list(acts)}


def engine_releases() -> dict[str, Any]:
    from .registry import default_releases

    return default_releases()


@router.get("/workflows/registry")
def get_registry(release: str | None = None, ctx: AppContext = Depends(require_auth)):
    """A registry release as the editor shows it (default: the current one) and the list of approved releases."""
    rels = engine(ctx).releases
    reg = rels.get(release or CURRENT_RELEASE)
    if reg is None:
        raise not_found(f"no registry release {release!r}", "NO_RELEASE")
    return reg.describe() | {"releases": [{"release": k, "digest": r.digest} for k, r in sorted(rels.items())],
                             "current": CURRENT_RELEASE}


@router.get("/workflows/registry/manifest")
def get_manifest(release: str | None = None, ctx: AppContext = Depends(require_auth)):
    """The release manifest (handlers, roles and Skill versions, port schemas, outcomes, default bindings) and its digest."""
    reg = engine(ctx).releases.get(release or CURRENT_RELEASE)
    if reg is None:
        raise not_found(f"no registry release {release!r}", "NO_RELEASE")
    return {"manifest": reg.manifest(), "digest": reg.digest}


@router.get("/workflows/schemas/{name}")
def get_schema(name: str, ctx: AppContext = Depends(require_auth)):
    """A shipped closed JSON Schema: workflow-schema-2, workflow-schema-1, layout or project."""
    if name not in schemas.NAMES:
        raise not_found(f"no schema {name!r} (shipped: {', '.join(schemas.NAMES)})", "NO_SCHEMA")
    return schemas.load(name)


@router.post("/workflows/validate")
def validate_definition(body: ValidateIn, ctx: AppContext = Depends(require_auth)):
    if body.text is not None:
        d, p0 = parse(body.text)
        if p0.errors:
            return {"valid": False, "errors": p0.errors, "warnings": []}
        d = unbundle(d)[0] if isinstance(d, dict) else d
    else:
        d = body.definition
    p = validate(d, engine(ctx).releases)
    return {"valid": not p.errors, "errors": p.errors, "warnings": p.warnings}


def unbundle(b: dict[str, Any]) -> tuple[Any, dict[str, Any] | None]:
    """A portable project {"workflow.json", "layout.json"}, an export {"definition", "layout"} or a standalone
    definition (which gets the automatic layout)."""
    if "workflow.json" in b:
        return b["workflow.json"], b.get("layout.json") if isinstance(b.get("layout.json"), dict) else None
    if "definition" in b and "nodes" not in b:
        return b["definition"], b.get("layout") if isinstance(b.get("layout"), dict) else None
    return b, None


def layout_fits(layout: dict[str, Any], d: dict[str, Any]) -> bool:
    """A layout is keyed by workflow id, revision and node path: one tagged for another workflow or revision is not
    applied (an untagged one, from an older export, is)."""
    return (layout.get("workflow") in (None, d.get("id"))) and (layout.get("revision") in (None, d.get("revision")))


@router.post("/workflows/import", status_code=201)
def import_definition(body: ImportIn, ctx: AppContext = Depends(require_auth_mutating)):
    b = _from_text(body.text) if body.text is not None else body.bundle
    if not isinstance(b, dict):
        raise _problems_error([{"path": "", "message": "a definition or project is a JSON object"}])
    d, layout = unbundle(b)
    if layout is not None and isinstance(d, dict) and not layout_fits(layout, d):
        layout = None  # positions drawn for another workflow or revision: laid out automatically instead
    if layout is None and isinstance(d, dict) and d.get("id"):
        layout = {}  # a standalone import is laid out automatically
    return save_definition(ctx, d, layout, "import")


@router.post("/workflows/templates/{tid}", status_code=201)
def install_template(tid: str, ctx: AppContext = Depends(require_auth_mutating)):
    if tid == fxp.WORKFLOW:
        return save_definition(ctx, fxp.definition_for(revision="A"), None, "template")
    if not (fx.TEMPLATES_DIR / f"{tid}.json").is_file():
        raise not_found(f"no template {tid!r}", "NO_TEMPLATE")
    return save_definition(ctx, fx.template(tid), None, "template")


@router.get("/workflows/{wf_id}")
def get_workflow(wf_id: str, revision: int | None = None, ctx: AppContext = Depends(require_auth)):
    d = load_definition(ctx, wf_id, revision)
    with ctx.db.read() as s:
        revs = [{"revision": r.revision, "source": r.source, "created": iso(r.created_at)}
                for r in s.scalars(select(WfDefinition).where(WfDefinition.wf_id == wf_id).order_by(WfDefinition.revision))]
    p = validate(d, engine(ctx).releases)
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


def project(ctx: AppContext, wf_id: str, revision: int | None = None) -> dict[str, Any]:
    """The portable project: `workflow.json` (the executable definition, schema 2) and `layout.json` (positions keyed
    by workflow id, revision and node path)."""
    d = load_definition(ctx, wf_id, revision)
    lay = _layout(ctx, wf_id)
    layout = {"workflow": wf_id, "revision": d["revision"], "nodes": dict(lay.get("nodes") or {}),
              **({"data": dict(lay.get("data") or {})} if is_native(d) else {})}
    return {"workflow.json": d, "layout.json": layout}


@router.get("/workflows/{wf_id}/export")
def export_workflow(wf_id: str, revision: int | None = None, ctx: AppContext = Depends(require_auth)):
    p = project(ctx, wf_id, revision)
    return {"definition": p["workflow.json"], "layout": p["layout.json"], "project": p}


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
    inputs: dict[str, Any] | None = None  # live runs; for a fixture, replaces its seeded inputs (e.g. another target)
    autopilot: bool = True  # fixtures: the synthetic world merges PRs and delivers its events by itself
    values: dict[str, str] | None = None  # native workflows: run input name → a stored input / example version


@router.post("/workflows/{wf_id}/runs", status_code=201)
async def start_run(wf_id: str, body: StartIn, wait: bool = False, ctx: AppContext = Depends(require_auth_mutating)):
    d = load_definition(ctx, wf_id, body.revision)
    eng = engine(ctx)
    try:
        if is_native(d):
            return await _start_native(ctx, wf_id, d, body, wait)
        if body.mode == "fixture":
            cat = catalogue(body.fixture) if body.fixture else catalogue(release=d.get("registry"))
            name = body.fixture or next((k for k, v in cat.FIXTURES.items() if v["workflow"] == wf_id), None)
            if name not in cat.FIXTURES:
                raise bad_request(f"no fixture {body.fixture!r} for {wf_id}", "NO_FIXTURE")
            if cat.FIXTURES[name]["workflow"] != wf_id:
                raise bad_request(f"the fixture {name} runs {cat.FIXTURES[name]['workflow']}", "WRONG_FIXTURE")
            if cat is fxp or (cat is fx) != (d.get("registry") == LEGACY_RELEASE):
                raise bad_request(f"the fixture {name} is for {LEGACY_RELEASE if cat is fx else CURRENT_RELEASE}, the "
                                  f"definition uses {d.get('registry')}", "WRONG_FIXTURE")
            rid = cat.start_fixture(eng, name, d, autopilot=body.autopilot, inputs=body.inputs)  # type: ignore[arg-type]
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


async def _start_native(ctx: AppContext, wf_id: str, d: dict[str, Any], body: StartIn, wait: bool) -> dict[str, Any]:
    eng = engine(ctx)
    try:
        inputs = dict(body.inputs or {})
        values: dict[str, str] = {}
        if body.values:
            got, values, _ = native.inputs_from_values(eng, d, body.values)
            inputs |= got
        if body.mode != "fixture":
            raise bad_request(f"{d['registry']} runs in fixture mode only (a scripted model)", "FIXTURE_ONLY")
        name = body.fixture or next(iter(fxp.FIXTURES))
        if name not in fxp.FIXTURES:
            raise bad_request(f"no fixture {name!r} for {wf_id}", "NO_FIXTURE")
        base = fxp.inputs_for(name)
        rid = fxp.start_fixture(eng, name, d, autopilot=body.autopilot, inputs={**base, **inputs}, values=values or None)
    except native.ServiceError as exc:
        raise _svc(exc)
    except DefinitionError as exc:
        raise _problems_error(exc.problems)
    if wait:
        await _drive(ctx, rid)
    else:
        _spawn(ctx, _drive(ctx, rid))
    return run_summary(ctx, rid)


def _row(r: WfRun) -> dict[str, Any]:
    return {"id": r.id, "workflow": r.wf_id, "revision": r.revision, "release": r.release, "mode": r.mode, "fixture": r.fixture,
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
def get_run(rid: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """A run as an observer principal may see it (native runs: `as` = author (default) or reviewer, simulated)."""
    with ctx.db.read() as s:
        r = s.get(WfRun, rid)
        if r is None:
            raise not_found("no such run", "NO_RUN")
        out = _row(r) | {
            "definition": _j(r.definition_json), "resolved": _j(r.resolved_json), "inputs": _j(r.inputs_json),
            "state": _j(r.state_json), "output": _j(r.output_json), "seal": _j(r.seal_json), "ledger": _j(r.ledger_json),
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
                        "payload": _j(e.payload_json), "received": iso(e.received_at), "account": e.provider_account,
                        "deliveryId": e.delivery_id, "inboxSeq": e.inbox_seq, "committedAt": e.committed_at}
                       for e in s.scalars(select(WfEvent).where((WfEvent.run_id == rid) | (WfEvent.channel == f"fixture:{rid}"))
                                          .order_by(WfEvent.inbox_seq, WfEvent.received_at))],
            "intents": [{"key": i.key, "effect": i.effect, "status": i.status, "opId": i.op_id, "how": i.how,
                         "identity": _j(i.identity_json)}
                        for i in s.scalars(select(WfIntent).where(WfIntent.run_id == rid).order_by(WfIntent.created_at))],
            "operations": [{"opId": o.op_id, "node": o.node, "iteration": o.iteration, "status": o.status, "attempts": o.attempts,
                            "external": _j(o.external_json)}
                           for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid).order_by(WfOperation.created_at))],
            "invocations": [{"id": i.id, "node": i.node, "iteration": i.iteration, "attempt": i.attempt, "role": i.role,
                             "skill": i.skill_ref, "skillSha256": i.skill_sha256, "tools": _j(i.tools_json),
                             "artifacts": _j(i.artifacts_json), "authz": _j(i.authz_json), "outcome": i.outcome,
                             "input": _j(i.input_json), "inputSha256": i.input_sha256, "loader": _j(i.loader_json)}
                            for i in s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid).order_by(WfInvocation.created_at))],
        }
        if r.mode == "fixture" and r.world_json:
            w = json.loads(r.world_json)
            prs = w.get("prs") or {}
            out["world"] = {"kind": w.get("kind"), "variant": w.get("variant"), "clock": w.get("clock"),
                            "prs": list(prs.values()) if isinstance(prs, dict) else list(prs),
                            "sources": {k: len(v) if isinstance(v, (list, dict)) else 1 for k, v in (w.get("sources") or {}).items()},
                            "published": len(w.get("published") or [])}
            out["actions"] = (catalogue(r.fixture).actions(r.fixture) if catalogue(r.fixture) is not fx
                              else legacy_actions(r.fixture)) if r.fixture else []
    if is_native(out["definition"]):
        try:
            viewer = native.viewer_of(as_)
        except native.ServiceError as exc:
            raise _svc(exc)
        out["inputs"] = native.redact_run_inputs(engine(ctx), out["definition"], out["inputs"], viewer)
        out["viewer"] = viewer
    return out


# --------------------------------------------------------------------------- native workflows: the Data editor
@router.get("/workflows/runs/{rid}/data")
def get_run_data(rid: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Every data version of a native run with its lineage, as the (simulated) observer principal may see it."""
    try:
        return native.run_data(engine(ctx), rid, native.viewer_of(as_))
    except native.ServiceError as exc:
        raise _svc(exc)


@router.get("/workflows/runs/{rid}/artifact")
def get_run_artifact(rid: str, ref: str = Query(..., max_length=200), version: int = Query(..., ge=1),
                     as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The bytes of an artifact the run bound, resolved at use for an authorized principal only."""
    try:
        return native.read_artifact(engine(ctx), rid, ref, version, native.viewer_of(as_))
    except native.ServiceError as exc:
        raise _svc(exc)


@router.get("/workflows/runs/{a}/compare/{b}")
def compare_runs(a: str, b: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Two native runs compared by stable ID: changed pins and bindings, each data node and the first difference."""
    try:
        return native.compare_runs(engine(ctx), a, b, native.viewer_of(as_))
    except native.ServiceError as exc:
        raise _svc(exc)


def _native_def(ctx: AppContext, wf_id: str, revision: int | None = None, d: dict[str, Any] | None = None) -> dict[str, Any]:
    d = d if d is not None else load_definition(ctx, wf_id, revision)
    if not is_native(d):
        raise bad_request(f"{wf_id} is not a native (schema 3 / 4) workflow", "NOT_NATIVE")
    p = validate(d, engine(ctx).releases)
    if p.errors:
        raise _problems_error(p.errors)
    return d


@router.get("/workflows/{wf_id}/mapping")
def get_mapping(wf_id: str, revision: int | None = None, ctx: AppContext = Depends(require_auth)):
    """Each consumer's selection under the workflow's release (one independent selection per consumer)."""
    return native.mapping(engine(ctx), _native_def(ctx, wf_id, revision))


class PreviewIn(BaseModel):
    consumer: str = Field(..., max_length=130)
    requiredIds: list[str] | None = None
    include: list[str] | None = None
    value: Any = None  # the source value (default: the stored version `valueId`, else the first fixture's)
    valueId: str | None = Field(None, max_length=36)
    revision: int | None = None
    definition: dict[str, Any] | None = None  # an unsaved draft


@router.post("/workflows/{wf_id}/preview")
def preview_mapping(wf_id: str, body: PreviewIn, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The actual projected value of a consumer: the server-side projection dispatch runs (nothing is executed)."""
    eng = engine(ctx)
    try:
        viewer = native.viewer_of(as_)
        d = _native_def(ctx, wf_id, body.revision, body.definition)
        reg = eng.reg(d)
        src_type = "KernelProfile"
        if body.valueId:
            r = native.get_value(eng, body.valueId)
            if r.wf_id != wf_id:
                raise native.ServiceError("BAD_VALUE", f"{body.valueId} is not a value of {wf_id}")
            value = json.loads(r.value_json)
        elif body.value is not None:
            value = body.value
            if "reviewer" not in native.visibilities(reg, viewer):
                value = native.unredact(value, fxp.inputs_for(next(iter(fxp.FIXTURES)))["profile"], {"ref": src_type}, reg.types)
        else:
            value = fxp.inputs_for(next(iter(fxp.FIXTURES)))["profile"]
        return native.preview(eng, d, body.consumer, value, body.requiredIds, body.include)
    except native.ServiceError as exc:
        raise _svc(exc)


class BindingIn(BaseModel):
    consumer: str = Field(..., max_length=130)
    requiredIds: list[str]
    revision: int | None = None


@router.post("/workflows/{wf_id}/bindings")
def commit_binding(wf_id: str, body: BindingIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Commit binding: a new workflow revision whose consumer selection is `requiredIds` (bound to the reviewed release
    that projects exactly that; other consumers keep their selections, earlier runs keep their pins)."""
    try:
        d = _native_def(ctx, wf_id, body.revision)
        nd, change = native.commit_binding(engine(ctx), d, body.consumer, body.requiredIds)
    except native.ServiceError as exc:
        raise _svc(exc)
    return save_definition(ctx, nd, None, "binding") | {"binding": change}


@router.get("/workflows/{wf_id}/values")
def get_values(wf_id: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The versioned inputs and examples of a native workflow (restricted fields as the principal may see them)."""
    try:
        return native.list_values(engine(ctx), _native_def(ctx, wf_id), native.viewer_of(as_))
    except native.ServiceError as exc:
        raise _svc(exc)


class ValueIn(BaseModel):
    name: str = Field(..., max_length=64)
    value: Any = None
    origin: Literal["example", "input", "simulation", "correction"] = "example"
    base: str | None = Field(None, max_length=36)  # the version this one edits
    reason: str | None = Field(None, max_length=4000)
    sourceRun: str | None = Field(None, max_length=36)  # simulation copy / correction: the observed data version
    sourceData: str | None = Field(None, max_length=36)
    fixture: str | None = Field(None, max_length=64)  # import a fixture's input as the value


@router.post("/workflows/{wf_id}/values", status_code=201)
def post_value(wf_id: str, body: ValueIn, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth_mutating)):
    """A new immutable version of a run input: an example, an input, a simulation copy of an observed value or a
    correction with its reason. Validated first; nothing partial is stored."""
    eng = engine(ctx)
    try:
        viewer = native.viewer_of(as_)
        d = _native_def(ctx, wf_id)
        value = body.value
        writer = viewer
        if body.fixture is not None:
            if body.fixture not in fxp.FIXTURES:
                raise native.ServiceError("NO_FIXTURE", f"no fixture {body.fixture!r}")
            value = fxp.inputs_for(body.fixture).get(body.name)
            writer = "reviewer"  # a shipped fixture import: the host's own synthetic data, nothing is unredacted
        out = native.save_value(eng, d, body.name, value, origin=body.origin, viewer=writer, base=body.base,
                                reason=body.reason, source_run=body.sourceRun, source_data=body.sourceData)
        if writer != viewer:
            out = native._value_json(native.get_value(eng, out["id"]), eng.reg(d), viewer)
        return out
    except native.ServiceError as exc:
        raise _svc(exc)


class TypeDraftIn(BaseModel):
    type: str = Field(..., max_length=64)
    draft: dict[str, Any]


@router.post("/workflows/{wf_id}/types/preview")
def preview_type(wf_id: str, body: TypeDraftIn, ctx: AppContext = Depends(require_auth)):
    """Schema draft: the compatibility of a draft record type, the ports a breaking change affects and the saved
    examples it would invalidate. Nothing is adopted (a new type revision is a new reviewed release)."""
    try:
        return native.type_draft(engine(ctx), _native_def(ctx, wf_id), body.type, body.draft)
    except native.ServiceError as exc:
        raise _svc(exc)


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
    account: str | None = Field(None, max_length=200)  # the provider account the delivery is authenticated for
    deliveryId: str | None = Field(None, max_length=200)  # the provider's delivery id (deduplicated per account)


@router.post("/workflows/events")
async def post_event(body: EventIn, ctx: AppContext = Depends(require_auth_mutating)):
    """A live event (e.g. a GitHub merge forwarded by a webhook relay), kept in the durable inbox."""
    try:
        return await engine(ctx).deliver_event(body.type, body.payload, "live", account=body.account,
                                               delivery_id=body.deliveryId)
    except ValueError as exc:
        raise bad_request(str(exc), "UNKNOWN_EVENT")


async def poll_merge(ctx: AppContext, rid: str) -> dict[str, Any]:
    """Ask GitHub whether the Optimization PR a run waits for is merged; a merge is delivered as a live event (or as
    the run's own fixture event)."""
    eng = engine(ctx)
    run = eng.load(rid)
    if run.status != "waiting":
        raise bad_request("the run is not waiting", "NOT_WAITING")
    if run.registry != LEGACY_RELEASE:
        return await _poll_pair(eng, run)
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


async def _poll_pair(eng, run) -> dict[str, Any]:
    """reference@4: read the active pair's Optimization PR and, when its provider state differs from the last poll,
    deliver a `pull_request.state_changed` notification for it. The notification authorizes nothing: the merge wait
    reads the PR state again itself and checks the merge proof."""
    pair = run.state.get("activePr") or {}
    prid = (pair.get("optimizationPr") or {}).get("id")
    if not prid or pair.get("state") != "open":
        raise bad_request("the run waits for no open PR", "NOT_WAITING")
    gh = eng.adapters(run.id).github
    pr = await gh.pr_state(pair["providerAccount"], pair["repositoryId"], prid)  # type: ignore[union-attr]
    seen = ":".join(str(pr.get(k)) for k in ("state", "head", "base", "baseCommit", "mergedCommit"))
    did = "poll-" + hashlib.sha256(f"{run.id}:{prid}:{seen}".encode()).hexdigest()[:20]
    res = await eng.deliver_event("pull_request.state_changed",
                                  {"repositoryId": pair["repositoryId"], "optimizationPrId": prid, "deliveryId": did},
                                  run.channel, account=pair["providerAccount"], delivery_id=did)
    return {"merged": pr.get("state") == "merged", "pr": {k: pr.get(k) for k in ("id", "state", "head", "base", "url")},
            **res}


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
    action: str = Field(..., max_length=40)  # legacy: merge | push | advance_clock | continue; reference@4: the fixture's actions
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
    with ctx.db.read() as s:
        row = s.get(WfRun, rid)
        fixture = (row.fixture if row else None) or ""
    cat = catalogue(fixture)
    if body.action == "advance_clock":
        world.clock.advance(max(0.0, body.seconds))
        out = {"moved": await eng.tick()}
    elif body.action == "continue":
        out = {"status": await _drive(ctx, rid)}
    elif cat is not fx:
        if body.action not in cat.actions(fixture):
            raise bad_request(f"the fixture {fixture} has no action {body.action!r}", "BAD_ACTION")
        out = await cat.act(eng, rid, world, body.action, fixture)
    elif body.action in ("merge", "push"):
        if not isinstance(world, fx.PerfWorld) or (pr := world.waiting_pr(eng, rid)) is None:
            raise bad_request("the run waits for no PR", "NOT_WAITING")
        if body.action == "push":
            world.push(pr, body.sha or f"{world.data['prs'][str(pr)]['head']}-amended")
        else:
            out = await eng.deliver_event("pull_request.merged", world.merge(pr), run.channel)
    else:
        raise bad_request(f"no fixture action {body.action!r}", "BAD_ACTION")
    return run_summary(ctx, rid) | {"result": out}


@router.post("/workflows/tick")
async def tick(ctx: AppContext = Depends(require_auth_mutating)):
    return {"moved": await engine(ctx).tick()}


@router.post("/workflows/recover")
async def recover(ctx: AppContext = Depends(require_auth_mutating)):
    return await engine(ctx).recover()
