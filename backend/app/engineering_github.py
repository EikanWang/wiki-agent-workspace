"""Engineering: the GitHub side of an engineering item (issue in, verified commit out as a pull request, merge).

Everything goes through the server user's own `gh` login (under the rate limiter, `gh_limits`) and the user's Git
checkout of the repository. Writes are scoped and idempotent:

* Git pushes go only to the checkout's remote whose fetch *and* push URL point at `repo["slug"]` on GitHub, only to
  the item's own branch, with `--force-with-lease` against the head just read; a branch someone else owns is never
  overwritten.
* Each PR carries a hidden marker with the item id. Before any write the adapter reads what GitHub shows (the branch
  head, every PR of the branch in any state, the merge state) and continues from there instead of replaying; an
  answer that leaves the outcome unclear and cannot be reconciled fails closed (ApiError GH_UNCERTAIN / ENG_GH_*).
* `merge` merges only the verified head (`--match-head-commit`) with passing CI and no open change requests, and
  never bypasses branch protections (no `--admin`).

See docs/ENGINEERING_GITHUB.md.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from . import gh_limits
from .errors import ApiError

MARKER = "<!-- waw-engineering-item: {id} -->"
PER_PAGE = 100
MAX_PAGES = 1000  # a guard against a runaway loop, not a truncation: exceeding it raises
MAX_BODY = 60000  # GitHub's limit for a PR body is 65536 characters
GIT_TIMEOUT = 300

_SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}
_PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}

THREADS_QUERY = """
query EngineeringThreads($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100) {
        nodes { isResolved isOutdated path line comments(first: 20) { nodes { author { login } body } } }
      }
    }
  }
}
"""

PR_FIELDS = ("number,url,state,isDraft,title,body,headRefName,baseRefName,headRefOid,isCrossRepository,mergeable,"
             "mergeStateStatus,reviewDecision,latestReviews,statusCheckRollup,comments,commits,autoMergeRequest")
LIST_FIELDS = "number,url,state,isDraft,title,body,headRefName,baseRefName,headRefOid,isCrossRepository"


class EngineeringGitHubError(ApiError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None, status: int = 409):
        super().__init__(status, code, message, details)


# ---------------------------------------------------------------------- inputs

def _repo(repo: dict[str, Any]) -> dict[str, Any]:
    slug = str(repo.get("slug") or "")
    if not _SLUG.match(slug) or ".." in slug:
        raise EngineeringGitHubError("ENG_GH_INPUT", f"repository slug {slug!r} is not owner/name", status=400)
    path = Path(str(repo.get("path") or "")).expanduser()
    if not repo.get("path") or not path.is_dir():
        raise EngineeringGitHubError("ENG_GH_INPUT", f"the local checkout {str(path)!r} does not exist", status=400)
    base = str(repo.get("base") or "")
    if not base or base.startswith("-"):
        raise EngineeringGitHubError("ENG_GH_INPUT", "the repository has no base branch", status=400)
    return {**repo, "slug": slug, "path": str(path), "base": base, "host": str(repo.get("host") or "github.com").lower()}


def _item(item: dict[str, Any], *, commit: bool = True) -> dict[str, Any]:
    if item.get("id") in (None, ""):
        raise EngineeringGitHubError("ENG_GH_INPUT", "the item has no id", status=400)
    branch = str(item.get("branch") or "")
    if not branch or branch.startswith("-") or not re.match(r"^[A-Za-z0-9._/-]+$", branch):
        raise EngineeringGitHubError("ENG_GH_INPUT", f"branch name {branch!r} is not allowed", status=400)
    out = {**item, "id": str(item["id"]), "branch": branch}
    for k in ("commit", "base_sha"):
        v = str(item.get(k) or "").lower()
        if commit and not _SHA.match(v):
            raise EngineeringGitHubError("ENG_GH_INPUT", f"item {k} must be a full commit SHA", status=400)
        out[k] = v
    n = item.get("pr_number")
    out["pr_number"] = int(n) if n not in (None, "") else None
    return out


def marker(item_id: str) -> str:
    return MARKER.format(id=re.sub(r"[^A-Za-z0-9._:-]", "_", str(item_id)))


# ---------------------------------------------------------------------- Git and gh

async def _git(cwd: str, *args: str, check: bool = True, env: dict[str, str] | None = None,
               timeout: float = GIT_TIMEOUT) -> tuple[int, str, str]:
    e = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", **(env or {})}
    p = await asyncio.create_subprocess_exec("git", *args, cwd=cwd, env=e, stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        raise EngineeringGitHubError("ENG_GIT_TIMEOUT", f"git {args[0]} did not finish in {timeout:.0f} s", status=504)
    rc, o, er = p.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    if check and rc != 0:
        raise EngineeringGitHubError("ENG_GIT_FAILED", f"git {args[0]} failed: {er.strip()[-300:]}", status=502)
    return rc, o, er


async def _gh(args: list[str], *, mutation: bool = False, reconcile: Callable[[], Any] | None = None) -> str:
    res = await gh_limits.run_gh_async(args, timeout=120, mutation=mutation, reconcile=reconcile, dedupe=not mutation)
    gh_limits.raise_for(res, f"gh {' '.join(args[:2])}")
    return res.out


async def _api(path: str) -> Any:
    return json.loads(await _gh(["api", path]) or "null")


def _url_slug(url: str, host: str) -> str | None:
    """owner/name of a GitHub remote URL on `host` (https, ssh, scp-like), else None."""
    u = url.strip()
    m = (re.match(r"^(?:https?|ssh|git)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.+?)/?$", u)
         or re.match(r"^(?:[^@/]+@)?([^/:]+):(?!/)(.+?)/?$", u))
    if not m or m[1].lower() != host:
        return None
    path = m[2][:-4] if m[2].endswith(".git") else m[2]
    return path.lower() if _SLUG.match(path) else None


async def scoped_remote(repo: dict[str, Any]) -> str:
    """The checkout's remote for repo["slug"]: its configured fetch and push URLs must all point at it."""
    r = _repo(repo)
    _, out, _ = await _git(r["path"], "remote")
    hits = []
    for name in out.split():
        _, urls, _ = await _git(r["path"], "config", "--get-all", f"remote.{name}.url", check=False)
        _, push, _ = await _git(r["path"], "config", "--get-all", f"remote.{name}.pushurl", check=False)
        listed = [u.strip() for u in (urls + "\n" + push).split("\n") if u.strip()]
        if listed and all(_url_slug(u, r["host"]) == r["slug"].lower() for u in listed):
            hits.append(name)
    if not hits:
        raise EngineeringGitHubError("ENG_GH_REMOTE", f"no remote of {r['path']} points at {r['host']}/{r['slug']}")
    return "origin" if "origin" in hits else hits[0]


