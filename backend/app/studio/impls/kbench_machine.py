"""The machine half of the kbench pack: the tasks that measure a kbtorch case with kbtorch itself on the run's machine
(one of WAW's Machines, over SSH, `machine.Remote`), and the handoffs that give them what only a person or an agent
decides (the minimum bytes, the implementation, the design_asm_check).

Every command runs on the machine after the assignment's env script, from the kbtorch checkout `repo`, with
`$repo/src` put in front of the machine's PYTHONPATH (whatever the env script set stays after it). The runner and
`kbtorch.profile` take the GPU lock themselves. A record these tasks write is labelled `b580-run` only after the
machine said its XPU is an Arc B580, and its `attestedBy` is `machine:<name>`. What the machine does not measure (a
counter group it does not expose, unitrace missing) stays absent and is reported as missing: nothing is filled in,
and nothing runs on this server instead.

The run measures its own copy of the case's public folder, RUN_DIR/cases/<case>/public (the private folder is never
copied or read): its candidate slot is the run's alone, so the checkout's `cases/<case>/public/candidate` is never
changed, and two runs of one case on one machine never time each other's kernel. The delivered tree is
RUN_DIR/best.

Files on the machine, under the run directory RUN_DIR (`<run folder>/kbench-<case>`): cases/<case>/public (the
copy), 00_device.json, 04_projection.json, runner_baseline.json, iter0/ (the baseline's collect), iterN/kernel.h,
iterN/asm/, iterN/ (the version's collect), runner_iterN.json, runner_iterN_nocomp.json, check_full_iterN.json,
best/kernel.h, runner_final.json, check_full_final.json."""

from __future__ import annotations

import json
import shlex
from typing import Any

from ...workflows.engine import Fail
from ...workflows.native.registry import NativeResult
from ..machine import Remote, cd_guard
from . import impl
from .kbench import LIVE, SHA256, _ask, _text, design_problem

ASM_CHARS = 30000  # the asm text of one kernel kept in the build record (the files stay on the machine)
q = shlex.quote

# the asm of the candidate: DumpZEBin while one call runs, ocloc disasm of the case's modules (as
# `kbtorch.profile collect` does), then kbtorch's census of each kernel
BUILD_PY = r'''
import json, os, shutil, subprocess, sys
from pathlib import Path
case_dir, case, workload, out = sys.argv[1:5]
out = Path(out); dump, asm = out / "asm_dump", out / "asm"
for d in (dump, asm):
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
r = subprocess.run([sys.executable, "-m", "kbtorch.profile", "run", case_dir, "--workload", workload, "--side",
                    "candidate", "--warmup", "0", "--iters", "1"], cwd=dump, capture_output=True, text=True,
                   env=dict(os.environ, DumpZEBin="1", NEOReadDebugKeys="1"))
if r.returncode:
    print(json.dumps({"error": "the candidate did not build or run", "log": (r.stdout + r.stderr)[-6000:]}))
    sys.exit(3)
from kbtorch.device import aot_device
tag = (case + "_candidate").replace("-", "_")
dev = aot_device()
for elf in sorted(dump.glob("dumped_zebin_module_*.elf")):
    if tag.encode() in elf.read_bytes():
        subprocess.run(["ocloc", "disasm", "-file", str(elf), "-dump", str(asm / elf.stem), "-device", dev],
                       capture_output=True)
shutil.rmtree(dump, ignore_errors=True)
for f in asm.rglob(".text.*.asm"):
    if tag not in f.name:
        f.unlink()
try:
    from kbtorch.steps import asm_lines, census
except Exception as e:
    asm_lines = census = None
    note = "kbtorch.steps census unavailable: %r" % (e,)
else:
    note = ""
kernels = []
for f in sorted(asm.rglob(".text.*.asm")):
    text = f.read_text(errors="replace")
    kernels.append({"file": str(f), "census": census(asm_lines(text)) if census else None, "asm": text})
print(json.dumps({"device": dev, "kernels": kernels, "note": note}))
'''

