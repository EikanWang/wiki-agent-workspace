"""Engineering issues through Studio Task Forces: one issue, an independent engineer, then an independent QA.

The integration drives a project Task Force of the Studio store `[studio] store` (requirements:
docs/ENGINEERING_TEAMS.md, `problems`). One issue attempt is one mission of a `hybrid` team with two stages:

- `implement`: an engineer works in a Git worktree of the repository on `waw-force/<mission>/implement`, started
  from the frozen tip of `repo.base` (or the previous attempt's commit when it contains that tip) after the owner's
  `repo.setup` command ran in it. The engineer commits; the stage requires approval, which this module gives only
  when the worktree is clean (no tracked change, no untracked file beyond what setup left) and its HEAD is a new
  commit on top of the base. Otherwise the attempt is sent back with the reason (`revise`).
- `verify`: QA works in its own worktree on `waw-force/<mission>/verify`, which this module points at the engineer's
  exact commit and prepares (reset, clean, setup) before it approves `implement`; QA cannot start earlier. QA
  answers `Verdict: PASS` with an `Evidence:` line, or `REWORK: <reason>`, which returns the work to the engineer
  (Studio's stage rework) and invalidates the handoff. A QA result counts only when the QA checkout still is that
  commit, clean, and the engineer branch has not moved; anything else resets the QA checkout and runs QA again.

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
import subprocess
from pathlib import Path
from typing import Any

from .errors import ApiError
from .studio import force_catalog, force_insights, force_runner, force_runtime as runtime, force_schedule
from .studio import force_stage, service

log = logging.getLogger(__name__)

IMPLEMENT, VERIFY, TARGET = "implement", "verify", "repo"
SCOPE = "engineering-mission"
PROVISION_SCOPE = "engineering-provision"
OWNER = service.OWNER
GIT_TIMEOUT = 120
SETUP_TIMEOUT = 1800
MAX_UNTRACKED = 500
LOG_TAIL = 4000
PREP_ATTEMPT = {"id": "prep", "template": ""}  # a targeted task's worktree does not depend on its attempt
BODY_LIMIT = 12000
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
COMMIT_LINE = re.compile(r"[-*+]?\s*\**commit\**\s*:\s*`?([0-9a-fA-F]{7,64})`?\.?", re.I)
VERDICT_LINE = re.compile(r"[-*+]?\s*\**verdict\**\s*:\s*\**\s*(pass|passed|fail|failed)\b.*", re.I)


# ====================================================================== store access
def _ctx(app: Any) -> Any:
    return app.state.ctx


def _host(ctx: Any):
    from .studio.routes import _host as host_of
    return host_of(ctx, ctx.settings.studio_store)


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


def _teams(db) -> list[dict[str, Any]]:
    out = []
    for p in service.list_projects(db, OWNER):
        if not {"read", "run", "approve"} <= set(p["capabilities"]):
            continue
        _, lib = force_catalog._stored(db, p["project"])
        for f in lib["forces"]:
            if not problems(f):
                out.append({"project_id": p["project"], "team_id": f["id"], "name": f["name"],
                            "description": _describe(f)})
    return out


async def projects(app: Any) -> dict[str, Any]:
    from .studio.impls import hostcli

    ctx = _ctx(app)
    h = await asyncio.to_thread(_host, ctx)
    rows = await asyncio.to_thread(h.session.read, service.list_projects, OWNER)
    live = hostcli.live_on(ctx)
    return {"projects": [{"project_id": p["project"], "name": p["name"]} for p in rows if "edit" in p["capabilities"]],
            "live_enabled": live, "providers": hostcli.enabled(ctx) if live else []}


async def teams(app: Any) -> list[dict[str, Any]]:
    """The Task Forces of the Studio store that can run engineering issues, with their project."""
    ctx = _ctx(app)
    try:
        h = await asyncio.to_thread(_host, ctx)
        return await asyncio.to_thread(h.session.read, _teams)
    except ApiError:
        return []


# ====================================================================== git
def _git(cwd: Path | str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=GIT_TIMEOUT,
                           stdin=subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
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


def _status(ws: Path) -> tuple[list[str], list[str]]:
    """(tracked changes, untracked files) of a worktree; ignored files are not listed."""
    raw = _git(ws, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    tracked, untracked = [], []
    parts = raw.split("\0")
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code == "??":
            untracked.append(path)
        else:
            tracked.append(path)
            if code[0] in "RC":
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


def _setup(ws: Path, command: str | None, role: str) -> tuple[list[str], str]:
    """Run the owner's setup command in `ws`; (untracked files it leaves, its log). Raises ApiError on failure."""
    text = ""
    if command and command.strip():
        try:
            p = subprocess.run(["/bin/sh", "-c", command], cwd=ws, capture_output=True, text=True,
                               timeout=SETUP_TIMEOUT, stdin=subprocess.DEVNULL,
                               env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "WAW_ENGINEERING_ROLE": role})
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            raise ApiError(409, "engineering_setup", f"The repository setup timed out after {SETUP_TIMEOUT} s in "
                           f"the {role} worktree.\n{_tail(out)}") from None
        except OSError as exc:
            raise ApiError(409, "engineering_setup", f"The repository setup could not start: {exc}") from None
        text = _tail((p.stdout or "") + (p.stderr or ""))
        if p.returncode != 0:
            raise ApiError(409, "engineering_setup",
                           f"The repository setup failed with exit code {p.returncode} in the {role} worktree.\n{text}")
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
    parts.append(f"Base branch: {repo['base']}")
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
VERIFY_CRITERIA = (
    "Your worktree is checked out at the engineer's commit (see the dependency result). Verify independently "
    "that the commit resolves the issue: read the diff against the base, run the tests and checks. Do not edit, "
    "commit, stash or leave files: your checkout must stay exactly at that commit. Answer `Verdict: PASS` with an "
    "`Evidence:` line naming the commit, the commands run and their results, or a line of its own "
    "`REWORK: <what must change>` when the change is wrong or incomplete.")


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
        target = {"id": TARGET, "repo": repo["path"], "revision": str(repo["base"])}
        target["repo"], target["commit"] = force_catalog._commit(target, "repo")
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
                  "title": f"Verify the engineer's commit for issue{number}: {title}", "criteria": VERIFY_CRITERIA}]
        m = force_schedule.create(service.new_id(), project, _objective(repo, item, prev), snap, tasks)
        lessons = force_insights.context(db, OWNER, project)
        if lessons:
            m.setdefault("notes", []).extend(lessons)
        m["engineering"] = {**ident, "key": key, "path": target["repo"], "base": str(repo["base"]),
                            "baseSha": target["commit"], "slug": repo.get("slug"), "setup": repo.get("setup") or "",
                            "previous": prev, "prep": {"status": "pending"}, "handoffs": [], "verified": None,
                            "failure": None}
        force_schedule.action(m, {"action": "pause"})
        force_schedule._event(m, "Engineering: preparing the engineer's worktree and running the repository setup")
        runtime._store(db, m)
        return {"id": m["id"]}

    ref = service.receipt(db, OWNER, SCOPE, key, ident, apply)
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
    """Launch (or find again) the mission of this issue attempt; returns its id. Preparation runs in background."""
    _check_input(repo, item)
    ctx = _ctx(app)
    h = await asyncio.to_thread(_host, ctx)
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
        try:
            if await asyncio.to_thread(fn, ctx, h, project, mid, token):
                runtime.wake(ctx, h, project, mid)
        except Exception:
            log.exception("Engineering: %s of mission %s failed", kind, mid)
        finally:
            jobs.pop(key, None)
    jobs[key] = _spawn(ctx, run())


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


