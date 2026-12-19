"""Task Forces: one mission attempt as an ordinary Studio run of its template's pinned workflow.

`launch` freezes the attempt's prompt into the workflow's Text input (the manager's own prompt, or a worker's
`force_manager.work_prompt`), prepares the attempt's workspace and reserves the run with `runs.launch`; the run and
its workspace are reserved together (`force_dispatch`), so a replay after a crash finds the same run and folder.
`outcome` reads a run as the scheduler's attempt status. `cwd_of` is what the host agent CLI (`impls.hostcli`) asks
to start a force attempt's live turns, of the root run and of every nested workflow it calls, in that workspace.

Workspaces (`Template.workspace`), under `<state dir>/task-forces/<store>/<mission>/`:

- `scratch`: a new empty folder per attempt (`scratch/<attempt>`); the manager always works in one;
- `shared`: one folder for all the mission's shared-mode attempts (`shared`);
- `worktree`: a Git worktree of the task target (or template checkout) on branch `waw-force/<mission>/<task>`,
  so a retry or revision continues the task's earlier work. The checkout itself is never modified: no checkout,
  reset, clean or forced command runs in it; an existing folder is reused only when it is a worktree of that repo.

A workflow assigned to a machine runs there in the run's own folder on the machine (`machine.Remote.workdir`), so
only `scratch` is possible for it; `shared` and `worktree` are refused at launch. The workspace sets where the agent
CLI starts. Its turns are started read-only unless the Agent edits files (`workspace: "write"`): then it may write in
the workspace and, for a worktree, the repository's Git folder (`writable_roots`); its own permissions still apply."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

from ..errors import ApiError
from . import force_resource_context, machine, runs, service
from .service import rejected

SAFE = re.compile(r"[A-Za-z0-9_-]{1,64}")
MODES = ("scratch", "shared", "worktree")
GIT_TIMEOUT = 120
_REPO_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()


def _key(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def _seg(s: Any) -> str:
    """`s` as one path segment: itself when safe, else a stable digest of it."""
    s = str(s)
    return s if SAFE.fullmatch(s) else "x" + _key(s)[:20]


def _root(ctx: Any, h: Any, mid: str) -> Path:
    return Path(ctx.settings.state_dir).resolve() / "task-forces" / _seg(h.path.stem) / _seg(mid)


def _template(m: dict[str, Any], tid: str) -> dict[str, Any]:
    t = next((t for t in m["snapshot"]["templates"] if t["id"] == tid), None)
    if t is None:
        raise rejected(f"the mission has no template {tid}", "unknown_template", location="template")
    return t


def _ports(h: Any, project: str, revision: str) -> list[str]:
    from . import force_catalog
    return h.session.read(force_catalog.ports, service.OWNER, project, revision)


def _work_prompt(m: dict[str, Any], task: dict[str, Any], attempt: dict[str, Any]) -> str:
    from . import force_manager
    return force_manager.work_prompt(m, task, attempt)


# ---------------------------------------------------------------------------------------------------- workspaces
def git_env(*, setup=False):
    env = {**os.environ, 'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_TERMINAL_PROMPT': '0'}
    if not setup:
        env['LC_ALL'] = 'C'
    return env


def run_git(args, cwd, timeout=GIT_TIMEOUT):
    return subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, errors='replace',
                          stdin=subprocess.DEVNULL, timeout=timeout, env=git_env())


def _git(args: list[str], cwd: str | Path | None = None) -> str:
    try:
        p = run_git(args, cwd)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise rejected(f"git {args[0]} failed: {exc}", "workspace_failed", location="workspace") from None
    if p.returncode != 0:
        raise rejected(f"git {args[0]} failed: {(p.stderr or p.stdout).strip()[-400:]}", "workspace_failed",
                       location="workspace")
    return p.stdout.strip()


def reject_grafts(path: Path) -> None:
    grafts = path / _git(['rev-parse', '--git-path', 'info/grafts'], path)
    if grafts.exists() or grafts.is_symlink():
        raise rejected('Checkout contains legacy Git grafts; remove info/grafts or use a clean checkout.',
                       'workspace_failed', location='workspace')


def _checkout(repo: Any) -> Path:
    """The template's repo when it is the top folder of a local Git checkout."""
    if not (isinstance(repo, str) and repo.startswith("/")):
        raise rejected("a worktree template names an absolute local Git checkout", "workspace_repo", location="repo")
    path = Path(repo)
    if not path.is_dir():
        raise rejected(f"{repo} is not a folder on this server", "workspace_repo", location="repo")
    try:
        top = Path(_git(["rev-parse", "--show-toplevel"], path)).resolve()
    except ApiError:
        raise rejected(f"{repo} is not a Git checkout", "workspace_repo", location="repo") from None
    if top != path.resolve():
        raise rejected(f"{repo} is inside the checkout {top}: name its top folder", "workspace_repo", location="repo")
    reject_grafts(top)
    return top


