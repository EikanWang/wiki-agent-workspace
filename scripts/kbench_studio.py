#!/usr/bin/env python3
"""Build the KernelBench B580 optimization project in an Agent Studio store, through the ordinary authoring
operations (install the `kbench` pack, create a project, freeze Skills, Models, Agents and two workflows), and
optionally run it once on the bundled fixture evidence or replay a finished kbtorch run directory.

    .venv/bin/python scripts/kbench_studio.py --db /tmp/opencode/kbench/studio.sqlite3 --demo
    .venv/bin/python scripts/kbench_studio.py --db /tmp/opencode/kbench/replay.sqlite3 --replay RUN_DIR
    .venv/bin/python scripts/kbench_studio.py --server auto --store kbench [--live opencode[:model] | --handoffs]

`--db FILE` works on the store file in this process: use it only for a store no running server has open (a fresh
sandbox file is always safe). `--server URL` (`auto`: the configured server) goes through the
running server's routes instead; the access token is read from the settings and never printed.

The project ("KernelBench B580" by default) holds two workflows. "KernelBench B580 optimize" is the one to launch,
with a `case` input of type KbCase: open the case, the projection and baseline handoffs, the projection gate, the
iteration loop, the final verification handoff of the delivered tree, the report. "KernelBench iteration loop" is a
Loop of at most 5 iterations (the case budget stops it earlier) in the order of the kbtorch prompt: design, seal the
design, the final build (kernel sha and asm), a blind prediction from that asm, seal it against the kernel sha, the
paired timing with the full check, the re-diagnosis, compare and accept, the stop rules, and a gap review when the
case continues gaps.

Who designs and predicts:
- by default the Design and Predict Agents run on the deterministic expression provider and their Skill computes a
  dry-run design / prediction (no model is called; the report is never live);
- `--live PROVIDER[:MODEL]` pins the host's agent CLI instead (`provider.host-cli@1`, needs `[workflows] live_models`);
- `--handoffs` makes Design and Predict handoff Waits a person or an agent outside the Studio answers;
- `--replay RUN_DIR` builds the handoff project and answers every handoff from the run directory's files (the archived
  design, blind prediction, build, paired runners, full checks and re-diagnosis), labelled `archive`. The Studio gates
  decide every outcome; the archive's own verdicts are not read. No model is called and the report is never live.

Every measurement enters a run only as a handoff reply. `--demo` answers every handoff from
`tests/fixtures/studio/kbench-fixture.json`, whose records are labelled `provenance: fixture`. Nothing here produces or
presents a B580 measurement.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "studio" / "kbench-fixture.json"
PACKS = ["kbench"]
LOOP_LIMIT = 5  # the largest case budget (kbtorch's default budget is 3; a case may set up to 5)
R_GOAL = 0.85  # kbtorch steps R_GOAL
TIMEOUT_EXIT = "handoff_timeout"
DESIGN_EXITS = ("goal_at_baseline", "unremovable_gap", "knowledge_gap", "theory_gap")
TERMINAL = ("completed", "partial", "blocked", "failed", "cancelled")
STOPS = ("goal", "budget", "correctness", "implementation_gap", "model_gap", "prediction_gap", "knowledge_gap_after")
REVIEW_EXIT = "gap_stopped"
VERIFY_OK = "OK: run deliverables consistent"

DESIGN_IFACE = {"inputs": {"case": "KbCase", "projection": "KbProjection", "baseline": "KbBaseline",
                           "state": "KbState"},
                "outputs": {"design": "KbDesign"}, "outcomes": {"done": ["design"]}}
PREDICT_IFACE = {"inputs": {"case": "KbCase", "projection": "KbProjection", "baseline": "KbBaseline",
                            "state": "KbState", "design": "KbSealedDesign", "build": "KbBuild"},
                 "outputs": {"prediction": "KbPrediction"}, "outcomes": {"done": ["prediction"]}}

DESIGN_BODY = """# KernelBench design (one iteration, Step 13 theory)

You design the next version of one kbtorch case's SYCL kernel for the Intel Arc B580. You see the case, the Step 4
projection (t_proj, the bandwidth or peak and the launch latency measured on the device), the baseline (its runner
time, the Steps 6-12 diagnosis report and counters, the public case notes) and the loop state: the best accepted
version (bestUs, bestRatio R = t_proj / time, bestKernel) and every earlier attempt with its sealed design,
prediction, measurement, comparison, outcome and the reviewed hypothesis of a gap. Read all of it first.

Answer with one `design`:
- `verdict: lever` - one lever that removes a named part of the gap between the best time and t_proj. `lever` names
  it, `theory` explains the binding constraint it removes, `derivation` derives the parameters, `properties` lists
  every property the generated asm must show for the theory to hold (message widths, block loads, the number of
  kernels, the synchronisation structure) and `undetermined` any parameter the theory cannot fix. The re-diagnosis
  checks each property.
- `verdict: no-lever` - no lever larger than the time tolerance exists (at the baseline with R >= the goal this ends
  the run with `goal`, the baseline delivered).
- `verdict: unremovable` - the theory shows why no design removes the remaining gap (only below the goal).
- `verdict: no-theory` - the measurements so far cannot be explained.

You write no code and you never see a timing of the version you design: the design is sealed before the build.
"""

PREDICT_BODY = """# KernelBench blind prediction

