"""Uploads: files (and whole folders) from the browser's machine into a folder of the wiki tree, of Local files (on the
server or on a machine over ssh), or of a PR Development worktree.

One file per request, its bytes as the request body (no multipart): `PUT /uploads/file` streams it to a temporary file
next to the target and moves it into place, so a cancelled or failed upload leaves nothing half-written. A batch first
asks `POST /uploads/check` which of its names exist, so the browser can ask once: replace, keep both, or skip.
"""

from __future__ import annotations

import os
import posixpath
import secrets
import shlex
from pathlib import Path
from typing import Any, AsyncIterator, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, bad_request, conflict, not_found

router = APIRouter()

MAX_UPLOAD = 4 * 1024 * 1024 * 1024  # a file to this server
MAX_REMOTE_UPLOAD = 512 * 1024 * 1024  # a file to a machine over ssh (it goes through memory)
Target = Literal["wiki", "local", "dev"]
OnExists = Literal["fail", "replace", "keep"]


def clean_rel(rel: str, *, wiki: bool = False) -> str:
    """A relative path of the upload (a file name, or a/b/c from a dropped folder)."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts:
        raise bad_request("give a file name", "INVALID_PATH")
    for p in parts:
        if p == ".." or "\x00" in p or len(p.encode()) > 255 or p != p.strip() or p == ".git":
            raise bad_request(f"invalid name: {p!r}", "INVALID_NAME")
        if wiki and p.startswith(".waw"):
            raise bad_request(f"invalid name: {p!r}", "INVALID_NAME")
    return "/".join(parts)


def keep_both_name(rel: str, n: int) -> str:
    d, name = posixpath.split(rel)
    stem, ext = posixpath.splitext(name)
    if stem.startswith(".") and not ext:  # ".env" → ".env (1)"
        stem, ext = name, ""
    return posixpath.join(d, f"{stem} ({n}){ext}") if d else f"{stem} ({n}){ext}"


class _Dest:
    """Where an upload goes: a folder; paths are relative to it."""
    remote = False

    async def exists(self, rel: str) -> bool:
        raise NotImplementedError

    async def put(self, rel: str, body: AsyncIterator[bytes], replace: bool) -> int:
        raise NotImplementedError

    def shown(self, rel: str) -> str:
        raise NotImplementedError

    def changed(self, rels: list[str]) -> None:
        return None


async def _stream_to(path: Path, body: AsyncIterator[bytes], replace: bool) -> int:
    """Stream into a temporary file next to `path`, then move it into place (a new file is never overwritten)."""
    if path.is_dir():
        raise conflict("ALREADY_EXISTS", f"{path.name} is a folder", path=str(path))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        raise bad_request(f"{path.parent.name} is a file, not a folder", "NOT_A_DIRECTORY")
    except PermissionError:
        raise ApiError(403, "PERMISSION_DENIED", f"cannot write in {path.parent}")
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.waw-upload")
    size = 0
    try:
        with open(tmp, "xb") as fh:
            async for chunk in body:
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise ApiError(413, "FILE_TOO_LARGE", f"a file can be at most {MAX_UPLOAD >> 30} GiB")
                fh.write(chunk)
        if replace:
            if path.exists():
                os.chmod(tmp, path.stat().st_mode & 0o7777)
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)  # fails if it appeared meanwhile: never overwrite without being asked
            except FileExistsError:
                raise conflict("ALREADY_EXISTS", f"{path.name} already exists", path=str(path))
            except OSError:  # (no hard links on this file system)
                if path.exists():
                    raise conflict("ALREADY_EXISTS", f"{path.name} already exists", path=str(path))
                os.replace(tmp, path)
    except PermissionError:
        raise ApiError(403, "PERMISSION_DENIED", f"cannot write {path}")
    finally:
        tmp.unlink(missing_ok=True)
    return size


async def _collect(body: AsyncIterator[bytes]) -> bytes:
    buf = bytearray()
    async for chunk in body:
        buf += chunk
        if len(buf) > MAX_REMOTE_UPLOAD:
            raise ApiError(413, "FILE_TOO_LARGE", f"a file sent to a machine can be at most {MAX_REMOTE_UPLOAD >> 20} MiB")
    return bytes(buf)


class _Wiki(_Dest):
    def __init__(self, ctx: AppContext, folder: str):
        from .documents import _svc

        self.ctx, self.svc = ctx, _svc(ctx)
        self.folder = self.svc.normalize_rel(folder)
        if self.folder:
            _, p = self.svc.resolve(self.folder)
            if not p.is_dir():
                raise bad_request("not a folder", "NOT_A_DIRECTORY")

    def rel(self, rel: str) -> str:
        return posixpath.join(self.folder, rel) if self.folder else rel

    def _path(self, rel: str) -> Path:
        from .documents import EXCLUDED_DIRS

        norm = self.rel(rel)
        if any(p in EXCLUDED_DIRS for p in norm.split("/")):
            raise bad_request(f"invalid name: {norm}", "INVALID_NAME")
        if self.svc.locks is not None:
            self.svc.locks.assert_writable(norm, "uploading into")
        _, path = self.svc.resolve(norm, must_exist=False, for_write=True)
        return path

    async def exists(self, rel: str) -> bool:
        p = self._path(rel)
        return p.exists() or p.is_symlink()

    async def put(self, rel: str, body: AsyncIterator[bytes], replace: bool) -> int:
        return await _stream_to(self._path(rel), body, replace)

    def shown(self, rel: str) -> str:
        return self.rel(rel)

    def changed(self, rels: list[str]) -> None:
        dirs = sorted({posixpath.dirname(self.rel(r)) for r in rels} | {self.folder})
        self.ctx.events.publish("global", {"type": "tree_changed", "workspace_id": self.ctx.workspace_id, "dirs": dirs})


class _Local(_Dest):
    """A folder of Local files: an absolute path on the server, or machine:/path."""

    def __init__(self, ctx: AppContext, fs: Any, base: str):
        self.ctx, self.fs, self.base = ctx, fs, base
        self.remote = fs is not None

    @classmethod
    async def make(cls, ctx: AppContext, folder: str) -> "_Local":
        from .localfs import _where

        fs, base = await _where(ctx, folder)
        if fs is None and not Path(base).is_dir():
            raise not_found(f"{base} is not a folder", "FOLDER_NOT_FOUND")
        if fs is not None and not (await fs.dirs_exist([base]))[0]:
            raise not_found(f"{fs.name(base)} is not a folder", "FOLDER_NOT_FOUND")
        return cls(ctx, fs, base)

    def path(self, rel: str) -> str:
        return posixpath.join(self.base, rel)

    async def exists(self, rel: str) -> bool:
        if self.fs is None:
            p = Path(self.path(rel))
            return p.exists() or p.is_symlink()
        rc, _, _ = await self.fs.run('[ -e "$1" ] || [ -L "$1" ]', self.path(rel), timeout=30)
        return rc == 0

    async def put(self, rel: str, body: AsyncIterator[bytes], replace: bool) -> int:
        if self.fs is None:
            return await _stream_to(Path(self.path(rel)), body, replace)
        data = await _collect(body)
        p = self.path(rel)
        if replace and await self.exists(rel):
            cur = (await self.fs.shas([p], MAX_REMOTE_UPLOAD))[0]
            await self.fs.write(p, data, cur, False)
        else:
            await self.fs.write(p, data, None, True)
        return len(data)

    def shown(self, rel: str) -> str:
        return self.fs.name(self.path(rel)) if self.fs else self.path(rel)


class _Dev(_Dest):
    """The worktree of a PR Development workspace (on this server or on a machine)."""

    def __init__(self, ctx: AppContext, dev_id: str, folder: str):
        from .development.files import DevFiles

        self.ctx, self.dev_id = ctx, dev_id
        self.files = DevFiles(ctx, dev_id)
        self.remote = not self.files.t.is_local
        self.folder = "" if folder in ("", ".") else clean_rel(folder)

    def rel(self, rel: str) -> str:
        return posixpath.join(self.folder, rel) if self.folder else rel

    async def _path(self, rel: str) -> str:
        root = await self.files.root("wt", write=True)
        path = self.files.join(root, self.rel(rel))
        await self.files._check_inside(root, path)
        return path

    async def exists(self, rel: str) -> bool:
        path = await self._path(rel)
        if not self.remote:
            return os.path.lexists(path)
        rc, _, _ = await self.files.t.run(["sh", "-c", f"[ -e {shlex.quote(path)} ] || [ -L {shlex.quote(path)} ]"], timeout=30)
        return rc == 0

    async def put(self, rel: str, body: AsyncIterator[bytes], replace: bool) -> int:
        path = await self._path(rel)
        if not self.remote:
            return await _stream_to(Path(path), body, replace)
        data = await _collect(body)
        q = shlex.quote(path)
        guard = "" if replace else f"if [ -e {q} ] || [ -L {q} ]; then exit 3; fi; "
        script = (f"{guard}[ -d {q} ] && exit 6; mkdir -p \"$(dirname {q})\" && m=$(stat -c %a {q} 2>/dev/null || echo 644) && "
                  f"cat > {q}.waw-upload && chmod \"$m\" {q}.waw-upload && mv -f {q}.waw-upload {q}")
        rc, _, err = await self.files.t.run(["sh", "-c", script], timeout=600, stdin=data)
        if rc == 3:
            raise conflict("ALREADY_EXISTS", f"{self.rel(rel)} already exists", path=self.rel(rel))
        if rc == 6:
            raise conflict("ALREADY_EXISTS", f"{self.rel(rel)} is a folder", path=self.rel(rel))
        if rc != 0:
            raise ApiError(400, "WRITE_FAILED", err.strip()[:300])
        return len(data)

    def shown(self, rel: str) -> str:
        return self.rel(rel)

    def changed(self, rels: list[str]) -> None:
        if self.ctx.events:
            for r in rels[:50]:
                self.ctx.events.publish("global", {"type": "dev_changed", "dev_id": self.dev_id, "file": self.rel(r)})


async def _dest(ctx: AppContext, target: str, folder: str, dev_id: str | None) -> _Dest:
    if target == "wiki":
        return _Wiki(ctx, folder)
    if target == "local":
        if not folder:
            raise bad_request("give the folder", "INVALID_PATH")
        return await _Local.make(ctx, folder)
    if target == "dev":
        if not dev_id:
            raise bad_request("give the development workspace", "INVALID_PATH")
        return _Dev(ctx, dev_id, folder)
    raise bad_request("target must be wiki, local or dev", "INVALID_TARGET")


class CheckIn(BaseModel):
    target: Target
    dir: str = Field("", max_length=4096)
    dev_id: str | None = Field(None, max_length=64)
    paths: list[str] = Field(default_factory=list, max_length=5000)


@router.post("/uploads/check")
async def check(body: CheckIn, ctx: AppContext = Depends(require_auth)):
    """Which of these paths (relative to the folder) already exist there, and which names are not allowed."""
    dest = await _dest(ctx, body.target, body.dir, body.dev_id)
    exists: list[str] = []
    invalid: dict[str, str] = {}
    for rel in body.paths:
        try:
            r = clean_rel(rel, wiki=body.target == "wiki")
            if await dest.exists(r):
                exists.append(rel)
        except ApiError as exc:
            invalid[rel] = exc.message
    return {"exists": exists, "invalid": invalid, "remote": dest.remote,
            "max_size": MAX_REMOTE_UPLOAD if dest.remote else MAX_UPLOAD}


@router.put("/uploads/file")
async def upload(request: Request, target: Target = Query(...), dir: str = Query("", max_length=4096), path: str = Query(..., max_length=4096),
                 dev_id: str | None = Query(None, max_length=64), on_exists: OnExists = Query("fail"),
                 ctx: AppContext = Depends(require_auth_mutating)):
    """One file (the request body). `on_exists`: fail (409 ALREADY_EXISTS), replace it, or keep both (" (1)" added)."""
    dest = await _dest(ctx, target, dir, dev_id)
    rel = clean_rel(path, wiki=target == "wiki")
    limit = MAX_REMOTE_UPLOAD if dest.remote else MAX_UPLOAD
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise ApiError(413, "FILE_TOO_LARGE", f"{posixpath.basename(rel)} is larger than {limit >> 20} MiB")
    final, renamed = rel, False
    if on_exists == "keep" and await dest.exists(rel):
        for n in range(1, 1000):
            final = keep_both_name(rel, n)
            if not await dest.exists(final):
                break
        else:
            raise conflict("ALREADY_EXISTS", f"{rel}: no free name", path=rel)
        renamed = True
    size = await dest.put(final, request.stream(), replace=on_exists == "replace")
    dest.changed([final])
    return {"path": dest.shown(final), "rel": final, "size": size, "renamed": renamed}