async def _remote_head(r: dict[str, Any], remote: str, branch: str) -> str | None:
    _, out, _ = await _git(r["path"], "ls-remote", "--heads", remote, f"refs/heads/{branch}")
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.strip() == f"refs/heads/{branch}":
            return sha.strip()
    return None


async def _is_ancestor(path: str, a: str, b: str) -> bool:
    rc, _, _ = await _git(path, "merge-base", "--is-ancestor", a, b, check=False)
    return rc == 0


async def _verify_commit(r: dict[str, Any], it: dict[str, Any]) -> None:
    for k in ("commit", "base_sha"):
        rc, _, _ = await _git(r["path"], "cat-file", "-e", f"{it[k]}^{{commit}}", check=False)
        if rc != 0:
            raise EngineeringGitHubError("ENG_GH_COMMIT", f"{k} {it[k][:12]} is not a commit of {r['path']}")
    if it["commit"] == it["base_sha"] or not await _is_ancestor(r["path"], it["base_sha"], it["commit"]):
        raise EngineeringGitHubError("ENG_GH_COMMIT", f"commit {it['commit'][:12]} is not built on base {it['base_sha'][:12]}")
    if it["branch"] == r["base"]:
        raise EngineeringGitHubError("ENG_GH_INPUT", "the item branch is the base branch", status=400)


# ---------------------------------------------------------------------- issues

def _format_comment(c: dict[str, Any]) -> str:
    who = ((c.get("user") or {}).get("login")) or "ghost"
    return f"**Comment by @{who}** ({c.get('created_at') or ''}):\n\n{(c.get('body') or '').strip()}"


