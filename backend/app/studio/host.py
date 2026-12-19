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
- `Engine.hold` and `Engine.on_commit`: debug gates, step intents and after-phase rules (`debug.py`); the commit
  observer also carries the test-only crash faults (`Host.faults`, `Crash`).
- `Engine.on_round`: the Round boundary, written in the Round-entry transaction (`runs.record_boundary`).
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import re
import socket
import threading
import time
from pathlib import Path
from typing import Any

from ..db import Database
from ..workflows.adapters import Adapters, SystemClock, TransientError
from ..workflows.engine import Engine, Fail
from ..workflows.isolation import Denied
from ..workflows.native.registry import NativeRegistry, Rejected
from ..workflows.native.types import BUILTIN
from . import access, impls, modelspec, release, service, usage
from .ledger import RunLedger
from .release import canonical, digest_of
from .store import packages_root

EMPTY = "studio-empty@1"
MAX_CALL_DEPTH = 8


class LocalModel:
    """The model adapter of every Studio profile (`studio-local`): the provider implementation the profile's
    descriptor names, called with the pinned Skill's front matter, the leaf's input data and the profile settings.
    Deterministic test faults come from the settings (`transientFailures`: the first N calls of an operation fail
    transiently; `permanentFailure`: every call fails and is never retried) and from `Host.faults`; they act only when
    the provider is a deterministic test double (`impls.is_double`), never for a real provider."""

    contextual = True

    def __init__(self, host: "Host"):
        self.host = host

    def call_seconds(self, hc: Any) -> int | None:
        """How long one call of the leaf's Model may take, when its provider implementation says (`call_seconds` of
        a live provider: the Model's own time limit and a margin); None otherwise. `runtime.attempt_limit` sizes the
        step by it, so a live Agent's step may take as long as its calls."""
        reg: NativeRegistry = hc.registry
        prof = reg.model_profile(hc.handler.role.model)
        pdesc = (reg.metadata.get("providers") or {}).get(prof.get("provider")) or {}
        impls.load()
        each = getattr(impls.PROVIDERS.get(pdesc.get("impl")), "call_seconds", None)
        return each(dict(prof.get("settings") or {})) if each is not None else None

    async def invoke(self, request: dict[str, Any], tools: Any, context: Any) -> dict[str, Any]:
        """One provider call, in a worker thread: it reads and writes the store (the attempt ledger, the Toolbox) and
        runs the provider's synchronous `answer`, so the engine's event loop only waits for it."""
        return await asyncio.to_thread(self._invoke, request, tools, context, self.host.dispatch_epoch)

    def _invoke(self, request: dict[str, Any], tools: Any, context: Any, epoch: int) -> dict[str, Any]:
        # The worker thread can outlive its awaiting task, Host, and application lifespan.
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lease:
            return self._call(request, context, lease, epoch)

    def _call(self, request, context, lease, epoch):
        hc = context
        reg: NativeRegistry = hc.registry
        role = hc.handler.role
        prof = reg.model_profile(role.model)
        settings = dict(prof.get("settings") or {})
        pdesc = (reg.metadata.get("providers") or {}).get(prof.get("provider"))
        limits = (prof.get("spec") or modelspec.spec(pdesc, prof))["limits"]
        attempt = int(hc.op_attempt or hc.run.attempt or 1)
        root = hc.run.root or hc.run.id
        t0 = time.time()
        state, error, reply, data = "succeeded", None, None, request.get("data") or {}
        inst = box = None
        invoked = False
        call_id = None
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
            double = impls.is_double(inst)
            if double and settings.get("permanentFailure"):
                state = "permanent"
                raise Rejected("provider_failed", "the provider failed permanently (permanentFailure)",
                               [{"path": "model.settings.permanentFailure", "code": "provider_failed"}])
            injected = max([int(settings.get("transientFailures") or 0)] +
                           [int(f.get("transient") or 0) for f in self.host.faults if _fault_at(f, hc.run)
                            and not f.get("after")]) if double else 0
            if transient < injected:
                state = "transient"
                raise TransientError(f"the provider failed transiently (call {transient + 1} of {injected} injected)")
            box = Toolbox(self.host, hc, root, attempt)
            request["tools"] = box.manifest()
            try:
                access.check_dispatch(self.host, hc, request, box)
                from .force_runner import check_engineering_dispatch
                check_engineering_dispatch(self.host, root)
                def reserve(db):
                    # Startup advances the epoch under this same store lock. Either it sees
                    # our lease, or this previous application's worker cannot enter answer().
                    if epoch != self.host.dispatch_epoch:
                        raise Fail('dispatch_stopped', 'Studio restarted before provider dispatch.', 'blocked')
                    return _reserve_dispatch(db, root, hc.run.id, lease, hc.op_id, prof['provider'],
                                             pdesc.get('usageScope') or 'request', attempt)
                call_id = self.host.session.write(reserve)
                invoked = True
                c0 = hc.now()
                # a provider takes the Toolbox when its `answer` accepts one (a subclass may override it without)
                if getattr(inst, "uses_request", False):  # a live provider answers the runtime's whole request
                    from . import machine as machine_mod
                    # the run's machine (if any): a live agent CLI answers there (`impls.hostcli`)
                    token = machine_mod.CURRENT.set({"host": self.host, "run": root, "op": hc.op_id, "node": hc.node})
                    try:
                        outcome, values = inst.answer(meta, data, settings, request=request)
                    except impls.RefusedReply as exc:  # not one envelope: refused, and asked again with why
                        state, error = "invalid", f"malformed_reply: {exc}"
                        return {"_refused": str(exc)}
                    finally:
                        machine_mod.CURRENT.reset(token)
                elif getattr(inst, "uses_tools", False) and "toolbox" in inspect.signature(inst.answer).parameters:
                    outcome, values = inst.answer(meta, data, settings, toolbox=box)
                else:
                    outcome, values = inst.answer(meta, data, settings)
                # the Model's limits on this call: a late answer is discarded and retried, an oversized one rejected
                took = round((hc.now() - c0) * 1000)
                if limits.get("timeMs") is not None and took > limits["timeMs"]:
                    state = "transient"
                    raise TransientError(f"time_limit: the provider answered after {took} ms "
                                         f"(the Model allows {limits['timeMs']} ms)")
                n = modelspec.output_tokens(inst, request, values)
                if limits.get("outputTokens") is not None and n > limits["outputTokens"]:
                    raise Rejected("output_limit", f"the answer has {n} output tokens (the Model allows "
                                   f"{limits['outputTokens']})", [{"path": "model.limits.outputTokens",
                                                                   "code": "output_limit"}])
            except Rejected:
                state = "invalid"
                raise
            except Denied:
                state = "permanent"
                error = "access_denied"
                raise
            access.check_reply(self.host, hc, box, values)
            # a test fault after the provider answered (its tool calls done): the operation is retried
            late = max([0] + [int(f.get("transient") or 0) for f in self.host.faults if f.get("after") and _fault_at(f, hc.run)]
                       ) if double else 0
            if self.host.session.read(_transient_count, hc.op_id) < late:
                state = "transient"
                raise TransientError("the provider failed transiently after answering (injected)")
            reply = {"outcome": outcome, "data": box.stamp(values)}
            return reply
        except Rejected as exc:
            error = f"{exc.code}: {exc}"
            raise
        except TransientError as exc:
            error = str(exc)
            raise
        except Denied:
            state, error = "permanent", "access_denied"
            raise
        except Fail as exc:  # a stop decided before dispatch (a Policy's budget used up)
            state, error = "permanent", exc.code
            raise
        except Exception as exc:  # anything else fails the attempt, recorded with its error class
            state, error = "permanent", f"unexpected_error: {type(exc).__name__}"
            raise
        finally:
            t1 = time.time()
            audit_failed = False
            if box is not None:
                try:
                    access.record_assembled(self.host, hc, box, request, invoked, error or state)
                except Exception:
                    audit_failed = True
            # the ledger holds only requests a provider saw (an injected failure stands for the test double's own);
            # nothing for an attempt refused or failed before dispatch
            if invoked or state == "transient" or str(error).startswith("provider_failed:"):
                try:
                    reports = (inst.usage(request, reply) if hasattr(inst, 'usage') and reply else
                               [{"metric": m, "report": "absent", "value": None, "unit": "token"}
                                for m in getattr(inst, "reports", ())])
                    estimates = usage.estimates(pdesc, data, reply)
                except Exception:
                    audit_failed = True
                if audit_failed:
                    reports, estimates = [], []
                    error = (error or '') + ' audit or usage extraction failed; usage unknown'
                self.host.session.write(_record_dispatch, {
                    "call_id": call_id,
                    "run": root, "op": hc.op_id, "attempt": attempt, "provider": prof.get("provider") or "",
                    "model": role.model, "state": state, "error": error, "t0": t0, "t1": t1, "data": data,
                    "usage": reports,
                    "source": pdesc.get("ref") if pdesc else "", "mode": settings.get("usageMode"),
                    "estimate": estimates})


