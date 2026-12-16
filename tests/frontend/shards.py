"""Split the Playwright specs into shards for scripts/test.sh --e2e (each shard: its own e2e server on its own port).

    shards.py plan N BASE_PORT    one line per shard: "<port> <labels> <filter> <filter>…" (labels: comma-separated
                                  spec names, filters: absolute spec paths, or path:line for the tests of a part)
    shards.py record DIR          merge the shards' JSON reports (DIR/shard-*/report.json) into the duration history
    shards.py check DIR           exit 1 when a test of DIR/list.json is in no shard's report

A spec is split only at its "e2e shard split" comments (a serial file's tests use what the earlier ones made; the
comment marks a test that needs nothing before it). Parts are balanced by the durations of the last run
(test-results/e2e-durations.json, shared out by number of tests), or by their number of tests without history.
"""
from __future__ import annotations

import json
import re
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPECS = ROOT / "tests" / "frontend"
HISTORY = ROOT / "test-results" / "e2e-durations.json"
SECONDS_PER_TEST = 5.0  # a spec without history: its number of tests times this
TEST_RE = re.compile(r"^\s*test(?:\.(?:only|fixme|fail|slow))?\(")
SPLIT = "e2e shard split"


def _history() -> dict[str, float]:
    try:
        return {k: float(v) for k, v in json.loads(HISTORY.read_text()).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def _parts(spec: Path) -> list[list[int]]:
    """The line numbers of the spec's tests, one list per part (one part when the spec has no split comment)."""
    parts: list[list[int]] = [[]]
    split = False
    for n, line in enumerate(spec.read_text("utf-8").splitlines(), 1):
        if line.lstrip().startswith("//") and SPLIT in line:
            split = True
        elif TEST_RE.match(line):
            if split and parts[-1]:
                parts.append([])
            split = False
            parts[-1].append(n)
    return parts


def _units(history: dict[str, float]) -> list[tuple[float, str, list[str]]]:
    """(weight, label, Playwright filters) of every spec or part of one."""
    units = []
    for spec in sorted(SPECS.glob("*.spec.ts")):
        parts = _parts(spec)
        total = max(1, sum(len(p) for p in parts))
        whole = history.get(spec.name, total * SECONDS_PER_TEST)
        if len(parts) == 1:
            units.append((whole, spec.name, [str(spec)]))
            continue
        for i, part in enumerate(parts, 1):
            units.append((whole * len(part) / total, f"{spec.name}[{i}/{len(parts)}]", [f"{spec}:{n}" for n in part]))
    return units


def _free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def plan(n: int, base: int) -> list[tuple[int, list[str], list[str]]]:
    units = sorted(_units(_history()), key=lambda u: (-u[0], u[1]))
    n = max(1, min(n, len(units)))
    bins: list[list] = [[0.0, [], []] for _ in range(n)]
    for weight, label, filters in units:  # longest first, each to the shard with the least work (then fewest specs)
        b = min(bins, key=lambda b: (b[0], len(b[1])))
        b[0] += weight
        b[1].append(label)
        b[2].extend(filters)
    ports: list[int] = []
    port = base
    while len(ports) < n:
        if _free(port):
            ports.append(port)
        port += 1
    # never a shard without filters: Playwright would run every test in it
    return [(ports[i], bins[i][1], bins[i][2]) for i in range(n) if bins[i][2]]


def _durations(suite: dict, out: dict[str, float], failed: set[str], file: str | None = None) -> None:
    file = suite.get("file", file)
    name = Path(file).name if file else ""
    for spec in suite.get("specs", []):
        for test in spec.get("tests", []):
            if test.get("status") == "unexpected":
                failed.add(name)
            for result in test.get("results", []):
                out[name] = out.get(name, 0.0) + result.get("duration", 0) / 1000
    for child in suite.get("suites", []):
        _durations(child, out, failed, file)


def record(run_dir: Path) -> None:
    """Keep the new durations of the specs without failures (a failure in a serial file skips the rest of it). The
    parts of a split spec ran in several shards: their durations are added up."""
    history = _history()
    new: dict[str, float] = {}
    failed: set[str] = set()
    for report in sorted(run_dir.glob("shard-*/report.json")):
        try:
            data = json.loads(report.read_text())
        except (OSError, ValueError):
            continue
        for suite in data.get("suites", []):
            _durations(suite, new, failed)
    history.update({k: round(v, 1) for k, v in new.items() if k and k not in failed})
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(dict(sorted(history.items())), indent=1) + "\n")


def _tests(suite: dict, out: set[tuple[str, int, str]]) -> None:
    for spec in suite.get("specs", []):
        out.add((Path(spec.get("file", "")).name, spec.get("line", 0), spec.get("title", "")))
    for child in suite.get("suites", []):
        _tests(child, out)


def check(run_dir: Path) -> int:
    """Every test of DIR/list.json (`playwright test --list --reporter=json`) is in exactly one shard's report: a
    shard that leaves tests out (a filter that matched nothing) or repeats others' (no filter: Playwright then runs
    every test) must not pass as green."""
    listed: set[tuple[str, int, str]] = set()
    ran: dict[tuple[str, int, str], int] = {}
    for suite in json.loads((run_dir / "list.json").read_text()).get("suites", []):
        _tests(suite, listed)
    for report in sorted(run_dir.glob("shard-*/report.json")):
        try:
            data = json.loads(report.read_text())
        except (OSError, ValueError):
            continue
        tests: set[tuple[str, int, str]] = set()
        for suite in data.get("suites", []):
            _tests(suite, tests)
        for t in tests:
            ran[t] = ran.get(t, 0) + 1
    missing = sorted(listed - ran.keys())
    for file, line, title in missing:
        print(f"  not run by any shard: {file}:{line} › {title}")
    repeated = sorted(t for t, n in ran.items() if n > 1)
    for file, line, title in repeated:
        print(f"  run by {ran[(file, line, title)]} shards: {file}:{line} › {title}")
    return 1 if missing or repeated else 0


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "plan":
        for port, labels, filters in plan(int(argv[1]), int(argv[2])):
            print(port, ",".join(labels), *filters)
        return 0
    if len(argv) == 2 and argv[0] == "record":
        record(Path(argv[1]))
        return 0
    if len(argv) == 2 and argv[0] == "check":
        return check(Path(argv[1]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
