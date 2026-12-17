#!/usr/bin/env python3
"""Build the KernelBench B580 optimization project in an Agent Studio store, through the ordinary authoring
operations (install the `kbench` pack, create a project, freeze Skills, Models, Agents and two workflows), and
optionally run it once on the bundled fixture evidence.

    .venv/bin/python scripts/kbench_studio.py --db /tmp/opencode/kbench/studio.sqlite3 --demo
    .venv/bin/python scripts/kbench_studio.py --server auto --store kbench [--live opencode[:model]]

`--db FILE` works on the store file in this process: use it only for a store no running server has open (a fresh
sandbox file is always safe). `--server URL` (`auto`: the configured server) goes through the
running server's routes instead; the access token is read from the settings and never printed.

The project ("KernelBench B580" by default) holds:
- the Design and Predict Agents, each with its Skill and Model. By default the Model is the deterministic expression
  provider and the Skill's front matter computes a dry-run design / prediction (no model is called); `--live
  PROVIDER[:MODEL]` pins the host's agent CLI instead (`provider.host-cli@1`, needs `[workflows] live_models`).
- "KernelBench iteration loop" (Loop of at most 3 iterations: design, seal, blind prediction, seal, build handoff,
  timing handoff, re-diagnosis handoff, compare and accept, stop rules) and "KernelBench B580 optimize" (open the
  case, projection handoff, projection gate, the loop, report), the one to launch with a `case` input of type KbCase.

Every measurement enters a run only as a handoff reply. `--demo` answers every handoff from
`tests/fixtures/studio/kbench-fixture.json`, whose records are labelled `provenance: fixture`; the report then says
`live: false`. Nothing here produces or presents a B580 measurement.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "studio" / "kbench-fixture.json"
PACKS = ["kbench"]
LOOP_LIMIT = 3  # the kbtorch-optimize-case budget: at most 3 iterations (a case may ask for fewer)
TIMEOUT_EXIT = "handoff_timeout"
DESIGN_EXITS = ("goal_at_baseline", "unremovable_gap", "knowledge_gap", "theory_gap")
TERMINAL = ("completed", "partial", "blocked", "failed", "cancelled")
STOPS = ("goal", "budget", "correctness", "implementation_gap", "model_gap", "prediction_gap")

DESIGN_IFACE = {"inputs": {"case": "KbCase", "projection": "KbProjection", "state": "KbState"},
                "outputs": {"design": "KbDesign"}, "outcomes": {"done": ["design"]}}
PREDICT_IFACE = {"inputs": {"case": "KbCase", "projection": "KbProjection", "state": "KbState",
                            "design": "KbSealedDesign"},
                 "outputs": {"prediction": "KbPrediction"}, "outcomes": {"done": ["prediction"]}}

DESIGN_BODY = """# KernelBench design (one iteration, Step 13 theory)

You design the next version of one kbtorch case's SYCL kernel for the Intel Arc B580. You see the case, the Step 4
projection (t_proj = L + bytes / BW, L = 0.70 us; read BW 453 GB/s, 1:1 copy 400 GB/s) and the loop state: the best
accepted version (bestUs, bestRatio R = t_proj / time, bestKernel), and every earlier attempt with its sealed design,
prediction, measurement, comparison and outcome. Read all earlier attempts first.

Answer with one `design`:
- `verdict: lever` - one lever that removes a named part of the gap between the best time and t_proj. `lever` names
  it, `theory` gives the derivation (which bytes, launches or stalls it removes, and why), and `properties` lists
  every property the generated asm must show for the theory to hold (message widths, block loads, the number of
  kernels, the synchronisation structure). The re-diagnosis checks each one.
- `verdict: no-lever` - no lever larger than the time tolerance exists (at the baseline with R >= the goal this ends
  the run with `goal`, the baseline delivered).
- `verdict: unremovable` - the theory shows why no design removes the remaining gap (only below the goal).
- `verdict: no-theory` - the measurements so far cannot be explained.

You write no code and you never see a timing of the version you design: the design is sealed before the build.
"""

PREDICT_BODY = """# KernelBench blind prediction

You predict, before the kernel exists, what the sealed design will measure on the B580 target workload. You see the
case, the projection, the loop state and the sealed design, never a timing of this version.

