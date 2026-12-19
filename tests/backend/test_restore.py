"""Putting a backup back (`wiki-agent-workspace restore`, scripts/restore.sh): what the archive holds replaces the app's
copy, which is moved aside with its write-ahead log; the rest is kept, AI Radar's People taken over. Refused, with
nothing changed, while a process has a database open, for an archive with anything else in it, and for a database
that is damaged, not the app's or of a newer version; a failed move is undone. The app does not start during a
restore, and cleans up what an interrupted backup or restore left."""
import fcntl
import io
import os
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend.app import backup
from backend.app.studio import store
from test_studio_routes import init

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "restore.sh"
HOLD = ("import sqlite3, sys\n"
        "db = sqlite3.connect(sys.argv[1])\n"
        "db.execute('SELECT count(*) FROM sqlite_master').fetchone()\n"
        "print('open', flush=True)\n"
        "sys.stdin.read()\n")
BACKED_UP = '{"note": "backed up"}'  # (a skill library's index.json, which the app reads at its start)


def put(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def app_database(path):
    """A workspace database of this version of the app."""
    from backend.app.db import Database

    path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(path)
    try:
        db.migrate()
    finally:
        db.engine.dispose()
    return path


def make_archive(path, members):
    """A tar.gz of `members`: name → bytes (a file), None (a folder), ("link", target), ("fifo",)."""
    with tarfile.open(path, "w:gz") as tar:
        for name, what in members.items():
            info = tarfile.TarInfo(name)
            if what is None:
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            elif isinstance(what, tuple):
                info.type = tarfile.SYMTYPE if what[0] == "link" else tarfile.FIFOTYPE
                info.linkname = what[1] if what[0] == "link" else ""
                tar.addfile(info)
            else:
                info.size, info.mode = len(what), 0o644
                tar.addfile(info, io.BytesIO(what))
    return path


def files(state):
    """Every path under the state directory, with a file's bytes."""
    return {p.relative_to(state).as_posix(): p.read_bytes() if p.is_file() and not p.is_symlink() else None
            for p in sorted(state.rglob("*"))}


@contextmanager
def locked(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


async def test_a_restore_puts_the_backup_back_and_keeps_the_rest(running_app, settings, tmp_path):
    from backend.app.kv import kv_get, kv_put
    from backend.app.radar import people

    h = await running_app()
    st = await init(h.api)
    state = settings.state_dir
    path = store.store_path("author-a", state)
    kv_put(h.ctx, "made-before-the-backup", 1)
    put(state / "skill-library" / "index.json", BACKED_UP)
    put(state / "ssh" / "known_hosts", "host-a ssh-ed25519 AAAA")
    r = await h.api.get("/api/v1/export")
    assert r.status_code == 200, r.text
    archive = tmp_path / "backup.tar.gz"
    archive.write_bytes(r.content)

    # after the backup: more data, AI Radar's People (never in a backup), secrets, packages, a store made since
    kv_put(h.ctx, "made-after-the-backup", 1)
    kv_put(h.ctx, people.KEY, [{"id": "p1", "name": "Ada Lovelace", "profiles": []}])
    kv_put(h.ctx, people.MARKS_KEY, {"item-1": {"star": True}})
    put(state / "skill-library" / "index.json", '{"note": "changed"}')
    put(state / "skill-library" / "added.json", "added")
    put(state / "insights-secrets.json", "secret")
    put(state / "radar-people" / "p1.json", "items")
    put(store.packages_root(path) / "rev-1" / "SKILL.md", "materialised")
    await init(h.api, "author-b")
    await h.stop()
    # the write-ahead log a crash leaves beside the database: were it kept, SQLite would replay it over the restored copy
    live = state / "workspace.sqlite3"
    wal = Path(str(live) + "-wal")
    db = sqlite3.connect(live)
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute("INSERT INTO kv_settings (key, value, updated_at) VALUES ('made-before-a-crash', '1', '2026-12-19 00:00:00')")
    db.commit()
    crashed = wal.read_bytes()
    db.close()
    wal.write_bytes(crashed)

    said = []
    aside = backup.restore(archive, state, say=said.append)
    assert aside is not None and aside.parent == state.resolve() and aside.name.startswith("before-restore-")
    assert said[1].startswith(f"restored into {state.resolve()}: agent-studio/author-a.sqlite3, ")
    assert "snapshots/" in said[1] and "skill-library/" in said[1] and "ssh/known_hosts" in said[1]
    assert str(aside) in said[2] and len(said) == 3
    # what the backup holds is back as it was, alone: the old write-ahead log went aside with its database
    assert (state / "skill-library" / "index.json").read_text() == BACKED_UP
    assert not (state / "skill-library" / "added.json").exists()
    assert (state / "ssh" / "known_hosts").read_text() == "host-a ssh-ed25519 AAAA"
    assert stat.S_IMODE((state / "skill-library").stat().st_mode) == 0o700
    assert not wal.exists() and (aside / "workspace.sqlite3-wal").read_bytes() == crashed
    # what it replaced is aside, a store with its materialised packages
    assert (aside / "workspace.sqlite3").is_file() and (aside / "skill-library" / "added.json").read_text() == "added"
    assert (aside / "agent-studio" / "author-a.sqlite3").is_file() and not store.packages_root(path).exists()
    assert (aside / "agent-studio" / "author-a.sqlite3.packages" / "rev-1" / "SKILL.md").read_text() == "materialised"
    # the rest is kept: secrets, People's items, the store's tokens, a store the backup does not have
    assert (state / "insights-secrets.json").read_text() == "secret"
    assert (state / "radar-people" / "p1.json").read_text() == "items"
    assert path.with_name(path.name + ".principals.json").is_file()
    assert store.store_path("author-b", state).is_file() and not (aside / "agent-studio" / "author-b.sqlite3").exists()
    assert not list(state.glob("restore-*"))

    # the app starts on what was restored, with the People taken over
    h = await running_app()
    assert kv_get(h.ctx, "made-before-the-backup", None) == 1
    assert kv_get(h.ctx, "made-after-the-backup", None) is None and kv_get(h.ctx, "made-before-a-crash", None) is None
    assert [p["name"] for p in people.load(h.ctx)] == ["Ada Lovelace"] and people.marks(h.ctx) == {"item-1": {"star": True}}
    assert store.status(path)["store"] == st["store"]


def test_a_restore_refuses_while_another_process_has_a_database_open(tmp_path):
    state = tmp_path / "state"
    live = app_database(state / "workspace.sqlite3")
    archive = make_archive(tmp_path / "backup.tar.gz", {"workspace.sqlite3": app_database(tmp_path / "w.sqlite3").read_bytes()})
    holder = subprocess.Popen([sys.executable, "-c", HOLD, str(live)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "open"
        before = files(state)  # (with the write-ahead log the holder made)
        with pytest.raises(backup.RestoreError, match=rf"process {holder.pid} \([^)]+\) has workspace\.sqlite3(-wal|-shm)? open: "
                                                      r"stop the app first \(scripts/service\.sh stop\)"):
            backup.restore(archive, state, say=lambda _: None)
        assert files(state) == before
    finally:
        holder.stdin.close()
        holder.wait(timeout=30)


@pytest.mark.parametrize("members, refusal", [
    ({"notes.txt": b"x"}, "the archive has 'notes.txt', which a backup of this app does not hold"),
    ({"insights-secrets.json": b"{}"}, "the archive has 'insights-secrets.json', which"),
    ({"radar-people/p1.json": b"{}"}, "the archive has 'radar-people/p1.json', which"),
    ({"search/index.db": b"x"}, "the archive has 'search/index.db', which"),
    ({"workspace.sqlite3-wal": b"x"}, "the archive has 'workspace.sqlite3-wal', which"),
    ({"agent-studio/Bad.sqlite3": b"x"}, "the archive has 'agent-studio/Bad.sqlite3', which"),
    ({"machines": None}, "the archive has 'machines', which"),
    ({"snapshots/../../outside": b"x"}, "the archive has 'snapshots/../../outside', which"),
    ({"/etc/cron.d/x": b"x"}, "the archive has '/etc/cron.d/x', which"),
    ({"snapshots": None, "snapshots/x": ("link", "/etc/passwd")}, "the archive's 'snapshots/x' is refused"),
    ({"snapshots": None, "snapshots/p": ("fifo",)}, "the archive's 'snapshots/p' is refused"),
    ({"snapshots": b"x"}, "'snapshots' in the archive is not a folder"),
    ({"agent-studio": None, "agent-studio/a.sqlite3": None}, "'agent-studio/a.sqlite3' in the archive is not a file"),
    ({"workspace.sqlite3": None, "x": None}, "'workspace.sqlite3' in the archive is not a file"),
], ids=["unknown", "secret", "people", "cache", "wal", "bad-store-name", "work-folder", "dot-dot", "absolute", "link-out",
        "fifo", "file-for-folder", "folder-for-store", "folder-for-database"])
def test_a_restore_refuses_an_archive_with_anything_a_backup_does_not_hold(tmp_path, members, refusal):
    state = tmp_path / "state"
    app_database(state / "workspace.sqlite3")
    put(state / "snapshots" / "kept.md")
    before = files(state)
    archive = make_archive(tmp_path / "backup.tar.gz", {"workspace.sqlite3": b"x", **members})
    with pytest.raises(backup.RestoreError) as e:
        backup.restore(archive, state, say=lambda _: None)
    assert refusal in str(e.value)
    assert files(state) == before


def test_a_restore_refuses_what_is_not_a_backup(tmp_path):
    state = tmp_path / "state"
    app_database(state / "workspace.sqlite3")
    before = files(state)
    cases = {"empty.tar.gz": ({"snapshots": None}, "the archive has no workspace.sqlite3"),
             "plain.txt": (b"not an archive", "is not a backup archive")}
    for name, (what, refusal) in cases.items():
        p = make_archive(tmp_path / name, what) if isinstance(what, dict) else tmp_path / name
        if not isinstance(what, dict):
            p.write_bytes(what)
        with pytest.raises(backup.RestoreError, match=refusal):
            backup.restore(p, state, say=lambda _: None)
    whole = make_archive(tmp_path / "whole.tar.gz", {"workspace.sqlite3": os.urandom(200_000)}).read_bytes()
    (tmp_path / "cut.tar.gz").write_bytes(whole[:len(whole) // 2])
    with pytest.raises(backup.RestoreError, match="cut.tar.gz (is damaged|could not be unpacked)"):
        backup.restore(tmp_path / "cut.tar.gz", state, say=lambda _: None)
    with pytest.raises(backup.RestoreError, match="no such file"):
        backup.restore(tmp_path / "missing.tar.gz", state, say=lambda _: None)
    assert files(state) == before


def test_a_restore_refuses_a_database_that_is_damaged_foreign_or_of_a_newer_version(tmp_path):
    from backend.app.studio.store import APP_ID, plan

    state = tmp_path / "state"
    app_database(state / "workspace.sqlite3")
    before = files(state)
    good = app_database(tmp_path / "good.sqlite3").read_bytes()

    def database(name, *sql, app_id=0):
        p = tmp_path / name
        db = sqlite3.connect(p)
        db.execute(f"PRAGMA application_id={app_id}")
        for s in sql:
            db.execute(*s) if isinstance(s, tuple) else db.execute(s)
        db.commit()
        db.close()
        return p.read_bytes()

    newer = tmp_path / "newer.sqlite3"
    newer.write_bytes(good)
    db = sqlite3.connect(newer)
    db.execute("UPDATE alembic_version SET version_num = '9999_from_the_future'")
    db.commit()
    db.close()
    steps = [s[:3] for s in plan()]
    ledger = "CREATE TABLE schema_migration(version INTEGER PRIMARY KEY, name TEXT, digest TEXT)"
    future = database("future-store.sqlite3", ledger, *[("INSERT INTO schema_migration VALUES (?, ?, ?)", s) for s in steps],
                      ("INSERT INTO schema_migration VALUES (?, ?, ?)", (len(steps) + 1, "999_future.sql", "0" * 64)), app_id=APP_ID)
    cases = [
        ({"workspace.sqlite3": newer.read_bytes()}, "workspace.sqlite3 in the archive was made by a newer version of the app: update the app first"),
        ({"workspace.sqlite3": database("other.sqlite3", "CREATE TABLE t(x)")}, "workspace.sqlite3 in the archive is not a database of this app"),
        ({"workspace.sqlite3": b"SQLite format 3\x00" + b"\xff" * 8000}, "workspace.sqlite3 in the archive is damaged, or not a database"),
        ({"workspace.sqlite3": good, "agent-studio/a.sqlite3": database("other-store.sqlite3", "CREATE TABLE t(x)")},
         "agent-studio/a.sqlite3 in the archive is not an Agent Studio store"),
        ({"workspace.sqlite3": good, "agent-studio/a.sqlite3": future},
         "agent-studio/a.sqlite3 in the archive was made by a newer version of the app: update the app first"),
    ]
    for members, refusal in cases:
        with pytest.raises(backup.RestoreError) as e:
            backup.restore(make_archive(tmp_path / "backup.tar.gz", members), state, say=lambda _: None)
        assert refusal in str(e.value)
        assert files(state) == before

    # a store of an older version is restored, with the command that brings it up to date
    older = database("older-store.sqlite3", ledger, *[("INSERT INTO schema_migration VALUES (?, ?, ?)", s) for s in steps[:-1]],
                     app_id=APP_ID)
    said = []
    backup.restore(make_archive(tmp_path / "backup.tar.gz", {"workspace.sqlite3": good, "agent-studio/a.sqlite3": older}),
                   state, say=said.append)
    assert ("agent-studio/a.sqlite3 has no principal tokens here and was made by an older version: once the app is "
            "started, run .venv/bin/python -m backend.app.studio --server auto --store a init") in said


def test_a_failed_move_is_undone(tmp_path, monkeypatch):
    state = tmp_path / "state"
    app_database(state / "workspace.sqlite3")
    put(state / "snapshots" / "old.md", "old")
    put(state / "skill-library" / "index.json", "old")
    before = files(state)
    archive = make_archive(tmp_path / "backup.tar.gz", {
        "workspace.sqlite3": app_database(tmp_path / "w.sqlite3").read_bytes(),
        "skill-library": None, "skill-library/index.json": b"new", "snapshots": None, "snapshots/new.md": b"new"})
    real, calls = os.rename, []

    def rename(src, dst, *args, **kwargs):
        calls.append(src)
        if len(calls) == 4:  # (once skill-library was swapped and snapshots moved aside)
            raise OSError(16, "Device or resource busy", str(src))
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(backup.RestoreError, match=r"the restore failed \(.*Device or resource busy.*\); nothing was changed"):
        backup.restore(archive, state, say=lambda _: None)
    assert len(calls) > 4  # (the moves done, moved back)
    assert files(state) == before


def test_the_app_does_not_start_during_a_restore_and_cleans_up_after_an_interrupted_one(settings, tmp_path):
    from backend.app.main import create_app

    state = settings.state_dir
    put(state / "export-a1b2" / backup.NAME)  # an interrupted backup
    put(state / "restore-c3d4" / "workspace.sqlite3")  # an interrupted restore
    put(state / "before-restore-20261219-101010-abcdef" / "workspace.sqlite3")  # what a restore replaced: the user's
    put(state / "export-notes.txt")  # (not a folder: not the app's)
    (tmp_path / "elsewhere").mkdir()
    (state / "export-link").symlink_to(tmp_path / "elsewhere")
    put(state / "export-e5f6" / "part")
    with locked(state / "export-e5f6"):  # a backup being made
        backup.clean_state(state)
    assert sorted(p.name for p in state.iterdir()) == ["before-restore-20261219-101010-abcdef", "export-e5f6", "export-link",
                                                         "export-notes.txt"]
    (state / "restore-g7h8").mkdir()
    with locked(state / "restore-g7h8"), pytest.raises(SystemExit, match="a restore is running"):
        backup.clean_state(state)
    with locked(state), pytest.raises(SystemExit, match="a restore is running"):
        create_app(settings)
    assert not (state / "workspace.sqlite3").exists()  # (refused before it opened its database)


def test_restore_sh_refuses_while_the_server_runs_and_restores_once_it_is_stopped(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    state, wiki = tmp_path / "state", tmp_path / "wiki"
    wiki.mkdir()
    cfg = put(tmp_path / "config.toml", f'[server]\nbind = "127.0.0.1"\nport = {port}\nstate_dir = "{state}"\n\n'
                                        f'[workspace]\nroot = "{wiki}"\n')
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WAW_", "STUDIO_"))}
    env |= {"WAW_CONFIG": str(cfg), "WAW_SERVICE_NAME": f"waw-restore-test-{port}", "WAW_NO_SYSTEMD": "1"}
    make_archive(tmp_path / "backup.tar.gz", {"workspace.sqlite3": app_database(tmp_path / "w.sqlite3").read_bytes(),
                                              "skill-library": None, "skill-library/index.json": b"restored"})

    def restore_sh():  # (the archive named relative to the folder it is run from)
        return subprocess.run(["bash", str(SCRIPT), "backup.tar.gz"], cwd=tmp_path, env=env, capture_output=True, text=True,
                              timeout=120)

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/api/v1/health" else 404)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        r = restore_sh()
    finally:
        server.shutdown()
        server.server_close()
    assert r.returncode == 1 and f"error: a server answers at http://127.0.0.1:{port}: stop it first (scripts/service.sh stop)" in r.stderr
    put(state / f"waw-restore-test-{port}.pid", str(os.getpid()))  # (a live process)
    r = restore_sh()
    assert r.returncode == 1 and "the server runs in the background" in r.stderr, r.stderr
    (state / f"waw-restore-test-{port}.pid").unlink()
    assert not (state / "workspace.sqlite3").exists()

    r = restore_sh()
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"restored into {state.resolve()}: skill-library/, workspace.sqlite3" in r.stdout
    assert (state / "skill-library" / "index.json").read_text() == "restored" and (state / "workspace.sqlite3").is_file()
    r = subprocess.run(["bash", str(SCRIPT), "missing.tar.gz"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and f"error: no such file: {tmp_path / 'missing.tar.gz'}" in r.stderr
