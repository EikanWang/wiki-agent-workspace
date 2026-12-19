"""The durable executor: one interpreter for every workflow definition.

A run is a row of `wf_runs` holding its pinned definition, inputs, position (loop, node, iteration, attempt), scoped
state and a `version`. Each step runs the active node's handler, checks the result against the registry (a declared
outcome; updates only to the handler's declared, typed fields), and commits the state patch, the route, the
transition log entry, the operation's completion and its artifacts in one transaction that is conditional on the
version it read (two drivers can never both advance a run). That commit is the checkpoint: after a restart a run
resumes at its last committed position, and the node that was in flight runs again under the same operation id;
external writes are reconciled through that id (`HandlerContext.once`) so they happen once.

Waits are registered (written) before the run yields. Events are stored and deduplicated by content; one that arrives
before its wait is kept and matched when the wait registers. A wait resumes only on an event that matches its
correlation fields, and its handler confirms the event with the adapter (the source of truth); a timeout takes the
node's `timeout` route. A repeat past the loop's `maxIterations` takes the loop's `budget_exhausted` exit instead.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import pydantic
from sqlalchemy import func, select, update

from ..db import Database, new_id, utcnow
from ..models import (WfArtifact, WfAudit, WfEvent, WfIntent, WfInvocation, WfMemory, WfOperation, WfRun, WfTrace,
                      WfTransition, WfWait)
from .adapters import Adapters, AmbiguousEffect, InvalidOutput, TransientError
from .definition import (BUDGET_EXHAUSTED, find_node, handlers_used, iter_nodes, out_map, port_map, prepare,
                         release_of)
from .fields import check_value, load
from .isolation import Denied, ToolGateway, ToolLimit, build_request
from .registry import CURRENT_RELEASE, Handler, Registry, Result, _norm, default_releases

log = logging.getLogger(__name__)
TERMINAL = ("completed", "partial", "blocked", "failed")
# The pinned execution policy (fixture defaults, §3.1 rule 5): retries of transient transport errors after the first
# attempt and their virtual delays, the time limit of one non-wait attempt and the tool calls of one invocation.
DEFAULT_POLICY = {"retries": 2, "retryDelays": [1, 2], "attemptTimeoutSeconds": 60, "maxToolCalls": 20}
# composition (schema 4): the executable node activations of one root invocation and all its descendants, and the
# call depth (the root counts as 1)
COMPOSITION_POLICY = {"maxActivations": 100, "maxCallDepth": 8}
EFFECT_UNKNOWN = "effect_unknown"


class Conflict(Exception):
    """Another driver advanced the run first (the conditional update matched no row), or this worker is stale."""


class DefinitionError(ValueError):
    def __init__(self, problems: list[dict[str, Any]]):
        super().__init__("; ".join(f"{p['path']}: {p['message']}" for p in problems[:5]))
        self.problems = problems


class Fail(Exception):
    """A handler stops the run: `code` is the lower-case failure reason (invalid_output, invalid_measurement,
    access_denied…); the status is `failed` unless a more specific one applies."""

    def __init__(self, code: str, message: str, status: str = "failed"):
        super().__init__(message)
        self.code = code
        self.status = status


class EffectUnknown(Exception):
    """An external write that cannot be reconciled safely: the run stops `blocked / effect_unknown`."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def channel_of(run_id: str, mode: str) -> str:
    """The event channel of a run: fixture worlds deliver to their own run only."""
    return "live" if mode == "live" else f"fixture:{run_id}"


def _dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True)


@dataclass
class RunView:
    """The last committed checkpoint of a run, as the executor reads it."""

    id: str
    definition: dict[str, Any]
    resolved: dict[str, Any]
    inputs: dict[str, Any]
    state: dict[str, Any]
    status: str
    loop: str | None
    node: str | None
    iteration: int
    attempt: int
    version: int
    exit_reason: str | None
    mode: str
    autopilot: bool
    registry: str = CURRENT_RELEASE
    ledger: dict[str, Any] = field(default_factory=dict)
    seal: dict[str, Any] | None = None
    parent: str | None = None  # composition: the caller's run (a child invocation)
    root: str | None = None
    depth: int = 1
    call_path: str | None = None  # the lexical call path of a child (optimize/tune[1]/roundAgent → …)

    @property
    def channel(self) -> str:
        """A child invocation shares its root's channel (one world); its waits are scoped by their correlation."""
        return channel_of(self.root or self.id, self.mode)

    @property
    def seq(self) -> int:
        """The run sequence: every committed transition increments it (the compare-and-swap value)."""
        return self.version

    @classmethod
    def of(cls, r: WfRun) -> "RunView":
        d = json.loads(r.definition_json)
        return cls(r.id, d, json.loads(r.resolved_json), json.loads(r.inputs_json),
                   json.loads(r.state_json), r.status, r.loop_node, r.node, r.iteration, r.attempt, r.version,
                   r.exit_reason, r.mode, bool(r.autopilot), r.release or release_of(d),
                   json.loads(r.ledger_json) if r.ledger_json else {}, json.loads(r.seal_json) if r.seal_json else None,
                   r.parent_id, r.root_id, r.depth or 1, r.call_path)


@dataclass
class HandlerContext:
    engine: "Engine"
    run: RunView
    handler: Handler
    node: str
    op_id: str
    adapters: Adapters
    payload: Any = None  # wait handlers: the event being resolved
    decisions: dict[str, Any] = field(default_factory=dict)
    op_attempt: int = 0  # the operation attempt this worker runs (stale workers are fenced on it)
    reason: str | None = None  # end handlers' seal: the exit reason
    top: bool = False  # the node is a top-level one even though the state is still the loop's (the exit seal)

    @property
    def scope(self) -> str | None:
        return None if self.top else self.run.loop

    @property
    def registry(self) -> Registry:
        return self.engine.reg(self.run)

    @property
    def iteration(self) -> int:
        return self.run.iteration

    @property
    def attempt(self) -> int:
        return self.run.attempt

    @property
    def inputs(self) -> dict[str, Any]:
        return self.run.inputs

    @property
    def state(self) -> dict[str, Any]:
        return self.run.state

    @property
    def ledger(self) -> dict[str, Any]:
        """Engine-owned records (deadlines, reservations…): read-only here, changed through `Result.ledger`."""
        return self.run.ledger

    @property
    def node_path(self) -> str:
        return f"{self.scope}.{self.node}" if self.scope else self.node

    def now(self) -> float:
        return self.adapters.clock.now().timestamp()

    def raw(self, name: str) -> Any:
        """A field's plain JSON value: a run input, or the current scope's state."""
        f = self.registry.fields[name]
        return self.run.inputs.get(name) if f.input else self.run.state.get(name)

    def get(self, name: str) -> Any:
        return load(name, self.raw(name), self.registry.fields)

    def view(self, name: str) -> Any:
        return self.registry.views[name].fn(self)

    def path(self, src: str) -> Any:
        """The value of a typed path: input.<field>, state.<field> or view.<name>."""
        src = _norm(src, self.registry.fields)
        kind, _, name = src.partition(".")
        if kind == "view":
            return self.view(name)
        return self.run.inputs.get(name) if kind == "input" else self.run.state.get(name)

    def param(self, p: str) -> Any:
        """The value of handler port `p` through the node's mapping (or the manifest's default)."""
        node = find_node(self.run.definition, self.scope, self.node)
        src = port_map(self.handler, node).get(p)
        if src is None:
            if p in self.handler.inputs and p not in self.handler.optional and not isinstance(node.get("inputs"), dict):
                src = self.handler.inputs[p]
            else:
                return None
        return self.path(src)

    def params(self) -> dict[str, Any]:
        """Every mapped input port's value (an optional port left out of an explicit map is absent)."""
        node = find_node(self.run.definition, self.scope, self.node)
        return {p: self.path(src) for p, src in port_map(self.handler, node).items() if p in self.handler.inputs}

    async def once(self, key: str, create: Callable, find: Callable | None = None) -> dict[str, Any]:
        """Legacy (reference@1) once-per-operation write recorded on the operation."""
        return await self.engine._once(self.run.id, self.op_id, key, create, find)

    async def effect(self, key: str, create: Callable, find: Callable | None = None, *, effect: str = "") -> dict[str, Any]:
        """One external effect under its own durable intent key (`<operation>#<key>`): the identity recorded for the
        key, else (an intent left by an earlier attempt) what `find()` reconciles, else `create()`. The intent is
        recorded before dispatch; an intent `find` cannot settle (None without a lookup, or AmbiguousEffect) stops
        the run with `blocked / effect_unknown` instead of repeating the write."""
        return await self.engine._effect(self, key, create, find, effect or key)

    def observe(self, type_: str, payload: dict[str, Any]) -> str:
        """Record a provider state the adapter confirmed directly in the durable inbox (its own commit time)."""
        return self.engine._observe(self, type_, payload)

    def audit_records(self, op_id: str | None = None) -> list[dict[str, Any]]:
        """The source adapter's audit records of this run (the checking gate's view): optionally of one operation."""
        return self.engine.audit_records(self.run.id, op_id)

    def producer_op(self, node: str) -> str:
        """The operation id of `node` in the current loop iteration."""
        return f"{self.run.id}:{self.run.loop or '-'}:{self.run.iteration}:{node}"

    def accepted_attempt(self, op_id: str) -> int | None:
        """The attempt whose result the run accepted for operation `op_id`."""
        return self.engine.accepted_attempt(self.run.id, op_id)


