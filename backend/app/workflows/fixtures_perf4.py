"""The kernel performance optimization fixtures of reference@4 (Agent_Workflow_Implementation_Requirements_v4.md §8.2,
§§8.4-8.7): a synthetic device, a fake benchmark / profiling job runner, a fake GitHub with an ordered provider
sequence, scripted analyst and implementation models, and a controllable clock.

Everything here is SYNTHETIC DATA. A world is plain JSON (saved with its run), so a fixture run survives an executor
restart. The scripted models act only through the tool gateway they are given; the world scripts only external
observations (job records, provider PR state, merges, pushes, notifications) and model replies. Every route is
taken by the real executor from the shipped graph (or the documented edit `definition_for` returns).

    python -m backend.app.workflows run-fixtures      # every fixture through the executor, with a summary
"""

from __future__ import annotations

import copy
import re
from typing import Any

from .adapters import Adapters, AmbiguousEffect, MeasurementError, TransientError
from .fixtures import T0, SimulatedCrash, World, template

WORKFLOW = "kernel-performance-optimization"
EVENT = "pull_request.state_changed"
ACCT, REPO_ID, REPO_NAME, BRANCH = "fake-acct", "repo-1", "fixture/kernel", "main"
DEVICE, CONFIG = "fake-gpu-0", "cfg-1"
GUARD_DEFAULT = [200, 200, 200]

LATENCY_T = {"id": "T", "class": "target", "metric": "median_latency", "unit": "us", "direction": "lower",
             "aggregation": "median", "threshold": 3, "goal": 70, "params": {"m": 4096, "n": 4096, "k": 4096}}
LATENCY_G = {"id": "G", "class": "guard", "metric": "median_latency", "unit": "us", "direction": "lower",
             "aggregation": "median", "threshold": 2, "params": {"m": 256, "n": 256, "k": 256}}
INPUTS: dict[str, Any] = {
    "repository": {"providerAccount": ACCT, "repositoryId": REPO_ID, "name": REPO_NAME, "branch": BRANCH},
    "workloads": [LATENCY_T, LATENCY_G],
    "measurementConfig": {"configId": CONFIG, "device": DEVICE, "samples": 3,
                          "settings": {"driver": "fixture-driver 1.0", "runtime": "fixture-runtime 1.0",
                                       "build": "-O3 -arch=synthetic"}},
    "baselineCommit": "b0",
    "experimentSlots": 4,
}

# the profiler signals of each baseline (synthetic): register spill and synchronization wait (§8.2)
HOTSPOTS: dict[str, list[dict[str, Any]]] = {
    "b0": [{"id": "spill", "kind": "register_spill", "timeUs": 24, "sharePct": 24, "location": "kernels/k.cu:118"},
           {"id": "sync", "kind": "synchronization_wait", "timeUs": 5, "sharePct": 5, "location": "kernels/k.cu:201"}],
    "m1": [{"id": "sync", "kind": "synchronization_wait", "timeUs": 7, "sharePct": 9.2, "location": "kernels/k.cu:201"}],
}
SPILL = {"id": "spill", "hotspot": "spill", "title": "Reduce register spills in the main GEMM loop",
         "feasibility": "feasible", "predicted": {"T": 24}, "recoverableUs": 24,
         "rationale": "spill loads and stores sit on the critical path of the main loop (synthetic counters)",
         "transformation": "reduce_live_registers", "locations": ["kernels/k.cu:118-164"],
         "parameters": {"accumulatorTile": 32}}
SYNC = {"id": "sync", "hotspot": "sync", "title": "Replace the block barrier with a warp-synchronous tile",
        "feasibility": "feasible", "predicted": {"T": 5}, "recoverableUs": 5,
        "rationale": "barrier stalls between the load and compute phases (synthetic counters)",
        "transformation": "warp_synchronous_tile", "locations": ["kernels/k.cu:201"], "parameters": {"barrier": "warp"}}
PLANS: dict[str, dict[str, Any]] = {
    "spill": SPILL,
    "sync": SYNC,
    "sync@m1": dict(SYNC, predicted={"T": 9}, recoverableUs=7,
                    rationale="after m1 the barrier wait is the largest remaining stall (synthetic counters)"),
    # the same transformation, locations and parameters under another label (PERF-10)
    "spill-v2": dict(SPILL, id="spill-v2", title="Cut register spill traffic (renamed)"),
}


# --------------------------------------------------------------------------- the catalogue
def _fx(variant: str, title: str, expected: list[str]) -> dict[str, Any]:
    return {"workflow": WORKFLOW, "variant": variant, "title": title, "expected": expected}


