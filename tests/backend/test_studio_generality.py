"""Agent Studio platform core is domain-free: no workflow, fixture or scenario name appears in the engine wrapper,
compiler, scheduler, routes, core capabilities or the Studio UI. Scenario knowledge lives only in the harness, in
the domain capability packs (`impls/<pack>.py`, `catalog/<pack>.json`) and in the evidence."""
from pathlib import Path
import re

REPO = Path(__file__).resolve().parents[2]
STUDIO = REPO / "backend" / "app" / "studio"
# Every platform module is checked, including ones added later: the top-level Studio modules, the core pack and
# every Studio UI file. Domain packs (`impls/<pack>.py`, `catalog/<pack>.json`) are the only exception.
CORE = sorted([*STUDIO.glob("*.py"), STUDIO / "impls" / "__init__.py", STUDIO / "impls" / "core.py",
               STUDIO / "impls" / "expr.py", STUDIO / "catalog" / "core.json"])
COMPONENTS = REPO / "frontend" / "src" / "components"
UI = sorted([COMPONENTS / "AgentStudio.tsx", COMPONENTS / "agentStudioApi.ts",
             *(COMPONENTS / "studio").glob("**/*.ts*"), *COMPONENTS.glob("Studio*.ts*")])
SCENARIO = re.compile(r"(?i)\b(wiki\w*|perf\w*|latency\w*|benchmark\w*|hotspot\w*|kernel\w*|citation\w*|counter\w*|"
                      r"u0[1-3]|s1|6[abc]|remaining|width|source_stale|labs?|demo\w*|fixtures?_\w+)\b")
ALLOWED: set[str] = set()


def offending(path: Path) -> list[str]:
    out = []
    for i, line in enumerate(path.read_text().splitlines(), 1):
        for m in SCENARIO.finditer(line):
            if m.group(0).lower() not in ALLOWED:
                out.append(f"{path.relative_to(REPO)}:{i}: {m.group(0)}")
    return out


def test_no_scenario_name_in_platform_core():
    files = [p for p in CORE + UI if p.exists()]
    assert len(files) == len(CORE + UI) and len(CORE) >= 12
    assert [hit for p in files for hit in offending(p)] == []


def test_the_grep_finds_a_planted_scenario_name(tmp_path):
    planted = tmp_path / "x.py"
    planted.write_text("def run():\n    return 'the U01 wiki flow'\n")
    assert len(offending_any(planted)) == 2


def offending_any(path: Path) -> list[str]:
    return [m.group(0) for line in path.read_text().splitlines() for m in SCENARIO.finditer(line)
            if m.group(0).lower() not in ALLOWED]
