"""Git blame of one line of a file, for the editors of Local files (localfs) and of PR Development (development.routes).

Runs where the file is (development.targets: this server or a machine over ssh) as one `sh -c <script> _ <args…>`
(arguments never pasted into the script). Read-only: `git rev-parse`, `git blame --porcelain -L n,n` and `git show -s`.
The editor sends its text when it has unsaved changes (`--contents -` on stdin), so the line numbers are the ones the
user sees; lines changed there are "not committed yet".
"""

from __future__ import annotations

from typing import Any

from .development.targets import Target, TargetError
from .errors import ApiError, bad_request

ENV = {"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
MESSAGE_MARK = "@@waw-message"

_REPO = r'''command -v git >/dev/null 2>&1 || exit 6
if [ -d "$1" ]; then d=$1; else d=$(dirname -- "$1"); fi
cd -- "$d" 2>/dev/null || exit 3
git rev-parse --show-toplevel 2>/dev/null || exit 4'''

_BLAME = r'''f=$1; n=$2; d=$(dirname -- "$f"); b=$(basename -- "$f")
command -v git >/dev/null 2>&1 || exit 6
cd -- "$d" 2>/dev/null || exit 3
top=$(git rev-parse --show-toplevel 2>/dev/null) || exit 4
printf '%s\n' "$top"
if [ "$3" = 1 ]; then o=$(git blame --porcelain -L "$n,$n" --contents - -- "$b") || exit 5
else o=$(git blame --porcelain -L "$n,$n" -- "$b" </dev/null) || exit 5; fi
printf '%s\n' "$o"
s=$(printf '%s\n' "$o" | head -n 1 | cut -d" " -f1)
case $s in *[!0]*) printf '%s\n' "''' + MESSAGE_MARK + r'''"; git show -s --format=%B "$s" -- 2>/dev/null;; esac'''


async def _run(t: Target, script: str, *args: str, stdin: bytes | None = None) -> tuple[int, str, str]:
    try:
        return await t.run(["sh", "-c", script, "_", *args], timeout=60, stdin=stdin, env=ENV)
    except TargetError as exc:
        raise ApiError(502, "MACHINE_UNREACHABLE", f"{t.name}: {exc.message}") from exc


async def repo_of(t: Target, path: str) -> dict[str, Any]:
    """Whether a file (or folder) is inside a Git working tree: {repo, toplevel}."""
    rc, out, _ = await _run(t, _REPO, path)
    if rc == 6:
        return {"repo": False, "toplevel": None, "error": "git is not installed there"}
    return {"repo": rc == 0 and bool(out.strip()), "toplevel": out.strip() if rc == 0 else None}


def parse_porcelain(text: str) -> dict[str, Any]:
    """One entry of `git blame --porcelain` (header line, key/value lines, then the line itself after a tab)."""
    lines = text.split("\n")
    head = lines[0].split()
    if len(head) < 3:
        raise ValueError("not a blame entry")
    info: dict[str, str] = {}
    for ln in lines[1:]:
        if ln.startswith("\t"):
            break
        k, _, v = ln.partition(" ")
        info[k] = v
    sha = head[0]
    uncommitted = set(sha) == {"0"}

    def num(k: str) -> int | None:
        try:
            return int(info[k])
        except (KeyError, ValueError):
            return None

    return {
        "commit": None if uncommitted else sha,
        "uncommitted": uncommitted,
        "line": int(head[2]),
        "orig_line": int(head[1]),
        "path": info.get("filename"),
        "author": info.get("author"),
        "author_email": info.get("author-mail", "").strip("<>") or None,
        "author_time": num("author-time"),
        "author_tz": info.get("author-tz"),
        "committer": info.get("committer"),
        "committer_time": num("committer-time"),
        "summary": info.get("summary"),
        "previous": info["previous"].split(" ", 1)[0] if info.get("previous") else None,
        "boundary": "boundary" in info,
    }


async def blame_line(t: Target, path: str, line: int, text: str | None = None) -> dict[str, Any]:
    """Who last changed line `line` (1-based) of the file at `path` on `t`, and in which commit.

    {repo: false} outside a Git working tree; {repo: true, tracked: false} for a file Git does not track (or a
    repository without commits); else the commit (None when the line is not committed yet), author, times, summary
    and the commit's whole message."""
    if line < 1:
        raise bad_request("line numbers start at 1", "INVALID_LINE")
    stdin = text.encode("utf-8") if text is not None else None
    rc, out, err = await _run(t, _BLAME, path, str(line), "1" if text is not None else "0", stdin=stdin)
    if rc == 6:
        raise ApiError(400, "GIT_NOT_FOUND", f"git is not installed on {t.label()}")
    if rc == 3:
        raise ApiError(404, "FILE_NOT_FOUND", f"{path}: its folder is not there")
    if rc == 4:
        return {"repo": False}
    top, _, rest = out.partition("\n")
    if rc == 5:
        e = err.strip()
        if "no such path" in e or "no such ref" in e or "bad revision 'HEAD'" in e:
            return {"repo": True, "toplevel": top or None, "tracked": False}
        if "has only" in e and "line" in e:
            raise bad_request(f"line {line} is past the end of the file", "LINE_OUT_OF_RANGE")
        raise ApiError(400, "BLAME_FAILED", f"git blame failed: {e[-300:] or 'exit 5'}")
    if rc != 0:
        raise ApiError(400, "BLAME_FAILED", f"git blame failed: {err.strip()[-300:] or f'exit {rc}'}")
    entry, _, message = rest.partition("\n" + MESSAGE_MARK + "\n")
    try:
        b = parse_porcelain(entry)
    except ValueError as exc:
        raise ApiError(400, "BLAME_FAILED", "git blame gave an unexpected answer") from exc
    msg = message.strip()
    if b["uncommitted"]:  # git names the working copy "Not Committed Yet" / "External file (--contents)"
        b.update(author=None, author_email=None, author_time=None, author_tz=None, committer=None, committer_time=None,
                 summary=None, boundary=False)
    return {"repo": True, "toplevel": top, "tracked": True, **b, "message": msg or b["summary"]}