You predict what the built kernel will measure on the B580 target workload, from the sealed design and the asm of
its final build (the build record: kernel sha, asm, the asm gate's design revisions), before it is timed. You see the
case, the projection, the baseline, the loop state, the sealed design and the build, never a timing of this version.

Answer with one `prediction`: `timeBasis` (compression-off when compression changes the bytes), `lowUs` and
`highUs`, the time range the design and the asm imply (and `pointUs` inside it); `tiers`, one {counter, group, low,
high} range per Steps 6-11 counter (group hard or spill: exact; traffic: DRAM bytes, within 2 % of the ends;
instruction: recorded); `evidence`, the asm facts you read; and the `rationale` deriving each number. A counter
outside its tier is a model gap, a time outside the range a prediction gap.
"""

DESIGN_DRY = """---
name: {name}
description: Dry run - a deterministic design per iteration, no model is called.
parameters: [case, projection, baseline, state]
outputs:
  design:
    verdict: "'lever'"
    lever: "concat('dry-run lever ', state.iteration + 1)"
    theory: "concat('dry run: no theory; the gap to t_proj is ', state.bestUs - state.tProjUs, ' us')"
    derivation: "'dry run: no derivation'"
    properties: "['dry-run property']"
    undetermined: "[]"
---
"""

PREDICT_DRY = """---
name: {name}
description: Dry run - a deterministic prediction between t_proj and the best time, no model is called.
parameters: [case, projection, baseline, state, design, build]
outputs:
  prediction:
    timeBasis: "'compression-off'"
    lowUs: "state.tProjUs"
    highUs: "state.bestUs"
    tiers: "[{{counter: 'dram_read_bytes', group: 'traffic', low: projection.bytesRead, high: 1.05 * projection.bytesRead}}]"
    evidence: "concat('dry run: the asm of kernel ', build.kernelSha, ' is not read')"
    rationale: "'dry run: the range between t_proj and the best accepted time, DRAM reads at the projection'"
---
"""

LIVE = """---
name: {name}
description: {description}
---
"""

# ---------------------------------------------------------------------- machine mode: the steps only an agent decides
BYTES_IFACE = {"inputs": {"case": "KbCase", "machine": "KbMachine"}, "outputs": {"bytes": "KbBytes"},
               "outcomes": {"done": ["bytes"]}}
IMPLEMENT_IFACE = {"inputs": {"case": "KbCase", "machine": "KbMachine", "projection": "KbProjection",
                              "baseline": "KbBaseline", "state": "KbState", "design": "KbSealedDesign"},
                   "outputs": {"kernel": "KbKernel"}, "outcomes": {"done": ["kernel"]}}
ASMCHECK_IFACE = {"inputs": {"case": "KbCase", "machine": "KbMachine", "design": "KbSealedDesign", "build": "KbBuild"},
                  "outputs": {"asmCheck": "KbAsmCheck"}, "outcomes": {"done": ["asmCheck"]}}

BYTES_BODY = """# KernelBench Step 4 bytes

From the case (`case.md`: the contract and the workload table, and the adapter) derive the minimum DRAM bytes one
call of the target workload must read and write (each input element read once, each output element written once,
nothing else), or for a compute bound its flops and the device peak. `machine.setBytes` is the bytes of all the
workload's tensors (inputs and outputs together) as `kbtorch.profile list` prints them.

Answer with one `bytes`: `workload` (the target), `bound`, `bytesRead`, `bytesWritten`, `flops` and `peakGflops` (0
for a memory bound) and `evidence` (the derivation). The machine then measures the bandwidth at that read fraction and
the launch latency (`kbtorch.profile t-mem`): t_proj is computed there, not by you.
"""

IMPLEMENT_BODY = """# KernelBench implementation

Implement the sealed design (`design`: lever, theory, derivation and the asm properties it specifies) as
`<machine.caseDir>/public/candidate/kernel.h`, with the same `kb_case::run` interface as `public/baseline/kernel.h`
(read `case.md`). Build it (`python -m kbtorch.runner <machine.caseDir> --build-only` from `machine.repo`) and read its
asm the way the asm gate of kbtorch-optimize-case does (DumpZEBin + `ocloc disasm`, working in
`<machine.runDir>/iter<design.iteration>/scratch`); when the asm lacks a property, change the source until it has it,
or record the design revision the asm forced. Never time it and do not judge its speed: the Studio builds and
disassembles it, a blind prediction is sealed, and only then is it timed.

Answer with one `kernel`: `source`, the full kernel.h text (or "" when the file in the candidate slot is final),
`notes`, what you implemented and where the asm shows each property, and `designRevisions`, each design change the asm
gate needed.
"""

ASMCHECK_BODY = """# KernelBench design_asm_check

Check the asm of the built kernel (`build.asm`, and the files under `<machine.runDir>/iter<design.iteration>/asm` on
the machine) against every property the sealed design lists. Answer with one `asmCheck`: `designAsm`, one entry per
design property {property, present, cause (`compiler` when the source cannot produce it, `implementation` when it can,
"" when present), affectsPrediction (whether a predicted tier, the time range or a derived parameter depends on it),
noEffectEvidence (when affectsPrediction is false: the quantified reason it cannot move a predicted number), evidence
(the asm lines)}, and `evidence` (the files you read).
"""

MACHINE_NOTE = """
## On the machine

You run on the B580 machine itself, in the run's folder there. `machine` names it and holds the kbtorch checkout
(`repo`), the case (`caseDir`: this run's own copy of the case's public folder, under the run directory) and the
run directory (`runDir`: 04_projection.json, runner_baseline.json, iter0/ with the baseline's step files and asm,
iterN/ per version). Work on `caseDir` only, never on the checkout's `cases/`. Run kbtorch from `repo` with
`PYTHONPATH=<repo>/src:$PYTHONPATH`. Read only `<caseDir>/public/`, `<repo>/src/kbtorch/` and the skills under
`<repo>/.claude/skills/` (kbtorch-optimize-case, pytorch-perf-optimization); never `cases/*/private/`, another case's
candidate or the git history of `cases/`. The Studio measures: never time a version yourself, and change nothing
outside `<caseDir>/public/candidate/` and `<runDir>/iter*/scratch/`.
"""

PREDICT_COUNTERS = """
The machine measures these counters (`kbtorch.profile collect`), so name your tiers with them: traffic
`dram_read_bytes`, `dram_write_bytes` (per call); hard `kernels_per_call`, `spills` (0 or 1) and per kernel
`grf_mode[<kernel name part>]`, `private_bytes_per_thread[...]`, `spill_bytes_per_thread[...]`,
`theoretical_occupancy[...]`; instruction (recorded) `l3_write_lines`, `dram_read_bytes_nocomp`,
`dram_write_bytes_nocomp`. A counter the machine cannot measure is reported not-measured, never as a match.
"""

BYTES_DRY = """---
name: {name}
description: Dry run - half the bytes of the workload's tensors each way, not derived; no model is called.
parameters: [case, machine]
outputs:
  bytes:
    workload: "case.workload"
    bound: "'memory'"
    bytesRead: "machine.setBytes / 2"
    bytesWritten: "machine.setBytes / 2"
    flops: "0"
    peakGflops: "0"
    evidence: "'dry run: half the bytes per call of all the tensors each way, not derived'"
---
"""

IMPLEMENT_DRY = """---
name: {name}
description: Dry run - builds the candidate slot as it is (the baseline copy); no model is called.
parameters: [case, machine, projection, baseline, state, design]
outputs:
  kernel:
    source: "''"
    notes: "'dry run: the candidate slot as it is (the baseline step put the baseline there); nothing implemented'"
    designRevisions: "[]"
---
"""

ASMCHECK_DRY = """---
name: {name}
description: Dry run - an asm check that reads no asm; no model is called.
parameters: [case, machine, design, build]
outputs:
  asmCheck:
    designAsm: "[{{property: 'dry-run property', present: false, cause: 'implementation', affectsPrediction: false, noEffectEvidence: 'dry run: no property was designed', evidence: 'dry run: the asm is not read'}}]"
    evidence: "concat('dry run: the asm of kernel ', build.kernelSha, ' is not read')"
---
"""

ROLES = {"design": ("kbench-design", DESIGN_BODY, DESIGN_DRY,
                    "Designs the next kernel version of a kbtorch case on the B580 (one lever, sealed)."),
         "predict": ("kbench-predict", PREDICT_BODY, PREDICT_DRY,
                     "Predicts blind, from the final build's asm, the time range and counter tiers."),
         "bytes": ("kbench-bytes", BYTES_BODY, BYTES_DRY,
                   "Derives the minimum bytes (or flops) per call of a kbtorch case's target workload."),
         "implement": ("kbench-implement", IMPLEMENT_BODY, IMPLEMENT_DRY,
                       "Implements a sealed kbtorch design as the candidate kernel.h through the asm gate."),
         "asmcheck": ("kbench-asm-check", ASMCHECK_BODY, ASMCHECK_DRY,
                      "Checks the built kernel's asm against every property of the sealed design.")}


def skill_text(role: str, live: bool, machine: bool = False) -> str:
    name, body, dry, desc = ROLES[role]
    if machine:
        body += MACHINE_NOTE + (PREDICT_COUNTERS if role == "predict" else "")
    if live:
        return LIVE.format(name=name, description=desc) + body
    head = dry.format(name=name + "-dry-run")
    if machine and role in ("design", "predict"):  # the machine record is one more input
        head = head.replace("parameters: [case, ", "parameters: [case, machine, ")
    return head + body


# ====================================================================== the two workflows
def loop_graph(design_rev: str | None, predict_rev: str | None, authors: str,
               machine: dict[str, str | None] | None = None) -> dict[str, Any]:
    """The iteration loop: one Loop (at most 5 iterations; the case budget stops it earlier) followed by End. A None
    revision makes that step a handoff Wait instead of an Agent; `authors` labels who designs and predicts.
    `machine` ({"implement": rev, "asmcheck": rev}, None revisions: handoffs) makes it the machine loop: the
    implementation, its build and asm, the timing and the counters are measured on the run's machine."""
    def agent(rev, ins, outs, nxt):
        return {"kind": "agent", "handler": f"agent.{rev}", "in": ins, "out": outs, "next": {"done": {"node": nxt}}}

    def task(ref, ins, outs, nxt):
        return {"kind": "task", "handler": ref, "in": ins, "out": outs, "next": nxt}

    def wait(ref, ins, outs, ok, nxt):
        return {"kind": "wait", "handler": ref, "in": ins, "out": outs,
                "next": {ok: nxt, "timeout": {"exit": TIMEOUT_EXIT}}}

    T = lambda t: {"type": t}  # noqa: E731
    seen = {"case": "case", "projection": "projection", "baseline": "baseline", "state": "cur",
            **({"machine": "machine"} if machine is not None else {})}
    body: dict[str, Any] = {}
    if design_rev:
        entry = "Design"
        body["Design"] = agent(design_rev, seen, {"design": "design"}, "SealDesign")
    else:
        entry = "Brief"
        body["Brief"] = task("kbench.brief@1", {"case": "case", "state": "cur", "round": "round"},
                             {"ask": "designAsk"}, {"done": {"node": "Design"}})
        body["Design"] = wait("kbench.design@1", {"ask": "designAsk", "case": "case"}, {"design": "design"},
                              "designed", {"node": "SealDesign"})
    body["SealDesign"] = task("kbench.seal-design@1", {"case": "case", "state": "cur", "design": "design",
                                                       "round": "round", "authors": "authors"},
                              {"sealed": "sealedDesign", "ask": "buildAsk", "closed": "closed"},
                              {"sealed": {"node": "Build"}, **{k: {"exit": k} for k in DESIGN_EXITS}})
    if machine is None:
        body["Build"] = wait("kbench.build@1", {"ask": "buildAsk", "case": "case", "design": "sealedDesign"},
                             {"build": "build", "predictAsk": "predictAsk"}, "built", {"node": "Predict"})
    else:
        body["SealDesign"]["next"]["sealed"] = {"node": "Implement"}
        if machine.get("implement"):
            body["Implement"] = agent(machine["implement"], {**seen, "design": "sealedDesign"}, {"kernel": "kernel"},
                                      "Build")
        else:
            body["SealDesign"]["next"]["sealed"] = {"node": "ImplementBrief"}
            body["ImplementBrief"] = task("kbench.implement-brief@1", {"case": "case", "design": "sealedDesign",
                                                                       "machine": "machine"},
                                          {"ask": "implementAsk"}, {"done": {"node": "Implement"}})
            body["Implement"] = wait("kbench.implement@1", {"ask": "implementAsk", "case": "case"},
                                     {"kernel": "kernel"}, "implemented", {"node": "Build"})
        body["Build"] = task("kbench.m-build@1", {"case": "case", "machine": "machine", "design": "sealedDesign",
                                                  "kernel": "kernel"},
                             {"build": "build", "predictAsk": "predictAsk"}, {"built": {"node": "Predict"}})
    if predict_rev:
        body["Predict"] = agent(predict_rev, {**seen, "design": "sealedDesign", "build": "build"},
                                {"prediction": "prediction"}, "SealPrediction")
    else:
        body["Predict"] = wait("kbench.predict@1", {"ask": "predictAsk", "case": "case"},
                               {"prediction": "prediction"}, "predicted", {"node": "SealPrediction"})
    body["SealPrediction"] = task("kbench.seal-prediction@1",
                                  {"case": "case", "design": "sealedDesign", "build": "build",
                                   "prediction": "prediction", "authors": "authors"},
                                  {"sealed": "sealedPrediction", "ask": "timingAsk"}, {"sealed": {"node": "Timing"}})
    if machine is None:
        body["Timing"] = wait("kbench.timing@1", {"ask": "timingAsk", "case": "case",
                                                  "prediction": "sealedPrediction", "build": "build"},
                              {"timing": "timing", "diagnosisAsk": "diagnosisAsk"}, "timed", {"node": "Rediagnose"})
        body["Rediagnose"] = wait("kbench.diagnosis@1", {"ask": "diagnosisAsk", "case": "case",
                                                         "design": "sealedDesign", "prediction": "sealedPrediction",
                                                         "build": "build"},
                                  {"diagnosis": "diagnosis"}, "diagnosed", {"node": "Compare"})
    else:
        body["Timing"] = task("kbench.m-timing@1", {"case": "case", "machine": "machine",
                                                    "prediction": "sealedPrediction", "build": "build"},
                              {"timing": "timing", "diagnosisAsk": "diagnosisAsk"}, {"timed": {"node": "AsmCheck"}})
        if machine.get("asmcheck"):
            body["AsmCheck"] = agent(machine["asmcheck"], {"case": "case", "machine": "machine",
                                                           "design": "sealedDesign", "build": "build"},
                                     {"asmCheck": "asmCheck"}, "Rediagnose")
        else:
            body["AsmCheck"] = wait("kbench.asm-check@1", {"ask": "diagnosisAsk", "case": "case"},
                                    {"asmCheck": "asmCheck"}, "checked", {"node": "Rediagnose"})
        body["Rediagnose"] = task("kbench.m-diagnose@1", {"case": "case", "machine": "machine",
                                                          "design": "sealedDesign", "prediction": "sealedPrediction",
                                                          "build": "build", "asmCheck": "asmCheck"},
                                  {"diagnosis": "diagnosis"}, {"diagnosed": {"node": "Compare"}})
    body["Compare"] = task("kbench.compare@1", {"case": "case", "state": "cur", "design": "sealedDesign",
                                                "prediction": "sealedPrediction", "build": "build", "timing": "timing",
                                                "diagnosis": "diagnosis"},
                           {"attempt": "attempt"}, {"done": {"node": "Decide"}})
    body["Decide"] = task("kbench.decide@1", {"case": "case", "state": "cur", "attempt": "attempt"},
                          {"state": "nxt", "ask": "reviewAsk"},
                          {"repeat": {"repeat": entry}, "review": {"node": "Review"},
                           **{k: {"exit": k} for k in STOPS}})
    body["Review"] = wait("kbench.review@1", {"ask": "reviewAsk", "case": "case", "state": "nxt"},
                          {"state": "reviewed"}, "continue", {"repeat": "Resume"})
    body["Review"]["next"]["stopped"] = {"exit": REVIEW_EXIT}
    body["Resume"] = task("kbench.resume@1", {"state": "cur"}, {"note": "resumeNote"}, {"done": {"node": entry}})
    publish = {**{k: {"state": "closed"} for k in DESIGN_EXITS}, **{k: {"state": "nxt"} for k in STOPS},
               REVIEW_EXIT: {"state": "reviewed"}, "budget_exhausted": {"state": "nxt"}, TIMEOUT_EXIT: {"state": "cur"}}
    local = {"round": T("Iteration"), "cur": T("KbState"), "design": T("KbDesign"), "sealedDesign": T("KbSealedDesign"),
             "closed": T("KbState"), "buildAsk": T("Text"), "build": T("KbBuild"), "predictAsk": T("Text"),
             "prediction": T("KbPrediction"), "sealedPrediction": T("KbSealedPrediction"), "timingAsk": T("Text"),
             "timing": T("KbTiming"), "diagnosisAsk": T("Text"), "diagnosis": T("KbDiagnosis"),
             "attempt": T("KbAttempt"), "nxt": T("KbState"), "reviewAsk": T("Text"), "reviewed": T("KbState"),
             "resumeNote": T("Text"), **({} if design_rev else {"designAsk": T("Text")})}
    if machine is not None:
        local.update(kernel=T("KbKernel"), asmCheck=T("KbAsmCheck"),
                     **({} if machine.get("implement") else {"implementAsk": T("Text")}))
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Iterate", "returns": ["completed"],
        "data": {**({"machine": {"type": "KbMachine", "input": "machine"}} if machine is not None else {}),
                 "case": {"type": "KbCase", "input": "case"}, "projection": {"type": "KbProjection", "input": "projection"},
                 "baseline": {"type": "KbBaseline", "input": "baseline"}, "state": {"type": "KbState", "input": "state"},
                 "authors": {"type": "KbAuthors", "literal": authors},
                 "finalState": T("KbState"), "why": T("ExitReason"), "outState": T("KbState"), "outReason": T("ExitReason")},
        "nodes": {
            "Iterate": {
                "kind": "loop", "entry": entry, "maxIterations": LOOP_LIMIT, "iteration": "round",
                "slots": {"state": {"initial": "state", "current": "cur",
                                    "feedback": {entry: "nxt", "Resume": "reviewed"}}},
                "data": local,
                "nodes": body,
                "publish": publish,
                "out": {"state": "finalState", "reason": "why"},
                "next": {k: "End" for k in publish}},
            "End": {"kind": "end", "handler": "core.project@1", "in": {"state": "finalState", "reason": "why"},
                    "out": {"state": "outState", "reason": "outReason"}},
        }}


