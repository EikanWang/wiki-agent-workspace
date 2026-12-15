"""The reused WAW workflow engine on one Studio store.

A store file holds both ledgers: the Studio tables (its own ledger, `store.py`) and the engine's `wf_*` tables (WAW's
Alembic head, `db.Database.migrate`). One `Host` per store opens the file through WAW's `Database` and runs every
Studio run on `workflows.engine.Engine` with the native schema-4 runtime. Studio adds only what the engine has no
notion of, through the engine's own extension points:

- releases: every launched workflow revision is realised as a `NativeRegistry` (`release.py`) and registered in
  `Engine.releases`; a restart rebuilds the same releases from `release_build` (the closure is immutable);
- the resolver: the realised child definitions of those releases (no `wf_definitions` rows are written);
- the model adapter: one contextual adapter for every Studio profile, which runs the store's local provider
  implementation and records each dispatch attempt and its usage observations (`dispatch_record`,
  `usage_observation`) next to the engine's own `wf_invocations` / `wf_traces`;
- `Engine.hold`: debug gates (`runs.hold`).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from ..db import Database
from ..workflows.adapters import Adapters, TransientError
from ..workflows.engine import Engine
from ..workflows.native.registry import NativeRegistry, Rejected
from ..workflows.native.types import BUILTIN
from . import impls, release, service
from .release import canonical, digest_of
from .store import packages_root

EMPTY = "studio-empty@1"
MAX_CALL_DEPTH = 8


class LocalModel:
    """The model adapter of every Studio profile (`studio-local`): the provider implementation the profile's
    descriptor names, called with the pinned Skill's front matter, the leaf's input data and the profile settings.
    Deterministic test faults come from the settings (`transientFailures`: the first N calls of an operation fail
    transiently; `permanentFailure`: every call fails and is never retried)."""

    contextual = True

    def __init__(self, host: "Host"):
        self.host = host

    async def invoke(self, request: dict[str, Any], tools: Any, context: Any) -> dict[str, Any]:
        hc = context
        reg: NativeRegistry = hc.registry
        role = hc.handler.role
        prof = reg.model_profile(role.model)
        settings = dict(prof.get("settings") or {})
        pdesc = (reg.metadata.get("providers") or {}).get(prof.get("provider"))
        attempt = int(hc.op_attempt or hc.run.attempt or 1)
        root = hc.run.root or hc.run.id
        t0 = time.time()
        state, error, reply, data = "succeeded", None, None, request.get("data") or {}
        inst = None
        try:
            impls.load()
            if pdesc is None or pdesc.get("impl") not in impls.PROVIDERS:
                state = "permanent"
                raise Rejected("provider_unavailable", f"{prof.get('provider')} has no registered implementation",
                               [{"path": "model.provider", "code": "provider_unavailable"}])
            inst = impls.PROVIDERS[pdesc["impl"]]()
            text, _ = reg.packages.load(request["skill"]["ref"], request["skill"]["digest"])
            meta = service.meta_of_text(text)
            transient = self.host.session.read(_transient_count, hc.op_id)
            if settings.get("permanentFailure"):
                state = "permanent"
                raise Rejected("provider_failed", "the provider failed permanently (permanentFailure)",
                               [{"path": "model.settings.permanentFailure", "code": "provider_failed"}])
            injected = max([int(settings.get("transientFailures") or 0)] +
                           [int(f.get("transient") or 0) for f in self.host.faults if _fault_at(f, hc.run)])
            if transient < injected:
                state = "transient"
                raise TransientError(f"the provider failed transiently (call {transient + 1} of {injected} injected)")
            try:
                outcome, values = inst.answer(meta, data, settings)
            except Rejected:
                state = "invalid"
                raise
            reply = {"outcome": outcome, "data": values}
            return reply
        except Rejected as exc:
            error = f"{exc.code}: {exc}"
            raise
        except TransientError as exc:
            error = str(exc)
            raise
        finally:
            t1 = time.time()
            self.host.session.write(_record_dispatch, {
                "run": root, "op": hc.op_id, "attempt": attempt, "provider": prof.get("provider") or "",
                "model": role.model, "state": state, "error": error, "t0": t0, "t1": t1, "data": data,
                "usage": inst.usage(request, reply) if inst is not None and hasattr(inst, "usage") and reply else
                [{"metric": m, "report": "absent", "value": None, "unit": "token"}
                 for m in getattr(inst, "reports", ())] if inst is not None else [],
                "source": pdesc.get("ref") if pdesc else "", "mode": settings.get("usageMode")})


def _fault_at(f: dict[str, Any], run: Any) -> bool:
    from .runs import author_path

    site = f"{run.loop}/{run.node}" if run.loop else str(run.node)
    return f.get("site", site) == site and f.get("call", author_path(run.call_path)) == author_path(run.call_path)


def _transient_count(db, op_id: str) -> int:
    return db.execute("SELECT count(*) FROM dispatch_record WHERE op_id=? AND state='transient'", (op_id,)).fetchone()[0]


def _record_dispatch(db, r: dict[str, Any]) -> None:
    calls = db.execute("SELECT count(*) FROM dispatch_record WHERE op_id=? AND attempt_no=?",
                       (r["op"], r["attempt"])).fetchone()[0]
    aid = "da_" + service.new_id()[:16]
    seq = service.tick(db)
    db.execute("INSERT INTO dispatch_record(attempt_id,run_id,op_id,attempt_no,call_no,provider,model_ref,state,error,"
               "started_at,ended_at,duration_ms,inputs_digest,recorded_seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (aid, r["run"], r["op"], r["attempt"], calls + 1, r["provider"], r["model"], r["state"], r["error"],
                r["t0"], r["t1"], max(0, int((r["t1"] - r["t0"]) * 1000)), digest_of(r["data"]), seq))
    for i, o in enumerate(shape_usage(r["usage"], r.get("mode"))):
        db.execute("INSERT INTO usage_observation(obs_id,attempt_id,run_id,metric,report,value,unit,source,report_id,"
                   "recorded_seq) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("uo_" + service.new_id()[:16], aid, r["run"], o["metric"], o["report"], o.get("value"), o["unit"],
                    r["source"], o.get("reportId") or f"r{i}", seq))


def shape_usage(obs: list[dict[str, Any]], mode: Any) -> list[dict[str, Any]]:
    """The provider's usage reports as the provider profile delivers them (`usageMode`, a test setting): `final`
    (default), `cumulative` (the final value reported in two cumulative steps), `absent` (no value) or `partial`
    (the output metric absent)."""
    out: list[dict[str, Any]] = []
    for o in obs:
        if mode == "absent" or (mode == "partial" and o["metric"] == "output_tokens"):
            out.append({**o, "report": "absent", "value": None})
        elif mode == "cumulative" and o.get("value") is not None:
            half = o["value"] // 2
            out += [{**o, "report": "cumulative", "value": half, "reportId": f"{o['metric']}.1"},
                    {**o, "report": "cumulative", "value": o["value"], "reportId": f"{o['metric']}.2"}]
        else:
            out.append(o)
    return out


class IsolatedSink:
    """The only write target of Studio capabilities (`effect: write`, `sink: isolated`): a table of the store. A
    write is keyed by the engine's durable intent key, so a retried or recovered operation finds its earlier write
    instead of repeating it (`NativeContext.effect`)."""

    def __init__(self, host: "Host"):
        self.host = host

    async def write(self, run_id: str, key: str, tool: str, body: dict[str, Any]) -> dict[str, Any]:
        def put(db):
            row = db.execute("SELECT effect_id FROM effect_sink WHERE intent_key=?", (key,)).fetchone()
            if row is None:
                eid = "ef_" + service.new_id()[:16]
                db.execute("INSERT INTO effect_sink(effect_id,run_id,tool,intent_key,body,seq) VALUES(?,?,?,?,?,?)",
                           (eid, run_id, tool, key, canonical(body), service.tick(db)))
                return eid
            return row[0]
        return {"effect": self.host.session.write(put)}

    async def find(self, key: str) -> dict[str, Any] | None:
        row = self.host.session.read(lambda db: db.execute("SELECT effect_id FROM effect_sink WHERE intent_key=?",
                                                           (key,)).fetchone())
        return {"effect": row[0]} if row else None

    def records(self, run_ids: list[str]) -> list[dict[str, Any]]:
        q = ",".join("?" * len(run_ids))
        return self.host.session.read(lambda db: [
            {"effect": r["effect_id"], "run": r["run_id"], "tool": r["tool"], "key": r["intent_key"],
             "body": json.loads(r["body"])}
            for r in db.execute(f"SELECT * FROM effect_sink WHERE run_id IN ({q}) ORDER BY seq", run_ids)]) if run_ids else []


class World:
    """`Adapters.world` of a Studio run: what capability implementations may reach (the isolated sink)."""

    def __init__(self, host: "Host"):
        self.sink = IsolatedSink(host)


class Host:
    """The engine of one store (one per store file and process)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.db = Database(self.path)
        self.session = service.Session(self.path, self.db.write_lock)
        empty = NativeRegistry(EMPTY, dict(BUILTIN), mode="fixture", family=release.FAMILY)
        self.definitions: dict[str, dict[str, Any]] = {}
        self.origins: dict[str, dict[str, Any]] = {}  # realised id → the authored {id, revision, rev} it realises
        self.engine = Engine(self.db, releases={EMPTY: empty}, adapters_factory=self._adapters,
                             policy={"maxCallDepth": MAX_CALL_DEPTH})
        self.engine.resolver = self._resolve
        self.model = LocalModel(self)
        self.world = World(self)
        from . import runs

        self.hold_fn: Any = runs.hold
        self.stepping: dict[str, tuple[str, int]] = {}  # root run → the checkpoint a `step` command left
        self.faults: list[dict[str, Any]] = []  # test-only fault hook: {site?, call?, transient: n}
        self.swept: dict[str, int] = {}  # run → the last transition its after-phase rules were evaluated on
        self.engine.hold = lambda run: bool(self.hold_fn and self.hold_fn(self, run))
        self._lock = threading.RLock()
        for rel, root in self.session.read(lambda db: [(r[0], r[1]) for r in db.execute(
                "SELECT release, root_rev FROM release_build ORDER BY created_seq")]):
            self.ensure_release(root)

    def _adapters(self, row: Any) -> Adapters:
        return self.adapters()

    def adapters(self) -> Adapters:
        return Adapters(mode="fixture", model=self.model, label="studio local", world=self.world)

    def _resolve(self, wf_id: str, revision: int) -> dict[str, Any] | None:
        return self.definitions.get(wf_id) if revision == 1 else None

    def ensure_release(self, rev_id: str) -> tuple[str, str]:
        """Realise the workflow revision `rev_id` (registering its release once); (release, realised root id)."""
        with self._lock:
            cl, reg = self.session.read(_closure_and_build, rev_id, self.path)
            if reg.release not in self.engine.releases:
                for rid in cl.workflows:
                    d = release.realised_definition(cl, rid, reg.release)
                    self.definitions[d["id"]] = d
                    w = cl.workflows[rid]
                    self.origins[d["id"]] = {"id": w["def_id"], "revision": w["number"], "rev": rid}
                self.engine.releases[reg.release] = reg
            elif self.engine.releases[reg.release].digest != reg.digest:
                raise RuntimeError(f"{reg.release} was realised with other content on this host")
            root = release.realised_id(rev_id, reg.release)
            self.session.write(_record_release, cl, reg, rev_id)
            return reg.release, root

    def definition(self, wf_id: str) -> dict[str, Any]:
        return self.definitions[wf_id]

    def close(self) -> None:
        self.db.engine.dispose()