FIXTURES: dict[str, dict[str, Any]] = {
    "perf4": _fx("main", "Performance: two measured rounds b0 → m1 → m2, two linked PR pairs, target met (§8.2)",
                 ["completed", "target_met"]),
    "perf4-rejected": _fx("rejected", "Performance: the first candidate (99 µs) is rejected; the selector picks the "
                          "retained sync plan on b0 (§8.2, PERF-09)", ["completed", "target_met"]),
    "perf4-goal76-limit1": _fx("goal76-limit1", "Performance: goal 76 µs and a loop limit of 1: the first promotion "
                               "completes (§8.5)", ["completed", "target_met"]),
    "perf4-limit1": _fx("limit1", "Performance: goal 70 µs and a loop limit of 1: partial at m1 (§8.5)",
                        ["partial", "budget_exhausted"]),
    "perf4-head-revalidated": _fx("head-revalidated", "Performance: h1 replaced by h1b, revalidated on the same pair "
                                  "and merged (PERF-01)", ["completed", "target_met"]),
    "perf4-boundary": _fx("boundary", "Performance: 100 → 97 µs with guard 200 → 204 passes exactly at both limits "
                          "(PERF-02)", ["completed", "target_met"]),
    "perf4-guard-205": _fx("guard-205", "Performance: guard 200 → 205 rejects the candidate (PERF-02)",
                           ["partial", "experiment_budget_exhausted"]),
    "perf4-merge-guard-205": _fx("merge-guard-205", "Performance: only the merged guard is 205: promotion blocked "
                                 "(PERF-02)", ["blocked", "post_merge_verification_failed"]),
    "perf4-met": _fx("met", "Performance: the baseline already meets 70 µs: no experiment starts (PERF-03)",
                     ["completed", "target_met"]),
    "perf4-one-slot": _fx("one-slot", "Performance: one experiment slot and a rejected candidate: partial on budget "
                          "(PERF-03)", ["partial", "experiment_budget_exhausted"]),
    "perf4-71-70": _fx("71-70", "Performance: 71 → 70 µs improves 1.41% and fails the 3% rule (PERF-04)",
                       ["partial", "experiment_budget_exhausted"]),
    "perf4-merge-during-revalidation": _fx("merge-during-revalidation", "Performance: h1b merged at sequence 12 "
                                           "while it is revalidated, check at 13 → unvalidated_merge (PERF-05)",
                                           ["blocked", "unvalidated_merge"]),
    "perf4-head-changed-again": _fx("head-changed-again", "Performance: the head changes again (h1c) while h1b is "
                                    "validated: reconcile, then head_changed (PERF-06)", ["completed", "target_met"]),
    "perf4-throughput": _fx("throughput", "Performance: higher-is-better throughput 100 → 103 and guard 200 → 196 "
                            "pass exactly (PERF-07)", ["completed", "target_met"]),
    "perf4-rejected-then-drift": _fx("rejected-then-drift", "Performance: the replacement head is rejected, then the "
                                     "branch drifts before profiling → base_changed (PERF-08)",
                                     ["blocked", "base_changed"]),
    "perf4-alias": _fx("alias", "Performance: spill and sync rejected; a renamed copy of spill is skipped twice → "
                       "no_candidate (PERF-10)", ["partial", "no_candidate"]),
    "perf4-retargeted": _fx("retargeted", "Performance: the open opt-1 is retargeted to release → base_changed "
                            "(PERF-11)", ["blocked", "base_changed"]),
    "perf4-retargeted-merged": _fx("retargeted-merged", "Performance: opt-1 merged into release → unvalidated_merge "
                                   "(PERF-11)", ["blocked", "unvalidated_merge"]),
    "perf4-throughput-guard": _fx("throughput-guard", "Performance: throughput +5% but the latency guard regresses "
                                  "3% → rejected (PERF-12)", ["partial", "experiment_budget_exhausted"]),
    "perf4-throughput-merge-guard": _fx("throughput-merge-guard", "Performance: only the actual merge regresses the "
                                        "latency guard 3% → promotion blocked (PERF-12)",
                                        ["blocked", "post_merge_verification_failed"]),
    "perf4-replayed-measurement": _fx("replayed-measurement", "Performance: the merge job replays the candidate's "
                                      "measurement id → promotion blocked (PERF-13)",
                                      ["blocked", "post_merge_verification_failed"]),
    "perf4-post-merge-fail": _fx("post-merge-fail", "Performance: the post-merge measurement keeps failing → blocked "
                                 "after the retries (ENG-06)", ["blocked", "post_merge_verification_failed"]),
    "perf4-timeout": _fx("timeout", "Performance: no merge by the deadline → merge_timeout (ENG-06)",
                         ["blocked", "merge_timeout"]),
    "perf4-unvalidated-head": _fx("unvalidated-head", "Performance: a changed head is merged without a gate → "
                                  "unvalidated_merge (ENG-07)", ["blocked", "unvalidated_merge"]),
    "perf4-closed": _fx("closed", "Performance: the Optimization PR is closed unmerged → pr_closed",
                        ["blocked", "pr_closed"]),
    "perf4-lost-response": _fx("lost-response", "Performance: the Root Cause PR response is lost; the retry "
                               "reconciles it by intent key (REC-01)", ["completed", "target_met"]),
    "perf4-ambiguous": _fx("ambiguous", "Performance: the provider cannot say whether the Root Cause PR exists → "
                           "effect_unknown (REC-01)", ["blocked", "effect_unknown"]),
}


