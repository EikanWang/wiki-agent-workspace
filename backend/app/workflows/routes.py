"""The workflow API under /api/workflows: the registry, versioned definitions (save, import, export, layout), runs
(fixture or live), their trace, events and the clock tick. One Engine per app (`ctx.extra["workflows"]`)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import iso, new_id
from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import ApiError, bad_request, conflict, not_found
from ..models import (WfAdoption, WfArtifact, WfDefinition, WfDraft, WfEvent, WfIntent, WfInvocation, WfLayout, WfOperation, WfRun,
                      WfTrace, WfTransition, WfWait)
from . import fixtures as fx
from . import fixtures4 as fx4
from . import delegation, derived2, library
from . import schema as schemas
from . import views2
from .adapters import Adapters
from .definition import WF_ID_RE, parse, prepare, validate
from .engine import DefinitionError, Engine, Fail
from .registry import CURRENT_RELEASE, LEGACY_RELEASE
from .live import live_adapters, live_status
from .native import catalogue as ncat
from .native import calls
from .native import hostmodel
from .native import inline
from .native.runtime import pin_definitions
from .native import dependencies as deps
from .native import service as native
from .native import typerev
from .native.grammar import all_data, all_nodes, inputs_of, walk

log = logging.getLogger(__name__)
# every route that names a workflow or a run answers 404 when the `?as=` principal may not see that workflow
router = APIRouter(dependencies=[Depends(library.scope)])
TICK_SECONDS = 30
TEMPLATE_TITLES = {"wiki-evidence-review": "Wiki evidence review", "kernel-performance-optimization": "Kernel performance optimization"}
RESERVED = {"runs", "registry", "validate", "import", "templates", "events", "tick", "recover", "schemas"}
NATIVE_SCHEMAS = (3, 4)


# --------------------------------------------------------------------------- the engine of the app
class bare:
    """The world of a schema-2 release that ships no fixture (a release of deterministic handlers, e.g. a test-only
    one): a clock and nothing else. An authored graph runs in it with the request's own inputs; there is no model."""

    FIXTURES: dict[str, dict[str, Any]] = {}

    @staticmethod
    def make_world(name: str, world_json: dict[str, Any] | None = None) -> fx.World:
        return fx.World(world_json if world_json is not None else {"kind": "bare", "variant": name, "clock": fx.T0})

    @staticmethod
    def adapters_for(name: str, world: fx.World) -> Adapters:
        return Adapters("fixture", model=None, clock=world.clock, label=f"fixture: {name}", world=world)  # type: ignore[arg-type]

    @staticmethod
    def actions(name: str) -> list[str]:
        return []

    @staticmethod
    def start_fixture(eng: Engine, name: str, d: dict[str, Any], *, autopilot: bool = True,
                      inputs: dict[str, Any] | None = None) -> str:
        return eng.start(d, inputs or {}, mode="fixture", fixture=name, adapters=bare.adapters_for(name, bare.make_world(name)),
                         adapter_spec={"fixture": name}, autopilot=autopilot)


def catalogue(name: str | None = None, release: str | None = None):
    """The fixture catalogue of a fixture name or a registry release: the native one (`native.catalogue`),
    reference@4's (`fixtures4`), or the legacy reference@1 one (`fixtures`) that runs pinned to the schema-1 templates
    keep using."""
    if name is not None:
        if name.startswith(ncat.GENERIC) and not ncat.known(name):
            return bare
        return ncat if ncat.known(name) else fx4 if name in fx4.FIXTURES else fx
    if release in ncat.release_names():
        return ncat
    return fx if release == LEGACY_RELEASE else fx4


def is_native(d: dict[str, Any]) -> bool:
    return d.get("schemaVersion") in NATIVE_SCHEMAS


def _svc(exc: native.ServiceError) -> ApiError:
    return ApiError(exc.status, exc.code, str(exc), {"problems": exc.problems} if exc.problems else {})


def adapters_for_row(ctx: AppContext, row: WfRun) -> Adapters:
    """A run's adapters, rebuilt from what it saved (after a restart): its fixture world, or the live configuration."""
    if row.mode == "fixture":
        cat = catalogue(row.fixture or "")
        world = cat.make_world(row.fixture or "", json.loads(row.world_json) if row.world_json else None)
        return cat.adapters_for(row.fixture or "", world)
    spec = json.loads(row.adapter_json or "{}")
    if spec.get("native") == hostmodel.ADAPTER:
        return hostmodel.live_adapters(ctx)
    return live_adapters(ctx, spec)


def engine(ctx: AppContext) -> Engine:
    eng = ctx.extra.get("workflows")
    if eng is None:
        eng = ctx.extra["workflows"] = Engine(ctx.db, adapters_factory=lambda row: adapters_for_row(ctx, row))
        eng.may_call = delegation.may_call(ctx)  # type: ignore[attr-defined]  # each hop rechecks the host policy
        library.store(ctx).install(eng)  # the releases this host minted for published Skill revisions
    return eng


def _spawn(ctx: AppContext, coro) -> asyncio.Task:
    tasks: set = ctx.extra.setdefault("workflow_tasks", set())
    t = asyncio.ensure_future(coro)
    tasks.add(t)

    def done(t: asyncio.Task) -> None:
        tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.warning("workflow driver failed: %r", t.exception())
    t.add_done_callback(done)
    return t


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


def check_definition(ctx: AppContext, d: dict[str, Any], last: WfDefinition | None,
                     as_: str | None = None) -> tuple[dict[str, Any], Any]:
    """The checks a save makes, without storing: `d` (its revision assigned) prepared (schema 1 resolved to schema 2)
    and its problems, including a release change that would alter a type this graph's ports carry incompatibly."""
    d, p = prepare(d, engine(ctx).releases, delegation.resolver(ctx, as_))
    if p.errors or last is None or not is_native(d):
        return d, p
    prev, rels = json.loads(last.definition_json), engine(ctx).releases
    a, b = rels.get(prev.get("registry")), rels.get(d.get("registry"))
    if (is_native(prev) and a is not None and b is not None and a is not b
            and getattr(a, "family", None) == getattr(b, "family", None)):
        bad = native.release_type_problems(a, b, d)
        if bad:
            p.errors.extend(bad)
    return d, p


def next_revision(last: WfDefinition | None, d: dict[str, Any]) -> int:
    return (last.revision + 1) if last else int(d.get("revision") or 1) if isinstance(d.get("revision"), int) else 1