# the measured fields of a collect directory's step files, under the names kbtorch's `steps compare` judges
COUNTERS_PY = r'''
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
def load(n):
    p = d / n
    try:
        return json.loads(p.read_text()) if p.is_file() else {}
    except ValueError:
        return {}
def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)
s06, s07, s08, s09 = (load(n) for n in ("06_kernel_profiler_parser.json", "07_kernel_occupancy.json",
                                        "08_register_bank_conflict.json", "09_memory_load_store.json"))
col = load("collect.json")
out = {}
for k, m in (("dram_read_bytes", "measured_read_bytes"), ("dram_write_bytes", "measured_write_bytes"),
             ("l3_write_lines", "l3_write_lines")):
    if num(s09.get(m)):
        out[k] = s09[m]
off = s09.get("compression_off") or {}
for k, m in (("dram_read_bytes_nocomp", "measured_read_bytes"), ("dram_write_bytes_nocomp", "measured_write_bytes")):
    if num(off.get(m)):
        out[k] = off[m]
kernels = [k for k in s06.get("per_kernel") or [] if not k.get("torch_kernel")]
if kernels:
    out["kernels_per_call"] = len(kernels)
    out["spills"] = int(any((k.get("spill_bytes_per_thread") or 0) > 0 for k in kernels)
                        or bool((s08.get("spill_measured") or {}).get("spilled")))
occ = {k.get("kernel"): k.get("occupancy") for k in s07.get("per_kernel") or []}
for k in kernels:
    name = k.get("kernel") or "?"
    for key, m in (("grf_mode", "grf"), ("private_bytes_per_thread", "private_bytes_per_thread"),
                   ("spill_bytes_per_thread", "spill_bytes_per_thread")):
        if num(k.get(m)):
            out["%s[%s]" % (key, name)] = k[m]
    o = k.get("occupancy", occ.get(name, s07.get("occupancy")))
    if num(o):
        out["theoretical_occupancy[%s]" % name] = o
print(json.dumps({"counters": out, "missing": col.get("missing"), "steps": sorted(p.name for p in d.glob("*_*.json"))}))
'''


def _who(r: Remote) -> str:
    return f"machine:{r.name}"


def _kb(m: dict[str, Any], body: str) -> str:
    """`body` from the checkout, with its `src` in front of the machine's PYTHONPATH (a checkout that is not there
    ends the script before `body`)."""
    return (cd_guard(m["repo"]) + f"PYTHONPATH={q(m['repo'] + '/src')}${{PYTHONPATH:+:$PYTHONPATH}}\n"
            "export PYTHONPATH\n" + body)


def _tail(*texts: str, n: int = 1500) -> str:
    return "\n".join(t for t in texts if t).strip()[-n:]


async def _ok(r: Remote, label: str, body: str, code: str, what: str, **kw: Any) -> str:
    """Run `body`; a non-zero exit stops the run blocked with `code` and the output's tail."""
    rc, out, err = await r.sh(label, body, **kw)
    if rc != 0:
        raise Fail(code, f"{what} on {r.name} (exit {rc}): {_tail(out, err)}", "blocked")
    return out


async def _json(r: Remote, label: str, path: str, code: str) -> Any:
    out = await _ok(r, label, f"cat {q(path)}", code, f"{path} was not written")
    try:
        return json.loads(out)
    except ValueError:
        raise Fail(code, f"{path} on {r.name} is not JSON: {out[:300]}", "blocked") from None


def _last_json(out: str, code: str, what: str) -> Any:
    """The last line of a command's output that is a JSON object (kbtorch prints its summary last)."""
    for line in reversed(out.strip().splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    raise Fail(code, f"{what} printed no JSON: {out[-500:]}", "blocked")


def paired(runner: dict[str, Any], workload: str, source: str) -> dict[str, Any]:
    """The target workload of a runner file: the candidate and baseline medians and the larger batch spread."""
    w = next((w for w in runner.get("workloads") or [] if w.get("name") == workload), None)
    if w is None:
        raise Fail("runner_failed", f"{source} has no timing of {workload}", "blocked")
    spread = max([(max(w[s]["batches"]) - min(w[s]["batches"])) / w[s]["median"] * 100
                  for s in ("candidate", "baseline") if (w.get(s) or {}).get("batches")] or [0.0])
    return {"source": source, "candidateUs": w["candidate"]["median"], "baselineUs": w["baseline"]["median"],
            "spreadPct": round(spread, 4)}


async def _sha(r: Remote, path: str, code: str = "machine_file") -> str:
    out = await _ok(r, f"sha256 {path.rsplit('/', 1)[-1]}", f"sha256sum {q(path)}", code, f"cannot hash {path}")
    sha = out.split()[0] if out.split() else ""
    if not SHA256.fullmatch(sha):
        raise Fail(code, f"sha256sum {path} printed {out[:200]}", "blocked")
    return sha


async def _runner(r: Remote, m: dict[str, Any], label: str, args: str, json_path: str, env: str = "") -> dict[str, Any]:
    """One runner call (its console in <json>.log); its JSON, also when it reports a correctness failure."""
    log = json_path[:-5] + ".log"
    rc, out, err = await r.sh(label, _kb(m, f"rm -f {q(json_path)}; {env}python -m kbtorch.runner {q(m['caseDir'])} "
                                            f"{args} --json {q(json_path)} > {q(log)} 2>&1; rc=$?; tail -n 40 {q(log)}; "
                                            f"exit $rc"))
    got = await r.sh(f"read {json_path.rsplit('/', 1)[-1]}", f"cat {q(json_path)}")
    if got[0] != 0:
        raise Fail("runner_failed", f"the runner wrote no {json_path} on {r.name} (exit {rc}): {_tail(out, err)}",
                   "blocked")
    try:
        return json.loads(got[1])
    except ValueError:
        raise Fail("runner_failed", f"{json_path} on {r.name} is not JSON", "blocked") from None


def _checks(full: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"workload": c["name"], "correct": bool(c.get("correct"))} for c in full.get("checked") or []]