def root_graph(loop: dict[str, Any], machine: bool = False, bytes_rev: str | None = None) -> dict[str, Any]:
    """The workflow to launch: open the case, the projection and baseline handoffs, the projection gate, the
    iteration loop, the final verification of the delivered tree, the report. `machine`: the projection, baseline
    and final verification are measured on the run's machine (a `repo` input names the kbtorch checkout there), the
    minimum bytes come from the Agent `bytes_rev` (None: a handoff)."""
    T = lambda t: {"type": t}  # noqa: E731

    def unanswered(ask):
        return {"kind": "task", "handler": "kbench.unanswered@1", "in": {"ask": ask}, "out": {"ask": f"{ask}Left"},
                "next": {}}

    if machine:
        g = root_graph(loop)
        # the launch's case may leave the workloads (and the target) to the machine: the probe lists them there and
        # every later step reads its case
        g["data"].update(given={"type": "KbCase", "input": "case"}, case=T("KbCase"),
                         repo={"type": "Text", "input": "repo"}, machine=T("KbMachine"), bytesAsk=T("Text"),
                         bytes=T("KbBytes"), **({} if bytes_rev else {"bytesAskLeft": T("Text")}))
        for k in ("baselineAsk", "baselineAskLeft", "askLeft", "finalAskLeft"):
            del g["data"][k]
        n = g["nodes"]
        for k in ("NoProjection", "NoBaseline", "NoFinal"):
            del n[k]
        g["entry"] = "Probe"
        n["Probe"] = {"kind": "task", "handler": "kbench.m-probe@2", "in": {"case": "given", "repo": "repo"},
                      "out": {"machine": "machine", "ask": "bytesAsk", "case": "case"}, "next": {"done": {"node": "Open"}}}
        n["Open"]["next"] = {"done": {"node": "Bytes"}}
        if bytes_rev:
            n["Bytes"] = {"kind": "agent", "handler": f"agent.{bytes_rev}", "in": {"case": "case", "machine": "machine"},
                          "out": {"bytes": "bytes"}, "next": {"done": {"node": "Projection"}}}
        else:
            n["Bytes"] = {"kind": "wait", "handler": "kbench.bytes@1", "in": {"ask": "bytesAsk", "case": "case"},
                          "out": {"bytes": "bytes"},
                          "next": {"derived": {"node": "Projection"}, "timeout": {"node": "NoBytes"}}}
            n["NoBytes"] = unanswered("bytesAsk")
        n["Projection"] = {"kind": "task", "handler": "kbench.m-projection@1",
                           "in": {"case": "case", "machine": "machine", "bytes": "bytes"},
                           "out": {"projection": "projection"}, "next": {"done": {"node": "Baseline"}}}
        n["Baseline"] = {"kind": "task", "handler": "kbench.m-baseline@1", "in": {"case": "case", "machine": "machine"},
                         "out": {"baseline": "baseline"}, "next": {"done": {"node": "Project"}}}
        n["Optimize"]["in"]["machine"] = "machine"
        n["Final"] = {"kind": "task", "handler": "kbench.m-final@1",
                      "in": {"case": "case", "machine": "machine", "state": "finalState"}, "out": {"final": "final"},
                      "next": {"verified": {"node": "Report"}}}
        return g

    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Open", "returns": ["completed", "partial"],
        "data": {"case": {"type": "KbCase", "input": "case"}, "ask": T("Text"), "projection": T("KbProjection"),
                 "baselineAsk": T("Text"), "baseline": T("KbBaseline"), "start": T("KbState"),
                 "finalState": T("KbState"), "why": T("ExitReason"), "finalAsk": T("Text"), "final": T("KbFinal"),
                 "report": T("KbReport"), "askLeft": T("Text"), "baselineAskLeft": T("Text"),
                 "finalAskLeft": T("Text")},
        "nodes": {
            "Open": {"kind": "task", "handler": "kbench.open@1", "in": {"case": "case"}, "out": {"ask": "ask"},
                     "next": {"done": {"node": "Projection"}}},
            "Projection": {"kind": "wait", "handler": "kbench.projection@1", "in": {"ask": "ask", "case": "case"},
                           "out": {"projection": "projection", "baselineAsk": "baselineAsk"},
                           "next": {"projected": {"node": "Baseline"}, "timeout": {"node": "NoProjection"}}},
            "Baseline": {"kind": "wait", "handler": "kbench.baseline@1", "in": {"ask": "baselineAsk", "case": "case"},
                         "out": {"baseline": "baseline"},
                         "next": {"received": {"node": "Project"}, "timeout": {"node": "NoBaseline"}}},
            "Project": {"kind": "task", "handler": "kbench.project@1",
                        "in": {"case": "case", "projection": "projection", "baseline": "baseline"},
                        "out": {"state": "start"}, "next": {"done": {"node": "Optimize"}}},
            "Optimize": {"kind": "workflowAgent", "workflow": {"id": loop["definition"], "revision": loop["number"]},
                         "in": {"case": "case", "projection": "projection", "baseline": "baseline", "state": "start"},
                         "out": {"state": "finalState", "reason": "why"}, "next": {"completed": {"node": "Close"}}},
            "Close": {"kind": "task", "handler": "kbench.close@1",
                      "in": {"case": "case", "state": "finalState", "reason": "why"}, "out": {"ask": "finalAsk"},
                      "next": {"done": {"node": "Final"}}},
            "Final": {"kind": "wait", "handler": "kbench.final@1",
                      "in": {"ask": "finalAsk", "case": "case", "state": "finalState"}, "out": {"final": "final"},
                      "next": {"verified": {"node": "Report"}, "timeout": {"node": "NoFinal"}}},
            "Report": {"kind": "end", "handler": "kbench.report@1",
                       "in": {"case": "case", "projection": "projection", "state": "finalState", "reason": "why",
                              "final": "final"},
                       "out": {"report": "report"}},
            "NoProjection": unanswered("ask"), "NoBaseline": unanswered("baselineAsk"),
            "NoFinal": unanswered("finalAsk"),
        }}


