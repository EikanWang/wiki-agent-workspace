"""Source components: a folder on this server (`/abs/path`) or on a machine of the Machines view (`<machine>:/path`,
reached over the app's shared ssh connection) that the source tools (`source.list@1`, `source.read@1`,
`source.search@1`) list, read and search. A Source body is {location, include, exclude, scope, description?}:

- `include` / `exclude` are glob patterns on the path inside the folder (`*` and `?` stay within one folder, `**`
  crosses folders); a file is visible when it matches an include and no exclude.
- `scope: project`: every source tool of the project sees the latest revision of the Source; `scope: pinned`: only a
  Tool revision that pins it (`sources` of the Tool) or a Tool called by an Agent that pins it (`sources` of the Agent).

The folder is read live at each call (the author keeps its content stable). A tool path is `<source name>/<path in the
folder>`; a path never leaves the folder (no `..`, no absolute path, no symlink pointing outside).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

from .. import remotefs

SCOPES = ("project", "pinned")
MAX_SCAN = 20000  # files looked at in one folder per call
MAX_LIST = 1000  # files one list call returns
MAX_READ = 1024 * 1024  # bytes of one read
MAX_SEARCH_FILE = 1024 * 1024  # larger files are not searched
MAX_HITS = 200
SNIPPET = 300
SSH_TIMEOUT = 60
# the app's machine registry (`machines.registry.MachineRegistry`), set at app start-up; None: no machine is reachable
MACHINES: Any = None


# ====================================================================== the body
def empty() -> dict[str, Any]:
    return {"location": "", "include": ["**"], "exclude": [".git/**"], "scope": "project", "description": ""}


def _diag(path: str, code: str, message: str, severity: str = "error", repair: str | None = None) -> dict[str, Any]:
    return {"path": path, "code": code, "message": message, "severity": severity, **({"repair": repair} if repair else {})}


def problems(body: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    loc = body.get("location")
    if not isinstance(loc, str) or not loc.strip():
        out.append(_diag("location", "missing_location", "give a folder: /path on this server or machine:/path"))
    elif "\0" in loc:
        out.append(_diag("location", "invalid_location", "a location holds no NUL character"))
    else:
        remote = remotefs.split(loc)
        if remote is not None:
            problem = _machine_problem(remote[0]) if MACHINES is not None else None
            if problem:
                out.append(_diag("location", "unknown_machine", problem, repair="add the machine in the Machines view"))
        elif not (loc.startswith("/") or loc == "~" or loc.startswith("~/")):
            out.append(_diag("location", "invalid_location", "a folder is an absolute path (/…, ~/…) or machine:/path"))
        elif not Path(loc).expanduser().is_dir():
            out.append(_diag("location", "missing_folder", f"{loc} is not a folder on this server (now)", "warning"))
    for key in ("include", "exclude"):
        v = body.get(key, [] if key == "exclude" else None)
        if not (isinstance(v, list) and all(isinstance(x, str) and x.strip() and "\0" not in x for x in v)):
            out.append(_diag(key, "invalid_globs", f"{key} lists glob patterns (*, ?, **)"))
    if isinstance(body.get("include"), list) and not body["include"]:
        out.append(_diag("include", "invalid_globs", "include at least one pattern (** is every file)"))
    if body.get("scope", "project") not in SCOPES:
        out.append(_diag("scope", "invalid_scope", "scope is project (every tool) or pinned (the tools that pin it)"))
    if body.get("description") is not None and not isinstance(body["description"], str):
        out.append(_diag("description", "invalid_description", "a description is text"))
    return out


def _machine_problem(machine: str) -> str | None:
    h = MACHINES.dev.host(machine)
    if h is None:
        return f"{machine} is not a machine of the Machines view"
    if getattr(h, "kind", None) == "bastion":
        return f"{machine} is a bastion: it is only passed through"
    return None


# ====================================================================== visibility
def _entry(row: Any) -> dict[str, Any]:
    return {"source": row["rev_id"], "name": row["name"], "number": row["number"], "body": json.loads(row["body"])}


def pinned(db, project: str, rev_ids: list[Any]) -> list[dict[str, Any]]:
    """The Source revisions of a project among `rev_ids` (in order)."""
    out = []
    for rid in rev_ids:
        row = db.execute("SELECT r.rev_id, r.number, r.body, d.name FROM revision r JOIN definition d USING(def_id) "
                         "WHERE r.rev_id=? AND d.project_id=? AND d.kind='source'", (rid, project)).fetchone() \
            if isinstance(rid, str) else None
        if row is not None:
            out.append(_entry(row))
    return out


def visible(db, project: str, pins: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The Sources a tool call sees: the latest revision of every project-scope Source of the project (not archived),
    and the pinned Source revisions it was given (a pinned revision wins over the latest of the same Source)."""
    out: dict[str, dict[str, Any]] = {}
    for row in db.execute("SELECT r.rev_id, r.number, r.body, d.name FROM revision r JOIN definition d USING(def_id) "
                          "WHERE d.project_id=? AND d.kind='source' AND d.archived=0 AND r.number=(SELECT max(number) "
                          "FROM revision WHERE def_id=d.def_id) ORDER BY d.name", (project,)):
        e = _entry(row)
        if e["body"].get("scope", "project") == "project":
            out[e["name"]] = e
    for e in pins or []:
        out[e["name"]] = e
    return [out[k] for k in sorted(out)]