async def _pages(path: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    sep = "&" if "?" in path else "?"
    for page in range(1, MAX_PAGES + 1):
        batch = await _api(f"{path}{sep}per_page={PER_PAGE}&page={page}")
        if not isinstance(batch, list):
            raise EngineeringGitHubError("ENG_GH_ANSWER", f"GitHub answered {path} with no list", status=502)
        out += batch
        if len(batch) < PER_PAGE:
            return out
    raise EngineeringGitHubError("ENG_GH_TOO_MANY", f"{path} has more than {MAX_PAGES * PER_PAGE} entries", status=502)


async def sync_issues(repo: dict[str, Any]) -> list[dict[str, Any]]:
    """All open issues of the repository (not pull requests), oldest first, comments appended to the body."""
    r = _repo(repo)
    seen: dict[int, dict[str, Any]] = {}
    for i in await _pages(f"repos/{r['slug']}/issues?state=open&sort=created&direction=asc"):
        if i.get("pull_request") is not None or not isinstance(i.get("number"), int):
            continue
        seen.setdefault(i["number"], i)  # (an issue moving between pages during the read comes twice)
    out = []
    for n, i in seen.items():
        body = (i.get("body") or "").strip()
        if i.get("comments"):
            comments = await _pages(f"repos/{r['slug']}/issues/{n}/comments")
            body = "\n\n---\n\n".join([body, *(_format_comment(c) for c in comments)]).strip()
        out.append({"number": n, "title": i.get("title") or "", "body": body,
                    "labels": [lb["name"] if isinstance(lb, dict) else str(lb) for lb in i.get("labels") or []],
                    "url": i.get("html_url") or f"https://{r['host']}/{r['slug']}/issues/{n}"})
    return out


# ---------------------------------------------------------------------- PR lookup

def _ours(pr: dict[str, Any], it: dict[str, Any]) -> bool:
    return marker(it["id"]) in (pr.get("body") or "") and not pr.get("isCrossRepository")


def _list_sync(r: dict[str, Any], branch: str) -> list[dict[str, Any]]:
    res = gh_limits.run_gh(["pr", "list", "--repo", r["slug"], "--head", branch, "--state", "all", "--limit", "100",
                            "--json", LIST_FIELDS], timeout=120)
    gh_limits.raise_for(res, "gh pr list")
    return json.loads(res.out or "[]")


async def _view(r: dict[str, Any], number: int, fields: str = PR_FIELDS) -> dict[str, Any]:
    return json.loads(await _gh(["pr", "view", str(number), "--repo", r["slug"], "--json", fields]))


async def _find(r: dict[str, Any], it: dict[str, Any]) -> list[dict[str, Any]]:
    """This item's PRs (marker, same repository, its branch), newest first; a given pr_number must be one of them."""
    if it["pr_number"]:
        pr = await _view(r, it["pr_number"], LIST_FIELDS)
        if not _ours(pr, it) or pr.get("headRefName") != it["branch"]:
            raise EngineeringGitHubError("ENG_GH_NOT_OURS", f"PR #{it['pr_number']} is not this item's pull request")
        return [pr]
    prs = await asyncio.to_thread(_list_sync, r, it["branch"])
    return sorted([p for p in prs if _ours(p, it) and p.get("headRefName") == it["branch"]],
                  key=lambda p: -int(p["number"]))


def _pick(prs: list[dict[str, Any]], it: dict[str, Any]) -> dict[str, Any] | None:
    """The PR this item continues with: the open one; else a merged / closed one (the caller decides). Two open PRs
    with the same marker cannot be told apart: fail closed."""
    open_ = [p for p in prs if p.get("state") == "OPEN"]
    if len(open_) > 1:
        raise EngineeringGitHubError("ENG_GH_AMBIGUOUS", f"{len(open_)} open PRs carry item {it['id']}: "
                                     + ", ".join(f"#{p['number']}" for p in open_))
    return open_[0] if open_ else (prs[0] if prs else None)


async def _require_pr(r: dict[str, Any], it: dict[str, Any]) -> dict[str, Any]:
    pr = _pick(await _find(r, it), it)
    if pr is None:
        raise EngineeringGitHubError("ENG_GH_NO_PR", f"item {it['id']} has no pull request on {r['slug']}", status=404)
    return pr


# ---------------------------------------------------------------------- publish

def _body(r: dict[str, Any], it: dict[str, Any]) -> str:
    ev = it.get("evidence")
    if ev not in (None, "", [], {}):
        ev = ev if isinstance(ev, str) else "```json\n" + json.dumps(ev, indent=2, default=str)[:20000] + "\n```"
    parts = [(it.get("body") or "").strip()]
    if it.get("number"):
        parts.append(f"Fixes #{int(it['number'])}")
    if ev:
        parts.append(f"## Verification\n\n{ev.strip()}")
    parts.append(f"Verified commit `{it['commit']}` on base `{r['base']}` at `{it['base_sha']}`.")
    tail = "\n\n" + marker(it["id"])
    text = "\n\n".join(p for p in parts if p)
    if len(text) + len(tail) > MAX_BODY:
        text = text[:MAX_BODY - len(tail) - 40] + "\n\n…(truncated)"
    return text + tail


async def _push(r: dict[str, Any], remote: str, it: dict[str, Any], owned: bool) -> bool:
    """Put the verified commit on the item branch; True if the remote branch moved. Fail closed: an unclear push is
    accepted only when the branch is seen at the commit afterwards."""
    head = await _remote_head(r, remote, it["branch"])
    if head == it["commit"]:
        return False
    if head and not owned:
        await _git(r["path"], "fetch", "--no-tags", "--no-write-fetch-head", remote, f"refs/heads/{it['branch']}", check=False)
        if not await _is_ancestor(r["path"], head, it["commit"]):
            raise EngineeringGitHubError("ENG_GH_BRANCH_TAKEN", f"branch {it['branch']} on {r['slug']} has other work "
                                         f"({head[:12]}) and no PR of this item; not overwriting it")
    rc, _, err = await _git(r["path"], "push", "--porcelain", f"--force-with-lease=refs/heads/{it['branch']}:{head or ''}",
                            remote, f"{it['commit']}:refs/heads/{it['branch']}", check=False)
    if rc != 0:
        if await _remote_head(r, remote, it["branch"]) == it["commit"]:
            return True
        raise EngineeringGitHubError("ENG_GH_PUSH", f"pushing {it['branch']} failed: {err.strip()[-300:]}", status=502)
    if await _remote_head(r, remote, it["branch"]) != it["commit"]:
        raise EngineeringGitHubError("ENG_GH_PUSH", f"{it['branch']} is not at {it['commit'][:12]} after the push", status=502)
    return True


async def _create(r: dict[str, Any], it: dict[str, Any], body: str) -> dict[str, Any]:
    def reconcile() -> str | None:
        hits = [p for p in _list_sync(r, it["branch"]) if _ours(p, it) and p.get("state") == "OPEN"]
        return hits[0]["url"] if len(hits) == 1 else None

    out = await _gh(["pr", "create", "--repo", r["slug"], "--draft", "--base", r["base"], "--head", it["branch"],
                     "--title", str(it.get("title") or it["branch"])[:250], "--body", body], mutation=True, reconcile=reconcile)
    url = (out.strip().splitlines() or [""])[-1].strip()
    m = re.search(r"/pull/(\d+)", url)
    if not m:
        raise EngineeringGitHubError("ENG_GH_ANSWER", f"gh pr create answered {url[:200]!r}", status=502)
    return {"number": int(m[1]), "url": url}


async def publish(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Create the item's draft PR from its verified commit, or bring the existing one to it (a revision: new head,
    title, body; back to draft). Safe to call again after any interruption."""
    r, it = _repo(repo), _item(item)
    await _verify_commit(r, it)
    remote = await scoped_remote(r)
    pr = _pick(await _find(r, it), it)
    if pr and pr["state"] == "MERGED":
        if pr.get("headRefOid") == it["commit"]:
            return {"pr_number": int(pr["number"]), "pr_url": pr["url"]}
        raise EngineeringGitHubError("ENG_GH_MERGED", f"PR #{pr['number']} was already merged at {str(pr.get('headRefOid'))[:12]}")
    if pr and pr["state"] == "CLOSED":
        raise EngineeringGitHubError("ENG_GH_CLOSED", f"PR #{pr['number']} of this item was closed on GitHub; reopen it "
                                     "there or close the item")
    moved = await _push(r, remote, it, owned=pr is not None)
    body = _body(r, it)
    if pr is None:
        made = await _create(r, it, body)
        return {"pr_number": made["number"], "pr_url": made["url"]}
    n = str(pr["number"])
    title = str(it.get("title") or it["branch"])[:250]
    edit = []
    if pr.get("title") != title:
        edit += ["--title", title]
    if (pr.get("body") or "").strip() != body.strip():
        edit += ["--body", body]
    if pr.get("baseRefName") != r["base"]:
        edit += ["--base", r["base"]]
    if edit:
        await _gh(["pr", "edit", n, "--repo", r["slug"], *edit], mutation=True)
    if moved and not pr.get("isDraft"):
        await _gh(["pr", "ready", n, "--repo", r["slug"], "--undo"], mutation=True,
                  reconcile=lambda: _state_sync(r, n, lambda v: v.get("isDraft")))
    return {"pr_number": int(pr["number"]), "pr_url": pr["url"]}


def _state_sync(r: dict[str, Any], number: str, ok: Callable[[dict[str, Any]], Any]) -> str | None:
    res = gh_limits.run_gh(["pr", "view", number, "--repo", r["slug"], "--json", "state,isDraft,mergedAt"], timeout=60)
    if res.rc != 0:
        return None
    v = json.loads(res.out or "{}")
    return "done" if ok(v) else None


# ---------------------------------------------------------------------- status

def _ci(rollup: list[dict[str, Any]]) -> str:
    if not rollup:
        return "unknown"
    states = []
    for c in rollup:
        if c.get("__typename") == "StatusContext" or "context" in c:
            s = str(c.get("state") or "").upper()
            states.append("pending" if s in ("PENDING", "EXPECTED", "") else "failed" if s in _FAILED else "passed")
        elif str(c.get("status") or "").upper() != "COMPLETED":
            states.append("pending")
        else:
            states.append("failed" if str(c.get("conclusion") or "").upper() in _FAILED else
                          "passed" if str(c.get("conclusion") or "").upper() in _PASSED else "pending")
    return "failed" if "failed" in states else "pending" if "pending" in states else "passed"


def _feedback(pr: dict[str, Any], threads: list[dict[str, Any]], it: dict[str, Any]) -> str:
    out: list[str] = []
    for rv in pr.get("latestReviews") or []:
        if rv.get("state") == "CHANGES_REQUESTED":
            who = (rv.get("author") or {}).get("login") or "reviewer"
            out.append(f"Changes requested by @{who}:\n{(rv.get('body') or '(no summary)').strip()}")
    for t in threads:
        if t.get("isResolved") or t.get("isOutdated"):
            continue
        cs = ((t.get("comments") or {}).get("nodes")) or []
        text = "\n".join(f"@{(c.get('author') or {}).get('login') or 'reviewer'}: {(c.get('body') or '').strip()}" for c in cs)
        out.append(f"Unresolved review thread on {t.get('path') or '?'}:{t.get('line') or '?'}:\n{text}")
    commits = pr.get("commits") or []
    since = str((commits[-1] if commits else {}).get("committedDate") or "")
    for c in pr.get("comments") or []:
        login = (c.get("author") or {}).get("login") or ""
        body = (c.get("body") or "").strip()
        if not body or login.endswith("[bot]") or login.endswith("-bot") or marker(it["id"]) in body:
            continue
        if str(c.get("createdAt") or "") > since:
            out.append(f"Comment by @{login}:\n{body}")
    for c in pr.get("statusCheckRollup") or []:
        name = c.get("name") or c.get("context") or "check"
        bad = str(c.get("conclusion") or c.get("state") or "").upper()
        if bad in _FAILED:
            link = c.get("detailsUrl") or c.get("targetUrl") or ""
            out.append(f"Check {name} {bad.lower()}{f': {link}' if link else ''}")
    if pr.get("mergeable") == "CONFLICTING":
        out.append("The branch conflicts with the base branch: rebase it onto the base and verify again.")
    elif pr.get("mergeStateStatus") == "BEHIND":
        out.append("The branch is behind the base branch, which must be up to date: rebase it and verify again.")
    return "\n\n".join(out)


async def _threads(r: dict[str, Any], number: int) -> list[dict[str, Any]]:
    owner, name = r["slug"].split("/")
    data = json.loads(await _gh(["api", "graphql", "-f", f"query={THREADS_QUERY}", "-f", f"owner={owner}",
                                 "-f", f"name={name}", "-F", f"number={number}"]))
    pr = (((data.get("data") or {}).get("repository") or {}).get("pullRequest")) or {}
    return ((pr.get("reviewThreads") or {}).get("nodes")) or []


async def _status(r: dict[str, Any], it: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    found = await _require_pr(r, it)
    pr = await _view(r, int(found["number"]))
    threads = await _threads(r, int(pr["number"])) if pr.get("state") == "OPEN" else []
    state = {"MERGED": "merged", "CLOSED": "closed"}.get(pr.get("state") or "")
    if state is None:
        state = "conflict" if pr.get("mergeable") == "CONFLICTING" else "draft" if pr.get("isDraft") else "open"
    return {"pr_state": state, "ci": _ci(pr.get("statusCheckRollup") or []),
            "feedback": _feedback(pr, threads, it) if pr.get("state") == "OPEN" else "",
            "head_sha": pr.get("headRefOid") or "", "approved": pr.get("reviewDecision") == "APPROVED"}, pr


async def check_pr(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Where the item's PR stands: pr_state, ci, actionable feedback, head_sha, approved."""
    st, _ = await _status(_repo(repo), _item(item, commit=False))
    return st


# ---------------------------------------------------------------------- ready / merge

def _same_head(st: dict[str, Any], it: dict[str, Any], pr: dict[str, Any]) -> None:
    if it["commit"] and st["head_sha"] != it["commit"]:
        raise EngineeringGitHubError("ENG_GH_HEAD", f"PR #{pr['number']} is at {st['head_sha'][:12]}, not the verified "
                                     f"commit {it['commit'][:12]}; publish the verified commit first")


async def ready(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Mark the item's draft PR ready for review (only at the verified commit). Idempotent."""
    r, it = _repo(repo), _item(item)
    st, pr = await _status(r, it)
    if st["pr_state"] in ("merged", "closed"):
        raise EngineeringGitHubError(f"ENG_GH_{st['pr_state'].upper()}", f"PR #{pr['number']} is {st['pr_state']}")
    _same_head(st, it, pr)
    if pr.get("isDraft"):
        n = str(pr["number"])
        await _gh(["pr", "ready", n, "--repo", r["slug"]], mutation=True,
                  reconcile=lambda: _state_sync(r, n, lambda v: v.get("state") == "OPEN" and not v.get("isDraft")))
    return {"pr_number": int(pr["number"]), "pr_url": pr["url"], "pr_state": "conflict" if st["pr_state"] == "conflict" else "open"}


async def _merge_method(r: dict[str, Any]) -> str:
    want = str(r.get("merge_method") or "")
    if want in ("squash", "merge", "rebase"):
        return want
    v = json.loads(await _gh(["repo", "view", r["slug"], "--json", "squashMergeAllowed,mergeCommitAllowed,rebaseMergeAllowed"]))
    for key, m in (("squashMergeAllowed", "squash"), ("mergeCommitAllowed", "merge"), ("rebaseMergeAllowed", "rebase")):
        if v.get(key):
            return m
    raise EngineeringGitHubError("ENG_GH_MERGE", f"{r['slug']} allows no merge method")


async def merge(repo: dict[str, Any], item: dict[str, Any]) -> None:
    """Mark ready and merge the verified head with passing CI, under the branch protections. Idempotent: a PR already
    merged at the verified commit is done."""
    r, it = _repo(repo), _item(item)
    st, pr = await _status(r, it)
    if st["pr_state"] == "merged":
        _same_head(st, it, pr)
        return None
    if st["pr_state"] == "closed":
        raise EngineeringGitHubError("ENG_GH_CLOSED", f"PR #{pr['number']} was closed on GitHub")
    if st["pr_state"] == "conflict":
        raise EngineeringGitHubError("ENG_GH_CONFLICT", f"PR #{pr['number']} conflicts with {r['base']}; rebase and verify again")
    _same_head(st, it, pr)
    if st["ci"] != "passed":
        raise EngineeringGitHubError("ENG_GH_CI", f"CI of PR #{pr['number']} is {st['ci']}, not passed", {"feedback": st["feedback"]})
    if pr.get("reviewDecision") == "CHANGES_REQUESTED" or st["feedback"]:
        raise EngineeringGitHubError("ENG_GH_FEEDBACK", f"PR #{pr['number']} has open feedback", {"feedback": st["feedback"]})
    n = str(pr["number"])
    if pr.get("isDraft"):
        await _gh(["pr", "ready", n, "--repo", r["slug"]], mutation=True,
                  reconcile=lambda: _state_sync(r, n, lambda v: v.get("state") == "OPEN" and not v.get("isDraft")))
    method = await _merge_method(r)
    await _gh(["pr", "merge", n, "--repo", r["slug"], f"--{method}", "--match-head-commit", it["commit"]], mutation=True,
              reconcile=lambda: _state_sync(r, n, lambda v: v.get("state") == "MERGED"))
    after = await _view(r, int(n), "state,autoMergeRequest,headRefOid")
    if after.get("state") != "MERGED" and not after.get("autoMergeRequest"):
        raise EngineeringGitHubError("ENG_GH_UNCERTAIN", f"GitHub does not show PR #{n} as merged or queued", status=502)
    return None


# ---------------------------------------------------------------------- stale branches

async def rebase(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Replay the item's commits onto the remote base head in a throwaway worktree (the user's checkout is not
    touched). Nothing is pushed: a rebased commit must be verified again before `publish`.

    -> {commit, base_sha, rebased, conflict, conflicts, needs_verification}"""
    r, it = _repo(repo), _item(item)
    await _verify_commit(r, it)
    remote = await scoped_remote(r)
    new_base = await _remote_head(r, remote, r["base"])
    if not new_base:
        raise EngineeringGitHubError("ENG_GH_REMOTE", f"{r['slug']} has no branch {r['base']}")
    await _git(r["path"], "fetch", "--no-tags", "--no-write-fetch-head", remote, f"refs/heads/{r['base']}")
    same = {"commit": it["commit"], "base_sha": it["base_sha"], "rebased": False, "conflict": False, "conflicts": [],
            "needs_verification": False}
    if new_base == it["base_sha"] or await _is_ancestor(r["path"], new_base, it["commit"]):
        return same
    _, who, _ = await _git(r["path"], "log", "-1", "--format=%cn%x00%ce", it["commit"])
    name, _, email = who.strip().partition("\x00")
    env = {"GIT_COMMITTER_NAME": name or "Wiki Agent Workspace", "GIT_COMMITTER_EMAIL": email or "waw@localhost"}
    tmp = tempfile.mkdtemp(prefix="waw-eng-rebase-")
    wt = str(Path(tmp) / "wt")
    try:
        await _git(r["path"], "worktree", "add", "--detach", wt, it["commit"])
        rc, _, _ = await _git(wt, "rebase", "--onto", new_base, it["base_sha"], env=env, check=False)
        if rc != 0:
            _, files, _ = await _git(wt, "diff", "--name-only", "--diff-filter=U", check=False)
            await _git(wt, "rebase", "--abort", check=False)
            return {**same, "conflict": True, "conflicts": [f for f in files.splitlines() if f]}
        _, head, _ = await _git(wt, "rev-parse", "HEAD")
        head = head.strip()
        ref = "refs/waw-engineering/rebased/" + re.sub(r"[^A-Za-z0-9._-]", "_", it["id"])
        await _git(r["path"], "update-ref", ref, head)  # (kept from garbage collection until it is verified)
        return {"commit": head, "base_sha": new_base, "rebased": True, "conflict": False, "conflicts": [],
                "needs_verification": True}
    finally:
        await _git(r["path"], "worktree", "remove", "--force", wt, check=False)
        shutil.rmtree(tmp, ignore_errors=True)
        await _git(r["path"], "worktree", "prune", check=False)
