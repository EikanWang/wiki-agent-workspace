"""Engineering issues through Studio Task Forces: one issue, an independent engineer, then an independent QA.

The integration drives a project Task Force of a Studio store: the repository's `studio_store` workspace, by default
the configured `[studio] store` (requirements: docs/ENGINEERING_TEAMS.md, `problems`). One issue attempt is one
mission of a `hybrid` team with two stages:

- `implement`: an engineer works in a Git worktree of the repository on `waw-force/<mission>/implement`, started
  from the frozen tip of `repo.base` (or the previous attempt's commit when it contains that tip) after the owner's
  `repo.setup` command ran in it. The engineer commits; the stage requires approval, which this module gives only
  when the worktree is clean (no tracked change, no untracked file beyond what setup left) and its HEAD is a new
  commit on top of the base. Otherwise the attempt is sent back with the reason (`revise`).
- `verify`: QA works in its own worktree on `waw-force/<mission>/verify`, which this module points at the engineer's
  exact commit and prepares (reset, clean, setup) before it approves `implement`; QA cannot start earlier. QA
  answers `Verdict: PASS` with an `Evidence:` line, or `REWORK: <reason>`, which returns the work to the engineer
  (Studio's stage rework) and invalidates the handoff. A QA result counts only when the QA checkout still is that
  commit, clean, and the engineer branch has not moved. Preserve changed checkouts for diagnosis.

Everything is durable in the store: the mission is created paused under a deterministic request id of (repo id,
item id, attempt) together with its `engineering` state, so a replay, a second caller or a restart finds the same
mission and a replay that does not match it is refused. Slow preparation (worktree and setup) runs in background
tasks; `inspect_mission` reconciles the mission on every call, restarts preparation lost to a restart, and applies
the gate decisions with deterministic request ids and the reviewed attempt id (`expectedAttempt`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import selectors
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .errors import ApiError
from .studio import force_catalog, force_insights, force_runner, force_runtime as runtime, force_schedule
from .studio import force_stage, release, service

log = logging.getLogger(__name__)

IMPLEMENT, VERIFY, TARGET = "implement", "verify", "repo"
SCOPE = "engineering-mission"
PROVISION_SCOPE = "engineering-provision"
OWNER = service.OWNER
GIT_TIMEOUT = 120
LOOKUP_TIMEOUT = 3.0
SETUP_TIMEOUT = 1800
MAX_UNTRACKED = 500
STATUS_LIMIT = 256 * 1024
LOG_TAIL = 4000
PREP_ATTEMPT = {"id": "prep", "template": ""}  # a targeted task's worktree does not depend on its attempt
BODY_LIMIT = 12000
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
COMMIT_LINE = re.compile(r"[-*+]?\s*\**commit\**\s*:\s*`?([0-9a-fA-F]{7,64})`?\.?", re.I)


# ====================================================================== store access
def _ctx(app: Any) -> Any:
    return app.state.ctx


def _host(ctx: Any, store: str | None = None):
    """The Studio store `store` (none or empty: the configured one)."""
    from .studio.routes import _host as host_of
    return host_of(ctx, store or ctx.settings.studio_store)


def _clip(text: Any, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _tail(text: Any, limit: int = LOG_TAIL) -> str:
    text = str(text or "")
    return text if len(text) <= limit else "..." + text[-(limit - 3):]


# ====================================================================== team requirements
def problems(force: dict[str, Any]) -> list[str]:
    """Why a saved force cannot run engineering issues ([] when it can); see docs/ENGINEERING_TEAMS.md."""
    out: list[str] = []
    if force.get("orchestration") != "hybrid":
        out.append("orchestration is hybrid")
    stages = {s.get("id"): s for s in force.get("stages") or []}
    if set(stages) != {IMPLEMENT, VERIFY}:
        return out + [f"the stages are exactly `{IMPLEMENT}` and `{VERIFY}`"]
    imp, ver = stages[IMPLEMENT], stages[VERIFY]
    pools = {p["id"]: p for p in force.get("pools") or []}
    if imp.get("dependsOn"):
        out.append(f"`{IMPLEMENT}` has no prerequisite")
    if list(ver.get("dependsOn") or []) != [IMPLEMENT]:
        out.append(f"`{VERIFY}` depends on `{IMPLEMENT}` only")
    if ver.get("rework") != IMPLEMENT:
        out.append(f"`{VERIFY}` returns rework to `{IMPLEMENT}`")
    if not (imp.get("approval") and ver.get("approval")):
        out.append("both stages require approval (the integration approves each handoff)")
    if imp.get("retries") or ver.get("retries"):
        out.append("both stages have 0 automatic retries (the integration retries on a prepared checkout)")
    if not ver.get("evidence"):
        out.append(f"`{VERIFY}` requires evidence")
    if imp.get("pool") == ver.get("pool"):
        out.append("engineers and QA are different pools")
    for s in (imp, ver):
        p = pools.get(s.get("pool"))
        if p is None:
            out.append(f"stage `{s.get('id')}` names a pool of the force")
        elif p.get("targets") or s.get("target"):
            out.append(f"pool `{p['id']}` and its stage name no repository target (each issue sets its own)")
    if int(force.get("maxAttempts") or 0) < 2:
        out.append("maxAttempts is at least 2, so rework and retries can run")
    return out


def _describe(force: dict[str, Any]) -> str:
    stages = {s["id"]: s for s in force["stages"]}
    pools = {p["id"]: p for p in force["pools"]}
    eng, qa = pools[stages[IMPLEMENT]["pool"]], pools[stages[VERIFY]["pool"]]
    return (f"{eng['name']} ({eng['max']} slot(s)) implement and commit each issue in an isolated worktree; "
            f"{qa['name']} ({qa['max']} slot(s)) verify the exact commit independently; up to "
            f"{force['maxAttempts']} attempts per stage.")


def _provider(db, lib, force) -> str:
    """Follow the saved workers' immutable pins, excluding the canned coordinator."""
    templates = {force_schedule.slot_template(p, n) for p in force['pools']
                 for n in range(1, int(p['max']) + 1)}
    todo = [t['workflow'] for t in lib['templates'] if t['id'] in templates]
    seen, providers = set(), set()
    while todo:
        rid = todo.pop()
        if rid in seen:
            continue
        seen.add(rid)
        row = release._rev(db, rid)
        if row and row['kind'] == 'model':
            body = json.loads(row['body'])
            if body.get('provider') == 'provider.host-cli@1':
                providers.add(body['settings']['provider'])
        else:
            todo.extend(pin for _, pin in release._pins(db, rid))
    return ', '.join(sorted(providers))


def _teams(db, store: str) -> list[dict[str, Any]]:
    out = []
    for p in service.list_projects(db, OWNER):
        if not {"read", "run", "approve"} <= set(p["capabilities"]):
            continue
        _, lib = force_catalog._stored(db, p["project"])
        for f in lib["forces"]:
            if not problems(f):
                provider = _provider(db, lib, f)
                out.append({"store": store, "project_id": p["project"], "team_id": f["id"], "name": f["name"],
                            "project_name": p['name'], "provider": provider, "rehearsal": not provider,
                            "description": _describe(f) if provider else
                            'Simulated rehearsal: workers give scripted replies and make no code changes.'})
    return out


async def projects(app: Any, store: str | None = None) -> dict[str, Any]:
    """The projects of the Studio store `store` (none: the configured one) the owner may add a team to."""
    from .studio.impls import hostcli

    ctx = _ctx(app)
    h = await asyncio.to_thread(_host, ctx, store)
    rows = await asyncio.to_thread(h.session.read, service.list_projects, OWNER)
    live = hostcli.live_on(ctx)
    return {"projects": [{"project_id": p["project"], "name": p["name"]} for p in rows if "edit" in p["capabilities"]],
            "live_enabled": live, "providers": hostcli.enabled(ctx) if live else []}


