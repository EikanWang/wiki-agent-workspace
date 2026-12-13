"""The composition fixtures (requirements V7, contracts/Composition.md part K): the test-only release
`composition-fixture@1`, its handlers, the scripted model of its two leaf roles and the three-level reference project.

Everything here is SYNTHETIC DATA; no handler has an external side effect (`demo.publish` writes to the fixture world).

    optimize@1     the parent: an outer Loop (2 rounds) calls the Round Agent, compares its verified latency with the
                   goal and repeats or exits; a partial round exits `round_exhausted`
    round-cycle@1  the Round Agent: a local Loop (2 attempts) calls the Candidate Agent and checks its patch with the
                   trusted measurement task; accepted → completed, budget_exhausted → partial
    candidate@1    the Candidate Agent: two leaf Agents (demo.analyst plans, demo.engineer implements); only the plan
                   and patch references cross its return boundary

The scripted model receives the named inputs of each leaf and replies with a plan or patch name only (never a
measurement or a route). `demo.check` reads the observation of (outer round, local attempt) from the fixture world
through the bound patch: (1, 1) → 99, (1, 2) → 76, (2, 1) → 69 µs; it accepts when 100 × (base − observed) ≥ 3 × base,
else it emits the previous base with saving 0 and keeps the rejected sample in its own audit record only.

The release also has the test-only handlers the composition rules need beyond part K: `demo.copy` / `demo.done` (a
trivial child), `demo.hold` (a wait for `demo.approved`, correlated by ticket), `demo.publish` (one external effect
under its intent key; the world can make its reconciliation ambiguous) and `demo.audit` / `demo.returnAudit` /
`demo.inspect` (a value with a reviewer-only field and an untrusted consumer of it).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from ..adapters import Adapters, AmbiguousEffect
from ..fixtures import T0, SimulatedCrash, World
from ..isolation import Denied
from ..registry import EventSpec
from .registry import NativeHandler, NativeRegistry, NativeResult, NativeRole, Port, Rejected
from .types import BUILTIN

DIR = Path(__file__).resolve().parent / "composition"
PACKAGES = DIR / "packages"
RELEASE = "composition-fixture@1"
US = "µs"
OBSERVATIONS = {"1.1": 99, "1.2": 76, "2.1": 69}  # (outer round).(local attempt) → synthetic observed latency
PLANS = {(100, 1, 1): "layout", (100, 1, 2): "spill", (76, 2, 1): "sync"}  # (base, outer round, attempt) → plan
ROUND_STATUS = {"accepted": "completed", "budget_exhausted": "partial"}
EVENT = "demo.approved"
MARKER = "PRIVATE-MARKER-ANALYST-SKILL-7f3a"  # in the Analyst Skill text (protected instructions)
TOOL_MARKER = "PRIVATE-MARKER-ANALYST-TOOL-91c2"  # what the Analyst's (refused) local tool call carries
ANALYST = ("You are the analyst of a local latency fixture. Choose the plan of this attempt from the data of this "
           "invocation only.")
ENGINEER = "You are the engineer of a local latency fixture. Implement exactly the referenced plan as one patch."


def _s(base: str = "string", **kw: Any) -> dict[str, Any]:
    return {"kind": "scalar", "base": base, **kw}


def _f(fid: str, t: dict[str, Any], visibility: str = "public") -> dict[str, Any]:
    return {"id": fid, "type": t, "required": True, "nullable": False, "visibility": visibility}


def _types() -> dict[str, Any]:
    ref = [_f("id", _s()), _f("invocation", _s()), _f("baseUs", _s("positiveInteger", unit=US)),
           _f("outerRound", _s("positiveInteger")), _f("attempt", _s("positiveInteger"))]
    return {
        "LatencyUs": _s("positiveInteger", unit=US),
        "DeltaUs": _s("integer", unit=US),
        "LatencyMs": _s("positiveInteger", unit="ms"),
        "Iteration": _s("positiveInteger"),
        "Case": _s(),
        "ExitReason": _s(),
        "Ticket": _s(),
        "Receipt": _s(),
        # immutable references bound to the producer invocation, the baseline and the (outer round, attempt) pair
        "PlanRef": {"kind": "record", "fields": [*copy.deepcopy(ref), _f("plan", _s())]},
        "PatchRef": {"kind": "record", "fields": [*copy.deepcopy(ref), _f("plan", _s()), _f("patch", _s())]},
        # a plan with a reviewer-only note: only a trusted task may read the whole value
        "AuditedPlan": {"kind": "record", "fields": [_f("plan", _s()), _f("privateNote", _s(), "reviewer")]},
        **copy.deepcopy(BUILTIN),
    }


def _called(ctx: Any, *what: Any) -> None:
    w = ctx.adapters.world
    if w is not None:
        w.data.setdefault("calls", []).append([ctx.handler.name, *what])
        w.changed()


def _ref(ctx: Any, v: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"invocation": ctx.op_id, "baseUs": v["base"], **more}


# --------------------------------------------------------------------------- the two leaf Agents
def _check_name(key: str):
    def check_reply(ctx: Any, values: dict[str, Any], data: Any) -> list[str]:
        if not isinstance(data, dict) or set(data) != {key} or not isinstance(data[key], dict) \
                or set(data[key]) != {"name"} or not isinstance(data[key]["name"], str) or not data[key]["name"]:
            return [f"the data is one object {{{key}: {{name}}}} (a {key} name only: no measurement, no route)"]
        return []
    return check_reply


def _analyze(ctx: Any, v: dict[str, Any], data: dict[str, Any]) -> NativeResult:
    name = data["plan"]["name"]
    plan = {"id": f"plan:{name}:{v['outerRound']}.{v['attempt']}",
            **_ref(ctx, v, outerRound=v["outerRound"], attempt=v["attempt"]), "plan": name}
    return NativeResult("done", {"plan": plan}, note=f"round {v['outerRound']} attempt {v['attempt']}: plan {name}")


def _implement(ctx: Any, v: dict[str, Any], data: dict[str, Any]) -> NativeResult:
    plan, name = v["plan"], data["patch"]["name"]
    if plan["baseUs"] != v["base"]:
        raise Rejected("invalid_input", "the plan was made for another baseline",
                       [{"path": "plan.baseUs", "code": "baseline_mismatch", "message": f"{plan['baseUs']} ≠ {v['base']}"}])
    patch = {"id": f"patch:{name}:{plan['outerRound']}.{plan['attempt']}",
             **_ref(ctx, v, outerRound=plan["outerRound"], attempt=plan["attempt"]), "plan": plan["id"], "patch": name}
    return NativeResult("done", {"patch": patch}, note=f"patch {name} for {plan['id']}")


# --------------------------------------------------------------------------- the trusted check and the Ends
def _check(ctx: Any, v: dict[str, Any]) -> NativeResult:
    base, plan, patch = v["base"], v["plan"], v["patch"]
    bad = [d for d in ((patch["plan"] != plan["id"], "patch.plan", "the patch implements another plan"),
                       (plan["baseUs"] != base or patch["baseUs"] != base, "plan.baseUs", "made for another baseline"),
                       ((plan["outerRound"], plan["attempt"]) != (patch["outerRound"], patch["attempt"]), "patch.attempt",
                        "the patch is of another attempt")) if d[0]]
    if bad:
        raise Rejected("invalid_input", "the patch is not associated with the plan and baseline it is checked against",
                       [{"path": p, "code": "unbound_reference", "message": m} for _, p, m in bad])
    key = f"{patch['outerRound']}.{patch['attempt']}"
    w = ctx.adapters.world
    obs = (w.data.get("observations") if w is not None else None) or OBSERVATIONS
    if key not in obs:
        raise Rejected("invalid_input", f"the fixture has no observation for round {key}",
                       [{"path": "patch", "code": "no_observation", "message": f"observed: {', '.join(sorted(obs))}"}])
    observed = int(obs[key])
    _called(ctx, base, key, observed)
    sample = {"patch": patch["id"], "observedUs": observed, "baseUs": base}
    if 100 * (base - observed) >= 3 * base:
        return NativeResult("accepted", {"verified": observed, "saved": base - observed},
                            note=f"{key}: {base} → {observed} µs accepted", decision={"sample": sample, "accepted": True})
    # a rejected sample stays in this check's own audit record: the outputs carry the previous verified base
    return NativeResult("rejected", {"verified": base, "saved": 0}, note=f"{key}: rejected",
                        decision={"sample": sample, "accepted": False})


def _return_candidate(ctx: Any, v: dict[str, Any]) -> NativeResult:
    return NativeResult("end", {"plan": v["plan"], "patch": v["patch"]}, status="completed",
                        note=f"completed: {v['plan']['plan']} / {v['patch']['patch']}",
                        decision={"audience": ["the receiving call", "demo.check"]})


def _return_round(ctx: Any, v: dict[str, Any]) -> NativeResult:
    status = ROUND_STATUS.get(v["reason"])
    if status is None:
        raise Rejected("invalid_input", f"demo.returnRound has no status for the exit {v['reason']!r}",
                       [{"path": "reason", "code": "unknown_exit", "message": f"one of {', '.join(ROUND_STATUS)}"}])
    return NativeResult("end", {"verifiedUs": v["latency"], "savedUs": v["saving"]}, status=status,
                        note=f"{status} / {v['reason']} at {v['latency']} µs (saved {v['saving']})")


def _finish(ctx: Any, v: dict[str, Any]) -> NativeResult:
    status = "completed" if v["reason"] == "target_met" else "partial"
    return NativeResult("end", {"final": v["latency"], "status": status}, status=status,
                        note=f"{status} / {v['reason']} at {v['latency']} µs")


# --------------------------------------------------------------------------- test-only handlers
def _copy(ctx: Any, v: dict[str, Any]) -> NativeResult:
    _called(ctx, v["latency"])
    return NativeResult("done", {"latency": v["latency"]})


def _done(ctx: Any, v: dict[str, Any]) -> NativeResult:
    return NativeResult("end", {"final": v["latency"]}, status="completed", note=f"completed at {v['latency']} µs")


def _hold(ctx: Any, v: dict[str, Any], payload: dict[str, Any]) -> NativeResult | None:
    if payload.get("ticket") != v["ticket"]:
        return None
    _called(ctx, v["ticket"])
    return NativeResult("approved", {"approver": str(payload.get("by") or "reviewer")}, note=f"{v['ticket']} approved")


async def _publish(ctx: Any, v: dict[str, Any]) -> NativeResult:
    w = ctx.adapters.world

    async def create() -> dict[str, Any]:
        n = len(w.data.setdefault("published", [])) + 1
        w.data["published"].append({"n": n, "latency": v["latency"], "op": ctx.op_id})
        w.changed()
        if w.data.get("crashAfterWrite"):  # the write happened; the worker dies before recording it
            w.data["crashAfterWrite"] = False
            w.changed()
            raise SimulatedCrash(f"crash after publishing #{n}")
        return {"receipt": f"pub-{n}"}

    async def find() -> dict[str, Any] | None:
        if w.data.get("ambiguous"):
            raise AmbiguousEffect("the provider cannot say whether the earlier publication happened")
        got = [p for p in w.data.get("published", []) if p["op"] == ctx.op_id]
        return {"receipt": f"pub-{got[0]['n']}"} if got else None

    ident = await ctx.effect("publish", create, find, effect="demo.publish")
    return NativeResult("done", {"receipt": ident["receipt"]}, note=f"published {ident['receipt']} ({ident['_how']})")


def _audit(ctx: Any, v: dict[str, Any]) -> NativeResult:
    return NativeResult("done", {"plan": {"plan": "audited", "privateNote": f"reviewer only: {v['latency']} µs"}})


def _return_audit(ctx: Any, v: dict[str, Any]) -> NativeResult:
    return NativeResult("end", {"plan": v["plan"]}, status="completed")


def _inspect(ctx: Any, v: dict[str, Any]) -> NativeResult:
    return NativeResult("done", {"latency": 1})


def release() -> NativeRegistry:
    reg = NativeRegistry(RELEASE, _types(), model={"id": "scripted@1", "externalTools": []})
    reg.metadata = {"translatedFrom": "contracts/Composition.md part K (a test-only release)"}
    reg.events[EVENT] = EventSpec(EVENT, ("ticket",), ("ticket", "by"))
    reg.packages.register("demo.analyst@1", PACKAGES / "demo-analyst")
    reg.packages.register("demo.engineer@1", PACKAGES / "demo-engineer")
    lat, it = Port("LatencyUs"), Port("Iteration")
    reg.add(NativeHandler(
        "demo.analyze", "agent", "Analyze", "Chooses the plan of one local attempt (the model names it; the reference is "
                                            "bound to this invocation, the baseline and the iteration pair).",
        inputs={"base": lat, "outerRound": it, "attempt": it}, outputs={"plan": Port("PlanRef")},
        outcomes={"done": ("plan",)}, run=_analyze, check=_check_name("plan"),
        role=NativeRole("demo.analyst", "Analyst", ANALYST, "demo.analyst@1", "scripted@1")))
    reg.add(NativeHandler(
        "demo.implement", "agent", "Implement", "Implements the referenced plan as one patch bound to it.",
        inputs={"base": lat, "plan": Port("PlanRef")}, outputs={"patch": Port("PatchRef")},
        outcomes={"done": ("patch",)}, run=_implement, check=_check_name("patch"),
        role=NativeRole("demo.engineer", "Engineer", ENGINEER, "demo.engineer@1", "scripted@1")))
    reg.add(NativeHandler(
        "demo.check", "task", "Check", "The trusted measurement: reads the observation of the bound patch; accepts when "
                                       "100 × (base − observed) ≥ 3 × base, else emits the previous base and saving 0.",
        inputs={"base": lat, "plan": Port("PlanRef"), "patch": Port("PatchRef")},
        outputs={"verified": lat, "saved": Port("DeltaUs")},
        outcomes={"accepted": ("verified", "saved"), "rejected": ("verified", "saved")}, run=_check))
    reg.add(NativeHandler(
        "demo.returnCandidate", "end", "Return candidate", "Returns the approved plan and patch references (completed).",
        inputs={"plan": Port("PlanRef"), "patch": Port("PatchRef")},
        outputs={"plan": Port("PlanRef"), "patch": Port("PatchRef")}, outcomes={"end": ("plan", "patch")},
        run=_return_candidate, statuses=("completed",)))
    reg.add(NativeHandler(
        "demo.returnRound", "end", "Return round", "Publishes the verified latency and saving: accepted → completed, "
                                                   "budget_exhausted → partial.",
        inputs={"latency": lat, "saving": Port("DeltaUs"), "reason": Port("ExitReason")},
        outputs={"verifiedUs": lat, "savedUs": Port("DeltaUs")}, outcomes={"end": ("verifiedUs", "savedUs")},
        run=_return_round, statuses=("completed", "partial")))
    reg.add(NativeHandler(
        "demo.finish", "end", "Finish", "Returns the final latency: completed only for target_met, else partial.",
        inputs={"latency": lat, "reason": Port("ExitReason")},
        outputs={"final": lat, "status": Port("RunStatus")}, outcomes={"end": ("final", "status")},
        run=_finish, statuses=("completed", "partial")))
    # test-only
    reg.add(NativeHandler("demo.copy", "task", "Copy", "Copies its latency (a trivial child step).",
                          inputs={"latency": lat}, outputs={"latency": lat}, outcomes={"done": ("latency",)}, run=_copy))
    reg.add(NativeHandler("demo.done", "end", "Done", "Returns its latency with status completed.",
                          inputs={"latency": lat}, outputs={"final": lat}, outcomes={"end": ("final",)}, run=_done,
                          statuses=("completed",)))
    reg.add(NativeHandler("demo.hold", "wait", "Hold for approval",
                          f"Waits for {EVENT} with the same ticket (timeout after one hour).",
                          inputs={"ticket": Port("Ticket")}, outputs={"approver": Port("Ticket")},
                          outcomes={"approved": ("approver",), "timeout": ()}, run=lambda *a: None, resolve=_hold,
                          config={"event": EVENT, "correlateBy": {"ticket": "ticket"}, "timeoutSeconds": 3600}))
    reg.add(NativeHandler("demo.publish", "task", "Publish", "One external write (to the fixture world) under its intent "
                                                             "key; reconciled by its operation after a restart.",
                          inputs={"latency": lat}, outputs={"receipt": Port("Receipt")}, outcomes={"done": ("receipt",)},
                          run=_publish))
    reg.add(NativeHandler("demo.audit", "task", "Audit", "Writes a plan with a reviewer-only note.",
                          inputs={"latency": lat}, outputs={"plan": Port("AuditedPlan")}, outcomes={"done": ("plan",)},
                          run=_audit))
    reg.add(NativeHandler("demo.returnAudit", "end", "Return audit", "A trusted End that returns the audited plan.",
                          inputs={"plan": Port("AuditedPlan")}, outputs={"plan": Port("AuditedPlan")},
                          outcomes={"end": ("plan",)}, run=_return_audit, statuses=("completed",), trusted=True))
    reg.add(NativeHandler("demo.inspect", "task", "Inspect", "An ordinary (untrusted) reader of an audited plan.",
                          inputs={"plan": Port("AuditedPlan")}, outputs={"latency": lat}, outcomes={"done": ("latency",)},
                          run=_inspect))
    return reg


def releases() -> dict[str, NativeRegistry]:
    return {RELEASE: release()}


class ScriptedLeaves:
    """scripted@1 of the two leaf roles: replies from the data each leaf was actually given (a plan or patch name)."""

    def __init__(self, world: World):
        self.world = world

    async def invoke(self, request: dict[str, Any], tools: Any) -> dict[str, Any]:
        from ..engine import Fail

        w = self.world
        data = request["data"]
        w.data["modelCalls"] = w.data.get("modelCalls", 0) + 1
        # protected instrumentation: whether this leaf's instructions carried the Analyst marker (never the text)
        seen = any(MARKER in m.get("content", "") for m in request.get("messages", []) if m.get("role") == "system")
        w.data.setdefault("markerSeen", []).append([request["handler"], seen])
        if request["handler"] == "demo.analyze":
            key = (data.get("base"), data.get("outerRound"), data.get("attempt"))
            w.data.setdefault("calls", []).append([request["handler"], *key])
            w.changed()
            if w.data.get("toolProbe"):  # the Analyst tries a local tool with a private marker: refused, never traced
                try:
                    await tools.call("private.read", {"marker": TOOL_MARKER})
                except Denied:
                    pass
            plan = (w.data.get("plans") or {}).get(".".join(map(str, key))) or PLANS.get(key)  # type: ignore[arg-type]
            if plan is None:
                raise Fail("invalid_input", f"the scripted Analyst has no plan for {key}")
            return {"outcome": "done", "data": {"plan": {"name": plan}}}
        if request["handler"] == "demo.implement":
            plan = data.get("plan") or {}
            w.data.setdefault("calls", []).append([request["handler"], data.get("base"), plan.get("id")])
            w.changed()
            return {"outcome": "done", "data": {"patch": {"name": f"{plan.get('plan')}-patch"}}}
        raise Fail("invalid_input", f"the scripted model has no role for {request['handler']}")


# --------------------------------------------------------------------------- the fixture catalogue
RELEASES = (RELEASE,)
FILES = {"optimize": "optimize.json", "round-cycle": "round-cycle.json", "candidate": "candidate.json"}
TEMPLATES = {"optimize": ("Optimize (composition: three levels, schema 4)", RELEASE),
             "round-cycle": ("Round cycle (composition child, schema 4)", RELEASE),
             "candidate": ("Candidate (composition leaf workflow, schema 4)", RELEASE)}
DEPENDS = {"optimize": ("candidate", "round-cycle"), "round-cycle": ("candidate",), "candidate": ()}
START = {"startUs": 100, "goalUs": 70}
FIXTURES: dict[str, dict[str, Any]] = {
    "optimize-default": {"workflow": "optimize", "title": "Optimize · start 100 µs, goal 70 µs", "inputs": START,
                         "expected": {"status": "completed", "exitReason": "target_met", "final": 69, "iterations": 2}},
    "optimize-obs-98": {"workflow": "optimize", "title": "Optimize · second observation 98 µs (round exhausted)",
                        "inputs": START, "observations": {"1.2": 98},
                        "expected": {"status": "partial", "exitReason": "round_exhausted", "final": 100, "iterations": 1}},
    "optimize-goal-76": {"workflow": "optimize", "title": "Optimize · goal 76 µs (met in round 1)",
                         "inputs": {"startUs": 100, "goalUs": 76},
                         "expected": {"status": "completed", "exitReason": "target_met", "final": 76, "iterations": 1}},
    "optimize-goal-68": {"workflow": "optimize", "title": "Optimize · goal 68 µs (outer budget exhausted)",
                         "inputs": {"startUs": 100, "goalUs": 68},
                         "expected": {"status": "partial", "exitReason": "budget_exhausted", "final": 69, "iterations": 2}},
}


def load(wf_id: str) -> dict[str, Any]:
    return json.loads((DIR / FILES[wf_id]).read_text("utf-8"))


def definition_for(name: str) -> dict[str, Any]:
    return load(FIXTURES[name]["workflow"] if name in FIXTURES else name)


def dependencies(name: str) -> list[dict[str, Any]]:
    """The definitions a fixture's or template's workflow calls (transitively), callees first."""
    wf = FIXTURES[name]["workflow"] if name in FIXTURES else name
    return [load(x) for x in DEPENDS.get(wf, ())]


def inputs_for(name: str) -> dict[str, Any]:
    return copy.deepcopy(FIXTURES[name]["inputs"]) if name in FIXTURES else {}


def make_world(name: str, world_json: dict[str, Any] | None = None) -> World:
    if world_json is not None:
        return World(world_json)
    obs = {**OBSERVATIONS, **(FIXTURES.get(name, {}).get("observations") or {})}
    return World({"kind": "composition", "variant": name, "clock": T0, "modelCalls": 0, "calls": [], "observations": obs})


def adapters_for(name: str, world: World) -> Adapters:
    return Adapters(mode="fixture", model=ScriptedLeaves(world), clock=world.clock, label=f"fixture: {name}", world=world)


def actions(name: str) -> list[str]:
    return []
