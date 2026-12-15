"""The Skill package editor's store (docs/SKILL_PACKAGES.md): drafts of Agent Skills packages kept as raw bytes.

A draft lives in `<state dir>/skill-packages/<draft id>/` and keeps three things apart:

    origin     the immutable tree the draft was forked from (an empty tree for New): the baseline of every diff
    token      the draft generation a save must name; a save with an older token is refused and changes nothing
    snapshot   one saved tree, named by its package identity (the root name and the sorted
               (path, byte length, SHA-256, executable flag) entries; `waw-package@1`, the host loader's algorithm)

    draft.json            {"id", "createdAt", "savedAt", "origin": {...}, "head": <snapshot id>, "token"}
    origin.json           {"root", "entries"}                    (never rewritten)
    snapshots/<id>.json   {"root", "entries", "savedAt"}         (never rewritten)
    blobs/<sha256>        the raw bytes of one file version      (content-addressed, never rewritten)
    checks/<id>.json      the diagnostics of one snapshot

A save stages every new blob and the snapshot manifest first and then switches `draft.json` with one rename, so a
reader (and a restart after an interrupted save) sees the complete old or the complete new file set. The working tree
between two saves is the author's: a list of operations against the saved head that the server only ever applies in
memory (`working`) until `save` commits them.

Files are bytes. A text edit names a byte range of the file it edits and replaces exactly that range; nothing here
decodes and re-encodes a file, converts line endings, follows a link, runs a script or fetches anything.
"""

from __future__ import annotations

import base64
import binascii
import difflib
import fcntl
import fnmatch
import hashlib
import io
import json
import os
import posixpath
import re
import secrets
import shutil
import stat
import threading
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import unquote

import yaml

ALGORITHM = "waw-package@1"  # the same identity the host's package loader computes (workflows/native/packages.py)
ENTRY = "SKILL.md"
MAX_FILES = 2000
MAX_BYTES = 50 * 1024 * 1024
MAX_PATH = 240
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
KNOWN_KEYS = ("name", "description", "license", "compatibility", "metadata", "allowed-tools")
PRIVATE_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "credentials*", "secrets.*", "*.trace",
                    "*.har", ".netrc", ".npmrc", ".pypirc")
PRIVATE_DIRS = (".git", ".ssh", ".aws", "__pycache__")
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


class PackageProblem(Exception):
    """A refused request: `code` is stable, `status` the HTTP status, `details` what the client shows."""

    def __init__(self, code: str, message: str, status: int = 400, **details: Any):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def is_text(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


# --------------------------------------------------------------------------- paths
def safe_component(name: Any, what: str = "name") -> str:
    if not isinstance(name, str) or not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name \
            or name != name.strip() or any(ord(c) < 32 for c in name):
        raise PackageProblem("unsafe_path", f"{what} {name!r} is not one safe path component")
    return name


def safe_path(path: Any) -> str:
    """A relative POSIX path inside the package root, or PackageProblem(unsafe_path)."""
    if not isinstance(path, str) or not path:
        raise PackageProblem("unsafe_path", "a file path is required")
    if "\x00" in path or "\\" in path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        raise PackageProblem("unsafe_path", f"{path!r}: absolute paths, drive letters, backslashes and NUL are refused", path=path)
    if len(path.encode("utf-8")) > MAX_PATH:
        raise PackageProblem("unsafe_path", f"{path[:60]!r}…: longer than {MAX_PATH} bytes", path=path)
    for part in path.split("/"):
        if part in ("", ".", "..") or part != part.strip() or any(ord(c) < 32 for c in part):
            raise PackageProblem("unsafe_path", f"{path!r}: the component {part!r} would leave or confuse the package root", path=path)
    return path


def check_paths(paths: Iterable[str]) -> None:
    """No two entries may land on one destination: exact duplicates are caught by the caller; here names that differ
    only by case (one file on a case-insensitive disk) and a path that is both a file and a folder."""
    seen: dict[str, str] = {}
    files = set()
    for p in paths:
        key = p.casefold()
        if key in seen and seen[key] != p:
            raise PackageProblem("path_collision", f"{p!r} and {seen[key]!r} differ only by case and would collide", path=p)
        seen[key] = p
        files.add(key)
    for p in list(seen):
        parts = p.split("/")
        for i in range(1, len(parts)):
            if "/".join(parts[:i]) in files:
                raise PackageProblem("path_collision", f"{seen[p]!r} needs {'/'.join(seen[p].split('/')[:i])!r} to be a folder, "
                                     "but it is a file", path=seen[p])


# --------------------------------------------------------------------------- trees and identity
def identity(tree: dict[str, Any]) -> dict[str, Any]:
    ents = [{"path": p, "bytes": e["bytes"], "sha256": e["sha256"], "executable": bool(e["executable"])}
            for p, e in sorted(tree["entries"].items())]
    body = {"root": tree["root"], "entries": ents}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"algorithm": ALGORITHM, **body, "digest": "sha256:" + _sha(canon.encode())}


def snapshot_id(tree: dict[str, Any]) -> str:
    return identity(tree)["digest"].split(":", 1)[1]


