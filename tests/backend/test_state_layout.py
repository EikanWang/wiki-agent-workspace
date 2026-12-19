"""The state directory's manifest (backend/app/state_layout.py): every path the app makes in its state directory is in
it, and the table in docs/OPERATIONS.md shows it as it is."""

from __future__ import annotations

import ast
import re
import tarfile
from pathlib import Path

from conftest import ROOT

from backend.app.state_layout import DATA, KINDS, LAYOUT, STORE, WORK, find, holds_entries

APP = ROOT / "backend" / "app"
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
SIDECARS = ("-wal", "-shm", "-journal")  # (of a database: not entries, the backup copies the database itself)
# the entries the scans below do not see made, with the file that makes them and what makes them there
ELSEWHERE = {
    STORE: ("backend/app/studio/store.py", '/ "agent-studio" / (name + ".sqlite3")'),
    "export-<id>": ("backend/app/backup.py", '_work_folder(state, "export-")'),
    "restore-<id>": ("backend/app/backup.py", '_work_folder(state, "restore-")'),
    "github-rate.lock": ("backend/app/gh_limits.py", 'self.shared.with_suffix(".lock")'),  # (self.shared: github-rate.json)
}
SCRIPT_PATHS = (re.compile(r"\$\{?STATE_DIR\}?/([\w.${}/-]+)"), re.compile(r"\.local/share/wiki-agent-workspace/([\w.${}/-]+)"),
                re.compile(r'state_dir((?: / "[^"]+")+)'))