def summary(e: dict[str, Any]) -> dict[str, Any]:
    b = e["body"]
    return {"name": e["name"], "revision": e["number"], "location": b.get("location"), "scope": b.get("scope", "project"),
            "description": b.get("description") or ""}


# ====================================================================== globs and paths
_GLOBS: dict[str, re.Pattern[str]] = {}


def glob_re(pattern: str) -> re.Pattern[str]:
    """A glob on a relative posix path: `**/` any folders (also none), `**` anything, `*` and `?` within a folder. A
    pattern ending in `/` matches everything below that folder."""
    if pattern not in _GLOBS:
        p = pattern.strip().lstrip("/")
        if p.endswith("/"):
            p += "**"
        out, i = "", 0
        while i < len(p):
            if p.startswith("**/", i):
                out, i = out + "(?:.*/)?", i + 3
            elif p.startswith("**", i):
                out, i = out + ".*", i + 2
            elif p[i] == "*":
                out, i = out + "[^/]*", i + 1
            elif p[i] == "?":
                out, i = out + "[^/]", i + 1
            else:
                out, i = out + re.escape(p[i]), i + 1
        _GLOBS[pattern] = re.compile(out + r"\Z", re.S)
    return _GLOBS[pattern]


def selected(body: dict[str, Any], rel: str) -> bool:
    inc = [x for x in body.get("include") or [] if isinstance(x, str)]
    exc = [x for x in body.get("exclude") or [] if isinstance(x, str)]
    return any(glob_re(g).match(rel) for g in inc) and not any(glob_re(g).match(rel) for g in exc)


def clean_rel(rel: str) -> str:
    """A safe relative path inside a folder ('' for the folder itself)."""
    if "\0" in rel or rel.startswith("/") or "\\" in rel:
        raise LookupError(f"{rel!r} is not a path inside a source")
    parts = [p for p in PurePosixPath(rel).parts if p not in ("", ".")]
    if ".." in parts:
        raise LookupError(f"{rel!r} leaves its source")
    return "/".join(parts)


def split_path(path: Any, sources: list[dict[str, Any]]) -> tuple[dict[str, Any], str]:
    """(the Source, the path inside it) of a tool path `<source name>/<path>`."""
    if not isinstance(path, str) or not path:
        raise LookupError("give a path: <source name>/<path in the source>")
    name, _, rel = path.partition("/")
    src = next((s for s in sources if s["name"] == name), None)
    if src is None:
        names = ", ".join(s["name"] for s in sources) or "none"
        raise LookupError(f"{name} is not a source this tool sees (sources: {names})")
    return src, clean_rel(rel)