def save_definition(ctx: AppContext, d: Any, layout: dict[str, Any] | None, source: str,
                    base_revision: int | None = None, as_: str | None = None,
                    draft_guard: Any = None) -> dict[str, Any]:
    """Validate and store `d`: a new revision when its content differs from the latest one (the revision is assigned).
    A schema-1 definition is resolved once against the compatibility manifest and stored (and exported) as schema 2.
    `base_revision` is the revision the writer edited (0: none yet): when the workflow has moved on, the write is stale
    and refused. A saved revision replaces the workflow's unpublished draft. `draft_guard(draft row | None, latest
    revision row | None)` runs in the same transaction first: it raises to refuse the save (nothing is written)."""
    if not isinstance(d, dict):
        raise _problems_error([{"path": "", "message": "a definition is a JSON object"}])
    if d.get("id") in RESERVED:
        raise _problems_error([{"path": "id", "message": f"{d['id']!r} is reserved"}])
    with ctx.db.write() as s:
        last = _latest(s, str(d.get("id") or ""))
        head = last.revision if last else 0
        if base_revision is not None and base_revision != head:
            raise conflict("STALE_REVISION", f"{d.get('id')} is at revision {head}; this change was made on revision "
                                             f"{base_revision}. Reload, then apply it again.", head=head, base=base_revision)
        draft = s.get(WfDraft, str(d.get("id") or ""))
        if draft_guard is not None:
            draft_guard(draft, last)
        d = dict(d, revision=next_revision(last, d))
        d, p = check_definition(ctx, d, last, as_)  # schema 1 is resolved once here; what is stored is schema 2
        if p.errors:
            raise _problems_error(p.errors)
        created = True
        if last is not None and _canon(json.loads(last.definition_json)) == _canon(d):
            d, created = json.loads(last.definition_json), False
        else:
            s.add(WfDefinition(id=new_id(), wf_id=d["id"], revision=d["revision"], title=d.get("title"),
                               definition_json=json.dumps(d), source=source))
        if layout is None and draft is not None and draft.layout_json:
            layout = json.loads(draft.layout_json)  # publishing a draft keeps where its nodes were placed
        if layout is not None:
            _put_layout(s, d["id"], layout, d)
        if draft is not None:
            s.delete(draft)
    return {"definition": d, "created": created, "warnings": p.warnings}


def node_paths(d: dict[str, Any]) -> set[str]:
    """The node paths a layout may position: `loop.child` in a schema-2 graph, `loop/child` in a native one."""
    if is_native(d):
        return set(all_nodes(d))
    out: set[str] = set()
    for k, n in (d.get("nodes") or {}).items():
        out.add(k)
        if isinstance(n, dict) and isinstance(n.get("nodes"), dict):
            out |= {f"{k}.{c}" for c in n["nodes"]}
    return out


def _xy(v: Any) -> dict[str, float]:
    ok = isinstance(v, dict) and all(isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool) for k in ("x", "y"))
    if not ok:
        return {}
    sizes = {k: v[k] for k in ("w", "h", "openW", "openH") if type(v.get(k)) is int and 1 <= v[k] <= 8192}
    return {"x": float(v["x"]), "y": float(v["y"]), **sizes}