def build_tree(root: str, files: Iterable[tuple[str, bytes, bool]], max_files: int = MAX_FILES,
               max_bytes: int = MAX_BYTES) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Validate a complete file set before anything is written: (tree, blobs by SHA-256)."""
    safe_component(root, "the package root")
    entries: dict[str, dict[str, Any]] = {}
    blobs: dict[str, bytes] = {}
    total = 0
    for path, data, executable in files:
        safe_path(path)
        if path in entries:
            raise PackageProblem("path_collision", f"{path!r} appears twice", path=path)
        total += len(data)
        if len(entries) + 1 > max_files or total > max_bytes:
            raise PackageProblem("package_too_large", f"the package exceeds the limit of {max_files} files / {max_bytes} bytes")
        h = _sha(data)
        entries[path] = {"sha256": h, "bytes": len(data), "executable": bool(executable)}
        blobs[h] = data
    check_paths(entries)
    return {"root": root, "entries": entries}, blobs


# --------------------------------------------------------------------------- transports: directory and zip
def read_directory(path: Path, max_files: int = MAX_FILES, max_bytes: int = MAX_BYTES) -> tuple[str, list[tuple[str, bytes, bool]]]:
    """The files of one package root on disk. Links and special files are refused, never followed."""
    if path.is_symlink() or not path.is_dir():
        raise PackageProblem("import_not_found", f"{path}: not a folder")
    out: list[tuple[str, bytes, bool]] = []
    total = 0
    for base, dirs, names in os.walk(path, followlinks=False):
        dirs.sort()
        for d in dirs:
            if (Path(base) / d).is_symlink():
                raise PackageProblem("unsafe_link", f"{(Path(base) / d).relative_to(path).as_posix()}: a package may not contain links")
        for n in sorted(names):
            p = Path(base) / n
            rel = p.relative_to(path).as_posix()
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                raise PackageProblem("unsafe_link", f"{rel}: a package may not contain links", path=rel)
            if not stat.S_ISREG(st.st_mode):
                raise PackageProblem("unsupported_entry", f"{rel}: only regular files and folders can be packaged", path=rel)
            total += st.st_size
            if len(out) + 1 > max_files or total > max_bytes:
                raise PackageProblem("package_too_large", f"the package exceeds the limit of {max_files} files / {max_bytes} bytes")
            out.append((rel, p.read_bytes(), bool(st.st_mode & 0o111)))
    return path.name, out


def read_zip(data: bytes, fallback_root: str, max_files: int = MAX_FILES,
             max_bytes: int = MAX_BYTES) -> tuple[str, list[tuple[str, bytes, bool]], list[str]]:
    """The files of a zip archive holding one package root: (root, files, notes). Every name is checked before any
    byte is extracted, and nothing is ever written to disk here."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise PackageProblem("unsupported_entry", f"not a readable zip archive: {exc}") from None
    notes: list[str] = []
    members: list[tuple[str, zipfile.ZipInfo, bool]] = []
    seen: set[str] = set()
    declared = 0
    unknown_modes = False
    with zf:
        for info in zf.infolist():
            raw = info.orig_filename
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise PackageProblem("unsafe_link", f"{raw}: a package may not contain links", path=raw)
            is_dir = raw.endswith("/") or stat.S_ISDIR(mode)
            name = safe_path(raw.rstrip("/") if is_dir else raw)
            if is_dir:
                continue
            if info.flag_bits & 0x1:
                raise PackageProblem("unsupported_entry", f"{raw}: encrypted entries are not supported", path=raw)
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                raise PackageProblem("unsupported_entry", f"{raw}: only regular files and folders can be packaged", path=raw)
            if name in seen:
                raise PackageProblem("path_collision", f"{raw!r} appears twice in the archive", path=raw)
            seen.add(name)
            declared += info.file_size
            if len(members) + 1 > max_files or declared > max_bytes:
                raise PackageProblem("package_too_large", f"the archive exceeds the limit of {max_files} files / {max_bytes} bytes")
            known = info.create_system == 3 and stat.S_IFMT(mode) == stat.S_IFREG
            unknown_modes = unknown_modes or not known
            members.append((name, info, bool(mode & 0o111) if known else False))
        check_paths(n for n, _, _ in members)
        tops = {n.split("/", 1)[0] for n, _, _ in members}
        nested = all("/" in n for n, _, _ in members)
        if members and len(tops) == 1 and nested:
            root, strip = next(iter(tops)), True
        elif any(n == ENTRY for n, _, _ in members) or not members:
            root, strip = fallback_root, False
        else:
            raise PackageProblem("unsupported_entry", "the archive must hold one package root: a single top-level folder, "
                                 f"or {ENTRY} at the top level (found {', '.join(sorted(tops)[:5])})")
        files: list[tuple[str, bytes, bool]] = []
        total = 0
        for name, info, executable in members:
            with zf.open(info) as fh:
                body = fh.read(max_bytes - total + 1)
            total += len(body)
            if total > max_bytes:
                raise PackageProblem("package_too_large", f"the archive expands beyond the limit of {max_bytes} bytes")
            files.append((name.split("/", 1)[1] if strip else name, body, executable))
    if unknown_modes:
        notes.append("The archive does not record Unix modes for every file; their executable flags are unknown and "
                     "were imported as not executable. Review the modes before exporting.")
    return root, files, notes


def write_zip(tree: dict[str, Any], read: Callable[[str], bytes]) -> bytes:
    """A reproducible archive of one tree: `<root>/<path>`, Unix modes in the external attributes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, e in sorted(tree["entries"].items()):
            info = zipfile.ZipInfo(f"{tree['root']}/{path}", date_time=ZIP_EPOCH)
            info.create_system = 3
            info.external_attr = (0o100755 if e["executable"] else 0o100644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, read(e["sha256"]))
    return buf.getvalue()


# --------------------------------------------------------------------------- operations of the working tree
def _payload(op: dict[str, Any], what: str = "replacement") -> bytes:
    if isinstance(op.get(what + "Base64"), str):
        try:
            return base64.b64decode(op[what + "Base64"], validate=True)
        except (binascii.Error, ValueError):
            raise PackageProblem("bad_operation", f"{what}Base64 is not valid base64") from None
    v = op.get(what, op.get("text") if what == "content" else None)
    if not isinstance(v, str):
        raise PackageProblem("bad_operation", f"{what} (text) or {what}Base64 is required")
    try:
        return v.encode("utf-8")
    except UnicodeEncodeError:
        raise PackageProblem("bad_operation", f"{what} is not valid Unicode text") from None


def apply_edits(data: bytes, edits: Any, path: str = "") -> bytes:
    """Replace byte ranges of `data` (all offsets refer to `data` itself). Refused: a range outside the file, two
    ranges that overlap, a range that splits a UTF-8 character of a text file, and an `expected` text that is not
    what the range holds (a stale edit)."""
    if not isinstance(edits, list) or not edits:
        raise PackageProblem("bad_operation", "edits must be a non-empty list of {start, end, replacement}")
    text = is_text(data)
    spans: list[tuple[int, int, bytes]] = []
    for e in edits:
        if not isinstance(e, dict):
            raise PackageProblem("bad_operation", "an edit is {start, end, replacement}")
        s, t = e.get("start"), e.get("end")
        if isinstance(s, bool) or isinstance(t, bool) or not isinstance(s, int) or not isinstance(t, int) or not 0 <= s <= t <= len(data):
            raise PackageProblem("edit_out_of_range", f"{path}: [{s},{t}) is not a byte range of a {len(data)}-byte file", path=path)
        if text:
            for p in (s, t):
                if p < len(data) and data[p] & 0xC0 == 0x80:
                    raise PackageProblem("edit_splits_character", f"{path}: byte {p} is inside a UTF-8 character", path=path)
        if "expected" in e or "expectedBase64" in e:
            if data[s:t] != _payload(e, "expected"):
                raise PackageProblem("edit_stale", f"{path}: bytes [{s},{t}) are not the expected text; the file changed", 409, path=path)
        spans.append((s, t, _payload(e)))
    spans.sort(key=lambda x: (x[0], x[1]))
    for (_, prev_end, _), (s, _, _) in zip(spans, spans[1:]):
        if s < prev_end:
            raise PackageProblem("edit_overlap", f"{path}: two edits overlap at byte {s}", path=path)
    out, pos = bytearray(), 0
    for s, t, rep in spans:
        out += data[pos:s] + rep
        pos = t
    out += data[pos:]
    return bytes(out)


def _under(entries: dict[str, Any], path: str) -> list[str]:
    """The entries a path names: the file itself, or every file under the folder."""
    if path in entries:
        return [path]
    return sorted(p for p in entries if p.startswith(path + "/"))


def apply_ops(tree: dict[str, Any], ops: Any, read: Callable[[str], bytes], origin: dict[str, Any],
              read_origin: Callable[[str], bytes], max_files: int = MAX_FILES,
              max_bytes: int = MAX_BYTES) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Apply the author's operations to a saved tree, in memory: (new tree, new blobs). Any refused operation
    raises before anything is returned, so a rejected list changes nothing.

        {"op": "edit", "path", "sha256"?, "edits": [{"start", "end", "expected"?, "replacement" | "replacementBase64"}]}
        {"op": "create", "path", "content" | "contentBase64", "executable"?}
        {"op": "replace", "path", "content" | "contentBase64"}      (whole content of an existing file)
        {"op": "rename", "from", "to"}                              (a file or a folder)
        {"op": "remove", "path"}                                    (a file or a folder)
        {"op": "mode", "path", "executable"}
        {"op": "restore", "path"}                                   (the origin's file again, removed or changed)
        {"op": "root", "name"}
    """
    if not isinstance(ops, list):
        raise PackageProblem("bad_operation", "ops must be a list")
    entries = {p: dict(e) for p, e in tree["entries"].items()}
    root = tree["root"]
    staged: dict[str, bytes] = {}

    def get(sha: str) -> bytes:
        return staged[sha] if sha in staged else read(sha)

    def put(path: str, data: bytes, executable: bool) -> None:
        h = _sha(data)
        staged.setdefault(h, data)
        entries[path] = {"sha256": h, "bytes": len(data), "executable": bool(executable)}

    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            raise PackageProblem("bad_operation", f"operation {i} is not an object")
        kind = op.get("op")
        try:
            if kind == "edit":
                path = safe_path(op.get("path"))
                if path not in entries:
                    raise PackageProblem("no_such_file", f"{path}: no such file", 404, path=path)
                e = entries[path]
                if op.get("sha256") not in (None, e["sha256"]):
                    raise PackageProblem("edit_stale", f"{path}: the edit was made against another version of the file", 409, path=path)
                put(path, apply_edits(get(e["sha256"]), op.get("edits"), path), e["executable"])
            elif kind in ("create", "replace"):
                path = safe_path(op.get("path"))
                if kind == "create" and (path in entries or _under(entries, path)):
                    raise PackageProblem("path_collision", f"{path}: already exists", 409, path=path)
                if kind == "replace" and path not in entries:
                    raise PackageProblem("no_such_file", f"{path}: no such file", 404, path=path)
                put(path, _payload(op, "content"), entries[path]["executable"] if kind == "replace" else bool(op.get("executable")))
            elif kind == "rename":
                src, dst = safe_path(op.get("from")), safe_path(op.get("to"))
                moved = _under(entries, src)
                if not moved:
                    raise PackageProblem("no_such_file", f"{src}: no such file or folder", 404, path=src)
                if dst == src or dst.startswith(src + "/"):
                    raise PackageProblem("path_collision", f"{dst}: a file cannot be moved onto or into itself", 409, path=dst)
                if dst in entries or _under(entries, dst):
                    raise PackageProblem("path_collision", f"{dst}: already exists", 409, path=dst)
                for p in moved:
                    entries[dst + p[len(src):]] = entries.pop(p)
            elif kind == "remove":
                path = safe_path(op.get("path"))
                gone = _under(entries, path)
                if not gone:
                    raise PackageProblem("no_such_file", f"{path}: no such file or folder", 404, path=path)
                for p in gone:
                    del entries[p]
            elif kind == "mode":
                path = safe_path(op.get("path"))
                if path not in entries:
                    raise PackageProblem("no_such_file", f"{path}: no such file", 404, path=path)
                if not isinstance(op.get("executable"), bool):
                    raise PackageProblem("bad_operation", "executable must be true or false")
                entries[path]["executable"] = op["executable"]
            elif kind == "restore":
                path = safe_path(op.get("path"))
                if path not in origin["entries"]:
                    raise PackageProblem("no_such_file", f"{path}: the origin has no such file", 404, path=path)
                o = origin["entries"][path]
                if path not in entries and _under(entries, path):
                    raise PackageProblem("path_collision", f"{path}: a folder is in the way", 409, path=path)
                put(path, read_origin(o["sha256"]), o["executable"])
            elif kind == "root":
                root = safe_component(op.get("name"), "the package root")
            else:
                raise PackageProblem("bad_operation", f"unknown operation {kind!r}")
            check_paths(entries)
        except PackageProblem as exc:
            exc.details.setdefault("operation", i)
            raise
    if len(entries) > max_files or sum(e["bytes"] for e in entries.values()) > max_bytes:
        raise PackageProblem("package_too_large", f"the package exceeds the limit of {max_files} files / {max_bytes} bytes")
    used = {e["sha256"] for e in entries.values()}
    return {"root": root, "entries": entries}, {h: b for h, b in staged.items() if h in used}


