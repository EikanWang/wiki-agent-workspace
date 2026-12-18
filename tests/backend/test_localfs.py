"""Local files: a file manager on server paths."""

from __future__ import annotations

from pathlib import Path


async def test_local_files_browse_edit(api, tmp_path: Path):
    d = tmp_path / "proj"
    d.mkdir()
    (d / "a.txt").write_text("hello\n")
    (d / "sub").mkdir()
    (d / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    r = await api.put("/api/v1/local/roots", json={"roots": [str(d), str(d)]})
    assert [x["path"] for x in r.json()["roots"]] == [str(d)]
    assert (await api.put("/api/v1/local/roots", json={"roots": ["rel/x"]})).status_code == 400
    items = (await api.get("/api/v1/local/list", params={"path": str(d)})).json()["items"]
    assert [i["name"] for i in items] == ["sub", "a.txt", "img.png"]
    f = (await api.get("/api/v1/local/file", params={"path": str(d / "a.txt")})).json()
    assert f["text"] == "hello\n" and not f["binary"]
    w = await api.put("/api/v1/local/file", json={"path": str(d / "a.txt"), "text": "bye\n", "base_sha256": f["sha256"]})
    assert w.status_code == 200 and (d / "a.txt").read_text() == "bye\n"
    stale = await api.put("/api/v1/local/file", json={"path": str(d / "a.txt"), "text": "x", "base_sha256": f["sha256"]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "FILE_CHANGED"
    assert (await api.put("/api/v1/local/file", json={"path": str(d / "sub/n.py"), "text": "x=1\n", "create": True})).status_code == 200
    assert (await api.post("/api/v1/local/rename", json={"path": str(d / "sub/n.py"), "new_path": str(d / "m.py")})).status_code == 200
    assert (d / "m.py").read_text() == "x=1\n"
    assert (await api.post("/api/v1/local/mkdir", json={"path": str(d / "new")})).status_code == 200
    assert (await api.post("/api/v1/local/delete", json={"path": str(d / "new")})).status_code == 200 and not (d / "new").exists()
    st = (await api.post("/api/v1/local/stat", json={"paths": [str(d / "m.py"), str(d / "gone")]})).json()["sha256"]
    assert st[str(d / "gone")] is None and len(st[str(d / "m.py")]) == 64
    assert (await api.get("/api/v1/local/file", params={"path": str(d / "img.png")})).json()["binary"]
    raw = await api.get("/api/v1/local/raw", params={"path": str(d / "img.png")})
    assert raw.headers["content-type"] == "image/png"
    assert (await api.get("/api/v1/local/raw", params={"path": str(d / "m.py")})).headers["content-disposition"].startswith("attachment")


async def test_local_html_view_is_sandboxed_and_framed_only(api, tmp_path: Path):
    from backend.app import html_answers

    d = tmp_path / "site"
    d.mkdir()
    (d / "index.html").write_text("<!doctype html><html><head><title>T</title></head><body><p>Hi</p><script>x=1</script></body></html>")
    (d / "notes.txt").write_text("<p>no</p>")
    frame = {"sec-fetch-dest": "iframe"}
    v = await api.get("/api/v1/local/html-view", params={"path": str(d / "index.html")}, headers=frame)
    assert v.status_code == 200 and v.headers["content-type"].startswith("text/html")
    assert v.headers["content-security-policy"] == html_answers.CSP and "allow-same-origin" not in html_answers.CSP
    assert v.headers["x-frame-options"] == "SAMEORIGIN" and v.headers["referrer-policy"] == "no-referrer"
    assert "<p>Hi</p>" in v.text and v.text.index("<head>") < v.text.index("<style>") < v.text.index("<title>")
    top = await api.get("/api/v1/local/html-view", params={"path": str(d / "index.html")}, headers={"sec-fetch-dest": "document"})
    assert top.status_code == 403 and top.json()["error"]["code"] == "PAGE_NOT_FRAMED"
    assert (await api.get("/api/v1/local/html-view", params={"path": str(d / "notes.txt")}, headers=frame)).status_code == 404
    assert (await api.get("/api/v1/local/html-view", params={"path": str(d / "gone.html")}, headers=frame)).status_code == 404
    assert (await api.get("/api/v1/local/html-view", params={"path": "rel/x.html"}, headers=frame)).status_code == 400
    # the raw file is still a download, never a page of the app's origin
    raw = await api.get("/api/v1/local/raw", params={"path": str(d / "index.html")})
    assert raw.headers["content-disposition"].startswith("attachment") and raw.headers["content-type"] == "application/octet-stream"


def _blame_repo(d: Path) -> None:
    import subprocess

    def git(*a: str) -> None:
        subprocess.run(["git", *a], cwd=d, check=True, capture_output=True)

    d.mkdir(parents=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "ann@example.com")
    git("config", "user.name", "Ann Dev")
    (d / "sub").mkdir()
    (d / "sub" / "f.py").write_text("a = 1\nb = 2\n")
    git("add", "-A")
    git("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "First lines", "-m", "Why they are here.")
    (d / "sub" / "f.py").write_text("a = 1\nb = 3\nc = 4\n")
    (d / "new.txt").write_text("x\n")


async def test_local_files_blame_the_current_line(api, tmp_path: Path):
    d = tmp_path / "repo"
    _blame_repo(d)
    f = str(d / "sub" / "f.py")
    g = (await api.get("/api/v1/local/git", params={"path": f})).json()
    assert g["repo"] and g["toplevel"] == str(d)
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "x.txt").write_text("x\n")
    assert not (await api.get("/api/v1/local/git", params={"path": str(tmp_path / "plain" / "x.txt")})).json()["repo"]
    b = (await api.post("/api/v1/local/blame", json={"path": f, "line": 1})).json()
    assert b["repo"] and b["tracked"] and not b["uncommitted"] and len(b["commit"]) == 40
    assert (b["author"], b["author_email"], b["summary"], b["line"], b["path"]) == ("Ann Dev", "ann@example.com", "First lines", 1, "sub/f.py")
    assert b["message"] == "First lines\n\nWhy they are here." and isinstance(b["author_time"], int)
    # a line changed on disk, and lines of the editor's unsaved text: not committed yet
    b2 = (await api.post("/api/v1/local/blame", json={"path": f, "line": 2})).json()
    assert b2["uncommitted"] and b2["commit"] is None and b2["author"] is None
    b3 = (await api.post("/api/v1/local/blame", json={"path": f, "line": 2, "text": "new first\na = 1\nb = 2\n"})).json()
    assert b3["commit"] == b["commit"] and b3["line"] == 2 and b3["orig_line"] == 1
    assert (await api.post("/api/v1/local/blame", json={"path": f, "line": 1, "text": "new first\na = 1\n"})).json()["uncommitted"]
    # untracked, outside a repository, past the end, bad input
    assert (await api.post("/api/v1/local/blame", json={"path": str(d / "new.txt"), "line": 1})).json() == {"repo": True, "toplevel": str(d), "tracked": False}
    assert (await api.post("/api/v1/local/blame", json={"path": str(tmp_path / "plain" / "x.txt"), "line": 1})).json() == {"repo": False}
    assert (await api.post("/api/v1/local/blame", json={"path": f, "line": 99})).json()["error"]["code"] == "LINE_OUT_OF_RANGE"
    assert (await api.post("/api/v1/local/blame", json={"path": f, "line": 0})).status_code in (400, 422)
    assert (await api.post("/api/v1/local/blame", json={"path": "rel/f.py", "line": 1})).json()["error"]["code"] == "INVALID_PATH"


async def test_local_chat_works_in_the_local_folder(running_app, tmp_path: Path):
    import json

    from backend.app.models import Job

    h = await running_app()
    api = h.api
    d = tmp_path / "proj"
    (d / "src").mkdir(parents=True)
    (d / "src" / "main.py").write_text("print('hi')\n")
    assert (await api.put("/api/v1/local/roots", json={"roots": [str(d)]})).status_code == 200
    assert (await api.post("/api/v1/local/chats", json={"path": str(d / "missing")})).status_code == 404
    assert (await api.post("/api/v1/local/chats", json={"path": "rel/x"})).status_code == 400
    c = await api.post("/api/v1/local/chats", json={"path": str(d / "src" / "main.py"), "title": "About main"})
    assert c.status_code == 201, c.text
    c = c.json()
    assert c["path"].startswith(".waw-chat/") and c["about"] == {"path": str(d / "src" / "main.py"), "kind": "file", "cwd": str(d)}
    doc = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True, "version_sha256": doc["sha256"],
                       "question": "What does it print?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    tid = r.json()["thread_id"]
    r2 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "And why?"})
    await api.wait_job(r2.json()["job_id"])
    with h.ctx.db.read() as s:
        jobs = s.query(Job).filter(Job.id.in_([r.json()["job_id"], r2.json()["job_id"]])).order_by(Job.created_at).all()
        prompts, ctxs = [j.prompt for j in jobs], [json.loads(j.context_json) for j in jobs]
    assert all(x["_cwd"] == str(d) for x in ctxs)  # the agent works in the opened Local files folder
    assert "the file `src/main.py`" in prompts[0] and "about their wiki" not in prompts[0]
    assert prompts[1].startswith("Follow-up in this same discussion") and prompts[1].endswith("And why?")
    # a folder outside any opened one: the agent works in it
    other = tmp_path / "elsewhere"
    other.mkdir()
    c2 = (await api.post("/api/v1/local/chats", json={"path": str(other)})).json()
    assert c2["about"] == {"path": str(other), "kind": "folder", "cwd": str(other)}
    # listed per path in Local files, not in Chats; no distill / update into the wiki
    mine = (await api.get("/api/v1/local/chats", params={"path": str(d / "src" / "main.py")})).json()["chats"]
    assert [(x["title"], x["messages"]) for x in mine] == [("About main", 4)]
    assert len((await api.get("/api/v1/local/chats")).json()["chats"]) == 2
    assert c["path"] not in [x["path"] for x in (await api.get("/api/v1/chats")).json()["chats"]]
    assert (await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "-", "chat_action": "update"})).status_code == 400
    assert (await api.delete(f"/api/v1/chats?path={c['path']}")).status_code == 200  # archived
    assert (await api.get("/api/v1/local/chats", params={"path": str(d / "src" / "main.py")})).json()["chats"] == []


