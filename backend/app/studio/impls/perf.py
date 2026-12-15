"""The kernel performance optimization pack (`catalog/perf.json`): a synthetic measurement and pull request adapter
over the project's raw observations, the trusted gate tasks Start, Profile, Select, Attach, Check, Validate, Link,
Inspect pair, Verify, Resolve and Stop, the Review and Observe waits, the Finish End and a deterministic test
provider for the proposal and implementation roles.

The pack holds no graph, wiring, sample or answer. The author draws the graph; every measurement, profile, branch
head and pull request state is an operator-recorded observation (`observations.py`, kinds `measurement`, `profile`,
`branch`, `pull_request`; `fault` only on a store with the test-only flag `Host.test_faults`) read as the outside
world's current report. `PerfState` is {setup, ref}: the
typed form the author entered and a sealed history record (`local_artifact` kind `perf_state`, one per operation, so
a replayed operation finds its own record). Gate arithmetic is exact (fractions of integer samples).
"""

from __future__ import annotations

import hashlib
from fractions import Fraction
from typing import Any

from ...workflows.adapters import InvalidOutput, TransientError
from ...workflows.engine import Fail
from ...workflows.native.registry import NativeResult, Rejected
from .. import observations
from ..release import canonical
from . import impl, provider
from .core import tokens

STOPS = ("target_met", "no_candidate", "experiment_budget_exhausted")
BLOCKED = "blocked"


def _sha(v: Any) -> str:
    return hashlib.sha256(canonical(v).encode()).hexdigest()


def q(x: Any) -> Fraction:
    return Fraction(x) if not isinstance(x, str) else Fraction(*map(int, x.split("/"))) if "/" in x else Fraction(int(x))


def fs(x: Fraction) -> str:
    return f"{x.numerator}/{x.denominator}" if x.denominator != 1 else str(x.numerator)


def num(x: Any) -> int | float:
    v = q(x)
    return v.numerator if v.denominator == 1 else float(v)


def median(samples: list[int]) -> Fraction:
    s = sorted(Fraction(v) for v in samples)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def gate(setup: dict[str, Any], base: dict[str, Any], m: dict[str, Any]) -> tuple[bool, str | None]:
    """The inclusive acceptance gate for a lower-is-better target T and guard G against baseline medians bT, bG:
    100 x (bT - T) >= minMeasured x bT and 100 x (G - bG) <= maxGuard x bG, on correct results only."""
    if not m["correct"]:
        return False, "incorrect"
    bT, T, bG, G = q(base["target"]), q(m["target"]), q(base["guard"]), q(m["guard"])
    if 100 * (bT - T) < setup["minMeasured"] * bT:
        return False, "insufficient_gain"
    if 100 * (G - bG) > setup["maxGuard"] * bG:
        return False, "guard_regression"
    return True, None


# =========================================================================== state
def _world(ctx: Any) -> Any:
    return ctx.adapters.world


def _root(ctx: Any) -> str:
    return ctx.run.root or ctx.run.id


def _fresh(setup: dict[str, Any]) -> dict[str, Any]:
    return {"verified": setup["verified"], "original": setup["original"], "verifiedT": None, "verifiedG": None,
            "originalT": None, "profile": None, "passes": {}, "inventory": {}, "reservations": [],
            "reservation": None, "candidate": None, "pair": None, "pairs": [], "validations": [], "promotions": [],
            "measurements": [], "rejected": [], "events": [], "approvals": [], "exhausted": [], "mode": "profile",
            "disposition": None, "trace": [], "selections": []}


def _check_setup(setup: dict[str, Any]) -> None:
    ids = [w["id"] for w in setup["workloads"]]
    for role in ("target", "guard"):
        w = next((w for w in setup["workloads"] if w["id"] == setup[role]), None)
        if w is None or w["direction"] != "lower" or w["aggregation"] != "median":
            raise InvalidOutput(f"the {role} workload is a declared lower-is-better median ({', '.join(ids)})")
    if not (setup["goal"] > 0 and setup["minPredicted"] >= 0 and setup["minMeasured"] > 0 and setup["maxGuard"] >= 0
            and setup["slots"] >= 0 and setup["deadlineSeconds"] > 0):
        raise InvalidOutput("the policy needs a positive goal, minimum gain and deadline and non-negative limits")


def _load(ctx: Any, state: dict[str, Any]) -> dict[str, Any]:
    _check_setup(state["setup"])
    if state.get("ref") is None:
        return _fresh(state["setup"])
    return {**_fresh(state["setup"]), **_world(ctx).artifacts.get(state["ref"], "perf_state", ctx)}


def _save(ctx: Any, state: dict[str, Any], st: dict[str, Any], step: str) -> dict[str, Any]:
    st["trace"] = [*st["trace"], {"round": ctx.run.iteration, "step": step, "disposition": st["disposition"]}]
    return {"setup": state["setup"], "ref": _world(ctx).artifacts.put(ctx, "perf_state", st)}