def _common(path: Path) -> Path:
    return Path(_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], path)).resolve()


def _branch(m: dict[str, Any], task: dict[str, Any]) -> str:
    return f"waw-force/{_seg(m['id'])}/{_seg(task['id'])}"


def _check_base(path: Path, commit: str | None, ref: str = "HEAD") -> None:
    # No commits reachable from the frozen base may be missing from the task branch.
    if commit and _git(["rev-list", "--max-count=1", commit, "--not", ref], path):
        raise rejected(f"{ref} in {path} does not include the task's launch commit {commit}. "
                       "Check the task branch before retrying.", "workspace_failed", location="workspace")


def _verify(repo: Path, path: Path, branch: str, commit: str | None = None) -> None:
    """Read-only: `path` is a worktree of `repo` on `branch`."""
    try:
        ours = (path / ".git").exists() and _common(path) == _common(repo)
    except ApiError:
        ours = False
    if not ours:
        raise rejected(f"{path} exists and is not a worktree of {repo}", "workspace_failed", location="workspace")
    try:
        reject_grafts(path)
        head = run_git(['symbolic-ref', '-q', 'HEAD'], path).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise rejected(f"git symbolic-ref failed: {exc}", "workspace_failed", location="workspace") from None
    if head != f"refs/heads/{branch}":
        # switched or detached by someone: its contents are left as they are, nothing is checked out
        raise rejected(f"the task worktree {path} is {'detached' if not head else 'on ' + head[11:]}, not on "
                       f"{branch}: switch it back to {branch} or remove it", "workspace_failed",
                        location="workspace")
    _check_base(path, commit)


def _worktree(repo: Path, path: Path, branch: str, commit: str | None = None) -> None:
    with _GUARD:
        lock = _REPO_LOCKS.setdefault(str(repo), threading.Lock())
    with lock:
        if path.exists():
            _verify(repo, path, branch, commit)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        _git(["check-ref-format", "--branch", branch], repo)
        exists = run_git(['show-ref', '--verify', '--quiet', f'refs/heads/{branch}'], repo).returncode == 0
        if exists:
            _check_base(repo, commit, f"refs/heads/{branch}")
            _git(["worktree", "add", str(path), branch], repo)
        else:
            _git(["worktree", "add", "-b", branch, str(path), commit or "HEAD"], repo)


def _workspace_spec(m: dict, task: dict | None, attempt: dict) -> tuple[str, str | None, str | None]:
    """Use only the checkout and commit approved in the launch snapshot, including on retries."""
    if task is None:
        return "scratch", None, None
    if task.get("target"):
        pool = next(p for p in m["snapshot"]["force"]["pools"] if p["id"] == task["pool"])
        for target in pool.get("targets", []):
            if target["id"] == task["target"] and target.get("commit"):
                return "worktree", target["repo"], target["commit"]
        raise rejected("Missing frozen repository target for this task", "workspace_repo", location="target")
    template = _template(m, attempt["template"])
    return template.get("workspace", "scratch"), template.get("repo"), None


def workspace(ctx: Any, h: Any, m: dict[str, Any], task: dict[str, Any] | None, attempt: dict[str, Any],
              remote: bool = False) -> str:
    """The attempt's workspace folder, created (idempotent); '' for a run on a machine (its own folder there)."""
    mode, checkout, commit = _workspace_spec(m, task, attempt)
    if mode not in MODES:
        raise rejected(f"workspace is one of {', '.join(MODES)}", "workspace_mode", location="workspace")
    if remote:
        if mode != "scratch":
            raise rejected(f"{mode} workspaces run on this server only: this workflow is assigned to a machine, "
                           "use a scratch workspace or clear the assignment", "workspace_unsupported",
                           location="workspace")
        return ""
    root = _root(ctx, h, m["id"])
    if mode == "scratch":
        path = root / "scratch" / _seg(attempt["id"])
    elif mode == "shared":
        path = root / "shared"
    else:
        repo = _checkout(checkout)
        path = root / "worktrees" / _wt_name(task, repo)
        _worktree(repo, path, _branch(m, task), commit)
        return str(path)
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def _wt_name(task: dict[str, Any], repo: Path) -> str:
    return f"{_seg(task['id'])}-{_key(str(repo))[:8]}"