class Toolbox:
    """The tools one provider call may use: exactly the Agent's pinned Tool revisions, each limited to its granted
    scope and the Agent policy's grants. Every call (also a refused or failed one) writes an immutable audit record
    (`local_artifact`, kind `tool_call`) naming the run, operation, attempt and role; the record id is returned with
    the result, and the attempt's record ids form its receipt (`stamp`)."""

    def __init__(self, host: "Host", hc: Any, root: str, attempt: int):
        self.host, self.hc, self.root, self.attempt = host, hc, root, attempt
        role = hc.handler.role
        self.role, self.title = role.id, role.title
        grants = (hc.registry.metadata.get("agents") or {}).get(role.id) or {}
        self.tools: list[dict[str, Any]] = grants.get("tools") or []
        self.allow = grants.get("allow")
        self.rules: list[Any] | None = grants.get("rules")  # the Policy's rules (None: it restricts grants only)
        self.rule_role = grants.get("role")
        self.rule_calls: dict[int, int] = {}
        self.required = grants.get("required") or []
        self.secrets: set[str] = set(grants.get("secrets") or [])
        self.limits = call_limits(hc.registry, hc.run, hc.node)
        self.records: list[str] = []
        self.recalled: list[dict[str, Any]] = []
        self.retrieved: list[dict[str, Any]] = []
        self.ran = 0  # the calls that reached a tool (a refused call is not one)
        self._credential: str | None = None
        self.current: dict[str, Any] | None = None  # the granted tool entry of the running call
        self._resolved: set[str] = set()
        self.project = host.session.read(lambda db: (db.execute("SELECT project_id FROM run_meta WHERE run_id=?",
                                                                (root,)).fetchone() or [""])[0])
        # the effective tools are decided now, from the current host grants (`access.effective`)
        self.effective, self.dropped = access.effective(grants, host.session.read(access.host_grants, self.project))

    def actions(self) -> list[str]:
        return sorted({t["action"] for t in self.effective})

    def manifest(self) -> list[dict[str, Any]]:
        """The tool manifest of this provider call: only the actions it may use."""
        return [dict(t) for t in self.effective]

    def call(self, action: str, args: dict[str, Any], credential: str | None = None) -> dict[str, Any]:
        """Run the granted tool that carries out `action` (its descriptor's `action`, else its ref). An action the Agent
        holds no tool for, whose scope its policy does not grant, that no rule of its policy permits (`access.call_denial`:
        a permitted call's result is the rule's field projection), that a call-site limit on the call path leaves out
        or beyond such a limit's `maxToolCalls`, or that names a secret reference the Agent does not hold, is refused
        (`Denied`: the run fails with `access_denied`; the tool is not called) and the refusal is recorded.
        `credential` is a secret reference: the tool resolves it at use (`credential()`); the record names the
        reference, and a resolved value is never part of a record or a result."""
        impls.load()
        t = next((t for t in self.tools if (t["descriptor"].get("action") or t["descriptor"]["ref"]) == action), None)
        status, result, reason = "ok", None, None
        narrow = next((f"the call-site limit at {site} does not allow {action}" for site, lim in self.limits
                       if isinstance(lim.get("tools"), list) and action not in lim["tools"]), None)
        cap = min([int(lim["maxToolCalls"]) for _, lim in self.limits if type(lim.get("maxToolCalls")) is int],
                  default=None)
        reason, rule = access.tool_denial(self, t, action, args), None
        if reason is None and t is not None and self.rules is not None:
            rule, reason = access.call_denial(self.rules, self.rule_role, t["tool"], t["name"], action, t["scope"],
                                              args, self.rule_calls)
        if reason is not None:
            status = "denied"
        elif narrow is not None:
            status, reason = "denied", narrow
        elif cap is not None and self.ran >= cap:
            status, reason = "denied", f"the call-site limit allows {cap} tool call{'s' if cap != 1 else ''}"
        elif credential is not None and credential not in self.secrets:
            status, reason = "denied", f"{self.title} holds no secret reference {credential}"
        else:
            self.ran += 1
            if rule is not None:
                self.rule_calls[rule] = self.rule_calls.get(rule, 0) + 1
            self._credential, self.current = credential, t
            try:
                result = impls.TOOLS[t["descriptor"]["impl"]](self, dict(args), dict(t["descriptor"]))
                if rule is not None:
                    result = access.projected(self.rules[rule], result)
            except LookupError as exc:
                status, reason = "failed", str(exc)
            finally:
                self._credential, self.current = None, None
            result, reason = self._redact(result), self._redact(reason)
        rec = self.host.session.write(_record_tool_call, {
            "run": self.root, "op": self.hc.op_id, "attempt": self.attempt, "n": len(self.records) + 1,
            "role": self.role, "title": self.title, "node": self.hc.node, "iteration": self.hc.run.iteration,
            "tool": t["tool"] if t else None, "capability": t["descriptor"]["ref"] if t else None, "action": action,
            "args": args, **({"credential": credential} if credential is not None else {}),
            **({"rule": rule + 1} if rule is not None else {}),
            "status": status, "reason": reason, "result": result})
        self.records.append(rec)
        if status == "denied":
            raise Denied(reason)
        return {"record": rec, "status": status, "reason": reason, "result": result}

    def sink_write(self, args: dict[str, Any], tool: str = "tool") -> dict[str, Any]:
        return access.sink_write(self, args, tool)

    def private(self, path: str, skill: Any = None) -> str:
        """A private file of the bound Skill (`access.private_file`); audited like a tool call."""
        return self._audited("private", {"path": path, "skill": skill}, lambda: access.private_file(self, path, skill))

    def remember(self, key: str, value: Any) -> dict[str, Any]:
        return self._audited("memory.remember", {"key": key}, lambda: access.remember(self, key, value))

    def recall(self, key: str) -> Any:
        return self._audited("memory.recall", {"key": key}, lambda: access.recall(self, key), keep=False)

    def artifact(self, ref: Any) -> Any:
        return self._audited("artifact.read", {"ref": ref}, lambda: access.read_artifact(self, ref), keep=False)

    def _audited(self, action: str, args: dict[str, Any], fn: Any, keep: bool = True) -> Any:
        status, reason, result = "ok", None, None
        try:
            result = fn()
        except Denied as exc:
            status, reason = "denied", str(exc)
        except LookupError as exc:
            status, reason = "failed", str(exc)
        rec = self.host.session.write(_record_tool_call, {
            "run": self.root, "op": self.hc.op_id, "attempt": self.attempt, "n": len(self.records) + 1,
            "role": self.role, "title": self.title, "node": self.hc.node, "iteration": self.hc.run.iteration,
            "tool": None, "capability": None, "action": action, "args": args, "status": status, "reason": reason,
            "result": result if keep and not isinstance(result, str) else None})
        self.records.append(rec)
        if status == "denied":
            raise Denied(reason)
        if status == "failed":
            raise LookupError(reason)
        return result

    def credential(self) -> str:
        """The value of the running call's secret reference, resolved by the host now (`Host.secret`)."""
        if self._credential is None:
            raise LookupError("this tool needs a credential: name a secret reference of the Agent")
        v = self.host.secret(self._credential)
        if not v:
            raise LookupError(f"the secret reference {self._credential} is not configured on this host")
        self._resolved.add(v)
        return v

    def _redact(self, v: Any) -> Any:
        if isinstance(v, str):
            for s in self._resolved:
                v = v.replace(s, "[secret]")
            return v
        if isinstance(v, dict):
            return {k: self._redact(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self._redact(x) for x in v]
        return v

    def stamp(self, values: dict[str, Any]) -> dict[str, Any]:
        """Each output record with a `receipt` field gets the host's receipt of this attempt (a provider cannot write
        its own)."""
        out = dict(values)
        for port, v in values.items():
            if isinstance(v, dict) and "receipt" in v:
                out[port] = {**v, "receipt": {"op": self.hc.op_id, "role": self.role, "attempt": self.attempt,
                                              "records": list(self.records)}}
        return out


def call_limits(reg: NativeRegistry, run: Any, node: str | None) -> list[tuple[str, dict[str, Any]]]:
    """The call-site limits on the path to a leaf (`release.site_limits`): each caller's call node, then the leaf
    node itself, as (author site, limit)."""
    table = reg.metadata.get("limits") or {}
    here = f"{run.definition.get('id')}/{run.loop + '/' if run.loop else ''}{node}"
    out = []
    for seg in [s for s in (run.call_path or "").split(" → ") if s] + [here]:
        wf, *rest = seg.split("/")
        site = "/".join(re.sub(r"\[\d+\]$", "", x) for x in rest)
        lim = (table.get(wf) or {}).get(site)
        if isinstance(lim, dict):
            out.append((site, lim))
    return out


def secrets_root(path: Path) -> Path:
    """Where a store's host keeps its local secrets: one file per secret reference (`<store>.secrets/<NAME>`)."""
    return Path(str(path) + ".secrets")


def tool_records(host: "Host", ids: list[str]) -> dict[str, dict[str, Any]]:
    """The audit records with these ids ({id: body})."""
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    return host.session.read(lambda db: {r[0]: json.loads(r[1]) for r in db.execute(
        f"SELECT artifact_id, body FROM local_artifact WHERE kind='tool_call' AND artifact_id IN ({q})", list(ids))})


def _record_tool_call(db, r: dict[str, Any]) -> str:
    key = f"{r['op']}#{r['attempt']}#{r['n']}"
    row = db.execute("SELECT artifact_id FROM local_artifact WHERE run_id=? AND kind='tool_call' AND intent_key=?",
                     (r["run"], key)).fetchone()
    if row is not None:
        return row[0]
    rid = "tc_" + service.new_id()[:16]
    db.execute("INSERT INTO local_artifact(artifact_id,run_id,op_id,kind,intent_key,body,state,seq) "
               "VALUES(?,?,?,?,?,?,?,?)", (rid, r["run"], r["op"], "tool_call", key, canonical({**r, "recordId": rid}),
                                           r["status"], service.tick(db)))
    return rid


class Crash(BaseException):
    """A test-only injected process death (`Host.faults` entry `{"crash": "before_commit" | "after_commit", ...}`). It is
    no `Exception`, so nothing in the engine handles it: a crash before the commit rolls the checkpoint back, one after
    it leaves the checkpoint committed and its caller unaware."""


def crash_due(host: "Host", run: Any, transitions: list[dict[str, Any]]) -> str | None:
    """The phase of the first crash fault matching a checkpoint (`site`, `call`, transition `kind`), consumed once."""
    from .runs import author_path

    for f in list(host.faults):
        if f.get("crash") not in ("before_commit", "after_commit"):
            continue
        if f.get("call", author_path(run.call_path)) != author_path(run.call_path):
            continue
        for t in transitions:
            site = f"{t.get('loop_node')}/{t.get('node')}" if t.get("loop_node") else str(t.get("node"))
            if f.get("site", site) == site and f.get("kind", t.get("kind")) == t.get("kind"):
                host.faults.remove(f)
                return f["crash"]
    return None


def _fault_at(f: dict[str, Any], run: Any) -> bool:
    from .runs import author_path

    site = f"{run.loop}/{run.node}" if run.loop else str(run.node)
    return f.get("site", site) == site and f.get("call", author_path(run.call_path)) == author_path(run.call_path)


def _transient_count(db, op_id: str) -> int:
    return db.execute("SELECT count(*) FROM dispatch_record WHERE op_id=? AND state='transient'", (op_id,)).fetchone()[0]


def _next_call(db, op, attempt):
    return db.execute('SELECT coalesce(max(call_no),0)+1 FROM ('
                      'SELECT call_no FROM dispatch_record WHERE op_id=? AND attempt_no=? UNION ALL '
                      'SELECT call_no FROM pending_dispatch WHERE op_id=? AND attempt_no=?)',
                      (op, attempt, op, attempt)).fetchone()[0]


def _reserve_dispatch(db, root, invocation, lease, op, provider, scope, attempt) -> str:
    # A parent can be waiting for its child. Cancellation and reservation share the store write lock.
    states = dict(db.execute('SELECT id,status FROM wf_runs WHERE id IN (?,?)', (root, invocation)))
    if states.get(root) not in ('running', 'waiting') or states.get(invocation) != 'running':
        raise Fail('dispatch_stopped', 'The run stopped before provider dispatch.', 'blocked')
    call_id = _lease_prefix() + service.new_id()
    lease.bind('\0waw-studio-' + call_id)
    db.execute('INSERT INTO pending_dispatch(call_id,run_id,invocation_id,op_id,provider,usage_scope,attempt_no,call_no) '
               'VALUES(?,?,?,?,?,?,?,?)', (call_id, root, invocation, op, provider, scope, attempt, _next_call(db, op, attempt)))
    return call_id


def _lease_prefix():
    # Abstract addresses are local to one network namespace. Another namespace cannot prove death.
    return f"leased:{Path('/proc/self/ns/net').stat().st_ino}:"


def interrupt_dispatches(db, unresolved=None) -> set[str]:
    """Only release of the worker's abstract Unix address proves abandonment. A legacy
    reservation has no such proof. Keep interruptions replaceable outside the immutable final ledger."""
    held = set()
    for call, root in db.execute("SELECT call_id,run_id FROM pending_dispatch WHERE call_id NOT GLOB 'interrupted:*'").fetchall():
        if not call.startswith(_lease_prefix()):
            held.add(root)
            if unresolved is not None:
                unresolved.add(root)
            continue
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as probe:
            try:
                probe.bind('\0waw-studio-' + call)
            except OSError:
                held.add(root)
                continue  # still owned, or unable to determine ownership
            db.execute('UPDATE pending_dispatch SET call_id=? WHERE call_id=?',
                       (f'interrupted:{service.tick(db)}:{call}', call))
    # Terminal roots still owe usage, but no longer need a recovery driver.
    return held & {r[0] for r in db.execute("SELECT id FROM wf_runs WHERE status IN ('running','waiting')")} if held else set()


def _record_dispatch(db, r: dict[str, Any]) -> None:
    ordinal = None
    if r.get("call_id"):
        call = r['call_id']
        row = db.execute('DELETE FROM pending_dispatch WHERE run_id=? AND (call_id=? OR call_id GLOB ?) '
                         'RETURNING call_no', (r['run'], call, 'interrupted:*:' + call)).fetchone()
        if row is None:
            return  # already finalized
        ordinal = row[0]
    if not ordinal:
        ordinal = db.execute('SELECT coalesce(max(call_no),0)+1 FROM dispatch_record WHERE op_id=? AND attempt_no=?',
                             (r['op'], r['attempt'])).fetchone()[0]
    aid = "da_" + service.new_id()[:16]
    seq = service.tick(db)
    db.execute("INSERT INTO dispatch_record(attempt_id,run_id,op_id,attempt_no,call_no,provider,model_ref,state,error,"
               "started_at,ended_at,duration_ms,inputs_digest,recorded_seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (aid, r["run"], r["op"], r["attempt"], ordinal, r["provider"], r["model"], r["state"], r["error"],
                r["t0"], r["t1"], max(0, int((r["t1"] - r["t0"]) * 1000)), digest_of(r["data"]), seq))
    usage.record(db, aid, r["run"], r["source"], seq, shape_usage(r["usage"], r.get("mode")) + r.get("estimate", []))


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
        return {"effect": await asyncio.to_thread(self.host.session.write, put)}

    async def find(self, key: str) -> dict[str, Any] | None:
        row = await asyncio.to_thread(self.host.session.read, lambda db: db.execute(
            "SELECT effect_id FROM effect_sink WHERE intent_key=?", (key,)).fetchone())
        return {"effect": row[0]} if row else None

    def records(self, run_ids: list[str]) -> list[dict[str, Any]]:
        q = ",".join("?" * len(run_ids))
        return self.host.session.read(lambda db: [
            {"effect": r["effect_id"], "run": r["run_id"], "tool": r["tool"], "key": r["intent_key"],
             "body": json.loads(r["body"])}
            for r in db.execute(f"SELECT * FROM effect_sink WHERE run_id IN ({q}) ORDER BY seq", run_ids)]) if run_ids else []


