"""The backup archive (/export, docs/OPERATIONS.md#backup) and its restore (`wiki-agent-workspace restore`,
scripts/restore.sh, docs/OPERATIONS.md#restore).

The archive holds the `data` entries of the state directory (state_layout.py): consistent copies of the app's databases
and the files it made that are not made again by themselves. Never its secrets, caches or work folders, nor AI Radar's
People with their private discussions, nor the Repo Insights / AI Radar data.

Nothing of it holds up the app's writes. The workspace database is copied with VACUUM INTO through a read-only
connection; the private discussions are removed from that copy, which is then copied again the same way, so that the
archive's copy keeps no trace of them, not even in free pages. Each Agent Studio store is copied with SQLite's online
backup (it keeps the store's write-ahead log mode, which the store's checks require). The work is done in a folder of
the state directory (`export-…`), removed before the download starts: the open archive's space is freed when the
download ends.

A restore runs while the app is stopped. It replaces what the archive holds and keeps the rest; what it replaces is
moved to `before-restore-<time>-<id>/` in the state directory."""

from __future__ import annotations

import errno
import fcntl
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import time
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

from .errors import ApiError
from .state_layout import BACKUP, DATA, STORE, STORE_NAME, Entry, find, holds_entries

NAME = "wiki-agent-workspace-backup.tar.gz"
DB = "workspace.sqlite3"
SNAPSHOTS = "snapshots"
STUDIO = "agent-studio"
DRAFTS = ".skill-packages"  # beside a store: its Skill drafts, archived with it
SIDECARS = ("-wal", "-shm", "-journal")  # the files SQLite keeps beside a database
# the rest of the backup, archived as it is: the app's own skills (Teams), the published Skill revisions with their
# model checks, the Skill drafts, the answers given to workflows, the trusted SSH host keys
PLAIN = tuple(e for e in BACKUP if e.path not in (DB, SNAPSHOTS, STORE, STORE + DRAFTS))
CHUNK = 1 << 20
THREAD = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # snapshots/attachments/<thread id>
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
BY_HAND = "docs/OPERATIONS.md#restoring-by-hand"


# ---------------------------------------------------------------------- the archive


def archive(ctx: Any) -> BinaryIO:
    """The backup, open for reading at its start; it has no name on disk any more."""
    settings = ctx.settings
    state, snapshots = Path(settings.state_dir), Path(settings.snapshots_dir)
    with _work_folder(state, "export-") as work:
        db, private, threads = _workspace_copy(Path(settings.db_path), snapshots, work)
        attachments = snapshots / "attachments"

        def leave_out(p: Path) -> bool:
            # the private discussions' files, and the attachments of threads the database copy does not have (made
            # since: they may be a private discussion's)
            return p in private or p.parent == attachments and THREAD.fullmatch(p.name) is not None and p.name not in threads

        out = open(work / NAME, "w+b")
        try:
            try:
                with tarfile.open(fileobj=out, mode="w:gz") as tar:
                    _add_copy(tar, db, DB)
                    archived = add_tree(tar, snapshots, SNAPSHOTS, leave_out)
                    for src in stores(state):
                        rel = f"{STUDIO}/{src.name}"
                        copy = work / ("store-" + src.name)
                        try:
                            copy_database(src, copy)
                        except sqlite3.Error as exc:
                            if not src.exists():
                                continue  # (removed meanwhile)
                            raise _failed(state, exc, rel) from exc
                        _add_copy(tar, copy, rel)
                        add_tree(tar, Path(str(src) + DRAFTS), rel + DRAFTS)
                    for e in PLAIN:
                        if e.folder:
                            add_tree(tar, state / e.path, e.path)
                        else:
                            _add(tar, state / e.path, e.path, follow=True)
            except OSError as exc:
                raise _failed(state, exc) from exc
            _recheck(Path(settings.db_path), snapshots, archived)
            out.seek(0)
        except BaseException:
            out.close()
            raise
    return out