Answer with one `prediction`: `lowUs` and `highUs`, the time range the design implies (lowUs >= t_proj unless the
theory says otherwise); `tiers`, one {counter, low, high} range per Steps 6-11 counter the theory moves (DRAM read and
write bytes, L3 lines, kernel count, ...); and the `rationale` deriving each number from the design and the projection.
A measurement outside the range ends the run with `prediction-gap`, a counter outside its tier with `model-gap`.
"""

DESIGN_DRY = """---
name: {name}
description: Dry run - a deterministic design per iteration, no model is called.
parameters: [case, projection, state]
outputs:
  design:
    verdict: "'lever'"
    lever: "concat('dry-run lever ', state.iteration + 1)"
    theory: "concat('dry run: no theory; the gap to t_proj is ', state.bestUs - state.tProjUs, ' us')"
    properties: "['dry-run property']"
---
"""

PREDICT_DRY = """---
name: {name}
description: Dry run - a deterministic prediction between t_proj and the best time, no model is called.
parameters: [case, projection, state, design]
outputs:
  prediction:
    lowUs: "state.tProjUs"
    highUs: "state.bestUs"
    tiers: "[{{counter: 'dram_bytes', low: projection.bytesRead + projection.bytesWritten, high: 1.05 * (projection.bytesRead + projection.bytesWritten)}}]"
    rationale: "'dry run: the range between t_proj and the best accepted time, DRAM bytes at the projection'"