def _obs(ctx: Any, kind: str) -> list[dict[str, Any]]:
    w = _world(ctx)
    return w.host.session.read(observations.visible, w.project_of(ctx), ctx.run.root or ctx.run.id, kind)


def _latest(rows: list[dict[str, Any]], **match: Any) -> dict[str, Any] | None:
    hits = [r for r in rows if all(r["body"].get(k) == v for k, v in match.items())]
    return hits[-1] if hits else None


def _faulted(ctx: Any, target: str, **match: Any) -> None:
    """A test fault recorded as an observation {target, transient: n, slow: n, seconds: s, round?, ...match}: the
    first `slow` attempts of the matching operation take `seconds` on the run's clock (an attempt past its deadline
    is timed out by the engine and its result discarded), the first `transient` attempts fail transiently (the
    engine retries the same operation). Inert unless the store's test-only flag is set (`Host.test_faults`); nothing
    waits on the wall clock: a slow attempt advances the run's virtual clock."""
    if not _world(ctx).host.test_faults:
        return
    where = {"round": ctx.run.iteration, **match}
    n = int(ctx.op_attempt or 1)
    for f in _obs(ctx, "fault"):
        b = f["body"]
        if b.get("target") != target or not all(where.get(k) == v for k, v in b.items() if k not in FAULT_KEYS):
            continue
        if n <= int(b.get("slow") or 0):
            clock = ctx.adapters.clock
            if not hasattr(clock, "advance"):
                raise Fail("invalid_fault", f"the slow fault {f['id']} needs a virtual run clock (nothing waits on "
                                            "the wall clock)")
            clock.advance(float(b.get("seconds") or 0))
        if n <= int(b.get("transient") or 0):
            raise TransientError(f"{target} read failed transiently (attempt {ctx.op_attempt})")


FAULT_KEYS = ("target", "transient", "slow", "seconds")


def _samples(v: Any, what: str) -> list[int]:
    s = [v, v, v] if type(v) is int else v
    if not (isinstance(s, list) and len(s) == 3 and all(type(x) is int and x > 0 for x in s)):
        raise Fail("invalid_measurement", f"{what}: three positive integer samples per phase and commit")
    return list(s)


def _measure(ctx: Any, st: dict[str, Any], commit: str, phase: str) -> dict[str, Any]:
    """One measurement through the synthetic device: the newest recorded row for (commit, phase), read under a
    freshly minted measurement id. A transient read fault contributes no samples."""
    setup = ctx.setup
    _faulted(ctx, "measurement", commit=commit, phase=phase)
    row = _latest(_obs(ctx, "measurement"), commit=commit, phase=phase)
    if row is None:
        raise Fail("invalid_measurement", f"no {phase} measurement of {commit} on {setup['device']}")
    b = row["body"]
    T, G = _samples(b.get(setup["target"]), f"{row['id']}.{setup['target']}"), \
        _samples(b.get(setup["guard"]), f"{row['id']}.{setup['guard']}")
    m = {"id": f"{row['id']}#{_sha([ctx.op_id, phase])[:8]}", "source": row["id"],
         "sampleSet": b.get("sampleSet") or row["id"], "commit": commit, "phase": phase, "T": T, "G": G,
         "target": fs(median(T)), "guard": fs(median(G)), "correct": b.get("correct") is True,
         "round": ctx.run.iteration, "device": setup["device"], "configuration": setup["configuration"]}
    st["measurements"] = [*st["measurements"], m]
    return m


def _pr(ctx: Any, pair: dict[str, Any]) -> dict[str, Any] | None:
    row = _latest(_obs(ctx, "pull_request"), repositoryId=ctx.setup["repositoryId"], pr=pair["optimization"])
    return row["body"] if row else None


def _stop(ctx: Any, state: dict[str, Any], st: dict[str, Any], reason: str, why: str) -> None:
    """The shared policy stop: persist the reason, gate evidence and last verified baseline, then stop blocked."""
    st["disposition"] = reason
    ref = _save(ctx, state, st, "stop")
    raise Fail(reason, f"{why} (verified baseline {st['verified']}, state {ref['ref']['ref']})", BLOCKED)


def _wrap(fn):
    def factory(desc: dict[str, Any]):
        def run(ctx, values, *rest):
            ctx.setup = values["state"]["setup"]
            return fn(ctx, values, *rest)
        return run
    return factory


