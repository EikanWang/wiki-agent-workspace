"""Agent Studio platform core is domain-free: no workflow, fixture, scenario or domain name, no answer key and no
acceptance sentence appears in the engine wrapper, compiler, scheduler, routes, store, migrations, core
capabilities, the probe page, the Studio UI or the Studio-motivated lines of the shared workflow engine. Scenario
knowledge lives only in the harness, in the domain capability packs (`impls/<pack>.py`, `catalog/<pack>.json`) and in
the evidence.

Scanned files:
- CORE: every top-level Studio module, the core pack (`impls/__init__.py`, `core.py`, `expr.py`, `catalog/core.json`),
  the probe page (`probe_web/*`), the seed (`fixtures/seed.json`) and every migration (`migrations/*.sql`). In the
  migrations the tables 007 defines for the domain packs are allowed by table name only: their names are blanked
  before the scan, everything else in those statements is still checked.
- UI: every file under `frontend/src/components/studio/`, every component file (`.ts`, `.tsx`, `.css`) whose name
  contains "studio" in any case (`studioInteractionApi.ts`) and the Studio canvas adapter `canvasApi.ts`.
- ENGINE: the lines added to `backend/app/workflows/**` since `PRE_STUDIO`, the last commit before the Studio work
  (`5b101a1` is the first Studio commit; every later change to the shared engine was made for Studio). They come
  from `git diff PRE_STUDIO -- backend/app/workflows` (working tree included); without git or that commit (an
  exported tarball, a shallow clone) the test is skipped with the reason.

Forbidden: the SCENARIO names; the DOMAIN terms (merge, pull request, promote, claim, research, wiki, kernel as word
stems, also inside snake_case and camelCase identifiers); the answer keys (100 µs and the bare numbers 76, 69, 99 and
204 as whole numeric tokens: digits inside hex colours, ids, digests, decimals or CSS lengths/percentages are other
tokens) and the tester sentences of the NL acceptance cases (`NL_Acceptance.md` → `fixtures/language-trials.json`),
matched case-insensitively with any whitespace. In style sheets and markup only, `width` used as a CSS property,
media feature or viewport keyword is CSS syntax, not the scenario word."""
from pathlib import Path
import json
import re
import shutil
import subprocess

import pytest

REPO = Path(__file__).resolve().parents[2]
STUDIO = REPO / "backend" / "app" / "studio"
# Every platform module is checked, including ones added later: the top-level Studio modules, the core pack, the
# probe page, the seed, the migrations and every Studio UI file. Domain packs (`impls/<pack>.py`,
# `catalog/<pack>.json`) are the only exception.
CORE = sorted([*STUDIO.glob("*.py"), STUDIO / "impls" / "__init__.py", STUDIO / "impls" / "core.py",
               STUDIO / "impls" / "expr.py", STUDIO / "catalog" / "core.json", *(STUDIO / "probe_web").glob("**/*"),
               STUDIO / "fixtures" / "seed.json", *(STUDIO / "migrations").glob("*.sql")])
CORE = [p for p in CORE if p.is_file()]
COMPONENTS = REPO / "frontend" / "src" / "components"
UI = sorted({COMPONENTS / "canvasApi.ts", *(p for p in (COMPONENTS / "studio").glob("**/*") if p.is_file()),
             *(p for p in COMPONENTS.iterdir() if re.fullmatch(r"(?i).*studio.*\.(tsx?|css)", p.name))})
ENGINE = "backend/app/workflows"
PRE_STUDIO = "60e309337b744db27cbee10085a14fabcb4b1dc4"
# Tables 007 defines for the domain packs (Greenfield's 007 lists them); allowed in the migrations by name only.
DOMAIN_TABLES = ("merge_receipt", "source_doc", "observation", "local_artifact")

SCENARIO = re.compile(r"(?i)\b(wiki\w*|perf\w*|latency\w*|benchmark\w*|hotspot\w*|kernel\w*|citation\w*|counter\w*|"
                      r"u0[1-3]|s1|6[abc]|remaining|width|source_stale|labs?|demo\w*|fixtures?_\w+)\b")