# ====================================================================== folders
class Local:
    def __init__(self, location: str):
        self.root = Path(location).expanduser()

    def _real_root(self) -> Path:
        r = self.root.resolve()
        if not r.is_dir():
            raise LookupError(f"{self.root} is not a folder")
        return r

    def files(self) -> tuple[list[dict[str, Any]], bool]:
        root = self._real_root()
        out: list[dict[str, Any]] = []
        for d, dirs, names in os.walk(root, followlinks=False):
            dirs.sort()
            for n in sorted(names):
                p = Path(d) / n
                if p.is_symlink() or not p.is_file():
                    continue
                if len(out) >= MAX_SCAN:
                    return sorted(out, key=lambda r: r["rel"]), True
                st = p.stat()
                out.append({"rel": p.relative_to(root).as_posix(), "bytes": st.st_size, "modified": st.st_mtime})
        return sorted(out, key=lambda r: r["rel"]), False

    def _file(self, rel: str) -> Path:
        root = self._real_root()
        p = (root / rel).resolve()
        if p != root and root not in p.parents:
            raise LookupError(f"{rel} leaves its source")
        if not p.is_file():
            raise LookupError(f"{rel} is not a file")
        return p

    def read(self, rel: str, limit: int) -> tuple[bytes, float]:
        p = self._file(rel)
        st = p.stat()
        if st.st_size > limit:
            raise LookupError(f"{rel} is larger than {limit} bytes")
        return p.read_bytes(), st.st_mtime

    def grep(self, files: list[str], terms: list[str], limit: int) -> list[tuple[str, int, str]]:
        root, low, out = self._real_root(), [t.lower() for t in terms], []
        for rel in files:
            try:
                data = (root / rel).read_bytes()
            except OSError:
                continue
            if b"\0" in data:
                continue
            for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                if any(t in line.lower() for t in low):
                    out.append((rel, n, line))
                    if len(out) > limit:
                        return out
        return out


_ROOT = ('root=$1; case $root in "~") root=$HOME;; "~/"*) root="$HOME/${root#"~/"}";; esac; '
         'root=$(realpath -e -- "$root" 2>/dev/null) && [ -d "$root" ] || exit 3; ')