def _prepare_engineer(ctx: Any, h: Any, project: str, mid: str, _: str) -> bool:
    m = h.session.read(runtime._load, project, mid)
    eng = m["engineering"]
    if eng["prep"]["status"] != "pending" or m["status"] in force_schedule.TERMINAL:
        return False
    task = _task(m, IMPLEMENT)
    repo, branch = Path(eng["path"]), _branch(m, IMPLEMENT)
    continued = None
    try:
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
        untracked, text = _setup(ws, eng.get("setup"), "engineer")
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


def _reset_qa(ws: Path, sha: str, branch: str) -> None:
    if not _on_branch(ws, branch):
        raise ApiError(409, "engineering_workspace", f"The QA worktree {ws} is not on {branch}.")
    _git(ws, "reset", "-q", "--hard", sha)
    _git(ws, "clean", "-fdq")
    if _rev(ws, "HEAD") != sha:
        raise ApiError(409, "engineering_workspace", f"The QA worktree could not be put at {sha}.")


def _prepare_qa(ctx: Any, h: Any, project: str, mid: str, aid: str) -> bool:
    """Point the QA worktree at the engineer's commit, clean it, run setup, then approve `implement`."""
    m = h.session.read(runtime._load, project, mid)
    eng, impl = m["engineering"], _task(m, IMPLEMENT)
    handoff = _handoff(eng, aid)
    if (handoff is None or handoff["status"] != "preparing" or (_latest(impl) or {}).get("id") != aid
            or impl["status"] != "submitted" or m["status"] in force_schedule.TERMINAL):
        return False
    sha, repo = handoff["commit"], Path(eng["path"])
    branch, ws = _branch(m, VERIFY), _worktree(ctx, h, m, VERIFY)
    try:
        if _rev(repo, f"refs/heads/{_branch(m, IMPLEMENT)}") != sha:
            raise ApiError(409, "engineering_handoff", "The engineer branch moved after its commit was checked.")
        if ws.exists():
            _reset_qa(ws, sha, branch)
        else:
            _git(repo, "worktree", "prune")
            _git(repo, "branch", "-f", branch, sha)
            ver = _task(m, VERIFY)
            got = Path(force_runner.workspace(ctx, h, m, ver, _latest(ver) or PREP_ATTEMPT))
            if got != ws:
                raise ApiError(409, "engineering_workspace", f"The QA worktree is {got}, not where expected.")
        if _rev(ws, "HEAD") != sha or _status(ws)[0]:
            raise ApiError(409, "engineering_workspace", "The QA worktree is not a clean checkout of the commit.")
        untracked, text = _setup(ws, eng.get("setup"), "qa")
    except ApiError as exc:
        if exc.code == "engineering_handoff":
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
        h_.update(status="ready", prepared=service.now(), untracked=untracked, log=text)
        force_schedule._event(cur, f"Engineering: QA checkout prepared at {sha[:12]}; handing over to QA")
        runtime._store(db, cur)
        runtime.change(db, OWNER, project, mid, {"requestId": f"eng-accept-{aid}", "action": "accept",
                                                   "task": IMPLEMENT, "expectedAttempt": aid})
    try:
        h.session.write(ready)
    except ApiError as exc:
        log.info("Engineering: handoff of %s not applied: %s", mid, exc.message)
        return False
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