# --------------------------------------------------------------------------- validation
class _Yaml(yaml.SafeLoader):
    pass


def _unique_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> Any:
    seen = set()
    for key_node, _ in node.value:
        try:
            key = loader.construct_object(key_node, deep=True)
            dup = key in seen
            seen.add(key)
        except TypeError:
            continue
        if dup:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_Yaml.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)

_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_INLINE = re.compile(r"!?\[(?:[^\]\\]|\\.)*\]\(\s*(<[^>\n]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)")
_REFDEF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>\n]*>|\S+)")
_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]+:")


def split_frontmatter(text: str) -> tuple[str | None, list[str], int, str | None]:
    """(YAML text or None, the body lines, the 1-based line the body starts at, the problem if any)."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n").rstrip() != "---":
        return None, lines, 1, "missing"
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n").rstrip() == "---":
            return "".join(lines[1:i]), lines[i + 1:], i + 2, None
    return None, [], len(lines) + 1, "unterminated"


def links(lines: list[str], first_line: int = 1) -> list[dict[str, Any]]:
    """The Markdown link and image targets outside fenced blocks and code spans: [{line, column, target}]."""
    out = []
    fence: str | None = None
    for n, line in enumerate(lines):
        m = _FENCE.match(line)
        if m:
            mark = m.group(1)
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        plain = _CODE.sub(lambda c: " " * len(c.group(0)), line)
        found = [(m.start(1), m.group(1)) for m in _INLINE.finditer(plain)]
        ref = _REFDEF.match(plain)
        if ref:
            found.append((ref.start(1), ref.group(1)))
        for col, target in found:
            out.append({"line": first_line + n, "column": col + 1, "target": target.strip("<>")})
    return out


def resolve_link(target: str, base: str = "") -> tuple[str, str | None]:
    """("anchor" | "remote" | "unsafe" | "local", the package path of a local target)."""
    if not target or target.startswith("#"):
        return "anchor", None
    if target.startswith("//") or _SCHEME.match(target):
        return "remote", None
    path = unquote(target.split("#", 1)[0].split("?", 1)[0])
    if not path:
        return "anchor", None
    if path.startswith("/") or "\\" in path or "\x00" in path or re.match(r"^[A-Za-z]:", path):
        return "unsafe", None
    norm = posixpath.normpath(posixpath.join(posixpath.dirname(base), path))
    if norm == ".." or norm.startswith("../"):
        return "unsafe", None
    return "local", "" if norm == "." else norm


def _exists(entries: dict[str, Any], path: str) -> bool:
    return path == "" or path in entries or any(p.startswith(path.rstrip("/") + "/") for p in entries)


def references(tree: dict[str, Any], read: Callable[[str], bytes]) -> list[dict[str, Any]]:
    """Every local Markdown reference of the package's Markdown files: [{file, line, column, target, path, exists}]
    (what a rename or removal would break; nothing is rewritten for the author)."""
    out = []
    for path, e in sorted(tree["entries"].items()):
        if not path.lower().endswith((".md", ".markdown")) or e["bytes"] > 2 * 1024 * 1024:
            continue
        data = read(e["sha256"])
        if not is_text(data):
            continue
        text = data.decode("utf-8")
        body, first = text.splitlines(keepends=True), 1
        if path == ENTRY:
            _, body, first, problem = split_frontmatter(text)
            if problem == "missing":
                body, first = text.splitlines(keepends=True), 1
        for ln in links(body, first):
            kind, target = resolve_link(ln["target"], path)
            if kind in ("local", "unsafe"):
                out.append({"file": path, **ln, "kind": kind, "path": target,
                            "exists": kind == "local" and _exists(tree["entries"], target or "")})
    return out


def _diag(severity: str, code: str, message: str, file: str | None = None, line: int | None = None,
          repair: str | None = None, column: int | None = None) -> dict[str, Any]:
    return {"severity": severity, "code": code, "message": message, "file": file, "line": line, "column": column, "repair": repair}


def diagnose(tree: dict[str, Any], read: Callable[[str], bytes]) -> list[dict[str, Any]]:
    """The diagnostics of one tree. `error` blocks a ready-to-use export, `warning` is advice or material to review.
    Nothing is executed, rendered or fetched: files are read as bytes and SKILL.md as text."""
    out: list[dict[str, Any]] = []
    entries, root = tree["entries"], tree["root"]
    if not NAME_RE.match(root) or len(root) > 64:
        out.append(_diag("error", "root_name_invalid", f"The package root {root!r} is not a portable Skill name.", None, None,
                         "Rename the package: 1–64 lowercase letters, digits and single hyphens, not starting or ending with a hyphen."))
    for path, e in sorted(entries.items()):
        parts = path.split("/")
        if any(fnmatch.fnmatch(parts[-1], pat) for pat in PRIVATE_PATTERNS) or any(d in PRIVATE_DIRS for d in parts[:-1]):
            out.append(_diag("warning", "private_material", f"{path} looks like private material (credentials, history or traces).", path, None,
                             "Review it before export; remove it if it is not part of the Skill."))
    if ENTRY not in entries:
        out.append(_diag("error", "skill_md_missing", f"The package has no {ENTRY}.", None, None,
                         f"Create {ENTRY} at the package root with YAML frontmatter (name, description) and a Markdown body."))
        return out
    data = read(entries[ENTRY]["sha256"])
    if not is_text(data):
        out.append(_diag("error", "skill_md_not_text", f"{ENTRY} is not UTF-8 text.", ENTRY, 1, "Save it as UTF-8 text."))
        return out
    text = data.decode("utf-8")
    fm, body, body_line, problem = split_frontmatter(text)
    if problem == "missing":
        out.append(_diag("error", "frontmatter_missing", f"{ENTRY} does not start with YAML frontmatter.", ENTRY, 1,
                         "Start the file with a line `---`, then `name:` and `description:`, then a line `---`."))
        body, body_line = text.splitlines(keepends=True), 1
    elif problem == "unterminated":
        out.append(_diag("error", "frontmatter_unterminated", "The YAML frontmatter is not closed.", ENTRY, 1,
                         "Add a line `---` after the last frontmatter key."))
    meta: Any = None
    if fm is not None:
        try:
            meta = yaml.load(fm, Loader=_Yaml)  # noqa: S506 (a SafeLoader subclass)
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            dup = "duplicate key" in str(getattr(exc, "problem", "") or "")
            out.append(_diag("error", "yaml_duplicate_key" if dup else "yaml_invalid",
                             f"The frontmatter is not valid YAML: {getattr(exc, 'problem', None) or exc}.", ENTRY,
                             (mark.line + 2) if mark else 2,
                             "Keep each key once." if dup else "Fix the YAML syntax on this line (quotes, colons, indentation).",
                             (mark.column + 1) if mark else None))
            meta = None
        else:
            if not isinstance(meta, dict):
                out.append(_diag("error", "yaml_invalid", "The frontmatter must be a YAML mapping of keys to values.", ENTRY, 2,
                                 "Write `name: …` and `description: …` between the `---` lines."))
                meta = None
    if isinstance(meta, dict):
        def line_of(key: str) -> int:
            for i, ln in enumerate((fm or "").splitlines()):
                if re.match(rf"^{re.escape(key)}\s*:", ln):
                    return i + 2
            return 2

        name = meta.get("name")
        if "name" not in meta:
            out.append(_diag("error", "name_missing", "The frontmatter has no `name`.", ENTRY, 2, f"Add `name: {root}`."))
        elif not isinstance(name, str) or not NAME_RE.match(name) or len(name) > 64:
            out.append(_diag("error", "name_invalid", f"`name` {name!r} is not a valid Skill name.", ENTRY, line_of("name"),
                             "Use 1–64 lowercase letters, digits and single hyphens, not starting or ending with a hyphen."))
        elif name != root:
            out.append(_diag("error", "name_root_mismatch", f"`name` is {name!r} but the package root is {root!r}.", ENTRY, line_of("name"),
                             f"Change `name` to {root!r}, or rename the package to {name!r}."))
        desc = meta.get("description")
        if "description" not in meta:
            out.append(_diag("error", "description_missing", "The frontmatter has no `description`.", ENTRY, 2,
                             "Add `description:` saying what the Skill does and when to use it."))
        elif not isinstance(desc, str) or not desc.strip() or len(desc) > 1024:
            out.append(_diag("error", "description_invalid", "`description` must be 1–1024 characters of text.", ENTRY, line_of("description"),
                             "Write a non-empty description of at most 1024 characters."))
        comp = meta.get("compatibility")
        if "compatibility" in meta and (not isinstance(comp, str) or not comp.strip() or len(comp) > 500):
            out.append(_diag("error", "compatibility_invalid", "`compatibility` must be 1–500 characters of text.", ENTRY, line_of("compatibility"),
                             "Shorten it, or remove the key."))
        md = meta.get("metadata")
        if "metadata" in meta and (not isinstance(md, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in md.items())):
            out.append(_diag("error", "metadata_invalid", "`metadata` must map text keys to text values.", ENTRY, line_of("metadata"),
                             "Quote the values, or remove the key."))
        for key in ("license", "allowed-tools"):
            if key in meta and not isinstance(meta[key], str):
                out.append(_diag("error", f"{key.replace('-', '_')}_invalid", f"`{key}` must be text.", ENTRY, line_of(key), "Quote the value."))
        for key in meta:
            if key not in KNOWN_KEYS:
                out.append(_diag("warning", "unknown_key", f"`{key}` is not a key of the Agent Skills format; it is kept as written.", ENTRY,
                                 line_of(str(key)), "Nothing to do if a host you use reads it."))
    for ln in links(body, body_line):
        kind, target = resolve_link(ln["target"], ENTRY)
        if kind == "unsafe":
            out.append(_diag("error", "unsafe_link", f"The link {ln['target']!r} points outside the package.", ENTRY, ln["line"],
                             "Link to a file inside the package with a relative path.", ln["column"]))
        elif kind == "local" and not _exists(entries, target or ""):
            out.append(_diag("error", "broken_link", f"The link {ln['target']!r} names a file the package does not have.", ENTRY, ln["line"],
                             f"Add {target}, or change or remove the link.", ln["column"]))
    if len(body) > 500:
        out.append(_diag("warning", "long_body", f"The body of {ENTRY} has {len(body)} lines.", ENTRY, body_line,
                         "Consider moving detail into referenced files (advice only)."))
    return out


# --------------------------------------------------------------------------- views
def file_view(tree: dict[str, Any], path: str, read: Callable[[str], bytes]) -> dict[str, Any]:
    if path not in tree["entries"]:
        raise PackageProblem("no_such_file", f"{path}: no such file", 404, path=path)
    e = tree["entries"][path]
    data = read(e["sha256"])
    text = data.decode("utf-8") if is_text(data) and len(data) <= 2 * 1024 * 1024 else None
    out: dict[str, Any] = {"path": path, **e, "binary": text is None, "text": text}
    if text is None:
        out["hex"] = data[:256].hex()
    return out


def _lines(data: bytes) -> list[str]:
    return data.decode("utf-8").splitlines(keepends=True)


def diff_trees(origin: dict[str, Any], tree: dict[str, Any], read_origin: Callable[[str], bytes],
               read: Callable[[str], bytes]) -> dict[str, Any]:
    """The working tree against its origin: per file added / removed / modified (text hunks or a binary note) and
    mode changes. A rename shows as a removal plus an addition."""
    files = []
    a, b = origin["entries"], tree["entries"]
    for path in sorted(set(a) | set(b)):
        old, new = a.get(path), b.get(path)
        if old and new and old["sha256"] == new["sha256"] and old["executable"] == new["executable"]:
            continue
        f: dict[str, Any] = {"path": path, "status": "added" if not old else "removed" if not new else "modified",
                             "old": old, "new": new, "mode": bool(old and new and old["executable"] != new["executable"]),
                             "content": not (old and new and old["sha256"] == new["sha256"])}
        if f["content"]:
            od = read_origin(old["sha256"]) if old else b""
            nd = read(new["sha256"]) if new else b""
            if is_text(od) and is_text(nd) and len(od) + len(nd) <= 4 * 1024 * 1024:
                ol, nl = _lines(od), _lines(nd)
                hunks = []
                for group in difflib.SequenceMatcher(None, ol, nl, autojunk=False).get_grouped_opcodes(3):
                    rows = []
                    for tag, i1, i2, j1, j2 in group:
                        if tag == "equal":
                            rows += [{"op": " ", "text": x} for x in ol[i1:i2]]
                        else:
                            rows += [{"op": "-", "text": x} for x in ol[i1:i2]] + [{"op": "+", "text": x} for x in nl[j1:j2]]
                    hunks.append({"oldStart": group[0][1] + 1, "oldLines": group[-1][2] - group[0][1],
                                  "newStart": group[0][3] + 1, "newLines": group[-1][4] - group[0][3], "lines": rows})
                f |= {"binary": False, "hunks": hunks}
            else:
                f |= {"binary": True, "hunks": []}
        files.append(f)
    return {"rootChanged": origin["root"] != tree["root"], "originRoot": origin["root"], "root": tree["root"], "files": files}


def tree_view(tree: dict[str, Any]) -> dict[str, Any]:
    ident = identity(tree)
    return {"root": tree["root"], "snapshot": ident["digest"].split(":", 1)[1], "identity": ident,
            "entries": [{"path": p, **e} for p, e in sorted(tree["entries"].items())]}


# --------------------------------------------------------------------------- the store
def _write(path: Path, data: bytes) -> None:
    """Write a new file completely before it gets its name."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _checkpoint(name: str) -> None:
    """A named point of a save, between its durable steps (tests interrupt a save here)."""