def chunks(f: BinaryIO) -> Iterator[bytes]:
    """The archive's bytes; the file is closed at the end, or when the download is given up."""
    with f:
        while data := f.read(CHUNK):
            yield data


def stores(state: Path) -> list[Path]:
    """The Agent Studio stores of the state directory `state`."""
    folder = state / STUDIO
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.sqlite3") if re.fullmatch(STORE_NAME, p.name[:-len(".sqlite3")]))


def vacuum_into(src: Path, dst: Path) -> None:
    """A copy of the committed state of the SQLite database `src` (its write-ahead log included) as the new file `dst`,
    made through a read-only connection: it does not hold up the app's writes, and has no free pages and no
    write-ahead log."""
    s = _read_only(src)
    try:
        s.execute("VACUUM INTO ?", (str(dst),))
    finally:
        s.close()


def copy_database(src: Path, dst: Path) -> None:
    """A consistent copy of the committed state of the SQLite database `src` (its write-ahead log included), made
    through a read-only connection (SQLite's online backup, in one step: the copy keeps the journal mode)."""
    s = _read_only(src)
    try:
        d = sqlite3.connect(dst)
        try:
            s.backup(d)
        finally:
            d.close()
    finally:
        s.close()


def add_tree(tar: tarfile.TarFile, root: Path, arcname: str, leave_out: Callable[[Path], bool] | None = None) -> list[Path]:
    """The folder `root` as `arcname/…`, entry by entry while the app goes on using it; the paths archived. `arcname`
    itself is always there, as a folder (an empty one when `root` is missing), so that a restore replaces the folder.
    What is removed meanwhile is left out, a file replaced meanwhile is stored as it was when it was opened, and what
    `leave_out` names is left out with all it holds."""
    tar.addfile(_folder_info(root, arcname))
    done = [root]
    for here, dirs, files in os.walk(root):
        base = Path(here)
        rel = base.relative_to(root).as_posix()
        name = arcname if rel == "." else f"{arcname}/{rel}"
        if rel != ".":
            if not _add(tar, base, name):
                dirs[:] = []
                continue
            done.append(base)
        dirs[:] = [d for d in sorted(dirs) if leave_out is None or not leave_out(base / d)]
        links = [d for d in dirs if (base / d).is_symlink()]  # (listed with the folders; not gone into)
        for f in sorted(files) + links:
            p = base / f
            if (f in links or leave_out is None or not leave_out(p)) and _add(tar, p, f"{name}/{f}"):
                done.append(p)
    return done


class _Fixed:
    """A file read to the size it had when it was opened, so the archive stays readable when the file is cut short
    meanwhile (its missing end reads as zeros)."""

    def __init__(self, f: BinaryIO):
        self.f = f

    def read(self, n: int) -> bytes:
        data = self.f.read(n)
        return data + bytes(n - len(data))


def _add(tar: tarfile.TarFile, path: Path, arcname: str, *, follow: bool = False) -> bool:
    """`path` as `arcname`: a file, or a folder's or a link's own entry; with `follow`, the file a link leads to. False
    when it is gone (or is anything else)."""
    try:
        mode = (os.stat if follow else os.lstat)(path).st_mode
        if stat.S_ISREG(mode):
            # (opened without following a link, or waiting on a pipe, that replaced the file meanwhile)
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | (0 if follow else os.O_NOFOLLOW))
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return False
                with open(fd, "rb", closefd=False) as f:
                    tar.addfile(tar.gettarinfo(arcname=arcname, fileobj=f), _Fixed(f))
            finally:
                os.close(fd)
        elif not follow and (stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
            tar.addfile(tar.gettarinfo(str(path), arcname))
        else:
            return False
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENXIO):
            return False  # removed or replaced meanwhile
        raise
    return True


def _add_copy(tar: tarfile.TarFile, path: Path, arcname: str) -> None:
    """A temporary copy as `arcname`, then removed (and forgotten as a file later ones may be hard links of: its inode
    number can come again)."""
    st = os.stat(path)
    tar.add(path, arcname=arcname)
    tar.inodes.pop((st.st_ino, st.st_dev), None)
    path.unlink()


