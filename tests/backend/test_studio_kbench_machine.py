"""A workflow assigned to a machine (`studio.machine`): the assignment routes, the launch freezing it, and the kbench
machine project (`scripts/kbench_studio.py --machine`) run end to end on a Machine reached over SSH (tests/fakes/
fake-ssh runs the commands here) against a fake kbtorch checkout. Nothing is measured on the server: a run without
a machine, or with an unreachable one, stops blocked; every command is in the run's machine trace."""
import asyncio
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from backend.app.config import DevHost
from backend.app.studio import machine as smachine
from backend.app.studio.impls import kbench, kbench_machine

from conftest import FAKES
from test_machines import make_dev

ROOT = Path(__file__).resolve().parents[2]
S = "/api/v1/studio"
CASE = "add-constant-001"
WORKLOADS = ["i32_1M", "i32_4M", "i32_16M", "i32_1025"]
BYTES = 67108864


def tool():
    spec = importlib.util.spec_from_file_location("kbench_studio", ROOT / "scripts" / "kbench_studio.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


kb = tool()

# ------------------------------------------------------------------------------------------- the fake kbtorch
TORCH = '__version__ = "2.10.0+xpu"\n\n\nclass xpu:\n    @staticmethod\n    def get_device_name(i=0):\n' \
        '        return "Intel(R) Arc(TM) B580 Graphics"\n'

PROFILE = r'''
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
def opt(k, d=None):
    return a[a.index(k) + 1] if k in a else d
cmd = a[0]
cache = Path(os.environ["KBTORCH_CACHE"])
if cmd == "list" and (cache / "LIST").exists():  # another case's listing (as kbtorch prints it)
    print((cache / "LIST").read_text(), end="")
elif cmd == "list":
    print("workload measured sets bytes/call")
    for w in %(workloads)r:
        print(w, True, 3, 134217728 if w == "i32_16M" else 8000)
elif cmd == "device-bw":
    (cache / "device_bw.json").write_text(json.dumps({"device": "B580", "bw": 401.0, "measured": True}))
    print("measured the device-bw table")
elif cmd == "t-mem":
    slow = Path(os.environ["KBTORCH_CACHE"]) / "SLOW"
    if slow.exists():
        import time
        time.sleep(float(slow.read_text()))
    r, w = float(opt("--read-bytes")), float(opt("--write-bytes"))
    print("t-mem from the cached table")
    print(json.dumps({"bw_gbps": 400.8, "latency_us": 0.52, "t_mem_us": 0.52 + (r + w) / 400.8e3,
                      "device": "Intel(R) Arc(TM) B580 Graphics"}))
elif cmd == "run":
    k = Path(a[1]) / "public" / "candidate" / "kernel.h"
    if "NOCOMPILE" in k.read_text():
        print("error: kernel.h:1: expected ';'", file=sys.stderr)
        sys.exit(1)
    assert os.environ.get("DumpZEBin") == "1"
    Path("dumped_zebin_module_1.elf").write_bytes(b"ELF add_constant_001_candidate")
    Path("dumped_zebin_module_2.elf").write_bytes(b"ELF torch")
elif cmd == "collect":
    if (cache / "COLLECT_FAIL").exists():
        print("unitrace: cannot open the GPU metrics: permission denied (dev.i915.perf_stream_paranoid)",
              file=sys.stderr)
        sys.exit(3)
    out = Path(opt("--out")); out.mkdir(parents=True, exist_ok=True)
    side = opt("--side")
    (out / "collect.log").write_text("collected %%s\n" %% side)
    (out / "collect.json").write_text(json.dumps({"missing": {"stall": "--no-stall"}}))
    (out / "09_memory_load_store.json").write_text(json.dumps(
        {"measured_read_bytes": %(bytes)d, "measured_write_bytes": %(bytes)d,
         "compression_off": {"measured_read_bytes": %(bytes)d, "measured_write_bytes": %(bytes)d}}))
    (out / "06_kernel_profiler_parser.json").write_text(json.dumps({"per_kernel": [
        {"kernel": "add_constant_001_" + side, "grf": 128, "private_bytes_per_thread": 0, "spill_bytes_per_thread": 0},
        {"kernel": "at::fill", "torch_kernel": True}]}))
''' % {"workloads": WORKLOADS, "bytes": BYTES}

RUNNER = r'''
import json, sys
from pathlib import Path
a = sys.argv[1:]
def opt(k, d=None):
    return a[a.index(k) + 1] if k in a else d
k = (Path(a[0]) / "public" / "candidate" / "kernel.h").read_text()
out = {"correct": "WRONG" not in k}
if "--check-only" in a:
    out["checked"] = [{"name": w, "correct": out["correct"], "sets": 3} for w in %(workloads)r]
    out["checked_sets"] = 3 * len(out["checked"])
else:
    c = 345.0 if "FAST" in k else 400.0
    out["workloads"] = [{"name": opt("--workload"), "candidate": {"median": c, "batches": [c, c * 1.002], "n_sets": 3},
                         "baseline": {"median": 400.0, "batches": [400.0, 400.8], "n_sets": 3}}]
Path(opt("--json")).write_text(json.dumps(out))
print("runner done")
sys.exit(0 if out["correct"] else 1)
''' % {"workloads": WORKLOADS}

STEPS = "def asm_lines(t):\n    return t.splitlines()\n\n\ndef census(lines):\n    return {'send': sum('send' in x for x in lines)}\n"
OCLOC = """#!/bin/sh
while [ $# -gt 0 ]; do case "$1" in -dump) d="$2"; shift;; esac; shift; done
mkdir -p "$d" && printf 'send.ugm (16) r10 r20\\nadd (16) r12 r10 7\\n' > "$d/.text.add_constant_001_candidate.asm"
"""


@pytest.fixture
def box(tmp_path):
    """A machine folder: the kbtorch checkout `repo`, the env script and the machine's work dir."""
    repo, bin_, cache = tmp_path / "box" / "kbtorch", tmp_path / "box" / "bin", tmp_path / "box" / "cache"
    pub = repo / "cases" / CASE / "public"
    (pub / "baseline").mkdir(parents=True)
    (pub / "adapter.py").write_text("# the case adapter\n")
    (pub / "case.md").write_text("# Add a constant\n\n| Workload | n | src_offset | Measured |\n|---|---|---|:-:|\n"
                                 + "".join(f"| `{w}` | 1 | 0 | {'yes' if w != 'i32_1025' else 'correctness only'} |\n"
                                           for w in WORKLOADS))
    (pub / "baseline" / "kernel.h").write_text("// baseline add constant\n")
    for mod, text in (("torch/__init__.py", TORCH), ("kbtorch/__init__.py", ""), ("kbtorch/profile.py", PROFILE),
                      ("kbtorch/runner.py", RUNNER), ("kbtorch/steps.py", STEPS),
                      ("kbtorch/device.py", "def aot_device():\n    return 'bmg-g21'\n")):
        (repo / "src" / mod).parent.mkdir(parents=True, exist_ok=True)
        (repo / "src" / mod).write_text(text)
    bin_.mkdir()
    (bin_ / "python").symlink_to(sys.executable)
    for name, text in (("ocloc", OCLOC), ("unitrace", "#!/bin/sh\necho 'unitrace 2.3.0'\n")):
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    cache.mkdir()
    (cache / "device_bw.json").write_text(json.dumps({"device": "B580", "bw": 400.8}))
    env = tmp_path / "box" / "env.sh"
    env.write_text(f"export PATH={bin_}:$PATH\nexport KBTORCH_CACHE={cache}\nexport PYTHONPATH=/opt/torch-site\n")
    (tmp_path / "box" / "work").mkdir()
    return {"repo": str(repo), "env": str(env), "work": str(tmp_path / "box" / "work"), "pub": pub}


@pytest.fixture
def m_app(running_app, settings, tmp_path):
    settings.development = make_dev(tmp_path, [
        DevHost(name="arcs", ssh="me@arcs", work_dir=str(tmp_path / "box" / "work")),
        DevHost(name="down", ssh="me@unreachable", work_dir="/nowhere"),
        DevHost(name="jump", ssh="jump.example", kind="bastion")])

    async def start():
        return (await running_app(settings)).api
    return start


class Asgi(kb.Remote):
    """The builder's server client, on the test app (its calls run on the test's event loop)."""

    def __init__(self, api, loop, store="kb"):
        self.api, self.loop, self.store, self.n, self.project, self.csrf = api, loop, store, 0, None, ""

    def call(self, method, path, body=None, raw=False):
        url = S + (path if raw else f"/stores/{self.store}{path}")

        async def go():
            fn = getattr(self.api, method.lower())
            return await (fn(url) if method in ("GET", "DELETE") else fn(url, json=body))
        r = asyncio.run_coroutine_threadsafe(go(), self.loop).result(120)
        if r.status_code >= 400:
            raise AssertionError(f"{method} {path}: {r.status_code} {r.text[:1500]}")
        return r.json()


async def sync(fn, *a, **kw):
    return await asyncio.to_thread(fn, *a, **kw)


def case(budget=1):
    return {"caseId": CASE, "workload": "i32_16M", "workloads": WORKLOADS, "budget": budget, "goalRatio": 0.85,
            "tolerancePct": 0.5, "requireLive": False, "continueGaps": False}


async def made_project(api, box, handoffs=None, machine="arcs", env=None, work_dir=""):
    c = Asgi(api, asyncio.get_running_loop())
    made = await sync(kb.build, c, "KernelBench on arcs", None, handoffs, machine=True)
    if machine:
        made["assignment"] = (await sync(c.assign, made["definition"], {
            "machine": machine, "envScript": box["env"] if env is None else env, "workDir": work_dir,
            "timeoutSeconds": 120}))["assignment"]
    return c, made


async def launch(c, made, box, cs, **extra):
    ins = {"case": await sync(c.input, "case", "KbCase", cs), "repo": await sync(c.input, "repo", "Text", box["repo"])}
    body = {"project": c.project, "revision": made["workflow"], "inputs": ins, "mode": "normal",
            "requestId": c.key("run"), **extra}
    return (await sync(c.call, "POST", "/runs", body))["run"]


async def settle(c, rid, answer=lambda w: None, limit=120):
    return await sync(kb.drive, c, rid, answer, lambda *_: None, limit)


# ====================================================================== the assignment
async def test_assigning_a_workflow_to_a_machine(m_app, box):
    api = await m_app()
    c, made = await made_project(api, box, machine=None)
    d = made["definition"]
    assert (await sync(c.call, "GET", f"/definitions/{d}/machine"))["assignment"] is None
    for bad, code in (({"machine": "nobox"}, "machine_unknown"), ({"machine": "jump"}, "machine_unknown"),
                      ({"machine": "arcs", "envScript": "env.sh"}, None),
                      ({"machine": "arcs", "timeoutSeconds": 5}, None)):
        r = await api.put(f"{S}/stores/kb/definitions/{d}/machine", json=bad)
        assert r.status_code in (400, 409, 422), r.text
        if code:
            assert r.json()["error"]["code"] == code
    got = await sync(c.assign, d, {"machine": "arcs", "envScript": box["env"], "timeoutSeconds": 600})
    assert got["assignment"]["machine"] == "arcs" and got["assignment"]["timeoutSeconds"] == 600
    # an agent is not a workflow
    r = await api.put(f"{S}/stores/kb/definitions/{made['agents'].get('design', 'x')}/machine", json={"machine": "arcs"})
    assert r.status_code >= 400
    # the launch freezes it; a launch's own machine overrides it, null runs it here
    rid = await launch(c, made, box, case(), machine=None)
    r = await settle(c, rid)
    assert r["machine"] is None and r["status"] == "blocked" and "machine_required" in json.dumps(r["error"])
    assert (await sync(c.call, "DELETE", f"/definitions/{d}/machine"))["assignment"] is None
    rid = await launch(c, made, box, case())
    r = await settle(c, rid)
    assert r["status"] == "blocked" and "machine_required" in json.dumps(r["error"])
    assert (await sync(c.call, "GET", f"/runs/{rid}/machine")) == {"run": rid, "machine": None, "calls": []}


async def test_an_unreachable_machine_blocks_the_run_and_nothing_runs_here(m_app, box):
    api = await m_app()
    c, made = await made_project(api, box, machine="down")
    rid = await launch(c, made, box, case())
    r = await settle(c, rid)
    assert r["status"] == "blocked" and "machine_unavailable" in json.dumps(r["error"]), r
    assert r["machine"]["name"] == "down"
    assert not (Path(box["work"]) / "studio").exists()


# ====================================================================== the kbench machine run
async def test_the_machine_project_runs_end_to_end_on_the_machine(m_app, box):
    api = await m_app()
    c, made = await made_project(api, box)
    assert made["machine"] and set(made["agents"]) == {"bytes", "design", "implement", "predict", "asmcheck"}
    rid = await launch(c, made, box, case())
    r = await settle(c, rid)
    assert r["status"] in ("completed", "partial"), r.get("error")
    assert r["machine"] == {"name": "arcs", "envScript": box["env"], "workDir": "", "timeoutSeconds": 120}
    rep = (await sync(kb.run_report, c, rid))[1]
    assert rep["live"] is False  # dry-run authors: never live, though measured on the machine
    calls = (await sync(c.call, "GET", f"/runs/{rid}/machine"))["calls"]
    labels = [x["label"] for x in calls]
    for want in ("device", "workloads", "t-mem", "runner baseline", "collect baseline", "build iter1",
                 "full check iter1", "runner iter1 compression-off", "collect candidate", "full check final",
                 "runner final"):
        assert want in labels, (want, labels)
    guard = smachine.env_guard(box["env"])
    assert all(x["machine"] == "arcs" and x["command"].startswith(guard) for x in calls)
    assert all(x["rc"] == 0 for x in calls if x["label"] != "read check_full_iter1.json")
    # PYTHONPATH: the checkout's src first, the env script's after it
    assert "PYTHONPATH=" in next(x["command"] for x in calls if x["label"] == "t-mem")
    wd = Path(box["work"]) / "studio" / rid / f"kbench-{CASE}"
    p04 = json.loads((wd / "04_projection.json").read_text())
    assert p04["min_read_bytes"] == p04["min_write_bytes"] == 134217728 / 2 and p04["bw_gbps"] == 400.8
    for f in ("00_device.json", "runner_baseline.json", "iter0/09_memory_load_store.json", "iter1/kernel.h",
              "iter1/asm", "iter1/09_memory_load_store.json", "runner_iter1.json", "runner_iter1_nocomp.json",
              "check_full_iter1.json", "best/kernel.h", "runner_final.json", "check_full_final.json"):
        assert (wd / f).exists(), f
    assert not list((wd / "iter1" / "asm").rglob("*torch*"))
    assert "machine:arcs" in json.dumps(r["outputs"])


async def test_handoffs_carry_the_kernel_and_the_machine_measures_it(m_app, box):
    api = await m_app()
    c, made = await made_project(api, box, handoffs="handoff")
    (box["pub"] / "candidate").mkdir()
    (box["pub"] / "candidate" / "kernel.h").write_text("// the checkout's own candidate\n")
    rid = await launch(c, made, box, {**case(), "requireLive": True})
    sha = None

    def answer(w):
        nonlocal sha
        n = w["node"]
        cite = kb.cited(w["prompt"])
        if n == "Bytes":
            return {"workload": "i32_16M", "bound": "memory", "bytesRead": BYTES, "bytesWritten": BYTES, "flops": 0,
                    "peakGflops": 0, "evidence": "16M int32 read once and written once"}
        if n == "Design":
            return {"verdict": "lever", "lever": "vector loads", "theory": "one 16-byte load per lane",
                    "derivation": "fewer sends", "properties": ["send.ugm width 4"], "undetermined": []}
        if n == "Implement":
            return {"source": "// FAST vectorized add constant\n", "notes": "int4 loads", "designRevisions": []}
        if n == "Predict":
            return {"timeBasis": "compression-on", "lowUs": 336, "highUs": 360, "pointUs": 345,
                    "tiers": [{"counter": "dram_read_bytes", "group": "traffic", "low": BYTES * 0.98,
                               "high": BYTES * 1.02},
                              {"counter": "theoretical_occupancy[add_constant_001_candidate]", "group": "hard",
                               "low": 0.5, "high": 1}],
                    "evidence": f"asm of {cite.get('kernelSha')}", "rationale": "bytes / bw"}
        if n == "AsmCheck":
            return {"designAsm": [{"property": "send.ugm width 4", "present": True, "cause": "",
                                   "affectsPrediction": True, "noEffectEvidence": "", "evidence": "send.ugm (16)"}],
                    "evidence": "iter1/asm"}
        return None

    r = await settle(c, rid, answer)
    # R = t_proj / 345 us is past the goal ratio, but the predicted occupancy was not measured: never the goal
    assert r["status"] == "partial", r.get("error")
    wd = Path(box["work"]) / "studio" / rid / f"kbench-{CASE}"
    sha = hashlib.sha256((wd / "iter1" / "kernel.h").read_bytes()).hexdigest()
    assert (wd / "iter1" / "kernel.h").read_text().startswith("// FAST")
    assert (wd / "best" / "kernel.h").read_bytes() == (wd / "iter1" / "kernel.h").read_bytes()
    # the run measured its own copy of the case; the checkout's candidate slot is as it was
    copy = wd / "cases" / CASE / "public"
    assert (copy / "candidate" / "kernel.h").read_bytes() == (wd / "best" / "kernel.h").read_bytes()
    assert (copy / "case.md").exists() and not (wd / "cases" / CASE / "private").exists()
    assert (box["pub"] / "candidate" / "kernel.h").read_text() == "// the checkout's own candidate\n"
    calls = (await sync(c.call, "GET", f"/runs/{rid}/machine"))["calls"]
    for x in calls:
        if x["label"].startswith(("runner", "full check", "collect", "build")):
            assert str(copy.parent) in x["command"] and str(box["pub"]) not in x["command"], x["label"]
    rep = (await sync(kb.run_report, c, rid))[1]
    assert rep["live"] is True and rep["delivered"] and rep["bestKernel"] == sha and rep["bestIteration"] == 1
    assert rep["stopCategory"] == "budget" and rep["candidateUs"] == 345.0 and rep["baselineUs"] == 400.0
    assert "theoretical_occupancy[add_constant_001_candidate] were not measured" in json.dumps(rep)
    assert rep["verify"].startswith("MACHINE VERIFY OK on arcs")
    a = rep["attempts"][0]
    tiers = {t["counter"]: t for t in a["tiers"]}
    assert tiers["dram_read_bytes"]["verdict"] == "match" and tiers["dram_read_bytes"]["measured"] == [BYTES]
    # occupancy is not measured by this machine: not-measured, never a match
    assert tiers["theoretical_occupancy[add_constant_001_candidate]"]["verdict"] == "not-measured"
    assert a["counterOutcome"] == "not-measured" and a["accepted"]
    assert any(x["label"] == "iter1/kernel.h" and x["node"] for x in calls)


async def test_a_reply_answers_while_the_machine_job_it_unblocks_runs(m_app, box, monkeypatch):
    """A reply is recorded and delivered, then the run is driven in the background: the request does not wait for
    the machine job (t-mem here, minutes on a real machine), the run is `running` with the job in its machine trace
    meanwhile, and a retried request (same requestId) runs nothing again."""
    import time

    from backend.app.studio import routes as sroutes

    monkeypatch.setattr(sroutes, "REPLY_REST_SECONDS", 0.2)
    api = await m_app()
    c, made = await made_project(api, box, handoffs="handoff")
    rid = await launch(c, made, box, case())
    await settle(c, rid)
    w = (await sync(c.waits, rid))[0]
    assert w["node"] == "Bytes"
    (Path(box["env"]).parent / "cache" / "SLOW").write_text("3")
    body = {"wait": w["wait"], "requestId": "bytes-1",
            "value": {"workload": "i32_16M", "bound": "memory", "bytesRead": BYTES, "bytesWritten": BYTES,
                      "flops": 0, "peakGflops": 0, "evidence": "read and write once"}}
    t0 = time.monotonic()
    res = await api.post(f"{S}/stores/kb/runs/{rid}/replies", json=body)
    assert res.status_code == 200 and time.monotonic() - t0 < 2.5, res.text
    assert res.json()["state"] == "won" and res.json()["status"] == "running"
    for _ in range(100):
        calls = (await api.get(f"{S}/stores/kb/runs/{rid}/machine")).json()["calls"]
        if any(x["label"] == "t-mem" for x in calls):
            break
        await asyncio.sleep(0.05)
    assert [x["rc"] for x in calls if x["label"] == "t-mem"] == [None]  # running there now
    assert (await api.get(f"{S}/stores/kb/runs/{rid}")).json()["status"] == "running"
    again = await api.post(f"{S}/stores/kb/runs/{rid}/replies", json=body)
    assert again.status_code == 200 and again.json()["replayed"] is True
    (Path(box["env"]).parent / "cache" / "SLOW").unlink()
    for _ in range(200):
        if not any(x["rc"] is None for x in (await api.get(f"{S}/stores/kb/runs/{rid}/machine")).json()["calls"]):
            if (await api.get(f"{S}/stores/kb/runs/{rid}")).json()["status"] != "running":
                break
        await asyncio.sleep(0.05)
    calls = (await api.get(f"{S}/stores/kb/runs/{rid}/machine")).json()["calls"]
    assert [x["rc"] for x in calls if x["label"] == "t-mem"] == [0]  # once
    assert (await api.get(f"{S}/stores/kb/runs/{rid}")).json()["status"] == "waiting"  # at the next handoff


def _reply(data: dict) -> str:
    return "```json\n" + json.dumps({"outcome": "done", "data": data}) + "\n```"


async def test_live_agents_answer_on_the_machine_with_its_own_cli(m_app, box, settings, fake_env, tmp_path):
    settings.workflows = {"live_models": True}
    settings.development.hosts[0].opencode = str(FAKES / "fake-opencode")
    api = await m_app()
    c = Asgi(api, asyncio.get_running_loop())
    made = await sync(kb.build, c, "KernelBench live on arcs", "opencode:fake/alpha", None, machine=True)
    await sync(c.assign, made["definition"], {"machine": "arcs", "envScript": box["env"], "timeoutSeconds": 120})
    (fake_env / "opencode_replies.json").write_text(json.dumps([
        _reply({"bytes": {"workload": "i32_16M", "bound": "memory", "bytesRead": BYTES, "bytesWritten": BYTES,
                          "flops": 0, "peakGflops": 0, "evidence": "16M int32 in, 16M out"}}),
        _reply({"design": {"verdict": "lever", "lever": "vector loads", "theory": "t", "derivation": "d",
                           "properties": ["send.ugm width 4"], "undetermined": []}}),
        _reply({"kernel": {"source": "// FAST\n", "notes": "int4 loads", "designRevisions": []}}),
        _reply({"prediction": {"timeBasis": "compression-on", "lowUs": 336, "highUs": 360, "pointUs": 345,
                               "tiers": [{"counter": "dram_write_bytes", "group": "traffic", "low": BYTES,
                                          "high": BYTES}], "evidence": "asm", "rationale": "bytes / bw"}}),
        _reply({"asmCheck": {"designAsm": [{"property": "send.ugm width 4", "present": True, "cause": "",
                                            "affectsPrediction": True, "noEffectEvidence": "",
                                            "evidence": "send.ugm (16)"}], "evidence": "iter1/asm"}})]))
    rid = await launch(c, made, box, {**case(), "requireLive": True})
    r = await settle(c, rid)
    assert r["status"] == "completed", r.get("error")
    rep = (await sync(kb.run_report, c, rid))[1]
    assert rep["live"] is True and rep["attempts"][0]["counterOutcome"] == "match"
    calls = (await sync(c.call, "GET", f"/runs/{rid}/machine"))["calls"]
    turns = [x for x in calls if x["label"] == "agent turn (opencode)"]
    assert [x["node"] for x in turns] == ["Bytes"] + [f"Iterate/{n}" for n in
                                                ("Design", "Implement", "Predict", "AsmCheck")]
    assert all(x["cwd"] == str(Path(box["work"]) / "studio" / rid) and x["rc"] == 0 for x in turns)
    ssh = [json.loads(x) for x in (fake_env / "ssh_calls.log").read_text().splitlines()]
    assert any("me@arcs" in a and "fake-opencode" in " ".join(a) and box["env"] in " ".join(a) for a in ssh)


async def test_a_kernel_that_does_not_build_blocks_the_run(m_app, box):
    api = await m_app()
    c, made = await made_project(api, box, handoffs="handoff")
    rid = await launch(c, made, box, case())

    def answer(w):
        return {"Bytes": {"workload": "i32_16M", "bound": "memory", "bytesRead": BYTES, "bytesWritten": BYTES,
                          "flops": 0, "peakGflops": 0, "evidence": "read and write once"},
                "Design": {"verdict": "lever", "lever": "x", "theory": "t", "derivation": "d", "properties": ["p"],
                           "undetermined": []},
                "Implement": {"source": "NOCOMPILE\n", "notes": "broken", "designRevisions": []}}.get(w["node"])

    r = await settle(c, rid, answer)
    assert r["status"] == "blocked" and "build_failed" in json.dumps(r["error"]), r


def test_tier_without_a_measured_value_is_not_measured():
    t = kbench.tier_result({"counter": "x", "group": "hard", "low": 0, "high": 1}, {}, 0)
    assert t["verdict"] == "not-measured"



# ====================================================================== the probe and the remote scripts
def bytes_answer(w):
    return {"Bytes": {"workload": "i32_16M", "bound": "memory", "bytesRead": BYTES, "bytesWritten": BYTES,
                      "flops": 0, "peakGflops": 0, "evidence": "read and write once"}}.get(w["node"])


async def test_a_missing_device_bw_table_is_measured_on_the_machine(m_app, box):
    api = await m_app()
    (Path(box["env"]).parent / "cache" / "device_bw.json").unlink()
    c, made = await made_project(api, box, handoffs="handoff")
    rid = await launch(c, made, box, case())
    await settle(c, rid)
    assert [w["node"] for w in await sync(c.waits, rid)] == ["Bytes"]
    calls = (await sync(c.call, "GET", f"/runs/{rid}/machine"))["calls"]
    assert [x["rc"] for x in calls if x["label"] == "device-bw"] == [0]
    dev = Path(box["work"]) / "studio" / rid / f"kbench-{CASE}" / "00_device.json"
    assert json.loads(dev.read_text())["measured"] is True


@pytest.mark.parametrize("env", ["missing", "failing"])
async def test_an_env_script_that_fails_ends_every_command_before_it_runs(m_app, box, env):
    api = await m_app()
    path = Path(box["env"]).parent / f"{env}.sh"
    if env == "failing":
        path.write_text("echo loading the oneAPI env\nfalse\n")
    c, made = await made_project(api, box, env=str(path))
    rid = await launch(c, made, box, case())
    r = await settle(c, rid)
    assert r["status"] == "blocked" and "machine_env_failed" in json.dumps(r["error"]), r
    calls = (await sync(c.call, "GET", f"/runs/{rid}/machine"))["calls"]
    assert [x["rc"] for x in calls] == [smachine.ENV_FAILED] and "WAW_ENV_FAILED" in calls[0]["stderr"]
    assert not (Path(box["work"]) / "studio" / rid / f"kbench-{CASE}").exists()


async def test_a_checkout_that_is_not_there_ends_the_command(m_app, box):
    api = await m_app()
    c, made = await made_project(api, box)
    gone = dict(box, repo=box["repo"] + "-gone")
    rid = await launch(c, made, gone, case())
    r = await settle(c, rid)
    assert r["status"] == "blocked" and "case_missing" in json.dumps(r["error"]), r


async def test_each_run_has_its_own_folder_under_a_custom_work_dir(m_app, box):
    api = await m_app()
    custom = Path(box["work"]) / "custom"
    c, made = await made_project(api, box, handoffs="handoff", work_dir=str(custom))
    rids = [await launch(c, made, box, case()) for _ in range(2)]
    for rid in rids:
        await settle(c, rid)
        assert (custom / rid / f"kbench-{CASE}" / "00_device.json").exists()
    assert sorted(p.name for p in custom.iterdir()) == sorted(rids)


SILU_LIST = """workload measured sets bytes/call fast-candidate
bf16_t1_d4096 False 2 24576
bf16_t512_d11008 True 3 33816576 *
bf16_t2048_d11008 True 3 135266304
fast mode: the starred workload is timed first
"""


def test_the_workloads_are_the_rows_kbtorch_lists():
    rows = kbench_machine.listed_workloads(SILU_LIST)
    assert [x["name"] for x in rows] == ["bf16_t1_d4096", "bf16_t512_d11008", "bf16_t2048_d11008"]
    base = {**case(), "caseId": "silu-and-mul-001", "workload": "", "workloads": []}
    got = kbench_machine.resolve_case(base, rows)
    assert got["workload"] == "bf16_t2048_d11008" and got["workloads"] == [x["name"] for x in rows]
    assert kbench_machine.resolve_case({**base, "workload": "bf16_t512_d11008"}, rows)["workload"] == "bf16_t512_d11008"
    with pytest.raises(Exception, match=re.escape("bf16_{512,2048}")):
        kbench_machine.resolve_case({**base, "workloads": ["bf16_{512,2048}"]}, rows)


async def test_a_case_without_workloads_takes_the_machines(m_app, box):
    api = await m_app()
    (Path(box["env"]).parent / "cache" / "LIST").write_text(SILU_LIST.replace("bf16_t2048_d11008", "i32_16M"))
    c, made = await made_project(api, box, handoffs="handoff")
    rid = await launch(c, made, box, {**case(), "workload": "", "workloads": []})
    await settle(c, rid)
    w = (await sync(c.waits, rid))[0]
    assert w["node"] == "Bytes" and "i32_16M" in w["prompt"] and "135266304" in w["prompt"], w["prompt"]


async def test_a_failed_collect_keeps_its_error(m_app, box):
    api = await m_app()
    (Path(box["env"]).parent / "cache" / "COLLECT_FAIL").write_text("")
    c, made = await made_project(api, box, handoffs="handoff")
    rid = await launch(c, made, box, case())
    await settle(c, rid, bytes_answer)
    calls = (await sync(c.call, "GET", f"/runs/{rid}/machine"))["calls"]
    got = next(x for x in calls if x["label"] == "collect baseline")
    assert got["rc"] == 3 and "permission denied" in got["stdout"]
    console = Path(box["work"]) / "studio" / rid / f"kbench-{CASE}" / "iter0" / "collect.console.log"
    assert "perf_stream_paranoid" in console.read_text()


def test_drive_follows_a_reply_its_retry_found_admitted():
    """A reply whose request timed out is resent with its requestId: the server answers with the recorded admission
    (`admitted` while the first is still being delivered), and the run is followed, not left as refused."""
    class Api:
        def __init__(self):
            self.n, self.replies = 0, []

        def run(self, rid):
            self.n += 1
            return {"status": "completed" if self.n > 4 else "waiting"}

        def waits(self, rid):
            return [{"wait": "w1", "node": "Bytes", "round": None, "prompt": "p"}]

        def reply(self, rid, w, value):
            self.replies.append(w["wait"])
            return "admitted"

    api = Api()
    assert kb.drive(api, "r1", lambda w: {"x": 1}, lambda *_: None, 10)["status"] == "completed"
    assert api.replies == ["w1"]  # the open wait is the one being delivered: not answered twice