def _same(*commits: str, as_: str) -> dict[str, str]:
    return {c: as_ for c in commits}


def _throughput(guard_direction: str) -> list[dict[str, Any]]:
    t = dict(LATENCY_T, metric="throughput", unit="GFLOP/s", direction="higher", goal=110)
    g = (dict(LATENCY_G, metric="throughput", unit="GFLOP/s", direction="higher") if guard_direction == "higher"
         else dict(LATENCY_G))
    return [t, g]


# variant → (world data overrides, run input overrides, loop limit)
VARIANTS: dict[str, dict[str, Any]] = {
    "main": {},
    "rejected": {"samples": {"h1": {"T": 99}, "h2": {"T": [94, 95, 96]}, "h3": {"T": [68, 69, 70]}},
                 "heads": {"sync@b0": "h2", "sync@m1": "h3"}, "proposals": {"b0": [["spill", "sync"], []]}},
    "goal76-limit1": {"inputs": {"goal": 76}, "limit": 1},
    "limit1": {"limit": 1},
    "head-revalidated": {"inputs": {"goal": 76}, "script": ["push:h1b", "merge"], "sameAs": _same("h1b", as_="h1")},
    "boundary": {"samples": {"b0": {"T": 100}, "h1": {"T": 97, "G": 204}}, "inputs": {"goal": 97}},
    "guard-205": {"samples": {"b0": {"T": 100}, "h1": {"T": 97, "G": 205}}, "inputs": {"goal": 97, "slots": 1}},
    "merge-guard-205": {"samples": {"b0": {"T": 100}, "h1": {"T": 97, "G": 204}, "m1": {"T": 97, "G": 205}},
                        "inputs": {"goal": 97}},
    "met": {"samples": {"b0": {"T": [69, 70, 71]}}},
    "one-slot": {"samples": {"h1": {"T": 99}}, "inputs": {"slots": 1}},
    "71-70": {"samples": {"b0": {"T": [70, 71, 72]}, "h1": {"T": [69, 70, 71]}}, "inputs": {"slots": 1}},
    "merge-during-revalidation": {"script": ["push:h1b"], "sameAs": _same("h1b", as_="h1"),
                                  "onJob": {"candidate:h1b": ["merge", "late_check"]}},
    "head-changed-again": {"inputs": {"goal": 76}, "script": ["push:h1b", "merge"],
                           "sameAs": _same("h1b", "h1c", as_="h1"), "onJob": {"candidate:h1b": ["push:h1c"]}},
    "throughput": {"inputs": {"workloads": _throughput("higher")},
                   "samples": {"b0": {"T": 100, "G": 200}, "h1": {"T": 103, "G": 196}, "h2": {"T": 110, "G": 200}}},
    "rejected-then-drift": {"script": ["push:h1b"], "samples": {"h1b": {"T": 99}},
                            "onBranchRead": {"2": ["advance_branch:b1"]}},
    "alias": {"samples": {"h1": {"T": 99}, "h2": {"T": 99}}, "heads": {"sync@b0": "h2"},
              "proposals": {"b0": [["spill", "sync"], ["spill-v2"], ["spill-v2"]]}},
    "retargeted": {"script": ["retarget:release"]},
    "retargeted-merged": {"script": ["retarget:release+merge"]},
    "throughput-guard": {"inputs": {"workloads": _throughput("lower"), "slots": 1},
                         "samples": {"b0": {"T": 100, "G": 200}, "h1": {"T": 105, "G": 206}}},
    "throughput-merge-guard": {"inputs": {"workloads": _throughput("lower")},
                               "samples": {"b0": {"T": 100, "G": 200}, "h1": {"T": 105, "G": 200},
                                           "m1": {"T": 105, "G": 206}}},
    "replayed-measurement": {"replayMeasurement": {"merge:m1": "candidate:h1"}},
    "post-merge-fail": {"failJobs": {"merge:m1": 3}},
    "timeout": {"script": ["timeout"]},
    "unvalidated-head": {"script": ["push:h1b+merge"], "sameAs": _same("h1b", as_="h1")},
    "closed": {"script": ["close"]},
    "lost-response": {"flags": {"lose_response": "root_cause"}},
    "ambiguous": {"flags": {"lose_response": "root_cause", "ambiguous": True}},
}