def _folder_info(root: Path, arcname: str) -> tarfile.TarInfo:
    """A folder entry for `root` (the folder a link leads to; mode 0700 and the current time when there is none)."""
    info = tarfile.TarInfo(arcname)
    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o700, int(time.time())
    try:
        st = os.stat(root)
    except OSError:
        return info
    if stat.S_ISDIR(st.st_mode):
        info.mode, info.mtime, info.uid, info.gid = stat.S_IMODE(st.st_mode), int(st.st_mtime), st.st_uid, st.st_gid
    return info


def _workspace_copy(src: Path, snapshots: Path, work: Path) -> tuple[Path, set[Path], set[str]]:
    """The copy of the workspace database `src` for the archive (in `work`), without AI Radar's People and their private
    discussions; the files those discussions have in the snapshots folder `snapshots`; the ids of the copy's threads."""
    from .radar import people

    db = work / DB
    try:
        vacuum_into(src, db)
        conn = sqlite3.connect(db)
        try:
            conn.execute("PRAGMA secure_delete=ON")
            private = people.private_files(conn, snapshots)
            people.scrub_export(conn)
            threads = {t for (t,) in conn.execute("SELECT id FROM threads")}
            scrubbed = conn.total_changes > 0
        finally:
            conn.close()
        if scrubbed:  # copied again: nothing removed is left in the archive's copy, not even in its free pages
            clean = work / ("clean-" + DB)
            vacuum_into(db, clean)
            db.unlink()
            db = clean
    except sqlite3.Error as exc:
        raise _failed(src.parent, exc, DB) from exc
    return db, private, threads


def _recheck(db: Path, snapshots: Path, archived: list[Path]) -> None:
    """Refuses the archive when it has a file of a private discussion started while it was made (a discussion's rows in
    the database, which make it private, are written before its files)."""
    from .radar import people

    try:
        conn = _read_only(db)
        try:
            now = people.private_files(conn, snapshots)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise _failed(db.parent, exc, DB) from exc
    if now and any(p in now or not now.isdisjoint(p.parents) for p in archived):
        raise ApiError(409, "BACKUP_CHANGED", "a private discussion was started while the backup was made: download it again",
                       retryable=True)


def _failed(state: Path, exc: Exception, what: str | None = None) -> ApiError:
    """The export's error for `exc`, naming the file of the state directory `state` it is about."""
    if what is None and isinstance(exc, OSError) and exc.filename is not None:
        try:
            what = Path(exc.filename).relative_to(state).as_posix()
        except (TypeError, ValueError):
            what = str(exc.filename)
    reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
    return ApiError(500, "BACKUP_FAILED", f"the backup could not be made ({what + ': ' if what else ''}{reason})", location=what)


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)


@contextmanager
def _work_folder(state: Path, prefix: str) -> Iterator[Path]:
    """A new folder of the state directory `state`, locked while it is used (`clean_state` leaves it alone) and removed
    with all it holds at the end."""
    work = Path(tempfile.mkdtemp(prefix=prefix, dir=state))
    fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:  # pragma: no cover - a file system without locks: only a second app's start could remove it
            pass
        yield work
    finally:
        shutil.rmtree(work, ignore_errors=True)
        os.close(fd)


def clean_state(state: Path) -> None:
    """At the app's start: refuses to start while a restore is running, and removes the work folders an interrupted
    backup or restore left in the state directory `state` (`export-…`, `restore-…`; never `before-restore-…`)."""
    if _locked(state.resolve(), fcntl.LOCK_SH):  # (the folder a link leads to: the one a restore locks)
        raise SystemExit(f"a restore is running in {state}: start the app when it has finished")
    for p in sorted(state.glob("export-*")) + sorted(state.glob("restore-*")):
        if p.is_symlink() or not p.is_dir():
            continue
        if _locked(p, fcntl.LOCK_EX):
            if p.name.startswith("restore-"):
                raise SystemExit(f"a restore is running ({p}): start the app when it has finished")
            continue  # (another process's backup)
        shutil.rmtree(p, ignore_errors=True)