# =========================================================================== the deterministic test provider
@provider("provider.perfDouble")
class PerfDouble:
    """A local stand-in for the proposal (`role: propose`) and implementation (`role: implement`) Agents. propose
    turns each profiled hotspot into one plan; `passes` {"<commit>#<pass>": [{key, id?}]} replaces the plans of one
    profiling pass (an empty list supplies none, an `id` renames a copy). implement returns the head that `heads`
    {"<base>/<plan id>": head} names for the reservation. Neither validates, approves or promotes anything."""

    reports = ("input_tokens", "output_tokens")
    double = True  # a deterministic test double (`impls.is_double`)
    models = ("perf-double",)  # the model identities it serves (the first answers an unnamed request)

    def usage(self, request: dict[str, Any], reply: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"metric": "input_tokens", "report": "final", "value": tokens(request.get("data")), "unit": "token"},
                {"metric": "output_tokens", "report": "final", "value": tokens(reply.get("data")), "unit": "token"}]

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any]):
        role = meta.get("role")
        if role == "propose":
            return "done", {"proposals": self._propose(meta, data["evidence"])}
        if role == "implement":
            return "done", {"candidate": self._implement(meta, data["reservation"])}
        raise Rejected("invalid_skill", "the Skill names no role this provider plays",
                       [{"path": "SKILL.md", "code": "invalid_skill", "message": "role is propose or implement"}])

    @staticmethod
    def _plan(ev: dict[str, Any], h: dict[str, Any], pid: str | None = None) -> dict[str, Any]:
        return {"id": pid or h["key"], "transformation": h["key"], "locations": [f"kernel:{h['key']}"], "parameters": [],
                "recoverableUs": h["recoverableUs"], "predictedPercent": h["predictedPercent"],
                "feasible": h["feasible"], "estimateMinutes": 30,
                "rationale": f"{ev['signal']}: {h['key']} is predicted to recover {h['recoverableUs']} us"}

    def _propose(self, meta: dict[str, Any], ev: dict[str, Any]) -> dict[str, Any]:
        if not ev.get("available"):
            raise Rejected("unavailable_reference", "the evidence is an unavailable profile reference",
                           [{"path": "evidence", "code": "unavailable_reference"}])
        hot = {h["key"]: h for h in ev["hotspots"]}
        override = (meta.get("passes") or {}).get(f"{ev['commit']}#{ev['pass']}")
        if override is None:
            plans = [self._plan(ev, h) for h in ev["hotspots"]]
        else:
            plans = [self._plan(ev, hot[o["key"]], o.get("id")) for o in override if o.get("key") in hot]
        return {"coverage": "complete" if plans else "empty", "plans": plans}

    def _implement(self, meta: dict[str, Any], res: dict[str, Any]) -> dict[str, Any]:
        if not res.get("available"):
            raise Rejected("unavailable_reference", "the reservation is an unavailable reference",
                           [{"path": "reservation", "code": "unavailable_reference"}])
        key = f"{res['base']}/{res['plan']['id']}"
        head = (meta.get("heads") or {}).get(key)
        if not isinstance(head, str) or not head:
            raise Rejected("invalid_skill", f"the Skill names no head for {key}",
                           [{"path": "SKILL.md", "code": "invalid_skill", "message": f"heads has no {key}"}])
        return {"reservation": res["reservation"], "base": res["base"], "head": head,
                "patch": f"patch:{res['plan']['transformation']}@{res['base']}"}


# =========================================================================== the gate tasks
@impl("perf.start")
@_wrap
def start(ctx, values):
    st = _load(ctx, values["state"])
    pair = st["pair"]
    mode = "validate" if st["disposition"] == "head_changed" and pair and pair.get("pendingHead") else "profile"
    return NativeResult("done", {"mode": mode}, note=f"mode {mode}")


def _unavailable(reason: str) -> dict[str, Any]:
    return {"available": False, "reason": reason, "commit": None, "pass": None, "signal": None, "measurement": None,
            "baselineUs": None, "hotspots": []}


@impl("perf.profile")
@_wrap
def profile(ctx, values):
    state, setup = values["state"], ctx.setup
    st = _load(ctx, state)
    branch = _latest(_obs(ctx, "branch"), repositoryId=setup["repositoryId"], branch=setup["branch"])
    if branch is not None and branch["body"].get("head") != st["verified"]:
        _stop(ctx, state, st, "base_changed", f"{setup['branch']} moved to {branch['body'].get('head')} "
                                              f"from the verified {st['verified']}")
    m = None
    if st["verifiedT"] is None:
        m = _measure(ctx, st, st["verified"], "baseline")
        st.update(verifiedT=m["target"], verifiedG=m["guard"], originalT=m["target"], originalG=m["guard"])
    reason = None
    if q(st["verifiedT"]) <= setup["goal"]:
        reason = "target_met"
    elif len(st["reservations"]) >= setup["slots"]:
        reason = "experiment_budget_exhausted"
        st["exhausted"] = sorted({*st["exhausted"], "experiments"})
    if reason is not None:
        st.update(disposition=reason, profile=None)
        return NativeResult("done", {"state": _save(ctx, state, st, "profile"), "ready": False,
                                     "evidence": _unavailable(reason)}, note=reason)
    if m is None:
        m = _measure(ctx, st, st["verified"], "baseline")
    prof = _latest(_obs(ctx, "profile"), commit=st["verified"])
    hot = [{"key": h["key"], "recoverableUs": h["recoverableUs"], "predictedPercent": h["predictedPercent"],
            "feasible": bool(h["feasible"])} for h in (prof["body"].get("observations") or [] if prof else [])]
    n = st["passes"].get(st["verified"], 0) + 1
    st["passes"] = {**st["passes"], st["verified"]: n}
    st["profile"] = {"commit": st["verified"], "measurement": m["id"], "target": m["target"], "guard": m["guard"],
                     "pass": n, "signal": prof["body"].get("signal") if prof else None}
    st["disposition"] = None
    ev = {"available": True, "reason": None, "commit": st["verified"], "pass": n,
          "signal": (prof["body"].get("signal") if prof else None) or "none", "measurement": m["id"],
          "baselineUs": num(m["target"]), "hotspots": hot}
    return NativeResult("done", {"state": _save(ctx, state, st, "profile"), "ready": True, "evidence": ev},
                        note=f"{st['verified']} at {num(m['target'])} us, pass {n}")