async def _collect(r: Remote, m: dict[str, Any], case: dict[str, Any], side: str, out_dir: str,
                   extra: str = "") -> tuple[dict[str, float], str]:
    """`kbtorch.profile collect` of one side into `out_dir` and the counters its step files hold, with what is
    missing. Without unitrace, or when the collection fails, nothing is measured: the counters are empty and the
    note says why."""
    if not m["counters"]:
        return {}, "no counters: unitrace is not on the machine's PATH (nor KBTORCH_UNITRACE)"
    console = out_dir + "/collect.console.log"  # its console; kbtorch's own log is collect.log
    rc, out, err = await r.sh(f"collect {side}", _kb(m, f"mkdir -p {q(out_dir)}\n"
                                                       f"python -m kbtorch.profile collect {q(m['caseDir'])} "
                                                       f"--workload {q(case['workload'])} --side {side} "
                                                       f"--out {q(out_dir)} --no-stall {extra}> {q(console)} 2>&1\n"
                                                       f"rc=$?\ntail -n 40 {q(console)}\n"
                                                       f"if [ $rc -ne 0 ] && [ -f {q(out_dir + '/collect.log')} ]; then "
                                                       f"echo '-- collect.log:'; tail -n 30 {q(out_dir + '/collect.log')}; "
                                                       f"fi\nexit $rc"))
    if rc != 0:
        return {}, (f"no counters: kbtorch.profile collect failed (exit {rc}; its console is {console} on "
                    f"{r.name}): {_tail(out, err, n=1500)}")
    got = _last_json(await _ok(r, f"counters {side}", _kb(m, f"python - {q(out_dir)}"), "counters_unreadable",
                               "the counters could not be read", stdin=COUNTERS_PY), "counters_unreadable",
                     "the counter reader")
    missing = got.get("missing") or {}
    note = (f"collect into {out_dir}: {len(got['counters'])} counters"
            + (f"; counter groups not exposed (missing, not measured): {', '.join(sorted(missing))}" if missing else ""))
    return {k: float(v) for k, v in got["counters"].items()}, note


def listed_workloads(listing: str) -> list[dict[str, Any]]:
    """The rows of `kbtorch.profile list`: `workload measured sets bytes/call [fast-candidate]` (the header and
    the notes after the table are not rows). The names are the case's own, as kbtorch expands them."""
    rows = []
    for ln in listing.splitlines():
        t = ln.split()
        if len(t) >= 4 and t[1] in ("True", "False") and t[2].isdigit() and t[3].isdigit():
            rows.append({"name": t[0], "measured": t[1] == "True", "sets": int(t[2]), "bytes": int(t[3])})
    return rows