def validate_reserved(m: dict[str, Any], task: dict[str, Any] | None, attempt: dict[str, Any]) -> None:
    """Check, without changing anything, that a reserved attempt's recorded workspace still fits it before its run
    starts: the folder exists and, for a worktree, is still a worktree of the template's checkout on the task's
    branch. A run on a machine (no recorded folder) has nothing to check."""
    ws = attempt.get("workspace")
    if not ws:
        return
    path = Path(ws)
    if not path.is_dir():
        raise rejected(f"the task force workspace {ws} is gone", "workspace_unavailable", location="workspace")
    mode, checkout, commit = _workspace_spec(m, task, attempt)
    if mode != "worktree":
        return
    repo = _checkout(checkout)
    if path.name != _wt_name(task, repo):
        raise rejected(f"{ws} is not the worktree of task {task['id']} in {repo}", "workspace_failed",
                       location="workspace")
    _verify(repo, path, _branch(m, task), commit)
    if m.get('engineering') and task['id'] == 'verify':
        from ..engineering_force import validate_qa
        validate_qa(m, path, attempt)


# ---------------------------------------------------------------------------------------------------- dispatch
def check_engineering_dispatch(h, root):
    """Also covers turns resumed directly by the engine, including non-CLI providers."""
    from . import force_runtime
    from ..workflows.engine import Fail

    row = h.session.read(lambda db: db.execute(
        'SELECT d.workspace,m.project_id,d.mission_id,d.attempt_id FROM force_dispatch d '
        'JOIN force_mission m USING(mission_id) WHERE d.run_id=? AND json_type(m.body,\'$.engineering\') IS NOT NULL',
        (root,)).fetchone())
    if not row:
        return
    try:
        m, task, attempt = h.session.read(force_runtime._current, *row[1:])
        if task and task['id'] == 'implement':
            reject_grafts(Path(row[0]))
        if task and task['id'] == 'verify':
            from ..engineering_force import validate_qa
            observed = validate_qa(m, Path(row[0]), attempt)

            def record(db):
                cur, _, a = force_runtime._current(db, *row[1:])
                a['observedHead'] = observed
                force_runtime._store(db, cur)
            h.session.write(record)
    except ApiError as exc:
        raise Fail('workspace_unavailable', exc.message, 'blocked') from None


def dispatched(h: Any, mid: str, aid: str) -> dict[str, str] | None:
    row = h.session.read(lambda db: db.execute(
        "SELECT run_id, workspace FROM force_dispatch WHERE attempt_id=? AND mission_id=?", (aid, mid)).fetchone())
    return {"run": row[0], "workspace": row[1]} if row else None


def cwd_of(h: Any, run_id: str) -> str | None:
    """The workspace of the force attempt whose root run is `run_id` (None: not a force run, or one on a machine).
    A recorded folder that is gone fails the call: nothing falls back to another folder."""
    import sqlite3
    from ..workflows.engine import Fail
    from . import force_runtime

    try:
        row = h.session.read(lambda db: db.execute(
            "SELECT d.workspace,m.project_id,d.mission_id,d.attempt_id FROM force_dispatch d "
            "LEFT JOIN force_mission m USING(mission_id) WHERE d.run_id=?", (run_id,)).fetchone())
    except sqlite3.OperationalError as exc:
        if "no such table: force_dispatch" in str(exc):  # a store before schema 13
            return None
        raise
    if row is None or not row[0]:
        return None
    if not Path(row[0]).is_dir():
        raise Fail("workspace_unavailable", f"the task force workspace {row[0]} is gone", "blocked")
    # A workflow may wait between CLI turns. Check the recorded task branch again before resuming.
    if Path(row[0]).parent.name == "worktrees":
        try:
            m, task, attempt = h.session.read(force_runtime._current, *row[1:])
            validate_reserved(m, task, {**attempt, "workspace": row[0]})
        except ApiError as exc:
            raise Fail("workspace_unavailable", exc.message, "blocked") from None
    return row[0]


def writable_roots(cwd: Path) -> list[Path]:
    """The folders an Agent that edits files may change in the attempt's workspace `cwd`: the workspace itself and,
    for a Git worktree, the repository's common Git folder (a commit there writes its objects, refs and index)."""
    roots = [cwd]
    if (cwd / ".git").is_file():
        try:
            roots.append(_common(cwd))
        except ApiError:
            pass
    return roots


def _inputs(h: Any, project: str, mid: str, aid: str, values: dict[str, str]) -> dict[str, str]:
    def freeze(db):
        return {port: service.freeze_input(db, service.OWNER, {
            "project": project, "port": port, "type": "Text", "value": value, "origin": "input",
            "requestId": "force-in-" + _key(mid, aid, port, value)[:40]})["inputVersion"]
            for port, value in values.items()}
    return h.session.write(freeze)


