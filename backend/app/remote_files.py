"""Files of an agent system's agents on other machines, named `<machine>:/path`: AGENTS.md files, skill folders and
SKILL.md files picked in the designer's browser on a machine.

The agent CLI of every agent runs on this server (an agent that works on a machine acts there over ssh), so it can
only read files here. The designer lists a machine's files over ssh (skills with their name and description, the
AGENTS.md files of a folder); a run copies the files its agents were given into its shared folder when it starts
(`<run folder>/.remote/<machine>/<path>`, each skill with its folder), so edits on the machine reach the next run.
A machine that cannot be reached, or a file that is gone, is noted in the run, which goes on without them.
"""

from __future__ import annotations

import asyncio
import io
import re
import shutil
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any

from .errors import ApiError, bad_request

REMOTE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,62}):(/.*)$")
END = "@@waw-end@@"
MAX_FILES_BYTES = 8 * 1024 * 1024  # the AGENTS.md and SKILL.md files of one machine, together
MAX_SKILL_BYTES = 16 * 1024 * 1024  # one skill's folder (else only its SKILL.md is copied)
TIMEOUT = 60

# (shared by the scripts below) prints one SKILL.md: its path, its first 4000 bytes, the end marker
_SHOW = f'show() {{ printf "@@skill %s\\n" "$1"; head -c 4000 "$1"; printf "\\n{END}\\n"; }}\n'

# the skills of folders, as reference_skills finds them here: SKILL.md files below the folder's skill folders (any
# depth), the folder's own SKILL.md and those of its sub-folders
_SKILLS = _SHOW + r'''for f do
  if [ ! -d "$f" ]; then printf '@@folder 0 %s\n' "$f"; continue; fi
  printf '@@folder 1 %s\n' "$f"
  { for d in .opencode/skills .opencode/skill .claude/skills .agents/skills .codex/skills; do
      [ -d "$f/$d" ] && find -L "$f/$d" \( -name node_modules -o -name .git -o -name __pycache__ -o -name .venv \) -prune \
        -o -name SKILL.md -type f -print 2>/dev/null | sort
    done
    [ -f "$f/SKILL.md" ] && printf '%s\n' "$f/SKILL.md"
    for c in "$f"/*/SKILL.md; do [ -f "$c" ] && printf '%s\n' "$c"; done
  } | head -n 400 | while IFS= read -r p; do show "$p"; done
done
'''

# single SKILL.md files
_SKILL_FILES = _SHOW + r'''for p do
  if [ -f "$p" ]; then show "$p"; else printf '@@missing %s\n' "$p"; fi
done
'''

# the instruction files of folders: each folder's own (AGENTS.md, else CLAUDE.md) and that of its project root (the
# nearest parent with .git, not above $HOME), as instructions.folder_files finds them here
_AGENTS_MD = r'''for f do
  [ -d "$f" ] || continue
  r=; p=$(cd "$f" 2>/dev/null && pwd -P) || continue
  while :; do
    if [ -e "$p/.git" ]; then r=$p; break; fi
    if [ "$p" = "$HOME" ] || [ "$p" = / ]; then break; fi
    p=$(dirname "$p")
  done
  for c in "$f" ${r:+"$r"}; do
    for n in AGENTS.md CLAUDE.md; do
      if [ -f "$c/$n" ]; then printf '%s\t%s\n' "$f" "$c/$n"; break; fi
    done
  done
done
'''

# a tar of the paths that exist (files or folders), at most $1 bytes (one more: too big)
_TAR = r'''max=$1; shift
for p do shift; [ -e "$p" ] && set -- "$@" "${p#/}"; done
[ $# -gt 0 ] || exit 0
cd / && tar -cf - --exclude=.git --exclude=node_modules --exclude=__pycache__ --exclude=.venv -- "$@" 2>/dev/null | head -c $((max + 1))
'''


def split(p: str) -> tuple[str | None, str]:
    """(the machine, the path there) of `<machine>:/path`; (None, p) for a path on this server."""
    m = REMOTE.match(p or "")
    if m is None:
        return None, p
    return (None if m.group(1) == "local" else m.group(1)), m.group(2)


def join(machine: str | None, path: str) -> str:
    return path if not machine or machine == "local" else f"{machine}:{path}"


def is_remote(p: str) -> bool:
    return split(p)[0] is not None


def check(p: str, what: str, code: str) -> str:
    """A path on this server or on a machine, checked for its form only (a machine's files are checked when used)."""
    p = (p or "").strip()
    if len(p) > 4096 or "\0" in p or "\n" in p:
        raise bad_request(f"{what}: the path is not valid", code)
    m, path = split(p)
    if not path.startswith("/"):
        raise bad_request(f"{what}: {p[:200]!r} is not an absolute path (/… on this server, <machine>:/… on a machine)", code)
    return join(m, path.rstrip("/") or "/")


def _target(ctx: Any, machine: str):
    from .development.targets import target_for

    reg = ctx.extra["machines"]
    h = reg.host(machine)
    if h.kind == "bastion":
        raise bad_request(f"{machine} is a bastion: it only leads to other machines", "MACHINE_IS_BASTION")
    return target_for(reg.dev, machine)


async def _sh(ctx: Any, machine: str, script: str, args: list[str]) -> str:
    from .development.targets import TargetError

    try:
        rc, out, err = await _target(ctx, machine).run(["sh", "-c", script, "_", *args], timeout=TIMEOUT)
    except TargetError as exc:
        raise ApiError(502, exc.code, exc.message)
    if rc != 0:
        raise ApiError(502, "DEV_HOST_FAILED", f"cannot read files on {machine}: {err.strip()[:300] or f'exit {rc}'}")
    return out


