"""Glue between the intake pack and the perf pack (`catalog/perftask.json`): the key projection of the bound
authorized profiles for the intake validator, the trusted adapter from a sealed TaskSpec to the optimizer's initial
`PerfState`, a status-projecting Finish for a compatible optimizer revision, and the response formatter.

The environment (repository, device, configuration, baseline commit, workloads, thresholds) comes only from the one
bound profile the validator selected; the goal only from the validated TaskSpec. Nothing here knows a sentence, a
device or an answer, and no profile is ever substituted for another."""

from __future__ import annotations

from typing import Any

from ...workflows.adapters import InvalidOutput
from ...workflows.native.registry import NativeResult, Rejected
from . import IMPLS, impl
from .intake import _spec


@impl("perftask.profiles")
def profiles(desc: dict[str, Any]):
    def run(ctx, values):
        bound, pin = values["profiles"], values.get("pin")
        if pin is not None:
            bound = [p for p in bound if p["id"] == pin]
            if not bound:
                raise Rejected("access_denied", f"{pin!r} is not an authorized profile of this release",
                               [{"path": "pin", "code": "access_denied", "message": "the pinned profile is not granted"}])
        return NativeResult("done", {"keys": [{"id": p["id"], "fields": dict(p["fields"])} for p in bound]},
                            note=f"pinned {pin}" if pin is not None else f"{len(bound)} authorized profiles")
    return run


def _refuse(path: str, message: str) -> Rejected:
    return Rejected("invalid_goal", message, [{"path": path, "code": "invalid_goal", "message": message}])


@impl("perftask.state")
def state(desc: dict[str, Any]):
    def run(ctx, values):
        spec = _spec(ctx, values["result"])
        chosen = [p for p in values["profiles"] if p["id"] == spec.get("profile")]
        if spec.get("profile") is None or len(chosen) != 1:
            raise Rejected("profile_unavailable", "the task selected no bound profile",
                           [{"path": "profile", "code": "profile_unavailable", "message": str(spec.get("profile"))}])
        prof = chosen[0]
        if spec["taskType"] != prof["taskType"]:
            raise InvalidOutput(f"a {spec['taskType']} task is not a {prof['taskType']} task")
        env, params = prof["environment"], spec["parameters"]
        w = next((w for w in env["workloads"] if w["id"] == env["target"]), None)
        if w is None:
            raise InvalidOutput(f"the profile {prof['id']} names no target workload {env['target']}")
        metric, bound = params.get(prof["metricField"]), params.get(prof["boundField"])
        if metric != f"{w['aggregation']}-{w['metric']}":
            raise _refuse(prof["metricField"], f"{metric} is not the target's {w['aggregation']} {w['metric']}")
        if bound != ("at-most" if w["direction"] == "lower" else "at-least"):
            raise _refuse(prof["boundField"], f"{bound} is not an inclusive bound of a {w['direction']}-is-better target")
        goal = params.get(prof["goalField"])
        if not isinstance(goal, dict) or goal.get("unit") != w["unit"]:
            raise _refuse(prof["goalField"], f"the goal is not a validated quantity in {w['unit']}")
        if float(goal["value"]) != int(goal["value"]):
            raise _refuse(prof["goalField"], f"the goal {goal['value']} {w['unit']} is not a whole number")
        setup = {**env, "goal": int(goal["value"])}
        return NativeResult("done", {"state": {"setup": setup, "ref": None}},
                            note=f"profile {prof['id']}, goal {setup['goal']} {w['unit']}")
    return run


@impl("perftask.finish")
def finish(desc: dict[str, Any]):
    inner = IMPLS["perf.finish"](desc)

    def run(ctx, values):
        res = inner(ctx, values)
        return NativeResult("end", dict(res.outputs, status=res.status, reason=values["reason"]), status=res.status,
                            note=res.note)
    return run


@impl("perftask.respond")
def respond(desc: dict[str, Any]):
    def run(ctx, values):
        if values["status"] not in ("completed", "partial"):
            raise InvalidOutput(f"an optimizer return is completed or partial, not {values['status']}")
        rep = values["report"]
        steps = " → ".join([f"{rep['original']} {rep['originalUs']} us"] +
                           [f"{p['to']} {p['us']} us ({p['pr']})" for p in rep["promotions"]])
        text = (f"{'Synthetic' if rep['synthetic'] else 'Measured'} result, {rep['reason']}: {steps}; verified "
                f"{rep['verified']} at {rep['verifiedUs']} us ({rep['reductionPercent']} % lower).")
        return NativeResult("done", {"response": {
            "text": text, "citations": [f"{p['pr']}: {p['from']} → {p['to']} at {p['us']} us" for p in rep["promotions"]],
            "unresolved": [], "outcome": values["status"], "reason": values["reason"],
            "sources": [m["id"] for m in rep["measurements"]]}})
    return run
