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
import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

import pydantic
from sqlalchemy import select, update

from ..db import Database, new_id, utcnow
from ..models import (WfArtifact, WfEvent, WfInvocation, WfMemory, WfOperation, WfRun, WfTrace, WfTransition,
                      WfWait)
from .adapters import Adapters, InvalidOutput, TransientError
from .definition import BUDGET_EXHAUSTED, find_node, handlers_used, validate
from .fields import FIELDS, check_value, load
from .isolation import Denied, ToolGateway, build_request
from .registry import Handler, Registry, Result, default_registry

log = logging.getLogger(__name__)
TERMINAL = ("completed", "partial", "blocked", "failed")


class Conflict(Exception):
    """Another driver advanced the run first (the conditional update matched no row)."""


class DefinitionError(ValueError):
    def __init__(self, problems: list[dict[str, Any]]):
        super().__init__("; ".join(f"{p['path']}: {p['message']}" for p in problems[:5]))
        self.problems = problems


class Fail(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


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

    @property
    def channel(self) -> str:
        return channel_of(self.id, self.mode)

    @classmethod
    def of(cls, r: WfRun) -> "RunView":
        return cls(r.id, json.loads(r.definition_json), json.loads(r.resolved_json), json.loads(r.inputs_json),
                   json.loads(r.state_json), r.status, r.loop_node, r.node, r.iteration, r.attempt, r.version,
                   r.exit_reason, r.mode, bool(r.autopilot))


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

    @property
    def iteration(self) -> int:
        return self.run.iteration

    @property
    def inputs(self) -> dict[str, Any]:
        return self.run.inputs

    def raw(self, name: str) -> Any:
        """A field's plain JSON value: a run input, or the current scope's state."""
        return self.run.inputs.get(name) if FIELDS[name].input else self.run.state.get(name)

    def get(self, name: str) -> Any:
        return load(name, self.raw(name))

    def view(self, name: str) -> Any:
        return self.engine.registry.views[name].fn(self)

    def param(self, p: str) -> Any:
        """The value of handler parameter `p` through the node's mapping (or the registry's default)."""
        node = find_node(self.run.definition, self.run.loop, self.node)
        src = (node.get("inputs") or {}).get(p) or self.handler.inputs[p]
        return self.view(src[5:]) if src.startswith("view:") else self.raw(src)

    async def once(self, key: str, create: Callable, find: Callable | None = None) -> dict[str, Any]:
        """An external write made once per logical operation: the identity recorded under (operation, key), else the
        one the provider already has for this key (an earlier attempt that crashed before recording it), else
        `create()`; the identity is recorded as soon as it exists."""
        return await self.engine._once(self.run.id, self.op_id, key, create, find)


class Engine:
    def __init__(self, db: Database, registry: Registry | None = None,
                 adapters_factory: Callable[[WfRun], Adapters] | None = None,
                 max_retries: int = 2, output_retries: int = 1):
        self.db = db
        self.registry = registry or default_registry()
        self.adapters_factory = adapters_factory
        self.max_retries = max_retries  # infrastructure retries of one node, within its iteration and operation
        self.output_retries = output_retries  # an agent's reply refused by its contract is asked again this often
        self._adapters: dict[str, Adapters] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------ adapters
    def attach(self, run_id: str, adapters: Adapters) -> None:
        self._adapters[run_id] = adapters
        world = adapters.world
        if world is not None and hasattr(world, "to_json"):
            world.on_change = lambda: self._save_world(run_id, world)

    def adapters(self, run_id: str) -> Adapters:
        if run_id not in self._adapters:
            if self.adapters_factory is None:
                raise RuntimeError(f"no adapters for run {run_id}")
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
    def check(self, definition: dict[str, Any]) -> None:
        p = validate(definition, self.registry)
        if p.errors:
            raise DefinitionError(p.errors)

    def start(self, definition: dict[str, Any], inputs: dict[str, Any], *, mode: str, adapters: Adapters | None = None,
              fixture: str | None = None, adapter_spec: dict[str, Any] | None = None, autopilot: bool = False,
              world: Any = None) -> str:
        """A new run of `definition` (validated first: nothing starts from an invalid graph) pinned with the handler,
        role and Skill revisions it resolves to."""
        self.check(definition)
        clean: dict[str, Any] = {}
        for k, v in inputs.items():
            f = FIELDS.get(k)
            if f is None or not f.input:
                raise DefinitionError([{"path": f"inputs.{k}", "message": f"{k!r} is not a run input"}])
            try:
                clean[k] = check_value(k, v)
            except pydantic.ValidationError as exc:
                raise DefinitionError([{"path": f"inputs.{k}", "message": str(exc.errors()[0]["msg"])}])
        used = handlers_used(definition)
        needed = sorted({src for h in used for src in self.registry.handlers[h].inputs.values()
                         if not src.startswith("view:") and FIELDS[src].input} - set(clean))
        if needed:
            raise DefinitionError([{"path": "inputs", "message": "missing run inputs: " + ", ".join(needed)}])
        rid = new_id()
        world = world if world is not None else (adapters.world if adapters else None)
        with self.db.write() as s:
            s.add(WfRun(id=rid, wf_id=definition["id"], revision=definition["revision"], definition_json=_dumps(definition),
                        resolved_json=_dumps(self.registry.resolved(used)), mode=mode, fixture=fixture,
                        adapter_json=_dumps(adapter_spec or {}), inputs_json=_dumps(clean), state_json="{}",
                        world_json=_dumps(world.to_json()) if world is not None and hasattr(world, "to_json") else None,
                        status="running", node=definition["entry"], iteration=0, attempt=1, version=0,
                        autopilot=autopilot))
            s.add(WfTransition(run_id=rid, seq=1, kind="start", node=definition["entry"], iteration=0,
                               decision_json=_dumps({"revision": definition["revision"], "mode": mode,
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

    # ------------------------------------------------------------------ the commit (checkpoint)
    def _commit(self, run: RunView, *, values: dict[str, Any], transitions: list[dict[str, Any]],
                op: tuple[str, str, Any] | None = None, artifacts: list[dict[str, Any]] | None = None,
                wait: dict[str, Any] | None = None, wait_done: tuple[str, str, str | None] | None = None,
                node: str | None = None) -> None:
        world = self._adapters.get(run.id).world if run.id in self._adapters else None
        with self.db.write() as s:
            vals = dict(values, version=run.version + 1, updated_at=utcnow())
            if world is not None and hasattr(world, "to_json"):
                vals["world_json"] = _dumps(world.to_json())
            res = s.execute(update(WfRun).where(WfRun.id == run.id, WfRun.version == run.version).values(**vals))
            if res.rowcount != 1:
                raise Conflict(run.id)
            seq = (s.scalar(select(WfTransition.seq).where(WfTransition.run_id == run.id)
                            .order_by(WfTransition.seq.desc()).limit(1)) or 0)
            for t in transitions:
                seq += 1
                s.add(WfTransition(run_id=run.id, seq=seq, **t))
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
                assert w is not None and w.status == "active"
                w.status, w.event_id, w.resolved_at = wstatus, event_id, utcnow()
                if event_id:
                    e = s.get(WfEvent, event_id)
                    if e is not None:
                        e.status, e.run_id, e.wait_id, e.handled_at = "consumed", run.id, wid, utcnow()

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

    # ------------------------------------------------------------------ driving
    def op_id(self, run: RunView) -> str:
        return f"{run.id}:{run.loop or '-'}:{run.iteration}:{run.node}"

    async def drive(self, run_id: str, *, max_steps: int = 500, until: Callable[[RunView], bool] | None = None) -> str:
        """Run `run_id` from its checkpoint until it waits or ends (or `until(run)` holds before a step); its status."""
        for _ in range(max_steps):
            async with self._lock(run_id):
                run = self.load(run_id)
                if run.status != "running" or (until is not None and until(run)):
                    break
                try:
                    await self._step(run)
                except Conflict:
                    log.info("run %s was advanced by another driver", run_id)
                    break
        status = self.load(run_id).status
        if status == "waiting":
            await self._match_pending(run_id)
            status = self.load(run_id).status
        return status

    async def _step(self, run: RunView) -> None:
        d = run.definition
        if run.loop is None:
            n = d["nodes"][run.node]
            if n["kind"] == "loop":
                self._commit(run, values=dict(loop_node=run.node, node=n["entry"], iteration=1, attempt=1, state_json="{}",
                                              exit_reason=None),
                             transitions=[dict(kind="enter", loop_node=run.node, iteration=1, node=n["entry"],
                                               note=f"iteration 1 of at most {n['maxIterations']}",
                                               route_json=_dumps({"node": n["entry"]}))])
                return
            if n["kind"] == "end":
                await self._end(run, n)
                return
        n = find_node(d, run.loop, run.node)
        h = self.registry.handlers[n["handler"]]
        if n["kind"] == "wait":
            await self._register_wait(run, n, h)
            return
        op_id = self.op_id(run)
        hc = HandlerContext(self, run, h, run.node, op_id, self.adapters(run.id))  # type: ignore[arg-type]
        retries = run.attempt - 1
        while True:
            self._op_started(run, run.node, h, op_id)  # type: ignore[arg-type]
            try:
                res = await (self._agent(h, hc) if h.kind == "agent" else h.run(hc))  # type: ignore[misc]
                patch = self._accept(h, res)
                break
            except TransientError as exc:
                retries += 1
                if retries > self.max_retries:
                    self._fail(run, "INFRA_RETRIES_EXHAUSTED", f"{run.node}: {exc} (after {self.max_retries} retries)", op_id)
                    return
                self._commit(run, values=dict(attempt=retries + 1),
                             transitions=[dict(kind="retry", loop_node=run.loop, iteration=run.iteration, node=run.node,
                                               handler=h.name, attempt=retries, op_id=op_id, note=f"infrastructure: {exc}")])
                run = self.load(run.id)
                hc.run = run
            except Fail as exc:
                self._fail(run, exc.code, f"{run.node}: {exc}", op_id)
                return
            except (InvalidOutput, pydantic.ValidationError) as exc:
                self._fail(run, "INVALID_OUTPUT", f"{run.node}: {exc}", op_id)
                return
            except Denied as exc:
                self._fail(run, "ACCESS_DENIED", f"{run.node}: {exc}", op_id)
                return
        self._advance(run, n, h, res, patch, op_id)

    def _accept(self, h: Handler, res: Any) -> dict[str, Any]:
        """The result's state patch, checked against the registry (raises InvalidOutput)."""
        if not isinstance(res, Result):
            raise InvalidOutput(f"{h.name} returned no result")
        if res.outcome not in h.outcomes:
            raise InvalidOutput(f"{h.name}: {res.outcome!r} is not one of its outcomes")
        patch: dict[str, Any] = {}
        for k, v in res.updates.items():
            if k not in h.writes:
                raise InvalidOutput(f"{h.name} may not write {k!r}")
            try:
                patch[k] = check_value(k, v)
            except pydantic.ValidationError as exc:
                raise InvalidOutput(f"{h.name}: {k}: {exc.errors()[0]['msg']}")
        return patch

    def _advance(self, run: RunView, n: dict[str, Any], h: Handler, res: Result, patch: dict[str, Any], op_id: str,
                 extra: dict[str, Any] | None = None, kind_hint: str | None = None) -> None:
        d = run.definition
        route = n["next"][res.outcome]
        state = {**run.state, **patch}
        vals: dict[str, Any] = dict(attempt=1, status="running")
        taken: dict[str, Any] = dict(route)
        kind = "node"
        note = res.note
        if "node" in route:
            vals["node"] = route["node"]
        elif "repeat" in route:
            loop = d["nodes"][run.loop]
            if run.iteration >= loop["maxIterations"]:
                kind = "exit"
                taken = {"exit": BUDGET_EXHAUSTED, "requested": route, "to": loop["next"][BUDGET_EXHAUSTED]}
                vals |= dict(loop_node=None, node=loop["next"][BUDGET_EXHAUSTED], exit_reason=BUDGET_EXHAUSTED)
                note = (note + "; " if note else "") + f"iteration {run.iteration} = maxIterations: {BUDGET_EXHAUSTED}"
            else:
                kind = "repeat"
                carry = loop.get("carry") or []
                state = {k: state[k] for k in carry if k in state}
                vals |= dict(node=route["repeat"], iteration=run.iteration + 1)
                taken["iteration"] = run.iteration + 1
        else:
            loop = d["nodes"][run.loop]
            kind = "exit"
            taken["to"] = loop["next"][route["exit"]]
            vals |= dict(loop_node=None, node=loop["next"][route["exit"]], exit_reason=route["exit"])
        vals["state_json"] = _dumps(state)
        tr = dict(kind=kind_hint or kind, loop_node=run.loop, iteration=run.iteration, node=run.node, handler=h.name,
                  attempt=run.attempt, op_id=op_id, outcome=res.outcome, route_json=_dumps(taken), patch_json=_dumps(patch),
                  decision_json=_dumps(res.decision) if res.decision else None, note=note or None)
        self._commit(run, values=vals, transitions=[tr], op=(op_id, "done", {"outcome": res.outcome}),
                     artifacts=res.artifacts, node=run.node, **(extra or {}))

    def _fail(self, run: RunView, code: str, message: str, op_id: str | None = None) -> None:
        self._commit(run, values=dict(status="failed", error_code=code, error=message[:4000], finished_at=utcnow(),
                                      output_json=_dumps({"status": "failed", "errorCode": code, "error": message[:4000],
                                                          "lastVerifiedState": run.state})),
                     transitions=[dict(kind="fail", loop_node=run.loop, iteration=run.iteration, node=run.node,
                                       attempt=run.attempt, op_id=op_id, outcome=code, note=message[:4000])],
                     op=(op_id, "failed", None) if op_id else None)

    async def _end(self, run: RunView, n: dict[str, Any]) -> None:
        h = self.registry.handlers[n["handler"]]
        reason = run.exit_reason or "done"
        op_id = self.op_id(run)
        self._op_started(run, run.node, h, op_id)  # type: ignore[arg-type]
        hc = HandlerContext(self, run, h, run.node, op_id, self.adapters(run.id))  # type: ignore[arg-type]
        status = h.statuses.get(reason)
        if status is None:
            self._fail(run, "NO_TERMINAL_STATUS", f"{h.name} has no status for exit {reason!r}", op_id)
            return
        try:
            res: Result = await h.run(hc)
        except TransientError as exc:
            self._fail(run, "INFRA_RETRIES_EXHAUSTED", str(exc), op_id)
            return
        output = {"status": status, "exitReason": reason, **(res.output or {})}
        self._commit(run, values=dict(status=status, finished_at=utcnow(), output_json=_dumps(output)),
                     transitions=[dict(kind="end", iteration=run.iteration, node=run.node, handler=h.name, op_id=op_id,
                                       outcome=reason, note=res.note or f"{reason} → {status}",
                                       decision_json=_dumps(res.decision) if res.decision else None)],
                     op=(op_id, "done", {"status": status}), artifacts=res.artifacts, node=run.node)

    # ------------------------------------------------------------------ agents
    def _memory(self, run_id: str, role: str) -> list[Any]:
        with self.db.read() as s:
            m = s.get(WfMemory, (run_id, role))
            return json.loads(m.notes_json) if m else []

    def remember(self, run_id: str, role: str, note: Any) -> None:
        with self.db.write() as s:
            m = s.get(WfMemory, (run_id, role))
            if m is None:
                m = WfMemory(run_id=run_id, role=role, notes_json="[]")
                s.add(m)
            notes = json.loads(m.notes_json)
            notes.append(note)
            m.notes_json, m.updated_at = _dumps(notes[-50:]), utcnow()

    async def _agent(self, h: Handler, hc: HandlerContext) -> Result:
        if h.precheck is not None:
            pre = h.precheck(hc)
            if pre is not None:
                return pre
        role = h.role
        assert role is not None and h.output is not None
        pinned = hc.run.resolved.get(h.name, {})
        skill_text = self.registry.skills.text(role.skill_ref)
        if pinned.get("skill") != role.skill_ref or pinned.get("skill_sha256") != self.registry.skills.sha(role.skill_ref):
            raise Fail("SKILL_REVISION_CHANGED", f"{role.skill_ref} is not the Skill revision the run pinned")
        data = {p: hc.param(p) for p in h.inputs}
        gw = ToolGateway(role, self.registry, hc.adapters, hc.run.inputs, artifacts=set(_artifact_ids(data)))
        memory = self._memory(hc.run.id, role.id)
        feedback: list[str] = []
        replies: list[Any] = []
        requests: list[dict[str, Any]] = []
        outcome: str | None = None
        parsed: Any = None
        try:
            for _ in range(1 + self.output_retries):
                request = build_request(h, data, memory, skill_text, feedback)
                requests.append(request)
                reply = await hc.adapters.model.invoke(request, gw)
                replies.append(reply)
                feedback, parsed = self._check_reply(h, hc, reply)
                if not feedback:
                    outcome = reply["outcome"]
                    break
        finally:
            self._record_invocation(hc, h, gw, requests, replies, outcome)
        if feedback:
            raise InvalidOutput(f"{role.id}'s reply does not satisfy {h.name}: " + "; ".join(feedback))
        if isinstance(replies[-1], dict) and replies[-1].get("memory"):
            self.remember(hc.run.id, role.id, replies[-1]["memory"])
        return h.run(hc, outcome, parsed)  # type: ignore[misc]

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
                           replies: list[Any], outcome: str | None) -> None:
        role = h.role
        assert role is not None
        iid = new_id()
        with self.db.write() as s:
            s.add(WfInvocation(id=iid, run_id=hc.run.id, op_id=hc.op_id, node=hc.node, iteration=hc.run.iteration,
                               attempt=hc.run.attempt, role=role.id, skill_ref=role.skill_ref,
                               skill_sha256=self.registry.skills.sha(role.skill_ref),
                               tools_json=_dumps([t["name"] for t in (requests[0]["tools"] if requests else [])]),
                               artifacts_json=_dumps(sorted(gw.artifacts)), authz_json=_dumps(gw.decisions), outcome=outcome))
            s.add(WfTrace(invocation_id=iid, run_id=hc.run.id, request_json=_dumps(requests), replies_json=_dumps(replies)))

    # ------------------------------------------------------------------ waits and events
    async def _register_wait(self, run: RunView, n: dict[str, Any], h: Handler) -> None:
        cfg = n["config"]
        op_id = self.op_id(run)
        hc = HandlerContext(self, run, h, run.node, op_id, self.adapters(run.id))  # type: ignore[arg-type]
        self._op_started(run, run.node, h, op_id)  # type: ignore[arg-type]
        full = h.correlate(hc)  # type: ignore[misc]
        corr = {k: full.get(k) for k in cfg["correlateBy"]}
        if any(v in (None, "") for v in corr.values()):
            self._fail(run, "INVALID_OUTPUT", f"{run.node}: nothing to correlate by ({corr})", op_id)
            return
        deadline = hc.adapters.clock.now().timestamp() + cfg["timeoutSeconds"]
        wid = new_id()
        self._commit(run, values=dict(status="waiting"),
                     transitions=[dict(kind="wait", loop_node=run.loop, iteration=run.iteration, node=run.node,
                                       handler=h.name, op_id=op_id,
                                       decision_json=_dumps({"event": cfg["event"], "correlation": corr,
                                                             "timeoutSeconds": cfg["timeoutSeconds"]}),
                                       note=f"waiting for {cfg['event']}")],
                     wait=dict(id=wid, run_id=run.id, op_id=op_id, node=run.node, iteration=run.iteration,  # type: ignore[arg-type]
                               event_type=cfg["event"], channel=run.channel, correlation_json=_dumps(corr), deadline=deadline, status="active"))

    @staticmethod
    def _matches(corr: dict[str, Any], payload: dict[str, Any]) -> bool:
        return all(str(payload.get(k)) == str(v) for k, v in corr.items())

    def dedupe_key(self, type_: str, payload: dict[str, Any], channel: str = "live") -> str:
        spec = self.registry.events[type_]
        ident = {k: payload.get(k) for k in spec.dedupe}
        return hashlib.sha256(f"{channel}|{type_}|{_dumps(ident)}".encode()).hexdigest()

    async def deliver_event(self, type_: str, payload: dict[str, Any], channel: str = "live") -> dict[str, Any]:
        """Store an event (once per content) and resume the wait it matches, if one is active; else keep it for a wait
        that registers later. Returns {"event", "duplicate", "resumed": [run ids], "status"}."""
        spec = self.registry.events.get(type_)
        if spec is None:
            raise ValueError(f"unknown event type {type_!r}")
        key = self.dedupe_key(type_, payload, channel)
        with self.db.write() as s:
            ex = s.scalar(select(WfEvent).where(WfEvent.dedupe_key == key))
            if ex is not None:
                ex.deliveries += 1
                return {"event": ex.id, "duplicate": True, "resumed": [], "status": ex.status}
            eid = new_id()
            s.add(WfEvent(id=eid, type=type_, channel=channel, dedupe_key=key, payload_json=_dumps(payload), status="pending", deliveries=1))
        with self.db.read() as s:
            waits = [(w.id, w.run_id, json.loads(w.correlation_json))
                     for w in s.scalars(select(WfWait).where(WfWait.event_type == type_, WfWait.channel == channel,
                                                   WfWait.status == "active"))]
        resumed: list[str] = []
        for wid, rid, corr in waits:
            if self._matches(corr, payload) and await self._resume(rid, wid, eid):
                resumed.append(rid)
                break
        if (not resumed and spec.acknowledge is not None and payload.get("runId")
                and self._channel_of_run(str(payload["runId"])) == channel):
            await self._acknowledge(spec, eid, payload)
        with self.db.read() as s:
            st = s.get(WfEvent, eid).status  # type: ignore[union-attr]
        for rid in resumed:
            await self.drive(rid)
        return {"event": eid, "duplicate": False, "resumed": resumed, "status": st}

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
        async with self._lock(run_id):
            with self.db.read() as s:
                w = s.get(WfWait, wait_id)
                e = s.get(WfEvent, event_id)
                if w is None or e is None or w.status != "active" or e.status != "pending":
                    return False
                payload = json.loads(e.payload_json)
            run = self.load(run_id)
            if run.status != "waiting" or run.node != w.node or run.iteration != w.iteration:
                return False
            n = find_node(run.definition, run.loop, run.node)  # type: ignore[arg-type]
            h = self.registry.handlers[n["handler"]]
            hc = HandlerContext(self, run, h, run.node, w.op_id, self.adapters(run_id), payload=payload)  # type: ignore[arg-type]
            try:
                res = await h.resolve(hc, payload)  # type: ignore[misc]
                if res is None:  # the adapter does not confirm it: the run keeps waiting
                    with self.db.write() as s:
                        ev = s.get(WfEvent, event_id)
                        assert ev is not None
                        ev.status, ev.note, ev.handled_at = "rejected", hc.decisions.get("note", "not confirmed"), utcnow()
                    return False
                patch = self._accept(h, res)
            except (InvalidOutput, pydantic.ValidationError) as exc:
                self._fail(run, "INVALID_OUTPUT", f"{run.node}: {exc}", w.op_id)
                return False
            except TransientError as exc:
                log.warning("run %s: resolving %s failed (%s); the event stays pending", run_id, event_id, exc)
                return False
            self._advance(run, n, h, res, patch, w.op_id, extra={"wait_done": (wait_id, "resolved", event_id)},
                          kind_hint="resume")
            return True

    async def _match_pending(self, run_id: str) -> bool:
        with self.db.read() as s:
            w = s.scalar(select(WfWait).where(WfWait.run_id == run_id, WfWait.status == "active"))
            if w is None:
                return False
            wid, corr = w.id, json.loads(w.correlation_json)
            pending = [(e.id, json.loads(e.payload_json)) for e in s.scalars(
                select(WfEvent).where(WfEvent.type == w.event_type, WfEvent.channel == w.channel, WfEvent.status == "pending").order_by(WfEvent.received_at))]
        for eid, payload in pending:
            if self._matches(corr, payload) and await self._resume(run_id, wid, eid):
                await self.drive(run_id)
                return True
        return False

    async def tick(self) -> list[str]:
        """Time out the waits whose deadline passed on their run's clock; the runs that moved."""
        with self.db.read() as s:
            waits = [(w.id, w.run_id, w.deadline) for w in s.scalars(select(WfWait).where(WfWait.status == "active"))]
        moved: list[str] = []
        for wid, rid, deadline in waits:
            try:
                ad = self.adapters(rid)
            except Exception:
                continue
            if ad.clock.now().timestamp() < deadline:
                continue
            async with self._lock(rid):
                run = self.load(rid)
                with self.db.read() as s:
                    w = s.get(WfWait, wid)
                    if w is None or w.status != "active" or run.status != "waiting":
                        continue
                    op_id = w.op_id
                n = find_node(run.definition, run.loop, run.node)  # type: ignore[arg-type]
                h = self.registry.handlers[n["handler"]]
                res = Result("timeout", note=f"no matching {w.event_type} within {n['config']['timeoutSeconds']} s",
                             decision={"deadline": deadline})
                self._advance(run, n, h, res, {}, op_id, extra={"wait_done": (wid, "timed_out", None)}, kind_hint="timeout")
            moved.append(rid)
            await self.drive(rid)
        return moved

    async def recover(self) -> dict[str, list[str]]:
        """After a restart: drive the runs that were running from their checkpoints and match the events that arrived
        for waiting runs."""
        with self.db.read() as s:
            running = list(s.scalars(select(WfRun.id).where(WfRun.status == "running")))
            waiting = list(s.scalars(select(WfRun.id).where(WfRun.status == "waiting")))
        out: dict[str, list[str]] = {"resumed": [], "matched": []}
        for rid in running:
            try:
                await self.drive(rid)
                out["resumed"].append(rid)
            except Exception as exc:  # pragma: no cover - one bad run must not stop the others
                log.warning("workflow run %s did not resume: %s", rid, exc)
        for rid in waiting:
            try:
                if await self._match_pending(rid):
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
