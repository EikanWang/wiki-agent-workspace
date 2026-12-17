"""Validate & Improve adapter of a standalone versioned workflow (`{"kind": "workflow", "wfId"}`, `/workflows`).

The definition is the workflow's latest saved revision. A case runs in a synthetic world only, on an engine of its
own over a temporary database (`ScratchEngine`): the releases and stored definitions are the app's (read only), the
run and everything it records are deleted with the database, so a case never appears in the user's run list.

- `{"mode": "fixture", "fixture": "<name>", "inputs"?}`: a shipped fixture of the workflow (its seeded inputs, the
  given ones replacing them), run on autopilot, like the Workflows page does;
- `{"mode": "native", "inputs": {...}}`: a native (schema 3 / 4) graph in its release's generic world with exactly
  the given inputs (a schema-2 workflow whose release ships no fixture runs the same way in a bare world);
- `{"mode": "live"}` is refused (`400 effects_not_isolated`): live runs have real external effects.

Either way the run's data is synthetic (`synthetic: true`). A native workflow with Agents placed in the graph cannot
be executed (they answer only live). Apply saves the definition as the next revision with `baseRevision` checked.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select

from . import improve_targets as it
from .db import Database
from .errors import ApiError
from .models import WfDefinition, WfDraft, WfInvocation, WfRun

NATIVE_NOTE = ("Cases run in the workflow's synthetic world (its fixtures, or its release's generic world with the "
               "case's inputs): the scripted model and handlers of its release, never a live system.")
FIXTURE_NOTE = "Cases run one of the workflow's shipped fixtures (synthetic data) on autopilot."
COPY_NOTE = "Each case runs on a temporary engine database; its run is not kept and never changes the workflow."
FIXTURE_LIST = 12


def normalise(ref: dict[str, Any]) -> dict[str, Any]:
    from .workflows.definition import WF_ID_RE

    v = ref.get("wfId")
    if not (isinstance(v, str) and WF_ID_RE.fullmatch(v)):
        raise it.bad_ref("a workflow ref names its wfId")
    return {"kind": "workflow", "wfId": v}


def _routes():
    from .workflows import routes

    return routes


def _canon(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if k != "revision"}


def _latest_row(s: Any, wf_id: str) -> Any:
    return s.scalar(select(WfDefinition).where(WfDefinition.wf_id == wf_id)
                    .order_by(WfDefinition.revision.desc()).limit(1))


def current_from(last: Any, draft: Any) -> dict[str, Any]:
    """`current` from the latest revision row and the draft row (read in the caller's transaction). The digest is
    of the definition `snapshot` returns, as stored (the engine digests that same body)."""
    d = json.loads(last.definition_json) if last is not None else None
    dd = json.loads(draft.definition_json) if draft is not None else None
    pending = dd is not None and (d is None or _canon(dd) != _canon(d))
    if d is None:
        cur = {"version": None, "digest": None, "label": "no revision" if dd is not None else "deleted",
               "draftPending": pending}
    else:
        cur = {"version": str(last.revision), "digest": it.digest(d), "label": f"revision {last.revision}",
               "draftPending": pending}
    if pending:
        cur["draftToken"] = draft.token
    return cur


def current_of(ctx: Any, wf_id: str) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    """(current, the latest revision's definition, the unpublished draft's definition)."""
    with ctx.db.read() as s:
        last, draft = _latest_row(s, wf_id), s.get(WfDraft, wf_id)
        return (current_from(last, draft), json.loads(last.definition_json) if last is not None else None,
                json.loads(draft.definition_json) if draft is not None else None)


def _placed(ctx: Any, d: dict[str, Any]) -> list[str]:
    from .workflows.native import inline
    from .workflows.native.grammar import walk
    from .workflows.native.runtime import pin_definitions

    out = [f"nodes.{p}" for p, n, _ in walk(d) if inline.is_placed(n)]
    try:
        pins = pin_definitions(_routes().engine(ctx).resolver, d)
    except Exception:  # a call that does not resolve: validation says so
        pins = {}
    for ref, pin in pins.items():
        out.extend(f"definitions.{ref}.nodes.{p}" for p, n, _ in walk(pin["definition"]) if inline.is_placed(n))
    return out


def _fixtures(ctx: Any, wf_id: str, d: dict[str, Any]) -> list[str]:
    r = _routes()
    if r.is_native(d):
        return list(r.ncat.for_workflow(wf_id))
    cat = r.catalogue(release=d.get("registry"))
    if cat is r.ncat or cat is r.bare:
        return []
    return [k for k, v in cat.FIXTURES.items() if v["workflow"] == wf_id]


def _bare(d: dict[str, Any]) -> bool:
    """A schema-2 workflow whose release ships no fixture: it runs in a bare world with the case's inputs."""
    r = _routes()
    return not r.is_native(d) and d.get("registry") not in (r.LEGACY_RELEASE, r.CURRENT_RELEASE)


def execution_of(ctx: Any, wf_id: str, d: dict[str, Any] | None) -> dict[str, Any]:
    r = _routes()
    if d is None:
        return {"available": False, "kind": "workflow-fixture", "reason": "the workflow has no saved revision",
                "notes": [], "fixtures": []}
    native = r.is_native(d)
    names = _fixtures(ctx, wf_id, d)
    out: dict[str, Any] = {"available": True, "kind": "workflow-native" if native else "workflow-fixture",
                           "reason": None, "notes": [NATIVE_NOTE if native else FIXTURE_NOTE, COPY_NOTE,
                                                     "Live runs are not used: a live case is refused."],
                           "fixtures": names}
    if native:
        placed = _placed(ctx, d)
        if placed:
            out.update(available=False, reason="the workflow has Agents placed in the graph; they answer only in a "
                                               "live run, which has external effects, so its cases are not executed")
        modes = "fixture (" + ", ".join(names[:FIXTURE_LIST]) + ") or native" if names else "native"
        out["notes"].append(f"Case modes: {modes}.")
    elif _bare(d):
        out["notes"].append("Its release ships no fixture: a case runs its handlers in a bare world with the case's "
                            "inputs (mode native).")
    elif not names:
        out.update(available=False, reason="no fixture of this workflow is shipped; it can only run live")
    else:
        out["notes"].append("Case mode: fixture (" + ", ".join(names[:FIXTURE_LIST])
                            + (", …" if len(names) > FIXTURE_LIST else "") + ").")
    return out


# ====================================================================== snapshot / validate / apply
def snapshot(ctx: Any, ref: dict[str, Any], token: str | None, access: str) -> dict[str, Any]:
    cur, d, draft = current_of(ctx, ref["wfId"])
    title = (d or draft or {}).get("title") or _routes().TEMPLATE_TITLES.get(ref["wfId"]) or ref["wfId"]
    return {"title": title, "exists": d is not None or draft is not None, "current": cur,
            "execution": execution_of(ctx, ref["wfId"], d), "definition": d if d is not None else draft}


def _with_id(ref: dict[str, Any], definition: dict[str, Any], head: int) -> dict[str, Any]:
    return dict(definition, id=ref["wfId"], revision=head + 1)


def checked(ctx: Any, ref: dict[str, Any], definition: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    """The definition as a save would store it (id, next revision, schema 1 resolved) and the save's own problems
    (`routes.check_definition`: validation and release compatibility with the latest revision)."""
    r = _routes()
    with ctx.db.read() as s:
        last = _latest_row(s, ref["wfId"])
        d = _with_id(ref, definition, last.revision if last is not None else 0)
        return r.check_definition(ctx, d, last)


def validate(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any) -> list[dict[str, Any]]:
    if not isinstance(definition, dict):
        return [it.diag("error", "", "a workflow definition is an object")]
    out = []
    if definition.get("id") not in (None, ref["wfId"]):
        out.append(it.diag("error", "id", f"the definition's id must stay {ref['wfId']}"))
    r = _routes()
    try:
        d, p = checked(ctx, ref, definition)
    except Exception as exc:  # a malformed body the validator does not survive
        return out + [it.diag("error", "", f"the definition cannot be read: {exc}")]
    out += [it.diag("error", x.get("path"), x.get("message")) for x in p.errors]
    out += [it.diag("warning", x.get("path"), x.get("message")) for x in p.warnings]
    if not p.errors and r.is_native(d) and _placed(ctx, d):
        out.append(it.diag("warning", "nodes", "Agents placed in the graph answer only live: the cases of this "
                                               "definition cannot be executed"))
    return out


def apply(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any, base: dict[str, Any],
          overwrite_draft: Any, note: str | None) -> dict[str, Any]:
    if not isinstance(definition, dict) or definition.get("id") not in (None, ref["wfId"]):
        raise ApiError(400, "invalid_definition", f"the definition must be an object whose id is {ref['wfId']}")
    cur, d, _ = current_of(ctx, ref["wfId"])
    if d is None:
        raise ApiError(404, "target_missing", f"the workflow {ref['wfId']} has no saved revision")
    it.check_base(cur, base, overwrite_draft)  # fast refusal; checked again in the save's transaction
    head = int(cur["version"])

    def guard(draft: Any, last: Any) -> None:  # in save_definition's write transaction, before anything is written
        now = current_from(last, draft)
        if last is None:
            raise ApiError(404, "target_missing", f"the workflow {ref['wfId']} has no saved revision")
        it.check_base(now, base, overwrite_draft)

    try:
        _routes().save_definition(ctx, _with_id(ref, definition, head), None, "improve", base_revision=head,
                                  draft_guard=guard)
    except ApiError as exc:
        if exc.code == "STALE_REVISION":
            raise it.stale(current_of(ctx, ref["wfId"])[0]) from None
        if exc.code == "INVALID_DEFINITION":
            probs = (exc.details or {}).get("problems") or []
            raise ApiError(400, "invalid_definition", exc.message,
                           {"diagnostics": [it.diag("error", p.get("path"), p.get("message")) for p in probs]}) from None
        raise
    return current_of(ctx, ref["wfId"])[0]


# ====================================================================== import a run
def import_run(ctx: Any, ref: dict[str, Any], token: str | None, run_id: str) -> dict[str, Any]:
    r = _routes()
    with ctx.db.read() as s:
        row = s.get(WfRun, run_id)
        if row is None or row.wf_id != ref["wfId"] or row.parent_id is not None:
            raise ApiError(404, "run_not_found", "no run of this workflow has that id", location="fromRun")
        inputs = json.loads(row.inputs_json or "{}")
        d = json.loads(row.definition_json)
        observed = {"status": row.status, "exitReason": row.exit_reason, "error": row.error,
                    "output": json.loads(row.output_json) if row.output_json else None, "mode": row.mode,
                    "fixture": row.fixture, "revision": row.revision, "label": f"revision {row.revision}"}
    notes = ""
    if row.mode == "fixture" and row.fixture and not row.fixture.startswith(r.ncat.GENERIC) and \
            r.catalogue(row.fixture) is not r.bare:
        case = {"mode": "fixture", "fixture": row.fixture, "inputs": inputs}
    elif r.is_native(d) or _bare(d):
        case = {"mode": "native", "inputs": inputs}
        if row.mode == "live":
            notes = "Imported from a live run: the case runs its inputs in the release's synthetic world."
    else:
        raise ApiError(400, "run_not_importable", "a live run of a workflow that runs only with its fixtures cannot be "
                       "a case (its inputs need a live system)", location="fromRun")
    return it.case_draft(f"Run {run_id[:8]} (revision {row.revision})", case, run_id, observed, notes)


# ====================================================================== execute
def check_case_input(case_input: Any) -> None:
    if not isinstance(case_input, dict):
        raise ApiError(400, "invalid_case_input", "a workflow case input is an object with a mode", location="input")
    mode = case_input.get("mode")
    if mode == "live":
        raise ApiError(400, "effects_not_isolated", "a live run has real external effects: a case runs in a fixture "
                       "or a native synthetic world only", location="input.mode")
    if mode not in ("fixture", "native"):
        raise ApiError(400, "invalid_case_input", "mode is fixture or native", location="input.mode")
    if mode == "fixture" and case_input.get("fixture") is not None and not isinstance(case_input["fixture"], str):
        raise ApiError(400, "invalid_case_input", "fixture names a fixture", location="input.fixture")
    if not isinstance(case_input.get("inputs") or {}, dict):
        raise ApiError(400, "invalid_case_input", "inputs maps run inputs to values", location="input.inputs")


_TEMPLATE: dict[str, Any] = {}
_TEMPLATE_LOCK = threading.Lock()


def _template_db() -> Path:
    """An empty, migrated engine database, made once per process; each case copies it."""
    with _TEMPLATE_LOCK:
        p = _TEMPLATE.get("path")
        if p is not None and Path(p).is_file():
            return Path(p)
        folder = Path(tempfile.mkdtemp(prefix="waw-improve-wf-"))
        path = folder / "template.sqlite3"
        db = Database(path)
        db.migrate()
        with db.engine.connect() as c:
            c.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        db.engine.dispose()
        _TEMPLATE["path"] = path
        return path


class ScratchEngine:
    """An engine over a temporary copy of an empty database, with the app engine's releases, stored definitions
    (read only) and call policy."""

    def __init__(self, ctx: Any):
        from .workflows.engine import Engine

        r = _routes()
        main = r.engine(ctx)
        self.dir = Path(tempfile.mkdtemp(prefix="waw-improve-"))
        self.db: Database | None = None
        try:
            path = self.dir / "engine.sqlite3"
            src = sqlite3.connect(_template_db())
            try:
                dst = sqlite3.connect(path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            self.db = Database(path)
            self.engine = Engine(self.db, adapters_factory=lambda row: r.adapters_for_row(ctx, row),
                                 releases=main.releases)
            self.engine.resolver = main.resolver
            if hasattr(main, "may_call"):
                self.engine.may_call = main.may_call  # type: ignore[attr-defined]
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            if self.db is not None:
                self.db.engine.dispose()
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)


def _start(ctx: Any, eng: Any, wf_id: str, d: dict[str, Any], case: dict[str, Any]) -> str:
    """Start the case run (as `routes.start_run` would in fixture mode); ApiError when it cannot."""
    r = _routes()
    mode, fixture = case["mode"], case.get("fixture")
    inputs = dict(case.get("inputs") or {})
    try:
        if r.is_native(d):
            placed = _placed(ctx, d)
            if placed:
                raise ApiError(400, "agents_live_only", f"Agents placed in the workflow ({placed[0]}) answer only live")
            shipped = getattr(eng.releases.get(d["registry"]), "base", None) or d["registry"]
            if mode == "fixture":
                name = fixture or next(iter(r.ncat.for_workflow(wf_id)), None)
                if name is None:
                    raise ApiError(400, "no_fixture", f"{wf_id} ships no fixture: use mode native")
            else:
                name = r.ncat.generic(shipped)
            if not r.ncat.known(name):
                raise ApiError(400, "no_fixture", f"no fixture {name!r} for {wf_id}")
            if name in r.ncat.FIXTURES and r.ncat.FIXTURES[name]["workflow"] != wf_id:
                raise ApiError(400, "wrong_fixture", f"the fixture {name} runs {r.ncat.FIXTURES[name]['workflow']}")
            if not r.ncat.serves(name, shipped):
                raise ApiError(400, "wrong_fixture", f"the fixture {name} is not a world of {d['registry']}")
            seeded = r.ncat.inputs_for(name) if mode == "fixture" else {}
            return r.ncat.start_fixture(eng, name, d, autopilot=True, inputs={**seeded, **inputs})
        if _bare(d) and not _fixtures(ctx, wf_id, d):
            return r.bare.start_fixture(eng, r.ncat.generic(d["registry"]), d, autopilot=True, inputs=inputs)
        if mode != "fixture":
            raise ApiError(400, "no_native_world", f"{wf_id} runs with its shipped fixtures only: use mode fixture")
        cat = r.catalogue(fixture) if fixture else r.catalogue(release=d.get("registry"))
        name = fixture or next((k for k, v in cat.FIXTURES.items() if v["workflow"] == wf_id), None)
        if name is None or cat is r.ncat or cat is r.bare or name not in cat.FIXTURES:
            raise ApiError(400, "no_fixture", f"no fixture {fixture!r} for {wf_id}")
        if cat.FIXTURES[name]["workflow"] != wf_id:
            raise ApiError(400, "wrong_fixture", f"the fixture {name} runs {cat.FIXTURES[name]['workflow']}")
        if (cat is r.fx) != (d.get("registry") == r.LEGACY_RELEASE):
            raise ApiError(400, "wrong_fixture", f"the fixture {name} is not for {d.get('registry')}")
        return cat.start_fixture(eng, name, d, autopilot=True, inputs={**cat.inputs_for(name), **inputs})
    except r.DefinitionError as exc:
        raise ApiError(400, "invalid_definition", "the definition does not run: " + "; ".join(
            f"{p.get('path')}: {p.get('message')}" for p in exc.problems[:3])) from None
    except r.native.ServiceError as exc:
        raise ApiError(exc.status, str(exc.code).lower(), str(exc)) from None
    except ValueError as exc:
        raise ApiError(400, "bad_run", str(exc)) from None


async def _drive(eng: Any, rid: str) -> str:
    from .workflows import fixtures as fx

    with eng.db.read() as s:
        row = s.get(WfRun, rid)
        auto = bool(row and row.mode == "fixture" and row.autopilot)
    return await (fx.autopilot_drive(eng, rid) if auto else eng.drive(rid))


def _view(eng: Any, rid: str) -> tuple[Any, list[str], int]:
    with eng.db.read() as s:
        tree = list(s.scalars(select(WfRun).where(or_(WfRun.id == rid, WfRun.root_id == rid))))
        root = next(r for r in tree if r.id == rid)
        calls = s.scalar(select(func.count()).select_from(WfInvocation)
                         .where(WfInvocation.run_id.in_([r.id for r in tree]))) or 0
        errors = []
        for r in sorted(tree, key=lambda r: r.depth or 1):
            if r.error or r.status in ("failed", "blocked"):
                errors.append(f"{r.node or r.wf_id}: {r.error or r.status}"
                              + (f" ({r.error_code})" if r.error_code else ""))
        return ({"status": root.status, "exit": root.exit_reason,
                 "output": json.loads(root.output_json) if root.output_json else None,
                 "synthetic": root.mode == "fixture", "fixture": root.fixture}, errors, int(calls))


async def execute(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any,
                  case_input: Any) -> dict[str, Any]:
    t0 = time.monotonic()
    check_case_input(case_input)
    _, d0, _ = current_of(ctx, ref["wfId"])
    kind = "workflow-native" if isinstance(definition, dict) and _routes().is_native(definition) else "workflow-fixture"
    if d0 is None:
        return it.case_result(kind, error="the workflow has no saved revision", seconds=time.monotonic() - t0)
    if not isinstance(definition, dict) or definition.get("id") not in (None, ref["wfId"]):
        return it.case_result(kind, error=f"the definition must be an object whose id is {ref['wfId']}",
                              seconds=time.monotonic() - t0)
    try:
        d, p = await asyncio.to_thread(checked, ctx, ref, definition)
    except Exception as exc:
        return it.case_result(kind, error=f"the definition cannot be read: {exc}", seconds=time.monotonic() - t0)
    if p.errors:
        return it.case_result(kind, error="the definition is not valid: " + "; ".join(
            f"{x.get('path')}: {x.get('message')}" for x in p.errors[:3]), seconds=time.monotonic() - t0)
    se = await it.construct(ScratchEngine, ctx)
    try:
        try:
            rid = await asyncio.to_thread(_start, ctx, se.engine, ref["wfId"], d, case_input)
        except ApiError as exc:
            return it.case_result(kind, error=f"the case could not be started: {exc.message}",
                                  seconds=time.monotonic() - t0)
        timed_out = False
        try:
            await asyncio.wait_for(_drive(se.engine, rid), it.CASE_SECONDS)
        except asyncio.TimeoutError:
            timed_out = True
        v, errors, calls = await asyncio.to_thread(_view, se.engine, rid)
        error = f"the case run did not finish within {int(it.CASE_SECONDS)} s" if timed_out else None
        if v["status"] == "waiting" and not timed_out:
            errors.append("the run waits for an event its synthetic world does not deliver")
        return it.case_result(kind, run_id=None, scratchRun=rid, fixture=v["fixture"], status=v["status"],
                              seconds=time.monotonic() - t0, error=error, synthetic=v["synthetic"],
                              output=v["output"], calls=calls, tokens=None, exit=v["exit"], errors=errors)
    finally:
        await asyncio.to_thread(se.close)