def _identity(p: dict[str, Any]) -> str:
    return _sha([p["transformation"], sorted(p["locations"]), sorted(p["parameters"])])


def _scope(setup: dict[str, Any], commit: str) -> str:
    env = _sha([setup[k] for k in ("device", "configuration", "build", "driver", "runtime")])[:12]
    return f"{commit}|{','.join(sorted(w['id'] for w in setup['workloads']))}|{env}"


@impl("perf.select")
@_wrap
def select(ctx, values):
    state, setup = values["state"], ctx.setup
    st = _load(ctx, state)
    if st["profile"] is None or st["profile"]["commit"] != st["verified"]:
        raise InvalidOutput("Select needs a fresh profile of the verified commit")
    scope = _scope(setup, st["verified"])
    inv = {k: dict(v) for k, v in (st["inventory"].get(scope) or {}).items()}
    skipped = []
    for p in values["proposals"]["plans"]:
        ident = _identity(p)
        if ident in inv:
            if p["id"] != inv[ident]["id"] and p["id"] not in inv[ident]["aliases"]:
                inv[ident]["aliases"] = [*inv[ident]["aliases"], p["id"]]
            skipped.append({"id": p["id"], "as": inv[ident]["id"], "status": inv[ident]["status"]})
            continue
        inv[ident] = {**p, "identity": ident, "base": st["verified"], "status": "untried", "aliases": [],
                      "reason": None}
    st["selections"] = [*st["selections"], {"round": ctx.run.iteration, "pass": st["profile"]["pass"],
                                            "proposed": [p["id"] for p in values["proposals"]["plans"]],
                                            "skipped": skipped}]
    eligible = sorted((p for p in inv.values() if p["status"] == "untried" and p["feasible"]
                       and p["predictedPercent"] >= setup["minPredicted"] and p["recoverableUs"] > 0),
                      key=lambda p: (-p["recoverableUs"], p["id"]))
    if not eligible:
        st["inventory"] = {**st["inventory"], scope: inv}
        st["disposition"] = "no_candidate"
        return NativeResult("done", {"state": _save(ctx, state, st, "select"), "selected": False,
                                     "reservation": {"available": False, "reason": "no_candidate", "reservation": None,
                                                     "base": None, "plan": None}}, note="no_candidate")
    win = eligible[0]
    rid = f"rsv-{len(st['reservations']) + 1}"
    win.update(status="reserved", reservation=rid)
    st["inventory"] = {**st["inventory"], scope: inv}
    res = {"id": rid, "plan": win["id"], "identity": win["identity"], "base": st["verified"], "scope": scope,
           "round": ctx.run.iteration, "op": ctx.op_id}
    st.update(reservations=[*st["reservations"], res], reservation=res, disposition=None)
    plan = {k: win[k] for k in ("id", "transformation", "locations", "parameters", "recoverableUs", "predictedPercent",
                                "feasible", "estimateMinutes", "rationale")}
    ref = _save(ctx, state, st, "select")
    _faulted(ctx, "reservation")  # a replay of this operation finds the record above and reserves nothing new
    return NativeResult("done", {"state": ref, "selected": True,
                                 "reservation": {"available": True, "reason": None, "reservation": rid,
                                                 "base": st["verified"], "plan": plan}},
                        note=f"reserved {rid} for {win['id']} ({win['recoverableUs']} us)")


@impl("perf.attach")
@_wrap
def attach(ctx, values):
    state = values["state"]
    st = _load(ctx, state)
    c, res = values["candidate"], st["reservation"]
    if res is None or c["reservation"] != res["id"] or c["base"] != st["verified"] or res["base"] != st["verified"]:
        raise InvalidOutput("the candidate is not bound to the active reservation on the verified base")
    if not c["head"] or c["head"] == c["base"]:
        raise InvalidOutput("the candidate names a new head on its base")
    st.update(candidate=dict(c), disposition="validate")
    return NativeResult("done", {"state": _save(ctx, state, st, "attach")}, note=f"pending {c['head']}")