class Artifacts:
    """Immutable host-held records of a run (`local_artifact`): a capability stores a value once per operation and
    hands out a reference {ref, version, sha256}; `get` refuses a reference whose digest does not match."""

    def __init__(self, host: "Host"):
        self.host = host

    def put(self, ctx: Any, kind: str, body: Any) -> dict[str, Any]:
        root = ctx.run.root or ctx.run.id

        def put(db):
            key = ctx.op_id
            row = db.execute("SELECT artifact_id, body FROM local_artifact WHERE run_id=? AND kind=? AND intent_key=?",
                             (root, kind, key)).fetchone()
            if row is None:
                aid = "la_" + service.new_id()[:16]
                db.execute("INSERT INTO local_artifact(artifact_id,run_id,op_id,kind,intent_key,body,state,seq) "
                           "VALUES(?,?,?,?,?,?,?,?)", (aid, root, ctx.op_id, kind, key, canonical(body), "sealed",
                                                       service.tick(db)))
                return aid, canonical(body)
            return row[0], row[1]
        aid, text = self.host.session.write(put)
        return {"ref": aid, "version": 1, "sha256": hashlib.sha256(text.encode()).hexdigest()}

    def get(self, ref: Any, kind: str, ctx: Any) -> Any:
        """The body a reference names, for the run of `ctx`: the artifact must have been sealed by that run's tree or
        by a run it was forked from (same project), and the run's launcher must still read the project."""
        from ..workflows.adapters import InvalidOutput

        if not isinstance(ref, dict):
            raise InvalidOutput(f"{ref!r} is not a {kind} reference")
        root = ctx.run.root or ctx.run.id

        def get(db):
            row = db.execute("SELECT body, kind, run_id FROM local_artifact WHERE artifact_id=?",
                             (ref.get("ref"),)).fetchone()
            me = db.execute("SELECT project_id, actor FROM run_meta WHERE run_id=?", (root,)).fetchone()
            if row is None or me is None or "read" not in service.caps(db, me[1], me[0]):
                return None
            lineage, cur = [root], root
            while (up := db.execute("SELECT parent_run FROM branch_origin WHERE child_run=?", (cur,)).fetchone()) \
                    and up[0] not in lineage:
                lineage.append(cur := up[0])
            owner = db.execute("SELECT project_id FROM run_meta WHERE run_id=?", (row[2],)).fetchone()
            return row if row[2] in lineage and owner is not None and owner[0] == me[0] else None
        row = self.host.session.read(get)
        if row is None or row[1] != kind or hashlib.sha256(row[0].encode()).hexdigest() != ref.get("sha256"):
            raise InvalidOutput(f"{ref.get('ref')} is not a sealed {kind} of this run (forged, foreign or mismatched)")
        return json.loads(row[0])