def _all_teams(ctx: Any) -> list[dict[str, Any]]:
    from .studio import store as studio_store
    from .studio.routes import list_stores

    out = []
    for st in list_stores(ctx)["stores"]:
        if not st.get("ready"):
            continue
        try:
            out += _host(ctx, st["name"]).session.read(_teams, st["name"])
        except (ApiError, studio_store.Invalid):
            continue  # removed or no longer usable meanwhile: its teams are not available
    return out


async def teams(app: Any) -> list[dict[str, Any]]:
    """The Task Forces of every ready Studio store (workspace) that can run engineering issues, with their store
    and project."""
    return await asyncio.to_thread(_all_teams, _ctx(app))


# ====================================================================== git
def _git(cwd: Path | str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        p = force_runner.run_git(args, cwd, GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ApiError(409, "engineering_git", f"git {args[0]} failed in {cwd}: {exc}") from None
    if check and p.returncode != 0:
        raise ApiError(409, "engineering_git",
                       f"git {args[0]} failed in {cwd}: {(p.stderr or p.stdout).strip()[-400:]}")
    return p


def _rev(cwd: Path | str, ref: str) -> str | None:
    p = _git(cwd, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}", check=False)
    sha = p.stdout.strip()
    return sha if p.returncode == 0 and SHA.fullmatch(sha) else None


def _ancestor(cwd: Path | str, older: str, newer: str) -> bool:
    return _git(cwd, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


# Linux: only the private supervisor adopts setup's orphaned grandchildren. Setting PR_SET_CHILD_SUBREAPER
# on the server itself would interfere with unrelated CLI processes. The supervisor is outside the shell group.
_SUPERVISE = '''
import ctypes, os, signal, subprocess, sys, time
if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) != 0:
    sys.exit('Could not supervise repository setup')
stopping = False
def stop(*args):
    global stopping
    stopping = True
signal.signal(signal.SIGTERM, stop)
shell = subprocess.Popen(sys.argv[1:], process_group=0)
while not stopping:
    try:
        shell.wait(timeout=.1)
        break
    except subprocess.TimeoutExpired:
        pass
# Kill direct children, then their children as the kernel reparents them here, even after setsid().
# No PID can be reused between listing and signalling: this single thread is their only reaper.
deadline = time.monotonic() + 3
rc = shell.returncode
while True:
    try:
        pid, status = os.waitpid(-1, os.WNOHANG)
    except ChildProcessError:
        break
    if time.monotonic() >= deadline:
        sys.exit('Repository setup descendants could not be reaped within 3 seconds.')
    if pid == shell.pid:
        rc = os.waitstatus_to_exitcode(status)
    if not pid:
        with open('/proc/thread-self/children') as children:
            for child in children.read().split():
                try:
                    os.kill(int(child), signal.SIGKILL)
                except ProcessLookupError:
                    pass
sys.exit(rc)
'''


def _stream(ws, args, timeout, *, role=None, cancelled=None, index_flags=False):
    """Bound memory while draining the pipe. Keep status whole or refuse it; keep only setup's tail."""
    env = force_runner.git_env(setup=bool(role))
    if role:
        env['WAW_ENGINEERING_ROLE'] = role
        args = [sys.executable, '-I', '-S', '-c', _SUPERVISE, *args]
    buf, err = bytearray(), bytearray()
    deadline = time.monotonic() + timeout
    drain_deadline = None
    with subprocess.Popen(args, cwd=ws, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT if role else subprocess.PIPE) as p, \
            selectors.DefaultSelector() as sel:
        sel.register(p.stdout, selectors.EVENT_READ)
        if p.stderr:
            sel.register(p.stderr, selectors.EVENT_READ)
        try:
            while sel.get_map() or p.poll() is None:
                if cancelled and cancelled():
                    raise ApiError(409, 'engineering_setup', 'Repository setup cancelled.')
                if role and p.poll() is not None:
                    drain_deadline = drain_deadline or time.monotonic() + 2
                    if time.monotonic() >= drain_deadline:
                        raise ApiError(409, 'engineering_setup', 'Repository setup left its output pipe open.')
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(args, timeout, bytes(buf))
                for key, _ in sel.select(.1):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        sel.unregister(key.fd)
                    if key.fileobj is p.stderr:
                        err.extend(chunk)
                        del err[:-LOG_TAIL]
                        continue
                    buf.extend(chunk)
                    if index_flags:
                        # git ls-files -v -z: lowercase means assume-unchanged; S means skip-worktree.
                        entries = buf.split(b'\0')
                        buf = entries.pop()
                        if any(entry[:1].islower() or entry.startswith(b'S ') for entry in entries):
                            raise ApiError(409, 'engineering_workspace',
                                           f'QA checkout kept for inspection at {ws}: index hides tracked files '
                                           '(assume-unchanged or skip-worktree).')
                    if role:
                        del buf[:-LOG_TAIL]
                    elif len(buf) > STATUS_LIMIT:
                        raise ApiError(409, 'engineering_git', 'Git status too large; inspect the checkout and ignore generated files.')
        finally:
            try:
                if role:
                    p.terminate()
                elif p.returncode is None:
                    os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
    return p.returncode, bytes(err if p.returncode and err else buf)


def _status(ws: Path, *, ignored=False) -> tuple[list[str], list[str]]:
    """Tracked changes and untracked paths, optionally including ignored files."""
    try:
        args = ['git', '-c', 'core.fileMode=true', 'status', '--porcelain=v1', '-z', '--untracked-files=all',
                '--ignore-submodules=none']
        if ignored:
            args.append('--ignored')
        rc, raw = _stream(ws, args, GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ApiError(409, 'engineering_git', f'Git status failed: {exc}') from None
    if rc or (raw and not raw.endswith(b'\0')):
        raise ApiError(409, 'engineering_git', 'Cannot read Git status: ' + raw[-400:].decode(errors='replace'))
    tracked, untracked = [], []
    parts = raw.split(b"\0")
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:].replace(b'\\', b'\\\\').decode(errors='backslashreplace')
        if code in (b'??', b'!!'):
            untracked.append(path)
        else:
            tracked.append(path)
            if code[0] in b"RC":
                i += 1  # the rename's source path
    return tracked, sorted(untracked)


def _on_branch(ws: Path, branch: str) -> bool:
    p = _git(ws, "symbolic-ref", "-q", "HEAD", check=False)
    return p.stdout.strip() == f"refs/heads/{branch}"


def _dirt(ws: Path, baseline: list[str]) -> list[str]:
    tracked, untracked = _status(ws)
    allowed = set(baseline)
    extra = [f for f in untracked if f not in allowed]
    out = []
    if tracked:
        out.append("uncommitted changes to tracked files: " + ", ".join(tracked[:10])
                   + (" ..." if len(tracked) > 10 else ""))
    if extra:
        out.append("untracked files that are not committed: " + ", ".join(extra[:10])
                   + (" ..." if len(extra) > 10 else ""))
    return out


def _setup(ws: Path, command: str | None, role: str, cancelled=None) -> tuple[list[str], str]:
    """Run the owner's setup command in `ws`; (untracked files it leaves, its log). Raises ApiError on failure."""
    text = ""
    if command and command.strip():
        try:
            rc, output = _stream(ws, ['/bin/sh', '-c', command], SETUP_TIMEOUT, role=role, cancelled=cancelled)
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            raise ApiError(409, "engineering_setup", f"The repository setup timed out after {SETUP_TIMEOUT} s in "
                           f"the {role} worktree.\n{_tail(out)}") from None
        except OSError as exc:
            raise ApiError(409, "engineering_setup", f"The repository setup could not start: {exc}") from None
        text = output.decode(errors='replace')
        if rc != 0:
            raise ApiError(409, "engineering_setup",
                           f"The repository setup failed with exit code {rc} in the {role} worktree.\n{text}")
    tracked, untracked = _status(ws)
    if tracked:
        raise ApiError(409, "engineering_setup", "The repository setup changed tracked files ("
                       + ", ".join(tracked[:10]) + "); setup must leave the checkout clean.")
    if len(untracked) > MAX_UNTRACKED:
        raise ApiError(409, "engineering_setup", f"The repository setup left {len(untracked)} untracked files; "
                       "list its outputs in .gitignore.")
    return untracked, text


# ====================================================================== mission state
def _key(repo: dict[str, Any], item: dict[str, Any]) -> str:
    raw = "\0".join([str(repo.get("id")), str(item.get("id")), str(_attempt(item))])
    return "eng-" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def _attempt(item: dict[str, Any]) -> int:
    n = item.get("attempt", 1)
    return n if type(n) is int and n >= 1 else 1


def _identity(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    return {"project": repo.get("project_id"), "team": repo.get("team_id"), "repo": str(repo.get("id")),
            "item": str(item.get("id")), "attempt": _attempt(item)}


def _check_input(repo: Any, item: Any) -> None:
    if not isinstance(repo, dict) or not isinstance(item, dict):
        raise service.bad("repo and item are objects")
    for k in ("id", "path", "base", "project_id", "team_id"):
        if not isinstance(repo.get(k), (str, int)) or not str(repo.get(k)).strip():
            raise service.bad(f"repo.{k} is required", location=f"repo.{k}")
    force_catalog._repo_path(repo["path"], "repo.path")
    if repo.get("setup") is not None and not isinstance(repo["setup"], str):
        raise service.bad("repo.setup is a command", location="repo.setup")
    if not isinstance(item.get("id"), (str, int)) or not isinstance(item.get("title"), str) or not item["title"].strip():
        raise service.bad("item.id and item.title are required", location="item")


def _lookup(db, key: str) -> str | None:
    row = db.execute("SELECT response FROM request_receipt WHERE actor=? AND scope=? AND request_key=?",
                     (OWNER, SCOPE, key)).fetchone()
    return json.loads(row[0]).get("id") if row else None


async def lookup_attempt(app: Any, repo_id: str, item_id: str, attempt: int, *, store: str | None = None) -> dict:
    """Read the receipt and mission together, even when launch input is lost or no longer valid. `store` is the
    Studio store the attempt was launched in (none: the configured one)."""
    key = _key({'id': repo_id}, {'id': item_id, 'attempt': attempt})

    def read(db):
        mid = _lookup(db, key)
        row = db.execute('SELECT body FROM force_mission WHERE mission_id=?', (mid,)).fetchone() if mid else None
        if not row:
            return {'receipt': bool(mid), 'mission_id': ''}
        eng = json.loads(row[0])['engineering']
        if eng['key'] != key:
            raise ApiError(409, 'engineering_replay', 'The recorded launch of this issue attempt does not match it.')
        return {'receipt': True, 'mission_id': mid, 'project_id': eng['project']}

    def locked():
        session = _host(_ctx(app), store).session
        if not session.lock.acquire(timeout=LOOKUP_TIMEOUT):
            raise TimeoutError
        try:
            return session.read(read)
        finally:
            session.lock.release()

    try:
        async with asyncio.timeout(LOOKUP_TIMEOUT):
            return await asyncio.to_thread(locked)
    except TimeoutError:
        raise ApiError(503, 'engineering_launch_busy', 'Cannot confirm the launch while the Studio store is busy.') from None


def _task(m: dict[str, Any], tid: str) -> dict[str, Any]:
    t = next((t for t in m["tasks"] if t["id"] == tid), None)
    if t is None:
        raise ApiError(409, "engineering_mission", f"The mission has no {tid} task.")
    return t


def _latest(t: dict[str, Any]) -> dict[str, Any] | None:
    return t["attempts"][-1] if t.get("attempts") else None


def _left(m: dict[str, Any], t: dict[str, Any]) -> bool:
    return len(t["attempts"]) < int(m["snapshot"]["force"]["maxAttempts"])


def _branch(m: dict[str, Any], tid: str) -> str:
    return force_runner._branch(m, {"id": tid})


def _worktree(ctx: Any, h: Any, m: dict[str, Any], tid: str) -> Path:
    repo = Path(m["engineering"]["path"])
    return force_runner._root(ctx, h, m["id"]) / "worktrees" / force_runner._wt_name({"id": tid}, repo)


def _objective(repo: dict[str, Any], item: dict[str, Any], prev: dict[str, Any]) -> str:
    head = f"Resolve issue #{item['number']}" if type(item.get("number")) is int else "Resolve the issue"
    parts = [f"{head} of {repo.get('slug') or repo['id']}: {item['title'].strip()}"]
    if item.get("url"):
        parts.append(f"Issue: {item['url']}")
    parts.append(f"Base branch: {repo['base']} {repo.get('base_sha', '')}".rstrip())
    if (item.get("body") or "").strip():
        parts.append("Issue description:\n" + _clip(item["body"].strip(), BODY_LIMIT))
    if (item.get("feedback") or "").strip():
        parts.append(f"Feedback on the previous attempt (attempt {_attempt(item) - 1}), address it first:\n"
                     + _clip(item["feedback"].strip(), 3000))
    if prev.get("commit") or prev.get("branch"):
        parts.append("The previous attempt's work: "
                     + (f"commit {prev['commit']}" if prev.get("commit") else "")
                     + (f" on branch {prev['branch']}" if prev.get("branch") else "")
                     + ". When your branch does not already contain it, review it (git show) and reuse what is right.")
    return _clip("\n\n".join(parts), 16000)


IMPLEMENT_CRITERIA = (
    "Make the change the issue asks for in your worktree, with tests where the repository has them, and run the "
    "relevant checks. Commit all of your work on the current branch (git add, git commit) and leave the worktree "
    "clean: uncommitted or untracked files are refused. Do not switch branches, rebase onto other branches or push. "
    "End your reply with a line `Commit: <full SHA of HEAD>` and an `Evidence:` line saying which checks you ran "
    "and their results.")
QA_FORMAT = (
    'Give exactly one `Verdict: PASS` and 1–10 `Evidence: <full HEAD SHA> <command>: <result>` lines '
    '(repeat HEAD; evidence values plus joining newlines ≤1000 characters). Use separate lines outside quotes '
    'and code fences; headings, emphasis, bullets and numbered lists are OK. Prose is ignored. Use one real '
    'shell command with balanced quoting per line (quote paths with spaces; no unquoted ; & |, SHA as executable '
    'or placeholders such as none, no checks, skipped, not run or tests not run). After the last colon write '
    'only `passed` or a positive integer without leading zeros then ` passed`. Avoid truncated replies. Example:\n'
    '> Verdict: PASS\n> Evidence: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa pytest: 3 passed\n'
    'For incomplete or failing work instead write `REWORK: <what must change>` alone.')
VERIFY_CRITERIA = (
    "Your worktree is checked out at the engineer's commit (see the dependency result). Verify independently "
    "that the commit resolves the issue: read the diff against the base, run the tests and checks. Do not edit, "
    "commit, stash or leave files: your checkout must stay exactly at that commit. " + QA_FORMAT)


def _create(db, ctx: Any, repo: dict[str, Any], item: dict[str, Any]) -> str:
    project, team = str(repo["project_id"]), str(repo["team_id"])
    runtime.require(db, OWNER, project, "run")
    service.require_cap(db, OWNER, project, "approve")
    key, ident = _key(repo, item), _identity(repo, item)
    prev = {k: str(item[k]) for k in ("commit", "branch") if isinstance(item.get(k), str) and item[k].strip()}

    def apply():
        generation, lib = force_catalog._stored(db, project)
        force = next((f for f in lib["forces"] if f["id"] == team), None)
        if force is None:
            raise service.missing("The engineering team is not a Task Force of the project.")
        why = problems(force)
        if why:
            raise service.rejected("The team cannot run engineering issues: " + "; ".join(why),
                                   "engineering_team_unsupported")
        snap = force_catalog.snapshot(db, OWNER, project, team, generation)
        f = snap["force"]
        stages = {s["id"]: s for s in f["stages"]}
        target = {"id": TARGET, "repo": repo["path"], "revision": f"refs/heads/{repo['base']}"}
        if repo.get('start_sha'):
            start = target['revision'] = repo['start_sha']
        else:
            base = _git(repo['path'], 'show-ref', '--verify', '--hash', target['revision'], check=False)
            if base.returncode or not SHA.fullmatch(base.stdout.strip()):
                raise service.rejected(f"Base branch {repo['base']} not found in {repo['path']}.", 'revision_unknown')
            start = base.stdout.strip()
        target["repo"], target["commit"] = force_catalog._commit(dict(target, revision=start), "repo")
        for p in f["pools"]:
            if p["id"] in (stages[IMPLEMENT]["pool"], stages[VERIFY]["pool"]):
                p["targets"] = [dict(target)]
        used = {t["id"]: t for t in snap["templates"]}
        force_catalog._check_targets(db, {"roleResources": snap["roleResources"]}, used, f, "force")
        number = f" #{item['number']}" if type(item.get("number")) is int else ""
        title = _clip(" ".join(item["title"].split()), 300)
        tasks = [{"id": IMPLEMENT, "stage": IMPLEMENT, "target": TARGET, "dependsOn": [],
                  "title": f"Implement issue{number}: {title}", "criteria": IMPLEMENT_CRITERIA},
                 {"id": VERIFY, "stage": VERIFY, "target": TARGET, "dependsOn": [IMPLEMENT],
                  "title": f"Verify the engineer's commit for issue{number}. {QA_FORMAT}\n{title}", "criteria": VERIFY_CRITERIA}]
        m = force_schedule.create(service.new_id(), project, _objective(repo, item, prev), snap, tasks)
        lessons = force_insights.context(db, OWNER, project)
        if lessons:
            m.setdefault("notes", []).extend(lessons)
        m["engineering"] = {**ident, "key": key, "path": target["repo"], "base": str(repo["base"]),
                            "baseSha": repo.get("base_sha") or target["commit"], "slug": repo.get("slug"), "setup": repo.get("setup") or "",
                            "previous": prev, "prep": {"status": "pending"}, "handoffs": [], "verified": None,
                            "failure": None}
        force_schedule.action(m, {"action": "pause"})
        force_schedule._event(m, "Engineering: preparing the engineer's worktree and running the repository setup")
        runtime._store(db, m)
        return {"id": m["id"]}

    ref = service.receipt(db, OWNER, SCOPE, key, {'repo': repo, 'item': item}, apply)
    try:
        m = runtime._load(db, project, ref["id"])
    except ApiError:
        raise ApiError(409, "engineering_replay", "This issue attempt was launched before, but its mission is gone; "
                       "launch the next attempt instead.") from None
    eng = m.get("engineering") or {}
    if eng.get("key") != key or {k: eng.get(k) for k in ident} != ident:
        raise ApiError(409, "engineering_replay", "The recorded launch of this issue attempt does not match it.")
    return m["id"]


async def launch(app: Any, repo: dict[str, Any], item: dict[str, Any]) -> str:
    """Launch (or find again) the mission of this issue attempt in the store `repo.studio_store` (none: the
    configured one); returns its id. Preparation runs in background."""
    _check_input(repo, item)
    ctx = _ctx(app)
    h = await asyncio.to_thread(_host, ctx, repo.get("studio_store"))
    mid = await asyncio.to_thread(h.session.write, _create, ctx, repo, item)
    _job(ctx, h, str(repo["project_id"]), mid, "prep", "")
    return mid


# ====================================================================== background preparation
def _jobs(ctx: Any) -> dict[tuple, asyncio.Task]:
    return ctx.extra.setdefault("engineering_jobs", {})


def _job(ctx: Any, h: Any, project: str, mid: str, kind: str, token: str) -> None:
    from .workflows.routes import _spawn

    jobs = _jobs(ctx)
    key = (str(h.path), mid, kind, token)
    if key in jobs and not jobs[key].done():
        return
    fn = _prepare_engineer if kind == "prep" else _prepare_qa

    async def run():
        stop = threading.Event()
        last = 0.0

        def cancelled():
            nonlocal last
            if stop.is_set():
                raise _Shutdown
            if time.monotonic() - last < .25:
                return False
            last = time.monotonic()
            return h.session.read(runtime._load, project, mid)['status'] in force_schedule.TERMINAL

        worker = asyncio.create_task(asyncio.to_thread(fn, ctx, h, project, mid, token, cancelled))
        try:
            if await asyncio.shield(worker):
                runtime.wake(ctx, h, project, mid)
        except asyncio.CancelledError:
            stop.set()
            try:
                await worker
            except _Shutdown:
                pass  # leave the durable preparation pending for the next application lifetime
            raise
        except Exception as exc:
            log.exception("Engineering: %s of mission %s failed", kind, mid)
            await asyncio.to_thread(_fail, h, project, mid, f'Preparing {kind} failed: {type(exc).__name__}: {exc}')
        finally:
            jobs.pop(key, None)
    jobs[key] = _spawn(ctx, run())


class _Shutdown(Exception):
    """The application is stopping; no owner decision or setup failure occurred."""


def _decide(db, project: str, mid: str, body: dict[str, Any], update: dict[str, Any] | None = None) -> None:
    """Record `update` in the mission's engineering state and apply one Task Force action, in one transaction."""
    if update:
        m = runtime._load(db, project, mid)
        m["engineering"].update(update)
        runtime._store(db, m)
    runtime.change(db, OWNER, project, mid, body)


def _fail(h: Any, project: str, mid: str, detail: str) -> None:
    def write(db):
        m = runtime._load(db, project, mid)
        if m["engineering"].get("failure") or m["engineering"].get("verified"):
            return
        m["engineering"]["failure"] = _clip(detail, 8000)
        force_schedule._event(m, "Engineering: " + _clip(detail, 300))
        runtime._store(db, m)
        if m["status"] not in force_schedule.TERMINAL:
            runtime.change(db, OWNER, project, mid, {"requestId": f"eng-cancel-{mid}", "action": "cancel",
                                                       "note": _clip(detail, 2000)})
    h.session.write(write)


def _prepare_engineer(ctx: Any, h: Any, project: str, mid: str, _: str, cancelled) -> bool:
    m = h.session.read(runtime._load, project, mid)
    eng = m["engineering"]
    if eng["prep"]["status"] != "pending" or m["status"] in force_schedule.TERMINAL:
        return False
    task = _task(m, IMPLEMENT)
    repo, branch = Path(eng["path"]), _branch(m, IMPLEMENT)
    continued = None
    try:
        force_runner.reject_grafts(repo)
        prev = eng.get("previous", {}).get("commit")
        exists = _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0
        if prev and not exists:
            sha = _rev(repo, prev)
            if sha and _ancestor(repo, eng["baseSha"], sha):
                _git(repo, "branch", branch, sha)
                continued = sha
        ws = Path(force_runner.workspace(ctx, h, m, task, _latest(task) or PREP_ATTEMPT))
        if ws != _worktree(ctx, h, m, IMPLEMENT):
            raise ApiError(409, "engineering_workspace", f"The engineer's worktree is {ws}, not where expected.")
        untracked, text = _setup(ws, eng.get("setup"), "engineer", cancelled)
    except ApiError as exc:
        _fail(h, project, mid, f"Preparing the engineer's worktree failed: {exc.message}")
        return False

    def done(db):
        cur = runtime._load(db, project, mid)
        if cur["engineering"]["prep"]["status"] != "pending":
            return
        cur["engineering"]["prep"] = {"status": "done", "untracked": untracked, "log": text,
                                      "continuedFrom": continued}
        force_schedule._event(cur, "Engineering: the engineer's worktree is ready"
                              + (f" (continuing from {continued[:12]})" if continued else ""))
        runtime._store(db, cur)
        if cur["status"] == "paused":
            runtime.change(db, OWNER, project, mid, {"requestId": f"eng-resume-{mid}", "action": "resume"})
    h.session.write(done)
    return True


def _handoff(eng: dict[str, Any], aid: str) -> dict[str, Any] | None:
    return next((x for x in reversed(eng["handoffs"]) if x["engineerAttempt"] == aid), None)


def _qa_location(m, ws):
    """The physical, registered linked worktree that preparation created. Never follow a replacement."""
    eng = m['engineering']
    try:
        root = Path(eng['qaRoot'])
        expected = root / 'worktrees' / force_runner._wt_name({'id': VERIFY}, Path(eng['path']))
        if ws == expected and ws.resolve(strict=True) == expected and not (ws / '.git').is_symlink():
            stat = ws.stat()
            identity = [stat.st_dev, stat.st_ino]
            admin = Path(_git(ws, 'rev-parse', '--absolute-git-dir').stdout.rstrip('\n'))
            if (admin.resolve() == admin and admin.parent == force_runner._common(Path(eng['path'])) / 'worktrees'
                    and (admin / 'gitdir').read_bytes().rstrip(b'\n') == os.fsencode(ws / '.git')
                    and _git(ws, 'rev-parse', '--show-toplevel').stdout.rstrip('\n') == str(ws)
                    and eng.get('qaIdentity', identity) == identity):
                return identity
    except (KeyError, OSError, RuntimeError, ApiError):
        pass
    raise ApiError(409, 'engineering_workspace', f'QA checkout moved, replaced or unregistered at {ws}; inspect it before retrying.')


def _checkout(m, ws, sha, baseline):
    eng = m['engineering']
    _qa_location(m, ws)
    force_runner._verify(Path(eng['path']), ws, _branch(m, VERIFY))
    try:
        rc, remaining = _stream(ws, ['git', 'ls-files', '-v', '-z'], GIT_TIMEOUT, index_flags=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ApiError(409, 'engineering_git', f'Cannot inspect QA index: {exc}') from None
    if rc or remaining:
        raise ApiError(409, 'engineering_git', 'Cannot inspect QA index.')
    head = _rev(ws, 'HEAD')
    problems = _dirt(ws, baseline)
    if head != sha:
        problems.append(f'HEAD is {head}, expected {sha}')
    if problems:
        raise ApiError(409, 'engineering_workspace', f'QA checkout kept for inspection at {ws}: ' + '; '.join(problems))
    return head


def validate_qa(m, ws, attempt):
    eng = m['engineering']
    impl = _task(m, IMPLEMENT)
    handoff = _handoff(eng, (_latest(impl) or {}).get('id'))
    ver = _task(m, VERIFY)
    if (not handoff or handoff['status'] != 'ready' or impl['status'] != 'accepted'
            or handoff.get('attemptNumber') != len(ver['attempts'])
            or attempt['started'] < handoff['prepared'] or _latest(ver)['id'] != attempt['id']):
        raise ApiError(409, 'engineering_handoff', 'QA has no current prepared handoff.')
    sha = handoff['commit']
    if _rev(eng['path'], f'refs/heads/{_branch(m, IMPLEMENT)}') != sha:
        raise ApiError(409, 'engineering_handoff', 'The engineer branch moved after the handoff.')
    return _checkout(m, ws, sha, handoff['untracked'])


def _prepare_qa(ctx: Any, h: Any, project: str, mid: str, token: str, cancelled) -> bool:
    """Point the QA worktree at the engineer's commit, clean it, run setup, then approve `implement`."""
    m = h.session.read(runtime._load, project, mid)
    eng, impl = m["engineering"], _task(m, IMPLEMENT)
    aid = (_latest(impl) or {}).get('id')
    handoff = _handoff(eng, aid)
    retry = (handoff or {}).get('retry')
    if (handoff is None or handoff['status'] != 'preparing' or token != (retry or {}).get('expectedAttempt', aid)
            or impl['status'] != ('accepted' if retry else 'submitted') or m['status'] in force_schedule.TERMINAL):
        return False
    sha, repo = handoff["commit"], Path(eng["path"])
    branch, ws = _branch(m, VERIFY), _worktree(ctx, h, m, VERIFY)
    try:
        force_runner.reject_grafts(repo)
        root = force_runner._root(ctx, h, mid)
        eng.setdefault('qaRoot', str(root))
        if (ws.resolve() != ws or str(root) != eng['qaRoot'] or
                (not ws.exists() and ('qaIdentity' in eng or ws.is_symlink()))):
            raise ApiError(409, 'engineering_workspace', f'QA checkout moved, replaced or unregistered at {ws}; inspect it before retrying.')
        if _rev(repo, f"refs/heads/{_branch(m, IMPLEMENT)}") != sha:
            raise ApiError(409, "engineering_handoff", "The engineer branch moved after its commit was checked.")
        if ws.exists():
            previous = next((x for x in reversed(eng['handoffs']) if 'prepared' in x), {})
            if handoff.get('settingUp'):
                baseline = handoff.get('beforeSetup', [])
                _checkout(m, ws, sha, baseline)
                extra = set(_status(ws, ignored=True)[1]) - set(baseline)
                if extra:
                    raise ApiError(409, 'engineering_workspace', f'QA checkout kept for inspection at {ws}: '
                                   'unexpected files after interrupted setup: ' + ', '.join(sorted(extra)[:10]))
            else:
                _checkout(m, ws, previous.get('commit', sha), previous.get('untracked', []))
            folder = os.open(ws, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                stat = os.fstat(folder)
                for command in [('clean', '-ffdxq'), ('reset', '-q', '--hard', sha)]:
                    if _qa_location(m, ws) != [stat.st_dev, stat.st_ino]:
                        raise ApiError(409, 'engineering_workspace', f'QA checkout replaced at {ws}; inspect it before retrying.')
                    _git(f'/proc/self/fd/{folder}', *command)
            finally:
                os.close(folder)
        else:
            _git(repo, "worktree", "prune")
            _git(repo, "branch", "-f", branch, sha)
            ver = _task(m, VERIFY)
            got = Path(force_runner.workspace(ctx, h, m, ver, _latest(ver) or PREP_ATTEMPT))
            if got != ws:
                raise ApiError(409, "engineering_workspace", f"The QA worktree is {got}, not where expected.")
        eng['qaIdentity'] = _qa_location(m, ws)
        _checkout(m, ws, sha, [])
        before_setup = _status(ws, ignored=True)[1]

        def preparing(db):
            cur = runtime._load(db, project, mid)
            state = cur['engineering']
            state.update(qaRoot=eng['qaRoot'], qaIdentity=eng['qaIdentity'])
            _handoff(state, aid).update(settingUp=True, beforeSetup=before_setup)
            runtime._store(db, cur)
        h.session.write(preparing)
        untracked, text = _setup(ws, eng.get("setup"), "qa", cancelled)
        observed = _checkout(m, ws, sha, untracked)
    except ApiError as exc:
        if exc.code == "engineering_handoff" and not retry:
            def stale(db):
                cur = runtime._load(db, project, mid)
                h_ = _handoff(cur["engineering"], aid)
                if h_ and h_["status"] == "preparing":
                    h_["status"] = "stale"
                    runtime._store(db, cur)
            h.session.write(stale)
            return False
        _fail(h, project, mid, f"Preparing the QA checkout of {sha[:12]} failed: {exc.message}")
        return False

    def ready(db):
        cur = runtime._load(db, project, mid)
        h_ = _handoff(cur["engineering"], aid)
        if h_ is None or h_["status"] != "preparing":
            return
        h_.pop('retry', None)
        h_.pop('settingUp', None)
        h_.pop('beforeSetup', None)
        h_.update(status="ready", prepared=service.now(), untracked=untracked, log=text, observed=observed,
                  attemptNumber=len(_task(cur, VERIFY)['attempts']) + 1)
        force_schedule._event(cur, f"Engineering: QA checkout prepared at {sha[:12]}; handing over to QA")
        runtime._store(db, cur)
        runtime.change(db, OWNER, project, mid, retry or {"requestId": f"eng-accept-{aid}", "action": "accept",
                                                   "task": IMPLEMENT, "expectedAttempt": aid})
    h.session.write(ready)
    return True


# ====================================================================== inspection
def _result(status: str, detail: str, eng: dict[str, Any] | None = None, commit: str = "", branch: str = "",
            evidence: str = "") -> dict[str, Any]:
    return {"status": status, "detail": detail, "commit": commit, "branch": branch,
            "base_sha": (eng or {}).get("baseSha", ""), "evidence": evidence}


def _own(text: str) -> list[str]:
    return list(force_stage._own_lines(text or ""))


def _reported_commit(text: str) -> str | None:
    for line in _own(text):
        got = COMMIT_LINE.fullmatch(line)
        if got:
            return got[1].lower()
    return None


def _directives(text, name):
    for line in _own(text):
        key, sep, value = force_stage.report_line(line).partition(':')
        if sep and key.lower() == name:
            yield value.strip().strip('*_`').strip()


def _verdict(text: str) -> str | None:
    lines = list(_directives(text, 'verdict'))
    if len(lines) == 1 and lines[0].lower() in ('pass', 'fail') and '[... output truncated ...]' not in text:
        return lines[0].lower()
    return None


def _evidence(text: str, sha: str) -> bool:
    reports = []
    for report in _directives(text, 'evidence'):
        reports.append(report)
        if len(reports) > 10 or len('\n'.join(reports)) > force_stage.SHOWN:
            return False
        fields = report.split(maxsplit=1)
        if len(fields) != 2 or fields[0].strip('*_`').lower() != sha:
            return False
        command, _, result = fields[1].rpartition(':')
        if not re.fullmatch(r'(?:[1-9][0-9]*\s+)?passed', result.strip().strip('*_`'), re.I):
            return False
        # Tokenize only to enforce one command. Its flags, quoted arguments and other SHAs are opaque.
        try:
            command = command.strip().strip('`')
            words = shlex.split(command)
        except ValueError:
            return False
        if (not words or not words[0].strip() or SHA.fullmatch(words[0].lower())
                or command.startswith('#')
                or re.match(r'^(?:(?:tests?|checks?) (?:were )?)?(?:not (?:run|executed|performed)|none|no|n/a|ran|skipped|nothing)(?: |$)',
                            ' '.join(words), re.I)
                or not re.fullmatch(r'''(?:[^'"\\;&|]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")*''', command)):
            return False
    return bool(reports)


def _check_engineer(ctx: Any, h: Any, m: dict[str, Any], a: dict[str, Any]) -> tuple[str | None, list[str]]:
    eng = m["engineering"]
    ws, branch = _worktree(ctx, h, m, IMPLEMENT), _branch(m, IMPLEMENT)
    if not ws.is_dir():
        return None, [f"the engineer's worktree {ws} is gone"]
    force_runner.reject_grafts(ws)
    if not _on_branch(ws, branch):
        return None, [f"the engineer's worktree is not on its branch {branch}; switch back to it"]
    head = _rev(ws, "HEAD")
    out = _dirt(ws, eng["prep"].get("untracked") or [])
    if head is None:
        return None, out + ["the branch has no commit"]
    if head == eng["baseSha"]:
        out.append(f"no commit was made on top of the base {eng['baseSha'][:12]}")
    elif not _ancestor(ws, eng["baseSha"], head):
        out.append(f"the commit {head[:12]} does not contain the base {eng['baseSha'][:12]}")
    reported = _reported_commit(a.get("output") or "")
    if reported and not head.startswith(reported):
        out.append(f"the reply names commit {reported} but the branch is at {head}")
    return head, out


def _check_qa(handoff: dict[str, Any], a: dict[str, Any]) -> list[str]:
    sha = handoff['commit']
    out = []
    if a.get('observedHead') != sha:
        out.append('no matching QA dispatch observation')
    verdict = _verdict(a.get("output") or "")
    if verdict != "pass":
        out.append("the reply needs exactly one `Verdict: PASS` line" if verdict is None else
                   "the reply says `Verdict: FAIL`; use a `REWORK: <reason>` line to send the work back")
    if not (a.get('gate') or {}).get('evidence') or not _evidence(a.get('output') or '', sha):
        out.append(f'expected `Evidence: {sha} <command>: passed` for each check, without conflicting results')
    return out


def _running_detail(m: dict[str, Any], eng: dict[str, Any]) -> tuple[str, str]:
    impl, ver = _task(m, IMPLEMENT), _task(m, VERIFY)
    commit = eng["handoffs"][-1]["commit"] if eng["handoffs"] else ""
    waiting = " (waiting for an answer in its run)" if "waiting" in (impl["status"], ver["status"]) else ""
    if ver["status"] in ("running", "waiting"):
        return f"QA is verifying {commit[:12]} independently (attempt {len(ver['attempts'])}){waiting}", commit
    if eng["handoffs"] and eng["handoffs"][-1]["status"] == "preparing" and impl["status"] == "submitted":
        return f"Preparing the QA checkout at {commit[:12]}", commit
    if impl["status"] in ("running", "waiting", "ready", "blocked"):
        return f"The engineer is working (attempt {max(len(impl['attempts']), 1)}){waiting}", commit
    if ver["status"] == "accepted" or m["status"] == "summarizing":
        return "QA passed; the mission is closing", commit
    return f"The mission is {m['status']}", commit


def _act(h: Any, project: str, mid: str, body: dict[str, Any], update: dict[str, Any] | None = None) -> bool:
    try:
        h.session.write(_decide, project, mid, body, update)
        return True
    except ApiError as exc:  # a newer attempt or a decision already made: reconcile on the next call
        log.info("Engineering: %s on %s not applied: %s", body.get("action"), mid, exc.message)
        return False


def _step(ctx: Any, h: Any, repo: dict[str, Any], item: dict[str, Any]) -> tuple[dict[str, Any], list, bool]:
    """(result, background jobs to ensure, whether to wake the mission driver)."""
    project, key = str(repo.get("project_id")), _key(repo, item)
    mid = h.session.read(_lookup, key)
    if mid is None:
        return _result("failed", f"No mission was launched for attempt {_attempt(item)} of this item."), [], False
    try:
        m = h.session.read(runtime._load, project, mid)
    except ApiError:
        return _result("failed", "The mission of this attempt is gone or belongs to another project."), [], False
    eng = m.get("engineering") or {}
    ident = _identity(repo, item)
    ident.pop("team")
    if eng.get("key") != key or any(eng.get(k) != v for k, v in ident.items()):
        return _result("failed", "The recorded mission does not belong to this item attempt.", eng), [], False
    v = eng.get("verified")
    if v:
        return _result("verified", f"QA verified commit {v['commit'][:12]} independently.", eng, v["commit"],
                       v["branch"], v["evidence"]), [], False
    if eng.get("failure"):
        commit = eng["handoffs"][-1]["commit"] if eng["handoffs"] else ""
        return _result("failed", eng["failure"], eng, commit, _branch(m, IMPLEMENT) if commit else ""), [], False
    if m["status"] in ("cancelled", "failed", "completed"):
        why = m.get("error") or (m["events"][-1]["message"] if m.get("events") else "")
        return _result("failed", f"The mission ended {m['status']} without a verified result. {why}".strip(),
                       eng), [], False
    if h.unresolved_roots:
        from .studio.runs import RECOVERY_HOLD
        roots = h.session.read(lambda db: {r[0] for r in db.execute(
            "SELECT d.run_id FROM force_dispatch d JOIN wf_runs r ON r.id=d.run_id "
            "WHERE d.mission_id=? AND r.status IN ('running','waiting')", (mid,))})
        if roots & h.unresolved_roots:
            return _result('running', RECOVERY_HOLD, eng), [], False
    if eng["prep"]["status"] == "pending":
        return _result("running", "Preparing the engineer's worktree and running the repository setup", eng), \
            [("prep", "")], False
    impl, ver = _task(m, IMPLEMENT), _task(m, VERIFY)
    ia, qa = _latest(impl), _latest(ver)
    jobs: list = []
    wake = False

    if qa and ver['status'] in ('submitted', 'accepted', 'failed'):
        handoff = _handoff(eng, (ia or {}).get('id', '')) or {}
        if handoff.get('retry'):
            return _result('running', 'Preparing a fresh QA retry', eng, handoff['commit']), [('qa', qa['id'])], False
        try:
            validate_qa(m, _worktree(ctx, h, m, VERIFY), qa)
        except ApiError as exc:
            _fail(h, project, mid, exc.message)
            return _result('failed', exc.message, eng, handoff.get('commit', '')), [], True

    if ver["status"] in ("submitted", "accepted") and qa is not None:
        why = _check_qa(handoff, qa)
        if not why:
            sha = handoff["commit"]
            evidence = "\n".join(filter(None, [f"Commit: {sha}", (qa.get("gate") or {}).get("evidence", ""),
                                               "QA report:\n" + _clip(qa.get("output") or "", 6000)]))
            verified = {"commit": sha, "branch": _branch(m, IMPLEMENT), "evidence": evidence,
                        "qaAttempt": qa["id"], "engineerAttempt": ia["id"], "at": service.now()}
            if ver["status"] == "submitted":
                if not _act(h, project, mid, {"requestId": f"eng-accept-{qa['id']}", "action": "accept",
                                              "task": VERIFY, "expectedAttempt": qa["id"]}, {"verified": verified}):
                    return _result("running", "Recording QA's verification", eng, sha), [], False
            else:
                h.session.write(_decide_only, project, mid, {"verified": verified})
            return _result("verified", f"QA verified commit {sha[:12]} independently.", eng, sha,
                           verified["branch"], evidence), [], True
        detail = "QA's result was refused: " + "; ".join(why)
        if ver["status"] == "accepted" or not _left(m, ver) or not handoff.get("commit"):
            _fail(h, project, mid, detail)
            return _result("failed", detail, eng, handoff.get("commit", "")), [], True
        return _retry_qa(h, m, qa, handoff, 'revise', detail)

    if ver["status"] == "failed" and qa is not None:
        gate = qa.get("gate") or {}
        handoff = _handoff(eng, (ia or {}).get("id", "")) or {}
        if gate.get("reason"):
            detail = f"QA rejected the change and no engineer attempt is left: {gate['reason']}"
            _fail(h, project, mid, detail)
            return _result("failed", detail, eng, handoff.get("commit", "")), [], True
        err = qa.get("error") or "the QA attempt failed"
        if not _left(m, ver) or not handoff.get("commit"):
            detail = f"QA could not verify the commit: {err}"
            _fail(h, project, mid, detail)
            return _result("failed", detail, eng, handoff.get("commit", "")), [], True
        return _retry_qa(h, m, qa, handoff, 'retry', f'The previous QA attempt failed: {_clip(err, 1500)}')

    if impl["status"] == "submitted" and ia is not None:
        handoff = _handoff(eng, ia["id"])
        if handoff is None or handoff["status"] == "stale":
            try:
                head, why = _check_engineer(ctx, h, m, ia)
            except ApiError as exc:
                _fail(h, project, mid, exc.message)
                return _result('failed', exc.message, eng), [], True
            if why:
                detail = "The engineer's handoff was refused: " + "; ".join(why)
                if not _left(m, impl):
                    _fail(h, project, mid, detail + " (no attempt left)")
                    return _result("failed", detail, eng, head or ""), [], True
                wake = _act(h, project, mid, {"requestId": f"eng-revise-{ia['id']}", "action": "revise",
                                              "task": IMPLEMENT, "expectedAttempt": ia["id"], "note": detail})
                return _result("running", detail + "; the engineer continues", eng, head or ""), [], wake
            handoffs = [dict(x, status="superseded") if x["status"] in ("ready", "preparing") else x
                        for x in eng["handoffs"] if x is not handoff]
            handoffs.append({"engineerAttempt": ia["id"], "commit": head, "status": "preparing",
                             "at": service.now()})
            h.session.write(_decide_only, project, mid, {"handoffs": handoffs})
        jobs.append(("qa", ia["id"]))
        commit = handoff["commit"] if handoff and handoff["status"] != "stale" else ""
        return _result("running", "Preparing the QA checkout of the engineer's commit", eng, commit,
                       _branch(m, IMPLEMENT)), jobs, False

    if impl["status"] == "failed" and ia is not None:
        err = ia.get("error") or "the engineer's attempt failed"
        if not _left(m, impl):
            detail = f"The engineer could not complete the issue: {err}"
            _fail(h, project, mid, detail)
            return _result("failed", detail, eng), [], True
        wake = _act(h, project, mid, {"requestId": f"eng-retry-{ia['id']}", "action": "retry", "task": IMPLEMENT,
                                      "expectedAttempt": ia["id"],
                                      "note": f"The previous attempt failed: {_clip(err, 1500)}"})
        return _result("running", f"The engineer retries after a failed attempt: {_clip(err, 300)}", eng), [], wake

    detail, commit = _running_detail(m, eng)
    return _result("running", detail, eng, commit, _branch(m, IMPLEMENT) if commit else ""), [], False


def _retry_qa(h, m, qa, handoff, action, detail):
    def schedule(db):
        cur = runtime._load(db, m['project'], m['id'])
        ver = _task(cur, VERIFY)
        current = _handoff(cur['engineering'], handoff['engineerAttempt'])
        if current == handoff and _latest(ver)['id'] == qa['id'] and ver['status'] == _task(m, VERIFY)['status']:
            current.update(status='preparing', retry={'requestId': f"eng-{action}-{qa['id']}", 'action': action,
                           'task': VERIFY, 'expectedAttempt': qa['id'], 'note': detail})
            runtime._store(db, cur)
    h.session.write(schedule)
    return _result('running', detail, m['engineering'], handoff['commit']), [('qa', qa['id'])], False


def _decide_only(db, project: str, mid: str, update: dict[str, Any]) -> None:
    m = runtime._load(db, project, mid)
    m["engineering"].update(update)
    runtime._store(db, m)


async def inspect_mission(app: Any, repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """The state of this issue attempt's mission: {status: running|failed|verified, detail, commit, branch,
    base_sha, evidence}. Each call also moves the mission on (handoff checks, QA preparation, retries). The mission
    is in the store `repo.studio_store` (none: the configured one)."""
    ctx = _ctx(app)
    # A temporarily unavailable store says nothing about the outcome of an existing mission.
    h = await asyncio.to_thread(_host, ctx, repo.get("studio_store"))
    res, jobs, wake = await asyncio.to_thread(_step, ctx, h, repo, item)
    if jobs or wake:
        mid = await asyncio.to_thread(h.session.read, _lookup, _key(repo, item))
        project = str(repo["project_id"])
        for kind, token in jobs:
            _job(ctx, h, project, mid, kind, token)
        if wake:
            runtime.wake(ctx, h, project, mid)
    return res


# ====================================================================== a ready-made team
PORT = "task"
IFACE = {"inputs": {PORT: "Text"}, "outputs": {"result": "Text"}, "outcomes": {"done": ["result"]}}
MANAGER_TEXT = ("You coordinate an engineering issue team. The integration plans each mission (implement, then "
                "verify) and decides every handoff; you only write the closing summary.")
ENGINEER_TEXT = (
    "You are a software engineer resolving one issue in a Git worktree of the repository, which is your working "
    "directory, on a branch of its own. Read the issue and the repository's own instructions (README, AGENTS.md, "
    "contributing notes), make a focused change, add or update tests, and run the relevant checks. Commit all of "
    "your work (git add -A, git commit -m '<what changed>') and leave the worktree clean. Never push, switch "
    "branches or touch other checkouts. If QA returned the work, address its reason first. Report what you changed "
    "and why, a line `Commit: <full SHA>` and a line starting with `Evidence:` naming the checks and results.")
QA_TEXT = (
    "You are an independent QA engineer. Your working directory is a Git worktree checked out at the engineer's "
    "commit. Do not edit, commit, stash or create files there; build and test outputs must be git-ignored. Read the "
    "issue and the diff against the base (git diff <base>..HEAD), run the tests and checks, and try the change. "
    + QA_FORMAT)
STAGES = [
    {"id": IMPLEMENT, "title": "Implement and commit the issue", "pool": "engineers", "dependsOn": [],
     "criteria": "A new commit on the task branch resolves the issue; the worktree is clean.",
     "output": "The change report and `Commit: <SHA>`", "evidence": "Checks run and their results",
     "approval": True, "retries": 0},
    {"id": VERIFY, "title": "Verify the commit independently", "pool": "qa", "dependsOn": [IMPLEMENT],
     "criteria": "The commit resolves the issue and its checks pass; the checkout is unchanged.",
     "input": "The engineer's report and commit", "evidence": "Commit, commands and results",
     "approval": True, "retries": 0, "rework": IMPLEMENT},
]


def _provision(db, store: str, project: str, live: dict[str, Any] | None, name: str,
               request_id: str) -> dict[str, Any]:
    from .studio import force_starter as fs

    service.require_cap(db, OWNER, project, "edit")

    def make():
        cat = force_catalog.catalog(db, OWNER, project)
        roles = {k: fs._freeze(db, OWNER, project, "role", title, {"title": title, "tools": []})["revision"]
                 for k, title in (("manager", "Engineering coordinator"), ("engineer", "Software engineer"),
                                  ("qa", "Independent QA engineer"))}
        mgr = fs._canned_manager(db, OWNER, project, "Engineering coordinator")
        eng = fs._agent(db, OWNER, project, "Issue engineer", IFACE, ENGINEER_TEXT, live, writes=True)
        qae = fs._agent(db, OWNER, project, "Independent QA", IFACE, QA_TEXT, live)
        wf = {"manager": fs._workflow(db, OWNER, project, "Engineering coordinator", [("Manager", mgr, {PORT: PORT})]),
              "engineer": fs._workflow(db, OWNER, project, "Issue engineer", [("Engineer", eng, {PORT: PORT})]),
              "qa": fs._workflow(db, OWNER, project, "Independent QA", [("QA", qae, {PORT: PORT})])}
        tids, tnames = {t["id"] for t in cat["templates"]}, {t["name"] for t in cat["templates"]}
        made = [{"id": fs._free(tids, tid, "-"), "name": fs._free(tnames, label, " "), "role": roles[role],
                 "workflow": wf[role], "instructions": text, "workspace": "scratch"}
                for tid, label, role, text in (("eng-coordinator", "Engineering coordinator", "manager", MANAGER_TEXT),
                                               ("issue-engineer", "Issue engineer", "engineer", ENGINEER_TEXT),
                                               ("independent-qa", "Independent QA", "qa", QA_TEXT))]
        m, e, q = (t["id"] for t in made)
        # The store clock never reuses an allocation, including after a catalog deletion.
        team_id = f'engineering-issues-{service.tick(db)}-{service.new_id()}'
        force = {"id": fs._free({f["id"] for f in cat["forces"]}, team_id, "-"),
                 "name": fs._free({f["name"] for f in cat["forces"]}, name, " "), "version": 0, "manager": m,
                 "pools": [{"id": "engineers", "name": "Engineers", "template": e, "min": 0, "max": 1,
                            "concurrency": 1},
                           {"id": "qa", "name": "QA", "template": q, "min": 0, "max": 1, "concurrency": 1}],
                 "concurrency": 2, "budget": 64, "maxTasks": 2, "maxAttempts": 4, "review": False,
                 "failFast": False, "orchestration": "hybrid", "stages": json.loads(json.dumps(STAGES))}
        force_catalog.save(db, OWNER, project, {"generation": cat["generation"], "templates": cat["templates"] + made,
                                                "forces": cat["forces"] + [force]}, issued=force['id'])
        saved = next(f for f in force_catalog._stored(db, project)[1]["forces"] if f["id"] == force["id"])
        return {"project_id": project, "team_id": saved["id"], "name": saved["name"], "description": _describe(saved)}

    scope = f'{PROVISION_SCOPE}:{project}'
    for _ in range(2):
        ref = service.receipt(db, OWNER, scope, request_id, {'liveModel': live, 'name': name}, make)
        for team in _teams(db, store):
            if team['project_id'] == project and team['team_id'] == ref['team_id']:
                return team
        if not ref.get('replayed'):
            break
        # A pre-upgrade receipt may be the only remaining record of the issued ID.
        force_catalog.remember_team(db, project, ref['team_id'])
        db.execute('DELETE FROM request_receipt WHERE actor=? AND scope=? AND request_key=?',
                   (OWNER, scope, request_id))
    raise service.conflict('Cannot use this team. Check project read, run and approve permissions.', 'engineering_team_unavailable')


async def provision(app: Any, project_id: str, live_model: dict[str, Any] | None = None,
                    name: str = "Engineering issues", request_id: str | None = None, *,
                    store: str | None = None) -> dict[str, Any]:
    """Add a ready-made engineering team to a project of the Studio store `store` (none: the configured one).
    `live_model` {provider, model[, variant, timeoutSeconds]} (`variant`: the model's reasoning level) makes its
    engineer and QA real agent CLIs (refused unless this host runs that provider live); without it they are the
    project's deterministic local model (a rehearsal). Replaying `request_id` returns the same team."""
    ctx = _ctx(app)
    store = store or ctx.settings.studio_store
    live = None
    if live_model is not None:
        live = {"timeoutSeconds": 3500, **live_model}
    rid = request_id or ("eng-provision-" + hashlib.sha256(json.dumps([live, name], sort_keys=True).encode())
                         .hexdigest()[:32])
    h = await asyncio.to_thread(_host, ctx, store)
    out = await asyncio.to_thread(h.session.write, _provision, store, project_id, live, name, rid)
    out.pop("replayed", None)
    return out