def _segment(node: ast.expr) -> str | None:
    """A part of a path that starts with a constant, with `x` for each value after it (`f"before-{a}"`, `"before-" + a`
    → `before-x`); None for one that does not (`own + ".json"`: `own` may be a path of folders)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return "".join(v.value if isinstance(v, ast.Constant) else "x" for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and (left := _segment(node.left)) is not None:
        return left + (_segment(node.right) or "x")
    return None


def _parts(node: ast.expr, names: dict[str, list[str]]) -> list[str] | None:
    """The parts of a path in the state directory (`?`: one not known before the app runs, and the rest); None for an
    expression that is not one."""
    if isinstance(node, ast.Attribute) and node.attr == "state_dir":
        return []
    if isinstance(node, ast.Name):
        return names.get(node.id, [] if node.id in ("state", "state_dir") else None)
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return _parts(node.values[0], names)
    if isinstance(node, ast.Call):
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in ("resolve", "expanduser", "absolute"):
            return _parts(f.value, names)
        if (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)) == "default_state_dir":
            return []
        if isinstance(f, ast.Name) and f.id == "Path" and node.args and (base := _parts(node.args[0], names)) is not None:
            return _join(base, node.args[1:])
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and (base := _parts(node.left, names)) is not None:
        return _join(base, [node.right])
    return None


def _join(base: list[str], more: list[ast.expr]) -> list[str]:
    parts = list(base)
    for node in more:
        if parts and parts[-1] == "?":
            break
        seg = _segment(node)
        parts += seg.strip("/").split("/") if seg is not None else ["?"]
    return parts


def _common(a: list[str], b: list[str]) -> list[str]:
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return a[:n] if n == len(a) == len(b) else a[:n] + ["?"]


def _own(node: ast.AST):
    """The nodes of a scope that are not in a function defined in it."""
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(child, SCOPES):
            yield from _own(child)


def _scan(scope: ast.AST, outer: dict[str, list[str]], out: list[tuple[int, list[str]]]) -> None:
    names, own = dict(outer), list(_own(scope))
    for _ in range(4):  # (a name made from another: `runs = root / "runs"`)
        for n in own:
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                parts = _parts(n.value, names)
                for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    if isinstance(t, ast.Name) and parts is not None:
                        names[t.id] = _common(names.get(t.id, parts), parts)  # (one assigned two paths: their common start)
    lefts = {id(n.left) for n in own if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div)}
    for n in own:
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) and id(n) not in lefts \
                and (parts := _parts(n, names)) is not None:
            out.append((n.lineno, parts))
        elif isinstance(n, SCOPES):
            _scan(n, names, out)


def state_paths() -> list[tuple[str, str]]:
    """(where, path) of every path the app's code and scripts build in the state directory: the parts known before
    they run (`$NAME.pid` → `x.pid`)."""
    found = []
    for f in sorted(APP.rglob("*.py")):
        if f.name == "state_layout.py":
            continue
        out: list[tuple[int, list[str]]] = []
        _scan(ast.parse(f.read_text("utf-8")), {}, out)
        for line, parts in out:
            known = parts[:parts.index("?")] if "?" in parts else parts
            if known:
                found.append((f"{f.relative_to(ROOT)}:{line}", "/".join(known)))
    for f in sorted((ROOT / "scripts").glob("*.sh")):
        for line, text in enumerate(f.read_text("utf-8").splitlines(), 1):
            for pattern in SCRIPT_PATHS:
                for m in pattern.finditer(text):
                    rel = "/".join(re.findall(r'"([^"]+)"', m[1])) if m[1].startswith(" /") else m[1].rstrip("/")
                    found.append((f"{f.relative_to(ROOT)}:{line}", re.sub(r"\$\{?\w+\}?", "x", rel)))
    return found


def store_files() -> dict[str, str]:
    """The files beside an Agent Studio store (`str(store) + ".secrets"`), by their suffix: where the code names them."""
    suffixes = {}
    for f in sorted((APP / "studio").rglob("*.py")):
        for n in ast.walk(ast.parse(f.read_text("utf-8"))):
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) and isinstance(n.left, ast.Call) \
                    and isinstance(n.left.func, ast.Name) and n.left.func.id == "str" \
                    and isinstance(n.right, ast.Constant) and str(n.right.value).startswith("."):
                suffixes[n.right.value] = f"{f.relative_to(ROOT)}:{n.lineno}"
    return suffixes


def listed(rel: str) -> bool:
    return find(rel) is not None or holds_entries(rel)


def test_every_path_the_code_makes_in_the_state_directory_is_in_the_manifest():
    found = state_paths()
    assert len(found) > 50, found  # (the scan sees the code's paths)
    assert [f"{where}: {rel}" for where, rel in found if not listed(rel)] == []
    # and each entry is made: where the scans see it, beside a store, or where ELSEWHERE says
    seen = {find(rel)[0].path for _, rel in found if find(rel)} | {STORE + s for s in store_files()}
    for path, (file, what) in ELSEWHERE.items():
        assert path in {e.path for e in LAYOUT} and what in (ROOT / file).read_text("utf-8"), path
    assert [e.path for e in LAYOUT if e.path not in seen and e.path not in ELSEWHERE] == []


def test_the_files_beside_an_agent_studio_store_are_in_the_manifest():
    suffixes = store_files()
    assert {".packages", ".secrets"} <= set(suffixes)  # (the scan sees them)
    assert {e.path for e in LAYOUT if e.path.startswith(STORE + ".")} == {STORE + s for s in suffixes}, suffixes


async def test_what_a_running_app_makes_in_its_state_directory_is_in_the_manifest(api, settings, tmp_path):
    from test_chats import start_chat
    from test_studio_routes import init

    await init(api, "main")
    await api.open_doc()
    _, chat = await start_chat(api, "A chat")
    r = await api.post(f"/api/v1/documents/{chat['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": chat["sha256"], "question": "Hello"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    r = await api.get("/api/v1/export")
    assert r.status_code == 200, r.text
    (tmp_path / "backup.tar.gz").write_bytes(r.content)
    with tarfile.open(tmp_path / "backup.tar.gz") as tar:
        names = [m.name for m in tar.getmembers()]
    state = Path(settings.state_dir)
    made = sorted(p.relative_to(state).as_posix() for p in state.rglob("*"))
    assert "workspace.sqlite3" in made and "snapshots" in made
    assert [rel for rel in made if not listed(rel) and not (rel.endswith(SIDECARS) and listed(rel.rsplit("-", 1)[0]))] == []
    assert [n for n in names if not (find(n) and find(n)[0].kind == DATA or holds_entries(n, DATA))] == []


def test_the_manifest_table_in_operations_md_shows_it():
    lines = (ROOT / "docs" / "OPERATIONS.md").read_text("utf-8").split("\n")
    rows = []
    for line in lines[lines.index("### What the backup holds") + 1:]:
        if line.startswith("|"):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif rows:
            break
    assert rows[0] == ["Path", "Kind", "In the backup", "On restore"]
    assert rows[2:] == [[f"`{e.path}{'/' if e.folder else ''}`", e.kind, "yes" if e.in_backup else "no", e.on_restore]
                        for e in LAYOUT]
    legend = "\n".join(lines[lines.index("### What the backup holds"):])
    assert [k for k in KINDS if not re.search(rf"^- `{k}`: ", legend, re.M)] == []


def test_a_path_is_found_in_its_entry():
    def entry(path):
        return next(e for e in LAYOUT if e.path == path)

    assert find("agent-studio/main.sqlite3") == (entry(STORE), "agent-studio/main.sqlite3")
    assert find("agent-studio/main.sqlite3.secrets/KEY") == (entry(STORE + ".secrets"), "agent-studio/main.sqlite3.secrets")
    assert find("agent-studio/Main.sqlite3") is None and find("agent-studio/a/b.sqlite3") is None  # (not a store name)
    assert find("snapshots/attachments/x/y.png") == (entry("snapshots"), "snapshots")
    assert find("workspace.sqlite3/x") is None and find("workspace.sqlite3-wal") is None  # (a file holds nothing)
    assert find("before-restore-20261219-101010-a1b2c3/workspace.sqlite3")[0].kind == WORK
    assert find("config.toml") is None and find("wiki") is None and find("agent-studio") is None
    assert holds_entries("agent-studio") and holds_entries("ssh", DATA) and holds_entries("agent-systems", DATA)
    assert not holds_entries("machines", DATA) and not holds_entries("snapshots") and not holds_entries("wiki")
