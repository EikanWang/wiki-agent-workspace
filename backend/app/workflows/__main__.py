"""Command line: run the fixtures through the executor, or validate a definition file.

    .venv/bin/python -m backend.app.workflows run-fixtures [NAME ...] [--json]
    .venv/bin/python -m backend.app.workflows validate FILE.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from sqlalchemy import select

from ..db import Database
from ..models import WfRun, WfTransition
from . import fixtures as fx
from .definition import validate
from .engine import Engine
from .registry import default_registry

# what each fixture must end with (the acceptance outcome of docs/WORKFLOWS.md)
EXPECTED = {"wiki": ("completed", "approved"), "wiki-stale-approval": ("completed", "approved"),
            "wiki-unchanged": ("partial", "unresolved_evidence"), "wiki-overreach": ("completed", "approved"),
            "wiki-injection": ("completed", "approved"), "perf": ("completed", "target_met"),
            "perf-rejected": ("completed", "target_met"), "perf-post-merge-fail": ("blocked", "post_merge_verification_failed"),
            "perf-timeout": ("blocked", "merge_timeout"), "perf-changed-head": ("blocked", "unvalidated_merge"),
            "perf-target-met": ("completed", "target_met")}


async def run_fixtures(names: list[str], as_json: bool) -> int:
    bad = [n for n in names if n not in fx.FIXTURES]
    if bad:
        print(f"unknown fixture(s): {', '.join(bad)}; known: {', '.join(fx.FIXTURES)}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="waw-workflows-") as tmp:
        db = Database(Path(tmp) / "fixtures.sqlite3")
        db.migrate()
        eng = Engine(db)
        failures, report = 0, []
        for n in names:
            rid = await fx.run_fixture(eng, n)
            with db.read() as s:
                r = s.get(WfRun, rid)
                assert r is not None
                trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
                got = (r.status, r.exit_reason)
                ok = got == EXPECTED.get(n, got)
                failures += not ok
                entry = {"fixture": n, "title": fx.FIXTURES[n]["title"], "status": r.status, "exitReason": r.exit_reason,
                         "iteration": r.iteration, "ok": ok, "error": r.error,
                         "trace": [f"{t.kind} i{t.iteration} {t.node or ''} {t.outcome or ''} {t.note or ''}".strip() for t in trs]}
            report.append(entry)
            if not as_json:
                print(f"{'PASS' if ok else 'FAIL'} {n}: {got[0]} / {got[1]} at iteration {entry['iteration']}"
                      + ("" if ok else f" (expected {EXPECTED[n][0]} / {EXPECTED[n][1]})"))
                for line in entry["trace"]:
                    print("    " + line)
        if as_json:
            print(json.dumps(report, indent=1))
        print(f"{len(names) - failures}/{len(names)} fixtures as expected (synthetic data)", file=sys.stderr)
        return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.app.workflows")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run-fixtures", help="run the deterministic fixtures through the executor")
    r.add_argument("names", nargs="*")
    r.add_argument("--json", action="store_true")
    v = sub.add_parser("validate", help="validate a definition (or an export bundle) file")
    v.add_argument("file")
    a = ap.parse_args(argv)
    if a.cmd == "run-fixtures":
        return asyncio.run(run_fixtures(a.names or list(fx.FIXTURES), a.json))
    d = json.loads(Path(a.file).read_text("utf-8"))
    d = d["definition"] if "definition" in d and "nodes" not in d else d
    p = validate(d, default_registry())
    for e in p.errors:
        print(f"error {e['path']}: {e['message']}")
    for w in p.warnings:
        print(f"warning {w['path']}: {w['message']}")
    print("valid" if not p.errors else f"{len(p.errors)} error(s)")
    return 1 if p.errors else 0


if __name__ == "__main__":
    sys.exit(main())