def _variant(name: str) -> dict[str, Any]:
    return VARIANTS[FIXTURES[name]["variant"]]


# --------------------------------------------------------------------------- the world
def world_data(variant: str) -> dict[str, Any]:
    v = VARIANTS[variant]
    data: dict[str, Any] = {
        "kind": "perf", "variant": variant, "clock": T0, "flags": dict(v.get("flags") or {}), "counters": {},
        "synthetic": True,
        "repository": {"providerAccount": ACCT, "repositoryId": REPO_ID, "name": REPO_NAME},
        "branches": {BRANCH: "b0", "release": "r0"},
        "seq": 0,  # the provider's event sequence (checks, pushes, retargets, merges)
        "prs": {}, "links": {}, "checks": {},
        "samples": {"b0": {"T": [99, 100, 101]}, "h1": {"T": [75, 76, 77]}, "h2": {"T": [68, 69, 70]}},
        "sameAs": {},  # a commit measured like another one (a merge commit like its head, a pushed head)
        "hotspots": copy.deepcopy(HOTSPOTS),
        "proposals": {"b0": [["spill", "sync"]], "m1": [["sync@m1"]]},  # per baseline: the analyst's passes
        "heads": {"spill@b0": "h1", "sync@m1": "h2"},  # the candidate head a plan's patch builds to
        "script": [],  # what the world does at each merge wait (default: an authorized merge)
        "onJob": {},  # "<phase>:<commit>" → world actions that happen while that job runs
        "onBranchRead": {},  # "<n>" → world actions just before the n-th read of the target branch
        "failJobs": {},  # "<phase>:<commit>" → transient job failures left
        "replayMeasurement": {},  # "<phase>:<commit>" → the job whose measurement id it returns
        "failCorrectness": [],
        "jobs": [], "profiles": {}, "patches": {}, "builds": {}, "artifacts": {}, "deliveries": [], "log": [],
        "published": [],
    }
    for k in ("script", "onJob", "onBranchRead", "failJobs", "replayMeasurement", "heads", "sameAs", "proposals"):
        if k in v:
            data[k] = {**data[k], **copy.deepcopy(v[k])} if isinstance(data[k], dict) else copy.deepcopy(v[k])
    for commit, per in (v.get("samples") or {}).items():
        data["samples"][commit] = {**data["samples"].get(commit, {}), **copy.deepcopy(per)}
    return data


def _pr_view(pr: dict[str, Any]) -> dict[str, Any]:
    return {k: copy.deepcopy(pr.get(k)) for k in ("id", "repositoryId", "repository", "state", "base", "baseCommit",
                                                  "head", "mergedHead", "mergedCommit", "mergeSeq", "mergeAuthorized",
                                                  "checks", "url", "title", "kind")}