@impl("perf.check")
@_wrap
def check(ctx, values):
    st = _load(ctx, values["state"])
    d = st["disposition"]
    if d in STOPS:
        return NativeResult("done", {"ready": False}, note=d)
    if d == "validate" and st["candidate"] is not None:
        return NativeResult("done", {"ready": True}, note=f"candidate {st['candidate']['head']}")
    pair = st["pair"]
    if d == "head_changed" and pair and pair.get("pendingHead") and st["reservation"] \
            and pair["reservation"] == st["reservation"]["id"]:
        return NativeResult("done", {"ready": True}, note=f"replacement {pair['pendingHead']}")
    raise InvalidOutput(f"inconsistent state at Check (disposition {d})")


def _plan_status(st: dict[str, Any], res: dict[str, Any], status: str, reason: str | None = None) -> None:
    inv = dict(st["inventory"].get(res["scope"]) or {})
    p = dict(inv[res["identity"]])
    p.update(status=status, reason=reason)
    inv[res["identity"]] = p
    st["inventory"] = {**st["inventory"], res["scope"]: inv}


def _baseline(st: dict[str, Any]) -> dict[str, Any]:
    prof = st["profile"]
    if prof is None or prof["commit"] != st["verified"]:
        raise InvalidOutput("no pre-promotion baseline measurement of the verified commit")
    return prof


@impl("perf.validate")
@_wrap
def validate(ctx, values):
    state, setup = values["state"], ctx.setup
    st = _load(ctx, state)
    pair, res = st["pair"], st["reservation"]
    base = _baseline(st)
    if pair is not None and pair.get("pendingHead"):
        head = pair["pendingHead"]
        pr = _pr(ctx, pair)
        if pr is None or pr.get("state") != "open" or pr.get("head") != head or pr.get("base") != pair["base"] \
                or pr.get("branch") != setup["branch"]:
            st["disposition"] = "reconcile"
            st["events"] = [*st["events"], {"round": ctx.run.iteration, "at": "validate", "pr": pair["optimization"],
                                            "state": (pr or {}).get("state"), "head": (pr or {}).get("head")}]
            return NativeResult("done", {"state": _save(ctx, state, st, "validate"), "proceed": True, "create": False},
                                note=f"reconcile: the provider no longer reports {head} open on {pair['base']}")
    elif st["candidate"] is not None:
        head = st["candidate"]["head"]
    else:
        raise InvalidOutput("Validate needs an attached candidate or a replacement head")
    m = _measure(ctx, st, head, "candidate")
    ok, why = gate(setup, base, m)
    st["validations"] = [*st["validations"], {"round": ctx.run.iteration, "head": head, "measurement": m["id"],
                                              "baseline": base["measurement"], "target": m["target"],
                                              "guard": m["guard"], "accepted": ok, "reason": why}]
    if not ok:
        _plan_status(st, res, "rejected", why)
        st["rejected"] = [*st["rejected"], {"plan": res["plan"], "base": res["base"], "reason": why,
                                            "us": m["target"], "head": head}]
        if pair is not None:
            st["pairs"] = [*st["pairs"], {**pair, "disposition": "ineligible"}]
        st.update(candidate=None, pair=None, reservation=None, disposition="rejected")
        return NativeResult("done", {"state": _save(ctx, state, st, "validate"), "proceed": False, "create": False},
                            note=f"rejected {head}: {why} at {num(m['target'])} us")
    if pair is not None:
        st["pair"] = {**pair, "head": head, "validated": head, "pendingHead": None, "approval": None}
        st["disposition"] = "accepted_existing"
        create = False
    else:
        _plan_status(st, res, "accepted")
        st["disposition"] = "accepted"
        create = True
    return NativeResult("done", {"state": _save(ctx, state, st, "validate"), "proceed": True, "create": create},
                        note=f"{st['disposition']} {head} at {num(m['target'])} us")