class Resolver:
    """The stored workflow revisions a `workflowAgent` names (exact id and revision; nothing floating)."""

    def __init__(self, db: Database, max_depth: int):
        self.db, self.max_depth = db, max_depth

    def __call__(self, wf_id: str, revision: int) -> dict[str, Any] | None:
        from ..models import WfDefinition

        with self.db.read() as s:
            row = s.scalar(select(WfDefinition).where(WfDefinition.wf_id == wf_id, WfDefinition.revision == revision))
            return json.loads(row.definition_json) if row is not None else None


class Engine:
    def __init__(self, db: Database, registry: Registry | None = None,
                 adapters_factory: Callable[[WfRun], Adapters] | None = None,
                 max_retries: int = 2, output_retries: int = 1, releases: dict[str, Registry] | None = None,
                 policy: dict[str, Any] | None = None):
        self.db = db
        self.releases: dict[str, Registry] = dict(default_releases() if releases is None else releases)
        if registry is not None:
            self.releases[registry.release] = registry
        self.registry = registry or self.releases.get(CURRENT_RELEASE) or next(iter(self.releases.values()))
        self.adapters_factory = adapters_factory
        self.policy = {**DEFAULT_POLICY, **COMPOSITION_POLICY, "retries": max_retries, **(policy or {})}
        self.max_retries = self.policy["retries"]
        self.output_retries = output_retries  # an agent's reply refused by its contract is asked again this often
        self.revoked: dict[str, set[str]] = {}  # the current host policy: role id → revoked tools ("*": the role)
        self._adapters: dict[str, Adapters] = {}
        self._roots: dict[str, str] = {}  # a child invocation → its root (whose adapters and world it shares)
        self._locks: dict[str, asyncio.Lock] = {}
        self.resolver = Resolver(db, int(self.policy["maxCallDepth"]))
        # A host hold, consulted before every step of every run this engine drives (child invocations included): a
        # run it holds is not stepped and keeps its checkpoint. A debugger uses it for breakpoints; none by default.
        self.hold: Callable[[RunView], bool] | None = None
        # A host commit observer, called inside every checkpoint's transaction with (session, run, transitions, data
        # rows, last transition seq): what it writes commits or rolls back with the checkpoint; it may return a callable
        # run once the checkpoint committed. None by default.
        self.on_commit: Callable[..., Callable[[], None] | None] | None = None
        # A host callback run inside the transaction that enters a native Loop Round (iteration 1 or a repeat):
        # `on_round(session, run, entry)` with entry {loop, iteration, node, state, seq}; what it writes commits or
        # rolls back with the entry. None by default.
        self.on_round: Callable[[Any, RunView, dict[str, Any]], None] | None = None
        # Native runtime semantics a host may opt into; off by default, where the engine's own semantics hold.
        # `strict_deadline`: an attempt's deadline is a lease: a result counts only strictly before it; one at it or
        # later is late, recorded and discarded, and its reply is never reused by the retry.
        self.strict_deadline = False
        # `revalidate_commits`: a commit lost to another writer of the run is retried with the same result when the
        # reread run shows the activation is still the one to commit (no second dispatch).
        self.revalidate_commits = False
        # `consume_failed_events`: an event whose resolution fails the run is consumed by it, not left pending.
        self.consume_failed_events = False

    def reg(self, run: RunView | dict[str, Any]) -> Registry:
        rel = run.registry if isinstance(run, RunView) else release_of(run)
        r = self.releases.get(rel)
        if r is None:
            raise Fail("registry_unavailable", f"registry release {rel!r} is not available on this host")
        d = run.definition if isinstance(run, RunView) else run
        if getattr(r, "native", False) and isinstance(d, dict) and d.get("agents"):
            # the Agents placed in the workflow, composed with its release (deterministic: the same digest each time)
            from .native import inline

            r = inline.compose(r, inline.agents_of(d), self.releases, inline.shared_of(d))
        return r

    # ------------------------------------------------------------------ adapters
    def attach(self, run_id: str, adapters: Adapters) -> None:
        self._adapters[run_id] = adapters
        world = adapters.world
        if world is not None and hasattr(world, "to_json"):
            world.on_change = lambda: self._save_world(run_id, world)

    def adapters(self, run_id: str) -> Adapters:
        if run_id not in self._adapters:
            with self.db.read() as s:
                row = s.get(WfRun, run_id)
                root = row.root_id if row is not None else None
            if self.adapters_factory is None and not (root and root != run_id):
                raise RuntimeError(f"no adapters for run {run_id}")
            with self.db.read() as s:
                row = s.get(WfRun, run_id)
                assert row is not None
                root = row.root_id
            if root and root != run_id:  # a child invocation runs in its root's world (one scripted model and clock)
                self._adapters[run_id] = self.adapters(root)
                self._roots[run_id] = root
                return self._adapters[run_id]
            with self.db.read() as s:
                row = s.get(WfRun, run_id)
                assert row is not None
                self.attach(run_id, self.adapters_factory(row))
        return self._adapters[run_id]

    def _save_world(self, run_id: str, world: Any) -> None:
        with self.db.write() as s:
            s.execute(update(WfRun).where(WfRun.id == run_id).values(world_json=_dumps(world.to_json())))

    def _lock(self, run_id: str) -> asyncio.Lock:
        return self._locks.setdefault(run_id, asyncio.Lock())

    # ------------------------------------------------------------------ start
    def prepare(self, definition: dict[str, Any]) -> dict[str, Any]:
        """The schema-2 definition (schema 1 resolved once through the compatibility manifest); DefinitionError."""
        d, p = prepare(definition, self.releases, getattr(self, "resolver", None))  # only a call needs the store
        if p.errors:
            raise DefinitionError(p.errors)
        return d

    def check(self, definition: dict[str, Any]) -> None:
        self.prepare(definition)

    def resolve(self, d: dict[str, Any]) -> dict[str, Any]:
        """What a run pins: the release and its digest, the execution policy, every handler's identity, and each node
        path's role, Skill revision (with its content hash) and tool manifest."""
        reg = self.reg(d)
        used = handlers_used(d)
        out: dict[str, Any] = reg.resolved(used)
        nodes: dict[str, Any] = {}
        for path, _, n in iter_nodes(d):
            h = reg.handlers.get(n.get("handler", ""))
            if h is None:
                continue
            e: dict[str, Any] = {"handler": h.name, "kind": h.kind, "identity": h.identity}
            if h.role:
                ref = n.get("skill") or h.role.skill_ref
                e |= {"role": h.role.id, "skill": ref, "skill_sha256": reg.skills.sha(ref), "tools": list(h.role.tools)}
            nodes[path] = e
        out["_release"] = {"release": reg.release, "digest": reg.digest}
        out["_policy"] = dict(self.policy)
        out["_nodes"] = nodes
        return out

    def start(self, definition: dict[str, Any], inputs: dict[str, Any], *, mode: str, adapters: Adapters | None = None,
              fixture: str | None = None, adapter_spec: dict[str, Any] | None = None, autopilot: bool = False,
              world: Any = None, values: dict[str, str] | None = None, run_id: str | None = None,
              policy: dict[str, Any] | None = None) -> str:
        """A new run of `definition` (validated first: nothing starts from an invalid graph) pinned with the release,
        handler, role and Skill revisions it resolves to. A native graph (schema 3 / 4) starts through
        `native.runtime` (`values`: run input name → the stored input version it was taken from; `run_id`: the id
        a host reserved for the run before it started, so an interrupted launch is replayed under the same id;
        `policy`: overrides of the engine policy this run pins, e.g. its `maxActivations` budget)."""
        if isinstance(definition, dict) and definition.get("schemaVersion") in (3, 4):
            from .native import runtime

            return runtime.start(self, definition, inputs, mode=mode, adapters=adapters, fixture=fixture,
                                 adapter_spec=adapter_spec, autopilot=autopilot, world=world, values=values,
                                 run_id=run_id, policy=policy)
        definition = self.prepare(definition)
        reg = self.reg(definition)
        clean: dict[str, Any] = {}
        for k, v in inputs.items():
            f = reg.fields.get(k)
            if f is None or not f.input:
                raise DefinitionError([{"path": f"inputs.{k}", "message": f"{k!r} is not a run input of {reg.release}"}])
            try:
                clean[k] = check_value(k, v, reg.fields)
            except pydantic.ValidationError as exc:
                e = exc.errors()[0]
                raise DefinitionError([{"path": f"inputs.{k}", "message": f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"}])
        needed: set[str] = set()
        for _, _, n in iter_nodes(definition):
            h = reg.handlers.get(n.get("handler", ""))
            if h is None:
                continue
            for port, src in port_map(h, n).items():
                src = _norm(src, reg.fields)
                if src.startswith("input.") and port not in h.optional:
                    needed.add(src[6:])
        missing = sorted(needed - set(clean))
        if missing:
            raise DefinitionError([{"path": "inputs", "message": "missing run inputs: " + ", ".join(missing)}])
        rid = new_id()
        world = world if world is not None else (adapters.world if adapters else None)
        resolved = self.resolve(definition)
        with self.db.write() as s:
            s.add(WfRun(id=rid, wf_id=definition["id"], revision=definition["revision"], definition_json=_dumps(definition),
                        resolved_json=_dumps(resolved), mode=mode, fixture=fixture,
                        adapter_json=_dumps(adapter_spec or {}), inputs_json=_dumps(clean), state_json="{}",
                        world_json=_dumps(world.to_json()) if world is not None and hasattr(world, "to_json") else None,
                        status="running", node=definition["entry"], iteration=0, attempt=1, version=0,
                        autopilot=autopilot, release=reg.release, ledger_json="{}"))
            s.add(WfTransition(run_id=rid, seq=1, kind="start", node=definition["entry"], iteration=0,
                               decision_json=_dumps({"revision": definition["revision"], "mode": mode,
                                                     "registry": reg.release, "digest": resolved["_release"]["digest"],
                                                     **({"fixture": fixture} if fixture else {})})))
        if adapters is not None:
            self.attach(rid, adapters)
        return rid

    # ------------------------------------------------------------------ reading
    def load(self, run_id: str) -> RunView:
        with self.db.read() as s:
            r = s.get(WfRun, run_id)
            if r is None:
                raise KeyError(run_id)
            return RunView.of(r)

    def audit_records(self, run_id: str, op_id: str | None = None) -> list[dict[str, Any]]:
        with self.db.read() as s:
            q = select(WfAudit).where(WfAudit.run_id == run_id)
            if op_id is not None:
                q = q.where(WfAudit.op_id == op_id)
            return [{"recordId": a.id, "run": a.run_id, "operation": a.op_id, "attempt": a.attempt, "role": a.role,
                     "binding": a.binding, "action": a.action, "status": a.status, "at": a.at, **json.loads(a.data_json)}
                    for a in s.scalars(q.order_by(WfAudit.at, WfAudit.id))]

    def accepted_attempt(self, run_id: str, op_id: str) -> int | None:
        with self.db.read() as s:
            return s.scalar(select(WfTransition.attempt).where(
                WfTransition.run_id == run_id, WfTransition.op_id == op_id,
                WfTransition.kind.in_(("node", "repeat", "exit", "resume"))).order_by(WfTransition.seq.desc()).limit(1))

    # ------------------------------------------------------------------ the commit (checkpoint)
    def _commit(self, run: RunView, *, values: dict[str, Any], transitions: list[dict[str, Any]],
                op: tuple[str, str, Any] | None = None, artifacts: list[dict[str, Any]] | None = None,
                wait: dict[str, Any] | None = None, wait_done: tuple[str, str, str | None] | None = None,
                node: str | None = None, ledger: dict[str, dict[str, Any]] | None = None,
                rows: list[Any] | None = None, hook: Callable[[Any], None] | None = None) -> None:
        """One transaction, conditional on the run sequence the caller read: the state patch, the route, the log, the
        operation's completion, artifacts, the wait, the engine-owned ledger and (native runs) new data versions;
        `hook(session)` adds what must commit with them (a child invocation's start)."""
        world = self._adapters.get(run.id).world if run.id in self._adapters else None
        owner = self._roots.get(run.id, run.id)  # a child invocation's world is its root's
        with self.db.write() as s:
            vals = dict(values, version=run.version + 1, updated_at=utcnow())
            if world is not None and hasattr(world, "to_json") and owner == run.id:
                vals["world_json"] = _dumps(world.to_json())
            elif world is not None and hasattr(world, "to_json"):
                s.execute(update(WfRun).where(WfRun.id == owner).values(world_json=_dumps(world.to_json())))
            if ledger:
                merged = copy.deepcopy(run.ledger)
                for ns, entries in ledger.items():
                    merged.setdefault(ns, {}).update(entries)
                vals["ledger_json"] = _dumps(merged)
            res = s.execute(update(WfRun).where(WfRun.id == run.id, WfRun.version == run.version).values(**vals))
            if res.rowcount != 1:
                raise Conflict(run.id)
            seq = (s.scalar(select(WfTransition.seq).where(WfTransition.run_id == run.id)
                            .order_by(WfTransition.seq.desc()).limit(1)) or 0)
            at = utcnow()  # one commit, one time: a reader can tell the transitions of one checkpoint apart
            for t in transitions:
                seq += 1
                s.add(WfTransition(run_id=run.id, seq=seq, **{"at": at, **t}))
            for r in rows or []:
                s.add(r)
            if op is not None:
                op_id, status, result = op
                o = s.get(WfOperation, op_id)
                if o is not None:
                    o.status, o.updated_at = status, utcnow()
                    o.result_json = _dumps(result) if result is not None else o.result_json
            for a in artifacts or []:
                ex = s.scalar(select(WfArtifact).where(WfArtifact.run_id == run.id, WfArtifact.kind == a["kind"],
                                                       WfArtifact.ref == a["ref"]))
                if ex is None:
                    s.add(WfArtifact(id=new_id(), run_id=run.id, op_id=op[0] if op else None, kind=a["kind"], ref=a["ref"],
                                     url=a.get("url"), version=int(a.get("version") or 1), iteration=run.iteration,
                                     node=node, roles_json=_dumps(a.get("roles") or []),
                                     data_json=_dumps(a["data"]) if "data" in a else None))
            if wait is not None:
                s.add(WfWait(**wait))
            if wait_done is not None:
                wid, wstatus, event_id = wait_done
                w = s.get(WfWait, wid)
                if w is None or w.status != "active":
                    raise Conflict(run.id)
                w.status, w.event_id, w.resolved_at = wstatus, event_id, utcnow()
                if event_id:
                    e = s.get(WfEvent, event_id)
                    if e is not None:
                        e.status, e.run_id, e.wait_id, e.handled_at = "consumed", run.id, wid, utcnow()
            if hook is not None:
                hook(s)
            done = self.on_commit(s, run, transitions, rows or [], seq) if self.on_commit is not None else None
        if done is not None:
            done()

    def _op_started(self, run: RunView, node: str, h: Handler, op_id: str) -> int:
        with self.db.write() as s:
            o = s.get(WfOperation, op_id)
            if o is None:
                o = WfOperation(op_id=op_id, run_id=run.id, node=node, iteration=run.iteration, handler=h.name,
                                status="started", attempts=0)
                s.add(o)
            o.attempts += 1
            o.status, o.updated_at = "started", utcnow()
            return o.attempts

    def _fence(self, hc: HandlerContext) -> None:
        """Refuse a write from a stale worker: the run moved on, or another worker started the operation again."""
        with self.db.read() as s:
            r = s.get(WfRun, hc.run.id)
            o = s.get(WfOperation, hc.op_id)
            if r is None or r.version != hc.run.version or (hc.op_attempt and o is not None and o.attempts != hc.op_attempt):
                raise Conflict(hc.run.id)

    async def _once(self, run_id: str, op_id: str, key: str, create: Callable, find: Callable | None) -> dict[str, Any]:
        with self.db.read() as s:
            o = s.get(WfOperation, op_id)
            ext = json.loads(o.external_json) if o and o.external_json else {}
        if key in ext:
            return ext[key]
        got = await find() if find is not None else None
        how = "reconciled"
        if got is None:
            got, how = await create(), "created"
        with self.db.write() as s:
            o = s.get(WfOperation, op_id)
            assert o is not None
            ext = json.loads(o.external_json) if o.external_json else {}
            ext[key] = dict(got, _how=how)
            o.external_json = _dumps(ext)
        return ext[key]

    async def _effect(self, hc: HandlerContext, key: str, create: Callable, find: Callable | None, effect: str) -> dict[str, Any]:
        ikey = f"{hc.op_id}#{key}"
        with self.db.read() as s:
            row = s.get(WfIntent, ikey)
            status = row.status if row else None
            ident = json.loads(row.identity_json) if row and row.identity_json else None
        if status == "done":
            return ident  # type: ignore[return-value]
        if status == "unknown":
            raise EffectUnknown(ikey, f"the outcome of {effect} ({ikey}) is unknown")
        self._fence(hc)
        how = "created"
        got = None
        if status == "intended":  # an earlier attempt dispatched it and did not record the result
            if find is None:
                self._intent(ikey, "unknown")
                raise EffectUnknown(ikey, f"{effect} ({ikey}) was dispatched and cannot be reconciled")
            try:
                got = await find()
            except AmbiguousEffect as exc:
                self._intent(ikey, "unknown")
                raise EffectUnknown(ikey, f"{effect} ({ikey}): {exc}")
            how = "reconciled"
        else:
            with self.db.write() as s:
                s.add(WfIntent(key=ikey, run_id=hc.run.id, op_id=hc.op_id, effect=effect, status="intended"))
        if got is None:
            self._fence(hc)
            got, how = await create(), "created"
        ident = dict(got, _how=how, _intent=ikey)
        self._intent(ikey, "done", how, ident)
        return ident

    def _intent(self, key: str, status: str, how: str | None = None, ident: Any = None) -> None:
        with self.db.write() as s:
            row = s.get(WfIntent, key)
            assert row is not None
            row.status, row.updated_at = status, utcnow()
            if how:
                row.how = how
            if ident is not None:
                row.identity_json = _dumps(ident)

    def intents(self, run_id: str) -> list[dict[str, Any]]:
        with self.db.read() as s:
            return [{"key": i.key, "op": i.op_id, "effect": i.effect, "status": i.status, "how": i.how,
                     "identity": json.loads(i.identity_json) if i.identity_json else None}
                    for i in s.scalars(select(WfIntent).where(WfIntent.run_id == run_id).order_by(WfIntent.created_at))]

    # ------------------------------------------------------------------ driving
    def op_id(self, run: RunView) -> str:
        return f"{run.id}:{run.loop or '-'}:{run.iteration}:{run.node}"

    def _policy(self, run: RunView) -> dict[str, Any]:
        return {**self.policy, **(run.resolved.get("_policy") or {})}

    async def drive(self, run_id: str, *, max_steps: int = 500, until: Callable[[RunView], bool] | None = None) -> str:
        """Run `run_id` from its checkpoint until it waits or ends (or `until(run)` holds before a step); its status.
        A native caller waiting for child invocations drives them (one worker drives the whole tree) and consumes
        each sealed return; a child that ends delivers its return to its caller (it never drives the caller)."""
        while True:
            status = await self._drive(run_id, max_steps, until)
            run = self.load(run_id)
            if run.definition.get("schemaVersion") != 4:
                return status
            from .native import calls

            if status == "waiting" and not (until is not None and until(run)) and await calls.settle(self, run_id):
                continue
            if status in ("failed", "blocked"):
                calls.fence(self, run_id)
            if status in TERMINAL and run.parent:
                await calls.deliver(self, run_id, notify=True)
            return self.load(run_id).status

    def root_of(self, run_id: str) -> str:
        with self.db.read() as s:
            r = s.get(WfRun, run_id)
            return (r.root_id or r.id) if r is not None else run_id

    async def _drive(self, run_id: str, max_steps: int, until: Callable[[RunView], bool] | None) -> str:
        for _ in range(max_steps):
            async with self._lock(run_id):
                run = self.load(run_id)
                if run.status != "running" or (until is not None and until(run)) or (self.hold is not None and self.hold(run)):
                    break
                try:
                    await self._step(run)
                except Conflict:
                    log.info("run %s was advanced by another driver", run_id)
                    break
        status = self.load(run_id).status
        if status == "waiting":
            await self._match_pending(run_id)
            await self._expire(run_id)
            status = self.load(run_id).status
        return status

    def _loop_fields(self, reg: Registry, loop: dict[str, Any]) -> list[str]:
        """The state fields a loop's nodes use (initialized at each iteration when the release initializes state)."""
        out: list[str] = []
        for c in (loop.get("nodes") or {}).values():
            h = reg.handlers.get(c.get("handler", ""))
            if h is None:
                continue
            for src in port_map(h, c).values():
                for f in reg.path_reads(_norm(src, reg.fields)):
                    out.append(f)
            out.extend(t[6:] for t in out_map(h, c).values())
        out.extend(loop.get("carry") or [])
        return sorted({f for f in out if f in reg.fields and not reg.fields[f].input})

    def _init_state(self, reg: Registry, loop: dict[str, Any], keep: dict[str, Any] | None = None,
                    inputs: dict[str, Any] | None = None) -> dict[str, Any]:
        """A new iteration's state: carried values (repeat), else the seed input (first iteration), else `init`."""
        keep = keep or {}
        out: dict[str, Any] = {}
        for f in self._loop_fields(reg, loop):
            spec = reg.fields[f]
            if f in keep:
                out[f] = copy.deepcopy(keep[f])
            elif inputs is not None and spec.seed and inputs.get(spec.seed) is not None:
                out[f] = check_value(f, copy.deepcopy(inputs[spec.seed]), reg.fields)
            else:
                out[f] = copy.deepcopy(spec.init)
        return out

    async def _step(self, run: RunView) -> None:
        d = run.definition
        may = getattr(self, "may_call", None)
        who = run.resolved.get("_principal")
        if may is not None and not may(who, str(d.get("id"))):
            # host policy is checked again before every action, also after a wait: a revoked run never acts again
            self._fail(run, "access_denied", f"the principal {who or 'author'} may no longer run {d.get('id')}: "
                                             f"host policy revoked it")
            return
        if d.get("schemaVersion") in (3, 4):
            from .native import runtime

            await runtime.step(self, run)
            return
        reg = self.reg(run)
        pinned = (run.resolved.get("_release") or {}).get("digest")
        if pinned and pinned != reg.digest:
            self._fail(run, "registry_changed", f"{reg.release} no longer has the digest this run pinned ({pinned})")
            return
        if run.loop is None:
            n = d["nodes"][run.node]
            if n["kind"] == "loop":
                state = self._init_state(reg, n, inputs=run.inputs) if reg.init_state else {}
                self._commit(run, values=dict(loop_node=run.node, node=n["entry"], iteration=1, attempt=1,
                                              state_json=_dumps(state), exit_reason=None),
                             transitions=[dict(kind="enter", loop_node=run.node, iteration=1, node=n["entry"],
                                               note=f"iteration 1 of at most {n['maxIterations']}",
                                               route_json=_dumps({"node": n["entry"]}))])
                return
            if n["kind"] == "end":
                await self._end(run, n)
                return
        n = find_node(d, run.loop, run.node)  # type: ignore[arg-type]
        h = reg.handlers[n["handler"]]
        if n["kind"] == "wait":
            await self._register_wait(run, n, h)
            return
        op_id = self.op_id(run)
        policy = self._policy(run)
        hc = HandlerContext(self, run, h, run.node, op_id, self.adapters(run.id))  # type: ignore[arg-type]
        retries = run.attempt - 1
        while True:
            hc.op_attempt = self._op_started(run, run.node, h, op_id)  # type: ignore[arg-type]
            t0 = hc.now()
            try:
                if h.kind == "agent":
                    res = await self._agent(h, hc)
                else:
                    res = h.run(hc)  # type: ignore[misc]
                    if inspect.isawaitable(res):
                        res = await res
                if hc.now() - t0 > policy["attemptTimeoutSeconds"]:
                    raise TransientError(f"the attempt took {hc.now() - t0:g} s (limit {policy['attemptTimeoutSeconds']} s)")
                patch = self._accept(reg, h, n, res)
                break
            except TransientError as exc:
                retries += 1
                if retries > policy["retries"]:
                    self._fail(run, "retry_exhausted", f"{run.node}: {exc} (after {policy['retries']} retries)", op_id)
                    return
                delays = policy["retryDelays"] or [0]
                delay = delays[min(retries - 1, len(delays) - 1)]
                await self._sleep(hc.adapters.clock, delay)
                self._commit(run, values=dict(attempt=retries + 1),
                             transitions=[dict(kind="retry", loop_node=run.loop, iteration=run.iteration, node=run.node,
                                               handler=h.name, attempt=retries, op_id=op_id, note=f"transient: {exc}",
                                               decision_json=_dumps({"delaySeconds": delay, "nextAttempt": retries + 1}))])
                run = self.load(run.id)
                hc.run = run
            except EffectUnknown as exc:
                self._terminal(run, "blocked", EFFECT_UNKNOWN, f"{run.node}: {exc}", op_id, extra={"effectKey": exc.key})
                return
            except Fail as exc:
                self._fail(run, exc.code, f"{run.node}: {exc}", op_id, status=exc.status)
                return
            except (InvalidOutput, pydantic.ValidationError) as exc:
                self._fail(run, "invalid_output", f"{run.node}: {exc}", op_id)
                return
            except ToolLimit as exc:
                self._fail(run, "tool_limit", f"{run.node}: {exc}", op_id)
                return
            except Denied as exc:
                self._fail(run, "access_denied", f"{run.node}: {exc}", op_id)
                return
        await self._advance(run, n, h, res, patch, op_id, attempt=hc.op_attempt)

    @staticmethod
    async def _sleep(clock: Any, seconds: float) -> None:
        if hasattr(clock, "advance"):
            clock.advance(seconds)  # a virtual clock
        elif seconds:
            await asyncio.sleep(seconds)

    def _accept(self, reg: Registry, h: Handler, n: dict[str, Any], res: Any) -> dict[str, Any]:
        """The result's state patch (output ports through the node's map), checked against the registry."""
        if not isinstance(res, Result):
            raise InvalidOutput(f"{h.name} returned no result")
        if res.outcome not in h.outcomes:
            raise InvalidOutput(f"{h.name}: {res.outcome!r} is not one of its outcomes")
        omap = out_map(h, n)
        patch: dict[str, Any] = {}
        for k, v in res.updates.items():
            target = omap.get(k)
            if target is None:
                raise InvalidOutput(f"{h.name} has no output port {k!r}" if k not in h.outputs else
                                    f"{h.name}: output port {k!r} is not mapped")
            name = target[6:]
            f = reg.fields.get(name)
            if f is None or f.input or (f.writers is not None and h.name not in f.writers):
                raise InvalidOutput(f"{h.name} may not write {name!r}")
            try:
                patch[name] = check_value(name, v, reg.fields)
            except pydantic.ValidationError as exc:
                e = exc.errors()[0]
                raise InvalidOutput(f"{h.name}: {name}.{'.'.join(str(x) for x in e['loc'])}: {e['msg']}")
        return patch

    async def _advance(self, run: RunView, n: dict[str, Any], h: Handler, res: Result, patch: dict[str, Any], op_id: str,
                       extra: dict[str, Any] | None = None, kind_hint: str | None = None,
                       attempt: int | None = None) -> None:
        d = run.definition
        reg = self.reg(run)
        route = n["next"][res.outcome]
        state = {**run.state, **patch}
        vals: dict[str, Any] = dict(attempt=1, status="running")
        taken: dict[str, Any] = dict(route)
        kind = "node"
        note = res.note
        exit_reason: str | None = None
        if "node" in route:
            vals["node"] = route["node"]
        elif "repeat" in route:
            loop = d["nodes"][run.loop]
            if run.iteration >= loop["maxIterations"]:
                kind = "exit"
                exit_reason = BUDGET_EXHAUSTED
                taken = {"exit": BUDGET_EXHAUSTED, "requested": route, "to": loop["next"][BUDGET_EXHAUSTED]}
                note = (note + "; " if note else "") + f"iteration {run.iteration} = maxIterations: {BUDGET_EXHAUSTED}"
            else:
                kind = "repeat"
                carry = loop.get("carry") or []
                if reg.init_state:
                    state = self._init_state(reg, loop, {k: state[k] for k in carry if k in state})
                else:
                    state = {k: state[k] for k in carry if k in state}
                vals |= dict(node=route["repeat"], iteration=run.iteration + 1)
                taken["iteration"] = run.iteration + 1
        else:
            kind = "exit"
            exit_reason = route["exit"]
            taken["to"] = d["nodes"][run.loop]["next"][exit_reason]
        if exit_reason is not None:
            loop = d["nodes"][run.loop]
            target = loop["next"][exit_reason]
            vals |= dict(loop_node=None, node=target, exit_reason=exit_reason)
            end = d["nodes"][target]
            he = reg.handlers.get(end.get("handler", "")) if end.get("kind") == "end" else None
            if he is not None and he.seal is not None:
                # the result preparation runs inside the accepted transition, on the post-patch state
                sv = RunView(**{**run.__dict__, "state": state})
                shc = HandlerContext(self, sv, he, target, op_id, self.adapters(run.id), reason=exit_reason, top=True)
                try:
                    sealed = he.seal(shc, exit_reason)
                    if inspect.isawaitable(sealed):
                        sealed = await sealed
                except Fail as exc:
                    self._fail(run, exc.code, f"{target}: sealing {exit_reason}: {exc}", op_id, status=exc.status)
                    return
                except TransientError as exc:
                    self._fail(run, "retry_exhausted", f"{target}: sealing {exit_reason}: {exc}", op_id)
                    return
                vals["seal_json"] = _dumps({"reason": exit_reason, "output": sealed, "seq": run.version + 1,
                                            "at": self.adapters(run.id).clock.now().timestamp(), "op": op_id})
                taken["sealed"] = True
        vals["state_json"] = _dumps(state)
        tr = dict(kind=kind_hint or kind, loop_node=run.loop, iteration=run.iteration, node=run.node, handler=h.name,
                  attempt=attempt or run.attempt, op_id=op_id, outcome=res.outcome, route_json=_dumps(taken), patch_json=_dumps(patch),
                  decision_json=_dumps(res.decision) if res.decision else None, note=note or None)
        self._commit(run, values=vals, transitions=[tr], op=(op_id, "done", {"outcome": res.outcome}),
                     artifacts=res.artifacts, node=run.node, ledger=res.ledger or None, **(extra or {}))

    def _terminal(self, run: RunView, status: str, reason: str, message: str, op_id: str | None = None,
                  extra: dict[str, Any] | None = None, rows: list[Any] | None = None) -> None:
        """An engine-level terminal path (§7.3): an uncertain external write, an executor or handler error. The
        run's open waits are cancelled with it (a run stopped while it waits, or another arm's wait): an ended run
        takes no reply."""
        out = {"status": status, "exitReason": reason, "error": message[:4000], "lastVerifiedState": run.state,
               "failedOperation": op_id, **(extra or {})}

        def close_waits(s: Any) -> None:
            for w in s.scalars(select(WfWait).where(WfWait.run_id == run.id, WfWait.status == "active")):
                w.status, w.resolved_at = "cancelled", utcnow()

        self._commit(run, values=dict(status=status, exit_reason=reason, error_code=reason, error=message[:4000],
                                      finished_at=utcnow(), output_json=_dumps(out)),
                     transitions=[dict(kind="fail" if status == "failed" else "block", loop_node=run.loop,
                                       iteration=run.iteration, node=run.node, attempt=run.attempt, op_id=op_id,
                                       outcome=reason, note=message[:4000],
                                       decision_json=_dumps(extra) if extra else None)],
                     op=(op_id, "failed", None) if op_id else None, rows=rows, hook=close_waits)

    def _fail(self, run: RunView, code: str, message: str, op_id: str | None = None, status: str = "failed") -> None:
        self._terminal(run, status, code, message, op_id)

    def end(self, run_id: str, reason: str, message: str, status: str = "failed") -> bool:
        """End a run from outside its steps (a host's stop or cancel): the terminal status and exit reason with one
        terminal transition, committed against the run's current sequence (Conflict if it moved meanwhile); False
        if the run had already ended."""
        run = self.load(run_id)
        if run.status in TERMINAL:
            return False
        self._terminal(run, status, reason, message)
        return True

    async def _end(self, run: RunView, n: dict[str, Any]) -> None:
        reg = self.reg(run)
        h = reg.handlers[n["handler"]]
        reason = run.exit_reason or "done"
        op_id = self.op_id(run)
        self._op_started(run, run.node, h, op_id)  # type: ignore[arg-type]
        hc = HandlerContext(self, run, h, run.node, op_id, self.adapters(run.id), reason=reason)  # type: ignore[arg-type]
        status = h.statuses.get(reason)
        if status is None:
            self._fail(run, "no_terminal_status", f"{h.name} has no status for exit {reason!r}", op_id)
            return
        try:
            if h.seal is not None:
                if run.seal is None or run.seal.get("reason") != reason:
                    self._fail(run, "invalid_output", f"{h.name}: no sealed output for exit {reason!r}", op_id)
                    return
                res = h.run(hc, run.seal["output"])  # renders exactly the sealed snapshot
            else:
                res = h.run(hc)
            if inspect.isawaitable(res):
                res = await res
        except TransientError as exc:
            self._fail(run, "retry_exhausted", str(exc), op_id)
            return
        except Fail as exc:
            self._fail(run, exc.code, f"{run.node}: {exc}", op_id, status=exc.status)
            return
        output = {"status": status, "exitReason": reason, **(res.output or {})}
        if run.seal is not None:
            output["sealedAt"] = run.seal.get("at")
        self._commit(run, values=dict(status=status, finished_at=utcnow(), output_json=_dumps(output)),
                     transitions=[dict(kind="end", iteration=run.iteration, node=run.node, handler=h.name, op_id=op_id,
                                       outcome=reason, note=res.note or f"{reason} → {status}",
                                       decision_json=_dumps(res.decision) if res.decision else None)],
                     op=(op_id, "done", {"status": status}), artifacts=res.artifacts, node=run.node)

    # ------------------------------------------------------------------ agents
    def _memory(self, run_id: str, key: str) -> list[Any]:
        with self.db.read() as s:
            m = s.get(WfMemory, (run_id, key))
            return json.loads(m.notes_json) if m else []

    def remember(self, run_id: str, key: str, note: Any) -> None:
        """Append to one binding's private memory (role, Skill revision and node path in this run)."""
        with self.db.write() as s:
            m = s.get(WfMemory, (run_id, key))
            if m is None:
                m = WfMemory(run_id=run_id, role=key, notes_json="[]")
                s.add(m)
            notes = json.loads(m.notes_json)
            notes.append(note)
            m.notes_json, m.updated_at = _dumps(notes[-50:]), utcnow()

    @staticmethod
    def binding(role: str, skill: str, node_path: str) -> str:
        return f"{role}|{skill}|{node_path}"

    async def _agent(self, h: Handler, hc: HandlerContext) -> Result:
        if h.precheck is not None:
            pre = h.precheck(hc)
            if pre is not None:
                return pre
        reg = hc.registry
        role = h.role
        assert role is not None and h.output is not None
        node = find_node(hc.run.definition, hc.run.loop, hc.node)
        skill_ref = node.get("skill") or role.skill_ref
        pinned = (hc.run.resolved.get("_nodes") or {}).get(hc.node_path) or hc.run.resolved.get(h.name, {})
        if pinned.get("skill") != skill_ref or pinned.get("skill_sha256") != reg.skills.sha(skill_ref):
            raise Fail("skill_changed", f"{skill_ref} is not the Skill revision the run pinned")
        revoked = self.revoked.get(role.id, set())
        if "*" in revoked:
            raise Denied(f"the host policy revoked role {role.id}")
        skill_text = reg.skills.text(skill_ref)
        ports = hc.params()
        data = h.project(hc, ports) if h.project is not None else ports
        binding = self.binding(role.id, skill_ref, hc.node_path)
        legacy = not reg.init_state
        memkey = role.id if legacy else binding
        policy = self._policy(hc.run)

        def audit(action: str, status: str, payload: dict[str, Any]) -> str:
            rid = new_id()
            with self.db.write() as s:
                s.add(WfAudit(id=rid, run_id=hc.run.id, op_id=hc.op_id, attempt=hc.op_attempt or hc.run.attempt, role=role.id,
                              binding=binding, action=action, status=status, at=hc.now(), data_json=_dumps(payload)))
            return rid

        gw = ToolGateway(role, reg, hc.adapters, hc.run.inputs, artifacts=set(_artifact_ids(data)), skill_ref=skill_ref,
                         max_calls=None if legacy else policy["maxToolCalls"], audit=None if legacy else audit,
                         denied_tools=frozenset(revoked), run_id=hc.run.id, op_id=hc.op_id, binding=binding,
                         attempt=hc.op_attempt or hc.run.attempt)
        memory = self._memory(hc.run.id, memkey)
        feedback: list[str] = []
        replies: list[Any] = []
        requests: list[dict[str, Any]] = []
        outcome: str | None = None
        parsed: Any = None
        try:
            for _ in range(1 + self.output_retries):
                request = build_request(h, data, memory, skill_text, feedback, skill_ref, frozenset(revoked))
                requests.append(request)
                reply = await hc.adapters.model.invoke(request, gw)
                if gw.limit_hit:
                    raise ToolLimit(f"{role.id}: more than {gw.max_calls} tool calls in one invocation")
                replies.append(reply)
                feedback, parsed = self._check_reply(h, hc, reply)
                if not feedback:
                    outcome = reply["outcome"]
                    break
        finally:
            self._record_invocation(hc, h, gw, requests, replies, outcome, skill_ref)
        if feedback:
            raise InvalidOutput(f"{role.id}'s reply does not satisfy {h.name}: " + "; ".join(feedback))
        if isinstance(replies[-1], dict) and replies[-1].get("memory"):
            self.remember(hc.run.id, memkey, replies[-1]["memory"])
        res = h.run(hc, outcome, parsed)  # type: ignore[misc]
        return await res if inspect.isawaitable(res) else res

    def _check_reply(self, h: Handler, hc: HandlerContext, reply: Any) -> tuple[list[str], Any]:
        if not isinstance(reply, dict) or set(reply) - {"outcome", "data", "memory"}:
            return ["the reply is one object with outcome, data and (optionally) memory"], None
        if reply.get("outcome") not in h.outcomes:
            return [f"outcome must be one of {', '.join(h.outcomes)}"], None
        try:
            parsed = h.output.model_validate(reply.get("data") or {})  # type: ignore[union-attr]
        except pydantic.ValidationError as exc:
            return [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:8]], None
        problems = h.check(hc, reply["outcome"], parsed) if h.check else []
        return problems, parsed

    def _record_invocation(self, hc: HandlerContext, h: Handler, gw: ToolGateway, requests: list[dict[str, Any]],
                           replies: list[Any], outcome: str | None, skill_ref: str) -> None:
        role = h.role
        assert role is not None
        iid = new_id()
        with self.db.write() as s:
            s.add(WfInvocation(id=iid, run_id=hc.run.id, op_id=hc.op_id, node=hc.node, iteration=hc.run.iteration,
                               attempt=hc.op_attempt or hc.run.attempt, role=role.id, skill_ref=skill_ref,
                               skill_sha256=hc.registry.skills.sha(skill_ref),
                               tools_json=_dumps([t["name"] for t in (requests[0]["tools"] if requests else [])]),
                               artifacts_json=_dumps(sorted(gw.artifacts)), authz_json=_dumps(gw.decisions), outcome=outcome))
            s.add(WfTrace(invocation_id=iid, run_id=hc.run.id, request_json=_dumps(requests), replies_json=_dumps(replies)))

    # ------------------------------------------------------------------ waits and the event inbox
    async def _register_wait(self, run: RunView, n: dict[str, Any], h: Handler) -> None:
        """Persist the wait (and, the first time a resource is waited for, its absolute deadline) before yielding;
        the inbox is drained right after, so an event recorded earlier is processed before the run sleeps."""
        cfg = n["config"]
        op_id = self.op_id(run)
        hc = HandlerContext(self, run, h, run.node, op_id, self.adapters(run.id))  # type: ignore[arg-type]
        self._op_started(run, run.node, h, op_id)  # type: ignore[arg-type]
        try:
            full = h.correlate(hc)  # type: ignore[misc]
        except Fail as exc:
            self._fail(run, exc.code, f"{run.node}: {exc}", op_id, status=exc.status)
            return
        corr = {k: (full or {}).get(k) for k in cfg["correlateBy"]}
        if any(v in (None, "") for v in corr.values()):
            self._fail(run, "invalid_output", f"{run.node}: nothing to correlate by ({corr})", op_id)
            return
        dkey = h.deadline_key(hc) if h.deadline_key is not None else None
        deadline = (run.ledger.get("deadlines") or {}).get(dkey) if dkey else None
        kept = deadline is not None
        if deadline is None:
            deadline = hc.now() + cfg["timeoutSeconds"]
        wid = new_id()
        self._commit(run, values=dict(status="waiting"),
                     transitions=[dict(kind="wait", loop_node=run.loop, iteration=run.iteration, node=run.node,
                                       handler=h.name, op_id=op_id,
                                       decision_json=_dumps({"event": cfg["event"], "correlation": corr,
                                                             "timeoutSeconds": cfg["timeoutSeconds"], "deadline": deadline,
                                                             "deadlineKept": kept, **({"deadlineKey": dkey} if dkey else {})}),
                                       note=f"waiting for {cfg['event']}" + (" (original deadline)" if kept else ""))],
                     wait=dict(id=wid, run_id=run.id, op_id=op_id, node=run.node, iteration=run.iteration,  # type: ignore[arg-type]
                               event_type=cfg["event"], channel=run.channel, correlation_json=_dumps(corr), deadline=deadline,
                               status="active"),
                     ledger={"deadlines": {dkey: deadline}} if dkey and not kept else None)

    @staticmethod
    def _matches(corr: dict[str, Any], payload: dict[str, Any]) -> bool:
        return all(str(payload.get(k)) == str(v) for k, v in corr.items())

    def dedupe_key(self, type_: str, payload: dict[str, Any], channel: str = "live", account: str | None = None,
                   delivery_id: str | None = None) -> str:
        if delivery_id:
            return hashlib.sha256(f"{channel}|{account or ''}|{delivery_id}".encode()).hexdigest()
        spec = self._event_spec(type_)
        ident = {k: payload.get(k) for k in (spec.dedupe if spec else ())}
        return hashlib.sha256(f"{channel}|{type_}|{_dumps(ident)}".encode()).hexdigest()

    def _event_spec(self, type_: str) -> Any:
        for r in [self.registry, *self.releases.values()]:
            if type_ in r.events:
                return r.events[type_]
        return None

    def _clock_now(self, channel: str) -> float:
        if channel.startswith("fixture:"):
            try:
                return self.adapters(channel[8:]).clock.now().timestamp()
            except Exception:  # pragma: no cover - a fixture run without adapters
                pass
        return time.time()

    def _inbox_insert(self, type_: str, payload: dict[str, Any], channel: str, key: str, account: str | None,
                      delivery_id: str | None, at: float | None, status: str = "pending") -> tuple[str, bool]:
        """Persist one delivery in the inbox (once per key) with its inbox order and trusted commit time."""
        with self.db.write() as s:
            ex = s.scalar(select(WfEvent).where(WfEvent.dedupe_key == key))
            if ex is not None:
                ex.deliveries += 1
                return ex.id, True
            seq = (s.scalar(select(func.max(WfEvent.inbox_seq))) or 0) + 1
            eid = new_id()
            s.add(WfEvent(id=eid, type=type_, channel=channel, dedupe_key=key, payload_json=_dumps(payload), status=status,
                          deliveries=1, provider_account=account, delivery_id=delivery_id, inbox_seq=seq,
                          committed_at=at if at is not None else self._clock_now(channel)))
            return eid, False

    def _observe(self, hc: HandlerContext, type_: str, payload: dict[str, Any]) -> str:
        account = payload.get("providerAccount")
        did = "observation:" + hashlib.sha256(f"{hc.op_id}|{_dumps(payload)}".encode()).hexdigest()[:32]
        key = self.dedupe_key(type_, payload, hc.run.channel, account, did)
        eid, _ = self._inbox_insert(type_, dict(payload, observedBy=hc.op_id), hc.run.channel, key, account, did, hc.now())
        return eid

    async def deliver_event(self, type_: str, payload: dict[str, Any], channel: str = "live", *,
                            account: str | None = None, delivery_id: str | None = None,
                            at: float | None = None, drive: bool = True) -> dict[str, Any]:
        """Store an authenticated delivery in the inbox (deduplicated by provider account and delivery id, or by
        content without one) and resume the wait it matches, if one is active; otherwise it stays for a wait that
        registers later. Returns {"event", "duplicate", "resumed": [run ids], "status"}. `drive=False` leaves
        driving the resumed runs (`drive_resumed`) to the caller."""
        spec = self._event_spec(type_)
        if spec is None:
            raise ValueError(f"unknown event type {type_!r}")
        if account is not None:
            payload = dict(payload, providerAccount=account)
        key = self.dedupe_key(type_, payload, channel, account, delivery_id)
        eid, dup = self._inbox_insert(type_, payload, channel, key, account, delivery_id, at)
        if dup:
            with self.db.read() as s:
                return {"event": eid, "duplicate": True, "resumed": [], "status": s.get(WfEvent, eid).status}  # type: ignore[union-attr]
        with self.db.read() as s:
            waits = [(w.id, w.run_id, json.loads(w.correlation_json))
                     for w in s.scalars(select(WfWait).where(WfWait.event_type == type_, WfWait.channel == channel,
                                                   WfWait.status == "active"))]
        resumed: list[str] = []
        for wid, rid, corr in waits:
            if self._matches(corr, payload):
                await self._match_pending(rid, drive)
                with self.db.read() as s:
                    e = s.get(WfEvent, eid)
                    if e is not None and e.status == "consumed":
                        resumed.append(rid)
                        break
        if (not resumed and spec.acknowledge is not None and payload.get("runId")
                and self._channel_of_run(str(payload["runId"])) == channel):
            await self._acknowledge(spec, eid, payload)
        with self.db.read() as s:
            st = s.get(WfEvent, eid).status  # type: ignore[union-attr]
        if drive:
            await self.drive_resumed(resumed)
        return {"event": eid, "duplicate": False, "resumed": resumed, "status": st}

    async def drive_resumed(self, resumed: list[str]) -> None:
        for rid in resumed:
            await self.drive(rid)
            root = self.root_of(rid)
            if root != rid:  # a child invocation resumed: its callers continue with its return
                await self.drive(root)

    def _channel_of_run(self, run_id: str) -> str | None:
        with self.db.read() as s:
            r = s.get(WfRun, run_id)
            return channel_of(r.id, r.mode) if r else None

    async def _acknowledge(self, spec: Any, eid: str, payload: dict[str, Any]) -> None:
        rid = str(payload["runId"])
        async with self._lock(rid):
            try:
                run = self.load(rid)
            except KeyError:
                return
            own = self.releases.get(run.registry)  # the run's pinned release acknowledges its own events
            own_spec = own.events.get(spec.type) if own is not None else None
            if own_spec is not None and own_spec.acknowledge is not None:
                spec = own_spec
            note, decision = spec.acknowledge(run, payload)
            with self.db.write() as s:
                seq = (s.scalar(select(WfTransition.seq).where(WfTransition.run_id == rid)
                                .order_by(WfTransition.seq.desc()).limit(1)) or 0)
                s.add(WfTransition(run_id=rid, seq=seq + 1, kind="event", loop_node=run.loop, iteration=run.iteration,
                                   node=run.node, outcome=spec.type, note=note, decision_json=_dumps(decision)))
                e = s.get(WfEvent, eid)
                assert e is not None
                e.status, e.run_id, e.note, e.handled_at = "acknowledged", rid, note, utcnow()

    async def _resume(self, run_id: str, wait_id: str, event_id: str) -> bool:
        """Resolve the active wait with one inbox event (eligible: committed by the deadline); False if the handler
        does not confirm it (it is ignored and the wait stays active) or the run moved."""
        async with self._lock(run_id):
            with self.db.read() as s:
                w = s.get(WfWait, wait_id)
                e = s.get(WfEvent, event_id)
                if w is None or e is None or w.status != "active" or e.status != "pending":
                    return False
                if e.committed_at is not None and e.committed_at > w.deadline:
                    return False  # recorded after the deadline: audit only
                payload = json.loads(e.payload_json)
                wop = w.op_id
            run = self.load(run_id)
            if run.status != "waiting" or run.node != w.node or run.iteration != w.iteration:
                return False
            if run.definition.get("schemaVersion") in (3, 4):
                from .native import runtime

                return await runtime.resume_wait(self, run, wait_id, event_id, wop, payload)
            n = find_node(run.definition, run.loop, run.node)  # type: ignore[arg-type]
            h = self.reg(run).handlers[n["handler"]]
            hc = HandlerContext(self, run, h, run.node, wop, self.adapters(run_id), payload=payload)  # type: ignore[arg-type]
            try:
                res = await h.resolve(hc, payload)  # type: ignore[misc]
                if res is None:  # unrelated, stale or not confirmed by the adapter: the run keeps waiting
                    with self.db.write() as s:
                        ev = s.get(WfEvent, event_id)
                        assert ev is not None
                        ev.status, ev.note, ev.handled_at = "ignored", hc.decisions.get("note", "not confirmed"), utcnow()
                        ev.run_id = run_id
                    return False
                patch = self._accept(self.reg(run), h, n, res)
            except (InvalidOutput, pydantic.ValidationError) as exc:
                self._fail(run, "invalid_output", f"{run.node}: {exc}", wop)
                return False
            except Fail as exc:
                self._fail(run, exc.code, f"{run.node}: {exc}", wop, status=exc.status)
                return False
            except EffectUnknown as exc:
                self._terminal(run, "blocked", EFFECT_UNKNOWN, f"{run.node}: {exc}", wop, extra={"effectKey": exc.key})
                return False
            except TransientError as exc:
                log.warning("run %s: resolving %s failed (%s); the event stays pending", run_id, event_id, exc)
                return False
            try:
                await self._advance(run, n, h, res, patch, wop, extra={"wait_done": (wait_id, "resolved", event_id)},
                                    kind_hint="resume")
            except Conflict:
                return False
            return True

    def _eligible(self, run_id: str) -> tuple[str | None, list[str]]:
        """The active wait of a run and the pending inbox events that match it, in inbox order, committed by its
        deadline."""
        with self.db.read() as s:
            w = s.scalar(select(WfWait).where(WfWait.run_id == run_id, WfWait.status == "active"))
            if w is None:
                return None, []
            corr = json.loads(w.correlation_json)
            out = [e.id for e in s.scalars(
                select(WfEvent).where(WfEvent.type == w.event_type, WfEvent.channel == w.channel, WfEvent.status == "pending")
                .order_by(WfEvent.inbox_seq, WfEvent.received_at))
                if self._matches(corr, json.loads(e.payload_json)) and (e.committed_at is None or e.committed_at <= w.deadline)]
            return w.id, out

    async def _match_pending(self, run_id: str, drive: bool = True) -> bool:
        wid, events = self._eligible(run_id)
        for eid in events:
            if wid is None:
                break
            if await self._resume(run_id, wid, eid):
                if drive:
                    await self.drive(run_id)
                return True
        return False

    async def _expire(self, run_id: str) -> bool:
        """Time out a run's active wait if its deadline passed on the run's clock, after draining every eligible event
        (an event recorded by the deadline, including at it, wins); serialized with event consumption by the run lock
        and the run sequence."""
        with self.db.read() as s:
            w = s.scalar(select(WfWait).where(WfWait.run_id == run_id, WfWait.status == "active"))
            if w is None:
                return False
            wid, deadline, etype = w.id, w.deadline, w.event_type
        try:
            ad = self.adapters(run_id)
        except Exception:
            return False
        if ad.clock.now().timestamp() < deadline:
            return False
        while True:
            if await self._match_pending(run_id):
                return True
            async with self._lock(run_id):
                if self._eligible(run_id)[1]:
                    continue  # an eligible event was recorded meanwhile: it is processed before the timeout
                run = self.load(run_id)
                with self.db.read() as s:
                    w = s.get(WfWait, wid)
                    if w is None or w.status != "active" or run.status != "waiting":
                        return False
                    op_id = w.op_id
                if run.definition.get("schemaVersion") in (3, 4):
                    from .native import runtime

                    if not runtime.expire_wait(self, run, wid, op_id, deadline, ad.clock.now().timestamp(), etype):
                        return False
                    break
                n = find_node(run.definition, run.loop, run.node)  # type: ignore[arg-type]
                h = self.reg(run).handlers[n["handler"]]
                res = Result("timeout", note=f"no matching {etype} by the deadline",
                             decision={"deadline": deadline, "at": ad.clock.now().timestamp()})
                try:
                    await self._advance(run, n, h, res, {}, op_id, extra={"wait_done": (wid, "timed_out", None)},
                                        kind_hint="timeout")
                except Conflict:
                    return False
            await self.drive(run_id)
            return True

    async def tick(self, *, exclude_roots: set[str] | None = None) -> list[str]:
        """Time out the waits whose deadline passed on their run's clock; the runs that moved."""
        with self.db.read() as s:
            rids = sorted({w.run_id for w in s.scalars(select(WfWait).where(WfWait.status == "active"))})
        moved: list[str] = []
        for rid in rids:
            if exclude_roots and self.root_of(rid) in exclude_roots:
                continue
            if await self._expire(rid):
                moved.append(rid)
                root = self.root_of(rid)
                if root != rid:
                    await self.drive(root)
        return moved

    async def recover(self, *, exclude_roots: set[str] | None = None) -> dict[str, list[str]]:
        """After a restart: drive the runs that were running from their checkpoints (a sealed exit renders its seal)
        and drain the inbox of waiting runs."""
        with self.db.read() as s:
            running = list(s.scalars(select(WfRun.id).where(WfRun.status == "running")))
            waiting = list(s.scalars(select(WfRun.id).where(WfRun.status == "waiting")))
            # composition: a child invocation is driven through its root, which settles the whole tree (a sealed
            # return its caller missed is delivered, never rerun); a waiting caller of child invocations is a root too
            kids = {r.id: r.root_id for r in s.scalars(select(WfRun).where(WfRun.status.in_(("running", "waiting")),
                                                                           WfRun.parent_id.is_not(None)))}
            callers = set(s.scalars(select(WfRun.parent_id).where(WfRun.parent_id.in_(waiting)))) if waiting else set()
            roots = [kids[r] or r for r in [*running, *waiting] if r in kids]
            roots += [s.get(WfRun, r).root_id or r for r in waiting if r in callers]  # type: ignore[union-attr]
        running = list(dict.fromkeys([r for r in running if r not in kids] + roots))
        waiting = [r for r in waiting if r not in kids and r not in running]
        if exclude_roots:  # the host already committed a stop for these trees, even if cancellation needs a retry
            running = [r for r in running if r not in exclude_roots]
            waiting = [r for r in waiting if r not in exclude_roots]
        out: dict[str, list[str]] = {"resumed": [], "matched": []}
        for rid in running:
            try:
                await self.drive(rid)
                out["resumed"].append(rid)
            except Exception as exc:  # pragma: no cover - one bad run must not stop the others
                log.warning("workflow run %s did not resume: %s", rid, exc)
        for rid in waiting:
            try:
                if await self._match_pending(rid) or await self._expire(rid):
                    out["matched"].append(rid)
            except Exception as exc:  # pragma: no cover
                log.warning("workflow run %s: %s", rid, exc)
        return out


def _artifact_ids(v: Any) -> list[str]:
    out: list[str] = []
    if isinstance(v, dict):
        for k, x in v.items():
            if k == "artifact" and isinstance(x, str):
                out.append(x)
            else:
                out.extend(_artifact_ids(x))
    elif isinstance(v, list):
        for x in v:
            out.extend(_artifact_ids(x))
    return out
