"""Command line: run the fixtures through the executor, validate a definition or project file, print the shipped JSON
Schemas and release manifests.

    .venv/bin/python -m backend.app.workflows run-fixtures [NAME ...] [--release reference@4|reference@1|<native release>|all] [--json]
    .venv/bin/python -m backend.app.workflows validate FILE.json
    .venv/bin/python -m backend.app.workflows schema workflow-schema-2|workflow-schema-1|layout|project
    .venv/bin/python -m backend.app.workflows manifest [--release reference@4]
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
from . import fixtures4 as fx4
from . import oracle, schema
from .definition import parse, prepare
from .engine import Engine
from .native import catalogue as ncat
from .registry import CURRENT_RELEASE, LEGACY_RELEASE, default_releases

# what each legacy (reference@1) fixture must end with; reference@4 fixtures declare theirs ("expected")
EXPECTED = {"wiki": ("completed", "approved"), "wiki-stale-approval": ("completed", "approved"),
            "wiki-unchanged": ("partial", "unresolved_evidence"), "wiki-overreach": ("completed", "approved"),
            "wiki-injection": ("completed", "approved"), "perf": ("completed", "target_met"),
            "perf-rejected": ("completed", "target_met"), "perf-post-merge-fail": ("blocked", "post_merge_verification_failed"),
            "perf-timeout": ("blocked", "merge_timeout"), "perf-changed-head": ("blocked", "unvalidated_merge"),
            "perf-target-met": ("completed", "target_met")}


def catalogue(release: str) -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = []
    if release in (CURRENT_RELEASE, "all"):
        out += [(n, fx4) for n in fx4.FIXTURES]
    if release in (LEGACY_RELEASE, "all"):
        out += [(n, fx) for n in fx.FIXTURES]
    # the native fixtures (schema 3 / 4): each runs the release its workflow names
    out += [(n, ncat) for n in ncat.FIXTURES if release == "all" or ncat.definition_for(n)["registry"] == release]
    return out


def expected(n: str, cat: object) -> tuple[str, str] | None:
    if cat is fx4:
        e = fx4.FIXTURES[n].get("expected")
        return (e[0], e[1]) if e else None
    if cat is ncat:
        e = ncat.FIXTURES[n].get("expected")
        return (e["status"], e.get("exitReason")) if e else None
    return EXPECTED.get(n)


async def run_fixtures(names: list[str], release: str, as_json: bool) -> int:
    known = dict(catalogue("all"))
    bad = [n for n in names if n not in known]
    if bad:
        print(f"unknown fixture(s): {', '.join(bad)}; known: {', '.join(known)}", file=sys.stderr)
        return 2
    todo = [(n, known[n]) for n in names] if names else catalogue(release)
    with tempfile.TemporaryDirectory(prefix="waw-workflows-") as tmp:
        db = Database(Path(tmp) / "fixtures.sqlite3")
        db.migrate()
        eng = Engine(db)
        failures, report = 0, []
        for n, cat in todo:
            rid = await cat.run_fixture(eng, n)  # type: ignore[attr-defined]
            with db.read() as s:
                r = s.get(WfRun, rid)
                assert r is not None
                trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
                got = (r.status, r.exit_reason)
                want = expected(n, cat)
                ok = want is None or got == want
                entry = {"fixture": n, "release": r.release, "title": cat.FIXTURES[n]["title"],  # type: ignore[attr-defined]
                         "status": r.status, "exitReason": r.exit_reason, "expected": list(want) if want else None,
                         "iteration": r.iteration, "error": r.error,
                         "trace": [f"{t.kind} i{t.iteration} {f'{t.loop_node}.' if t.loop_node else ''}{t.node or ''} "
                                   f"{t.outcome or ''} {t.note or ''}".strip() for t in trs]}
            if (oracle.TRACES_DIR / f"{n}.json").is_file():
                div = oracle.first_divergence(oracle.load(n), oracle.rows(db, rid))
                entry["oracle"] = "match" if div is None else oracle.describe(div)
                ok = ok and div is None
            entry["ok"] = ok
            failures += not ok
            report.append(entry)
            if not as_json:
                print(f"{'PASS' if ok else 'FAIL'} {n} [{entry['release']}]: {got[0]} / {got[1]} at iteration {entry['iteration']}"
                      + ("" if not want or got == want else f" (expected {want[0]} / {want[1]})")
                      + (f" · trace oracle: {entry['oracle']}" if "oracle" in entry else ""))
                for line in entry["trace"]:
                    print("    " + line)
        if as_json:
            print(json.dumps(report, indent=1))
        print(f"{len(todo) - failures}/{len(todo)} fixtures as expected (synthetic data)", file=sys.stderr)
        return 1 if failures else 0


def validate_file(path: str) -> int:
    d, p = parse(Path(path).read_text("utf-8"))
    if isinstance(d, dict) and "workflow.json" in d:
        lay = d.get("layout.json")
        for e in schema.check(lay, "layout") if isinstance(lay, dict) else []:
            print(f"error layout.json {e['path']}: {e['message']}")
        d = d["workflow.json"]
    elif isinstance(d, dict) and "definition" in d and "nodes" not in d:
        d = d["definition"]
    errors = list(p.errors)
    # schema 3 / 4: the closed grammar (native/grammar.py) is authoritative; no JSON Schema ships for it yet
    if not errors and not (isinstance(d, dict) and d.get("schemaVersion") in (3, 4)):
        errors += [dict(e, path=e["path"]) for e in schema.check(d, schema.for_definition(d))]
    if not errors:
        d2, q = prepare(d, default_releases())
        errors += q.errors
        for w in q.warnings:
            print(f"warning {w['path']}: {w['message']}")
    for e in errors:
        print(f"error {e['path']}: {e['message']}")
    print("valid" if not errors else f"{len(errors)} error(s)")
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.app.workflows")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run-fixtures", help="run the deterministic fixtures through the executor")
    r.add_argument("names", nargs="*")
    r.add_argument("--release", default="all", choices=[CURRENT_RELEASE, LEGACY_RELEASE, *sorted(ncat.release_names()), "all"])
    r.add_argument("--json", action="store_true")
    v = sub.add_parser("validate", help="validate a definition, an export bundle or a portable project file")
    v.add_argument("file")
    sc = sub.add_parser("schema", help="print a shipped JSON Schema")
    sc.add_argument("name", choices=schema.NAMES)
    m = sub.add_parser("manifest", help="print a registry release manifest and its digest")
    m.add_argument("--release", default=CURRENT_RELEASE)
    a = ap.parse_args(argv)
    if a.cmd == "run-fixtures":
        return asyncio.run(run_fixtures(a.names, a.release, a.json))
    if a.cmd == "schema":
        print(json.dumps(schema.load(a.name), indent=2))
        return 0
    if a.cmd == "manifest":
        reg = default_releases().get(a.release)
        if reg is None:
            print(f"no release {a.release}; approved: {', '.join(default_releases())}", file=sys.stderr)
            return 2
        print(json.dumps({"digest": reg.digest, "manifest": reg.manifest()}, indent=1))
        return 0
    return validate_file(a.file)


if __name__ == "__main__":
    sys.exit(main())