class DraftStore:
    def __init__(self, root: Path, max_files: int = MAX_FILES, max_bytes: int = MAX_BYTES):
        self.root = root
        self.max_files = max_files
        self.max_bytes = max_bytes
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ----- storage
    def _dir(self, draft_id: str) -> Path:
        if not isinstance(draft_id, str) or not re.match(r"^[a-z0-9]{8,32}$", draft_id):
            raise PackageProblem("no_such_draft", "no such draft", 404)
        d = self.root / draft_id
        if not (d / "draft.json").is_file():
            raise PackageProblem("no_such_draft", "no such draft", 404)
        return d

    @contextmanager
    def _locked(self, draft_id: str):
        d = self._dir(draft_id)
        with self._guard:
            lock = self._locks.setdefault(draft_id, threading.Lock())
        with lock, open(d / "lock", "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield d
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    @staticmethod
    def _json(path: Path) -> dict[str, Any]:
        return json.loads(path.read_text("utf-8"))

    def _reader(self, d: Path) -> Callable[[str], bytes]:
        def read(sha: str) -> bytes:
            data = (d / "blobs" / sha).read_bytes()
            if _sha(data) != sha:
                raise PackageProblem("draft_corrupt", "a stored file does not match its recorded SHA-256", 500)
            return data
        return read

    def _tree(self, d: Path, snapshot: str) -> dict[str, Any]:
        if not re.match(r"^[0-9a-f]{64}$", snapshot or "") or not (d / "snapshots" / f"{snapshot}.json").is_file():
            raise PackageProblem("no_such_snapshot", "the draft has no such saved version", 404)
        t = self._json(d / "snapshots" / f"{snapshot}.json")
        return {"root": t["root"], "entries": t["entries"]}

    def _meta(self, d: Path) -> dict[str, Any]:
        return self._json(d / "draft.json")

    def _summary(self, d: Path) -> dict[str, Any]:
        m = self._meta(d)
        head = self._tree(d, m["head"])
        origin = self._json(d / "origin.json")
        return {"id": m["id"], "name": head["root"], "createdAt": m["createdAt"], "savedAt": m["savedAt"], "token": m["token"],
                "snapshot": m["head"], "files": len(head["entries"]), "origin": m["origin"],
                "changed": snapshot_id(origin) != m["head"]}

    # ----- creation
    def _create(self, tree: dict[str, Any], blobs: dict[str, bytes], origin_meta: dict[str, Any],
                head: tuple[dict[str, Any], dict[str, bytes]] | None = None) -> dict[str, Any]:
        """A new draft whose origin is `tree`; its first saved version is `head` (default: the origin itself). The
        folder is complete before it gets its name."""
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        draft_id = secrets.token_hex(8)
        tmp = self.root / f".{draft_id}.tmp"
        try:
            for sub in ("blobs", "snapshots", "checks"):
                (tmp / sub).mkdir(parents=True, mode=0o700)
            head_tree, head_blobs = head or (tree, {})
            for h, data in {**blobs, **head_blobs}.items():
                _write(tmp / "blobs" / h, data)
            now = _now()
            _write(tmp / "origin.json", json.dumps(tree, sort_keys=True).encode())
            sid = snapshot_id(head_tree)
            _write(tmp / "snapshots" / f"{sid}.json", json.dumps({**head_tree, "savedAt": now}, sort_keys=True).encode())
            origin_meta = {**origin_meta, "identity": identity(tree)["digest"], "empty": not tree["entries"]}
            _write(tmp / "draft.json", json.dumps({"id": draft_id, "createdAt": now, "savedAt": now, "origin": origin_meta,
                                                   "head": sid, "token": secrets.token_hex(8)}).encode())
            os.rename(tmp, self.root / draft_id)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return self.get(draft_id)

    def new(self, name: Any, description: Any) -> dict[str, Any]:
        """New: an empty origin and a first saved version holding SKILL.md with frontmatter and a body."""
        if not isinstance(name, str) or not NAME_RE.match(name) or len(name) > 64:
            raise PackageProblem("name_invalid", "The package name must be 1–64 lowercase letters, digits and single hyphens.")
        if not isinstance(description, str) or not description.strip() or len(description) > 1024 or "\n" in description.strip():
            raise PackageProblem("description_invalid", "The description must be one line of 1–1024 characters.")
        text = f"---\nname: {name}\ndescription: {json.dumps(description.strip(), ensure_ascii=False)}\n---\n\n# {name}\n\n"
        head = build_tree(name, [(ENTRY, text.encode("utf-8"), False)])
        return self._create({"root": name, "entries": {}}, {}, {"kind": "new", "label": "New package (empty origin)"}, head)

    def import_files(self, root: str, files: Iterable[tuple[str, bytes, bool]], origin_meta: dict[str, Any],
                     head: tuple[str, Iterable[tuple[str, bytes, bool]]] | None = None) -> dict[str, Any]:
        """A new draft whose origin is these files; `head` (root, files): a first saved version other than the origin."""
        tree, blobs = build_tree(root, files, self.max_files, self.max_bytes)
        return self._create(tree, blobs, origin_meta,
                            build_tree(head[0], head[1], self.max_files, self.max_bytes) if head is not None else None)

    def import_path(self, path: str) -> dict[str, Any]:
        """Import one package root from a folder or a .zip archive on this server into a separate draft."""
        p = Path(path).expanduser()
        if not p.is_absolute():
            raise PackageProblem("import_not_found", "Give the absolute path of a package folder or a .zip archive.")
        if self._inside(p):
            raise PackageProblem("unsafe_path", "The editor's own storage cannot be imported.")
        if p.is_dir():
            root, files = read_directory(p, self.max_files, self.max_bytes)
            return self.import_files(root, files, {"kind": "import", "transport": "directory", "path": str(p), "label": str(p)})
        if p.is_file() and not p.is_symlink():
            if p.stat().st_size > self.max_bytes:
                raise PackageProblem("package_too_large", f"the archive exceeds the limit of {self.max_bytes} bytes")
            return self.import_archive(p.name, p.read_bytes(), str(p))
        raise PackageProblem("import_not_found", f"{p}: no such folder or archive", 404)

    def import_archive(self, filename: str, data: bytes, path: str | None = None) -> dict[str, Any]:
        stem = re.sub(r"\.zip$", "", os.path.basename(filename or "package"), flags=re.I) or "package"
        root, files, notes = read_zip(data, stem, self.max_files, self.max_bytes)
        return self.import_files(root, files, {"kind": "import", "transport": "zip", "path": path, "label": path or filename,
                                               "notes": notes})

    def _inside(self, p: Path) -> bool:
        try:
            p.resolve().relative_to(self.root.resolve())
        except ValueError:
            return False
        return True

    # ----- reading
    def list(self) -> list[dict[str, Any]]:
        out = []
        if self.root.is_dir():
            for d in self.root.iterdir():
                if d.is_dir() and not d.name.startswith(".") and (d / "draft.json").is_file():
                    try:
                        out.append(self._summary(d))
                    except (OSError, ValueError, KeyError, PackageProblem):
                        continue
        return sorted(out, key=lambda s: s["savedAt"], reverse=True)

    def get(self, draft_id: str) -> dict[str, Any]:
        d = self._dir(draft_id)
        m = self._meta(d)
        head = self._tree(d, m["head"])
        origin = self._json(d / "origin.json")
        check = self._check_of(d, m["head"])
        return {**self._summary(d), "tree": tree_view(head), "originTree": tree_view(origin),
                "diff": diff_trees(origin, head, self._reader(d), self._reader(d)),
                "diagnostics": diagnose(head, self._reader(d)), "references": references(head, self._reader(d)),
                "check": check, "snapshots": self.snapshots(draft_id)}

    def snapshots(self, draft_id: str) -> list[dict[str, Any]]:
        d = self._dir(draft_id)
        head = self._meta(d)["head"]
        out = []
        for f in (d / "snapshots").glob("*.json"):
            t = self._json(f)
            c = self._check_of(d, f.stem)
            out.append({"snapshot": f.stem, "savedAt": t.get("savedAt"), "head": f.stem == head, "files": len(t["entries"]),
                        "checked": c is not None, "ok": bool(c and c["ok"])})
        return sorted(out, key=lambda s: (s["savedAt"] or "", s["head"]), reverse=True)

    def working(self, draft_id: str, base: str | None, ops: Any, file: str | None = None) -> dict[str, Any]:
        """The author's working tree: the saved version `base` (default: the head) with `ops` applied in memory.
        Nothing is written."""
        d = self._dir(draft_id)
        m = self._meta(d)
        read = self._reader(d)
        origin = self._json(d / "origin.json")
        tree, staged = apply_ops(self._tree(d, base or m["head"]), ops or [], read, origin, read, self.max_files, self.max_bytes)

        def get(sha: str) -> bytes:
            return staged[sha] if sha in staged else read(sha)

        out = {"base": base or m["head"], "head": m["head"], "token": m["token"], "stale": (base or m["head"]) != m["head"],
               "tree": tree_view(tree), "diff": diff_trees(origin, tree, read, get), "diagnostics": diagnose(tree, get),
               "references": references(tree, get), "dirty": snapshot_id(tree) != (base or m["head"])}
        if file is not None:
            out["file"] = file_view(tree, safe_path(file), get) if file in tree["entries"] else None
        return out

    def file(self, draft_id: str, path: str, snapshot: str | None = None, origin: bool = False) -> dict[str, Any]:
        d = self._dir(draft_id)
        tree = self._json(d / "origin.json") if origin else self._tree(d, snapshot or self._meta(d)["head"])
        return file_view(tree, safe_path(path), self._reader(d))

    def read_bytes(self, draft_id: str, path: str, snapshot: str | None = None) -> bytes:
        d = self._dir(draft_id)
        tree = self._tree(d, snapshot or self._meta(d)["head"])
        if path not in tree["entries"]:
            raise PackageProblem("no_such_file", f"{path}: no such file", 404, path=path)
        return self._reader(d)(tree["entries"][path]["sha256"])

    # ----- saving
    def save(self, draft_id: str, token: Any, ops: Any) -> dict[str, Any]:
        """Commit the author's operations as the next saved version, if `token` still names the draft's generation.
        A conflict (409 draft_conflict) and a rejected or no-op list change no file."""
        with self._locked(draft_id) as d:
            m = self._meta(d)
            if token != m["token"]:
                raise PackageProblem("draft_conflict", "The draft was saved from somewhere else since you opened it. Your edits are "
                                     "kept here; reload the saved version or save yours as a separate draft.", 409,
                                     token=m["token"], snapshot=m["head"], savedAt=m["savedAt"])
            read = self._reader(d)
            origin = self._json(d / "origin.json")
            tree, staged = apply_ops(self._tree(d, m["head"]), ops or [], read, origin, read, self.max_files, self.max_bytes)
            sid = snapshot_id(tree)
            if sid == m["head"]:
                return {**self.get(draft_id), "unchanged": True}
            for h, data in staged.items():
                if not (d / "blobs" / h).is_file():
                    _write(d / "blobs" / h, data)
            _checkpoint("blobs")
            now = _now()
            _write(d / "snapshots" / f"{sid}.json", json.dumps({**tree, "savedAt": now}, sort_keys=True).encode())
            _checkpoint("manifest")
            _write(d / "draft.json", json.dumps({**m, "head": sid, "token": secrets.token_hex(8), "savedAt": now}).encode())
            _checkpoint("switched")
        return {**self.get(draft_id), "unchanged": False}

    def fork(self, draft_id: str, base: str | None, ops: Any) -> dict[str, Any]:
        """Save as a separate draft: the same origin, and `base` with the author's operations as its saved version."""
        d = self._dir(draft_id)
        m = self._meta(d)
        read = self._reader(d)
        origin = self._json(d / "origin.json")
        tree, staged = apply_ops(self._tree(d, base or m["head"]), ops or [], read, origin, read, self.max_files, self.max_bytes)
        blobs = {e["sha256"]: read(e["sha256"]) for e in origin["entries"].values()}
        head_blobs = {e["sha256"]: (staged[e["sha256"]] if e["sha256"] in staged else read(e["sha256"])) for e in tree["entries"].values()}
        return self._create({"root": origin["root"], "entries": origin["entries"]}, blobs,
                            {k: v for k, v in m["origin"].items() if k not in ("identity", "empty")} | {"forkedFrom": draft_id},
                            (tree, head_blobs))

    def delete(self, draft_id: str) -> None:
        with self._locked(draft_id) as d:
            gone = d.with_name(f".{d.name}.deleted")
            os.rename(d, gone)
        shutil.rmtree(gone, ignore_errors=True)
        with self._guard:
            self._locks.pop(draft_id, None)

    # ----- check and export
    def _check_of(self, d: Path, snapshot: str) -> dict[str, Any] | None:
        f = d / "checks" / f"{snapshot}.json"
        return self._json(f) if f.is_file() else None

    def check(self, draft_id: str, snapshot: str | None = None) -> dict[str, Any]:
        """Check one saved version; the result belongs to that snapshot identity only."""
        d = self._dir(draft_id)
        sid = snapshot or self._meta(d)["head"]
        tree = self._tree(d, sid)
        diags = diagnose(tree, self._reader(d))
        errors = [x for x in diags if x["severity"] == "error"]
        result = {"snapshot": sid, "identity": identity(tree)["digest"], "checkedAt": _now(), "ok": not errors, "errors": errors,
                  "warnings": [x for x in diags if x["severity"] != "error"],
                  "files": [{"path": p, **e} for p, e in sorted(tree["entries"].items())]}
        _write(d / "checks" / f"{sid}.json", json.dumps(result).encode())
        return {**result, "current": sid == self._meta(d)["head"]}

    def _checked(self, d: Path, snapshot: Any) -> dict[str, Any]:
        if not isinstance(snapshot, str):
            raise PackageProblem("not_checked", "Name the checked saved version to export.")
        tree = self._tree(d, snapshot)
        c = self._check_of(d, snapshot)
        if c is None:
            raise PackageProblem("not_checked", "This saved version has not been checked. Check it, then export it.", 409)
        if not c["ok"]:
            raise PackageProblem("check_failed", "This saved version has blocking errors; it can be edited and saved, not exported.", 409,
                                 errors=c["errors"])
        if c["identity"] != identity(tree)["digest"]:
            raise PackageProblem("draft_corrupt", "The check belongs to another snapshot.", 500)
        return tree

    def checked_files(self, draft_id: str, snapshot: Any) -> tuple[dict[str, Any], str, list[tuple[str, bytes, bool]], str]:
        """(origin, root, files, identity digest) of exactly the checked snapshot: what a host publishes from."""
        d = self._dir(draft_id)
        tree = self._checked(d, snapshot)
        read = self._reader(d)
        files = [(p, read(e["sha256"]), e["executable"]) for p, e in sorted(tree["entries"].items())]
        return self._meta(d)["origin"], tree["root"], files, identity(tree)["digest"]

    def origin(self, draft_id: str) -> dict[str, Any]:
        return self._meta(self._dir(draft_id))["origin"]

    def archive(self, draft_id: str, snapshot: Any) -> tuple[str, bytes]:
        d = self._dir(draft_id)
        tree = self._checked(d, snapshot)
        return tree["root"], write_zip(tree, self._reader(d))

    def export(self, draft_id: str, snapshot: Any, fmt: str, target: Any) -> dict[str, Any]:
        """Export exactly the checked snapshot to a new target: `directory` creates `<target>/<root>`, `zip` the file
        `<target>`. An existing target, the origin and the editor's own storage are never written."""
        d = self._dir(draft_id)
        tree = self._checked(d, snapshot)
        read = self._reader(d)
        if not isinstance(target, str) or not target or not Path(target).expanduser().is_absolute():
            raise PackageProblem("bad_target", "Give an absolute path for the export target.")
        t = Path(target).expanduser()
        dest = t / tree["root"] if fmt == "directory" else t
        parent = dest.parent
        if not parent.is_dir():
            raise PackageProblem("bad_target", f"{parent}: no such folder")
        if self._inside(dest):
            raise PackageProblem("bad_target", "The editor's own storage is not an export target.")
        origin_path = self._meta(d)["origin"].get("path")
        if origin_path and Path(origin_path).resolve() == dest.resolve():
            raise PackageProblem("target_exists", f"{dest} is this draft's origin; export to another place.", 409)
        if dest.exists() or dest.is_symlink():
            raise PackageProblem("target_exists", f"{dest} already exists; nothing was overwritten.", 409)
        tmp = parent / f".{dest.name}.{secrets.token_hex(4)}.export"
        try:
            if fmt == "directory":
                tmp.mkdir(mode=0o755)
                for path, e in sorted(tree["entries"].items()):
                    f = tmp / path
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(read(e["sha256"]))
                    os.chmod(f, 0o755 if e["executable"] else 0o644)
                _, files = read_directory(tmp)
                back, _ = build_tree(tree["root"], files)
                if snapshot_id(back) != snapshot:
                    lossy = sorted(p for p in tree["entries"] if back["entries"].get(p) != tree["entries"][p])
                    raise PackageProblem("export_lossy", "This folder cannot keep the bytes or executable flags of "
                                         f"{', '.join(lossy[:5]) or 'the package'}; export a .zip archive instead.", 409, files=lossy)
                if dest.exists() or dest.is_symlink():
                    raise PackageProblem("target_exists", f"{dest} already exists; nothing was overwritten.", 409)
                os.rename(tmp, dest)
            elif fmt == "zip":
                data = write_zip(tree, read)
                root, files, _ = read_zip(data, tree["root"])
                back, _ = build_tree(root, files)
                if snapshot_id(back) != snapshot:
                    raise PackageProblem("export_lossy", "The archive would not reproduce the checked snapshot.", 500)
                tmp.write_bytes(data)
                try:
                    os.link(tmp, dest)  # fails if the target appeared meanwhile: never an overwrite
                except FileExistsError:
                    raise PackageProblem("target_exists", f"{dest} already exists; nothing was overwritten.", 409) from None
                finally:
                    tmp.unlink(missing_ok=True)
            else:
                raise PackageProblem("bad_target", "format must be `directory` or `zip`")
        except OSError as exc:
            raise PackageProblem("export_failed", f"The export could not be written: {exc.strerror or exc}", 500) from None
        finally:
            if tmp.is_dir():
                shutil.rmtree(tmp, ignore_errors=True)
            elif tmp.exists():
                tmp.unlink(missing_ok=True)
        return {"snapshot": snapshot, "identity": identity(tree)["digest"], "format": fmt, "target": str(dest),
                "files": [{"path": p, **e} for p, e in sorted(tree["entries"].items())]}


# --------------------------------------------------------------------------- the API under /api/v1/skill-packages
from fastapi import APIRouter, Depends, Query, Request, Response  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from .deps import AppContext, require_auth, require_auth_mutating  # noqa: E402
from .errors import ApiError  # noqa: E402


def _origin_visible(ctx: AppContext, origin: Any, viewer: str | None) -> bool:
    """A draft forked from the bound Skill of a workflow names that workflow: it is shown to who may see the workflow."""
    from .workflows import library

    return not isinstance(origin, dict) or origin.get("kind") != "bound" or library.visible(ctx, origin.get("workflow"), viewer)


def authorize(ctx: AppContext, draft_id: str, viewer: str | None, discard: bool = False) -> None:
    """Authorize one operation on a draft under the host policy of now, wherever the operation is served (this
    router, skill_verification.py, publication in workflows/library.py). A draft forked from the bound Skill of a
    workflow the viewer may not see does not exist for it (404 `no_such_draft`). Such a draft is that Skill's source:
    while host policy revokes the viewer's `source` privilege on the workflow (or on the one it was forked from),
    every operation on the draft but discarding it is refused (403 `source_denied`). A missing draft passes: the
    operation reports it itself."""
    from .workflows import library

    idx = library.store(ctx).index()
    if not (idx["hidden"] or idx["revoked"]):
        return
    try:
        origin = store(ctx).origin(draft_id)
    except PackageProblem:
        return
    if not _origin_visible(ctx, origin, viewer):
        raise PackageProblem("no_such_draft", "no such draft", 404)
    if (isinstance(origin, dict) and origin.get("kind") == "bound" and not discard
            and not library.allowed(ctx, origin.get("workflow"), viewer, "source")):
        raise PackageProblem("source_denied", "host policy does not permit reading the source of the Skill this "
                                              "draft was made from: it can only be discarded", 403)


def _scope(request: Request) -> None:
    """Route dependency: a draft or a binding of a workflow the `?as=` principal may not see does not exist for it,
    and every operation on a draft is authorized by `authorize`."""
    from .workflows import library

    ctx, q = request.app.state.ctx, request.query_params
    library.guard(ctx, q.get("as"), q.get("workflow"), (q.get("run"),))
    draft_id = request.path_params.get("draft_id")
    if draft_id:
        try:
            authorize(ctx, draft_id, q.get("as"), discard=request.method == "DELETE")
        except PackageProblem as exc:
            raise _api(exc) from None

router = APIRouter(dependencies=[Depends(_scope)])
HOST_ID = "local"  # this app is the one workflow host a bound Skill can be opened from


def store(ctx: AppContext) -> DraftStore:
    s = ctx.extra.get("skill_packages")
    if s is None:
        conf = getattr(ctx.settings, "skill_packages", None) or {}
        s = ctx.extra["skill_packages"] = DraftStore(ctx.settings.state_dir / "skill-packages",
                                                     int(conf.get("max_files", MAX_FILES)), int(conf.get("max_bytes", MAX_BYTES)))
    return s


def _api(exc: PackageProblem) -> ApiError:
    return ApiError(exc.status, exc.code, str(exc), exc.details)


class NewIn(BaseModel):
    kind: str = Field(pattern="^(new|import|archive|bound)$")
    name: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=2000)
    path: str | None = Field(None, max_length=4000)
    base64: str | None = None
    host: str | None = Field(None, max_length=100)
    workflow: str | None = Field(None, max_length=200)
    revision: int | None = None
    nodePath: list[str] | None = None
    digest: str | None = Field(None, max_length=200)
    run: str | None = Field(None, max_length=36)


