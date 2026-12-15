"""Assemble the U01 trace receipts: read the template TraceEvidence.csv from the handoff, the receipts in
../receipts (JUnit XML of the Studio backend and browser tests, the M0 transcript, the candidate manifests, the
known gaps) and the planned status of every row in trace_map.py; write ../TraceEvidence.csv and
../receipts/index.json, then run the handoff's checker and record its output.

A row is `pass` only when it is planned as pass, every test it cites is present in the JUnit results and passed,
and every M0 transcript section it cites shows the expected observation (every first-run record section it cites,
from ../receipts/first-run.txt, ends `[exit 0]`). Otherwise a planned pass becomes `fail`
with the failing test or section named. Human rows are copied unchanged.

Usage: python3 -B assemble.py HANDOFF_ROOT"""
import csv
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import trace_map

HERE = Path(__file__).resolve().parent
MS1 = HERE.parent
REC = MS1 / "receipts"
CSV_OUT = MS1 / "TraceEvidence.csv"
INDEX = REC / "index.json"
CHECKER_OUT = REC / "checker-output.txt"
REVIEWER = "integrator-agent (self-check by the implementing agent; independent review pending)"
GAPS = "known-gaps.md"
FREEZE = "NATIVE/FREEZE"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def utc(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def junit(path: Path, e2e: bool) -> dict[str, tuple[str, str]]:
    """{test reference: (outcome, locator)} with outcome passed / failed / skipped."""
    out = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        cls, name = case.get("classname", ""), case.get("name", "")
        outcome = "passed"
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        elif case.find("skipped") is not None:
            outcome = "skipped"
        if e2e:
            ref = "e2e:" + re.sub(r"^.*? › ", "", name)
        else:
            parts = cls.split(".")
            # tests.backend.test_x[.Class] -> tests/backend/test_x.py[::Class]
            i = next(k for k, p in enumerate(parts) if p.startswith("test_"))
            ref = "/".join(parts[:i + 1]) + ".py::" + "::".join(parts[i + 1:] + [name])
        out[ref] = (outcome, f"testcase classname={cls!r} name={name!r}")
    return out


def m0_sections(text: str) -> dict[str, str]:
    out, cur = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            cur = line
            out[cur] = ""
        elif cur:
            out[cur] += line + "\n"
    return out


def m0_check(head: str, body: str) -> bool:
    """The observation each transcript section must show."""
    if "bootstrap into an empty directory" in head:
        return "Created 15 M0 files" in body and "generated source files: 15" in body
    if head.endswith("## F01 doctor"):
        return '"json": true' in body and "[exit 0]" in body
    if "two initializations" in head:
        stores = set(re.findall(r'"schema": 2, "store": "([0-9a-f]+)"', body))
        return len(stores) == 1 and body.count('"schema": 2') == 3 and "[exit 1]" not in body
    if "the M0 test suite" in head:
        return "Ran 8 tests" in body and "\nOK" in body
    if "two restarts" in head:
        return (body.count('"result": 8, "events": [{"seq": 1, "kind": "queued"}, {"seq": 2, "kind": "completed"}]') == 2
                and body.count("stopped]") == 3)
    if "identical replay" in head:
        ids = re.findall(r'\{"id": "([0-9a-f]+)"\}', body)
        return len(ids) == 1 and "key already used with another value" in body and "[exit 1]" in body
    if "browser probe" in head:
        m = re.search(r'browser: (\{.*\})', body)
        if not m:
            return False
        b = json.loads(m.group(1))
        return (b["result"] == "13" and b["events"] == ["queued", "completed"] and not b["errors"]
                and f'"id": "{b["id"]}", "value": 12' in body and '"result": 13' in body)
    if "Candidate (separate)" in head:
        return (body.count('"schema": 7') == 3 and '"externalEffects": false' in body
                and all(f'{s} projects: {{"projects": []}}' in body for s in ("author-wiki", "author-perf")))
    return "[exit 0]" in body


def gap_sections(text: str) -> set[str]:
    return {line[3:].strip() for line in text.splitlines() if line.startswith("## ")}


def main(handoff: Path) -> int:
    template = handoff / "milestones/MS1/TraceEvidence.csv"
    with template.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames
        rows = list(reader)
    build = sha(REC / "build-manifest.json")
    catalog = sha(REC / "catalog-manifest.json")
    source = json.loads((REC / "build-manifest.json").read_text())
    tests = {**junit(REC / "studio-pytest.xml", False), **junit(REC / "studio-e2e.xml", True)}
    m0_text = (REC / "m0-transcript.txt").read_text()
    m0 = m0_sections(m0_text)
    first = REC / "first-run.txt"
    firstrun = m0_sections(first.read_text()) if first.exists() else {}
    gaps = gap_sections((REC / GAPS).read_text())
    if not CHECKER_OUT.exists():
        CHECKER_OUT.write_text("pending\n")
    digests: dict[str, str] = {}

    def art(name: str, locator: str) -> dict[str, str]:
        if name not in digests:
            digests[name] = sha(REC / name)
        return {"path": "receipts/" + name, "sha256": digests[name], "locator": locator}

    index_rows: dict[str, dict] = {}
    counts: dict[str, int] = {}
    out_rows = []
    for row in rows:
        if row["rule"] == "human":
            out_rows.append(row)
            continue
        planned, refs, actual = trace_map.ROWS[row["id"]]
        artifacts, cited, problems = [], [], []
        for ref in refs:
            if isinstance(ref, tuple) and ref[0] == "m0":
                ok = ref[1] in m0 and m0_check(ref[1], m0[ref[1]])
                artifacts.append(art("m0-transcript.txt", f"section {ref[1]!r}"))
                cited.append({"m0": ref[1], "outcome": "observed" if ok else "not observed"})
                if not ok:
                    problems.append(f"M0 transcript section {ref[1]!r} does not show the expected observation")
            elif isinstance(ref, tuple) and ref[0] == "firstrun":
                ok = ref[1] in firstrun and firstrun[ref[1]].rstrip().endswith("[exit 0]")
                if first.exists():
                    artifacts.append(art("first-run.txt", f"section {ref[1]!r}"))
                cited.append({"firstrun": ref[1], "outcome": "observed" if ok else "not observed"})
                if not ok:
                    problems.append(f"first-run record section {ref[1]!r} is missing or does not end [exit 0]")
            elif isinstance(ref, tuple) and ref[0] == "manifests":
                artifacts.append(art("build-manifest.json", f"whole file (buildSha256 {build})"))
                artifacts.append(art("catalog-manifest.json", f"whole file (catalogSha256 {catalog})"))
                artifacts.append(art("checker-output.txt", "whole file"))
            elif isinstance(ref, tuple) and ref[0] == "gaps":
                if ref[1] not in gaps:
                    raise SystemExit(f"{row['id']}: no section {ref[1]!r} in {GAPS}")
                artifacts.append(art(GAPS, f"section '## {ref[1]}'"))
            else:
                hits = {k: v for k, v in tests.items() if k == ref or k.startswith(ref + "[")}
                if not hits:
                    problems.append(f"{ref} has no result in the JUnit receipts")
                    cited.append({"test": ref, "outcome": "missing"})
                for k, (outcome, loc) in sorted(hits.items()):
                    xml = "studio-e2e.xml" if k.startswith("e2e:") else "studio-pytest.xml"
                    artifacts.append(art(xml, loc))
                    cited.append({"test": k, "outcome": outcome})
                    if outcome != "passed":
                        problems.append(f"{k} {outcome}")
        status = planned
        if planned == "pass" and problems:
            status = "fail"
        text = actual
        if problems:
            text += " Observed problems on this build: " + "; ".join(problems) + "."
        if status == "unverified":
            text = "Unverified: " + text
        elif status == "blocked":
            text = "Blocked: " + text
        elif status == "fail" and planned != "pass":
            text = "Fail: " + text
        observed = utc(max((REC / n).stat().st_mtime for n in ("m0-transcript.txt", "studio-pytest.xml",
                                                                  "studio-e2e.xml", "first-run.txt")
                           if (REC / n).exists()))
        counts[status] = counts.get(status, 0) + 1
        filled = dict(row, status=status, actual=text, buildSha256=build, catalogSha256=catalog,
                      evidenceRef="receipts/index.json", reviewer=REVIEWER, observedAtUtc=observed, exclusionRef="")
        out_rows.append(filled)
        uniq = []
        for a in artifacts:
            if a not in uniq:
                uniq.append(a)
        index_rows[row["id"]] = {"status": status, "actual": text, "reviewer": REVIEWER, "observedAtUtc": observed,
                                 "exclusionRef": "", "planned": planned, "cited": cited, "artifacts": uniq}
    freeze = index_rows.get(FREEZE)
    if freeze is not None and freeze["planned"] == "pass":
        # the frozen build is accepted only when every other technical row passes and no test of either suite failed
        open_rows = sorted(i for i, r in index_rows.items() if i != FREEZE and r["status"] != "pass")
        failed = sorted(k for k, (outcome, _) in tests.items() if outcome == "failed")
        why = ([f"technical rows not pass: {', '.join(open_rows)}"] if open_rows else []) + (
            [f"failed tests: {', '.join(failed)}"] if failed else [])
        if why and freeze["status"] == "pass":
            text = freeze["actual"] + " Observed problems on this build: " + "; ".join(why) + "."
            freeze.update(status="fail", actual=text)
            counts["pass"] -= 1
            counts["fail"] = counts.get("fail", 0) + 1
            for r in out_rows:
                if r["id"] == FREEZE:
                    r.update(status="fail", actual=text)
    index = {"milestone": "MS1", "buildSha256": build, "catalogSha256": catalog,
             "sourceRevision": source["sourceRevision"], "dirty": source["dirty"],
             "counts": dict(sorted(counts.items())), "rows": index_rows}
    raw = (json.dumps(index, indent=1, ensure_ascii=False) + "\n").encode()
    INDEX.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    with CSV_OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for r in out_rows:
            if r["rule"] != "human":
                r["artifactSha256"] = digest
            w.writerow(r)
    print(json.dumps({"buildSha256": build, "catalogSha256": catalog, "counts": counts}))
    return 0


ORDER = ("fail", "blocked", "unverified", "pass")


def rollup(ids: list[str], index: dict) -> tuple[str, str, list[str]]:
    """The status of a group of trace rows (the worst of them), a count summary and the gap sections they cite."""
    sts = [index["rows"][i]["status"] for i in ids]
    worst = min(sts, key=ORDER.index)
    summary = ", ".join(f"{sts.count(s)} {s}" for s in ORDER if sts.count(s))
    gaps = []
    for i in ids:
        for a in index["rows"][i]["artifacts"]:
            if a["path"] == "receipts/" + GAPS and a["locator"] not in gaps:
                gaps.append(a["locator"])
    return worst, summary, gaps


def tests_of(ids: list[str], index: dict) -> list[str]:
    out = []
    for i in ids:
        for c in index["rows"][i]["cited"]:
            ref = c.get("test") or ("m0 " + c["m0"] if "m0" in c else
                                    "first-run " + c["firstrun"] if "firstrun" in c else None)
            if ref and ref not in out:
                out.append(ref)
    return out


def anchor(locator: str) -> str:
    name = locator.split("## ", 1)[1].rstrip("'")
    return "receipts/known-gaps.md#" + re.sub(r"[^a-z0-9 -]", "", name.lower()).replace(" ", "-")


def forms(handoff: Path) -> None:
    """Fill Evidence.csv, Acceptance.csv and NL_Acceptance.csv from the trace results; human rows stay blank."""
    index = json.loads(INDEX.read_text())
    idx_sha = sha(INDEX)
    build, catalog = index["buildSha256"], index["catalogSha256"]
    when = next(iter(index["rows"].values()))["observedAtUtc"]
    with (handoff / "milestones/MS1/TraceEvidence.csv").open(encoding="utf-8-sig", newline="") as f:
        trace = list(csv.DictReader(f))
    by_task: dict[str, list[str]] = {}
    for r in trace:
        if r["rule"] != "human":
            by_task.setdefault(r["task"], []).append(r["id"])

    def fill(name: str, update) -> None:
        with (handoff / "milestones/MS1" / name).open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            cols, rows = reader.fieldnames, list(reader)
        with (MS1 / name).open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow(update(r) or r)

    def ev(r):
        ids = by_task.get(r["task"])
        if not ids:  # U02, U03: the human trial and review
            return None
        st, summary, gaps = rollup(ids, index)
        actual = (index["rows"][ids[0]]["actual"] if len(ids) == 1
                  else f"{len(ids)} trace rows ({' '.join(ids)}): {summary}. Each row's observation is in TraceEvidence.csv.")
        return dict(r, status=st, reviewer=REVIEWER, buildSha256=build, catalogSha256=catalog, observedAtUtc=when,
                    runOrTestRef=" ".join(tests_of(ids, index)), actual=actual, artifact="receipts/index.json",
                    artifactSha256=idx_sha, defectRef=" ".join(anchor(g) for g in gaps))

    def acc(r):
        ids = [i for i in r["cases"].split() if i in index["rows"]]
        if not ids:  # MS1-A09, MS1-A10: human rows only
            return None
        st, summary, gaps = rollup(ids, index)
        return dict(r, status=st, actual=f"{len(ids)} technical trace rows: {summary}. See TraceEvidence.csv.",
                    buildSha256=build, evidenceRef="receipts/index.json", reviewer=REVIEWER,
                    defectRef=" ".join(anchor(g) for g in gaps))

    def nl(r):
        key = "NL/" + r["id"]
        if key not in index["rows"]:  # HU-01, HU-02
            return None
        row = index["rows"][key]
        return dict(r, status=row["status"], observed=row["actual"], buildSha256=build,
                    evidenceRef="receipts/index.json", reviewer=REVIEWER)

    fill("Evidence.csv", ev)
    fill("Acceptance.csv", acc)
    fill("NL_Acceptance.csv", nl)


def check(handoff: Path) -> str:
    build, catalog = sha(REC / "build-manifest.json"), sha(REC / "catalog-manifest.json")
    cmd = ["python3", "-B", "checks/review_evidence.py", "MS1", "--candidate-only", "--build", build,
           "--catalog", catalog, "--file", str(CSV_OUT)]
    p = subprocess.run(cmd, cwd=handoff, capture_output=True, text=True)
    shown = " ".join(cmd[:6] + ["<buildSha256>", "--catalog", "<catalogSha256>", "--file", "docs/studio/ms1/TraceEvidence.csv"])
    return (f"$ (cd HANDOFF_ROOT && {shown})\nbuildSha256 {build}\ncatalogSha256 {catalog}\n"
            f"{p.stdout}{p.stderr}[exit {p.returncode}]\n")


def structure(handoff: Path) -> str:
    """The checker's index and artifact checks on every technical row, with its pass-only status gate left out:
    shows the receipts are well formed even though the candidate-only check stops at the first non-pass row."""
    sys.path.insert(0, str(handoff / "checks"))
    import review_evidence as rv
    entries = rv.read_rows(CSV_OUT)
    reviewed = {k: r for k, r in entries.items() if r["rule"] != "human"}
    build, catalog = sha(REC / "build-manifest.json"), sha(REC / "catalog-manifest.json")
    try:
        rv.check_indices(CSV_OUT.resolve(), reviewed, "MS1", build, catalog)
        return f"index and artifact checks passed for {len(reviewed)} technical rows\n"
    except ValueError as e:
        return f"index and artifact checks FAILED: {e}\n"


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    main(root)
    first = check(root)
    CHECKER_OUT.write_text(first)
    main(root)  # again, with the checker's output as an artifact of NATIVE/FREEZE
    second = check(root)
    if second != first:
        CHECKER_OUT.write_text(second)
        raise SystemExit("the checker output changed between passes")
    (REC / "structure-check.txt").write_text(structure(root))
    forms(root)
    print(first, end="")
    print((REC / "structure-check.txt").read_text(), end="")
