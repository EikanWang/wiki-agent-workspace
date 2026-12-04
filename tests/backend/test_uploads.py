"""Uploads from the browser's machine: into the wiki tree, Local files, a PR Development worktree."""

from __future__ import annotations

from pathlib import Path

from test_development import dev_settings, make_source, new_branch_ws  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 40


async def up(api, target, dir, path, data, on_exists="fail", **params):
    return await api.put("/api/v1/uploads/file", params={"target": target, "dir": dir, "path": path, "on_exists": on_exists, **params},
                         content=data, headers={"content-type": "application/octet-stream"})


async def test_upload_into_the_wiki(running_app, workspace):
    h = await running_app()
    api = h.api
    # a file into a folder, a dropped folder (sub-paths), binary bytes kept as they are
    r = await up(api, "wiki", "docs", "pic.png", PNG)
    assert r.status_code == 200, r.text
    assert r.json() == {"path": "docs/pic.png", "rel": "pic.png", "size": len(PNG), "renamed": False}
    assert (workspace / "docs" / "pic.png").read_bytes() == PNG
    assert (await up(api, "wiki", "", "notes/2026/a.md", b"# A\n")).json()["path"] == "notes/2026/a.md"
    assert (workspace / "notes" / "2026" / "a.md").read_text() == "# A\n"
    assert any(i["name"] == "pic.png" for i in (await api.get("/api/v1/files", params={"path": "docs"})).json()["items"])
    # which exist (asked once per batch); a name that is not allowed
    c = (await api.post("/api/v1/uploads/check", json={"target": "wiki", "dir": "docs", "paths": ["pic.png", "new.md", "../x", ".waw-chat/y.md"]})).json()
    assert c["exists"] == ["pic.png"] and set(c["invalid"]) == {"../x", ".waw-chat/y.md"} and c["remote"] is False
    # existing: refused unless asked to replace or keep both
    r = await up(api, "wiki", "docs", "pic.png", b"other")
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_EXISTS"
    assert (workspace / "docs" / "pic.png").read_bytes() == PNG
    assert (await up(api, "wiki", "docs", "pic.png", b"kept", on_exists="keep")).json() == {"path": "docs/pic (1).png", "rel": "pic (1).png", "size": 4, "renamed": True}
    assert (await up(api, "wiki", "docs", "pic.png", b"kept2", on_exists="keep")).json()["path"] == "docs/pic (2).png"
    assert (await up(api, "wiki", "docs", "pic.png", b"new", on_exists="replace")).json()["renamed"] is False
    assert (workspace / "docs" / "pic.png").read_bytes() == b"new"
    # never out of the folder, into .git, or over a folder; nothing half-written is left
    for bad in ("../escape.txt", ".git/config", "a/../../b"):
        assert (await up(api, "wiki", "", bad, b"x")).status_code == 400, bad
    assert (await up(api, "wiki", "", "docs", b"x", on_exists="replace")).status_code == 409
    assert (await up(api, "wiki", "nope", "a.txt", b"x")).status_code == 404
    assert not list(workspace.rglob("*.waw-upload"))


async def test_upload_into_local_files(running_app, tmp_path):
    h = await running_app()
    api = h.api
    d = tmp_path / "server-folder"
    d.mkdir()
    (d / "a.txt").write_text("old")
    r = await up(api, "local", str(d), "a.txt", b"x")
    assert r.status_code == 409
    assert (await up(api, "local", str(d), "a.txt", b"new", on_exists="replace")).json()["path"] == str(d / "a.txt")
    assert (d / "a.txt").read_text() == "new"
    assert (await up(api, "local", str(d), "sub/b.bin", PNG)).json()["path"] == str(d / "sub" / "b.bin")
    assert (d / "sub" / "b.bin").read_bytes() == PNG
    assert (await api.post("/api/v1/uploads/check", json={"target": "local", "dir": str(d), "paths": ["a.txt", "c"]})).json()["exists"] == ["a.txt"]
    assert (await up(api, "local", str(tmp_path / "missing"), "a.txt", b"x")).status_code == 404
    assert (await up(api, "local", "relative/dir", "a.txt", b"x")).status_code == 400


async def test_upload_into_a_dev_worktree(running_app, dev_settings, tmp_path, fake_env):  # noqa: F811
    h = await running_app(dev_settings)
    api = h.api
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, h.ctx.workspace_id)
    wt = Path(d["worktree_path"])
    r = await up(api, "dev", "", "assets/logo.png", PNG, dev_id=d["id"])
    assert r.status_code == 200, r.text
    assert r.json()["path"] == "assets/logo.png" and (wt / "assets" / "logo.png").read_bytes() == PNG
    assert (await up(api, "dev", "assets", "logo.png", b"x", dev_id=d["id"], on_exists="keep")).json()["path"] == "assets/logo (1).png"
    assert (await api.post("/api/v1/uploads/check", json={"target": "dev", "dev_id": d["id"], "dir": "", "paths": ["lib.py", "z.py"]})).json()["exists"] == ["lib.py"]
    assert (await up(api, "dev", "", "../out.txt", b"x", dev_id=d["id"])).status_code == 400
    assert (await up(api, "dev", "", "a.txt", b"x")).status_code == 400  # which workspace


async def test_upload_into_a_folder_on_a_machine(running_app, tmp_path, workspace, fake_env):
    """`machine:/path` of Local files: the bytes go over ssh (the fake ssh runs it here)."""
    from conftest import FAKES, make_settings

    from backend.app.config import DevSettings
    from backend.app.development import targets

    targets._HOMES.clear()
    s = make_settings(tmp_path, workspace)
    s.development = DevSettings(ssh=str(FAKES / "fake-ssh"))
    h = await running_app(s)
    api = h.api
    assert (await api.post("/api/v1/machines", json={"name": "box", "ssh": "box.internal"})).status_code == 201
    d = tmp_path / "remote proj"
    d.mkdir()
    (d / "a.txt").write_text("old")
    R = f"box:{d}"
    c = (await api.post("/api/v1/uploads/check", json={"target": "local", "dir": R, "paths": ["a.txt", "b.bin"]})).json()
    assert c["exists"] == ["a.txt"] and c["remote"] is True
    r = await up(api, "local", R, "sub/b.bin", PNG)
    assert r.status_code == 200, r.text
    assert r.json()["path"] == f"{R}/sub/b.bin" and (d / "sub" / "b.bin").read_bytes() == PNG
    assert (await up(api, "local", R, "a.txt", b"x")).status_code == 409
    assert (await up(api, "local", R, "a.txt", b"kept", on_exists="keep")).json()["path"] == f"{R}/a (1).txt"
    assert (await up(api, "local", R, "a.txt", b"new", on_exists="replace")).status_code == 200
    assert (d / "a.txt").read_text() == "new" and (d / "a (1).txt").read_text() == "kept"