---
"""

LIVE = """---
name: {name}
description: {description}
---
"""


def skill_text(role: str, live: bool) -> str:
    name, body = {"design": ("kbench-design", DESIGN_BODY), "predict": ("kbench-predict", PREDICT_BODY)}[role]
    if live:
        desc = {"design": "Designs the next kernel version of a kbtorch case on the B580 (one lever, sealed).",
                "predict": "Predicts blind the time range and counter tiers of a sealed design."}[role]
        return LIVE.format(name=name, description=desc) + body
    return (DESIGN_DRY if role == "design" else PREDICT_DRY).format(name=name + "-dry-run") + body


# ====================================================================== the two workflows
def loop_graph(design_rev: str, predict_rev: str) -> dict[str, Any]:
    """The iteration loop: one Loop (at most 3 iterations; the case budget stops it earlier) followed by End."""
    def agent(rev, ins, outs, nxt):
        return {"kind": "agent", "handler": f"agent.{rev}", "in": ins, "out": outs, "next": {"done": {"node": nxt}}}

    def task(ref, ins, outs, nxt):
        return {"kind": "task", "handler": ref, "in": ins, "out": outs, "next": nxt}

    def wait(ref, ins, outs, ok, nxt):
        return {"kind": "wait", "handler": ref, "in": ins, "out": outs,
                "next": {ok: {"node": nxt}, "timeout": {"exit": TIMEOUT_EXIT}}}

    T = lambda t: {"type": t}  # noqa: E731
    body = {
        "Design": agent(design_rev, {"case": "case", "projection": "projection", "state": "cur"},
                        {"design": "design"}, "SealDesign"),
        "SealDesign": task("kbench.seal-design@1", {"case": "case", "state": "cur", "design": "design", "round": "round"},
                           {"sealed": "sealedDesign", "closed": "closed"},
                           {"sealed": {"node": "Predict"}, **{k: {"exit": k} for k in DESIGN_EXITS}}),
        "Predict": agent(predict_rev, {"case": "case", "projection": "projection", "state": "cur",
                                       "design": "sealedDesign"}, {"prediction": "prediction"}, "SealPrediction"),
        "SealPrediction": task("kbench.seal-prediction@1",
                               {"case": "case", "design": "sealedDesign", "prediction": "prediction"},
                               {"sealed": "sealedPrediction", "ask": "buildAsk"}, {"sealed": {"node": "Build"}}),
        "Build": wait("kbench.build@1", {"ask": "buildAsk", "case": "case", "prediction": "sealedPrediction"},
                      {"build": "build", "timingAsk": "timingAsk"}, "built", "Timing"),
        "Timing": wait("kbench.timing@1", {"ask": "timingAsk", "case": "case", "prediction": "sealedPrediction",
                                           "build": "build"},
                       {"timing": "timing", "diagnosisAsk": "diagnosisAsk"}, "timed", "Rediagnose"),
        "Rediagnose": wait("kbench.diagnosis@1", {"ask": "diagnosisAsk", "case": "case", "design": "sealedDesign",
                                                  "prediction": "sealedPrediction", "build": "build"},
                           {"diagnosis": "diagnosis"}, "diagnosed", "Compare"),
        "Compare": task("kbench.compare@1", {"case": "case", "state": "cur", "design": "sealedDesign",
                                             "prediction": "sealedPrediction", "build": "build", "timing": "timing",
                                             "diagnosis": "diagnosis"},
                        {"attempt": "attempt"}, {"done": {"node": "Decide"}}),
        "Decide": task("kbench.decide@1", {"case": "case", "state": "cur", "attempt": "attempt"}, {"state": "nxt"},
                       {"repeat": {"repeat": "Design"}, **{k: {"exit": k} for k in STOPS}}),
    }
    publish = {**{k: {"state": "closed"} for k in DESIGN_EXITS}, **{k: {"state": "nxt"} for k in STOPS},
               "budget_exhausted": {"state": "nxt"}, TIMEOUT_EXIT: {"state": "cur"}}
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Iterate", "returns": ["completed"],
        "data": {"case": {"type": "KbCase", "input": "case"}, "projection": {"type": "KbProjection", "input": "projection"},
                 "state": {"type": "KbState", "input": "state"},
                 "finalState": T("KbState"), "why": T("ExitReason"), "outState": T("KbState"), "outReason": T("ExitReason")},
        "nodes": {
            "Iterate": {
                "kind": "loop", "entry": "Design", "maxIterations": LOOP_LIMIT, "iteration": "round",
                "slots": {"state": {"initial": "state", "current": "cur", "feedback": {"Design": "nxt"}}},
                "data": {"round": T("Iteration"), "cur": T("KbState"), "design": T("KbDesign"),
                         "sealedDesign": T("KbSealedDesign"), "closed": T("KbState"), "prediction": T("KbPrediction"),
                         "sealedPrediction": T("KbSealedPrediction"), "buildAsk": T("Text"), "build": T("KbBuild"),
                         "timingAsk": T("Text"), "timing": T("KbTiming"), "diagnosisAsk": T("Text"),
                         "diagnosis": T("KbDiagnosis"), "attempt": T("KbAttempt"), "nxt": T("KbState")},
                "nodes": body,
                "publish": publish,
                "out": {"state": "finalState", "reason": "why"},
                "next": {k: "End" for k in publish}},
            "End": {"kind": "end", "handler": "core.project@1", "in": {"state": "finalState", "reason": "why"},
                    "out": {"state": "outState", "reason": "outReason"}},
        }}


def root_graph(loop: dict[str, Any]) -> dict[str, Any]:
    """The workflow to launch: open the case, the projection handoff and gate, the iteration loop, the report."""
    T = lambda t: {"type": t}  # noqa: E731
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Open", "returns": ["completed", "partial"],
        "data": {"case": {"type": "KbCase", "input": "case"}, "ask": T("Text"), "projection": T("KbProjection"),
                 "start": T("KbState"), "finalState": T("KbState"), "why": T("ExitReason"), "report": T("KbReport"),
                 "unanswered": T("Text")},
        "nodes": {
            "Open": {"kind": "task", "handler": "kbench.open@1", "in": {"case": "case"}, "out": {"ask": "ask"},
                     "next": {"done": {"node": "Projection"}}},
            "Projection": {"kind": "wait", "handler": "kbench.projection@1", "in": {"ask": "ask", "case": "case"},
                           "out": {"projection": "projection"},
                           "next": {"projected": {"node": "Project"}, "timeout": {"node": "Unanswered"}}},
            "Project": {"kind": "task", "handler": "kbench.project@1", "in": {"case": "case", "projection": "projection"},
                        "out": {"state": "start"}, "next": {"done": {"node": "Optimize"}}},
            "Optimize": {"kind": "workflowAgent", "workflow": {"id": loop["definition"], "revision": loop["number"]},
                         "in": {"case": "case", "projection": "projection", "state": "start"},
                         "out": {"state": "finalState", "reason": "why"}, "next": {"completed": {"node": "Report"}}},
            "Report": {"kind": "end", "handler": "kbench.report@1",
                       "in": {"case": "case", "projection": "projection", "state": "finalState", "reason": "why"},
                       "out": {"report": "report"}},
            "Unanswered": {"kind": "task", "handler": "kbench.unanswered@1", "in": {"ask": "ask"}, "out": {"ask": "unanswered"},
                           "next": {}},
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
        try:
            with self.opener.open(req, timeout=120) as resp:
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"{method} {path}: {exc.code} {exc.read()[:1500].decode(errors='replace')}")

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


# ====================================================================== building and the fixture demo
def build(api: Any, name: str = "KernelBench B580", live: str | None = None) -> dict[str, Any]:
    """Install the pack, create the project and freeze every component; the revisions it made."""
    api.install(PACKS)
    project = api.new_project(name)
    if live:
        provider_, _, model = live.partition(":")
        model_body = {"provider": "provider.host-cli@1", "settings": {"provider": provider_, "model": model}}
    else:
        model_body = {"provider": "provider.expr@1", "settings": {}}
    out: dict[str, Any] = {"project": project, "live": bool(live)}
    agents = {}
    for role, title, iface in (("design", "Design", DESIGN_IFACE), ("predict", "Predict", PREDICT_IFACE)):
        text = skill_text(role, bool(live))
        root = next(line[5:].strip() for line in text.splitlines() if line.startswith("name:"))
        sk = api.component("skill", f"KernelBench {title} skill", {"root": root, "files": {"SKILL.md": {"text": text}}})
        mo = api.component("model", f"KernelBench {title} model", model_body)
        ag = api.component("agent", f"KernelBench {title}", {
            "interface": iface, "model": mo["revision"], "skill": sk["revision"], "tools": [], "policy": None,
            "instructions": f"You are the {title.lower()} step of the kbtorch-optimize-case loop on the Intel Arc B580."})
        agents[role] = ag["revision"]
    loop = api.component("workflow", "KernelBench iteration loop", loop_graph(agents["design"], agents["predict"]))
    root = api.component("workflow", "KernelBench B580 optimize", root_graph(loop))
    out.update(agents=agents, loop=loop["revision"], workflow=root["revision"])
    return out


CITE = re.compile(r"\b(designDigest|predictionDigest|kernelSha)=(\S+?)(?=\.?(?:\s|$))")


def cited(prompt: str) -> dict[str, str]:
    """The values a handoff request asks the reply to cite (`name=value` in the request)."""
    return dict(CITE.findall(prompt or ""))


def answer_all(api: Any, rid: str, fixture: dict[str, Any], log=print) -> dict[str, Any]:
    """Answer each open handoff from the fixture, filling the cited digests and sha, until the run ends."""
    nodes = {"Projection": "projection", "Build": "build", "Timing": "timing", "Rediagnose": "diagnosis"}
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        r = api.run(rid)
        if r["status"] in TERMINAL:
            return r
        ws = api.waits(rid)
        if not ws:  # a server still running the next node
            time.sleep(0.2)
            continue
        w = ws[0]
        what = nodes[w["node"]]
        if what == "projection":
            value = dict(fixture["projection"])
        else:
            value = {**fixture["iterations"][w["round"] - 1][what], **cited(w["prompt"])}
        state = api.reply(rid, w, value)
        where = f"iteration {w['round']}" if w["round"] else "before the loop"
        log(f"  {w['node']} ({where}): {state}")
        if state != "won":
            raise SystemExit(f"the fixture reply to {w['node']} was {state}")
    raise SystemExit("the run did not end within 300 s")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--db", help="a store file used in this process (created if missing)")
    where.add_argument("--server", metavar="URL", help="a running WAW server ('auto': the configured one)")
    p.add_argument("--store", help="the store name under <state>/agent-studio (with --server: required)")
    p.add_argument("--project", default="KernelBench B580", help="the new project's name")
    p.add_argument("--live", metavar="PROVIDER[:MODEL]", help="pin the host's agent CLI for Design and Predict")
    p.add_argument("--demo", action="store_true", help="run once on the bundled fixture evidence (labelled fixture)")
    args = p.parse_args(argv)
    if args.server and not args.store:
        p.error("--server needs --store")
    if args.demo and args.live:
        p.error("--demo answers with fixture evidence; it runs the dry-run Agents, not --live")
    api = Remote(args.server, args.store) if args.server else Local(Path(args.db).resolve())
    made = build(api, args.project, args.live)
    print(json.dumps(made, indent=1))
    if args.demo:
        fixture = json.loads(FIXTURE.read_text())
        rid = api.launch(made["workflow"], {"case": api.input("case", "KbCase", fixture["case"])})
        print(f"demo run {rid} (fixture evidence):")
        r = answer_all(api, rid, fixture)
        out = r.get("outputs") or {}
        rep = (out.get("outputs", out) or {}).get("report") or {}
        print(json.dumps({"status": r["status"], "exitReason": r.get("exitReason"),
                          "report": {k: v for k, v in rep.items() if k != "attempts"}}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