# ====================================================================== the store: in process, or a running server
class Local:
    """The store file in this process, through the service (exactly what the routes call)."""

    def __init__(self, path: Path):
        sys.path.insert(0, str(ROOT))
        from backend.app.studio import host as hostmod, runs, service, store

        self.service, self.runs = service, runs
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            store.initialize(path)
        self.host = hostmod.host_for(path)
        self.actor, self.n, self.project = service.OWNER, 0, None

    def key(self, tag: str) -> str:
        self.n += 1
        return f"kbench-{tag}-{self.service.new_id()[:8]}-{self.n}"

    def install(self, packs: list[str]) -> None:
        self.host.session.write(self.service.install_packs, self.actor, packs)

    def new_project(self, name: str) -> str:
        self.project = self.host.session.write(self.service.create_project, self.actor, name, self.key("p"))["project"]
        return self.project

    def component(self, kind: str, name: str, body: dict[str, Any]) -> dict[str, Any]:
        s = self.host.session
        d = s.write(self.service.create_draft, self.actor, {"project": self.project, "kind": kind, "name": name,
                                                            "body": body, "layout": {}, "requestId": self.key("d")})
        v = s.read(self.service.validate_draft, self.actor, d["draft"])
        if not v.get("valid"):
            raise SystemExit(f"{name} does not validate: {json.dumps(v.get('diagnostics'))[:1500]}")
        return s.write(self.service.freeze, self.actor, d["draft"], {"generation": d["generation"],
                                                                    "requestId": self.key("f")})

    def input(self, port: str, type_: str, value: Any) -> str:
        return self.host.session.write(self.service.freeze_input, self.actor, {
            "project": self.project, "port": port, "type": type_, "value": value, "requestId": self.key("i")})["inputVersion"]

    def launch(self, rev: str, inputs: dict[str, str]) -> str:
        rid = self.runs.launch(self.host, self.actor, {"project": self.project, "requestId": self.key("run"),
                                                       "revision": rev, "inputs": inputs, "mode": "normal"})["run"]
        asyncio.run(self.runs.drive(self.host, rid))
        return rid

    def run(self, rid: str) -> dict[str, Any]:
        return self.runs.get_run(self.host, self.actor, rid)

    def waits(self, rid: str) -> list[dict[str, Any]]:
        return self.runs.waits(self.host, self.actor, rid)

    def reply(self, rid: str, wait: dict[str, Any], value: Any) -> str:
        return asyncio.run(self.runs.reply(self.host, self.actor, rid, {"wait": wait["wait"], "value": value,
                                                                       "requestId": self.key("reply")}))["state"]