async def test_local_chat_reference_wiki(running_app, tmp_path: Path):
    import json

    from backend.app.models import Job

    h = await running_app()
    api = h.api
    d = tmp_path / "proj"
    d.mkdir()
    (d / "main.py").write_text("print('hi')\n")
    wid = h.ctx.workspaces.primary.id
    wroot = str(h.ctx.workspaces.primary.root)
    assert (await api.post("/api/v1/local/chats", json={"path": str(d), "wiki": "nope"})).status_code == 404
    c = (await api.post("/api/v1/local/chats", json={"path": str(d), "wiki": wid})).json()
    assert c["about"]["wiki"] == wid
    assert (await api.get("/api/v1/local/chats", params={"path": str(d)})).json()["chats"][0]["about"]["wiki"] == wid
    doc = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True, "version_sha256": doc["sha256"],
                       "question": "What does the wiki say?"})
    await api.wait_job(r.json()["job_id"])
    tid = r.json()["thread_id"]
    r2 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "More?"})
    await api.wait_job(r2.json()["job_id"])
    # dropped: the next turn gets the whole prompt again, without the wiki
    p = await api.patch("/api/v1/local/chats", json={"workspace_id": c["workspace_id"], "path": c["path"], "wiki": None})
    assert p.status_code == 200 and "wiki" not in p.json()["about"]
    r3 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "And now?"})
    await api.wait_job(r3.json()["job_id"])
    with h.ctx.db.read() as s:
        jobs = s.query(Job).filter(Job.id.in_([x.json()["job_id"] for x in (r, r2, r3)])).order_by(Job.created_at).all()
        prompts = [j.prompt for j in jobs]
        ctxs = [json.loads(j.context_json) for j in jobs]
    assert f"REFERENCE WIKI: the whole folder {wroot}" in prompts[0] and ctxs[0]["local_wiki"] == wroot
    assert prompts[1].startswith("Follow-up in this same discussion")
    assert not prompts[2].startswith("Follow-up") and "REFERENCE WIKI" not in prompts[2] and ctxs[2]["local_wiki"] is None
    assert (await api.patch("/api/v1/local/chats", json={"workspace_id": c["workspace_id"], "path": ".waw-chat/none.md", "wiki": wid})).status_code == 404