# A stem starts a word, a snake_case part or a camelCase part: `merge`, `auto_merge`, `canMerge`, `PROMOTED`.
_START = r"(?:(?<![a-z0-9])|(?-i:(?<=[a-z0-9])(?=[A-Z])))"
DOMAIN = re.compile(rf"(?i){_START}(merge|promot|claim|research|wiki|kernel)[a-z0-9]*|{_START}pull[\s_-]?requests?")
# A numeric token is a whole literal: not part of a word, hex string, decimal or CSS length/percentage.
NUMBER = re.compile(r"(?<![\w.#])\d+(?:\.\d+)?(?![\w.%])")
ANSWER_NUMBERS = {76.0, 69.0, 99.0, 204.0}
MICRO = re.compile(r"(?i)(?<![\w.])100\s*(?:µs|μs|us|microseconds?)\b")
# The tester messages of the NL acceptance cases RT-17, RT-18, RT-19, DT-01 and DT-02 (fixtures/language-trials.json).
NL_SENTENCES = (
    "Does kernel K support Windows, and did CI verify it?",
    "R2, on Windows.",
    "Optimize the kernel in the local test profile.",
    "Target median latency at most 70 microseconds.",
    "Target median latency at most 80 microseconds.",
    "Optimize RMSNorm on BMG.",
    "FP16, shape [4096, 8192].",
    "Build an evidence workflow that retries review.",
    "Use the four approved evidence roles.",
    "Send evidence faults to research and wording faults to writing.",
    "Allow at most six business rounds and return partial if coverage is incomplete.",
    "Change the target to 80.",
    "Only the second site's editable latency target, in microseconds.",
)
SENTENCES = [re.compile(r"(?i)" + r"\s+".join(map(re.escape, s.split()))) for s in NL_SENTENCES]
# In style sheets and markup, `width` as a CSS property, media feature or viewport keyword (`max-width:`,
# `width=device-width`) is CSS, not the scenario word; in text, comments and every other file it is still checked.
CSS_WIDTH = re.compile(r"(?i)(?<![\w-])(?:[a-z]+-)*width(?:-[a-z]+)*(?=\s*[:=,;)])")
ALLOWED: set[str] = set()


def hits_in(text: str) -> list[str]:
    found: dict[int, str] = {}
    for rx in (SCENARIO, DOMAIN, MICRO, *SENTENCES):
        for m in rx.finditer(text):
            if m.group(0).lower() not in ALLOWED:
                found.setdefault(m.start(), m.group(0))
    for m in NUMBER.finditer(text):
        if float(m.group(0)) in ANSWER_NUMBERS:
            found.setdefault(m.start(), m.group(0))
    return [found[k] for k in sorted(found)]


def scan(path: Path, label: str | None = None) -> list[str]:
    label = label or str(path.relative_to(REPO))
    text = path.read_text()
    if path.suffix == ".sql":
        text = re.sub("|".join(DOMAIN_TABLES), "T", text)
    if path.suffix in (".css", ".html"):
        text = CSS_WIDTH.sub("P", text)
    out = [f"{label}:{i}: {hit}" for i, line in enumerate(text.splitlines(), 1) for hit in hits_in(line)]
    # A sentence may wrap across lines.
    out += [f"{label}: {m.group(0)}" for s in SENTENCES for m in s.finditer(text) if "\n" in m.group(0)]
    return out