def _note(mode: str, path: str) -> str:
    if not path:
        return "Workspace: the run's own folder on its machine (a scratch folder)."
    return {"scratch": f"Workspace: {path} (an empty scratch folder of this attempt only).",
            "shared": f"Workspace: {path} (shared with the mission's other shared-workspace attempts).",
            "worktree": f"Workspace: {path} (a Git worktree of this task, on its own branch)."}[mode]


def launch(ctx: Any, h: Any, m: dict[str, Any], task: dict[str, Any] | None, attempt: dict[str, Any]) -> dict[str, str]:
    """Reserve the attempt's run; the mission driver starts it. A replay returns the same run and workspace."""
    mid, aid = m["id"], attempt["id"]
    done = dispatched(h, mid, aid)
    if done is not None:
        return done
    tpl = _template(m, attempt["template"])
    revision, project = tpl["workflow"], m["project"]
    resources = force_resource_context.for_attempt(m, task, attempt)
    named = force_resource_context.machine_of(resources)
    mode, _, _ = _workspace_spec(m, task, attempt)
    if named is not None and mode != "scratch":
        raise rejected(f"a machine resource runs this worker on {named}: only a scratch workspace is possible there",
                       "workspace_unsupported", location="resources")
    on = h.session.read(lambda db: machine.for_launch(db, ctx, revision, {}, resource=named))
    ws = workspace(ctx, h, m, task, attempt, remote=on is not None)
    prompt = attempt.get("prompt") if task is None else _work_prompt(m, task, attempt)
    if not (isinstance(prompt, str) and prompt.strip()):
        raise rejected("the attempt has no prompt", "empty_prompt", location="prompt")
    extra = force_resource_context.context(h, project, resources)
    if extra:
        if task is not None:
            from . import force_manager
            if force_manager.structured(m):
                extra = force_manager.inert(extra)
        prompt = f"{prompt}\n\n{extra}"
    ports = _ports(h, project, revision)
    if not ports:
        raise rejected("the workflow takes no Text task input", "workflow_inputs", location="workflow")
    note = _note(mode, ws)
    values = {ports[0]: prompt, "evidence": note} if "evidence" in ports[1:] else {ports[0]: f"{prompt}\n\n{note}"}
    inputs = _inputs(h, project, mid, aid, values)
    budget = min(int(m["snapshot"]["force"].get("budget") or service.DEFAULT_BUDGET), service.MAX_BUDGET)
    res = runs.launch(h, service.OWNER, {"project": project, "revision": revision, "inputs": inputs, "budget": budget,
                                         "requestId": "force-run-" + _key(mid, aid)[:40]}, on, force=(aid, mid, ws))
    return {"run": res["run"], "workspace": ws}


MAX_FAILED_TEXT = 3000  # characters of a failed run's text answer kept in the attempt's error


def _answer(r: dict[str, Any]) -> str | None:
    """The text answer a run's End returned (a document End's text), None for none."""
    text = ((r.get("outputs") or {}).get("outputs") or {}).get("text")
    if isinstance(text, dict) and "mediaType" in text and "text" in text:
        from .impls.core import document_answer
        text = document_answer(text)
    return text if isinstance(text, str) and text.strip() else None


def _why(r: dict[str, Any]) -> str:
    """Why an ended run ended as it did: the message its failure record keeps (the step and its error, such as
    `Engineer: the attempt took 187 s (limit 60 s) (after 2 retries)`), else its error code, exit reason or status."""
    message = (r.get("outputs") or {}).get("error") if isinstance(r.get("outputs"), dict) else None
    if isinstance(message, str) and message.strip():
        return message
    return r.get("error") or r.get("exitReason") or r["status"]


def outcome(h: Any, rid: str) -> dict[str, str]:
    """The attempt status of run `rid`: completed with its text, failed or cancelled with why, waiting, or running."""
    r = runs.get_run(h, service.OWNER, rid)
    status = r.get("status")
    text = _answer(r)
    if status == "completed":
        if text:
            return {"status": "completed", "output": text}
        return {"status": "failed", "error": "the workflow returned no text answer"}
    if status == "cancelled" or (status in runs.TERMINAL and r.get("exitReason") == "cancelled"):
        return {"status": "cancelled", "error": "the run was cancelled"}
    if status in runs.TERMINAL:
        # a Text Loop End that ends partial still returns its text (the last report and its open review comments,
        # say): the error carries it to the retry, the rework stage or the manager
        error = f"the run ended {status}: {_why(r)}" + (f"\n\n{text[:MAX_FAILED_TEXT]}" if text else "")
        return {"status": "failed", "error": error}
    if status == "waiting":
        return {"status": "waiting"}
    return {"status": "running"}