class OpsIn(BaseModel):
    base: str | None = Field(None, max_length=64)
    ops: list[dict] = Field(default_factory=list, max_length=5000)
    file: str | None = Field(None, max_length=1000)


class SaveIn(BaseModel):
    token: str = Field(max_length=64)
    ops: list[dict] = Field(default_factory=list, max_length=5000)


class CheckIn(BaseModel):
    snapshot: str | None = Field(None, max_length=64)


class ExportIn(BaseModel):
    snapshot: str = Field(max_length=64)
    format: str = Field(pattern="^(directory|zip)$")
    target: str = Field(max_length=4000)


@router.get("/skill-packages/drafts")
def list_drafts(as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    return {"drafts": [d for d in store(ctx).list() if _origin_visible(ctx, d.get("origin"), as_)], "host": HOST_ID,
            "limits": {"maxFiles": store(ctx).max_files, "maxBytes": store(ctx).max_bytes}}


@router.post("/skill-packages/drafts", status_code=201)
def create_draft(body: NewIn, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth_mutating)):
    s = store(ctx)
    if body.kind == "bound":
        from .workflows import library

        library.guard(ctx, as_, body.workflow, (body.run,))
    try:
        if body.kind == "new":
            return s.new(body.name, body.description)
        if body.kind == "import":
            return s.import_path(body.path or "")
        if body.kind == "archive":
            try:
                data = base64.b64decode(body.base64 or "", validate=True)
            except (binascii.Error, ValueError):
                raise PackageProblem("unsupported_entry", "the upload is not valid base64") from None
            if len(data) > s.max_bytes:
                raise PackageProblem("package_too_large", f"the archive exceeds the limit of {s.max_bytes} bytes")
            return s.import_archive(body.name or "package.zip", data)
        from .workflows import bindings

        return bindings.fork_bound(ctx, s, body.host, body.workflow, body.revision, body.nodePath or [], body.digest,
                                   body.run, as_)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.get("/skill-packages/drafts/{draft_id}")