@impl("perf.link")
@_wrap
async def link(ctx, values):
    state, setup = values["state"], ctx.setup
    st = _load(ctx, state)
    c, res = st["candidate"], st["reservation"]
    if st["disposition"] != "accepted" or c is None or st["pair"] is not None:
        raise InvalidOutput("Link needs a first acceptance without an active pair")
    n = len(st["pairs"]) + 1
    sink, root = _world(ctx).sink, _root(ctx)
    rc, opt = f"rc-{n}", f"opt-{n}"
    common = {"providerAccount": setup["providerAccount"], "repositoryId": setup["repositoryId"],
              "branch": setup["branch"], "base": st["verified"], "synthetic": True}
    got_rc = await ctx.effect("root_cause", lambda: sink.write(root, f"{ctx.op_id}#root_cause", "perf.link@1", {
        **common, "pr": rc, "kind": "root_cause", "plan": res["plan"], "profile": st["profile"]["measurement"]}),
        lambda: sink.find(f"{ctx.op_id}#root_cause"), effect="perf.link@1")
    got_opt = await ctx.effect("optimization", lambda: sink.write(root, f"{ctx.op_id}#optimization", "perf.link@1", {
        **common, "pr": opt, "kind": "optimization", "head": c["head"], "rootCause": rc,
        "validation": st["validations"][-1]["measurement"]}),
        lambda: sink.find(f"{ctx.op_id}#optimization"), effect="perf.link@1")
    now = ctx.now()
    st["pair"] = {"rootCause": rc, "optimization": opt, "effects": [got_rc["effect"], got_opt["effect"]],
                  "base": st["verified"], "head": c["head"], "validated": c["head"], "pendingHead": None,
                  "reservation": res["id"], "approval": None, "createdAt": now,
                  "deadline": now + setup["deadlineSeconds"], "round": ctx.run.iteration}
    st["candidate"] = None
    return NativeResult("done", {"state": _save(ctx, state, st, "link")}, note=f"{rc} then {opt} for {c['head']}")


def _ticket(ctx: Any, pair: dict[str, Any]) -> str:
    return f"{_root(ctx)}:{pair['optimization']}:{pair['head']}"


@impl("perf.inspect")
@_wrap
def inspect(ctx, values):
    setup = ctx.setup
    st = _load(ctx, values["state"])
    pair = st["pair"]
    if pair is None:
        raise InvalidOutput("Inspect pair needs an active pair")
    review = st["disposition"] != "reconcile" and (pair["approval"] is None or pair["approval"]["head"] != pair["head"])
    return NativeResult("done", {"review": review, "ticket": _ticket(ctx, pair), "account": setup["providerAccount"],
                                 "repository": setup["repositoryId"], "pr": pair["optimization"],
                                 "deadline": pair["deadline"]},
                        note=("approval required for " + pair["head"]) if review else "provider check")


def _launcher(ctx: Any) -> str:
    return _world(ctx).ledger.launcher(_root(ctx)) or ""


@impl("perf.review")
@_wrap
def review(ctx, values, payload):
    state = values["state"]
    st = _load(ctx, state)
    pair = st["pair"]
    actor = str(payload.get("actor") or "")
    if pair is None or values["ticket"] != _ticket(ctx, pair) or not actor or actor == _launcher(ctx):
        return None  # a stale ticket or a self-approval authorizes nothing; the wait stays open
    if payload.get("value") is not True:
        st["approvals"] = [*st["approvals"], {"head": pair["head"], "actor": actor, "decision": False,
                                              "admission": payload.get("replyId")}]
        _stop(ctx, state, st, "review_rejected", f"{actor} refused {pair['head']}")
    proof = {"head": pair["head"], "actor": actor, "decision": True, "admission": payload.get("replyId"),
             "round": ctx.run.iteration}
    st["approvals"] = [*st["approvals"], proof]
    st["pair"] = {**pair, "approval": proof}
    return NativeResult("approved", {"state": _save(ctx, state, st, "review"), "proceed": True},
                        note=f"approved {pair['head']} by {actor}")


@impl("perf.observe")
@_wrap
def observe(ctx, values, payload):
    state, setup = values["state"], ctx.setup
    st = _load(ctx, state)
    pair = st["pair"]
    if pair is None:
        return None
    if ctx.now() > pair["deadline"]:
        _stop(ctx, state, st, "merge_timeout", f"{pair['optimization']} passed its deadline")
    pr = _pr(ctx, pair)
    if pr is None:
        return None
    st["events"] = [*st["events"], {"round": ctx.run.iteration, "at": "observe", "delivery": payload.get("deliveryId"),
                                    "pr": pair["optimization"], "state": pr.get("state"), "head": pr.get("head")}]
    moved = pr.get("base") != pair["base"] or pr.get("branch") != setup["branch"]
    if pr.get("state") == "closed":
        _stop(ctx, state, st, "pr_closed", f"{pair['optimization']} was closed")
    if pr.get("state") == "open":
        if moved:
            _stop(ctx, state, st, "base_changed", f"{pair['optimization']} now targets {pr.get('branch')}/{pr.get('base')}")
        if pr.get("head") in (pair["head"], pair.get("pendingHead")):
            return None  # nothing changed: keep waiting
        st["pair"] = {**pair, "pendingHead": pr["head"], "approval": None}
        st["disposition"] = "head_changed"
        return NativeResult("observed", {"state": _save(ctx, state, st, "observe"), "merged": False},
                            note=f"head_changed: {pair['head']} -> {pr['head']}")
    if pr.get("state") != "merged":
        return None
    appr = pair.get("approval")
    proof = [moved and "the merged base or branch is not the pair's",
             pr.get("head") != pair["validated"] and f"the merged head {pr.get('head')} was not validated",
             pr.get("head") != pair["head"] and "the merged head is not the accepted head",
             (appr is None or appr["head"] != pr.get("head")) and "no approval of the merged head",
             not (type(pr.get("checkSequence")) is int and type(pr.get("mergeSequence")) is int
                  and pr["checkSequence"] < pr["mergeSequence"]) and "no trusted successful check before the merge",
             not pr.get("mergeCommit") and "no merge commit"]
    missing = [p for p in proof if p]
    if missing:
        _stop(ctx, state, st, "unvalidated_merge", "; ".join(missing))
    st["pair"] = {**pair, "merge": {"commit": pr["mergeCommit"], "head": pr["head"],
                                    "checkSequence": pr["checkSequence"], "mergeSequence": pr["mergeSequence"],
                                    "delivery": payload.get("deliveryId")}}
    st["disposition"] = "merged"
    return NativeResult("observed", {"state": _save(ctx, state, st, "observe"), "merged": True},
                        note=f"merged {pr['head']} as {pr['mergeCommit']}")


