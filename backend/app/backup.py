"""The backup archive (/export, docs/OPERATIONS.md#backup): consistent copies of the app's databases and the files it
made that are not rebuilt by themselves, never its secrets, caches or work folders.

The archive is written to a temporary file in the state directory, which is unlinked before the download starts (its
space is freed when the download ends); only the copy of the workspace database holds the database's write lock."""

from __future__ import annotations

import os
import sqlite3
import stat
import tarfile
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, BinaryIO

NAME = "wiki-agent-workspace-backup.tar.gz"
# one SQLite file per Agent Studio store; their package caches (rebuilt), principal tokens and secrets stay out
STUDIO = "agent-studio"
# folders of the state directory archived as they are: the app's own skills (Teams), the published Skill revisions
# with their model checks, the Skill drafts
FOLDERS = ("agent-systems/skills", "skill-library", "skill-packages")
CHUNK = 1 << 20


def archive(ctx: Any) -> BinaryIO:
    """The backup, open for reading at its start; it has no name on disk any more."""
    from .radar import people

    settings = ctx.settings
    state = Path(settings.state_dir)
    private = people.private_chat_files(ctx)
    with tempfile.TemporaryDirectory(prefix="export-", dir=state) as tmp:
        work = Path(tmp)
        db = work / "workspace.sqlite3"
        with ctx.db.write_lock:
            copy_database(Path(settings.db_path), db)
        conn = sqlite3.connect(db)
        try:
            people.scrub_export(conn)
            conn.execute("VACUUM")  # (the removed rows leave no trace in free pages)
        finally:
            conn.close()
        out = open(work / NAME, "w+b")
        try:
            with tarfile.open(fileobj=out, mode="w:gz") as tar:
                tar.add(db, arcname="workspace.sqlite3")
                db.unlink()
                add_tree(tar, Path(settings.snapshots_dir), "snapshots", (lambda p: p.resolve() in private) if private else None)
                for src in sorted((state / STUDIO).glob("*.sqlite3")):
                    copy = work / src.name
                    try:
                        copy_database(src, copy)
                    except sqlite3.OperationalError:
                        if src.exists():
                            raise
                        continue  # (removed meanwhile)
                    tar.add(copy, arcname=f"{STUDIO}/{src.name}")
                    copy.unlink()
                for folder in FOLDERS:
                    add_tree(tar, state / folder, folder)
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


def copy_database(src: Path, dst: Path) -> None:
    """A consistent copy of the committed state of the SQLite database `src` (its write-ahead log included), made
    through a read-only connection (SQLite's online backup, in one step)."""
    s = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        d = sqlite3.connect(dst)
        try:
            s.backup(d)
        finally:
            d.close()
    finally:
        s.close()


def add_tree(tar: tarfile.TarFile, root: Path, arcname: str, leave_out: Callable[[Path], bool] | None = None) -> None:
    """The folder `root` as `arcname/…`, entry by entry while the app goes on using it: what is removed meanwhile is
    left out, and a file replaced meanwhile is stored as it was when it was opened."""
    for here, dirs, files in os.walk(root):
        dirs.sort()
        base = Path(here)
        rel = base.relative_to(root).as_posix()
        name = arcname if rel == "." else f"{arcname}/{rel}"
        _add(tar, base, name)
        for f in sorted(files) + [d for d in dirs if (base / d).is_symlink()]:
            if leave_out is None or not leave_out(base / f):
                _add(tar, base / f, f"{name}/{f}")


class _Fixed:
    """A file read to the size it had when it was opened, so the archive stays readable when the file is cut short
    meanwhile (its missing end reads as zeros)."""

    def __init__(self, f: BinaryIO):
        self.f = f

    def read(self, n: int) -> bytes:
        data = self.f.read(n)
        return data + bytes(n - len(data))


def _add(tar: tarfile.TarFile, path: Path, arcname: str) -> None:
    try:
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            with open(path, "rb") as f:
                tar.addfile(tar.gettarinfo(arcname=arcname, fileobj=f), _Fixed(f))
        elif stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
            tar.addfile(tar.gettarinfo(str(path), arcname))
    except FileNotFoundError:
        pass  # removed meanwhile