class Remote(Local):
    """A running WAW server's `/api/v1/studio/stores/<store>` routes (signed in with the configured token)."""

    def __init__(self, url: str, store: str):
        sys.path.insert(0, str(ROOT))
        from backend.app.config import load_settings

        settings = load_settings()
        if url == "auto":
            url = f"http://{'127.0.0.1' if settings.bind in ('0.0.0.0', '::', '') else settings.bind}:{settings.port}"
        self.base, self.store, self.csrf, self.n, self.project = url.rstrip("/"), store, "", 0, None
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()),
                                                  urllib.request.ProxyHandler({}))
        self.csrf = self.call("POST", "/auth/login", {"token": settings.access_token}, raw=True)["csrf_token"]

    def key(self, tag: str) -> str:
        import secrets

        self.n += 1
        return f"kbench-{tag}-{secrets.token_hex(4)}-{self.n}"

    def call(self, method: str, path: str, body: Any = None, raw: bool = False) -> Any:
        full = self.base + "/api/v1" + (path if raw else f"/studio/stores/{self.store}{path}")
        h = {"Origin": self.base, "Content-Type": "application/json", **({"X-CSRF-Token": self.csrf} if self.csrf else {})}
        req = urllib.request.Request(full, data=None if body is None else json.dumps(body).encode(), method=method,
                                     headers=h)
        # a request with a requestId is idempotent: a timed-out one is sent again and answers with what was recorded
        tries = 3 if isinstance(body, dict) and body.get("requestId") else 1
        for n in range(tries):
            try:
                with self.opener.open(req, timeout=120) as resp:
                    return json.loads(resp.read() or b"null")
            except urllib.error.HTTPError as exc:
                raise SystemExit(f"{method} {path}: {exc.code} {exc.read()[:1500].decode(errors='replace')}")
            except (TimeoutError, urllib.error.URLError) as exc:
                if n + 1 == tries:
                    raise SystemExit(f"{method} {path}: {exc}")
                print(f"  {method} {path}: {exc}; sending it again (requestId {body['requestId']})", file=sys.stderr)

    def install(self, packs: list[str]) -> None:
        self.call("POST", "/init", {})  # an initialized store is left as it is
        self.call("POST", "/packs", {"packs": packs})

    def new_project(self, name: str) -> str:
        self.project = self.call("POST", "/projects", {"name": name, "requestId": self.key("p")})["project"]
        return self.project

    def component(self, kind: str, name: str, body: dict[str, Any]) -> dict[str, Any]:
        d = self.call("POST", "/drafts", {"project": self.project, "kind": kind, "name": name, "body": body,
                                          "layout": {}, "requestId": self.key("d")})
        v = self.call("POST", f"/drafts/{d['draft']}/validate")
        if not v.get("valid"):
            raise SystemExit(f"{name} does not validate: {json.dumps(v.get('diagnostics'))[:1500]}")
        return self.call("POST", f"/drafts/{d['draft']}/freeze", {"generation": d["generation"],
                                                                  "requestId": self.key("f")})

    def input(self, port: str, type_: str, value: Any) -> str:
        return self.call("POST", "/inputs", {"project": self.project, "port": port, "type": type_, "value": value,
                                             "requestId": self.key("i")})["inputVersion"]

    def launch(self, rev: str, inputs: dict[str, str]) -> str:
        return self.call("POST", "/runs", {"project": self.project, "revision": rev, "inputs": inputs,
                                           "mode": "normal", "requestId": self.key("run")})["run"]

    def run(self, rid: str) -> dict[str, Any]:
        return self.call("GET", f"/runs/{rid}")

    def waits(self, rid: str) -> list[dict[str, Any]]:
        return self.run(rid).get("waits") or []

    def reply(self, rid: str, wait: dict[str, Any], value: Any) -> str:
        return self.call("POST", f"/runs/{rid}/replies", {"wait": wait["wait"], "value": value,
                                                          "requestId": self.key("reply")})["state"]

    def assign(self, definition: str, body: dict[str, Any]) -> dict[str, Any]:
        """Assign the workflow to a machine (Runs → Machine in the UI)."""
        return self.call("PUT", f"/definitions/{definition}/machine", body)

    def machine_calls(self, rid: str) -> list[dict[str, Any]]:
        return self.call("GET", f"/runs/{rid}/machine").get("calls") or []


# ====================================================================== building
MACHINE_TURN_SECONDS = 3500  # an agent turn on the machine builds and reads asm (the Model maximum; a longer
# machine command limit raises it, `hostcli`)


def with_machine(iface: dict[str, Any]) -> dict[str, Any]:
    return {**iface, "inputs": {**iface["inputs"], "machine": "KbMachine"}}


def build(api: Any, name: str = "KernelBench B580", live: str | None = None,
          handoffs: str | None = None, machine: bool = False) -> dict[str, Any]:
    """Install the pack, create the project and freeze every component; the revisions it made. `handoffs` ('handoff'
    or 'archive') makes Design and Predict handoff Waits labelled with it instead of Agents. `machine` builds the
    machine project: the measurements are taken on the run's machine, and the bytes, the implementation and the asm
    check are Agents (or handoffs) too."""
    api.install(PACKS)
    project = api.new_project(name)
    authors = handoffs or ("live-agent" if live else "dry-run")
    out: dict[str, Any] = {"project": project, "live": bool(live), "authors": authors, "machine": machine,
                           "agents": {}}
    roles = [("design", "Design", DESIGN_IFACE), ("predict", "Predict", PREDICT_IFACE)]
    if machine:
        roles = [("bytes", "Bytes", BYTES_IFACE), ("design", "Design", with_machine(DESIGN_IFACE)),
                 ("implement", "Implement", IMPLEMENT_IFACE), ("predict", "Predict", with_machine(PREDICT_IFACE)),
                 ("asmcheck", "Asm check", ASMCHECK_IFACE)]
    if not handoffs:
        if live:
            provider_, _, model = live.partition(":")
            settings: dict[str, Any] = {"provider": provider_, "model": model}
            if machine:
                settings["timeoutSeconds"] = MACHINE_TURN_SECONDS
            model_body = {"provider": "provider.host-cli@1", "settings": settings}
        else:
            model_body = {"provider": "provider.expr@1", "settings": {}}
        for role, title, iface in roles:
            text = skill_text(role, bool(live), machine)
            root = next(line[5:].strip() for line in text.splitlines() if line.startswith("name:"))
            sk = api.component("skill", f"KernelBench {title} skill", {"root": root, "files": {"SKILL.md": {"text": text}}})
            mo = api.component("model", f"KernelBench {title} model", model_body)
            ag = api.component("agent", f"KernelBench {title}", {
                "interface": iface, "model": mo["revision"], "skill": sk["revision"], "tools": [], "policy": None,
                "instructions": f"You are the {title.lower()} step of the kbtorch-optimize-case loop on the Intel Arc "
                                f"B580."})
            out["agents"][role] = ag["revision"]
    a = out["agents"]
    loop = api.component("workflow", "KernelBench iteration loop",
                         loop_graph(a.get("design"), a.get("predict"), authors,
                                    {"implement": a.get("implement"), "asmcheck": a.get("asmcheck")} if machine else None))
    root = api.component("workflow", "KernelBench B580 optimize", root_graph(loop, machine, a.get("bytes")))
    out.update(loop=loop["revision"], workflow=root["revision"], definition=root["definition"])
    return out


CITE = re.compile(r"\b(designDigest|predictionDigest|kernelSha)=(\S+?)(?=\.?(?:\s|$))")


def cited(prompt: str) -> dict[str, str]:
    """The values a handoff request asks the reply to cite (`name=value` in the request)."""
    return dict(CITE.findall(prompt or ""))


# ====================================================================== answering handoffs
ITERATION_NODES = {"Design": "design", "Build": "build", "Predict": "prediction", "Timing": "timing",
                   "Rediagnose": "diagnosis", "Review": "review"}


def fixture_answers(fixture: dict[str, Any]) -> Callable[[dict[str, Any]], Any]:
    """Each handoff's reply from the fixture, with the digests and sha the request cites."""
    def answer(w: dict[str, Any]) -> Any:
        node = w["node"]
        if node in ITERATION_NODES:
            its = fixture["iterations"]
            if not 1 <= w["round"] <= len(its) or ITERATION_NODES[node] not in its[w["round"] - 1]:
                return None
            value = its[w["round"] - 1][ITERATION_NODES[node]]
        else:
            value = fixture[node.lower()]
        return {**value, **cited(w["prompt"])} if node not in ("Review", "Design", "Predict") else value
    return answer


