"""Agent review of several pull requests at once (Reviews → select PRs → Agent review).

Each selected PR gets exactly what the PR tab's **Agent review** button starts: its copy is loaded (from the local
cache when there is one, so a batch costs little GitHub quota), the discussion document `.waw-github/<o>/<r>/<n>.md`
is opened in the repository's wiki and a whole-document `pr_review` thread is created — with the review learning
lessons, the waw-review block and the suggestions it becomes when the PR is opened. A repository without a wiki gets
the wiki the request came from (the same as choosing it in one of its PR tabs).

At most CONCURRENCY reviews run at the same time; the rest wait in order. A worker keeps its slot until the review's
job has finished (or JOB_SLOT_SECONDS passed, e.g. a job waiting for a permission answer: it goes on, the slot is
freed). The queue is in memory: a restart drops PRs not started yet (started ones are agent runs like any other).

The agent's root-cause analyses of issues (Reviews → Issues, issue_watch.py) wait in the same queue (kind "issue";
their keys cannot collide with a PR's: a repository's PRs and issues share their numbers). Each writes the issue's
copy, opens `.waw-github/<o>/<r>/issue-<n>.md` and creates a read-only whole-document thread (not a pr_review).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import gh_limits, review_agents
from .errors import ApiError
from .github_hub import require_owner_mutating
from .agent_prefs import AgentConfig

log = logging.getLogger("waw.batch_review")

router = APIRouter()

CONCURRENCY = 2            # agent reviews running at the same time
MAX_PRS = 50               # PRs per request
JOB_SLOT_SECONDS = 1800.0  # a review keeps its slot at most this long
POLL_SECONDS = 2.0
DEFAULT_QUESTION = ("Review this pull request: correctness, performance, tests, API and design. "
                    "Comment on the specific lines that need attention.")
_TERMINAL = {"completed", "failed", "cancelled", "interrupted"}

_queue: list[str] = []                    # PR keys ("owner/repo#n", lower case) waiting, in order
_items: dict[str, dict[str, Any]] = {}    # key → {owner, repo, number, question, workspace_id, login, auto, kind, agent_config}
_configs: dict[str, dict[str, Any]] = {}  # key → the agent chosen for it (queued / running; empty: the review defaults)
_running: dict[str, str] = {}             # key → "preparing" | "reviewing"
_failed: dict[str, dict[str, Any]] = {}   # key → {error, at}; cleared when the PR is queued again
_auto: dict[str, str] = {}                # key → "new" | "changed" | "issue": queued / running as an automatic review / analysis
_kinds: dict[str, str] = {}               # key → "issue": an issue's analysis (queued / running / failed)
_workers: list[asyncio.Task] = []
_state: dict[str, Any] = {"started": 0, "finished": 0}


def reset() -> None:
    for w in _workers:
        try:
            w.cancel()
        except RuntimeError:  # its event loop is gone (tests)
            pass
    _workers.clear()
    _queue.clear()
    _items.clear()
    _running.clear()
    _failed.clear()
    _auto.clear()
    _kinds.clear()
    _configs.clear()
    _state.update(started=0, finished=0)


def pr_key(repo: str, number: int) -> str:
    return f"{repo}#{number}".lower()


def status() -> dict[str, Any]:
    """For the Reviews list: what waits, what runs, what failed (with why)."""
    return {"queued": list(_queue), "running": dict(_running), "failed": dict(_failed), "auto": dict(_auto), "issues": dict(_kinds),
            "agent_configs": {k: dict(v) for k, v in _configs.items() if v}, "concurrency": CONCURRENCY,
            "max_prs": MAX_PRS, **_state}


class BatchPr(BaseModel):
    repo: str = Field(max_length=200)  # owner/name
    number: int = Field(ge=1)


class BatchReviewIn(BaseModel):
    prs: list[BatchPr] = Field(min_length=1, max_length=MAX_PRS)
    question: str | None = Field(None, max_length=20000)
    # wiki for repositories that have none yet; default: the wiki of this request (X-Workspace)
    workspace_id: str | None = None
    agent_config: AgentConfig | None = None  # the agent for these reviews (empty: the review defaults)


class BatchCancelIn(BaseModel):
    prs: list[BatchPr] | None = None  # none: every PR still waiting


@router.post("/github/batch-review", status_code=202)
async def start_batch_review(body: BatchReviewIn, auth: tuple[Any, str] = Depends(require_owner_mutating)):
    """Queue an agent review for each PR. Returns which were queued and which were skipped (and why)."""
    from .github_hub import NAME, agent_review_states

    ctx, login = auth
    wiki = body.workspace_id or ctx.workspace_id or None
    if wiki and ctx.workspaces is not None and wiki not in ctx.workspaces.runtimes:
        raise ApiError(400, "WORKSPACE_NOT_OPEN", "choose a folder that is open in this window")
    question = (body.question or "").strip() or DEFAULT_QUESTION
    action = review_agents.clean(body.agent_config)
    effective = review_agents.resolve(ctx, "review", project=wiki, action=action)
    active = agent_review_states(ctx)
    per_pr: dict[str, dict[str, Any]] = {}  # a PR whose repository keeps its discussions in another wiki: its preferences
    queued: list[str] = []
    skipped: list[dict[str, str]] = []
    seen: set[str] = set()
    for p in body.prs:
        parts = p.repo.split("/")
        if len(parts) != 2 or not NAME.match(parts[0]) or not NAME.match(parts[1]):
            raise ApiError(400, "INVALID_REPO", f"invalid repository name: {p.repo}")
        key = pr_key(p.repo, p.number)
        if key in seen:
            continue
        seen.add(key)
        why = add(parts[0], parts[1], p.number, question=question, workspace_id=wiki, login=login, active=active, agent_config=action)
        if why:
            skipped.append({"pr": key, "reason": why})
        else:
            queued.append(key)
            target = target_wiki(ctx, p.repo, wiki)
            if target and target != wiki:
                per_pr[key] = review_agents.resolve(ctx, "review", project=target, action=action)
    start_workers(ctx)
    return {"queued": queued, "skipped": skipped, "agent_config": effective, "agent_configs": per_pr, "status": status()}


def target_wiki(ctx: Any, repo: str, given: str | None) -> str | None:
    """The wiki a review (an analysis) of `repo` runs in, as start_review picks it: the repository's agent wiki when
    it is open, else the one given (the request's). Its preferences (the project layer) are the run's."""
    from .github_hub import repo_wiki

    wiki = repo_wiki(ctx, repo.lower())
    if wiki and ctx.workspaces is not None and wiki in ctx.workspaces.runtimes:
        return wiki
    return given or None


class SingleReviewIn(BaseModel):
    question: str | None = Field(None, max_length=20000)
    workspace_id: str | None = None  # wiki for a repository that has none yet (default: this request's)
    agent_config: AgentConfig | None = None  # the agent for this review (empty: the review defaults)


@router.post("/github/pr/{owner}/{repo}/{number}/agent-review", status_code=202)
async def start_single_review(owner: str, repo: str, number: int, body: SingleReviewIn,
                              auth: tuple[Any, str] = Depends(require_owner_mutating)):
    """The PR tab's **Agent review** with the agent you chose: starts at once (not through the queue)."""
    from .github_hub import _check_names, agent_review_states

    ctx, login = auth
    _check_names(owner, repo)
    wiki = body.workspace_id or ctx.workspace_id or None
    if wiki and ctx.workspaces is not None and wiki not in ctx.workspaces.runtimes:
        raise ApiError(400, "WORKSPACE_NOT_OPEN", "choose a folder that is open in this window")
    key = pr_key(f"{owner}/{repo}", number)
    if key in _running or key in _items or (agent_review_states(ctx).get(key) or {}).get("state") == "running":
        raise ApiError(409, "ALREADY_REVIEWING", "the agent is already reviewing it")
    action = review_agents.clean(body.agent_config)
    effective = review_agents.resolve(ctx, "review", project=target_wiki(ctx, f"{owner}/{repo}", wiki), action=action)
    item = {"owner": owner, "repo": repo, "number": number, "question": (body.question or "").strip() or DEFAULT_QUESTION,
            "workspace_id": wiki, "login": login, "auto": None, "kind": "pr", "agent_config": action}
    # reserved until start_review has registered the review: a second start meanwhile (another tab, a batch, an
    # automatic review) sees it running instead of starting the same review again
    _running[key] = "preparing"
    try:
        job_id = await start_review(ctx, item)
    finally:
        _running.pop(key, None)
    return {"job_id": job_id, "agent_config": review_agents.job_config(ctx, job_id) or effective}


def add(owner: str, repo: str, number: int, *, question: str, workspace_id: str | None, login: str,
        active: dict[str, dict[str, Any]], auto: str | None = None, kind: str = "pr",
        agent_config: dict[str, Any] | None = None) -> str | None:
    """Queue one PR's review (auto: why an automatic review queues it; kind "issue": an issue's root-cause
    analysis; agent_config: the agent chosen for it, empty: the review defaults); → why it was not queued, or None."""
    key = pr_key(f"{owner}/{repo}", number)
    if key in _running or key in _items:
        return "already queued"
    if (active.get(key) or {}).get("state") == "running":
        return "the agent is already analyzing it" if kind == "issue" else "the agent is already reviewing it"
    _failed.pop(key, None)
    _items[key] = {"owner": owner, "repo": repo, "number": number, "question": question, "workspace_id": workspace_id, "login": login,
                   "auto": auto, "kind": kind, "agent_config": review_agents.clean(agent_config)}
    _configs[key] = _items[key]["agent_config"]
    _queue.append(key)
    if auto:
        _auto[key] = auto
    if kind == "issue":
        _kinds[key] = kind
    else:
        _kinds.pop(key, None)
    return None


@router.post("/github/batch-review/cancel")
async def cancel_batch_review(body: BatchCancelIn, auth: tuple[Any, str] = Depends(require_owner_mutating)):
    """Take PRs that have not started yet off the queue (running reviews go on; stop them in their discussion)."""
    keys = None if body.prs is None else {pr_key(p.repo, p.number) for p in body.prs}
    removed = [k for k in _queue if keys is None or k in keys]
    for k in removed:
        _queue.remove(k)
        _items.pop(k, None)
        _auto.pop(k, None)
        _kinds.pop(k, None)
        _configs.pop(k, None)
    return {"removed": removed, "status": status()}


def start_workers(ctx: Any) -> None:
    _workers[:] = [w for w in _workers if not w.done()]
    while _queue and len(_workers) < CONCURRENCY:
        _workers.append(asyncio.get_running_loop().create_task(_worker(ctx)))


async def _worker(ctx: Any) -> None:
    while _queue:
        key = _queue.pop(0)
        item = _items.pop(key, None)
        if item is None:
            continue
        _running[key] = "preparing"
        _state["started"] += 1
        try:
            if item.get("auto"):  # nobody waits for it: GitHub calls at background priority
                with gh_limits.priority(gh_limits.BACKGROUND), gh_limits.operation("auto-issue" if item.get("kind") == "issue" else "auto-review"):
                    job_id = await start_review(ctx, item)
            else:
                job_id = await start_review(ctx, item)
            _running[key] = "reviewing"
            await _wait_job(ctx, job_id)
        except Exception as exc:  # noqa: BLE001 - reported per PR in the list
            msg = str(getattr(exc, "message", None) or exc)[:300]
            log.warning("batch agent review of %s failed: %s", key, msg)
            _failed[key] = {"error": msg, "code": getattr(exc, "code", None), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        finally:
            _running.pop(key, None)
            _auto.pop(key, None)
            _configs.pop(key, None)
            if key not in _failed:
                _kinds.pop(key, None)
            _state["finished"] += 1


async def start_review(ctx: Any, item: dict[str, Any]) -> str:
    """Load the PR's copy, open its discussion document in the repository's wiki, start the review. → job id.
    (An issue: its copy, its discussion document and a read-only root-cause analysis.)"""
    from .annotations import ThreadCreateIn, ThreadService
    from .github_hub import _hooks, fetch_issue, get_pull_request, repo_wiki, write_issue_snapshot
    from .models import GithubRepoWiki

    owner, repo, number = item["owner"], item["repo"], item["number"]
    full = f"{owner}/{repo}".lower()
    issue = item.get("kind") == "issue"
    if issue:
        from . import github_cache as gc

        found = await asyncio.to_thread(fetch_issue, _hooks(ctx)[0], owner, repo, number)
        await asyncio.to_thread(gc.put, ctx, f"{full}#{number}", "issue", found)
        data = {"doc_path": write_issue_snapshot(ctx, owner, repo, number, found)}
    else:
        data = await get_pull_request(owner, repo, number, refresh=False, cached=True, auth=(ctx, item["login"]))
    if ctx.workspaces is None:
        raise ApiError(400, "NO_REPO_WIKI", "no wiki folder is open")
    wiki = repo_wiki(ctx, full)
    if not wiki or wiki not in ctx.workspaces.runtimes:
        wiki = item.get("workspace_id")
        if not wiki or wiki not in ctx.workspaces.runtimes:
            raise ApiError(400, "NO_REPO_WIKI", f"choose the agent wiki for {full} first (in one of its PR or issue tabs)")
        with ctx.db.write() as s:  # the same as choosing it in the PR tab
            row = s.get(GithubRepoWiki, full)
            if row is None:
                s.add(GithubRepoWiki(repo=full, workspace_id=wiki))
            else:
                row.workspace_id = wiki
    rt = ctx.workspaces.runtimes[wiki]
    sctx = replace(ctx, documents=rt.docs, locks=rt.locks, watcher=rt.watcher, workspace_id=rt.id, workspace_root=rt.root)
    opened = rt.docs.open_document(data["doc_path"])
    r = await ThreadService(sctx).create_thread(opened["document_id"], ThreadCreateIn(
        version_sha256=opened["sha256"], question=item["question"], whole_document=True, pr_review=not issue,
        session_id="new",  # its own session: a review's one-off agent never becomes the document's (the next review's)
        **agent_fields(item.get("agent_config"))))
    if issue:
        from . import issue_watch

        issue_watch.register_analysis(ctx, f"{full}#{number}", job_id=r["job_id"], thread_id=r["thread_id"], workspace_id=rt.id,
                                      doc_path=data["doc_path"], auto=bool(item.get("auto")), updated_at=found.get("updated_at"))
    return r["job_id"]


def agent_fields(action: dict[str, Any] | None) -> dict[str, Any]:
    """The ThreadCreateIn fields of the agent chosen for a review (an analysis): the discussion resolves it over the
    preferences of its feature ("review" for a PR's review, "root_cause" for an issue's analysis)."""
    action = review_agents.clean(action)
    return {"agent_config": action} if action else {}


async def _wait_job(ctx: Any, job_id: str) -> None:
    from .models import Job

    end = time.monotonic() + JOB_SLOT_SECONDS
    while time.monotonic() < end:
        with ctx.db.read() as s:
            job = s.get(Job, job_id)
            st = job.status if job else "failed"
            err = job.error_message if job else None
        if st in _TERMINAL:
            if st != "completed":
                raise ApiError(500, "AGENT_REVIEW_FAILED", err or f"the agent review {st}")
            return
        await asyncio.sleep(POLL_SECONDS)