def resolve_case(c: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The case with the machine's workloads: the given ones (each must be listed) or every listed one, and the
    target: the given one, else the last measured workload listed."""
    names = [x["name"] for x in rows]
    if not rows:
        raise Fail("case_unusable", "kbtorch.profile list lists no workloads", "blocked")
    unknown = [w for w in c["workloads"] if w not in names]
    if unknown:
        raise Fail("case_unusable", f"workloads not in the case on the machine: {unknown} (it lists {names})",
                   "blocked")
    workloads = list(c["workloads"]) or names
    target = c["workload"] or next((x["name"] for x in reversed(rows) if x["measured"] and x["name"] in workloads),
                                   "")
    if not target:
        raise Fail("case_unusable", "no measured workload to target: give the case's workload", "blocked")
    if target not in names:
        raise Fail("case_unusable", f"kbtorch.profile list does not list {target} (it lists {names})", "blocked")
    if target not in workloads:
        workloads.append(target)
    return {**c, "workload": target, "workloads": workloads}


@impl("kbench.mProbe")
def m_probe(desc: dict[str, Any]):
    resolves = "case" in (desc.get("outputs") or {})  # m-probe@2: it outputs the case with the machine's workloads

    async def run(ctx, values):
        c, repo = values["case"], values["repo"].rstrip("/")
        r = Remote.require(ctx)
        if not repo.startswith("/"):
            raise Fail("invalid_repo", f"repo is the absolute path of the kbtorch checkout on {r.name}", "blocked")
        wd = await r.workdir()
        rd = f"{wd}/kbench-{c['caseId']}"
        src = f"{repo}/cases/{c['caseId']}/public"
        m = {"machine": r.name, "repo": repo, "caseDir": f"{rd}/cases/{c['caseId']}", "runDir": rd, "device": "",
             "setBytes": 0, "counters": False, "evidence": ""}
        await _ok(r, "case", f"test -f {q(src + '/adapter.py')} && test -f {q(src + '/case.md')}", "case_missing",
                  f"{src} (adapter.py, case.md) is not on the machine")
        out = await _ok(r, "device", _kb(m, "python -c 'import torch; print(torch.__version__); "
                                            "print(torch.xpu.get_device_name(0))'"),
                        "device_unavailable", "torch.xpu found no device")
        lines = out.strip().splitlines()
        m["device"] = lines[-1].strip() if lines else ""
        if "B580" not in m["device"]:
            raise Fail("not_b580", f"{r.name}'s XPU is {m['device']!r}, not an Arc B580", "blocked")
        # the run's own copy of the public case: its candidate slot is the run's alone (never the checkout's)
        pub = m["caseDir"] + "/public"
        await _ok(r, "case copy", f"rm -rf {q(m['caseDir'])} && mkdir -p {q(m['caseDir'])} && "
                                  f"cp -R {q(src)} {q(pub)}", "machine_file", f"cannot copy {src} into {rd}")
        cache = '"${KBTORCH_CACHE:-$HOME/.cache/kbtorch}/device_bw.json"'
        bw_note = "the cached device-bw table"
        if (await r.sh("device-bw cache", f"test -f {cache}"))[0] != 0:
            await _ok(r, "device-bw", _kb(m, "python -m kbtorch.profile device-bw"), "device_bw_failed",
                      "kbtorch.profile device-bw failed (no cached bandwidth table, and measuring it failed)")
            bw_note = "the device-bw table measured by this run (none was cached)"
        await _ok(r, "run directory", f"cp {cache} {q(rd + '/00_device.json')}", "device_bw_missing",
                  "no device-bw table after kbtorch.profile device-bw")
        listing = await _ok(r, "workloads", _kb(m, f"python -m kbtorch.profile list {q(m['caseDir'])}"),
                            "case_unusable", "kbtorch.profile list failed")
        rows = listed_workloads(listing)
        if resolves:
            c = resolve_case(c, rows)
        else:
            missing = [w for w in [c["workload"], *c["workloads"]] if w not in {x["name"] for x in rows}]
            if missing:
                raise Fail("case_unusable", f"workloads not in the case: {sorted(set(missing))}: {listing[-800:]}",
                           "blocked")
        m["setBytes"] = float(next(x["bytes"] for x in rows if x["name"] == c["workload"]))
        rc, ut, _ = await r.sh("unitrace", "command -v \"${KBTORCH_UNITRACE:-unitrace}\" && "
                                           "\"${KBTORCH_UNITRACE:-unitrace}\" --version 2>&1 | head -n 1")
        m["counters"] = rc == 0
        m["evidence"] = (f"{r.name}: torch {lines[0] if lines else '?'}, {m['device']}; "
                         f"unitrace {' '.join(ut.split()) if rc == 0 else 'missing (no counters)'}; {bw_note}; "
                         f"the run's copy of {src}: {pub}; kbtorch.profile list:\n{listing.strip()}")
        ask = _ask(c, None, f"give the minimum bytes read and written per call of the target workload (bytes/call "
                            f"of all its tensors: {int(m['setBytes'])}), or its flops and the peak for a compute "
                            f"bound, with the derivation; the machine measures the bandwidth and latency", "KbBytes")
        return NativeResult("done", {"machine": m, "ask": ask, **({"case": c} if resolves else {})},
                            note=f"{m['device']} on {r.name}; {c['workload']} of {len(c['workloads'])} workloads")
    return run


def bytes_problem(b: dict[str, Any], c: dict[str, Any]) -> str | None:
    if b["workload"] != c["workload"]:
        return f"the bytes are of the target workload {c['workload']}"
    if not _text(b["evidence"]):
        return "the bytes are derived (evidence)"
    if b["bound"] == "memory" and not (b["bytesRead"] >= 0 and b["bytesWritten"] >= 0
                                        and b["bytesRead"] + b["bytesWritten"] > 0):
        return "a memory bound moves bytes"
    if b["bound"] == "compute" and not (b["flops"] > 0 and b["peakGflops"] > 0):
        return "a compute bound has flops and a peak"
    return None


@impl("kbench.bytes")
def bytes_handoff(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        b = dict(payload.get("value") or {})
        if bytes_problem(b, values["case"]):
            return None
        return NativeResult("derived", {"bytes": b}, note=f"bytes by {payload.get('actor') or ''}")
    return resolve


@impl("kbench.mProjection")
def m_projection(desc: dict[str, Any]):
    async def run(ctx, values):
        c, m, b = values["case"], values["machine"], values["bytes"]
        problem = bytes_problem(b, c)
        if problem:
            raise Fail("invalid_bytes", problem, "blocked")
        r = Remote.require(ctx)
        rd, wr = (b["bytesRead"], b["bytesWritten"]) if b["bound"] == "memory" else (max(b["bytesRead"], 1.0),
                                                                                     b["bytesWritten"])
        tm = _last_json(await _ok(r, "t-mem", _kb(m, f"python -m kbtorch.profile t-mem --read-bytes {rd} "
                                                     f"--write-bytes {wr}"), "projection_failed",
                                  "kbtorch.profile t-mem failed"), "projection_failed", "t-mem")
        if "B580" not in str(tm.get("device")):
            raise Fail("not_b580", f"t-mem measured on {tm.get('device')!r}", "blocked")
        lat, bw = float(tm["latency_us"]), float(tm["bw_gbps"])
        t_proj = (float(tm["t_mem_us"]) if b["bound"] == "memory"
                  else lat + b["flops"] / (b["peakGflops"] * 1e3))
        p = {"workload": c["workload"], "provenance": LIVE, "bound": b["bound"], "bytesRead": b["bytesRead"],
             "bytesWritten": b["bytesWritten"], "flops": b["flops"], "bandwidthGBs": bw,
             "peakGflops": b["peakGflops"], "latencyUs": lat, "tProjUs": t_proj,
             "evidence": f"kbtorch.profile t-mem on {r.name} ({tm['device']}): {json.dumps(tm)}; bytes: "
                         f"{b['evidence']}", "attestedBy": _who(r)}
        # kbtorch's own Step 4 file: `collect` takes the minimum bytes and the bandwidth from it
        p04 = {"target_workload": c["workload"], "workload": c["workload"], "bound": b["bound"],
               "min_read_bytes": b["bytesRead"], "min_write_bytes": b["bytesWritten"], "flops": b["flops"],
               "peak_gflops": b["peakGflops"], "bw_gbps": bw, "latency_us": lat, "t_proj_us": t_proj,
               "bw_source": "kbtorch.profile t-mem (cached device-bw table)", "t_mem": tm}
        await r.write("04_projection.json", f"{m['runDir']}/04_projection.json", json.dumps(p04, indent=2) + "\n")
        return NativeResult("done", {"projection": p}, note=f"t_proj {t_proj:.4g} us at {bw} GB/s")
    return run


@impl("kbench.mBaseline")
def m_baseline(desc: dict[str, Any]):
    async def run(ctx, values):
        c, m = values["case"], values["machine"]
        r = Remote.require(ctx)
        pub, rd = m["caseDir"] + "/public", m["runDir"]
        kinds = await _ok(r, "baseline kind", f"ls {q(pub + '/baseline')}", "case_missing", "no baseline/")
        kind = "sycl" if "kernel.h" in kinds.split() else "triton" if "kernel.py" in kinds.split() else ""
        if not kind:
            raise Fail("case_unusable", f"{pub}/baseline has neither kernel.h nor kernel.py", "blocked")
        src = f"{pub}/baseline/kernel.{'h' if kind == 'sycl' else 'py'}"
        sha = await _sha(r, src)
        if kind == "sycl":  # the runner needs a candidate: the baseline, in the run's copy of the case
            await _ok(r, "candidate slot", f"mkdir -p {q(pub + '/candidate')} && "
                                           f"cp {q(src)} {q(pub + '/candidate/kernel.h')}", "machine_file",
                      "cannot fill the candidate slot")
        else:
            await _ok(r, "candidate slot", f"test -f {q(pub + '/candidate/kernel.h')}", "case_unusable",
                      "a Triton baseline needs a SYCL candidate/kernel.h placeholder in the slot")
        runner = await _runner(r, m, "runner baseline", f"--workload {q(c['workload'])}", f"{rd}/runner_baseline.json")
        if runner.get("correct") is False:
            raise Fail("baseline_incorrect", f"the runner fails the candidate slot: {runner.get('error') or ''}"[:800],
                       "blocked")
        run = paired(runner, c["workload"], "runner_baseline.json")
        counters, note = await _collect(r, m, c, "baseline", f"{rd}/iter0")
        notes = await _ok(r, "case.md", f"cat {q(pub + '/case.md')}", "case_missing", "no case.md")
        report = (f"Baseline ({kind}, sha256 {sha}) on {m['device']}: runner_baseline.json {c['workload']} baseline "
                  f"median {run['baselineUs']} us (batch spread {run['spreadPct']} %).\n{note}.\n"
                  + (f"Counters (iter0/ step files): {json.dumps(counters, sort_keys=True)}\n" if counters else "")
                  + f"The step files and the asm are in {rd}/iter0 on {r.name}.")
        b = {"kind": kind, "kernelSha": sha, "baselineUs": run["baselineUs"], "runner": "runner_baseline.json",
             "report": report, "counters": counters, "caseNotes": notes,
             "evidence": f"{rd}/runner_baseline.json (baseline median); {note}", "provenance": LIVE,
             "attestedBy": _who(r)}
        return NativeResult("done", {"baseline": b}, note=f"{kind} baseline {run['baselineUs']} us")
    return run


@impl("kbench.implementBrief")
def implement_brief(desc: dict[str, Any]):
    def run(ctx, values):
        c, d, m = values["case"], values["design"], values["machine"]
        ask = _ask(c, d["iteration"], f"implement the sealed design ({d['lever']}) as {m['caseDir']}/public/candidate/"
                                      f"kernel.h on {m['machine']} (or give its source); do not time it", "KbKernel",
                   designDigest=d["digest"])
        return NativeResult("done", {"ask": ask})
    return run


@impl("kbench.implement")
def implement(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        k = dict(payload.get("value") or {})
        if not _text(k.get("notes")):
            return None
        return NativeResult("implemented", {"kernel": k}, note=f"implementation by {payload.get('actor') or ''}")
    return resolve


@impl("kbench.mBuild")
def m_build(desc: dict[str, Any]):
    async def run(ctx, values):
        c, m, d, k = values["case"], values["machine"], values["design"], values["kernel"]
        if design_problem(d) or d["verdict"] != "lever":
            raise Fail("invalid_design", "only a sealed lever design is built", "blocked")
        r = Remote.require(ctx)
        it, slot = d["iteration"], m["caseDir"] + "/public/candidate/kernel.h"
        idir = f"{m['runDir']}/iter{it}"
        if _text(k["source"]):
            await r.write(f"iter{it}/kernel.h", f"{idir}/kernel.h", k["source"])
        else:
            await _ok(r, f"iter{it}/kernel.h", f"mkdir -p {q(idir)} && cp {q(slot)} {q(idir + '/kernel.h')}",
                      "machine_file", "no candidate/kernel.h to build")
        await _ok(r, "candidate slot", f"cp {q(idir + '/kernel.h')} {q(slot)}", "machine_file",
                  "cannot fill the candidate slot")
        sha = await _sha(r, f"{idir}/kernel.h")
        rc, out, err = await r.sh(f"build iter{it}", _kb(m, f"python - {q(m['caseDir'])} {q(c['caseId'])} "
                                                            f"{q(c['workload'])} {q(idir)}"), stdin=BUILD_PY)
        if rc != 0:
            raise Fail("build_failed", f"iteration {it}'s kernel.h ({sha[:16]}) did not build on {r.name}: "
                                       f"{_tail(out, err, n=2500)}", "blocked")
        got = _last_json(out, "build_failed", "the build")
        if not got["kernels"]:
            raise Fail("build_failed", f"no disassembly of the case's kernels in {idir}/asm", "blocked")
        asm = "\n\n".join(f"== {x['file']}\ncensus: {json.dumps(x['census'], sort_keys=True)}\n"
                          f"{x['asm'][:ASM_CHARS]}" + (" [truncated]" if len(x["asm"]) > ASM_CHARS else "")
                          for x in got["kernels"])
        b = {"designDigest": d["digest"], "kernelSha": sha, "asm": asm,
             "evidence": f"{idir}/kernel.h built on {r.name} ({m['device']}); DumpZEBin + ocloc disasm -device "
                         f"{got['device']} into {idir}/asm: {len(got['kernels'])} kernels"
                         + (f"; {got['note']}" if got.get("note") else "") + f". Implementation: {k['notes']}",
             "designRevisions": [x for x in k["designRevisions"] if _text(x)], "provenance": LIVE,
             "attestedBy": _who(r)}
        ask = _ask(c, it, f"predict blind, from the sealed design and the asm of this final build ({idir}/asm on "
                          f"{r.name}), the time range and the counter tiers; do not time it", "KbPrediction",
                   designDigest=d["digest"], kernelSha=sha)
        return NativeResult("built", {"build": b, "predictAsk": ask}, note=f"kernel {sha[:16]}")
    return run


@impl("kbench.mTiming")
def m_timing(desc: dict[str, Any]):
    async def run(ctx, values):
        c, m, sp, b = values["case"], values["machine"], values["prediction"], values["build"]
        if sp["kernelSha"] != b["kernelSha"]:
            raise Fail("not_sealed", "the sealed prediction is not of this build", "blocked")
        r = Remote.require(ctx)
        it, rd = sp["iteration"], m["runDir"]
        slot = m["caseDir"] + "/public/candidate/kernel.h"
        await _ok(r, "candidate slot", f"cp {q(rd + f'/iter{it}/kernel.h')} {q(slot)}", "machine_file",
                  "cannot fill the candidate slot")
        if await _sha(r, slot) != b["kernelSha"]:
            raise Fail("not_sealed", "the candidate slot is not the sealed kernel", "blocked")
        full = await _runner(r, m, f"full check iter{it}", "--full --check-only --keep-going",
                             f"{rd}/check_full_iter{it}.json")
        checks = _checks(full)
        if full.get("correct") is not True or not checks:
            raise Fail("candidate_incorrect", f"iteration {it}'s kernel fails the full check: "
                                              f"{full.get('error') or [x['workload'] for x in checks if not x['correct']]}",
                       "blocked")
        runs = []
        for basis, env, name in (("compression-on", "env -u RenderCompressedBuffersEnabled ", f"runner_iter{it}.json"),
                                 ("compression-off", "NEOReadDebugKeys=1 RenderCompressedBuffersEnabled=0 ",
                                  f"runner_iter{it}_nocomp.json")):
            got = await _runner(r, m, f"runner iter{it} {basis}", f"--workload {q(c['workload'])}", f"{rd}/{name}", env)
            if got.get("correct") is False:
                raise Fail("candidate_incorrect", f"{name}: {got.get('error') or ''}"[:800], "blocked")
            runs.append({**paired(got, c["workload"], name), "basis": basis})
        t = {"predictionDigest": sp["digest"], "kernelSha": b["kernelSha"], "provenance": LIVE, "runs": runs,
             "judgedBasis": sp["timeBasis"], "checks": checks,
             "fullCheck": f"check_full_iter{it}.json: {full.get('checked_sets')} sets, correct {full.get('correct')}",
             "fixAttempts": 0, "evidence": f"{rd} on {r.name}: " + " + ".join(x["source"] for x in runs)
                                           + ": paired candidate and baseline medians", "attestedBy": _who(r)}
        ask = _ask(c, it, f"check the asm of the built kernel ({rd}/iter{it}/asm on {r.name}) against every design "
                          f"property (design_asm_check)", "KbAsmCheck", predictionDigest=sp["digest"],
                   kernelSha=b["kernelSha"])
        judged = next(x for x in runs if x["basis"] == t["judgedBasis"])
        return NativeResult("timed", {"timing": t, "diagnosisAsk": ask},
                            note=f"{judged['candidateUs']} us vs {judged['baselineUs']} us")
    return run


def asm_check_problem(a: dict[str, Any]) -> str | None:
    if not a["designAsm"] or any(not _text(x["property"]) for x in a["designAsm"]):
        return "the asm check has one entry per design property"
    if not _text(a["evidence"]):
        return "the asm check cites the asm it read"
    return None


@impl("kbench.asmCheck")
def asm_check(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        a = dict(payload.get("value") or {})
        if asm_check_problem(a):
            return None
        return NativeResult("checked", {"asmCheck": a}, note=f"asm check by {payload.get('actor') or ''}")
    return resolve


@impl("kbench.mDiagnose")
def m_diagnose(desc: dict[str, Any]):
    async def run(ctx, values):
        c, m, sp, b, a = (values["case"], values["machine"], values["prediction"], values["build"],
                          values["asmCheck"])
        problem = asm_check_problem(a)
        if problem:
            raise Fail("invalid_asm_check", problem, "blocked")
        r = Remote.require(ctx)
        it = sp["iteration"]
        slot = m["caseDir"] + "/public/candidate/kernel.h"
        await _ok(r, "candidate slot", f"cp {q(m['runDir'] + f'/iter{it}/kernel.h')} {q(slot)}", "machine_file",
                  "cannot fill the candidate slot")
        counters, note = await _collect(r, m, c, "candidate", f"{m['runDir']}/iter{it}", "--no-asm ")
        g = {"predictionDigest": sp["digest"], "kernelSha": b["kernelSha"], "provenance": LIVE, "counters": counters,
             "designAsm": a["designAsm"], "evidence": f"{note}; design_asm_check: {a['evidence']}",
             "attestedBy": _who(r)}
        return NativeResult("diagnosed", {"diagnosis": g}, note=note[:200])
    return run


@impl("kbench.mFinal")
def m_final(desc: dict[str, Any]):
    async def run(ctx, values):
        c, m, st = values["case"], values["machine"], values["state"]
        r = Remote.require(ctx)
        rd, pub = m["runDir"], m["caseDir"] + "/public"  # the run's copy of the case
        sha = st["bestKernel"]
        if not sha:
            f = {"kernelSha": "", "delivered": False, "provenance": LIVE, "runner": "", "fullCheck": "",
                 "baselineUs": None, "candidateUs": None, "spreadPct": 0, "checks": [],
                 "verify": "nothing delivered: a Triton baseline and no accepted SYCL version", "attestedBy": _who(r)}
            return NativeResult("verified", {"final": f}, note="nothing delivered")
        it = st["bestIteration"]
        src = f"{rd}/iter{it}/kernel.h" if it else f"{pub}/baseline/kernel.h"
        # the delivered tree is RUN_DIR/best; the run's case copy times it (the checkout's slot is never written)
        await _ok(r, "best/", f"mkdir -p {q(rd + '/best')} {q(pub + '/candidate')} && cp {q(src)} "
                              f"{q(rd + '/best/kernel.h')} && cp {q(src)} {q(pub + '/candidate/kernel.h')}",
                  "machine_file", "cannot write the delivered tree")
        for path in (f"{rd}/best/kernel.h", f"{pub}/candidate/kernel.h"):
            if await _sha(r, path) != sha:
                raise Fail("final_not_verified", f"{path} is not the accepted kernel {sha[:16]}", "blocked")
        full = await _runner(r, m, "full check final", "--full --check-only --keep-going", f"{rd}/check_full_final.json")
        checks = _checks(full)
        bad = [x["workload"] for x in checks if not x["correct"]]
        if full.get("correct") is not True or bad or not set(c["workloads"]) <= {x["workload"] for x in checks}:
            raise Fail("final_not_verified", f"the delivered tree fails the full check: {bad or full.get('error')}",
                       "blocked")
        runner = await _runner(r, m, "runner final", f"--workload {q(c['workload'])}", f"{rd}/runner_final.json")
        run = paired(runner, c["workload"], "runner_final.json")
        if run["candidateUs"] > run["baselineUs"] * (1 + max(run["spreadPct"], c["tolerancePct"], 0.5) / 100):
            raise Fail("final_not_verified", f"the delivered tree is slower than its paired baseline "
                                             f"({run['candidateUs']} us vs {run['baselineUs']} us)", "blocked")
        what = f"iteration {it}" if it else "the SYCL baseline (no version was accepted)"
        verify = (f"MACHINE VERIFY OK on {r.name} ({m['device']})\n"
                  f"- {rd}/best/kernel.h (the delivered tree) and the run's case copy candidate/kernel.h sha256 "
                  f"{sha}: the delivered kernel, {what}\n"
                  f"- check_full_final.json: {len(checks)} workloads correct ({full.get('checked_sets')} sets)\n"
                  f"- runner_final.json {c['workload']}: candidate {run['candidateUs']} us, baseline "
                  f"{run['baselineUs']} us (spread {run['spreadPct']} %)\n"
                  f"- kbtorch's `steps verify` is not run: the Studio run record holds the log, the sealed designs and "
                  f"predictions, and {rd} holds the measured files")
        f = {"kernelSha": sha, "delivered": True, "provenance": LIVE, "runner": f"{rd}/runner_final.json",
             "fullCheck": f"{rd}/check_full_final.json: {full.get('checked_sets')} sets, correct True",
             "baselineUs": run["baselineUs"], "candidateUs": run["candidateUs"], "spreadPct": run["spreadPct"],
             "checks": checks, "verify": verify, "attestedBy": _who(r)}
        return NativeResult("verified", {"final": f}, note=f"{run['candidateUs']} us vs {run['baselineUs']} us")
    return run