def drive(api: Any, rid: str, answer: Callable[[dict[str, Any]], Any], log=print, limit: float = 300) -> dict[str, Any]:
    """Answer each open handoff until the run ends; stop (the run left waiting) at a handoff `answer` has no reply
    for or whose reply is not accepted."""
    deadline, answered = time.monotonic() + limit, set()
    while time.monotonic() < deadline:
        r = api.run(rid)
        if r["status"] in TERMINAL:
            return r
        ws = [w for w in api.waits(rid) if w["wait"] not in answered]
        if not ws:  # a server still running the next node (or still delivering an admitted reply)
            time.sleep(0.2)
            continue
        w = ws[0]
        where = f"iteration {w['round']}" if w["round"] else "outside the loop"
        value = answer(w)
        if value is None:
            log(f"  {w['node']} ({where}): no reply available; the run is left waiting at: {w['prompt']}")
            return r
        state = api.reply(rid, w, value)
        log(f"  {w['node']} ({where}): {state}")
        # a resent request (same requestId) answers with the recorded admission: won, or admitted while the first one
        # is still being delivered; either way the run goes on and is followed
        if state not in ("won", "admitted"):
            log(f"  the reply was not accepted; the handoff stays open: {w['prompt']}")
            return api.run(rid)
        answered.add(w["wait"])
    raise SystemExit(f"the run did not end within {limit:.0f} s")


def answer_all(api: Any, rid: str, fixture: dict[str, Any], log=print) -> dict[str, Any]:
    return drive(api, rid, fixture_answers(fixture), log)


# ====================================================================== replaying a finished kbtorch run directory
def text(v: Any) -> str:
    return "" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def filled(v: Any) -> bool:
    """A recorded value with content: not None, an empty or blank string, or an empty (or all-empty) container."""
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, dict):
        return any(filled(x) for x in v.values())
    if isinstance(v, (list, tuple)):
        return any(filled(x) for x in v)
    return v is not None


def number(v: Any) -> float | None:
    if isinstance(v, bool):
        return float(v)
    return float(v) if isinstance(v, (int, float)) else None