def make_xlsx(path: Path) -> None:
    """A minimal two-sheet workbook: shared and inline strings, numbers, booleans, a gap column and a gap row."""
    import zipfile

    m = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {m} {r}><sheets><sheet name="Hash" sheetId="1" r:id="rId1"/>'
                   f'<sheet name="Empty" sheetId="2" r:id="rId2"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {m}><si><t>Bank</t></si><si><r><t>Sl</t></r><r><t>ice</t></r></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {m}><sheetData>'
                   '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
                   '<row r="3"><c r="A3"><v>42</v></c><c r="B3" t="b"><v>1</v></c><c r="C3" t="inlineStr"><is><t>x</t></is></c></row>'
                   '</sheetData></worksheet>')
        z.writestr("xl/worksheets/sheet2.xml", f'<worksheet {m}><sheetData/></worksheet>')


async def test_local_xlsx_as_tables(api, tmp_path: Path):
    make_xlsx(tmp_path / "book.xlsx")
    r = (await api.get("/api/v1/local/sheet", params={"path": str(tmp_path / "book.xlsx")})).json()
    assert [s["name"] for s in r["sheets"]] == ["Hash", "Empty"]
    assert r["sheets"][0]["rows"] == [["Bank", "", "Slice"], [], ["42", "TRUE", "x"]]
    assert r["sheets"][1]["rows"] == []
    (tmp_path / "a.txt").write_text("x")
    assert (await api.get("/api/v1/local/sheet", params={"path": str(tmp_path / "a.txt")})).status_code == 400
    (tmp_path / "bad.xlsx").write_text("not a zip")
    assert (await api.get("/api/v1/local/sheet", params={"path": str(tmp_path / "bad.xlsx")})).json()["error"]["code"] == "BAD_WORKBOOK"


