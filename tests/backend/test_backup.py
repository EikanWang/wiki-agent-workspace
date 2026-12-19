"""The backup archive (/export): the workspace database, the snapshots, the Agent Studio stores and the skills, each
database a consistent copy that opens as it was; no tokens, secrets, package caches or work folders; made without
holding the database's write lock, and without leaving files behind."""
import io
import sqlite3
import tarfile
import threading

from backend.app import backup
from backend.app.studio import store
from test_studio_routes import Http, init


def put(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


async def test_the_backup_has_the_studio_stores_and_skills_but_no_secrets_caches_or_work_folders(api, settings, tmp_path):
    st = await init(api)
    kept = (await Http(api).ok("post", "/projects", {"name": "Kept", "withRoot": True}))["project"]
    state = settings.state_dir
    path = store.store_path("author-a", state)
    assert path.with_name(path.name + ".principals.json").is_file()
    put(path.with_name(path.name + ".secrets") / "API_KEY", "secret value")
    put(store.packages_root(path) / "rev-1" / "take-width" / "SKILL.md")
    own = ["agent-systems/skills/mine/SKILL.md", "skill-library/index.json", "skill-library/model-checks/m.json",
           "skill-packages/drafts/d1/SKILL.md"]
    work = ["agent-systems/runs/r1/notes.md", "task-forces/author-a/m1/out.txt", "workflow-sandbox/discussions/t1/a.txt",
            "github-cache/c.json", "insights-secrets.json"]
    for rel in own + work:
        put(state / rel, rel)

    r = await api.get("/api/v1/export")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/gzip" and int(r.headers["content-length"]) == len(r.content)
    restored = tmp_path / "restored"
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tar:
        files = {m.name for m in tar.getmembers() if m.isfile()}
        tar.extractall(restored, filter="data")
    assert {n for n in files if not n.startswith("snapshots/")} == {"workspace.sqlite3", "agent-studio/author-a.sqlite3", *own}
    assert (restored / own[0]).read_text("utf-8") == own[0]
    # the store's copy is a whole store, as it was: it passes the store's own checks and keeps its data
    copy = restored / "agent-studio" / "author-a.sqlite3"
    assert store.status(copy)["store"] == st["store"]
    db = sqlite3.connect(copy)
    try:
        assert kept in {p for (p,) in db.execute("SELECT project_id FROM project")}
    finally:
        db.close()
    tokens = copy.with_name(copy.name + ".principals.json")
    assert not tokens.exists() and store.initialize(copy)["store"] == st["store"] and tokens.is_file()  # (new tokens)
    assert not list(state.glob("export-*"))  # (the archive and the database copies were temporary)


async def test_the_archive_is_made_while_the_app_goes_on_writing(running_app, monkeypatch):
    """Only the copy of the workspace database holds its write lock: the snapshots, stores and folders are archived
    while the app's writes go on."""
    h = await running_app()
    lock, free = h.ctx.db.write_lock, []

    def try_lock():
        got = lock.acquire(timeout=5)
        if got:
            lock.release()
        free.append(got)

    real = backup.add_tree

    def add_tree(*args, **kwargs):
        t = threading.Thread(target=try_lock)
        t.start()
        t.join()
        return real(*args, **kwargs)

    monkeypatch.setattr(backup, "add_tree", add_tree)
    r = await h.api.get("/api/v1/export")
    assert r.status_code == 200, r.text
    assert free and all(free)


def test_a_file_removed_while_its_folder_is_archived_is_left_out(tmp_path):
    root = tmp_path / "tree"
    gone = put(root / "a" / "gone.txt")
    put(root / "a" / "kept.txt", "kept")

    def leave_out(p):
        if p == gone:
            p.unlink()  # removed after its folder was listed
        return False

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        backup.add_tree(tar, root, "tree", leave_out)
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tar:
        assert tar.getnames() == ["tree", "tree/a", "tree/a/kept.txt"]
        assert tar.extractfile("tree/a/kept.txt").read() == b"kept"