def _verdict(text: str) -> str | None:
    for line in _own(text):
        got = VERDICT_LINE.fullmatch(line)
        if got:
            return "pass" if got[1].lower().startswith("pass") else "fail"
    return None


def _check_engineer(ctx: Any, h: Any, m: dict[str, Any], a: dict[str, Any]) -> tuple[str | None, list[str]]:
    eng = m["engineering"]
    ws, branch = _worktree(ctx, h, m, IMPLEMENT), _branch(m, IMPLEMENT)
    if not ws.is_dir():
        return None, [f"the engineer's worktree {ws} is gone"]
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


def _check_qa(ctx: Any, h: Any, m: dict[str, Any], a: dict[str, Any]) -> list[str]:
    eng, impl = m["engineering"], _task(m, IMPLEMENT)
    handoff = _handoff(eng, (_latest(impl) or {}).get("id", ""))
    if handoff is None or handoff["status"] != "ready" or impl["status"] != "accepted":
        return ["the QA result does not belong to the current handoff"]
    if float(a.get("started") or 0) < float(handoff.get("prepared") or 0):
        return ["the QA attempt started before the current commit was handed over"]
    sha, ws = handoff["commit"], _worktree(ctx, h, m, VERIFY)
    out = []
    if not ws.is_dir() or not _on_branch(ws, _branch(m, VERIFY)):
        return [f"the QA worktree is not on {_branch(m, VERIFY)}"]
    head = _rev(ws, "HEAD")
    if head != sha:
        out.append(f"the QA checkout is at {(head or 'nothing')[:12]}, not at the handed-over commit {sha[:12]}")
    out += _dirt(ws, handoff.get("untracked") or [])
    if _rev(Path(eng["path"]), f"refs/heads/{_branch(m, IMPLEMENT)}") != sha:
        out.append("the engineer branch moved after the handoff")
    verdict = _verdict(a.get("output") or "")
    if verdict != "pass":
        out.append("the reply has no `Verdict: PASS` line" if verdict is None else
                   "the reply says `Verdict: FAIL`; use a `REWORK: <reason>` line to send the work back")
    if not (a.get("gate") or {}).get("evidence"):
        out.append("the reply has no `Evidence:` line")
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
    if eng["prep"]["status"] == "pending":
        return _result("running", "Preparing the engineer's worktree and running the repository setup", eng), \
            [("prep", "")], False
    impl, ver = _task(m, IMPLEMENT), _task(m, VERIFY)
    ia, qa = _latest(impl), _latest(ver)
    jobs: list = []
    wake = False

    if ver["status"] in ("submitted", "accepted") and qa is not None:
        why = _check_qa(ctx, h, m, qa)
        handoff = _handoff(eng, (ia or {}).get("id", "")) or {}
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
        try:
            _reset_qa(_worktree(ctx, h, m, VERIFY), handoff["commit"], _branch(m, VERIFY))
        except ApiError as exc:
            _fail(h, project, mid, f"{detail}; the QA checkout could not be reset: {exc.message}")
            return _result("failed", detail, eng, handoff["commit"]), [], True
        wake = _act(h, project, mid, {"requestId": f"eng-revise-{qa['id']}", "action": "revise", "task": VERIFY,
                                      "expectedAttempt": qa["id"],
                                      "note": detail + ". The checkout was reset to the commit; verify it again "
                                                       "without changing it."},
                    {"handoffs": _mark(eng, handoff, prepared=service.now())})
        return _result("running", detail + "; QA runs again on a clean checkout", eng, handoff["commit"]), [], wake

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
        try:
            _reset_qa(_worktree(ctx, h, m, VERIFY), handoff["commit"], _branch(m, VERIFY))
        except ApiError as exc:
            _fail(h, project, mid, f"QA failed and its checkout could not be reset: {exc.message}")
            return _result("failed", exc.message, eng, handoff["commit"]), [], True
        wake = _act(h, project, mid, {"requestId": f"eng-retry-{qa['id']}", "action": "retry", "task": VERIFY,
                                      "expectedAttempt": qa["id"],
                                      "note": f"The previous QA attempt failed: {_clip(err, 1500)}"},
                    {"handoffs": _mark(eng, handoff, prepared=service.now())})
        return _result("running", f"QA runs again after a failed attempt: {_clip(err, 300)}", eng,
                       handoff["commit"]), [], wake

    if impl["status"] == "submitted" and ia is not None:
        handoff = _handoff(eng, ia["id"])
        if handoff is None or handoff["status"] == "stale":
            head, why = _check_engineer(ctx, h, m, ia)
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