class Archive:
    """The records of a finished kbtorch loop directory (RUN_DIR) as handoff replies labelled `archive`. Only the
    inputs of each step are read (the design, the blind prediction, the build's asm gate, the paired runner files,
    the full checks, the measured counters, the design_asm_check, the hypothesis of a gap, result.json's sources); the
    archive's own comparisons, outcomes and stops are not, so the Studio gates decide. Files are only read and hashed:
    no code of the archive is imported or run. A record that fails a check is no reply (the run waits there) and the
    reason is printed."""

    def __init__(self, run_dir: Path, public: Path | None = None):
        self.dir = run_dir.resolve()
        self.result = self.load("result.json")
        self.log = {e["iter"]: e for e in self.load("13_optimization_log.json")}
        self.case_id = self.result["case"]
        self.target = self.result["target_workload"]
        self.public = (public / "cases" / self.case_id / "public") if public else None

    @staticmethod
    def refuse(why: str) -> None:
        print(f"  archive: {why}")
        return None

    def device_problem(self) -> str | None:
        """The run must be a B580 run: result.json's device and 00_device.json's (when present) name the B580."""
        names = [("result.json", self.result.get("device"))]
        if self.exists("00_device.json"):
            dev = self.load("00_device.json")
            if isinstance(dev, dict) and "mixes" not in dev and len(dev) == 1 and isinstance(next(iter(dev.values())), dict):
                name, table = next(iter(dev.items()))  # kbtorch's device-bw cache layout {device name: table}
                dev = {"device": table.get("device", name)}
            names.append(("00_device.json", dev.get("device") if isinstance(dev, dict) else None))
        bad = [f"{f} device {d!r}" for f, d in names if "B580" not in text(d)]
        return f"not a B580 run ({', '.join(bad)})" if bad else None

    def tree(self, root: Path) -> dict[str, str] | None:
        """sha256 of every file under root by its relative path; None when root is missing or holds a symlink."""
        if not root.is_dir() or root.is_symlink():
            return None
        out = {}
        for f in sorted(root.rglob("*")):
            if f.is_symlink():
                return None
            if f.is_file():
                out[f.relative_to(root).as_posix()] = self.sha(f)
        return out

    def load(self, name: str) -> Any:
        return json.loads((self.dir / name).read_text())

    def exists(self, name: str) -> bool:
        return (self.dir / name).is_file()

    def sha(self, path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def case(self) -> dict[str, Any]:
        first = self.log[min(self.log)]
        return {"caseId": self.case_id, "workload": self.target,
                "workloads": [w["name"] for w in self.result["checked_workloads"]],
                "budget": int(first.get("budget") or 3), "goalRatio": R_GOAL, "tolerancePct": 0.5,
                "requireLive": False, "continueGaps": bool(first.get("continue_gaps"))}

    def projection(self) -> dict[str, Any] | None:
        if self.device_problem():
            return self.refuse(self.device_problem())
        p = self.load("04_projection.json")
        return {"workload": p.get("target_workload") or p["workload"], "provenance": "archive",
                "bound": "compute" if text(p["bound"]).startswith("compute") else "memory",
                "bytesRead": p["min_read_bytes"], "bytesWritten": p["min_write_bytes"], "flops": p.get("flops") or 0,
                "bandwidthGBs": p["bw_gbps"], "peakGflops": p.get("peak_gflops") or 0, "latencyUs": p["latency_us"],
                "tProjUs": p["t_proj_us"], "evidence": "04_projection.json: " + text(p.get("bw_source"))}

    def paired(self, name: str) -> dict[str, Any]:
        """The target workload of a runner file: the candidate and baseline medians and the larger batch spread."""
        w = next(w for w in self.load(name)["workloads"] if w["name"] == self.target)
        spread = max((max(w[s]["batches"]) - min(w[s]["batches"])) / w[s]["median"] * 100
                     for s in ("candidate", "baseline") if w.get(s, {}).get("batches"))
        return {"source": name, "candidateUs": w["candidate"]["median"], "baselineUs": w["baseline"]["median"],
                "spreadPct": round(spread, 4)}

    def checks(self, name: str) -> list[dict[str, Any]]:
        return [{"workload": c["name"], "correct": bool(c["correct"])} for c in self.load(name)["checked"]]

    def baseline(self) -> dict[str, Any] | None:
        base = self.public / "baseline" if self.public else None
        kernel = next((base / f for f in ("kernel.h", "kernel.py") if base and (base / f).is_file()), None)
        if kernel is None:
            return None
        metrics = self.load("iter0/step_metrics.json")
        counters = {}
        for group in ("memory", "instructions"):
            for k, v in (metrics.get(group) or {}).items():
                if number(v) is not None:
                    counters[f"{group}.{k}"] = number(v)
        case_md = self.public / "case.md"
        runner = next(n for n in ("runner_baseline_target.json", "runner_baseline.json") if self.exists(n))
        return {"kind": "sycl" if kernel.name == "kernel.h" else "triton", "kernelSha": self.sha(kernel),
                "baselineUs": self.paired(runner)["baselineUs"], "runner": runner,
                "report": (self.dir / "iter0" / "12_final_report.md").read_text(), "counters": counters,
                "caseNotes": case_md.read_text() if case_md.is_file() else text(self.case_id),
                "evidence": f"{runner} (baseline median), iter0/12_final_report.md, iter0/step_metrics.json",
                "provenance": "archive"}

    def design(self, it: int) -> dict[str, Any] | None:
        if not self.exists(f"iter{it}/13_design.json"):
            return None
        d = self.load(f"iter{it}/13_design.json")
        fam = d.get("family") or {}
        return {"verdict": "lever", "lever": text(fam.get("chosen") if isinstance(fam, dict) else fam) or text(d["design"])[:120],
                "theory": text(d.get("theory")) + "\n\nDesign: " + text(d.get("design")),
                "derivation": text(d.get("derivation")) + ("\n\nParameters: " + text(d["parameters"]) if d.get("parameters") else ""),
                "properties": [text(p.get("property") if isinstance(p, dict) else p) for p in d.get("design_properties") or []],
                "undetermined": [text(u) for u in d.get("undetermined") or []]}

    def build(self, it: int, cite: dict[str, str]) -> dict[str, Any] | None:
        if not self.exists(f"iter{it}/kernel.h"):
            return None
        gate = self.log.get(it, {}).get("asm_gate")
        if not isinstance(gate, dict):
            return self.refuse(f"iteration {it} has no asm_gate in the log")
        asm = gate.get("final") if filled(gate.get("final")) else {
            k: v for k, v in gate.items() if k not in ("build", "variants") and filled(v)}
        if not filled(asm):
            return self.refuse(f"iteration {it}'s asm_gate records no asm")
        variants = gate.get("variants") or []
        return {**cite, "kernelSha": self.sha(self.dir / f"iter{it}" / "kernel.h"), "asm": text(asm),
                "evidence": f"{text(gate.get('build'))}; {len(variants)} asm-gate variants: "
                            + "; ".join(f"{v.get('variant')}: {v.get('result')}" for v in variants),
                "designRevisions": [text(r) for r in self.log.get(it, {}).get("design_revisions") or []],
                "provenance": "archive"}

    @staticmethod
    def tiers(pred: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for group in ("hard", "spill"):
            for k, v in (pred.get(group) or {}).items():  # a per-kernel value is the tier name[kernel]
                for name, x in ({f"{k}[{a}]": b for a, b in v.items()} if isinstance(v, dict) else {k: v}).items():
                    if number(x) is not None:
                        out.append({"counter": name, "group": group, "low": number(x), "high": number(x)})
        for k, v in (pred.get("traffic") or {}).items():
            if k not in ("dram_read_bytes", "dram_write_bytes"):  # kbtorch judges these two; others are instruction
                pred = {**pred, "instruction": {k: v.get("point") if isinstance(v, dict) else v,
                                                **(pred.get("instruction") or {})}}
                continue
            if isinstance(v, dict) and number(v.get("lo")) is not None and number(v.get("hi")) is not None:
                out.append({"counter": k, "group": "traffic", "low": number(v["lo"]), "high": number(v["hi"]),
                            "point": number(v.get("point"))})
            elif number(v) is not None:
                out.append({"counter": k, "group": "traffic", "low": number(v), "high": number(v)})
        for k, v in (pred.get("instruction") or {}).items():  # point predictions, +-25 % (recorded, not judged)
            if not ("slots" in k or k.endswith("_bytes")):
                continue
            for name, x in ({f"{k}.{a}": b for a, b in v.items()} if isinstance(v, dict) else {k: v}).items():
                if number(x) is not None and name not in {t["counter"] for t in out}:
                    out.append({"counter": name, "group": "instruction", "low": 0.75 * number(x),
                                "high": 1.25 * number(x), "point": number(x)})
        return out

    def prediction(self, it: int) -> dict[str, Any] | None:
        if not self.exists(f"iter{it}/13_prediction.json"):
            return None
        if self.log.get(it, {}).get("blind") is not True:
            return self.refuse(f"iteration {it}'s prediction is not marked blind in the log")
        p = self.load(f"iter{it}/13_prediction.json")
        t = p["predicted"]["time_us"][self.target]
        return {"timeBasis": "compression-off" if "off" in text(t.get("basis")) else "compression-on",
                "lowUs": t["lo"], "highUs": t["hi"], "pointUs": t.get("point"), "tiers": self.tiers(p["predicted"]),
                "evidence": text(p.get("asm_facts")) or text(self.log.get(it, {}).get("asm_gate")),
                "rationale": text(p.get("derivation") or p.get("decision_path")
                                  or {k: t[k] for k in ("point_terms", "lo_assumes", "hi_assumes") if k in t})}

    def timing(self, it: int, cite: dict[str, str]) -> dict[str, Any] | None:
        if not (self.exists(f"runner_iter{it}.json") and self.exists(f"check_full_iter{it}.json")):
            return None
        runs = [{**self.paired(f"runner_iter{it}.json"), "basis": "compression-on"}]
        if self.exists(f"runner_iter{it}_nocomp.json"):  # compression changes the bytes: judged compression-off
            runs.append({**self.paired(f"runner_iter{it}_nocomp.json"), "basis": "compression-off"})
        full = self.load(f"check_full_iter{it}.json")
        return {**cite, "provenance": "archive", "runs": runs, "judgedBasis": runs[-1]["basis"],
                "checks": self.checks(f"check_full_iter{it}.json"),
                "fullCheck": f"check_full_iter{it}.json: {full.get('checked_sets')} sets, correct {full.get('correct')}",
                "fixAttempts": len(self.log.get(it, {}).get("attempts") or []),
                "evidence": " + ".join(r["source"] for r in runs) + ": paired candidate and baseline medians"}

    def diagnosis(self, it: int, cite: dict[str, str]) -> dict[str, Any] | None:
        e, mapping = self.log.get(it), f"iter{it}/11_asm_source_mapping.json"
        if not e or not e.get("measured") or not self.exists(mapping):
            return None
        counters: dict[str, float] = {}
        for group in ("hard", "spill", "traffic"):
            for k, v in (e["measured"].get(group) or {}).items():
                for name, x in ({f"{k}[{a}]": b for a, b in v.items()} if isinstance(v, dict) else {k: v}).items():
                    if number(x) is not None:
                        counters[name] = number(x)
        for k, v in (e["measured"].get("instruction") or {}).items():
            if isinstance(v, dict) and number(v.get("measured")) is not None:
                counters[k] = number(v["measured"])
        dac = self.load(mapping).get("design_asm_check") or []
        asm = [{"property": text(x.get("property")), "present": x.get("present") is not False,
                "cause": text(x.get("cause")),
                "affectsPrediction": x.get("affects_prediction", True) not in (False, None, "", "none"),
                "noEffectEvidence": text(x.get("no_effect_evidence")), "evidence": text(x.get("evidence"))}
               for x in dac]
        return {**cite, "provenance": "archive", "counters": counters, "designAsm": asm,
                "evidence": f"iter{it}/06-10 (Steps 6-11 counters), {mapping} design_asm_check"}

    def review(self, it: int) -> dict[str, Any]:
        h = (self.log.get(it) or {}).get("hypothesis")
        hyp, ev = (text(h.get("text")), h.get("evidence")) if isinstance(h, dict) else (text(h), None)
        ev = [text(x) for x in (ev if isinstance(ev, list) else [ev] if ev else [])]
        if hyp and ev:
            return {"decision": "continue", "hypothesis": hyp, "evidence": ev, "provenance": "archive"}
        return {"decision": "stop", "hypothesis": hyp, "evidence": ev, "provenance": "archive"}

    def verify_line(self) -> str:
        """The `steps verify` line the run recorded; the archive code is not run again."""
        for name in ("agent_report.md", "12_final_report.md"):
            if self.exists(name) and VERIFY_OK in (self.dir / name).read_text():
                return f"{VERIFY_OK}\n(`steps verify`, recorded in {name}; the tree is re-hashed by the replay)"
        return ""

    def delivered_iteration(self, sha: str) -> int | None:
        """The iteration whose iterN/kernel.h is the cited kernel (0: the public baseline), else None."""
        for it in sorted(self.log, reverse=True):  # the last version with these bytes
            if self.exists(f"iter{it}/kernel.h") and self.sha(self.dir / f"iter{it}" / "kernel.h") == sha:
                return it
        base = self.public / "baseline" / "kernel.h" if self.public else None
        return 0 if base and base.is_file() and self.sha(base) == sha else None

    def final_problem(self, sha: str) -> str | None:
        """Re-derives on disk what `steps verify` checked: best/ and candidate/ are the same tree, its kernel.h is the
        cited (accepted) kernel and result.json's candidate, and a numbered scoring runner and full check belong to
        that iteration."""
        problem = self.device_problem()
        if problem:
            return problem
        if (self.result.get("candidate") or {}).get("sha256") != sha:
            return "result.json's candidate sha256 is not the kernel the Studio accepted"
        it = self.delivered_iteration(sha)
        if it is None:
            return "no iterN/kernel.h (nor the baseline) is the accepted kernel"
        best, cand = self.tree(self.dir / "best"), self.tree(self.dir / "candidate")
        if not best or best.get("kernel.h") != sha:
            return "best/kernel.h is missing or is not the accepted kernel"
        if cand != best:
            return "candidate/ and best/ are not the same source tree"
        source = self.dir / f"iter{it}" if it else self.public / "baseline"
        for rel, h in best.items():
            if not (source / rel).is_file() or self.sha(source / rel) != h:
                return f"best/{rel} is not {source.name}/{rel} of the accepted version"
        src = self.result.get("sources") or {}
        for key, pattern in (("runner", r"runner_iter(\d+)(?:_\w+)?\.json"), ("full_check", r"check_full_iter(\d+)\.json")):
            if not text(src.get(key)):
                return f"result.json names no sources.{key}"
            m = re.fullmatch(pattern, src[key])
            if m and int(m.group(1)) != it:
                return f"sources.{key} {src[key]} is not of the accepted iteration {it}"
        return None

    def final(self, cite: dict[str, str]) -> dict[str, Any] | None:
        verify = self.verify_line()
        if not verify:
            return self.refuse(f"no recorded `steps verify` line {VERIFY_OK!r}")
        sha = cite.get("kernelSha", "")
        if not sha:  # nothing is delivered (a Triton baseline and no accepted version)
            if (self.result.get("candidate") or {}).get("sha256") or self.tree(self.dir / "best"):
                return self.refuse("the Studio delivers nothing but the archive has a delivered tree")
            return {"kernelSha": "", "delivered": False, "provenance": "archive", "runner": "", "fullCheck": "",
                    "baselineUs": None, "candidateUs": None, "spreadPct": 0, "checks": [], "verify": verify}
        problem = self.final_problem(sha)
        if problem:
            return self.refuse(problem)
        src = self.result["sources"]
        run = self.paired(src["runner"])
        return {"kernelSha": sha, "delivered": True, "provenance": "archive", "runner": src["runner"],
                "fullCheck": src["full_check"], "baselineUs": run["baselineUs"], "candidateUs": run["candidateUs"],
                "spreadPct": run["spreadPct"], "checks": self.checks(src["full_check"]), "verify": verify}

    def answers(self) -> Callable[[dict[str, Any]], Any]:
        def answer(w: dict[str, Any]) -> Any:
            node, it, cite = w["node"], w["round"], cited(w["prompt"])
            try:
                return reply(node, it, cite)
            except (OSError, KeyError, StopIteration, ValueError, TypeError) as exc:
                print(f"  {node}: the archive has no usable record ({type(exc).__name__}: {exc})")
                return None

        def reply(node: str, it: int, cite: dict[str, str]) -> Any:
            return {"Projection": lambda: self.projection(), "Baseline": lambda: self.baseline(),
                    "Design": lambda: self.design(it), "Build": lambda: self.build(it, cite),
                    "Predict": lambda: self.prediction(it), "Timing": lambda: self.timing(it, cite),
                    "Rediagnose": lambda: self.diagnosis(it, cite), "Review": lambda: self.review(it),
                    "Final": lambda: self.final(cite)}[node]()
        return answer


def machine_case(args: Any, authors: str) -> dict[str, Any]:
    """The KbCase of a machine launch. Its workloads are --workloads (comma-separated) or, when not given, every
    workload `kbtorch.profile list` lists on the machine; its target is --workload or, when not given, the last
    measured one listed: the machine's probe resolves them, so only the checkout on the machine is needed."""
    workloads = [w.strip() for w in (args.workloads or "").split(",") if w.strip()]
    if args.workload and workloads and args.workload not in workloads:
        raise SystemExit(f"--workload {args.workload} is not one of --workloads {workloads}")
    return {"caseId": args.case, "workload": args.workload or "", "workloads": workloads,
            "budget": max(1, min(5, args.budget)), "goalRatio": R_GOAL, "tolerancePct": 0.5,
            "requireLive": authors in ("live-agent", "handoff"), "continueGaps": bool(args.continue_gaps)}


def run_report(api: Any, rid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    r = api.run(rid)
    out = r.get("outputs") or {}
    return r, (out.get("outputs", out) or {}).get("report") or {}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--db", help="a store file used in this process (created if missing)")
    where.add_argument("--server", metavar="URL", help="a running WAW server ('auto': the configured one)")
    p.add_argument("--store", help="the store name under <state>/agent-studio (with --server: required)")
    p.add_argument("--project", help="the new project's name")
    how = p.add_mutually_exclusive_group()
    how.add_argument("--live", metavar="PROVIDER[:MODEL]", help="pin the host's agent CLI for Design and Predict")
    how.add_argument("--handoffs", action="store_true", help="Design and Predict as handoffs answered outside the Studio")
    how.add_argument("--demo", action="store_true", help="run once on the bundled fixture evidence (labelled fixture)")
    how.add_argument("--replay", metavar="RUN_DIR", help="run once, answering every handoff from a finished kbtorch "
                                                         "loop directory (labelled archive, never live)")
    p.add_argument("--public", metavar="KBTORCH", default=str(Path.home() / "project" / "kernelbench-torch"),
                   help="with --replay: the kbtorch checkout holding cases/<case>/public (the baseline kernel, case.md)")
    m = p.add_argument_group("machine mode (with --server)")
    m.add_argument("--machine", metavar="NAME", help="build the machine project and assign it to this WAW Machine")
    m.add_argument("--env-script", default="", help="the shell script sourced before every command on the machine")
    m.add_argument("--work-dir", default="", help="the folder under which each run gets its own folder <run> on the "
                                                  "machine (default: <the machine's work dir>/studio)")
    m.add_argument("--timeout", type=int, default=1800, help="the limit of one command on the machine, seconds")
    m.add_argument("--repo", help="the kbtorch checkout on the machine (absolute)")
    m.add_argument("--case", help="the kbtorch case id, e.g. add-constant-001")
    m.add_argument("--workload", help="the target workload (default: the last measured one `kbtorch.profile list` "
                                      "lists on the machine)")
    m.add_argument("--workloads", help="the case's workloads, comma-separated (default: every one `kbtorch.profile "
                                       "list` lists on the machine)")
    m.add_argument("--budget", type=int, default=3, help="iterations (1-5)")
    m.add_argument("--continue-gaps", action="store_true", help="a model or prediction gap goes to the gap review")
    m.add_argument("--launch", action="store_true", help="launch one run and follow it until it ends or waits")
    m.add_argument("--follow-seconds", type=float, default=6 * 3600, help="with --launch: how long to follow it")
    args = p.parse_args(argv)
    if args.server and not args.store:
        p.error("--server needs --store")
    if args.machine:
        if not args.server:
            p.error("--machine needs --server: machine commands run only from the running server")
        if args.demo or args.replay:
            p.error("--machine measures on the machine: not with --demo or --replay")
        if args.launch and not (args.repo and args.case):
            p.error("--launch with --machine needs --repo and --case")
    archive = Archive(Path(args.replay), Path(args.public)) if args.replay else None
    name = args.project or (f"KernelBench B580 replay {archive.case_id}" if archive
                            else f"KernelBench B580 on {args.machine}" if args.machine else "KernelBench B580")
    api = Remote(args.server, args.store) if args.server else Local(Path(args.db).resolve())
    made = build(api, name, args.live, "archive" if archive else "handoff" if args.handoffs else None,
                 machine=bool(args.machine))
    if args.machine:
        made["assignment"] = api.assign(made["definition"], {"machine": args.machine, "envScript": args.env_script,
                                                             "workDir": args.work_dir,
                                                             "timeoutSeconds": args.timeout})["assignment"]
    print(json.dumps(made, indent=1))
    if args.machine and args.launch:
        case = machine_case(args, made["authors"])
        rid = api.launch(made["workflow"], {"case": api.input("case", "KbCase", case),
                                            "repo": api.input("repo", "Text", args.repo)})
        print(f"run {rid} on {args.machine} ({case['caseId']} {case['workload']}); it stops at the first handoff:")
        r = drive(api, rid, lambda w: None, limit=args.follow_seconds)
        r, rep = run_report(api, rid)
        print(json.dumps({"status": r["status"], "exitReason": r.get("exitReason"), "error": r.get("error"),
                          "machineCalls": len(api.machine_calls(rid)),
                          "report": {k: v for k, v in rep.items() if k != "attempts"}}, indent=1))
        return 0 if r["status"] in ("completed", "partial", "waiting", "running") else 1
    if args.demo or archive:
        fixture = json.loads(FIXTURE.read_text()) if args.demo else None
        case = fixture["case"] if fixture else archive.case()
        rid = api.launch(made["workflow"], {"case": api.input("case", "KbCase", case)})
        print(f"run {rid} ({'fixture evidence' if fixture else 'archive replay of ' + str(archive.dir)}):")
        r = drive(api, rid, fixture_answers(fixture) if fixture else archive.answers())
        r, rep = run_report(api, rid)
        print(json.dumps({"status": r["status"], "exitReason": r.get("exitReason"),
                          "report": {k: v for k, v in rep.items() if k != "attempts"}}, indent=1))
        return 0 if r["status"] in ("completed", "partial") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