@impl("perf.verify")
@_wrap
def verify(ctx, values):
    state, setup = values["state"], ctx.setup
    st = _load(ctx, state)
    pair = st["pair"]
    if pair is None or st["disposition"] != "merged" or not pair.get("merge"):
        raise InvalidOutput("Verify needs a confirmed merge")
    mg = pair["merge"]
    key = f"{_root(ctx)}|{setup['providerAccount']}|{setup['repositoryId']}|{pair['optimization']}|{mg['commit']}"
    host = _world(ctx).host
    held = host.session.read(lambda db: db.execute("SELECT artifact_id FROM merge_receipt WHERE delivery_key=?",
                                                   (key,)).fetchone())
    if held and _world(ctx).ledger.artifact_operation(held[0]) != ctx.op_id:
        raise InvalidOutput(f"{mg['commit']} was already promoted")
    earlier = {m["sampleSet"] for m in st["measurements"]}
    m = _measure(ctx, st, mg["commit"], "merge")
    base = _baseline(st)
    if m["sampleSet"] in earlier:
        _stop(ctx, state, st, "post_merge_verification_failed",
              f"the merge samples of {mg['commit']} replay an earlier measurement ({m['sampleSet']})")
    ok, why = gate(setup, base, m)
    if not ok:
        _stop(ctx, state, st, "post_merge_verification_failed", f"{mg['commit']}: {why} at {num(m['target'])} us")
    promo = {"round": ctx.run.iteration, "from": st["verified"], "to": mg["commit"], "us": m["target"],
             "pr": pair["optimization"], "head": mg["head"], "checkSequence": mg["checkSequence"],
             "mergeSequence": mg["mergeSequence"], "measurement": m["id"], "baseline": base["measurement"]}
    st["pairs"] = [*st["pairs"], {**pair, "disposition": "promoted"}]
    st.update(verified=mg["commit"], verifiedT=m["target"], verifiedG=m["guard"], pair=None, reservation=None,
              candidate=None, profile=None, promotions=[*st["promotions"], promo], disposition="promoted")
    ref = _save(ctx, state, st, "verify")

    def receipt(db):
        db.execute("INSERT OR IGNORE INTO merge_receipt(receipt_id,artifact_id,delivery_key,body,seq) "
                   "VALUES(?,?,?,?,(SELECT coalesce(max(seq),0)+1 FROM merge_receipt))",
                   ("mr_" + _sha([key])[:16], ref["ref"]["ref"], key, canonical(promo)))
    host.session.write(receipt)
    return NativeResult("done", {"state": ref}, note=f"promoted {mg['commit']} at {num(m['target'])} us")


@impl("perf.resolve")
@_wrap
def resolve(ctx, values):
    state, setup = values["state"], ctx.setup
    st = _load(ctx, state)
    d = st["disposition"]
    if d in STOPS:
        route, mode = d, "profile"
    elif d == "promoted":
        route, mode = ("target_met" if q(st["verifiedT"]) <= setup["goal"] else "repeat"), "profile"
    elif d == "rejected":
        route, mode = "repeat", "profile"
    elif d == "head_changed":
        route, mode = "repeat", "validate"
    else:
        raise InvalidOutput(f"Resolve cannot classify the disposition {d}")
    st["mode"] = mode
    if route != "repeat":
        st["disposition"] = route
    return NativeResult("done", {"state": _save(ctx, state, st, "resolve"), "route": route},
                        note=f"{route} ({mode})" if route == "repeat" else route)


@impl("perf.stop")
@_wrap
def stop(ctx, values):
    st = _load(ctx, values["state"])
    _stop(ctx, values["state"], st, values["reason"], f"{values['reason']} at {ctx.node}")