def _locked(folder: Path, how: int) -> bool:
    """Whether another process holds a lock on `folder` that keeps `how` from it (a file system without locks: no)."""
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        fcntl.flock(fd, how | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    finally:
        os.close(fd)  # (and the lock with it)
    return False


# ---------------------------------------------------------------------- the restore


class RestoreError(Exception):
    """A restore refused, or failed: the message says what to do. Nothing was changed unless it says otherwise."""


def restore(archive: Path, state: Path, say: Callable[[str], None] = print) -> Path | None:
    """Puts the backup `archive` (of this version or an older one) back into the state directory `state` while the app
    is stopped, and returns the folder of `state` where what it replaced was moved (None when there was nothing).

    Each unit the archive holds (a database, a folder, a file: an entry of state_layout.BACKUP) replaces the app's copy,
    which is moved aside with what goes with it: a database's write-ahead log and other sidecars, an Agent Studio
    store's materialised packages. The rest is kept: secrets, caches, work folders, AI Radar's People (taken over by the
    restored database), the Repo Insights / AI Radar data, and what the archive does not have (a store made since, a
    folder an older version did not archive). Refused, with nothing changed: while a process has one of the app's
    databases open, for an archive with anything else in it, and for a damaged database or one of a newer version."""
    archive = Path(archive).expanduser()
    if not archive.is_file():
        raise RestoreError(f"no such file: {archive}")
    state = Path(state).expanduser()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    state = state.resolve()
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RestoreError(f"another restore is running in {state}") from None
        except OSError as exc:
            raise RestoreError(f"{state} cannot be locked ({exc.strerror}): restore by hand ({BY_HAND})") from None
        _unused(state)
        say(f"unpacking {archive} …")
        with _work_folder(state, "restore-") as work:
            units = _unpack(archive, work)
            older = _check_databases(work, units)
            _unused(state)  # (again: the app may have been started meanwhile)
            aside = _swap(state, work, units)
        problem = _take_over_people(state, aside)
    finally:
        os.close(fd)
    say(f"restored into {state}: " + ", ".join(own + ("/" if e.folder else "") for own, e in sorted(units.items())))
    if aside is not None:
        say(f"what it replaced is in {aside} (delete it once the app works as you expect)")
    if problem:
        say(problem)
    for own in sorted(own for own, e in units.items() if e.path == STORE):
        why = [w for w, yes in (("has no principal tokens here", not (state / (own + ".principals.json")).exists()),
                                ("was made by an older version", own in older)) if yes]
        if why:
            say(f"{own} {' and '.join(why)}: once the app is started, run "
                f".venv/bin/python -m backend.app.studio --server auto --store {Path(own).stem} init")
    return aside


def _unused(state: Path) -> None:
    """Refuses while another process has one of the app's databases (or their sidecars) open: the app is running."""
    if not os.path.isdir("/proc/self/fd"):
        raise RestoreError(f"this system has no /proc, so the restore cannot tell whether the app is stopped: restore by hand ({BY_HAND})")
    names = {os.path.realpath(p) + s: p.relative_to(state).as_posix() + s for p in [state / DB, *stores(state)]
             for s in ("", *SIDECARS)}
    me = os.getpid()
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == me:
            continue
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError:  # (ended meanwhile, or another user's)
            continue
        for n in fds:
            try:
                target = os.readlink(f"/proc/{pid}/fd/{n}")
            except OSError:
                continue
            if target in names:
                try:
                    command = Path(f"/proc/{pid}/comm").read_text().strip()
                except OSError:
                    command = "?"
                raise RestoreError(f"process {pid} ({command}) has {names[target]} open: stop the app first (scripts/service.sh stop)")


def _unpack(archive: Path, work: Path) -> dict[str, Entry]:
    """The units the archive holds (an entry's own path there → the entry), once its members are checked and extracted
    into `work`."""
    unreadable = (tarfile.TarError, EOFError, OSError, zlib.error)
    try:
        tar = tarfile.open(archive, "r:*")
    except unreadable as exc:
        raise RestoreError(f"{archive} is not a backup archive: {exc}") from exc
    with tar:
        try:
            members = tar.getmembers()
        except unreadable as exc:
            raise RestoreError(f"{archive} is damaged: {exc}") from exc
        units = _units(members, work)
        try:
            tar.extractall(work, members=members, filter="data")
        except unreadable as exc:
            raise RestoreError(f"{archive} could not be unpacked: {exc}") from exc
    return units


def _units(members: list[tarfile.TarInfo], work: Path) -> dict[str, Entry]:
    """The units of a backup archive with these members; refuses anything a backup does not hold."""
    units: dict[str, Entry] = {}
    for m in members:
        plain = not m.name.startswith("/") and all(p not in ("", ".", "..") for p in m.name.split("/"))
        hit = find(m.name) if plain else None
        if hit is not None and hit[0].kind == DATA:
            e, own = hit
            if m.name == own and not (m.isdir() if e.folder else m.isreg() or m.islnk()):
                raise RestoreError(f"{m.name!r} in the archive is not a {'folder' if e.folder else 'file'}")
            units[own] = e
        elif not (hit is None and plain and m.isdir() and holds_entries(m.name, DATA)):  # (`agent-studio`, `ssh`)
            raise RestoreError(f"the archive has {m.name!r}, which a backup of this app does not hold (a copy of the whole "
                               f"state folder is put back by hand: {BY_HAND})")
        try:
            tarfile.data_filter(m, str(work))
        except tarfile.FilterError as exc:
            raise RestoreError(f"the archive's {m.name!r} is refused: {exc}") from exc
    if DB not in units:
        raise RestoreError(f"the archive has no {DB}: it is not a backup of this app")
    return units


def _check_databases(work: Path, units: dict[str, Entry]) -> set[str]:
    """Refuses a database of the archive (unpacked in `work`) that is damaged, is not the app's, or was made by a newer
    version of it; the Agent Studio stores made by an older version (their `init` brings them up to date)."""
    from .studio.store import APP_ID

    older = set()
    for own, e in sorted(units.items()):
        if e.path not in (DB, STORE):
            continue
        try:
            conn = sqlite3.connect(work / own)  # (read-write: a write-ahead log the archive has no file of is set up)
            try:
                found = [r for (r,) in conn.execute("PRAGMA integrity_check(3)")]
                if found != ["ok"]:
                    raise RestoreError(f"{own} in the archive is damaged: {'; '.join(map(str, found))}")
                if e.path == STORE and conn.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
                    raise RestoreError(f"{own} in the archive is not an Agent Studio store")
                if e.path == DB:
                    _known_revision(conn, own)
                elif _older_store(conn, own):
                    older.add(own)
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise RestoreError(f"{own} in the archive is damaged, or not a database of this app ({exc})") from exc
    return older


def _known_revision(conn: sqlite3.Connection, own: str) -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    try:
        found = [v for (v,) in conn.execute("SELECT version_num FROM alembic_version")]
    except sqlite3.OperationalError:
        found = []
    if not found:
        raise RestoreError(f"{own} in the archive is not a database of this app")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))  # (as Database.migrate)
    known = {r.revision for r in ScriptDirectory.from_config(cfg).walk_revisions()}
    if any(v not in known for v in found):
        raise RestoreError(f"{own} in the archive was made by a newer version of the app: update the app first")