async def test_local_files_on_a_machine(running_app, tmp_path: Path, workspace, fake_env):
    """`<machine>:/path` is a path on a machine of the Machines view, reached over ssh (the fake ssh runs it here)."""
    from conftest import FAKES, make_settings

    from backend.app.config import DevSettings
    from backend.app.development import targets

    targets._HOMES.clear()
    s = make_settings(tmp_path, workspace)
    s.development = DevSettings(ssh=str(FAKES / "fake-ssh"))
    h = await running_app(s)
    api = h.api
    for m in ({"name": "box", "ssh": "box.internal"}, {"name": "down", "ssh": "unreachable.internal"}, {"name": "b", "kind": "bastion", "ssh": "b.example"}):
        assert (await api.post("/api/v1/machines", json=m)).status_code == 201
    d = tmp_path / "remote proj"
    d.mkdir()
    (d / "a.txt").write_text("hello\n")
    (d / ".hidden").write_text("h")
    (d / "sub").mkdir()
    (d / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (d / "link").symlink_to(d / "sub")
    R = f"box:{d}"
    # open it (normalized), next to a folder of the server; a missing folder, an unknown machine and a bastion are refused
    r = await api.put("/api/v1/local/roots", json={"roots": [str(tmp_path), f"box:{d}/sub/.."]})
    assert r.status_code == 200, r.text
    roots = r.json()["roots"]
    assert [(x["path"], x["machine"], x["name"], x["exists"]) for x in roots] == [(str(tmp_path), None, tmp_path.name, True), (R, "box", "remote proj", True)]
    assert (await api.put("/api/v1/local/roots", json={"roots": [f"box:{d}/nope"]})).json()["error"]["code"] == "FOLDER_NOT_FOUND"
    assert (await api.put("/api/v1/local/roots", json={"roots": [f"ghost:{d}"]})).json()["error"]["code"] == "MACHINE_NOT_FOUND"
    assert (await api.put("/api/v1/local/roots", json={"roots": [f"b:{d}"]})).json()["error"]["code"] == "MACHINE_IS_BASTION"
    # browse
    lst = (await api.get("/api/v1/local/list", params={"path": R, "hidden": "false"})).json()
    assert [(i["name"], i["dir"], i["link"]) for i in lst["items"]] == [("link", True, True), ("sub", True, False), ("a.txt", False, False), ("img.png", False, False)]
    assert lst["path"] == R and lst["parent"] == f"box:{tmp_path}" and lst["items"][2]["path"] == f"{R}/a.txt" and lst["items"][2]["size"] == 6
    assert ".hidden" in [i["name"] for i in (await api.get("/api/v1/local/list", params={"path": R})).json()["items"]]
    assert (await api.get("/api/v1/local/list", params={"path": f"{R}/a.txt"})).json()["error"]["code"] == "FOLDER_NOT_FOUND"
    # read, conditional write (keeping the mode), create, conflicts
    (d / "a.txt").chmod(0o640)
    f = (await api.get("/api/v1/local/file", params={"path": f"{R}/a.txt"})).json()
    assert f["text"] == "hello\n" and f["writable"] and f["path"] == f"{R}/a.txt"
    w = await api.put("/api/v1/local/file", json={"path": f"{R}/a.txt", "text": "bye ü\n", "base_sha256": f["sha256"]})
    assert w.status_code == 200, w.text
    assert (d / "a.txt").read_text() == "bye ü\n" and (d / "a.txt").stat().st_mode & 0o777 == 0o640
    stale = await api.put("/api/v1/local/file", json={"path": f"{R}/a.txt", "text": "x", "base_sha256": f["sha256"]})
    assert stale.status_code == 409 and stale.json()["error"]["details"]["current_sha256"] == w.json()["sha256"]
    assert (await api.put("/api/v1/local/file", json={"path": f"{R}/a.txt", "text": "x", "create": True})).json()["error"]["code"] == "ALREADY_EXISTS"
    assert (await api.put("/api/v1/local/file", json={"path": f"{R}/sub/n.py", "text": "x=1\n", "create": True})).status_code == 200
    assert (await api.get("/api/v1/local/file", params={"path": f"{R}/img.png"})).json()["binary"]
    assert (await api.get("/api/v1/local/file", params={"path": f"{R}/gone"})).json()["error"]["code"] == "FILE_NOT_FOUND"
    # move, new folder, delete — moving between machines is refused
    assert (await api.post("/api/v1/local/rename", json={"path": f"{R}/sub/n.py", "new_path": f"{R}/m.py"})).json() == {"path": f"{R}/m.py"}
    assert (d / "m.py").read_text() == "x=1\n"
    assert (await api.post("/api/v1/local/rename", json={"path": f"{R}/m.py", "new_path": str(d / "x.py")})).status_code == 400
    assert (await api.post("/api/v1/local/mkdir", json={"path": f"{R}/new"})).status_code == 200 and (d / "new").is_dir()
    assert (await api.post("/api/v1/local/mkdir", json={"path": f"{R}/new"})).status_code == 409
    assert (await api.post("/api/v1/local/delete", json={"path": f"{R}/new"})).status_code == 200 and not (d / "new").exists()
    assert (await api.post("/api/v1/local/delete", json={"path": "box:/"})).status_code == 400
    # following the disk: hashes of open files on the server and on machines; an unreachable machine's are left out
    st = (await api.post("/api/v1/local/stat", json={"paths": [f"{R}/m.py", f"{R}/gone", str(d / "a.txt"), f"down:{d}/a.txt"]})).json()["sha256"]
    assert st[f"{R}/gone"] is None and len(st[f"{R}/m.py"]) == 64 and len(st[str(d / "a.txt")]) == 64
    assert f"down:{d}/a.txt" not in st
    raw = await api.get("/api/v1/local/raw", params={"path": f"{R}/img.png"})
    assert raw.headers["content-type"] == "image/png" and raw.content == b"\x89PNG\r\n\x1a\n"
    make_xlsx(d / "t.xlsx")
    sheets = (await api.get("/api/v1/local/sheet", params={"path": f"{R}/t.xlsx"})).json()["sheets"]
    assert sheets and sheets[0]["rows"]
    # git blame of a line there (on the machine, with the editor's unsaved text on stdin)
    _blame_repo(tmp_path / "remote repo")
    rf = f"box:{tmp_path / 'remote repo'}/sub/f.py"
    assert (await api.get("/api/v1/local/git", params={"path": rf})).json()["repo"]
    assert not (await api.get("/api/v1/local/git", params={"path": f"{R}/a.txt"})).json()["repo"]
    rb = (await api.post("/api/v1/local/blame", json={"path": rf, "line": 1})).json()
    assert rb["summary"] == "First lines" and rb["author"] == "Ann Dev"
    assert (await api.post("/api/v1/local/blame", json={"path": rf, "line": 2, "text": "z\na = 1\n"})).json()["commit"] == rb["commit"]
    assert (await api.post("/api/v1/local/blame", json={"path": f"down:{d}/a.txt", "line": 1})).json()["error"]["code"] == "MACHINE_UNREACHABLE"
    # an unreachable machine: its folder cannot be opened; one opened before shows why, and closing it still works
    assert (await api.put("/api/v1/local/roots", json={"roots": [f"down:{d}"]})).json()["error"]["code"] == "MACHINE_UNREACHABLE"
    from backend.app.kv import kv_put

    kv_put(h.ctx, "local_roots", [R, f"down:{d}"])
    roots = (await api.get("/api/v1/local/roots")).json()["roots"]
    assert roots[0]["exists"] and not roots[1]["exists"] and "Connection refused" in roots[1]["error"]
    assert [x["path"] for x in (await api.put("/api/v1/local/roots", json={"roots": [R]})).json()["roots"]] == [R]
    # a chat about a file there: the agent works there, in the opened folder holding it
    c = await api.post("/api/v1/local/chats", json={"path": f"{R}/sub/../a.txt"})
    assert c.status_code == 201, c.text
    assert c.json()["about"] == {"path": f"{R}/a.txt", "kind": "file", "cwd": str(d), "machine": "box"}
    assert (await api.post("/api/v1/local/chats", json={"path": f"{R}/gone"})).json()["error"]["code"] == "FILE_NOT_FOUND"
    assert [x["path"] for x in (await api.get("/api/v1/local/chats", params={"path": f"{R}/a.txt"})).json()["chats"]] == [c.json()["path"]]


async def test_local_chat_on_a_machine(running_app, tmp_path: Path, workspace, fake_env):
    """A chat about a folder on a machine: the turn runs that machine's agent CLI there, in the folder; the reference
    wiki goes there as a read-only snapshot. This server needs no agent CLI."""
    import json

    from conftest import FAKES, make_settings

    from backend.app.config import DevHost, DevSettings
    from backend.app.development import targets
    from backend.app.models import Job

    targets._HOMES.clear()
    remote = tmp_path / "remote"
    s = make_settings(tmp_path, workspace)
    s.development = DevSettings(ssh=str(FAKES / "fake-ssh"), hosts=[DevHost(name="box", ssh="me@box", work_dir=str(remote),
                                                                            opencode=str(FAKES / "fake-opencode"))])
    s.providers["opencode"].bin = str(tmp_path / "no-opencode-here")
    h = await running_app(s)
    api = h.api
    d = tmp_path / "remote proj"
    (d / "src").mkdir(parents=True)
    (d / "src" / "main.py").write_text("print('hi')\n")
    R = f"box:{d}"
    assert (await api.put("/api/v1/local/roots", json={"roots": [R]})).status_code == 200
    wid = h.ctx.workspaces.primary.id
    c = await api.post("/api/v1/local/chats", json={"path": f"{R}/src", "wiki": wid})
    assert c.status_code == 201, c.text
    c = c.json()
    assert c["about"] == {"path": f"{R}/src", "kind": "folder", "cwd": str(d), "machine": "box", "wiki": wid}
    doc = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True, "version_sha256": doc["sha256"],
                       "question": "[[write:src/new.txt:::made there]]"})
    assert r.status_code == 201, r.text
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed", ev[-1]
    assert (d / "src" / "new.txt").read_text() == "made there"  # written by the machine's agent, in the folder
    r2 = await api.post(f"/api/v1/threads/{r.json()['thread_id']}/messages", json={"text": "And why?"})
    assert r2.status_code == 201, r2.text
    ev = await api.wait_job(r2.json()["job_id"])
    assert ev[-1]["type"] == "completed", ev[-1]
    with h.ctx.db.read() as s2:
        jobs = s2.query(Job).filter(Job.id.in_([r.json()["job_id"], r2.json()["job_id"]])).order_by(Job.created_at).all()
        prompts, ctxs = [j.prompt for j in jobs], [json.loads(j.context_json) for j in jobs]
    snap = remote / "wiki" / wid
    assert ctxs[0]["_remote"]["machine"] == "box" and ctxs[0]["_remote"]["cwd"] == str(d) and ctxs[0]["local_wiki"] == str(snap)
    assert "files on the machine 'box' (you run there)" in prompts[0] and f"the folder `src` (absolute: {d}/src)" in prompts[0]
    assert f"REFERENCE WIKI: the whole folder {snap}" in prompts[0] and snap.is_dir()
    assert prompts[1].startswith("Follow-up in this same discussion")