@impl("perf.finish")
@_wrap
def finish(ctx, values):
    st = _load(ctx, values["state"])
    reason = values["reason"]
    if reason == "budget_exhausted":
        st["exhausted"] = sorted({*st["exhausted"], "rounds"})
    pairs = list(st["pairs"]) + ([{**st["pair"], "disposition": "closed"}] if st["pair"] else [])
    o = q(st["originalT"]) if st["originalT"] is not None else None
    v = q(st["verifiedT"]) if st["verifiedT"] is not None else None
    report = {
        "synthetic": True, "reason": reason, "original": st["original"], "verified": st["verified"],
        "originalUs": num(o) if o is not None else 0, "verifiedUs": num(v) if v is not None else 0,
        "reductionPercent": num((o - v) * 100 / o) if o else 0, "reservations": len(st["reservations"]),
        "exhausted": st["exhausted"],
        "promotions": [{"round": p["round"], "from": p["from"], "to": p["to"], "us": num(p["us"]), "pr": p["pr"],
                        "head": p["head"], "checkSequence": p["checkSequence"], "mergeSequence": p["mergeSequence"],
                        "measurement": p["measurement"]} for p in st["promotions"]],
        "pairs": [{"rootCause": p["rootCause"], "optimization": p["optimization"], "base": p["base"],
                   "head": p["head"], "disposition": p["disposition"]} for p in pairs],
        "rejected": [{"plan": r["plan"], "base": r["base"], "reason": r["reason"],
                      "us": num(r["us"]) if r.get("us") is not None else None} for r in st["rejected"]],
        "measurements": [{"id": m["id"], "commit": m["commit"], "phase": m["phase"], "target": num(m["target"]),
                          "guard": num(m["guard"])} for m in st["measurements"]]}
    status = "completed" if reason == "target_met" else "partial"
    return NativeResult("end", {"report": report}, status=status,
                        note=f"{reason}: {st['verified']} at {report['verifiedUs']} us")


def history(host: Any, ref: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """The sealed history record a PerfState reference names, read as the run of `ctx` (see `Artifacts.get`)."""
    return host.world.artifacts.get(ref, "perf_state", ctx)



# ====================================================================== the gain-gated sample pair (nested fixtures)
def _pct(base: int, sample: int) -> str:
    return fs(Fraction(100 * (base - sample), base)) if base else "n/a"


@impl("perf.sample")
def sample(desc: dict[str, Any]):
    def run(ctx, values):
        outer, rnd = values["outer"], values["round"]
        row = _latest(_obs(ctx, "sample"), outer=outer, round=rnd)
        if row is None or not isinstance(row["body"].get("us"), int) or isinstance(row["body"]["us"], bool):
            raise Fail("missing_observation", f"no integer sample for outer Round {outer}, local Round {rnd}")
        us = row["body"]["us"]
        sim = bool(row.get("simulated"))
        return NativeResult("done", {"sample": us}, note=f"{us} us at R{outer}.{rnd}" + (" (simulated)" if sim else ""),
                            decision={"observation": row["id"], "sha256": row["sha256"], "simulated": sim,
                                      "base": values["base"]})
    return run


@impl("perf.patch-sample")
def patch_sample(desc: dict[str, Any]):
    def run(ctx, values):
        outer, rnd, plan, patch = values["outer"], values["round"], values["plan"], values["patch"]
        if patch != f"{plan}@{outer}.{rnd}":
            raise Fail("unbound_patch", f"the patch {patch!r} is not bound to plan {plan!r} at R{outer}.{rnd}")
        row = _latest(_obs(ctx, "sample"), outer=outer, round=rnd)
        if row is None or not isinstance(row["body"].get("us"), int) or isinstance(row["body"]["us"], bool):
            raise Fail("missing_observation", f"no integer sample for outer Round {outer}, local Round {rnd}")
        if row["body"].get("plan") not in (None, plan):
            raise Fail("unbound_patch", f"the observation {row['id']} measured plan {row['body']['plan']!r}, not {plan!r}")
        us = row["body"]["us"]
        sim = bool(row.get("simulated"))
        return NativeResult("done", {"sample": us},
                            note=f"{us} us at R{outer}.{rnd} for {patch}" + (" (simulated)" if sim else ""),
                            decision={"observation": row["id"], "sha256": row["sha256"], "simulated": sim,
                                      "base": values["base"], "plan": plan, "patch": patch})
    return run


@impl("perf.gain")
def gain(desc: dict[str, Any]):
    def run(ctx, values):
        base, smp, least = values["base"], values["sample"], values["minPercent"]
        if base <= 0 or smp < 0 or least < 0:
            raise Fail("invalid_measurement", f"base {base}, sample {smp} and minimum {least} must be non-negative")
        _faulted(ctx, "check", outer=values["outer"], round=values["round"])
        ok = 100 * (base - smp) >= least * base
        verified = smp if ok else base
        verdict = "accepted" if ok else "rejected"
        return NativeResult("done", {"verified": verified, "saved": base - verified, "accepted": ok},
                            note=f"{verdict} {smp} against {base}: {_pct(base, smp)} % gain, minimum {least} %",
                            decision={"gainPercent": _pct(base, smp), "minPercent": least, "accepted": ok})
    return run