def _older_store(conn: sqlite3.Connection, own: str) -> bool:
    """Whether the Agent Studio store open in `conn` was made by an older version (refused when by a newer one)."""
    from .studio.store import plan

    try:
        applied = [tuple(r) for r in conn.execute("SELECT version, name, digest FROM schema_migration ORDER BY version")]
    except sqlite3.OperationalError:
        raise RestoreError(f"{own} in the archive is not an Agent Studio store") from None
    known = [step[:3] for step in plan()]
    if applied != known[:len(applied)]:
        raise RestoreError(f"{own} in the archive was made by a newer version of the app: update the app first")
    return len(applied) < len(known)


def _swap(state: Path, work: Path, units: dict[str, Entry]) -> Path | None:
    """Moves each unit unpacked in `work` into the state directory `state`, once what it replaces is moved aside (a
    database with its sidecars, a store with its materialised packages); all undone when a move fails. The folder of
    `state` that holds what was moved aside, if anything was."""
    plan = []
    for own, e in sorted(units.items()):
        db = e.path in (DB, STORE)
        kind = os.lstat(work / own).st_mode
        if not (stat.S_ISDIR(kind) if e.folder else stat.S_ISREG(kind)):
            raise RestoreError(f"{own} in the archive is not a {'folder' if e.folder else 'file'}")
        if e.folder:
            os.chmod(work / own, 0o700)
        out = [own, *(own + s for s in SIDECARS if db), *([own + ".packages"] if e.path == STORE else [])]
        into = [own, *(own + s for s in SIDECARS if db and os.path.lexists(work / (own + s)))]
        for rel in out:
            parts = rel.split("/")
            link = next(("/".join(parts[:i]) for i in range(1, len(parts) + 1) if (state / "/".join(parts[:i])).is_symlink()), None)
            if link is not None:
                raise RestoreError(f"{state / link} is a symbolic link: restore {own} by hand ({BY_HAND})")
        plan.append((out, into))
    aside = state / f"before-restore-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    done: list[tuple[Path, Path]] = []
    try:
        for out, into in plan:
            for rel in out:
                if os.path.lexists(state / rel):
                    _move(state / rel, aside / rel, done)
            for rel in into:
                _move(work / rel, state / rel, done)
    except OSError as exc:
        stuck = []
        for src, dst in reversed(done):
            try:
                os.rename(dst, src)
            except OSError:
                stuck.append(f"{dst} → {src}")
        if not stuck:
            _prune(aside)
            raise RestoreError(f"the restore failed ({exc}); nothing was changed") from exc
        raise RestoreError(f"the restore failed ({exc}), and these could not be moved back: put them back by hand: "
                           + "; ".join(stuck)) from exc
    return aside if done and aside.exists() else None