def get_draft(draft_id: str, ctx: AppContext = Depends(require_auth)):
    try:
        return store(ctx).get(draft_id)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.delete("/skill-packages/drafts/{draft_id}")
def delete_draft(draft_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    try:
        store(ctx).delete(draft_id)
    except PackageProblem as exc:
        raise _api(exc) from None
    return {"deleted": draft_id}


@router.get("/skill-packages/drafts/{draft_id}/file")
def get_file(draft_id: str, path: str = Query(..., max_length=1000), snapshot: str | None = Query(None, max_length=64),
             origin: bool = False, ctx: AppContext = Depends(require_auth)):
    try:
        return store(ctx).file(draft_id, path, snapshot, origin)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.post("/skill-packages/drafts/{draft_id}/working")
def post_working(draft_id: str, body: OpsIn, ctx: AppContext = Depends(require_auth)):
    """The working tree (the saved version plus the author's operations), computed without writing anything."""
    try:
        return store(ctx).working(draft_id, body.base, body.ops, body.file)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.post("/skill-packages/drafts/{draft_id}/save")
def save_draft(draft_id: str, body: SaveIn, ctx: AppContext = Depends(require_auth_mutating)):
    try:
        return store(ctx).save(draft_id, body.token, body.ops)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.post("/skill-packages/drafts/{draft_id}/fork", status_code=201)
def fork_draft(draft_id: str, body: OpsIn, ctx: AppContext = Depends(require_auth_mutating)):
    try:
        return store(ctx).fork(draft_id, body.base, body.ops)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.post("/skill-packages/drafts/{draft_id}/check")
def check_draft(draft_id: str, body: CheckIn, ctx: AppContext = Depends(require_auth_mutating)):
    try:
        return store(ctx).check(draft_id, body.snapshot)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.post("/skill-packages/drafts/{draft_id}/export")
def export_draft(draft_id: str, body: ExportIn, ctx: AppContext = Depends(require_auth_mutating)):
    try:
        return store(ctx).export(draft_id, body.snapshot, body.format, body.target)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.get("/skill-packages/drafts/{draft_id}/archive")
def download_archive(draft_id: str, snapshot: str = Query(..., max_length=64), ctx: AppContext = Depends(require_auth)):
    """The checked snapshot as a .zip download (the same bytes `export` writes)."""
    try:
        root, data = store(ctx).archive(draft_id, snapshot)
    except PackageProblem as exc:
        raise _api(exc) from None
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{re.sub(r"[^A-Za-z0-9._-]", "_", root)}.zip"', "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


def _segments(path: str) -> list[str]:
    return [p for p in path.split("/") if p]


@router.get("/skill-packages/bound")
def get_bound(host: str = Query(..., max_length=100), workflow: str | None = Query(None, max_length=200),
              revision: int | None = Query(None), path: str = Query(..., max_length=1000),
              run: str | None = Query(None, max_length=36), as_: str | None = Query(None, alias="as"),
              ctx: AppContext = Depends(require_auth)):
    """Resolve the Skill an Agent node binds (host, workflow id, immutable revision, full node path; or a run, whose
    pinned definition is used) and, when its source is readable, the verified read-only package."""
    from .workflows import bindings

    try:
        return bindings.open_bound(ctx, host, workflow, revision, _segments(path), run, as_)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.get("/skill-packages/bound/file")
def get_bound_file(host: str = Query(..., max_length=100), workflow: str | None = Query(None, max_length=200),
                   revision: int | None = Query(None), path: str = Query(..., max_length=1000),
                   file: str = Query(..., max_length=1000), run: str | None = Query(None, max_length=36),
                   as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """One file of the bound package, read-only (the binding is resolved and its bytes verified again)."""
    from .workflows import bindings

    try:
        return bindings.bound_file(ctx, host, workflow, revision, _segments(path), file, run, as_)
    except PackageProblem as exc:
        raise _api(exc) from None