def engine_added_lines(repo: Path = REPO, base: str = PRE_STUDIO) -> list[tuple[str, int, str]]:
    """(file, new line number, text) of every line added to the shared engine since `base`."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed: the Studio hunks of backend/app/workflows cannot be listed")
    known = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", base + "^{commit}"], capture_output=True)
    if known.returncode != 0:
        pytest.skip(f"the pre-Studio commit {base[:7]} is not in this checkout (no git history or a shallow "
                    "clone): the Studio hunks of backend/app/workflows cannot be listed")
    diff = subprocess.run(["git", "-C", str(repo), "diff", "--no-color", "--no-ext-diff", "-U0", base, "--",
                           ENGINE], capture_output=True, text=True, check=True).stdout
    out, name, line = [], "", 0
    for row in diff.splitlines():
        if row.startswith("+++ "):
            name = row[6:] if row.startswith("+++ b/") else ""
        elif row.startswith("@@"):
            line = int(re.match(r"@@ -\S+ \+(\d+)", row).group(1))
        elif row.startswith("+") and name:
            out.append((name, line, row[1:]))
            line += 1
    return out


def test_no_scenario_name_in_platform_core():
    files = CORE + UI
    assert len(CORE) >= 20 and len(UI) >= 10
    assert {"studioInteractionApi.ts", "StudioInteractionPanel.tsx", "canvasApi.ts", "AgentStudio.tsx"} <= {
        p.name for p in UI}
    assert {"seed.json", "app.js", "index.html", "007_domains.sql"} <= {p.name for p in CORE}
    assert [hit for p in files for hit in scan(p)] == []


def test_no_scenario_name_in_the_studio_hunks_of_the_shared_engine():
    added = engine_added_lines()
    assert added, "the Studio work changed backend/app/workflows, so its added lines cannot be empty"
    assert [f"{f}:{n}: {h}" for f, n, text in added for h in hits_in(text)] == []


def test_the_nl_sentences_are_the_acceptance_testers_messages():
    trials = next((p for p in [REPO / "requirements" / "20261215" / "Agent_Studio_V15_4" / "fixtures"
                               / "language-trials.json"] if p.exists()), None)
    if trials is None:
        pytest.skip("the handoff package is not unpacked under requirements/20261215")
    messages = [m for e in json.loads(trials.read_text())["examples"] for m in e["messages"]]
    for m in messages:  # every message is covered, sentence by sentence
        rest = m
        for s in SENTENCES:
            rest = s.sub("", rest)
        assert rest.strip() == "", m


def test_the_grep_finds_a_planted_scenario_name(tmp_path):
    planted = tmp_path / "x.py"
    planted.write_text("def run():\n    return 'the U01 wiki flow'\n")
    assert len(offending_any(planted)) == 2


@pytest.mark.parametrize("text,found", [
    ("def auto_merge(a): return canMerge(a) or MERGED", ["merge", "Merge", "MERGED"]),
    ("on: pull_request; pullRequest; a Pull Request; pull-requests",
     ["pull_request", "pullRequest", "Pull Request", "pull-requests"]),
    ("promote(x); isPromoted; promotion", ["promote", "Promoted", "promotion"]),
    ("claim the lease; claimComplete", ["claim", "claimComplete"]),
    ("research_charge; a Wiki page; kernelName", ["research", "Wiki", "kernelName"]),
    ("best = 76; best=69  # 99 [204]", ["76", "69", "99", "204"]),
    ("baseline 100 µs, 100us, 100 microseconds", ["100 µs", "100us", "100 microseconds"]),
    ("ask('optimize rmsnorm   on bmg.')", ["optimize rmsnorm   on bmg."]),
    ("'Does kernel K support\n   windows, and did CI verify it?'",
     ["kernel", "Does kernel K support\n   windows, and did CI verify it?"]),
])
def test_the_grep_finds_planted_domain_terms_answer_keys_and_sentences(tmp_path, text, found):
    planted = tmp_path / "x.ts"
    planted.write_text(text)
    assert [h.split(": ", 1)[1] for h in scan(planted, "x")] == found


@pytest.mark.parametrize("text", [
    "color: #769; background: #ff7699; border: #99aabb; fill: #204a87",
    "height: 76px; margin: 99%; top: 0.76rem; opacity: .99; x: 1.69",
    "id = 'a76b-204c'; digest = 'sha256:7699'; v = 1769; port = 8204; t = 100ms",
    "emerge; submerged; reclaimed; proclaim",
    "main{width:min(90%,880px)}@media(max-width:600px){input{width:100%}}",
    '<meta name="viewport" content="width=device-width,initial-scale=1">',
])
def test_the_grep_ignores_hex_lengths_ids_and_unrelated_words(tmp_path, text):
    planted = tmp_path / "x.css"
    planted.write_text(text)
    assert scan(planted, "x") == []


@pytest.mark.parametrize("name,text", [
    ("x.css", "/* the hotspot width */ a{border-width:1px}"),
    ("x.html", "<p>Set the width to 6a.</p>"),
    ("x.ts", "const s = {width: 3}"),
])
def test_the_css_rule_ignores_only_css_properties(tmp_path, name, text):
    planted = tmp_path / name
    planted.write_text(text)
    assert [h.split(": ", 1)[1] for h in scan(planted, "x")] == {
        "x.css": ["hotspot", "width"], "x.html": ["width", "6a"], "x.ts": ["width"]}[name]


def test_the_migration_scan_allows_the_domain_tables_by_name_only(tmp_path):
    sql = tmp_path / "007_x.sql"
    sql.write_text("CREATE TABLE merge_receipt(id TEXT);\nCREATE TRIGGER merge_receipt_ro BEFORE UPDATE ON "
                   "merge_receipt BEGIN SELECT 1; END;\nCREATE TABLE merge_log(id TEXT, promoted INTEGER);\n")
    assert [h.split(": ", 1)[1] for h in scan(sql, "x")] == ["merge", "promoted"]


def test_the_engine_hunk_parser_reports_added_lines_only():
    added = engine_added_lines()
    assert all(f.startswith(ENGINE + "/") and n > 0 for f, n, _ in added)
    for path, number, text in added[:: max(1, len(added) // 20)]:
        assert (REPO / path).read_text().splitlines()[number - 1] == text


def test_the_engine_scan_reports_only_lines_added_since_the_base(tmp_path):
    def git(*args):
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              capture_output=True, text=True, check=True).stdout.strip()
    src = tmp_path / ENGINE / "native" / "x.py"
    src.parent.mkdir(parents=True)
    src.write_text("def merge(a, b):  # predates the base\n    return a\n")
    (tmp_path / "other.py").write_text("x = 1\n")
    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    src.write_text("def merge(a, b):  # predates the base\n    return a\n\n\ndef best():\n    return 76  # promoted\n")
    (tmp_path / "other.py").write_text("x = 'wiki'\n")  # outside the engine
    added = engine_added_lines(tmp_path, base)
    assert [(f, n, h) for f, n, t in added for h in hits_in(t)] == [
        (f"{ENGINE}/native/x.py", 6, "76"), (f"{ENGINE}/native/x.py", 6, "promoted")]
    with pytest.raises(pytest.skip.Exception, match="not in this checkout"):
        engine_added_lines(tmp_path, "0" * 40)


def offending_any(path: Path) -> list[str]:
    return [m.group(0) for line in path.read_text().splitlines() for m in SCENARIO.finditer(line)
            if m.group(0).lower() not in ALLOWED]