class World:
    """`Adapters.world` of a Studio run: what capability implementations may reach (the isolated sink, the run's
    sealed artifacts, the typed read view of the core ledger and the host for trusted domain packs)."""

    def __init__(self, host: "Host"):
        self.host = host
        self.sink = IsolatedSink(host)
        self.artifacts = Artifacts(host)
        self.ledger = RunLedger(host)

    def project_of(self, ctx: Any) -> str:
        root = ctx.run.root or ctx.run.id
        return self.host.session.read(lambda db: (db.execute("SELECT project_id FROM run_meta WHERE run_id=?",
                                                             (root,)).fetchone() or [""])[0])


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
        self.deferred_roots: set[str] = set()
        self.unresolved_roots: set[str] = set()
        self.dispatch_epoch = 0
        self.world = World(self)
        from . import debug, runs

        self.hold_fn: Any = runs.hold
        # test-only fault hook: {site?, call?, transient: n} or {site?, call?, kind?, crash: before_commit | after_commit}
        self.faults: list[dict[str, Any]] = []
        # test-only store flag (no route, setting or row sets it): while False a pack's recorded test faults are inert
        self.test_faults = False
        self.gate_ttl: float | None = None  # seconds a debug gate stays valid (None: no expiry)
        # the assembled content of recent provider attempts (messages, data, recalled memory), in memory only:
        # isolation checks read it (`access.assembled`); the store keeps no prompt content
        self.evidence: dict[str, dict[str, Any]] = {}
        self.clock: Any = SystemClock()  # the clock of every run of this store (wait deadlines); a test may replace it
        self.engine.hold = lambda run: (run.root or run.id) in self.deferred_roots or bool(self.hold_fn and self.hold_fn(self, run))
        self.engine.on_commit = lambda *a: debug.on_commit(self, *a)
        self.engine.on_round = runs.record_boundary
        # Studio's runtime contract (Runtime.md): a result counts strictly before its lease, a lost commit is
        # revalidated instead of dispatched again, an event that fails its run is consumed
        self.engine.strict_deadline = self.engine.revalidate_commits = self.engine.consume_failed_events = True
        self._lock = threading.RLock()
        for rel, root in self.session.read(lambda db: [(r[0], r[1]) for r in db.execute(
                "SELECT release, root_rev FROM release_build ORDER BY created_seq")]):
            self.ensure_release(root, history=True, known=rel)  # a Skill whose bytes are gone: its runs stay readable

    def secret(self, name: str) -> str | None:
        """The value of a secret reference on this host (its file under `secrets_root`), else None. Only a tool call
        resolves it, at use; no body, preview, record or export holds a value."""
        if not release.SECRET_NAME.fullmatch(name or ""):
            return None
        try:
            return (secrets_root(self.path) / name).read_text(encoding="utf-8").rstrip("\n") or None
        except OSError:
            return None

    def _adapters(self, row: Any) -> Adapters:
        return self.adapters()

    def adapters(self) -> Adapters:
        return Adapters(mode="fixture", model=self.model, label="studio local", world=self.world, clock=self.clock)

    def _resolve(self, wf_id: str, revision: int) -> dict[str, Any] | None:
        return self.definitions.get(wf_id) if revision == 1 else None

    def ensure_release(self, rev_id: str, history: bool = False, known: str | None = None) -> tuple[str, str]:
        """Realise the workflow revision `rev_id` (registering its release once); (release, realised root id).
        `known`: the recorded release to rebuild (else the revision keeps a release it was realised as before)."""
        with self._lock:
            cl, reg = self.session.read(_closure_and_build, rev_id, self.path, history, known)
            if reg.release not in self.engine.releases:
                for rid in cl.workflows:
                    d = release.realised_definition(cl, rid, reg.release)
                    self.definitions[d["id"]] = d
                    w = cl.workflows[rid]
                    self.origins[d["id"]] = {"id": w["def_id"], "revision": w["number"], "rev": rid}
                self.engine.releases[reg.release] = reg
            elif self.engine.releases[reg.release].metadata.get("unavailable") and not reg.metadata.get("unavailable"):
                self.engine.releases[reg.release] = reg  # the bytes are back: the full release replaces the history one
            elif self.engine.releases[reg.release].digest != reg.digest:
                raise RuntimeError(f"{reg.release} was realised with other content on this host")
            root = release.realised_id(rev_id, reg.release)
            self.session.write(_record_release, cl, reg, rev_id)
            return reg.release, root

    def definition(self, wf_id: str) -> dict[str, Any]:
        return self.definitions[wf_id]

    def close(self) -> None:
        self.db.engine.dispose()


def _closure_and_build(db, rev_id: str, path: Path, history: bool = False, known: str | None = None):
    row = release._rev(db, rev_id)
    names = (known,) if known else tuple(r[0] for r in db.execute(
        "SELECT release FROM release_build WHERE root_rev=? ORDER BY created_seq DESC", (rev_id,)))
    cl = release.collect(db, row["kind"], json.loads(row["body"]), release._pins(db, rev_id), rev_id, names)
    cl.workflows[rev_id].update(def_id=row["def_id"], number=row["number"])
    if cl.problems:
        raise release.RealiseError(cl.problems)
    reg = release.build(cl, packages_root(path), service.reader(db), history)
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