def _mark(eng: dict[str, Any], handoff: dict[str, Any], **changes: Any) -> list[dict[str, Any]]:
    return [dict(x, **changes) if x == handoff else x for x in eng["handoffs"]]


def _decide_only(db, project: str, mid: str, update: dict[str, Any]) -> None:
    m = runtime._load(db, project, mid)
    m["engineering"].update(update)
    runtime._store(db, m)


async def inspect_mission(app: Any, repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """The state of this issue attempt's mission: {status: running|failed|verified, detail, commit, branch,
    base_sha, evidence}. Each call also moves the mission on (handoff checks, QA preparation, retries)."""
    ctx = _ctx(app)
    # A temporarily unavailable store says nothing about the outcome of an existing mission.
    h = await asyncio.to_thread(_host, ctx)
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
    "If it resolves the issue, answer with a line `Verdict: PASS` and a line starting with `Evidence:` naming the "
    "commit, commands and results. Otherwise answer with a line of its own `REWORK: <what must change>`.")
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


def _provision(db, project: str, live: dict[str, Any] | None, name: str, request_id: str) -> dict[str, Any]:
    from .studio import force_starter as fs

    service.require_cap(db, OWNER, project, "edit")

    def make():
        cat = force_catalog.catalog(db, OWNER, project)
        roles = {k: fs._freeze(db, OWNER, project, "role", title, {"title": title, "tools": []})["revision"]
                 for k, title in (("manager", "Engineering coordinator"), ("engineer", "Software engineer"),
                                  ("qa", "Independent QA engineer"))}
        mgr = fs._canned_manager(db, OWNER, project, "Engineering coordinator")
        eng = fs._agent(db, OWNER, project, "Issue engineer", IFACE, ENGINEER_TEXT, live)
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
        force = {"id": fs._free({f["id"] for f in cat["forces"]}, "engineering-issues", "-"),
                 "name": fs._free({f["name"] for f in cat["forces"]}, name, " "), "version": 0, "manager": m,
                 "pools": [{"id": "engineers", "name": "Engineers", "template": e, "min": 0, "max": 1,
                            "concurrency": 1},
                           {"id": "qa", "name": "QA", "template": q, "min": 0, "max": 1, "concurrency": 1}],
                 "concurrency": 2, "budget": 64, "maxTasks": 2, "maxAttempts": 4, "review": False,
                 "failFast": False, "orchestration": "hybrid", "stages": json.loads(json.dumps(STAGES))}
        force_catalog.save(db, OWNER, project, {"generation": cat["generation"], "templates": cat["templates"] + made,
                                                "forces": cat["forces"] + [force]})
        saved = next(f for f in force_catalog._stored(db, project)[1]["forces"] if f["id"] == force["id"])
        return {"project_id": project, "team_id": saved["id"], "name": saved["name"], "description": _describe(saved)}

    return service.receipt(db, OWNER, f"{PROVISION_SCOPE}:{project}", request_id,
                           {"liveModel": live, "name": name}, make)


async def provision(app: Any, project_id: str, live_model: dict[str, Any] | None = None,
                    name: str = "Engineering issues", request_id: str | None = None) -> dict[str, Any]:
    """Add a ready-made engineering team to a Studio project. `live_model` {provider, model[, timeoutSeconds]}
    makes its engineer and QA real agent CLIs (refused unless this host runs that provider live); without it they
    are the project's deterministic local model (a rehearsal). Replaying `request_id` returns the same team."""
    ctx = _ctx(app)
    live = None
    if live_model is not None:
        live = {"timeoutSeconds": 3500, **live_model}
    rid = request_id or ("eng-provision-" + hashlib.sha256(json.dumps([live, name], sort_keys=True).encode())
                         .hexdigest()[:32])
    h = await asyncio.to_thread(_host, ctx)
    out = await asyncio.to_thread(h.session.write, _provision, project_id, live, name, rid)
    out.pop("replayed", None)
    return out