def _closure_and_build(db, rev_id: str, path: Path):
    row = release._rev(db, rev_id)
    cl = release.collect(db, row["kind"], json.loads(row["body"]), release._pins(db, rev_id), rev_id)
    cl.workflows[rev_id].update(def_id=row["def_id"], number=row["number"])
    if cl.problems:
        raise release.RealiseError(cl.problems)
    reg = release.build(cl, packages_root(path), service.reader(db))
    return cl, reg


def _record_release(db, cl: release.Closure, reg: NativeRegistry, rev_id: str) -> None:
    if db.execute("SELECT 1 FROM release_build WHERE release=?", (reg.release,)).fetchone():
        return
    row = release._rev(db, rev_id)
    seq = service.tick(db)
    db.execute("INSERT INTO release_build(release,project_id,root_rev,manifest_digest,closure,created_seq) "
               "VALUES(?,?,?,?,?,?)", (reg.release, row["project_id"], rev_id, reg.digest, canonical(cl.identity()), seq))
    for rid in cl.workflows:
        db.execute("INSERT OR IGNORE INTO realised_definition(wf_id,release,rev_id) VALUES(?,?,?)",
                   (release.realised_id(rid, reg.release), reg.release, rid))


_HOSTS: dict[str, Host] = {}
_GUARD = threading.Lock()


def host_for(path: Path) -> Host:
    key = str(Path(path).resolve())
    with _GUARD:
        h = _HOSTS.get(key)
        if h is None:
            h = _HOSTS[key] = Host(Path(path))
        return h


def forget(path: Path) -> None:
    """Drop the host of a store (after a reset, or a test's temporary store)."""
    with _GUARD:
        h = _HOSTS.pop(str(Path(path).resolve()), None)
    if h is not None:
        h.close()


def open_hosts() -> list[Host]:
    with _GUARD:
        return list(_HOSTS.values())