def clean_layout(wf_id: str, layout: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    """The layout as stored: positions keyed by node path, tagged with the workflow id and the revision it was drawn
    for; of a native graph also each data node's position, whether it is folded and the rows / fields pinned on the
    canvas. Anything that names no node or data record of `d` is dropped."""
    for key in ("nodes", "data"):
        if layout.get(key) is not None and not isinstance(layout[key], dict):
            raise bad_request(f"layout.{key} is an object keyed by {'node path' if key == 'nodes' else 'data id'}", "BAD_LAYOUT")
    paths = node_paths(d)
    lay: dict[str, Any] = {"workflow": wf_id, "revision": d.get("revision"),
                           "nodes": {k: _xy(v) for k, v in (layout.get("nodes") or {}).items() if k in paths and _xy(v)}}
    if is_native(d):
        ids = set(all_data(d))
        lay["data"] = {k: {"folded": v.get("folded", True) is not False,
                           "pinned": [str(x)[:64] for x in v["pinned"]][:200] if isinstance(v.get("pinned"), list) else [],
                           **_xy(v)}
                       for k, v in (layout.get("data") or {}).items() if k in ids and isinstance(v, dict)}
        view = layout.get("view")
        if isinstance(view, dict):  # the canvas view (zoom, pan, the mode last used): presentation only
            lay["view"] = {k: view[k] for k in ("x", "y", "zoom", "mode")
                           if isinstance(view.get(k), (int, float, str)) and not isinstance(view.get(k), bool)}
            if isinstance(view.get("open"), list):  # the child canvas opened last: call node paths, outermost first
                lay["view"]["open"] = [str(x)[:200] for x in view["open"]][:8]
        sites = {k for k, n in all_nodes(d).items() if isinstance(n, dict) and n.get("kind") == "workflowAgent"}
        calls = layout.get("calls")
        if isinstance(calls, dict):  # a workflow Agent shown expanded inline (folding is a layout action)
            lay["calls"] = {k: {"expanded": v.get("expanded") is True} for k, v in calls.items()
                            if k in sites and isinstance(v, dict)}
        focus = layout.get("focus")
        if isinstance(focus, dict):  # Main flow: the Loops opened, the data shown, the calls expanded, its own positions
            loops = {k for k, n in all_nodes(d).items() if isinstance(n, dict) and n.get("kind") == "loop"}
            lists = {"open": loops, "shown": ids, "calls": sites}
            lay["focus"] = {k: [x for x in dict.fromkeys(y for y in focus[k] if isinstance(y, str)) if x in allowed]
                            for k, allowed in lists.items() if isinstance(focus.get(k), list)}
            for k, allowed in (("nodes", paths), ("data", ids)):
                if isinstance(focus.get(k), dict):
                    lay["focus"][k] = {p: _xy(v) for p, v in focus[k].items() if p in allowed and _xy(v)}
    elif isinstance(layout.get("data"), dict) and layout["data"]:
        # a schema-2 graph: the canvas state of its derived data nodes (derived2.py), keyed by field
        ids2 = derived2.ids(d)
        lay["data"] = {k: {"folded": v.get("folded", True) is not False, **_xy(v)}
                       for k, v in layout["data"].items() if k in ids2 and isinstance(v, dict)}
    return lay


def _put_layout(s, wf_id: str, layout: dict[str, Any], d: dict[str, Any] | None = None) -> None:
    """Store the canvas layout. It is not part of the definition: changing it never creates a revision."""
    if d is None:
        last = _latest(s, wf_id)
        d = json.loads(last.definition_json) if last else {}
    lay = clean_layout(wf_id, layout, d)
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
    baseRevision: int | None = Field(None, ge=0)  # the revision this edit was made on (0: none): a stale write is refused


class DraftIn(BaseModel):
    definition: dict[str, Any]
    layout: dict[str, Any] | None = None
    baseRevision: int | None = Field(None, ge=0)
    token: str | None = Field(None, max_length=36)  # the token of the draft this save replaces (none: there is no draft yet)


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
def list_workflows(as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    with ctx.db.read() as s:
        rows = s.execute(select(WfDefinition.wf_id, func.max(WfDefinition.revision)).group_by(WfDefinition.wf_id)).all()
        drafts = {r.wf_id: r for r in s.scalars(select(WfDraft))}
        out = []
        for wf_id, rev in rows:
            d = s.scalar(select(WfDefinition).where(WfDefinition.wf_id == wf_id, WfDefinition.revision == rev))
            runs = s.scalar(select(func.count()).select_from(WfRun).where(WfRun.wf_id == wf_id)) or 0
            out.append({"id": wf_id, "revision": rev, "title": d.title if d else None, "runs": runs,
                        "updated": iso(d.created_at) if d else None, "draft": wf_id in drafts})
        for wf_id, dr in drafts.items():  # a workflow that so far exists only as an unpublished draft
            if not any(w["id"] == wf_id for w in out):
                out.append({"id": wf_id, "revision": None, "title": None, "runs": 0, "updated": iso(dr.updated_at), "draft": True})
    rels = engine(ctx).releases
    out = [w for w in out if library.visible(ctx, w["id"], as_)]  # a workflow the principal may not see is absent
    return {"workflows": sorted(out, key=lambda w: w["id"]),
            "templates": [{"id": t, "title": fx.template(t).get("title") or TEMPLATE_TITLES.get(t, t),
                           "registry": fx.template(t).get("registry")}
                          for t in sorted(p.stem for p in fx.TEMPLATES_DIR.glob("*.json"))]
                         + [{"id": t, "title": title, "registry": release, "native": True}
                            for t, (title, release) in ncat.TEMPLATES.items()],
            "fixtures": [_fixture_info(cat, k, v, rels) for cat in (fx4, ncat, fx) for k, v in cat.FIXTURES.items()],
            "releases": sorted(rels), "currentRelease": CURRENT_RELEASE,
            "live": live_status(ctx.settings)}


def legacy_actions(name: str) -> list[str]:
    perf = fx.FIXTURES.get(name, {}).get("workflow") == "kernel-performance-optimization"
    return ["merge", "push", "advance_clock", "continue"] if perf else ["advance_clock", "continue"]


def _fixture_info(cat, k: str, v: dict[str, Any], rels: dict[str, Any]) -> dict[str, Any]:
    acts = cat.actions(k) if cat is not fx else legacy_actions(k)
    inputs = cat.inputs_for(k)
    rel = LEGACY_RELEASE if cat is fx else CURRENT_RELEASE
    if cat is ncat:  # the catalogue is read by anyone: every input as the author principal may see it
        d = ncat.definition_for(k)
        rel = d["registry"]
        recs, ports = all_data(d), inputs_of(d)
        inputs = {name: native.seen(rels[rel], val, recs[ports[name]]["type"], "author") if name in ports
                  else native.placeholder() for name, val in inputs.items()}
    return {"name": k, "workflow": v["workflow"], "title": v["title"], "inputs": inputs, "release": rel,
            "legacy": cat is fx, "native": cat is ncat, "expected": v.get("expected"), "actions": list(acts)}


@router.get("/workflows/registry")
def get_registry(release: str | None = None, ctx: AppContext = Depends(require_auth)):
    """A registry release as the editor shows it (default: the current one) and the list of approved releases."""
    rels = engine(ctx).releases
    reg = rels.get(release or CURRENT_RELEASE)
    if reg is None:
        raise not_found(f"no registry release {release!r}", "NO_RELEASE")
    return reg.describe() | {"releases": [{"release": k, "digest": r.digest} for k, r in sorted(rels.items())],
                             "current": CURRENT_RELEASE}


@router.get("/workflows/agents/options")
def agent_options(ctx: AppContext = Depends(require_auth)):
    """What an Agent placed in a workflow may bind on this host: the reviewed Skills, the model adapters with their
    option contracts, the tools it may opt into and the source collections the host configures, whether live calls
    are on, and the spec `+ New Agent` starts from."""
    from .live import source_collections
    from .native.registry import MODEL_ADAPTERS

    return {"skills": inline.skills(engine(ctx).releases), "adapters": MODEL_ADAPTERS, "defaultSkill": inline.DEFAULT_SKILL,
            "live": hostmodel.live_enabled(ctx), "default": inline.default_spec("agent"),
            "handlerPrefix": inline.HANDLER_PREFIX, "rolePrefix": inline.ROLE_PREFIX,
            "tools": inline.tool_catalogue(), "notOffered": dict(inline.NOT_OFFERED),
            "sources": sorted(source_collections(ctx)), "maxToolCalls": int(engine(ctx).policy.get("maxToolCalls", 0))}


class AgentsMdPreviewIn(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    shared: list[Any] = Field(default_factory=list, max_length=200)


@router.post("/workflows/agents/agents-md/preview")
def agents_md_preview(body: AgentsMdPreviewIn, ctx: AppContext = Depends(require_auth)):
    """The AGENTS.md files a placed Agent spec is given with the workflow's shared files, in order, and the system
    message part they make, exactly as its calls get it."""
    return inline.preview(body.spec, body.shared)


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
def validate_definition(body: ValidateIn, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    if body.text is not None:
        d, p0 = parse(body.text)
        if p0.errors:
            return {"valid": False, "errors": p0.errors, "warnings": []}
        d = unbundle(d)[0] if isinstance(d, dict) else d
    else:
        d = body.definition
    p = validate(d, engine(ctx).releases, delegation.resolver(ctx, as_))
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
def import_definition(body: ImportIn, as_: str | None = Query(None, alias="as"),
                      ctx: AppContext = Depends(require_auth_mutating)):
    b = _from_text(body.text) if body.text is not None else body.bundle
    if not isinstance(b, dict):
        raise _problems_error([{"path": "", "message": "a definition or project is a JSON object"}])
    d, layout = unbundle(b)
    project_deps = b.get("dependencies") if "workflow.json" in b else (b.get("project") or {}).get("dependencies")
    if isinstance(project_deps, list):
        install_dependencies(ctx, [(x.get("workflow.json"), x.get("layout.json")) for x in project_deps
                                   if isinstance(x, dict)], as_=as_)
    if layout is not None and isinstance(d, dict) and not layout_fits(layout, d):
        layout = None  # positions drawn for another workflow or revision: laid out automatically instead
    if layout is None and isinstance(d, dict) and d.get("id"):
        layout = {}  # a standalone import is laid out automatically
    return save_definition(ctx, d, layout, "import", as_=as_)


def install_dependencies(ctx: AppContext, items: list[tuple[Any, Any]], source: str = "import",
                         as_: str | None = None) -> list[str]:
    """Store the definitions a composite workflow calls (callees first), each at exactly the revision its callers
    name, with its layout; an identical stored revision is kept, other content under that identity is refused."""
    eng = engine(ctx)
    out = []
    for d, layout in items:
        if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not isinstance(d.get("revision"), int):
            raise _problems_error([{"path": "dependencies", "message": "each dependency is a project with a "
                                                                        "workflow.json that names its id and revision"}])
        if not library.visible(ctx, d["id"], as_):
            raise conflict("CHILD_NOT_ACCESSIBLE", f"dependencies: {d['id']}@{d['revision']} is not a workflow you may "
                                                   f"install or call", problems=[{
                               "path": f"dependencies.{d['id']}@{d['revision']}", "code": "child_not_accessible",
                               "message": "not a workflow you may install or call"}])
        try:
            created = deps.install(ctx.db, eng.releases, eng.resolver, d, source)
        except deps.DependencyConflict as exc:
            raise conflict("DEPENDENCY_CONFLICT", str(exc), workflow=exc.ident)
        except ValueError as exc:
            raise _problems_error([{**e, "path": f"dependencies.{d['id']}@{d['revision']}.{e.get('path', '')}"}
                                   for e in exc.args[0]])
        if created:
            out.append(f"{d['id']}@{d['revision']}")
            if isinstance(layout, dict) and layout_fits(layout, d):
                with ctx.db.write() as s:
                    if s.get(WfLayout, d["id"]) is None:
                        _put_layout(s, d["id"], layout, d)
    return out


@router.post("/workflows/templates/{tid}", status_code=201)
def install_template(tid: str, ctx: AppContext = Depends(require_auth_mutating)):
    if tid in ncat.TEMPLATES:
        install_dependencies(ctx, [(x, None) for x in ncat.dependencies(tid)], "template")
        return save_definition(ctx, ncat.definition_for(tid), None, "template")
    if not (fx.TEMPLATES_DIR / f"{tid}.json").is_file():
        raise not_found(f"no template {tid!r}", "NO_TEMPLATE")
    return save_definition(ctx, fx.template(tid), None, "template")


def _draft_json(ctx: AppContext, row: WfDraft) -> dict[str, Any]:
    """A draft with its diagnostics: it is validated every time it is read (an invalid draft is kept, never run)."""
    d = json.loads(row.definition_json)
    # publishing assigns the revision: a draft that names none is checked as the one it would become
    p = validate(d if "revision" in d else dict(d, revision=(row.base_revision or 0) + 1), engine(ctx).releases,
                 delegation.resolver(ctx, None))
    return {"definition": d, "layout": json.loads(row.layout_json) if row.layout_json else {}, "baseRevision": row.base_revision,
            "token": row.token, "updated": iso(row.updated_at), "valid": not p.errors, "errors": p.errors, "warnings": p.warnings}


def load_draft(ctx: AppContext, wf_id: str) -> dict[str, Any] | None:
    with ctx.db.read() as s:
        row = s.get(WfDraft, wf_id)
        return _draft_json(ctx, row) if row is not None else None


@router.get("/workflows/{wf_id}")
def get_workflow(wf_id: str, revision: int | None = None, ctx: AppContext = Depends(require_auth)):
    """A saved revision (default: the latest) with its layout, revisions and diagnostics, and the unpublished draft of
    the workflow when there is one. A workflow that exists only as a draft has `definition: null`."""
    draft = load_draft(ctx, wf_id)
    try:
        d = load_definition(ctx, wf_id, revision)
    except ApiError:
        if draft is None or revision:
            raise
        return {"definition": None, "layout": {}, "revisions": [], "errors": [], "warnings": [], "draft": draft}
    with ctx.db.read() as s:
        revs = [{"revision": r.revision, "source": r.source, "created": iso(r.created_at)}
                for r in s.scalars(select(WfDefinition).where(WfDefinition.wf_id == wf_id).order_by(WfDefinition.revision))]
    p = validate(d, engine(ctx).releases, delegation.resolver(ctx, None))
    return {"definition": d, "layout": _layout(ctx, wf_id), "revisions": revs, "errors": p.errors, "warnings": p.warnings,
            "draft": draft}


@router.put("/workflows/{wf_id}")
def put_workflow(wf_id: str, body: SaveIn, as_: str | None = Query(None, alias="as"),
                 ctx: AppContext = Depends(require_auth_mutating)):
    if body.definition.get("id") != wf_id:
        raise bad_request("the definition's id is not the workflow's", "ID_MISMATCH")
    return save_definition(ctx, body.definition, body.layout, "editor", body.baseRevision, as_=as_)


@router.put("/workflows/{wf_id}/layout")
def put_layout(wf_id: str, body: LayoutIn, ctx: AppContext = Depends(require_auth_mutating)):
    load_definition(ctx, wf_id)
    with ctx.db.write() as s:
        _put_layout(s, wf_id, body.layout)
    return {"ok": True}


@router.get("/workflows/{wf_id}/draft")
def get_draft(wf_id: str, ctx: AppContext = Depends(require_auth)):
    draft = load_draft(ctx, wf_id)
    if draft is None:
        raise not_found(f"{wf_id} has no unpublished draft", "NO_DRAFT")
    return draft


@router.put("/workflows/{wf_id}/draft")
def put_draft(wf_id: str, body: DraftIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Keep the working copy of a graph, complete or not. Only its envelope is checked here (a JSON object of schema
    2, 3 or 4 with this workflow's id); its diagnostics are returned, and it cannot run until it is published as a
    valid revision (PUT /workflows/{id}). A save that names another draft token than the stored one is stale."""
    d = body.definition
    if not WF_ID_RE.fullmatch(wf_id) or wf_id in RESERVED:
        raise bad_request("id: lower-case letters, digits, - and _ (at most 64); not a reserved name", "BAD_ID")
    if d.get("id") != wf_id:
        raise bad_request("the definition's id is not the workflow's", "ID_MISMATCH")
    if d.get("schemaVersion") not in (2, 3, 4) or isinstance(d.get("schemaVersion"), bool):
        raise bad_request("a draft is a schema 2, 3 or 4 graph", "BAD_SCHEMA")
    text = json.dumps(d)
    if len(text) > 2_000_000:
        raise bad_request("the draft is larger than 2 MB", "TOO_LARGE")
    with ctx.db.write() as s:
        row = s.get(WfDraft, wf_id)
        last = _latest(s, wf_id)
        if row is not None and body.token != row.token:
            raise conflict("DRAFT_CONFLICT", f"the draft of {wf_id} was saved elsewhere since it was opened; reload it "
                                             f"(this copy is kept in the editor)", token=row.token)
        if row is None and body.token:
            raise conflict("DRAFT_CONFLICT", f"the draft of {wf_id} was published or discarded since it was opened")
        lay = json.dumps(clean_layout(wf_id, body.layout, d)) if body.layout is not None else None
        base = body.baseRevision if body.baseRevision is not None else (last.revision if last else None)
        if row is None:
            row = WfDraft(wf_id=wf_id, definition_json=text, layout_json=lay, base_revision=base or None, token=new_id())
            s.add(row)
        else:
            row.definition_json, row.token = text, new_id()
            if lay is not None:
                row.layout_json = lay
        s.flush()
        return _draft_json(ctx, row)


@router.delete("/workflows/{wf_id}/draft")
def delete_draft(wf_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    with ctx.db.write() as s:
        row = s.get(WfDraft, wf_id)
        if row is not None:
            s.delete(row)
        gone = _latest(s, wf_id) is None
    if gone:  # a discarded draft-only workflow (a fork, say) leaves nothing behind
        library.store(ctx).forget(wf_id)
    return {"ok": True}


def project(ctx: AppContext, wf_id: str, revision: int | None = None) -> dict[str, Any]:
    """The portable project: `workflow.json` (the executable definition, schema 2) and `layout.json` (positions keyed
    by workflow id, revision and node path). A composite workflow adds `dependencies`: every definition its calls
    reach, callees first, each a project of its own (its layout when it was drawn for that revision)."""
    d = load_definition(ctx, wf_id, revision)
    out = {"workflow.json": d, "layout.json": _project_layout(ctx, d)}
    reached = deps.reachable(engine(ctx).resolver, d) if is_native(d) else []
    if reached:
        out["dependencies"] = [{"workflow.json": x, "layout.json": _project_layout(ctx, x, strict=True)} for x in reached]
    return out


def _project_layout(ctx: AppContext, d: dict[str, Any], strict: bool = False) -> dict[str, Any]:
    lay = _layout(ctx, d["id"])
    if strict and lay.get("revision") not in (None, d["revision"]):
        lay = {}  # the stored layout was drawn for another revision
    return {"workflow": d["id"], "revision": d["revision"], "nodes": dict(lay.get("nodes") or {}),
            **({"data": dict(lay.get("data") or {})} if is_native(d) or lay.get("data") else {}),
            **({k: lay[k] for k in ("calls", "view") if lay.get(k)} if is_native(d) else {})}


@router.get("/workflows/{wf_id}/derived-data")
def derived_data(wf_id: str, revision: int | None = None, as_: str | None = Query(None, alias="as"),
                 ctx: AppContext = Depends(require_auth)):
    """The derived data view of a schema-2 revision (derived2.py): never stored, never executed."""
    library.guard(ctx, as_, wf_id)
    d = load_definition(ctx, wf_id, revision)
    if is_native(d):
        raise bad_request("a native graph stores its data nodes: read them from the definition", "NOT_SCHEMA2")
    reg = engine(ctx).releases.get(str(d.get("registry") or CURRENT_RELEASE))
    if reg is None:
        raise bad_request(f"the registry release {d.get('registry')} is not on this host", "UNKNOWN_RELEASE")
    return {"workflow": wf_id, "revision": d.get("revision"), "registry": reg.release, "data": derived2.derive(d, reg)}


@router.get("/workflows/{wf_id}/export")
def export_workflow(wf_id: str, revision: int | None = None, as_: str | None = Query(None, alias="as"),
                    ctx: AppContext = Depends(require_auth)):
    library.guard(ctx, as_, wf_id)
    p = delegation.reduce_project(ctx, as_, project(ctx, wf_id, revision))
    return {"definition": p["workflow.json"], "layout": p["layout.json"], "project": p}


@router.delete("/workflows/{wf_id}")
def delete_workflow(wf_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    with ctx.db.write() as s:
        callers = sorted({f"{r.wf_id}@{r.revision}" for r in s.scalars(select(WfDefinition).where(
            WfDefinition.wf_id != wf_id, WfDefinition.definition_json.contains(f'"{wf_id}"')))
            if any(c == wf_id for c, _ in deps.calls(json.loads(r.definition_json)))})
        if callers:
            raise conflict("IN_USE", f"{wf_id} is called by {', '.join(callers[:5])}"
                           f"{' …' if len(callers) > 5 else ''}: delete or switch those callers first", callers=callers)
        for r in s.scalars(select(WfDefinition).where(WfDefinition.wf_id == wf_id)):
            s.delete(r)
        for row in (s.get(WfLayout, wf_id), s.get(WfDraft, wf_id)):
            if row is not None:
                s.delete(row)
        native.delete_values(s, wf_id)
        for a in s.scalars(select(WfAdoption).where(WfAdoption.wf_id == wf_id)):
            s.delete(a)  # the receipts name revisions that are gone
    library.store(ctx).forget(wf_id)
    return {"ok": True}  # runs keep their pinned definition (and their own data versions)


# --------------------------------------------------------------------------- runs
class StartIn(BaseModel):
    mode: Literal["fixture", "live"] = "fixture"
    fixture: str | None = Field(None, max_length=64)
    revision: int | None = None
    inputs: dict[str, Any] | None = None  # live runs; for a fixture, replaces its seeded inputs (e.g. another target)
    autopilot: bool = True  # fixtures: the synthetic world merges PRs and delivers its events by itself
    values: dict[str, str] | None = None  # native workflows: run input name → a stored input / example version


@router.post("/workflows/{wf_id}/runs", status_code=201)
async def start_run(wf_id: str, body: StartIn, wait: bool = False, as_: str | None = Query(None, alias="as"),
                    ctx: AppContext = Depends(require_auth_mutating)):
    library.guard(ctx, as_, wf_id)
    library.require(ctx, as_, wf_id, "execution")
    try:
        d = load_definition(ctx, wf_id, body.revision)
    except ApiError:
        draft = load_draft(ctx, wf_id) if not body.revision else None
        if draft is None:
            raise
        raise conflict("DRAFT_ONLY", f"{wf_id} is an unpublished draft: only a saved, valid revision runs",
                       problems=draft["errors"])
    eng = engine(ctx)
    try:
        if is_native(d):
            delegation.refuse_hidden(ctx, as_, d)  # the closure must be callable by the principal that starts it
            return await _start_native(ctx, wf_id, d, body, wait, as_)
        if body.values:
            raise bad_request(f"stored input versions are for native (schema 3 / 4) workflows; {wf_id} is schema "
                              f"{d.get('schemaVersion')}", "NOT_NATIVE")
        if body.mode == "fixture":
            cat = catalogue(body.fixture) if body.fixture else catalogue(release=d.get("registry"))
            name = body.fixture or next((k for k, v in cat.FIXTURES.items() if v["workflow"] == wf_id), None)
            if name is None and d.get("registry") not in (LEGACY_RELEASE, CURRENT_RELEASE):
                # a release that ships no fixture: its handlers run in a bare world with the request's inputs
                rid = bare.start_fixture(eng, ncat.generic(d["registry"]), d, autopilot=body.autopilot, inputs=body.inputs)
            elif cat is ncat or cat is bare or name not in cat.FIXTURES:
                raise bad_request(f"no fixture {body.fixture!r} for {wf_id}", "NO_FIXTURE")
            elif cat.FIXTURES[name]["workflow"] != wf_id:
                raise bad_request(f"the fixture {name} runs {cat.FIXTURES[name]['workflow']}", "WRONG_FIXTURE")
            elif (cat is fx) != (d.get("registry") == LEGACY_RELEASE):
                raise bad_request(f"the fixture {name} is for {LEGACY_RELEASE if cat is fx else CURRENT_RELEASE}, the "
                                  f"definition uses {d.get('registry')}", "WRONG_FIXTURE")
            else:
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


async def _start_native(ctx: AppContext, wf_id: str, d: dict[str, Any], body: StartIn, wait: bool,
                        as_: str | None = None) -> dict[str, Any]:
    """A native run. Its world is a fixture's: the one named, else the first shipped fixture of this workflow, else the
    release's generic world (an authored graph: the inputs are then the request's own, nothing is seeded). The
    release's handlers and scripted model run either way. A live run (`mode: live`) is a release whose tasks need no
    world and whose every Agent leaf binds a live profile (`native/hostmodel.py`); its inputs are the request's own."""
    eng = engine(ctx)
    try:
        inputs = dict(body.inputs or {})
        values: dict[str, str] = {}
        origin = None
        if body.values:
            got, values, origin = native.inputs_from_values(eng, d, body.values)
            inputs |= got
        if body.mode != "fixture":
            if origin == "simulation":
                raise bad_request("a simulation copy never runs live: it stays evidence of what was simulated",
                                  "SIMULATION_NOT_LIVE", problems=[{"path": "values", "code": "simulation_not_live",
                                                                    "message": "a selected input version is a simulation copy"}])
            problems = hostmodel.live_problems(ctx, eng, d)
            if problems:
                raise bad_request(f"{wf_id} cannot run live on this host: {problems[0]['message']}", "FIXTURE_ONLY",
                                  problems=problems)
            if not hostmodel.live_enabled(ctx):
                raise bad_request("live native runs are off on this host ([workflows] live_models = false)",
                                  "LIVE_OFF")
            rid = eng.start(d, inputs, mode="live", adapters=hostmodel.live_adapters(ctx),
                            adapter_spec={"native": hostmodel.ADAPTER}, values=values or None)
            delegation.record_principal(ctx, rid, as_)
            if wait:
                await _drive(ctx, rid)
            else:
                _spawn(ctx, _drive(ctx, rid))
            return run_summary(ctx, rid)
        placed = [f"nodes.{p}" for p, n, _ in walk(d) if inline.is_placed(n)]
        for ref, pin in pin_definitions(eng.resolver, d).items():
            placed.extend(f"definitions.{ref}.nodes.{p}" for p, n, _ in walk(pin["definition"]) if inline.is_placed(n))
        if placed:
            raise bad_request(f"{wf_id} has Agents placed in the workflow: they answer only in a live run (a fixture "
                              f"run never fakes them)", "AGENTS_LIVE_ONLY",
                              problems=[{"path": p, "code": "agent_live_only",
                                         "message": "an Agent placed in the workflow runs live only"} for p in placed])
        # a release this host derived for a published Skill revision runs in the worlds of the release it started from
        shipped = getattr(eng.releases.get(d["registry"]), "base", None) or d["registry"]
        name = body.fixture or next(iter(ncat.for_workflow(wf_id)), None) or ncat.generic(shipped)
        if not ncat.known(name):
            raise bad_request(f"no fixture {name!r} for {wf_id}", "NO_FIXTURE")
        if name in ncat.FIXTURES and ncat.FIXTURES[name]["workflow"] != wf_id:
            raise bad_request(f"the fixture {name} runs {ncat.FIXTURES[name]['workflow']}", "WRONG_FIXTURE")
        if not ncat.serves(name, shipped):
            raise bad_request(f"the fixture {name} is not a world of {d['registry']}", "WRONG_FIXTURE")
        rid = ncat.start_fixture(eng, name, d, autopilot=body.autopilot, inputs={**ncat.inputs_for(name), **inputs},
                                 values=values or None)
    except native.ServiceError as exc:
        raise _svc(exc)
    except DefinitionError as exc:
        raise _problems_error(exc.problems)
    delegation.record_principal(ctx, rid, as_)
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
            "created": iso(r.created_at), "updated": iso(r.updated_at), "finished": iso(r.finished_at),
            "parent": r.parent_id, "root": r.root_id or r.id, "depth": r.depth or 1, "callPath": r.call_path}


def run_summary(ctx: AppContext, rid: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        r = s.get(WfRun, rid)
        if r is None:
            raise not_found("no such run", "NO_RUN")
        return _row(r)


@router.get("/workflows/runs/list")
def list_runs(workflow: str | None = None, limit: int = Query(50, le=500), as_: str | None = Query(None, alias="as"),
              children: bool = False, ctx: AppContext = Depends(require_auth)):
    """The latest runs; a child invocation is listed only with `children` (it is inspected through its root)."""
    hidden = [w for w in library.store(ctx).index()["hidden"] if not library.visible(ctx, w, as_)]
    with ctx.db.read() as s:
        q = select(WfRun).order_by(WfRun.created_at.desc()).limit(limit)
        if not children:
            q = q.where(WfRun.parent_id.is_(None))
        if workflow:
            q = q.where(WfRun.wf_id == workflow)
        if hidden:
            q = q.where(WfRun.wf_id.notin_(hidden))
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
        eng = engine(ctx)
        try:
            return delegation.reduce_run(ctx, rid, as_, native.redact_run(eng, out, native.viewer_of(as_, eng.reg(out["definition"]))))
        except native.ServiceError as exc:
            raise _svc(exc)
    if views2.viewer(as_):
        try:
            reg = engine(ctx).reg(out["definition"])
        except Fail:
            reg = None
        return views2.run_view(reg, out)
    return out


# --------------------------------------------------------------------------- native workflows: the Data editor
@router.get("/workflows/runs/{rid}/invocations")
def get_run_invocations(rid: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The invocation tree of the root of `rid` (a root run and every child invocation, with their full lexical paths,
    their ordered steps and their consumed returns). An invocation of a workflow the principal may not see is an opaque
    reference."""
    eng = engine(ctx)
    with ctx.db.read() as s:
        r = s.get(WfRun, rid)
        if r is None:
            raise not_found("no such run", "NO_RUN")
        root = r.root_id or r.id
    if not library.visible(ctx, eng.load(root).definition.get("id", ""), as_):
        raise not_found("no such run", "NO_RUN")
    return {"root": root, "selected": rid, "tree": calls.tree(eng, root, lambda w: library.visible(ctx, w, as_))}


def _run_viewer(ctx: AppContext, rid: str, as_: str | None) -> str:
    return native.run_viewer(engine(ctx), rid, as_)


@router.get("/workflows/runs/{rid}/data")
def get_run_data(rid: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Every data version of a native run with its lineage, as the (simulated) observer principal may see it."""
    try:
        return delegation.reduce(ctx, rid, as_, native.run_data(engine(ctx), rid, _run_viewer(ctx, rid, as_)))
    except native.ServiceError as exc:
        raise _svc(exc)


@router.get("/workflows/runs/{rid}/replay")
def get_run_replay(rid: str, iteration: int | None = Query(None, ge=0), loop: str | None = Query(None, max_length=64),
                   as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """One iteration of a native run as it was committed (default: the last): each node's state and route, and for
    each input the version that was read, or whether it is pending or was skipped. No newer value is substituted."""
    try:
        return delegation.reduce(ctx, rid, as_, native.replay(engine(ctx), rid, _run_viewer(ctx, rid, as_), iteration, loop))
    except native.ServiceError as exc:
        raise _svc(exc)


@router.get("/workflows/runs/{rid}/artifact")
def get_run_artifact(rid: str, ref: str = Query(..., max_length=200), version: int = Query(..., ge=1),
                     as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The bytes of an artifact the run bound, resolved at use for an authorized principal only."""
    try:
        return native.read_artifact(engine(ctx), rid, ref, version, _run_viewer(ctx, rid, as_))
    except native.ServiceError as exc:
        raise _svc(exc)


@router.get("/workflows/runs/{a}/compare/{b}")
def compare_runs(a: str, b: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Two native runs compared by stable ID: changed pins and bindings, each data node and the first difference."""
    try:
        return delegation.reduce(ctx, b, as_, delegation.reduce(
            ctx, a, as_, native.compare_runs(engine(ctx), a, b, _run_viewer(ctx, a, as_))))
    except native.ServiceError as exc:
        raise _svc(exc)


def _native_def(ctx: AppContext, wf_id: str, revision: int | None = None, d: dict[str, Any] | None = None) -> dict[str, Any]:
    """The saved native definition of `wf_id` (or `d`, an unsaved draft of that workflow), valid."""
    if d is not None:
        if d.get("id") != wf_id:
            raise bad_request("the definition's id is not the workflow's", "ID_MISMATCH")
        if load_draft(ctx, wf_id) is None:
            load_definition(ctx, wf_id)  # an unsaved draft of a workflow this host has (404 otherwise)
    else:
        d = load_definition(ctx, wf_id, revision)
    if not is_native(d):
        raise bad_request(f"{wf_id} is not a native (schema 3 / 4) workflow", "NOT_NATIVE")
    p = validate(d, engine(ctx).releases, engine(ctx).resolver)
    if p.errors:
        raise _problems_error(p.errors)
    return d


def _viewer(ctx: AppContext, d: dict[str, Any], as_: str | None) -> str:
    return native.viewer_of(as_, engine(ctx).reg(d))


def _head(ctx: AppContext, wf_id: str, revision: int | None) -> dict[str, Any]:
    """The latest revision, for a change made on `revision`: a change made on an older one is stale."""
    d = _native_def(ctx, wf_id)
    if revision is not None and revision != d["revision"]:
        raise conflict("STALE_REVISION", f"{wf_id} is at revision {d['revision']}; this change was made on revision "
                                         f"{revision}. Reload, then apply it again.", head=d["revision"], base=revision)
    return d


@router.get("/workflows/{wf_id}/mapping")
def get_mapping(wf_id: str, revision: int | None = None, ctx: AppContext = Depends(require_auth)):
    """Each consumer port: what it is bound to and, when a registered projection serves it, its selection (one
    independent selection per consumer) with the source fields and the row ids it may select."""
    return native.mapping(engine(ctx), _native_def(ctx, wf_id, revision))


class PreviewIn(BaseModel):
    consumer: str = Field(..., max_length=130)
    requiredIds: list[str] | None = None
    include: list[str] | None = None
    value: Any = None  # the source value (default: the stored version `valueId`, else the newest value of that input)
    valueId: str | None = Field(None, max_length=36)
    revision: int | None = None
    definition: dict[str, Any] | None = None  # an unsaved draft


@router.post("/workflows/{wf_id}/preview")
def preview_mapping(wf_id: str, body: PreviewIn, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The actual projected value of a consumer: the server-side projection dispatch runs (nothing is executed)."""
    eng = engine(ctx)
    try:
        d = _native_def(ctx, wf_id, body.revision, body.definition)
        viewer = _viewer(ctx, d, as_)
        value = native.preview_source(eng, d, body.consumer, viewer, body.value, body.valueId)
        return native.preview(eng, d, body.consumer, value, body.requiredIds, body.include, viewer)
    except native.ServiceError as exc:
        raise _svc(exc)


class BindingIn(BaseModel):
    consumer: str = Field(..., max_length=130)
    requiredIds: list[str]
    revision: int | None = None  # the revision the selection was edited on (a stale one is refused)


@router.post("/workflows/{wf_id}/bindings", status_code=201)
def commit_binding(wf_id: str, body: BindingIn, response: Response, ctx: AppContext = Depends(require_auth_mutating)):
    """Commit binding: a new workflow revision whose consumer selection is `requiredIds` (bound to the reviewed release
    that projects exactly that; other consumers keep their selections, earlier runs keep their pins). 201 with the new
    revision; 200 and `created: false` when the consumer already selects exactly that."""
    try:
        d = _head(ctx, wf_id, body.revision)
        nd, change = native.commit_binding(engine(ctx), d, body.consumer, body.requiredIds)
    except native.ServiceError as exc:
        raise _svc(exc)
    if change.get("unchanged"):
        response.status_code = 200
        return {"definition": d, "created": False, "warnings": [], "binding": change}
    return save_definition(ctx, nd, None, "binding", d["revision"]) | {"binding": change}


class ExposeIn(BaseModel):
    source: str = Field(..., max_length=64)  # the data node that holds the collection
    field: str = Field(..., max_length=64)  # its keyed-collection field
    row: str = Field(..., max_length=64)  # the stable row id (never a position)
    consumer: str = Field(..., max_length=130)  # "node.port" (a Loop body node: "loop/node.port")
    revision: int | None = None
    dryRun: bool = False


@router.post("/workflows/{wf_id}/expose", status_code=201)
def expose_row(wf_id: str, body: ExposeIn, response: Response, ctx: AppContext = Depends(require_auth_mutating)):
    """Wire one row of a folded collection to another consumer: a visible registered projection task and its typed
    output are added to the graph (access and types are checked first; no port per row). A new revision, or with
    `dryRun` only the graph it would save."""
    try:
        d = _head(ctx, wf_id, body.revision)
        out = native.expose(engine(ctx), d, body.source, body.field, body.row, body.consumer)
    except native.ServiceError as exc:
        raise _svc(exc)
    if body.dryRun:
        response.status_code = 200
        return {"definition": out["definition"], "created": False, "warnings": [], "added": out["added"]}
    return save_definition(ctx, out["definition"], None, "expose", d["revision"]) | {"added": out["added"]}


@router.get("/workflows/{wf_id}/values")
def get_values(wf_id: str, revision: int | None = None, as_: str | None = Query(None, alias="as"),
               ctx: AppContext = Depends(require_auth)):
    """The versioned inputs and examples of a native workflow (restricted fields as the principal may see them)."""
    try:
        d = _native_def(ctx, wf_id, revision)
        return native.list_values(engine(ctx), d, _viewer(ctx, d, as_))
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
    revision: int | None = None  # the revision whose inputs are meant (default: the latest)


@router.post("/workflows/{wf_id}/values", status_code=201)
def post_value(wf_id: str, body: ValueIn, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth_mutating)):
    """A new immutable version of a run input: an example, an input, a simulation copy of an observed value or a
    correction with its reason. Validated first; nothing partial is stored."""
    eng = engine(ctx)
    try:
        d = _native_def(ctx, wf_id, body.revision)
        viewer = _viewer(ctx, d, as_)
        value, host = body.value, False
        if body.fixture is not None:
            if body.fixture not in ncat.FIXTURES or ncat.FIXTURES[body.fixture]["workflow"] != wf_id:
                raise native.ServiceError("NO_FIXTURE", f"{wf_id} has no fixture {body.fixture!r}")
            got = ncat.inputs_for(body.fixture)
            if body.name not in got:
                raise native.ServiceError("UNKNOWN_INPUT", f"the fixture {body.fixture} has no input {body.name!r}")
            value, host = got[body.name], True  # the host's own shipped synthetic data, stored as it is
        return native.save_value(eng, d, body.name, value, origin=body.origin, viewer=viewer, base=body.base,
                                 reason=body.reason, source_run=body.sourceRun, source_data=body.sourceData, host=host)
    except native.ServiceError as exc:
        raise _svc(exc)


class TypeDraftIn(BaseModel):
    type: str = Field(..., max_length=64)
    draft: Any = None
    revision: int | None = None


@router.post("/workflows/{wf_id}/types/preview")
def preview_type(wf_id: str, body: TypeDraftIn, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Schema draft: the compatibility of a draft record type, the ports a breaking change affects and the saved
    examples it would invalidate. Nothing is adopted (a new type revision is a new reviewed release)."""
    try:
        d = _native_def(ctx, wf_id, body.revision)
        return native.type_draft(engine(ctx), d, body.type, body.draft, _viewer(ctx, d, as_))
    except native.ServiceError as exc:
        raise _svc(exc)


class TypeAdoptIn(BaseModel):
    release: str = Field(..., max_length=100)
    revision: int | None = None


@router.post("/workflows/{wf_id}/types/save", status_code=201)
def save_type(wf_id: str, body: TypeDraftIn, response: Response, ctx: AppContext = Depends(require_auth_mutating)):
    """Save a schema draft: the next revision of the record type, in a new release of the same family (nothing is
    adopted; 200 and `created: false` when that revision was saved before). The reply says whether adopting it
    would be refused and at which ports."""
    try:
        d = _native_def(ctx, wf_id, body.revision)
        eng = engine(ctx)
        reg = eng.reg(d)
        record, changes = typerev.next_record(reg, body.type, body.draft)
        out = library.store(ctx).save_type(eng, reg.release, body.type, record)
        problems = native.release_type_problems(reg, eng.releases[out["release"]], d)
    except native.ServiceError as exc:
        raise _svc(exc)
    if not out["created"]:
        response.status_code = 200
    return {**out, "type": body.type, "typeRevision": record["revision"], "changes": changes,
            "compatible": not problems, "problems": problems}


@router.post("/workflows/{wf_id}/types/adopt", status_code=201)
def adopt_type(wf_id: str, body: TypeAdoptIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Adopt a saved type revision: a new revision bound to its release; 409 INCOMPATIBLE_RELEASE naming every
    affected port when a type the graph uses changes incompatibly (nothing is stored; prior callers stay pinned)."""
    try:
        d = _head(ctx, wf_id, body.revision)
        nd = typerev.adopt(engine(ctx), d, body.release)
    except native.ServiceError as exc:
        raise _svc(exc)
    return save_definition(ctx, nd, None, "type", d["revision"])


@router.get("/workflows/runs/{rid}/traces")
def get_traces(rid: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The raw assembled inputs and replies of each agent invocation (private; test instrumentation and debugging).
    Of a native run: as the observer principal may see them."""
    with ctx.db.read() as s:
        run = s.get(WfRun, rid)
        if run is None:
            raise not_found("no such run", "NO_RUN")
        d = json.loads(run.definition_json)
        library.require(ctx, as_, run.wf_id, "audit")
        rows = s.execute(select(WfTrace, WfInvocation).join(WfInvocation, WfInvocation.id == WfTrace.invocation_id)
                         .where(WfTrace.run_id == rid).order_by(WfInvocation.created_at)).all()
        traces = [{"invocation": i.id, "role": i.role, "node": i.node, "iteration": i.iteration,
                   "requests": _j(t.request_json), "replies": _j(t.replies_json)} for t, i in rows]
    if is_native(d):
        eng = engine(ctx)
        try:
            viewer = native.viewer_of(as_, eng.reg(d))
            return delegation.reduce(ctx, rid, as_, {"traces": native.redact_traces(eng, d, traces, viewer), "viewer": viewer})
        except native.ServiceError as exc:
            raise _svc(exc)
    if views2.viewer(as_):
        return views2.traces_view(traces)
    return {"traces": traces}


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
