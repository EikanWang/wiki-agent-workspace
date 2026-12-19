"""The backup archive (/export): the app's own data of the state directory (state_layout.BACKUP: the workspace
database, the snapshots, the Agent Studio stores with their Skill drafts, the skills, the workflows' answers, the trusted
SSH host keys), each database a consistent copy that opens as it was; no tokens, secrets, caches or work folders, nor
anything else found there; made without holding the database's write lock, and without leaving files behind."""
import errno
import io
import os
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


async def test_the_backup_has_the_app_data_but_no_secrets_caches_or_work_folders(api, settings, tmp_path):
    st = await init(api)
    kept = (await Http(api).ok("post", "/projects", {"name": "Kept", "withRoot": True}))["project"]
    state = settings.state_dir
    path = store.store_path("author-a", state)
    assert path.with_name(path.name + ".principals.json").is_file()
    put(path.with_name(path.name + ".secrets") / "API_KEY", "secret value")
    put(store.packages_root(path) / "rev-1" / "take-width" / "SKILL.md")
    own = ["agent-systems/skills/mine/SKILL.md", "skill-library/index.json", "skill-library/model-checks/m.json",
           "skill-packages/drafts/d1/SKILL.md", "agent-studio/author-a.sqlite3.skill-packages/p1/take/SKILL.md",
           "workflow-answers/run-1/answer.md", "ssh/known_hosts"]
    work = ["agent-systems/runs/r1/notes.md", "task-forces/author-a/m1/out.txt", "workflow-sandbox/discussions/t1/a.txt",
            "workflow-effects/run-1/effect.json", "github-cache/c.json", "agent-studio/manifests/m.json",
            "insights-secrets.json", "github-signin.json", "radar-people/p1.json", "insights/acme/report.json",
            "ssh/cm/control", "export-old/partial.tar.gz",
            "workspace.sqlite3.bak-before-0042", "notes/mine.txt"]  # (the last two: not the app's)
    for rel in own + work:
        put(state / rel, rel)

    r = await api.get("/api/v1/export")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/gzip" and int(r.headers["content-length"]) == len(r.content)
    restored = tmp_path / "restored"
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tar:
        files = {m.name for m in tar.getmembers() if m.isfile()}
        folders = {m.name for m in tar.getmembers() if m.isdir()}
        tar.extractall(restored, filter="data")
    assert {n for n in files if not n.startswith("snapshots/")} == {"workspace.sqlite3", "agent-studio/author-a.sqlite3", *own}
    assert (restored / own[0]).read_text("utf-8") == own[0]
    # each folder of the backup is there as a whole (a restore replaces it), an empty one when the app has none
    assert {"snapshots", "agent-systems/skills", "skill-library", "skill-packages", "workflow-answers",
            "agent-studio/author-a.sqlite3.skill-packages"} <= folders
    assert not [n for n in folders if n in ("agent-studio", "agent-systems", "ssh")]
    # the workspace database's copy: whole, the app's, and without a write-ahead log to go with it
    db = sqlite3.connect(restored / "workspace.sqlite3")
    try:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert db.execute("SELECT count(*) FROM alembic_version").fetchone() == (1,)
    finally:
        db.close()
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
    assert [p.name for p in state.glob("export-*")] == ["export-old"]  # (the archive and the copies were temporary)


async def test_the_archive_is_made_while_the_app_goes_on_writing(running_app, monkeypatch):
    """Nothing of the backup holds the database's write lock: neither the copies of the workspace database (the second
    one too, made after the private discussions were removed from the first) nor the archiving of the snapshots,
    stores and folders. The app's writes go on meanwhile."""
    from backend.app.kv import kv_get, kv_put

    h = await running_app()
    kv_put(h.ctx, "chat_private:ws:notes/private.md", {"owner": "github:ada"})  # (some private discussion's mark)
    lock, free = h.ctx.db.write_lock, []

    def write():
        got = lock.acquire(timeout=5)
        if got:
            lock.release()
            kv_put(h.ctx, f"written-during-the-backup-{len(free)}", True)
        free.append(got)

    def checked(name):
        real = getattr(backup, name)

        def fn(*args, **kwargs):
            t = threading.Thread(target=write)
            t.start()
            t.join()
            return real(*args, **kwargs)
        monkeypatch.setattr(backup, name, fn)

    checked("vacuum_into")
    checked("add_tree")
    r = await h.api.get("/api/v1/export")
    assert r.status_code == 200, r.text
    assert len(free) >= 4 and all(free)  # two copies, the snapshots, the folders
    assert kv_get(h.ctx, "written-during-the-backup-0", None) is True


async def test_a_backup_that_cannot_be_made_says_why_in_the_answer_and_the_log(api, settings, monkeypatch, caplog):
    """The Download backup link shows only the browser's own error: the server log has the reason too. Nothing of the
    attempt is left in the state directory."""
    state = settings.state_dir
    locked = put(state / "snapshots" / "locked.md")
    real = backup._add

    def add(tar, path, arcname, **kwargs):
        if path == locked:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real(tar, path, arcname, **kwargs)

    monkeypatch.setattr(backup, "_add", add)
    with caplog.at_level("WARNING", logger="waw"):
        r = await api.get("/api/v1/export")
    assert r.status_code == 500, r.text
    err = r.json()["error"]
    assert (err["code"], err["message"], err["location"]) == (
        "BACKUP_FAILED", "the backup could not be made (snapshots/locked.md: Permission denied)", "snapshots/locked.md")
    said = [x.getMessage() for x in caplog.records if x.name == "waw" and x.getMessage().startswith("Download backup failed")]
    assert said == [f"Download backup failed: {err['message']} (BACKUP_FAILED)"]
    assert not list(state.glob("export-*"))


def test_a_folder_is_archived_entry_by_entry_and_what_it_is_told_to_leave_out_is_not(tmp_path):
    root = tmp_path / "tree"
    gone = put(root / "a" / "gone.txt")
    put(root / "a" / "kept.txt", "kept")
    put(root / "private" / "secret.txt")
    os.mkfifo(root / "a" / "pipe")  # (not a file: left out, and never waited on)
    (root / "link").symlink_to(root / "a")  # (a link: archived as one, not gone into)

    def leave_out(p):
        if p == gone:
            p.unlink()  # removed after its folder was listed
        return p == root / "private"

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        done = backup.add_tree(tar, root, "tree", leave_out)
    assert done == [root, root / "link", root / "a", root / "a" / "kept.txt"]
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tar:
        assert tar.getnames() == ["tree", "tree/link", "tree/a", "tree/a/kept.txt"]
        assert tar.getmember("tree").isdir() and tar.getmember("tree/link").issym()
        assert tar.extractfile("tree/a/kept.txt").read() == b"kept"


def test_a_missing_folder_is_archived_as_an_empty_one(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        assert backup.add_tree(tar, tmp_path / "none", "none") == [tmp_path / "none"]
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tar:
        [m] = tar.getmembers()
    assert m.name == "none" and m.isdir() and m.mode == 0o700


def test_a_file_cut_short_while_it_is_archived_keeps_the_size_it_had(tmp_path):
    f = put(tmp_path / "log.txt", "0123456789")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        real = tar.addfile

        def addfile(info, fileobj=None):
            f.write_text("01")  # (cut short once it was opened and its size taken)
            return real(info, fileobj)
        tar.addfile = addfile
        assert backup._add(tar, f, "log.txt")
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tar:
        assert tar.extractfile("log.txt").read() == b"01" + bytes(8)