class PerfWorld4(World):
    """The synthetic repository, provider and job runner state; `act`/`autopilot` are the outside world."""

    @property
    def d(self) -> dict[str, Any]:
        return self.data

    def note(self, what: str) -> None:
        self.data["log"].append({"at": self.data["clock"], "what": what})

    def next_seq(self) -> int:
        self.data["seq"] += 1
        return self.data["seq"]

    def samples(self, commit: str, wid: str, n: int) -> list[float]:
        seen: set[str] = set()
        c: str | None = commit
        while c is not None and c not in seen:
            seen.add(c)
            v = (self.data["samples"].get(c) or {}).get(wid)
            if v is not None:
                s = v if isinstance(v, list) else [v] * n  # a single value v means [v, v, v] (§8.2)
                return list(s[:n])
            c = self.data["sameAs"].get(c)
        if wid == "G":
            return GUARD_DEFAULT[:n]
        raise MeasurementError(f"the synthetic runner has no samples for {commit}/{wid}")

    def opt_pr(self, head: str | None = None) -> dict[str, Any] | None:
        opts = [p for p in self.data["prs"].values() if p["kind"] == "optimization"]
        if head is not None:
            opts = [p for p in opts if p["head"] == head] or opts
        return opts[-1] if opts else None

    # ------------------------------------------------------------------ the outside world's actions
    def do(self, action: str, prid: str | None) -> None:
        """One provider-side action on PR `prid`: merge | merge_unauthorized | push:<sha> | retarget:<branch> | close
        | late_check | advance_branch:<sha> (several joined by '+')."""
        for a in action.split("+"):
            verb, _, arg = a.partition(":")
            if verb == "advance_branch":
                self.data["branches"][BRANCH] = arg
                self.note(f"{BRANCH} advanced to {arg}")
                continue
            pr = self.data["prs"][prid] if prid else None
            if pr is None:
                raise ValueError(f"no PR for {a!r}")
            if verb in ("merge", "merge_unauthorized"):
                if pr["state"] != "open":
                    continue
                n = self.counter("merge")
                mc = f"m{n}"
                pr.update(state="merged", mergedHead=pr["head"], mergedCommit=mc, mergeSeq=self.next_seq(),
                          mergeAuthorized=verb == "merge")
                if mc not in self.data["samples"]:
                    self.data["sameAs"][mc] = pr["head"]
                self.data["branches"][pr["base"]] = mc
                self.note(f"{pr['id']} merged as {mc} at seq {pr['mergeSeq']}")
            elif verb == "push":
                sha = arg or _next_head(pr["head"])
                if sha not in self.data["samples"] and sha not in self.data["sameAs"]:
                    self.data["sameAs"][sha] = pr["head"]
                pr["head"] = sha
                self.next_seq()
                self.note(f"{pr['id']} head → {sha}")
            elif verb == "retarget":
                pr.update(base=arg, baseCommit=self.data["branches"].get(arg, f"{arg}-0"))
                self.next_seq()
                self.note(f"{pr['id']} retargeted to {arg}")
            elif verb == "close":
                pr["state"] = "closed"
                self.next_seq()
                self.note(f"{pr['id']} closed")
            elif verb == "late_check":
                n = self.counter("check")
                pr["checks"].append({"checkId": f"chk-{n}", "seq": self.next_seq(), "head": pr["head"], "base": pr["base"],
                                     "baseCommit": pr["baseCommit"], "validationId": arg or "val-2",
                                     "conclusion": "success", "key": f"world#{n}"})
                self.note(f"a passing check on {pr['head']} at seq {pr['checks'][-1]['seq']}")
            else:
                raise KeyError(f"unknown world action {a!r}")
        self.changed()

    async def notify(self, engine, run_id: str, prid: str, delivery_id: str | None = None) -> dict[str, Any]:
        """The provider's notification of the PR's state change (authenticated by the adapter: account + delivery)."""
        pr = self.data["prs"][prid]
        did = delivery_id or f"dlv-{self.counter('delivery')}"
        payload = {"repositoryId": pr["repositoryId"], "optimizationPrId": prid, "deliveryId": did,
                   "state": pr["state"], "head": pr["head"], "base": pr["base"]}
        self.data["deliveries"].append({"deliveryId": did, "pr": prid, "state": pr["state"], "at": self.data["clock"]})
        self.changed()
        return await engine.deliver_event(EVENT, payload, channel=f"fixture:{run_id}", account=ACCT, delivery_id=did,
                                          at=self.data["clock"])

    @staticmethod
    def waiting_pr(engine, run_id: str) -> str | None:
        run = engine.load(run_id)
        pair = run.state.get("activePr") or {}
        return (pair.get("optimizationPr") or {}).get("id")

    async def timeout(self, engine, run_id: str) -> bool:
        run = engine.load(run_id)
        dl = max((run.ledger.get("deadlines") or {}).values(), default=None)
        if dl is None:
            return False
        self.clock.advance(max(0.0, dl - self.data["clock"]) + 1)
        return bool(await engine.tick())

    async def autopilot(self, engine, run_id: str) -> bool:
        """What the synthetic world does while the run waits for a merge: the next scripted action (by default an
        authorized merge of the Optimization PR), then the provider's notification."""
        run = engine.load(run_id)
        if run.status != "waiting":
            return False
        prid = self.waiting_pr(engine, run_id)
        if prid is None:
            return False
        action = self.data["script"].pop(0) if self.data["script"] else "merge"
        self.changed()
        if action == "timeout":
            return await self.timeout(engine, run_id)
        self.clock.advance(3600)
        self.do(action, prid)
        res = await self.notify(engine, run_id, prid)
        return bool(res["resumed"]) or engine.load(run_id).status != "waiting"


def _next_head(h: str) -> str:
    m = re.match(r"^(.*\d)([a-y]?)$", h)
    if not m:
        return h + "b"
    return m.group(1) + (chr(ord(m.group(2)) + 1) if m.group(2) else "b")


