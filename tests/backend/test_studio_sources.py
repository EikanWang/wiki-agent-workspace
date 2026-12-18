"""Agent Studio Source components: a local folder or a folder on a machine that the core source tools (`source.list@1`,
`source.read@1`, `source.search@1`) list, read and search live. A project-scope Source is seen by every source tool of
the project; a pinned-scope Source only by a Tool that pins it or a Tool of an Agent that pins it. A path never leaves
its folder."""
import json
import shutil
import sqlite3

import pytest

from backend.app.studio import editors, service, sources, store
from studio_support import Studio

SKILL = """---
name: source-reader
description: Searches the sources for a phrase and reads the first file that mentions it.
parameters: [phrase]
tools:
  - action: source.search
    args:
      terms: '[phrase]'
    as: found
  - action: source.read
    args:
      path: 'len(found.hits) > 0 ? found.hits[0].path : "none/none"'
    as: doc
    optional: true
outputs:
  text: 'doc === null ? concat("nothing mentions ", phrase) : concat(doc.path, ": ", doc.text)'
---
# Source reader
"""


@pytest.fixture
def st(monkeypatch):
    monkeypatch.setattr(sources, "MACHINES", None)  # an app started by an earlier test leaves its registry here
    s = Studio()
    s.new_project("Sources")
    yield s
    s.close()


def folder(tmp_path, name="docs"):
    d = tmp_path / name
    (d / "guide").mkdir(parents=True)
    (d / "guide" / "setup.md").write_text("# Setup\nRun the installer on Linux.\n")
    (d / "notes.txt").write_text("Plain notes.\nThe installer also runs on macOS.\n")
    (d / "skip.log").write_text("installer log\n")
    (d / "bin.dat").write_bytes(b"\0\1installer")
    return d


def source(st, name, location, scope="project", include=("**",), exclude=("*.log",)):
    return st.component("source", name, {"location": str(location), "include": list(include), "exclude": list(exclude),
                                         "scope": scope, "description": f"{name} files"})["revision"]