def _blocks(out: str) -> list[tuple[str, str, str]]:
    """The lines of a script's output: ("folder", "0"/"1", path), ("skill", path, its text), ("missing", path, "")."""
    res: list[tuple[str, str, str]] = []
    lines = out.split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        i += 1
        if ln.startswith("@@folder "):
            res.append(("folder", ln[9:10], ln[11:]))
        elif ln.startswith("@@missing "):
            res.append(("missing", ln[10:], ""))
        elif ln.startswith("@@skill "):
            body: list[str] = []
            while i < len(lines) and lines[i] != END:
                body.append(lines[i])
                i += 1
            i += 1
            res.append(("skill", ln[8:], "\n".join(body)))
    return res


def _meta(machine: str, path: str, text: str) -> dict[str, Any]:
    from .skills import _frontmatter

    meta = _frontmatter(text)
    f = PurePosixPath(path)
    return {"name": meta.get("name") or f.parent.name, "description": meta.get("description", "")[:400], "path": join(machine, path)}


async def skills_of(ctx: Any, machine: str, folders: list[str]) -> list[dict[str, Any]]:
    """The skills of folders of `machine` (paths there), as /agent-systems-reference-skills answers for this server's."""
    from .skills import MAX_SKILLS

    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    names: set[str] = set()
    for kind, a, b in _blocks(await _sh(ctx, machine, _SKILLS, folders)):
        if kind == "folder":
            cur = {"folder": join(machine, b), "exists": a == "1", "skills": []}
            names = set()
            out.append(cur)
        elif kind == "skill" and cur is not None and len(cur["skills"]) < MAX_SKILLS:
            s = _meta(machine, a, b)
            if s["name"] in names or any(x["path"] == s["path"] for x in cur["skills"]):
                continue
            names.add(s["name"])
            cur["skills"].append({**s, "folder": cur["folder"], "own": False, "reference": cur["folder"]})
    return out


async def skill_files(ctx: Any, machine: str, paths: list[str]) -> list[dict[str, Any]]:
    """Single SKILL.md files of `machine`: their name and description (`exists` False: not there)."""
    out = []
    for kind, a, b in _blocks(await _sh(ctx, machine, _SKILL_FILES, paths)):
        if kind == "skill":
            out.append({**_meta(machine, a, b), "folder": join(machine, str(PurePosixPath(a).parent)), "exists": True})
        elif kind == "missing":
            out.append({"path": join(machine, a), "exists": False})
    return out


async def agents_md_of(ctx: Any, machine: str, folders: list[str]) -> list[dict[str, Any]]:
    """The instruction files of folders of `machine`: [{path, source}] (source: the folder, `<machine>:/…`)."""
    out: list[dict[str, Any]] = []
    for ln in (await _sh(ctx, machine, _AGENTS_MD, folders)).splitlines():
        f, sep, p = ln.partition("\t")
        if sep and p.startswith("/") and not any(x["path"] == join(machine, p) for x in out):
            out.append({"path": join(machine, p), "source": join(machine, f)})
    return out


async def _tar(ctx: Any, machine: str, paths: list[str], limit: int) -> bytes:
    """A tar of the `paths` of `machine` that exist (b"" when none does); ApiError when it cannot be read."""
    from .development.targets import TargetError

    try:
        argv, cwd, env = _target(ctx, machine).spawn_argv(["sh", "-c", _TAR, "_", str(limit), *paths], None, None)
    except TargetError as exc:
        raise ApiError(502, exc.code, exc.message)
    proc = await asyncio.create_subprocess_exec(*argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise ApiError(504, "DEV_HOST_FAILED", f"copying from {machine} took more than {TIMEOUT} s")
    if proc.returncode == 255:
        raise ApiError(502, "DEV_HOST_UNREACHABLE", f"ssh to {machine} failed: {err.decode('utf-8', 'replace').strip()[-300:] or 'exit 255'}")
    return out


def _extract(data: bytes, dest: Path) -> None:
    if not data:
        return
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        for m in tf.getmembers():
            try:
                tf.extract(m, dest, filter="data")  # (no absolute paths, no links out of dest, no devices)
            except (tarfile.TarError, OSError):
                continue


async def copy(ctx: Any, machine: str, files: list[str], skills: list[str], dest: Path) -> list[str]:
    """Copies `files` (AGENTS.md files) and `skills` (SKILL.md files, each with its folder) of `machine` under
    `dest/<path>` (emptied first); the notes about what could not be copied."""
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    notes: list[str] = []
    failed = None
    try:
        data = await _tar(ctx, machine, sorted({*files, *skills}), MAX_FILES_BYTES)
        if len(data) > MAX_FILES_BYTES:
            raise ApiError(413, "TOO_BIG", f"the files together are over {MAX_FILES_BYTES >> 20} MB")
        _extract(data, dest)
        for s in sorted(set(skills)):
            if not (dest / s.lstrip("/")).is_file():
                continue
            data = await _tar(ctx, machine, [str(PurePosixPath(s).parent)], MAX_SKILL_BYTES)
            if len(data) > MAX_SKILL_BYTES:
                notes.append(f"the folder of the skill {join(machine, s)} is over {MAX_SKILL_BYTES >> 20} MB: only its SKILL.md was copied")
                continue
            _extract(data, dest)
    except ApiError as exc:
        failed = exc.message
    gone = [join(machine, p) for p in sorted({*files, *skills}) if not (dest / p.lstrip("/")).is_file()]
    if failed:
        notes.append(f"copying the files on {machine} failed ({failed})" + (f": the agents go on without {', '.join(gone)}" if gone else ""))
    elif gone:
        notes.append(f"not found on {machine}, the agents go on without them: " + ", ".join(gone))
    return notes