# --------------------------------------------------------------------------- the fake job runner
class FakeBench4:
    """Trusted profiling / benchmark jobs on the synthetic device (no PR credentials)."""

    def __init__(self, world: PerfWorld4):
        self.world = world

    async def device(self) -> dict[str, Any]:
        return {"id": DEVICE, "name": "Synthetic GPU (fixture data)"}

    async def run_job(self, req: dict[str, Any]) -> dict[str, Any]:
        w, d = self.world, self.world.data
        key = f"{req['phase']}:{req['commit']}"
        left = d["failJobs"].get(key, 0)
        if left:
            d["failJobs"][key] = left - 1
            w.note(f"the {key} job failed (transient)")
            w.changed()
            raise MeasurementError(f"the synthetic runner lost the {key} job")
        for a in d["onJob"].pop(key, []):
            pr = w.opt_pr(req["commit"])
            w.do(a, pr["id"] if pr else None)
        mid = f"meas-{w.counter('job')}"
        replay = d["replayMeasurement"].get(key)
        if replay:
            mid = next(j["measurementId"] for j in d["jobs"] if f"{j['phase']}:{j['commit']}" == replay)
        n = int(req["samples"])
        wl = {x["id"]: {"samples": w.samples(req["commit"], x["id"], n)} for x in req["workloads"]}
        corr = ({"passed": req["commit"] not in d["failCorrectness"], "suites": ["kernel-k-correctness (synthetic)"]}
                if req.get("correctness") else None)
        art = f"measurement:{mid}:{req['phase']}:{req['commit']}"
        d["artifacts"][art] = {"measurementId": mid, "phase": req["phase"], "commit": req["commit"], "workloads": wl,
                               "device": req["device"], "configId": req["configId"], "synthetic": True}
        d["jobs"].append({"measurementId": mid, "phase": req["phase"], "commit": req["commit"], "key": req["key"]})
        w.changed()
        return {"measurementId": mid, "phase": req["phase"], "commit": req["commit"], "configId": req["configId"],
                "device": req["device"], "settings": dict(req["settings"]), "workloads": wl, "correctness": corr,
                "artifact": art}

    async def profile_job(self, req: dict[str, Any]) -> dict[str, Any]:
        w, d = self.world, self.world.data
        if req["key"] in d["profiles"]:
            return copy.deepcopy(d["profiles"][req["key"]])
        c = req["commit"]
        pid = f"prof-{c}-{w.counter('profile:' + c)}"
        hs = copy.deepcopy(d["hotspots"].get(c, d["hotspots"]["b0"]))
        art, src = f"profile:{pid}", f"source:{c}"
        d["artifacts"][art] = {"profileId": pid, "commit": c, "hotspots": hs, "synthetic": True}
        d["artifacts"][src] = {"commit": c, "synthetic": True, "files": {
            "kernels/k.cu": f"// synthetic kernel K at {c}\n__global__ void k(...) {{ /* main loop, barrier */ }}\n"}}
        out = {"profileId": pid, "commit": c, "artifact": art, "source": src, "hotspots": hs}
        d["profiles"][req["key"]] = out
        w.changed()
        return copy.deepcopy(out)

    async def read_artifact(self, artifact: str) -> dict[str, Any]:
        return copy.deepcopy(self.world.data["artifacts"][artifact])

    async def submit_patch(self, req: dict[str, Any]) -> dict[str, Any]:
        w = self.world
        for ref, p in w.data["patches"].items():  # the same submission again is the same patch (as on the live sink)
            if {k: v for k, v in p.items() if k != "patchRef"} == req:
                return {"patchRef": ref, "base": req["base"]}
        ref = f"patch-{w.counter('patch')}"
        w.data["patches"][ref] = {**req, "patchRef": ref}
        w.changed()
        return {"patchRef": ref, "base": req["base"]}

    async def patch_info(self, ref: str) -> dict[str, Any] | None:
        p = self.world.data["patches"].get(ref)
        return copy.deepcopy(p) if p else None

    async def build_candidate(self, req: dict[str, Any]) -> dict[str, Any]:
        w, d = self.world, self.world.data
        if req["key"] in d["builds"]:
            return dict(d["builds"][req["key"]])
        p = d["patches"].get(req["patch"])
        if p is None or p["base"] != req["base"]:
            raise MeasurementError(f"the patch {req['patch']} does not apply to {req['base']}")
        head = d["heads"].get(f"{p['planId']}@{req['base']}") or f"c-{p['planId']}-{req['base']}"
        out = {"head": head, "branch": f"perf/{p['planId']}-{req['base']}"}
        d["builds"][req["key"]] = out
        w.changed()
        return dict(out)