class Remote:
    def __init__(self, machine: str, location: str):
        self.machine, self.location = machine, location

    def run(self, script: str, *args: str, stdin: bytes | None = None) -> tuple[int, bytes]:
        from ..development.targets import TargetError, target_for

        if MACHINES is None:
            raise LookupError("machines are not reachable from this process (run it from the app)")
        problem = _machine_problem(self.machine)
        if problem:
            raise LookupError(problem)
        try:
            t = target_for(MACHINES.dev, self.machine)
        except TargetError as exc:
            raise LookupError(exc.message) from None
        argv, cwd, env = t.spawn_argv(["sh", "-c", _ROOT + script, "_", self.location, *args], None, None)
        try:
            p = subprocess.run(argv, cwd=cwd, env=env, input=stdin, capture_output=True, timeout=SSH_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise LookupError(f"{self.machine} did not answer in {SSH_TIMEOUT}s") from None
        except OSError as exc:
            raise LookupError(f"cannot reach {self.machine}: {exc}") from None
        if p.returncode == 255:
            raise LookupError(f"ssh to {self.machine} failed: {p.stderr.decode(errors='replace').strip()[-300:]}")
        if p.returncode == 3:
            raise LookupError(f"{remotefs.join(self.machine, self.location)} is not a folder")
        return p.returncode, p.stdout

    def files(self) -> tuple[list[dict[str, Any]], bool]:
        rc, out = self.run("cd \"$root\" && find . -type f -printf '%P\\t%s\\t%T@\\0' 2>/dev/null | head -z -n $2",
                           str(MAX_SCAN + 1))
        rows = []
        for rec in out.decode("utf-8", "replace").split("\0"):
            parts = rec.split("\t")
            if len(parts) == 3 and parts[0]:
                try:
                    rows.append({"rel": parts[0], "bytes": int(parts[1]), "modified": float(parts[2])})
                except ValueError:
                    continue
        rows.sort(key=lambda r: r["rel"])
        return rows[:MAX_SCAN], len(rows) > MAX_SCAN

    def read(self, rel: str, limit: int) -> tuple[bytes, float]:
        script = ('f=$(realpath -e -- "$root/$2" 2>/dev/null) || exit 4; case $f in "$root"/*) ;; *) exit 5;; esac; '
                  '[ -f "$f" ] || exit 4; s=$(wc -c < "$f" | tr -d " "); [ "$s" -le "$3" ] || exit 6; '
                  'stat -c %Y -- "$f"; base64 < "$f"')
        rc, out = self.run(script, rel, str(limit))
        if rc in (4, 5, 6):
            raise LookupError(f"{rel} " + {4: "is not a file", 5: "leaves its source",
                                           6: f"is larger than {limit} bytes"}[rc])
        if rc != 0:
            raise LookupError(f"cannot read {rel} on {self.machine}")
        head, _, body = out.partition(b"\n")
        return base64.b64decode(body), float(head.strip() or 0)

    def grep(self, files: list[str], terms: list[str], limit: int) -> list[tuple[str, int, str]]:
        if not files:
            return []
        script = 'cd "$root" && xargs -0 grep -nIiFHZ -e "$2" -- 2>/dev/null | head -n $3'
        rc, out = self.run(script, "\n".join(terms), str(limit + 1), stdin=b"\0".join(f.encode() for f in files))
        hits = []
        for line in out.decode("utf-8", "replace").splitlines():
            rel, _, rest = line.partition("\0")
            n, _, text = rest.partition(":")
            if rel and n.isdigit():
                hits.append((rel, int(n), text))
        return hits


def folder(body: dict[str, Any]) -> Local | Remote:
    loc = body.get("location") or ""
    remote = remotefs.split(loc)
    return Remote(*remote) if remote else Local(loc)


# ====================================================================== the tool operations
def _scope(sources: list[dict[str, Any]], prefix: Any) -> list[tuple[dict[str, Any], str]]:
    """(Source, path prefix inside it) of a list or search: every visible Source, or the one a prefix names."""
    if prefix in (None, ""):
        return [(s, "") for s in sources]
    src, rel = split_path(prefix, sources)
    return [(src, rel)]


def _under(rel: str, prefix: str) -> bool:
    return not prefix or rel == prefix or rel.startswith(prefix.rstrip("/") + "/")


def _limit(v: Any, default: int, top: int) -> int:
    return max(1, min(top, v)) if type(v) is int else default


def list_files(sources: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    limit = _limit(args.get("limit"), 200, MAX_LIST)
    out, truncated = [], False
    for src, prefix in _scope(sources, args.get("prefix")):
        rows, cut = folder(src["body"]).files()
        truncated |= cut
        for r in rows:
            if _under(r["rel"], prefix) and selected(src["body"], r["rel"]):
                if len(out) >= limit:
                    truncated = True
                    break
                out.append({"path": f"{src['name']}/{r['rel']}", "bytes": r["bytes"], "modified": r["modified"]})
    return {"sources": [summary(s) for s in sources], "files": out, "truncated": truncated}


def read_file(sources: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    src, rel = split_path(args.get("path"), sources)
    if not rel or not selected(src["body"], rel):
        raise LookupError(f"{args.get('path')} is not a file of the source {src['name']}")
    data, modified = folder(src["body"]).read(rel, MAX_READ)
    if b"\0" in data:
        raise LookupError(f"{args.get('path')} is not a text file")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise LookupError(f"{args.get('path')} is not UTF-8 text") from None
    return {"path": f"{src['name']}/{rel}", "source": src["name"], "revision": src["number"], "text": text,
            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "modified": modified}


def search_files(sources: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    raw = args.get("terms")
    terms = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    terms = [t.replace("\n", " ").strip() for t in terms if isinstance(t, str) and t.strip()]
    if not terms:
        raise LookupError("give the terms to search for")
    limit = _limit(args.get("limit"), 20, MAX_HITS)
    hits: list[dict[str, Any]] = []
    truncated = False
    for src, prefix in _scope(sources, args.get("prefix")):
        f = folder(src["body"])
        rows, cut = f.files()
        truncated |= cut
        names = [r["rel"] for r in rows if _under(r["rel"], prefix) and selected(src["body"], r["rel"])
                 and r["bytes"] <= MAX_SEARCH_FILE]
        for rel, n, text in f.grep(names, terms, limit - len(hits)):
            if len(hits) >= limit:
                truncated = True
                break
            hits.append({"path": f"{src['name']}/{rel}", "line": n, "text": text.strip()[:SNIPPET]})
        if len(hits) >= limit:
            break
    return {"query": terms, "prefix": args.get("prefix") or "", "hits": hits,
            "files": sorted({h["path"] for h in hits}), "truncated": truncated}
