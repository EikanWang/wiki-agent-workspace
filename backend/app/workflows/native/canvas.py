"""The latency canvas fixtures (requirements V7, contracts/Native.md part E and modules/03-Skills.md §5.1): three
native releases, their handlers, the scripted model of the probe and their fixture catalogue.

Everything here is SYNTHETIC DATA; no handler has an external side effect.

    canvas-fixture@1   the part E release: `fixture.measure` (task) and `fixture.finish` (end), nothing else
    skill-probe@1      the same types and `fixture.finish`, with `tune/measure` as the Agent leaf
                       `fixture.measure_agent` (role `fixture.analyst`, the read-only package `fixture-measure-agent`
                       registered as `fixture.measure_agent@1`, no tools); only its model reply is scripted
    canvas-lab@1       a test-only release for the graph rules the two above cannot show: tasks for the two arms of
                       a Branch or a Fork, a millisecond type (a wrong unit), a reviewer-only type with a Writer that
                       may not read it, and a promotion action that acts only on a granted approval

`fixture.measure`: (baseline 100, round 1) → verified 76; (76, 2) → 69; saved = baseline − verified; any other pair
fails. `fixture.finish`: `target_met` → completed, `budget_exhausted` → partial.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from ..adapters import Adapters, TransientError
from ..fixtures import T0, World
from .registry import NativeHandler, NativeRegistry, NativeResult, NativeRole, Port, Rejected
from .types import BUILTIN, check

DIR = Path(__file__).resolve().parent / "canvas"
PACKAGES = DIR / "packages"
CANVAS, PROBE, LAB = "canvas-fixture@1", "skill-probe@1", "canvas-lab@1"
US = "µs"
MEASURED = {(100, 1): 76, (76, 2): 69}
STATUS = {"target_met": "completed", "budget_exhausted": "partial"}
ANALYST_INSTRUCTIONS = ("You are the analyst of a local latency fixture. Report the verified latency of this round and the "
                        "latency saved against the baseline, using only the data of this invocation.")


def _types(**extra: Any) -> dict[str, Any]:
    return {
        "LatencyUs": {"kind": "scalar", "base": "positiveInteger", "unit": US},
        "DeltaUs": {"kind": "scalar", "base": "integer", "unit": US},
        "Iteration": {"kind": "scalar", "base": "positiveInteger"},
        "Case": {"kind": "scalar", "base": "string"},
        "ExitReason": {"kind": "scalar", "base": "string"},
        **copy.deepcopy(BUILTIN), **extra,
    }


def _called(ctx: Any, *what: Any) -> None:
    """Record a handler call in the fixture world (what the tests count: one committed call per activation)."""
    w = ctx.adapters.world
    if w is not None:
        w.data.setdefault("calls", []).append([ctx.handler.name, *what])
        w.changed()


# --------------------------------------------------------------------------- the part E handlers
def _measure(ctx: Any, v: dict[str, Any]) -> NativeResult:
    pair = (v["baseline"], v["round"])
    w = ctx.adapters.world
    late = (w.data.get("transient") or {}) if w is not None else {}
    if late.get(str(v["round"]), 0) > 0:  # a fixture switch: this round's value arrives late (the attempt is retried)
        late[str(v["round"])] -= 1
        w.changed()
        raise TransientError(f"the measurement of round {v['round']} is not available yet")
    if pair not in MEASURED:
        raise Rejected("invalid_input", f"the fixture has no measurement for baseline {pair[0]} in round {pair[1]}",
                       [{"path": "baseline", "code": "unexpected_pair",
                         "message": f"expected one of {', '.join(f'({b}, {r})' for b, r in MEASURED)}"}])
    _called(ctx, *pair)
    verified = MEASURED[pair]
    return NativeResult("done", {"verified": verified, "saved": pair[0] - verified},
                        note=f"round {pair[1]}: {pair[0]} → {verified} µs (saved {pair[0] - verified})")


def _finish(ctx: Any, v: dict[str, Any]) -> NativeResult:
    status = STATUS.get(v["reason"])
    if status is None:
        raise Rejected("invalid_input", f"fixture.finish has no status for the exit {v['reason']!r}",
                       [{"path": "reason", "code": "unknown_exit", "message": f"one of {', '.join(STATUS)}"}])
    return NativeResult("end", {"final": v["latency"], "status": status}, status=status,
                        note=f"{status} / {v['reason']} at {v['latency']} µs")


def _measure_handler() -> NativeHandler:
    return NativeHandler(
        "fixture.measure", "task", "Measure",
        "The verified output of one optimization round (a fixture): (100, 1) → 76 and (76, 2) → 69; saved is the "
        "baseline minus the verified latency. Any other pair fails.",
        inputs={"baseline": Port("LatencyUs"), "round": Port("Iteration")},
        outputs={"verified": Port("LatencyUs"), "saved": Port("DeltaUs")}, outcomes={"done": ("verified", "saved")},
        run=_measure)


def _finish_handler() -> NativeHandler:
    return NativeHandler(
        "fixture.finish", "end", "Finish", "Returns the last verified latency: target_met → completed, "
                                           "budget_exhausted → partial. No external side effects.",
        inputs={"latency": Port("LatencyUs"), "reason": Port("ExitReason")},
        outputs={"final": Port("LatencyUs"), "status": Port("RunStatus")}, outcomes={"end": ("final", "status")},
        run=_finish, statuses=("completed", "partial"))


def canvas_release() -> NativeRegistry:
    reg = NativeRegistry(CANVAS, _types(), model={"id": "none", "externalTools": []})
    reg.metadata = {"translatedFrom": "contracts/Native.md part E"}
    reg.add(_measure_handler())
    reg.add(_finish_handler())
    return reg


# --------------------------------------------------------------------------- the probe (a native Agent leaf)
def _agent_check(ctx: Any, values: dict[str, Any], data: Any) -> list[str]:
    if not isinstance(data, dict) or set(data) != {"verified", "saved"}:
        return ["the data is one object {verified, saved}"]
    out = [f"{d['path']}: {d['message']}" for port, t in (("verified", "LatencyUs"), ("saved", "DeltaUs"))
           for d in check(data[port], {"ref": t}, ctx.registry.types, port)]
    if not out and data["saved"] != values["baseline"] - data["verified"]:
        out.append("saved is the baseline minus the verified latency")
    return out


def _agent_run(ctx: Any, values: dict[str, Any], data: dict[str, Any]) -> NativeResult:
    return NativeResult("done", {"verified": data["verified"], "saved": data["saved"]},
                        note=f"round {values['round']}: {values['baseline']} → {data['verified']} µs")


def probe_release() -> NativeRegistry:
    reg = NativeRegistry(PROBE, _types(), model={"id": "scripted@1", "externalTools": []})
    reg.metadata = {"translatedFrom": "modules/03-Skills.md §5.1 (a test-only release)"}
    reg.packages.register("fixture.measure_agent@1", PACKAGES / "fixture-measure-agent")
    reg.add(NativeHandler(
        "fixture.measure_agent", "agent", "Measure (Agent)",
        "The bound Analyst leaf of the Skill editor probe: reports the verified latency and the latency saved of one "
        "round (the reply is checked against the port types).",
        inputs={"baseline": Port("LatencyUs"), "round": Port("Iteration")},
        outputs={"verified": Port("LatencyUs"), "saved": Port("DeltaUs")}, outcomes={"done": ("verified", "saved")},
        run=_agent_run, check=_agent_check,
        role=NativeRole("fixture.analyst", "Fixture analyst", ANALYST_INSTRUCTIONS, "fixture.measure_agent@1", "scripted@1")))
    reg.add(_finish_handler())
    return reg


class ScriptedMeasure:
    """scripted@1 of the probe: only the model reply is scripted, from the data it was actually given."""

    REPLIES = {(100, 1): (76, 24), (76, 2): (69, 7)}

    def __init__(self, world: World):
        self.world = world

    async def invoke(self, request: dict[str, Any], tools: Any) -> dict[str, Any]:
        from ..engine import Fail

        self.world.data["modelCalls"] = self.world.data.get("modelCalls", 0) + 1
        data = request["data"]
        pair = (data.get("baseline"), data.get("round"))
        self.world.data.setdefault("calls", []).append([request["handler"], *pair])
        self.world.changed()
        if pair not in self.REPLIES:
            raise Fail("invalid_input", f"the scripted model has no reply for baseline {pair[0]} in round {pair[1]}")
        verified, saved = self.REPLIES[pair]
        return {"outcome": "done", "data": {"verified": verified, "saved": saved}}


# --------------------------------------------------------------------------- the lab (test-only graph rules)
def _copy(port_in: str, port_out: str, delta: int = 0):
    def run(ctx: Any, v: dict[str, Any]) -> NativeResult:
        if (ctx.adapters.world.data.get("fail") or {}).get(ctx.handler.name):
            raise Rejected("invalid_input", f"{ctx.handler.name} is switched to fail in this fixture",
                           [{"path": port_in, "code": "fixture_failure", "message": "the fixture fails this task"}])
        _called(ctx, v[port_in])
        return NativeResult("done", {port_out: v[port_in] + delta})
    return run


def _verify(ctx: Any, v: dict[str, Any]) -> NativeResult:
    _called(ctx, v["latency"], v["goal"])
    return NativeResult("done", {"approved": v["latency"] <= v["goal"]})


def _promote(ctx: Any, v: dict[str, Any]) -> NativeResult:
    _called(ctx, v["latency"], v["approved"])
    if v["approved"]:
        ctx.adapters.world.data.setdefault("promoted", []).append(v["latency"])
        ctx.adapters.world.changed()
    return NativeResult("done", {"promoted": v["latency"]})


def _done(ctx: Any, v: dict[str, Any]) -> NativeResult:
    return NativeResult("end", {"final": v["result"]}, status="completed", note="completed")


def _field(fid: str, t: dict[str, Any], visibility: str = "public", required: bool = True) -> dict[str, Any]:
    return {"id": fid, "type": t, "required": required, "nullable": False, "visibility": visibility}


def _pick(ctx: Any, v: dict[str, Any]) -> NativeResult:
    """The registered row projection: one row of the public collection, by its stable id (never by position)."""
    cfg = ctx.handler.config["expose"]
    rows = {r["id"]: r for r in v[cfg["source"]][cfg["collection"]]}
    want = v[cfg["selector"]]
    _called(ctx, want)
    if want not in rows:
        raise Rejected("invalid_input", f"the selected id {want!r} is absent from {cfg['collection']}",
                       [{"path": f"{cfg['source']}.{cfg['collection']}[id={want}]", "code": "missing_selected_id",
                         "message": f"{len(rows)} row(s), none with that id"}])
    return NativeResult("done", {"counter": copy.deepcopy(rows[want])}, note=f"projected the row {want}")


def _report(ctx: Any, v: dict[str, Any]) -> NativeResult:
    which = "pinned" if "pinned" in v else "counter"
    return NativeResult("end", {"counter": copy.deepcopy(v[which])}, status="completed", note=f"completed ({which})")


def lab_release() -> NativeRegistry:
    text = {"kind": "scalar", "base": "string"}
    reg = NativeRegistry(LAB, _types(
        LatencyMs={"kind": "scalar", "base": "positiveInteger", "unit": "ms"},
        # a reviewer-only value: structurally a latency, readable only with reviewer visibility
        ReviewerLatency={"kind": "scalar", "base": "positiveInteger", "unit": US, "visibility": "reviewer"},
        CounterId=dict(text),
        Counter={"kind": "record", "fields": [_field("id", dict(text)), _field("value", {"kind": "scalar", "base": "finiteNumber"}),
                                              _field("unit", dict(text))]},
        # one keyed collection of public counters, and a reviewer-only one of the same row type
        CounterSet={"kind": "record", "fields": [
            _field("counters", {"kind": "collection", "item": {"ref": "Counter"}, "key": "id"}),
            _field("audit", {"kind": "collection", "item": {"ref": "Counter"}, "key": "id"}, "reviewer", required=False)]},
    ), model={"id": "none", "externalTools": []})
    reg.metadata = {"translatedFrom": "a test-only release (contracts/Native.md part G)"}
    reg.add(_measure_handler())
    reg.add(_finish_handler())
    lat = {"latency": Port("LatencyUs")}
    for name, title, delta in (("lab.fast", "Fast path", 0), ("lab.slow", "Slow path", 1), ("lab.left", "Left arm", 0),
                               ("lab.right", "Right arm", 2)):
        reg.add(NativeHandler(name, "task", title, f"Copies its latency (+{delta} µs): one arm of a Branch or a Fork.",
                              inputs=dict(lat), outputs={"result": Port("LatencyUs")}, outcomes={"done": ("result",)},
                              run=_copy("latency", "result", delta)))
    reg.add(NativeHandler("lab.review", "task", "Review", "Writes a reviewer-only latency.", inputs=dict(lat),
                          outputs={"note": Port("ReviewerLatency")}, outcomes={"done": ("note",)},
                          run=_copy("latency", "note")))
    reg.add(NativeHandler("lab.write", "task", "Write", "A Writer: its port fits a reviewer latency structurally, but it "
                                                        "is not authorized to read one.",
                          inputs={"note": Port("ReviewerLatency")}, outputs={"result": Port("LatencyUs")},
                          outcomes={"done": ("result",)}, run=_copy("note", "result")))
    reg.add(NativeHandler("lab.notify", "task", "Notify", "Shows a Boolean to an ordinary viewer.",
                          inputs={"flag": Port("Boolean"), **lat}, outputs={"result": Port("LatencyUs")},
                          outcomes={"done": ("result",)}, run=_copy("latency", "result")))
    reg.add(NativeHandler("lab.verify", "task", "Verify", "Approves a latency at or under the goal; its approval "
                                                          "carries the grant `promotion`.",
                          inputs={**lat, "goal": Port("LatencyUs")}, outputs={"approved": Port("Boolean", grant="promotion")},
                          outcomes={"done": ("approved",)}, run=_verify))
    reg.add(NativeHandler("lab.promote", "task", "Promote", "A privileged action (simulated): acts only on an approval "
                                                            "that carries the grant `promotion`.",
                          inputs={"approved": Port("Boolean", grant="promotion"), **lat},
                          outputs={"promoted": Port("LatencyUs")}, outcomes={"done": ("promoted",)}, run=_promote))
    reg.add(NativeHandler(
        "lab.pick_counter", "task", "Pick a counter",
        "The registered row projection of CounterSet.counters: reads the whole set and returns the one row whose id it "
        "is given (a typed Counter). It is what wiring one row of the folded collection to a consumer adds to the graph.",
        inputs={"source": Port("CounterSet"), "id": Port("CounterId")}, outputs={"counter": Port("Counter")},
        outcomes={"done": ("counter",)}, run=_pick, trusted=True,
        config={"expose": {"collection": "counters", "source": "source", "selector": "id"}}))
    reg.add(NativeHandler("lab.report", "end", "Report a counter",
                          "Returns the pinned counter when one is wired to it, else its counter; status completed.",
                          inputs={"counter": Port("Counter"), "pinned": Port("Counter", required=False)},
                          outputs={"counter": Port("Counter")},
                          outcomes={"end": ("counter",)}, run=_report, statuses=("completed",)))
    reg.add(NativeHandler("lab.done", "end", "Done", "Returns its result with status completed.",
                          inputs={"result": Port("LatencyUs")}, outputs={"final": Port("LatencyUs")},
                          outcomes={"end": ("final",)}, run=_done, statuses=("completed",)))
    return reg


def releases() -> dict[str, NativeRegistry]:
    return {CANVAS: canvas_release(), PROBE: probe_release(), LAB: lab_release()}


# --------------------------------------------------------------------------- the fixture catalogue
RELEASES = (CANVAS, PROBE, LAB)
FILES = {"latency-canvas": "latency-canvas.json", "skill-editor-probe": "skill-editor-probe.json",
         "counter-fold": "counter-fold.json"}
TEMPLATES = {"latency-canvas": ("Latency canvas (native, schema 3)", CANVAS),
             "skill-editor-probe": ("Skill editor probe (native Agent leaf, schema 3)", PROBE),
             "counter-fold": ("Counter fold (lab: one collection of 100 rows, schema 4)", LAB)}
DEFAULT_INPUT = {"startUs": 100, "goalUs": 70}
# 100 public counters and two reviewer-only audit rows (synthetic)
COUNTERS = {"counters": {"counters": [{"id": f"c{i:03}", "value": i, "unit": "GB/s"} for i in range(100)],
                         "audit": [{"id": "a1", "value": 7, "unit": "%"}, {"id": "a2", "value": 9, "unit": "%"}]}}
FIXTURES: dict[str, dict[str, Any]] = {
    "latency-default": {"workflow": "latency-canvas", "title": "Latency · start 100 µs, goal 70 µs", "inputs": DEFAULT_INPUT,
                        "expected": {"status": "completed", "exitReason": "target_met", "final": 69, "iterations": 2}},
    "latency-goal-76": {"workflow": "latency-canvas", "title": "Latency · goal 76 µs (met in round 1)",
                        "inputs": {"startUs": 100, "goalUs": 76},
                        "expected": {"status": "completed", "exitReason": "target_met", "final": 76, "iterations": 1}},
    "latency-goal-68": {"workflow": "latency-canvas", "title": "Latency · goal 68 µs (budget exhausted)",
                        "inputs": {"startUs": 100, "goalUs": 68},
                        "expected": {"status": "partial", "exitReason": "budget_exhausted", "final": 69, "iterations": 2}},
    "counters-100": {"workflow": "counter-fold", "title": "Counters · 100 rows", "inputs": COUNTERS,
                     "expected": {"status": "completed", "exitReason": None, "final": {"id": "c000", "value": 0, "unit": "GB/s"},
                                  "iterations": 0}},
    "probe-default": {"workflow": "skill-editor-probe", "title": "Probe · start 100 µs, goal 70 µs", "inputs": DEFAULT_INPUT,
                      "expected": {"status": "completed", "exitReason": "target_met", "final": 69, "iterations": 2}},
}


def definition_for(name: str) -> dict[str, Any]:
    wf = FIXTURES[name]["workflow"] if name in FIXTURES else name
    return json.loads((DIR / FILES[wf]).read_text("utf-8"))


def inputs_for(name: str) -> dict[str, Any]:
    return copy.deepcopy(FIXTURES[name]["inputs"]) if name in FIXTURES else {}


def make_world(name: str, world_json: dict[str, Any] | None = None) -> World:
    return World(world_json if world_json is not None else {"kind": "canvas", "variant": name, "clock": T0, "modelCalls": 0,
                                                            "calls": []})


def adapters_for(name: str, world: World) -> Adapters:
    return Adapters(mode="fixture", model=ScriptedMeasure(world), clock=world.clock, label=f"fixture: {name}", world=world)


def actions(name: str) -> list[str]:
    return []