# --------------------------------------------------------------------------- the fake GitHub
class FakeGitHub4:
    """The PR adapter: the only holder of publication rights for the pair. Every write carries its intent key."""

    def __init__(self, world: PerfWorld4):
        self.world = world

    def _repo(self, account: str, repository_id: str) -> None:
        if account != ACCT or repository_id != REPO_ID:
            raise KeyError(f"{account}/{repository_id}")

    def _fault(self, point: str) -> None:
        f = self.world.flags
        if f.get("crash_after") == point:
            f["crash_after"] = None
            self.world.changed()
            raise SimulatedCrash(f"crash after the {point} write")
        if f.get("lose_response") == point:
            f["lose_response"] = None
            self.world.changed()
            raise TransientError(f"the provider's response to the {point} write was lost")

    async def branch_head(self, account: str, repository_id: str, branch: str) -> str:
        self._repo(account, repository_id)
        w = self.world
        for a in w.data["onBranchRead"].pop(str(w.counter("branch_read")), []):
            pr = w.opt_pr()
            w.do(a, pr["id"] if pr else None)
        return self.world.data["branches"][branch]

    async def open_pr(self, req: dict[str, Any]) -> dict[str, Any]:
        w, d = self.world, self.world.data
        self._repo(req["providerAccount"], req["repositoryId"])
        kind = req["kind"]
        n = w.counter(f"pr:{kind}")
        prid = f"rc-{n}" if kind == "root_cause" else f"opt-{n}"
        pr = {"id": prid, "kind": kind, "repositoryId": REPO_ID, "repository": REPO_NAME, "title": req["title"],
              "body": req["body"], "base": req["base"], "baseCommit": req["baseCommit"], "head": req["head"],
              "state": "open", "key": req["key"], "url": f"https://github.invalid/{REPO_NAME}/pull/{prid}",
              "mergedHead": None, "mergedCommit": None, "mergeSeq": None, "mergeAuthorized": None, "checks": [],
              "links": []}
        if kind == "optimization":
            d["seq"] = 10 * n - 1  # provider sequence pairs (10, 11), (20, 21) for the check and the merge (§8.2)
        d["prs"][prid] = pr
        w.note(f"opened {prid} ({kind}) for {req['head']}")
        w.changed()
        self._fault(kind)
        return {"id": prid, "url": pr["url"]}

    async def find_pr_by_key(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None:
        self._repo(account, repository_id)
        if self.world.flags.get("ambiguous"):
            raise AmbiguousEffect("the provider cannot say whether the earlier write created a PR")
        pr = next((p for p in self.world.data["prs"].values() if p["key"] == key), None)
        return {"id": pr["id"], "url": pr["url"]} if pr else None

    async def link_prs(self, req: dict[str, Any]) -> dict[str, Any]:
        w, d = self.world, self.world.data
        self._repo(req["providerAccount"], req["repositoryId"])
        lid = f"link-{w.counter('link')}"
        d["links"][req["key"]] = {"linkId": lid, "rootCausePr": req["rootCausePr"], "optimizationPr": req["optimizationPr"],
                                  "validationId": req["validationId"]}
        for p in (req["rootCausePr"], req["optimizationPr"]):
            d["prs"][p]["links"].append(lid)
        w.changed()
        self._fault("link")
        return {"linkId": lid}

    async def find_link(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None:
        self._repo(account, repository_id)
        got = self.world.data["links"].get(key)
        return {"linkId": got["linkId"]} if got else None

    async def record_check(self, req: dict[str, Any]) -> dict[str, Any]:
        w, d = self.world, self.world.data
        self._repo(req["providerAccount"], req["repositoryId"])
        pr = d["prs"][req["prId"]]
        chk = {"checkId": f"chk-{w.counter('check')}", "seq": w.next_seq(), "key": req["key"],
               **{k: req[k] for k in ("head", "base", "baseCommit", "validationId", "configDigest", "workloadSet",
                                      "conclusion")}}
        pr["checks"].append(chk)
        d["checks"][req["key"]] = {"checkId": chk["checkId"], "seq": chk["seq"], "pr": pr["id"]}
        w.note(f"check {chk['checkId']} on {req['head']} at seq {chk['seq']}")
        w.changed()
        self._fault("check")
        return {"checkId": chk["checkId"], "seq": chk["seq"]}

    async def find_check(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None:
        self._repo(account, repository_id)
        got = self.world.data["checks"].get(key)
        return {"checkId": got["checkId"], "seq": got["seq"]} if got else None

    async def pr_state(self, account: str, repository_id: str, pr_id: str) -> dict[str, Any]:
        self._repo(account, repository_id)
        return _pr_view(self.world.data["prs"][pr_id])


# --------------------------------------------------------------------------- the scripted models
class ScriptedPerfModel4:
    """The analyst and the implementation agent (synthetic replies through the tool gateway only)."""

    def __init__(self, world: PerfWorld4):
        self.world = world

    async def invoke(self, request: dict[str, Any], tools) -> dict[str, Any]:
        await tools.call("skills.load", {"ref": request["skill"]["ref"]})
        if request["role"]["id"] == "perf.propose":
            return await self.propose(request["data"], tools)
        return await self.implement(request["data"], tools)

    async def propose(self, d: dict[str, Any], tools) -> dict[str, Any]:
        prof, base = d["profile"], d["baseline"]
        await tools.call("perf.read_artifact", {"artifact": prof["artifact"]})
        await tools.call("perf.read_artifact", {"artifact": prof["sourceSnapshot"]["artifact"]})
        passes = self.world.data["proposals"].get(base["commit"], [])
        k = int(prof["profileId"].rsplit("-", 1)[1]) - 1  # the k-th profiling pass of this baseline
        names = passes[k] if k < len(passes) else []
        spots = {h["id"] for h in prof["hotspots"]}
        plans = []
        for nm in names:
            p = dict(PLANS[nm])
            hs = p.pop("hotspot")
            p["evidence"] = [f"{prof['profileId']}/{hs if hs in spots else sorted(spots)[0]}"]
            plans.append(p)
        coverage = (f"examined every hotspot of {prof['profileId']} ({', '.join(sorted(spots))}) and the kernel "
                    "source at those locations (synthetic)")
        out: dict[str, Any] = {"plans": plans, "coverage": coverage}
        if not plans:
            out["explanation"] = "no additional plan beyond the recorded inventory (synthetic)"
        return {"outcome": "done", "data": out, "memory": f"proposed {[p['id'] for p in plans]} on {base['commit']}"}

    async def implement(self, d: dict[str, Any], tools) -> dict[str, Any]:
        plan = d["plan"]
        await tools.call("perf.read_artifact", {"artifact": d["sourceSnapshot"]["artifact"]})
        diff = "".join(f"--- a/{loc}\n+++ b/{loc}\n@@ {plan['transformation']} {plan['parameters']} @@\n"
                       for loc in plan["locations"])
        base = d["base"]
        flags = self.world.flags
        got = await tools.call("perf.submit_patch", {"reservationId": d["reservationId"], "planId": plan["planId"],
                                                     "base": base, "diff": diff})
        reply = {"reservationId": d["reservationId"], "planId": plan["planId"], "planIdentity": plan["identity"],
                 "base": flags.get("reply_base") or base, "patch": flags.get("reply_patch") or got["patchRef"]}
        return {"outcome": "candidate", "data": reply, "memory": f"patched {plan['planId']} on {base}"}


# --------------------------------------------------------------------------- the module interface (fixtures4)
def make_world(name: str, world_json: dict[str, Any] | None = None) -> World:
    if world_json is not None:
        return PerfWorld4(world_json)
    return PerfWorld4(world_data(FIXTURES[name]["variant"]))


def adapters_for(name: str, world: World) -> Adapters:
    assert isinstance(world, PerfWorld4)
    return Adapters("fixture", ScriptedPerfModel4(world), bench=FakeBench4(world), github=FakeGitHub4(world),
                    clock=world.clock, label=f"fixture: {name} (synthetic data)", world=world)


def inputs_for(name: str) -> dict[str, Any]:
    o = _variant(name).get("inputs") or {}
    inp = copy.deepcopy(INPUTS)
    if "workloads" in o:
        inp["workloads"] = copy.deepcopy(o["workloads"])
    if "goal" in o:
        for w in inp["workloads"]:
            if w["class"] == "target":
                w["goal"] = o["goal"]
    if "slots" in o:
        inp["experimentSlots"] = o["slots"]
    return inp


def definition_for(name: str) -> dict[str, Any]:
    """The shipped template, or the documented editor change of the fixture (the loop limit, §8.5)."""
    d = template(WORKFLOW)
    limit = _variant(name).get("limit")
    if limit is not None:
        d["nodes"]["optimization_loop"]["maxIterations"] = limit
    return d


ACTIONS = ("merge", "push", "retarget", "close", "redeliver")


def actions(name: str) -> list[str]:
    """The synthetic provider's controls for a run of this fixture (autopilot off)."""
    return list(ACTIONS)


async def act(engine, rid: str, world: World, action: str) -> dict[str, Any]:
    """One provider-side action on the run's Optimization PR, followed by its notification: `merge` (an authorized
    merge of the current head), `push` (a new head on the same base), `retarget` (to `release`), `close`, or
    `redeliver` (the last notification again, with the same delivery id)."""
    assert isinstance(world, PerfWorld4)
    if action not in ACTIONS:
        raise KeyError(f"the fixture has no action {action!r}")
    if action == "redeliver":
        if not world.data["deliveries"]:
            raise ValueError("nothing was delivered yet")
        last = world.data["deliveries"][-1]
        res = await world.notify(engine, rid, last["pr"], last["deliveryId"])
        return {"action": action, "pr": last["pr"], "deliveryId": last["deliveryId"], **res}
    prid = world.waiting_pr(engine, rid)
    if prid is None:
        raise ValueError("the run has no active Optimization PR")
    world.do({"merge": "merge", "push": "push", "retarget": "retarget:release", "close": "close"}[action], prid)
    res = await world.notify(engine, rid, prid)
    return {"action": action, "pr": prid, "head": world.data["prs"][prid]["head"],
            "state": world.data["prs"][prid]["state"], **res}
