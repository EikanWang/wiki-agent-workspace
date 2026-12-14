"""Qualify the V7 requirements package case by case (acceptance/Plan.md "Recording results").

The case map (tests/acceptance/v7_cases.json) names, for each of the case IDs of acceptance/Cases.csv, the tests that
are its evidence, and either nothing more (the tests are the whole check), a `gap` (the part of the case the evidence
does not reach: the case fails there), an `outOfScope` reason (an optional capability this host does not offer) or an
`unavailable` reason. This script runs those tests (pytest for the backend, Playwright for the browser), and writes one
record per case: case ID, mode, revision and environment, command, expected observation, observed result, verdict,
first divergence and evidence. A missing or failed test is never a pass.

    .venv/bin/python tests/acceptance/qualify_v7.py --out /tmp/v7-report            # backend + browser tests
    .venv/bin/python tests/acceptance/qualify_v7.py --out /tmp/v7-report --no-e2e   # backend tests only
    .venv/bin/python tests/acceptance/qualify_v7.py --out DIR --junit F --playwright-json G   # from earlier results

`--package` is the requirements package directory (default requirements/20261212/Agent_System_V7); its Cases.csv and
the case tables give the IDs and the expected observations. Every service in these runs is simulated (see SIMULATED);
the live adapter case (ADP-01) is run against the fake agent CLI unless the run is pointed at a real one. A case's
`liveRecord` names a recorded real call (tests/acceptance/live/): it is reported as live evidence and never re-run.
It exits 0 when every case was run and recorded (whatever the verdicts), 2 when the map and Cases.csv disagree.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import platform
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MAP = Path(__file__).with_name("v7_cases.json")
SIMULATED = [
    "models: the scripted Analyst / Writer / reviewers of the fixtures (backend/app/workflows/fixtures*.py), and the "
    "fake agent CLIs tests/fakes/fake-opencode, fake-codex, fake-agy (the live adapter's provider in these runs)",
    "wiki sources, GitHub (PRs, checks, merges, webhooks), the bench and the kernel profiler: the fixture worlds "
    "(fixtures_wiki4.py, fixtures_perf4.py, composition fixtures); no network is used",
    "the Skill host: the in-app skill library and packages under a temporary state directory",
    "the browser tests' server: tests/frontend/start_server.py (fake GitHub / Google sign-in, fake review queue)",
]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def cases(package: Path) -> dict[str, dict[str, str]]:
    """Cases.csv with each case's stimulus and expected observation read from its table row."""
    out: dict[str, dict[str, str]] = {}
    with open(package / "acceptance" / "Cases.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            line = (package / r["source"]).read_text("utf-8").splitlines()[int(r["line"]) - 1]
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells[0] != r["case_id"]:
                cells = [r["case_id"], r["scenario"], r["scenario"]]
            out[r["case_id"]] = {"suite": r["suite"], "module": r["module"], "source": f"{r['source']}:{r['line']}",
                                 "stimulus": cells[1], "expected": cells[-1] if len(cells) > 2 else
                                 "the check passes as described (" + cells[1] + ")"}
    return out


def run_pytest(nodes: list[str], junit: Path) -> None:
    cmd = [str(ROOT / ".venv" / "bin" / "python"), "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}",
           *nodes]
    print("$", " ".join(cmd[:6]), f"... ({len(nodes)} tests)", flush=True)
    subprocess.run(cmd, cwd=ROOT)


def pytest_results(junit: Path) -> dict[str, tuple[str, str]]:
    """node id (file::function, parameters dropped) → (status, first message line); a parametrized test fails when
    any of its parameters fails."""
    got: dict[str, tuple[str, str]] = {}
    for tc in ET.parse(junit).getroot().iter("testcase"):
        cls, name = tc.get("classname", ""), tc.get("name", "")
        path = "/".join(cls.split(".")) + ".py"
        node = f"{path}::{name.split('[')[0]}"
        bad = next((c for c in tc if c.tag in ("failure", "error")), None)
        skip = next((c for c in tc if c.tag == "skipped"), None)
        st, msg = ("failed", (bad.get("message") or bad.text or "").strip().splitlines()[0][:300]) if bad is not None \
            else ("skipped", (skip.get("message") or "")[:300]) if skip is not None else ("passed", "")
        if got.get(node, ("passed",))[0] == "passed":
            got[node] = (st, msg)
    return got


def run_playwright(specs: list[str], out: Path) -> None:
    fe = ROOT / "frontend"
    subprocess.run(["npm", "run", "build"], cwd=fe, capture_output=True)
    cmd = ["npx", "playwright", "test", *specs, "--reporter=json"]
    print("$ (frontend)", " ".join(cmd), flush=True)
    with open(out, "w") as f:
        subprocess.run(cmd, cwd=fe, stdout=f, env={**os.environ, "PLAYWRIGHT_JSON_OUTPUT_NAME": str(out)})


def playwright_results(report: Path) -> dict[str, tuple[str, str]]:
    got: dict[str, tuple[str, str]] = {}

    def walk(suite: dict[str, Any], file: str) -> None:
        file = suite.get("file") or file
        for spec in suite.get("specs", []):
            res = [r for t in spec.get("tests", []) for r in t.get("results", [])]
            ok = spec.get("ok") and res and all(r.get("status") in ("passed",) for r in res[-1:])
            err = next((e.get("message", "") for r in res for e in (r.get("errors") or [])), "")
            err = re.sub(r"\x1b\[[0-9;]*m", "", err).strip().splitlines()[0][:300] if err else ""
            got[f"tests/frontend/{Path(file).name}::{spec['title']}"] = ("passed" if ok else "failed", err)
        for s in suite.get("suites", []):
            walk(s, file)

    for s in json.loads(report.read_text()).get("suites", []):
        walk(s, s.get("file", ""))
    return got


_FUNCS: dict[str, dict[str, Any]] = {}


def backend_kind(test: str) -> str:
    """What a backend test drives, read from its source: the app through its HTTP API (it takes `running_app`), the
    executor called directly (it, or a module helper it calls, constructs `Engine(...)`), or other backend modules
    called directly."""
    file, name = test.split("::", 1)
    name = name.split("[", 1)[0]
    if file not in _FUNCS:
        tree = ast.parse((ROOT / file).read_text())
        _FUNCS[file] = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    funcs = _FUNCS[file]
    fn = funcs.get(name)
    if fn is None:
        return "unknown (the test is not in its file)"
    if any(a.arg == "running_app" for a in fn.args.args):
        return "the app through its HTTP API (pytest, in-process server, temporary state)"
    called = {c.func.id for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
    srcs = [ast.unparse(fn)] + [ast.unparse(funcs[c]) for c in called if c in funcs and c != name]
    if any("Engine(" in x for x in srcs):
        return "the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)"
    return "backend modules called directly (pytest, temporary state; no app, no server)"


def mode(entry: dict[str, Any]) -> str:
    kinds = []
    be = [backend_kind(t) for t in entry["tests"] if t.startswith("tests/backend/")]
    for k in dict.fromkeys(be):
        kinds.append(k if len(set(be)) == 1 else f"{k} ({be.count(k)} of {len(be)} backend tests)")
    if any(t.startswith("tests/frontend/") for t in entry["tests"]):
        kinds.append("browser (Playwright, production build, e2e server with simulated services)")
    if entry.get("live"):
        kinds.append(f"live adapter `{entry['live']}` against the fake agent CLI (a simulated provider: no model "
                     "was called)")
    if entry.get("liveRecord"):
        rec = json.loads((ROOT / entry["liveRecord"]).read_text("utf-8"))
        seen = rec["check"]["observed"]
        kinds.append(f"LIVE, not re-run by this script: one real call of `{rec['check']['adapter']}` on "
                     f"{rec['date']} ({seen['provider']} → {seen['model']}, reported by the provider; validation "
                     f"{'ok' if rec['check']['validation']['ok'] else 'failed'}), recorded in `{entry['liveRecord']}`")
    return "; ".join(kinds) or "none"


def command(entry: dict[str, Any]) -> str:
    be = [t for t in entry["tests"] if t.startswith("tests/backend/")]
    fe = [t for t in entry["tests"] if t.startswith("tests/frontend/")]
    out = []
    if be:
        out.append(".venv/bin/python -m pytest -q " + " ".join(be))
    for t in fe:
        spec, title = t.split("::", 1)
        out.append(f"cd frontend && npx playwright test {Path(spec).name} -g {json.dumps(re.escape(title[:60]))}")
    return "\n".join(out)


def verdict(entry: dict[str, Any], results: dict[str, tuple[str, str]], e2e: bool) -> tuple[str, str, str]:
    """(verdict, observed, first divergence)"""
    ran = []
    for t in entry["tests"]:
        if t.startswith("tests/frontend/") and not e2e:
            ran.append((t, "not run", "browser tests not run (--no-e2e)"))
            continue
        hit = results.get(t) or next((v for k, v in results.items() if k.startswith(t)), None)
        ran.append((t, *(hit or ("missing", "the test was not found in the results"))))
    passed = [t for t, s, _ in ran if s == "passed"]
    observed = f"{len(passed)}/{len(ran)} evidence tests passed" if ran else "no test"
    bad = next(((t, s, m) for t, s, m in ran if s != "passed"), None)
    if entry.get("outOfScope"):
        if bad is not None and bad[1] != "not run":  # the portion this host supports must hold
            return "failed", observed, f"{bad[0]} {bad[1]}: {bad[2]}"
        return "out of scope", observed + " (the supported portion)" if ran else "not run", entry["outOfScope"]
    if entry.get("unavailable"):
        return "unavailable", observed, entry["unavailable"]
    if bad is not None:
        if bad[1] == "not run":
            return "unavailable", observed, f"{bad[0]}: {bad[2]}"
        return "failed", observed, f"{bad[0]} {bad[1]}: {bad[2]}"
    if entry.get("gap"):
        return "failed", observed + "; the evidence does not reach the whole case", "evidence gap: " + entry["gap"]
    if not ran:
        return "failed", observed, "no evidence"
    return "passed", observed, ""


def main() -> int:
    ap = argparse.ArgumentParser(description="Qualify the V7 requirements package case by case.")
    ap.add_argument("--package", type=Path, default=ROOT / "requirements" / "20261212" / "Agent_System_V7")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--no-e2e", action="store_true", help="skip the browser tests (their cases become unavailable)")
    ap.add_argument("--junit", type=Path, help="use this pytest junit XML instead of running pytest")
    ap.add_argument("--playwright-json", type=Path, help="use this Playwright JSON report instead of running it")
    a = ap.parse_args()
    cmap = json.loads(MAP.read_text("utf-8"))
    known = cases(a.package)
    if set(known) != set(cmap):
        print(f"case map and Cases.csv disagree: only in Cases.csv {sorted(set(known) - set(cmap))}, "
              f"only in the map {sorted(set(cmap) - set(known))}", file=sys.stderr)
        return 2
    a.out.mkdir(parents=True, exist_ok=True)
    tests = sorted({t for e in cmap.values() for t in e["tests"]})
    junit = a.junit or a.out / "backend.xml"
    if not a.junit:
        run_pytest(sorted({t for t in tests if t.startswith("tests/backend/")}), junit)
    results = pytest_results(junit)
    e2e = not a.no_e2e
    if e2e:
        pw = a.playwright_json or a.out / "playwright.json"
        if not a.playwright_json:
            run_playwright(sorted({Path(t.split("::")[0]).name for t in tests if t.startswith("tests/frontend/")}), pw)
        results |= playwright_results(pw)
    head = git("rev-parse", "--short", "HEAD")
    dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    env = {"revision": head + (" + uncommitted changes" if dirty else ""), "os": platform.platform(),
           "python": platform.python_version(),
           "node": subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip(),
           "simulated": SIMULATED}
    records = []
    for cid in known:
        e, c = cmap[cid], known[cid]
        v, obs, div = verdict(e, results, e2e)
        records.append({"case": cid, "suite": c["suite"], "module": c["module"], "source": c["source"],
                        "mode": mode(e), "revision": env["revision"], "command": command(e),
                        "stimulus": c["stimulus"], "expected": c["expected"], "observed": obs, "verdict": v,
                        "firstDivergence": div, "evidence": e["tests"] + ([e["liveRecord"]] if e.get("liveRecord") else [])})
    counts: dict[str, int] = {}
    for r in records:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    (a.out / "report.json").write_text(json.dumps({"environment": env, "counts": counts, "cases": records}, indent=1,
                                                  ensure_ascii=False))
    md = ["# V7 qualification report\n", f"Revision {env['revision']} · {env['os']} · Python {env['python']} · "
          f"Node {env['node']}\n", "Simulated services:\n", *[f"- {s}" for s in SIMULATED], "",
          "Totals: " + ", ".join(f"{k} {n}" for k, n in sorted(counts.items())) + f" (of {len(records)})\n",
          "| Case | Verdict | Mode | Observed | First divergence |", "|---|---|---|---|---|"]
    for r in records:
        md.append(f"| {r['case']} | {r['verdict']} | {r['mode']} | {r['observed']} | "
                  f"{r['firstDivergence'].replace('|', '/') or '—'} |")
    md += ["", "## Records", ""]
    for r in records:
        md += [f"### {r['case']} ({r['suite']}, {r['source']})", "", f"- **Verdict:** {r['verdict']}",
               f"- **Mode:** {r['mode']}", f"- **Revision and environment:** {r['revision']}, {env['os']}",
               f"- **Stimulus:** {r['stimulus']}", f"- **Expected:** {r['expected']}", f"- **Observed:** {r['observed']}",
               f"- **First divergence:** {r['firstDivergence'] or 'none'}",
               "- **Command:**", "", "```", r["command"] or "(none)", "```",
               "- **Evidence:** " + (", ".join(f"`{t}`" for t in r["evidence"]) or "none"), ""]
    (a.out / "report.md").write_text("\n".join(md) + "\n")
    print(f"{len(records)} cases: " + ", ".join(f"{k} {n}" for k, n in sorted(counts.items())))
    print(f"report: {a.out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