def _move(src: Path, dst: Path, done: list[tuple[Path, Path]]) -> None:
    _folders(dst.parent)
    os.rename(src, dst)
    done.append((src, dst))


def _folders(folder: Path) -> None:
    """`folder` and the parents it is missing, made mode 0700."""
    if not folder.is_dir():
        _folders(folder.parent)
        folder.mkdir(mode=0o700, exist_ok=True)


def _prune(folder: Path) -> None:
    """Removes the empty folders of `folder` (and it, when it ends up empty)."""
    for here, _, _ in os.walk(folder, topdown=False):
        try:
            os.rmdir(here)
        except OSError:
            pass


def _take_over_people(state: Path, aside: Path | None) -> str | None:
    """Copies AI Radar's People (the people, their fetch state and marks: never in a backup) from the database the
    restore replaced to the restored one, unless it has them; a problem doing so as a message."""
    from .radar import people

    old = aside / DB if aside is not None else None
    if old is None or not old.is_file():
        return None
    keys = (people.KEY, people.STATE_KEY, people.MARKS_KEY)
    try:
        src = _read_only(old)
        try:
            rows = src.execute("SELECT key, value, updated_at FROM kv_settings WHERE key IN (?, ?, ?)", keys).fetchall()
        finally:
            src.close()
        if rows:
            dst = sqlite3.connect(state / DB, timeout=30)
            try:
                with dst:
                    dst.executemany("INSERT OR IGNORE INTO kv_settings (key, value, updated_at) VALUES (?, ?, ?)", rows)
            finally:
                dst.close()
    except sqlite3.Error as exc:
        return (f"AI Radar's People could not be taken over from the replaced database ({exc}): they are still in {old} "
                f"(the kv_settings rows {', '.join(keys)})")
    return None