def reader(st, tools, sources_=None, phrase="installer"):
    mo = st.model(f"Reader model {st.key('m')}", {}, provider="provider.tools@1")["revision"]
    sk = st.skill(f"Reader skill {st.key('s')}", SKILL)["revision"]
    ag = st.component("agent", f"Reader {st.key('a')}", {
        "interface": {"inputs": {"phrase": "Text"}, "outputs": {"text": "Text"}, "outcomes": {"done": ["text"]}},
        "instructions": "Find and read the file.", "model": mo, "skill": sk, "tools": tools,
        **({"sources": sources_} if sources_ is not None else {})})["revision"]
    wf = st.component("workflow", f"Reader flow {st.key('w')}", {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Read", "returns": ["completed"],
        "data": {"phrase": {"type": "Text", "input": "phrase"}, "a_text": {"type": "Text"}, "text": {"type": "Text"}},
        "nodes": {
            "Read": {"kind": "agent", "handler": f"agent.{ag}", "in": {"phrase": "phrase"}, "out": {"text": "a_text"},
                     "next": {"done": {"node": "End"}}},
            "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "a_text"}, "out": {"text": "text"}}}})
    rid = st.launch(wf["revision"], {"phrase": st.input("phrase", "Text", phrase)})
    return st.run(rid), st.outputs(rid), calls(st, rid)


def calls(st, rid):
    return st.r(lambda db: [json.loads(b) for (b,) in db.execute(
        "SELECT body FROM local_artifact WHERE run_id=? AND kind='tool_call' ORDER BY seq", (rid,))])


def tools(st, *refs, sources_=None):
    return [st.component("tool", f"{ref[:-2]} {st.key('t')}", {"capability": ref, "scope": "read",
                                                         **({"sources": sources_} if sources_ else {})})["revision"]
            for ref in refs]


def text_of(out):
    return out["text"] if isinstance(out, dict) and "text" in out else out


def test_the_core_pack_has_the_source_tools(st):
    caps = {c["ref"]: c["descriptor"] for c in st.r(service.capabilities, st.actor, "tool")}
    for ref in ("source.list@1", "source.read@1", "source.search@1"):
        assert caps[ref]["sources"] is True and caps[ref]["effect"] == "read" and caps[ref]["action"] == ref[:-2]


def test_a_source_body_is_checked(st, tmp_path):
    check = lambda body: [(d["path"], d["code"], d["severity"]) for d in  # noqa: E731
                          st.r(service.validate_component, st.project, "source", body)]
    assert service.empty_body("source") == {"location": "", "include": ["**"], "exclude": [".git/**"],
                                                   "scope": "project", "description": ""}
    assert check({"location": "", "include": ["**"]}) == [("location", "missing_location", "error")]
    assert check({"location": "docs", "include": ["**"]}) == [("location", "invalid_location", "error")]
    assert check({"location": str(tmp_path / "gone"), "include": ["**"]}) == [("location", "missing_folder", "warning")]
    assert check({"location": str(tmp_path), "include": [], "scope": "everyone"}) == [
        ("include", "invalid_globs", "error"), ("scope", "invalid_scope", "error")]
    assert check({"location": str(tmp_path), "include": ["**"], "exclude": "x"}) == [("exclude", "invalid_globs", "error")]
    assert check({"location": "box:/srv/docs", "include": ["**"]}) == []  # no machine registry here: not checked
    # a frozen Source with only a warning is allowed; a Tool may pin Sources only when its operation reads them
    src = source(st, "Later", tmp_path / "gone")
    bad = st.r(service.validate_component, st.project, "tool",
               {"capability": "tool.read-echo@1", "scope": "read", "sources": [src]})
    assert [(d["path"], d["code"]) for d in bad] == [("sources", "unused_sources")]
    assert st.r(service.validate_component, st.project, "tool",
                {"capability": "source.read@1", "scope": "read", "sources": [src]}) == []
    assert [d["code"] for d in st.r(service.validate_component, st.project, "tool",
                                    {"capability": "source.read@1", "scope": "read", "sources": ["rv_nope"]})] \
        == ["missing_pin"]


def test_globs():
    m = lambda g, p: bool(sources.glob_re(g).match(p))  # noqa: E731
    assert m("**", "a/b.md") and m("**/*.md", "a.md") and m("**/*.md", "a/b/c.md") and not m("*.md", "a/b.md")
    assert m("docs/", "docs/x/y") and not m("docs/", "doc/x") and m("a?c", "abc") and not m("a?c", "a/c")
    assert m(".git/**", ".git/config") and not m(".git/**", "x/.git/config") and m("**/.git/**", "x/.git/config")


def test_an_agent_searches_and_reads_a_project_source(st, tmp_path):
    source(st, "Docs", folder(tmp_path))
    run, out, cs = reader(st, tools(st, "source.search@1", "source.read@1"))
    assert run["status"] == "completed", run
    assert text_of(out) == "Docs/guide/setup.md: # Setup\nRun the installer on Linux.\n"
    found = cs[0]["result"]
    assert [(h["path"], h["line"]) for h in found["hits"]] == [("Docs/guide/setup.md", 2), ("Docs/notes.txt", 2)]
    assert found["files"] == ["Docs/guide/setup.md", "Docs/notes.txt"]  # skip.log is excluded, bin.dat is binary
    doc = cs[1]["result"]
    assert doc["source"] == "Docs" and doc["bytes"] == 36 and len(doc["sha256"]) == 64
    # the folder is read live: a change shows in the next run
    (tmp_path / "docs" / "guide" / "setup.md").write_text("nothing here\n")
    run, out, _ = reader(st, tools(st, "source.search@1", "source.read@1"))
    assert text_of(out).startswith("Docs/notes.txt: Plain notes.")
    run, out, _ = reader(st, tools(st, "source.search@1", "source.read@1"), phrase="Windows")
    assert text_of(out) == "nothing mentions Windows"


def test_a_pinned_source_is_seen_only_through_its_pins(st, tmp_path):
    src = source(st, "Private", folder(tmp_path), scope="pinned")
    run, out, cs = reader(st, tools(st, "source.search@1", "source.read@1"))
    assert text_of(out) == "nothing mentions installer" and cs[0]["result"]["hits"] == []
    # pinned by the Tool: that Tool sees it (the read Tool does not pin it, so the read fails and is optional)
    search_pin = tools(st, "source.search@1", sources_=[src])
    run, out, cs = reader(st, [*search_pin, *tools(st, "source.read@1")])
    assert cs[0]["result"]["hits"] and cs[1]["status"] == "failed" and "not a source this tool sees" in cs[1]["reason"]
    assert text_of(out) == "nothing mentions installer"
    # pinned by the Agent: every source tool of that Agent sees it
    run, out, cs = reader(st, tools(st, "source.search@1", "source.read@1"), sources_=[src])
    assert text_of(out).startswith("Private/guide/setup.md: # Setup")


def test_list_and_paths_never_leave_the_folder(st, tmp_path):
    d = folder(tmp_path)
    (tmp_path / "secret.txt").write_text("outside\n")
    (d / "link.txt").symlink_to(tmp_path / "secret.txt")
    src = source(st, "Docs", d)
    box = editors._TestBox(st.host, st.project, "tt_x", "source.read@1", {"sources": []})
    sees = st.r(sources.visible, st.project, [])
    assert [s["source"] for s in sees] == [src]
    listed = sources.list_files(sees, {})
    assert [f["path"] for f in listed["files"]] == ["Docs/bin.dat", "Docs/guide/setup.md", "Docs/notes.txt"]
    assert listed["sources"][0]["location"] == str(d) and not listed["truncated"]
    assert [f["path"] for f in sources.list_files(sees, {"prefix": "Docs/guide"})["files"]] == ["Docs/guide/setup.md"]
    assert sources.list_files(sees, {"limit": 1})["truncated"]
    for bad in ("Docs/../secret.txt", "Docs/link.txt", "Docs//etc/passwd", "Docs/skip.log", "Docs/bin.dat", "Other/x",
                "Docs", ""):
        with pytest.raises(LookupError):
            sources.read_file(sees, {"path": bad})
    assert sources.read_file(sees, {"path": "Docs/./guide/setup.md"})["path"] == "Docs/guide/setup.md"
    assert box.current == {"sources": []}


def test_a_tool_test_sees_the_sources_its_tool_pins(st, tmp_path):
    src = source(st, "Private", folder(tmp_path), scope="pinned")
    for pins, ok in (([], False), ([src], True)):
        res = editors.tool_execute(st.host, st.actor, st.project, {
            "tool": {"capability": "source.read@1", "scope": "read", "sources": pins},
            "args": {"path": "Private/notes.txt"}, "requestId": st.key("tt")})
        assert res["status"] == ("ok" if ok else "failed"), res
        if ok:
            assert res["result"]["text"].startswith("Plain notes.")


def test_an_archived_project_source_is_not_seen(st, tmp_path):
    source(st, "Docs", folder(tmp_path))
    did = st.r(lambda db: db.execute("SELECT def_id FROM definition WHERE kind='source'").fetchone()[0])
    st.w(lambda db: db.execute("UPDATE definition SET archived=1 WHERE def_id=?", (did,)))
    assert st.r(sources.visible, st.project, []) == []


def test_a_source_on_a_machine(st, tmp_path, monkeypatch):
    from conftest import FAKES

    from backend.app.config import DevHost, DevSettings

    class Reg:
        dev = DevSettings(ssh=str(FAKES / "fake-ssh"), hosts=[DevHost(name="box", ssh="box.internal")])
    monkeypatch.setattr(sources, "MACHINES", Reg)
    d = folder(tmp_path, "remote docs")
    (tmp_path / "secret.txt").write_text("outside\n")
    (d / "link.txt").symlink_to(tmp_path / "secret.txt")
    assert [x["code"] for x in st.r(service.validate_component, st.project, "source",
                                    {"location": "nobox:/srv", "include": ["**"]})] == ["unknown_machine"]
    source(st, "Box", f"box:{d}")
    sees = st.r(sources.visible, st.project, [])
    assert [f["path"] for f in sources.list_files(sees, {})["files"]] == ["Box/bin.dat", "Box/guide/setup.md",
                                                                         "Box/notes.txt"]
    doc = sources.read_file(sees, {"path": "Box/guide/setup.md"})
    assert doc["text"] == "# Setup\nRun the installer on Linux.\n" and doc["modified"] > 0
    with pytest.raises(LookupError, match="leaves its source"):
        sources.read_file(sees, {"path": "Box/link.txt"})
    found = sources.search_files(sees, {"terms": "INSTALLER", "limit": 1})
    assert [(h["path"], h["line"]) for h in found["hits"]] == [("Box/guide/setup.md", 2)] and found["truncated"]
    run, out, _ = reader(st, tools(st, "source.search@1", "source.read@1"), phrase="macOS")
    assert text_of(out) == "Box/notes.txt: Plain notes.\nThe installer also runs on macOS.\n"


def test_a_store_of_schema_7_migrates_and_gets_the_source_tools(tmp_path, monkeypatch):
    m7 = tmp_path / "m7"
    m7.mkdir()
    for f in sorted(store.MIGRATIONS.glob("00[1-7]_*.sql")):
        shutil.copy(f, m7)
    path = tmp_path / "old.sqlite3"
    monkeypatch.setattr(store.plan, "__defaults__", (m7,))
    monkeypatch.setattr(store.migrate, "__defaults__", (None, m7))
    monkeypatch.setattr(service, "CATALOG_DIR", tmp_path / "cat")
    (tmp_path / "cat").mkdir()
    core = json.loads((store.ROOT / "catalog" / "core.json").read_text())
    core["descriptors"] = [d for d in core["descriptors"] if not d["ref"].startswith("source.")]
    (tmp_path / "cat" / "core.json").write_text(json.dumps(core))
    old = Studio(path)
    old.new_project("Old")
    old.component("tool", "Echo", {"capability": "tool.read-echo@1", "scope": "read"})
    old.close()
    monkeypatch.undo()
    with pytest.raises(store.Invalid, match="migration required"):
        store.status(path)
    assert store.initialize(path)["schema"] == 17
    db = sqlite3.connect(path)
    assert db.execute("SELECT kind, name FROM definition").fetchall() == [("tool", "Echo")]
    assert {r[0] for r in db.execute("SELECT ref FROM capability WHERE ref LIKE 'source.%'")} == {
        "source.list@1", "source.read@1", "source.search@1"}
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()
    new = Studio(path)
    new.project = new.r(lambda db: db.execute("SELECT project_id FROM project WHERE name='Old'").fetchone()[0])
    assert source(new, "Docs", tmp_path)
    new.close()
