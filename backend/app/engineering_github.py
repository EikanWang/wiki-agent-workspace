"""Engineering: the GitHub side of an engineering item (issue in, verified commit out as a pull request, merge).

Everything goes through the server user's own `gh` login (under the rate limiter, `gh_limits`) and the user's Git
checkout of the repository. Reads and writes use targeted REST / GraphQL calls (`gh api`); only `gh pr create`,
`gh pr ready` and `gh pr merge` are porcelain. Writes are scoped and idempotent:

* Git pushes go only to the checkout's remote whose configured *and* effective (after url.insteadOf /
  pushInsteadOf) fetch and push URLs point at `repo["slug"]` on GitHub, over https / ssh only, and only to the item's
  own branch, leased on the SHA the item last published (`item["published_sha"]`): a commit someone else pushed to
  the branch is never overwritten.
* Each PR carries a hidden marker with the item id. Before any write the adapter reads what GitHub shows (the branch
  head, every PR of the branch in any state, the draft and merge state) and continues from there instead of
  replaying; an answer that leaves the outcome unclear and cannot be reconciled fails closed.
* Status reads page through every check, review and thread (or fail); an unknown state is never green. `merge`
  merges only the verified head (`--match-head-commit`) with passing CI and no open feedback, in automatic mode only
  with an approval of that very head, never bypasses branch protections, and reports a merge done only once GitHub
  shows it MERGED at that head.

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
from urllib.parse import quote

from . import gh_limits
from .errors import ApiError

MARKER = "<!-- waw-engineering-item: {id} -->"
PER_PAGE = 100  # REST page size
GQL_PAGE = 100  # GraphQL connection page size
MAX_PAGES = 1000  # a guard against a runaway loop, not a truncation: exceeding it raises
MAX_BODY = 60000  # GitHub's limit for a PR body is 65536 characters
GIT_TIMEOUT = 300
GIT_PROTOCOLS = "https:ssh"  # transports git may use (GIT_ALLOW_PROTOCOL in the environment takes precedence)
FILTER_KEYS = {"labels", "exclude_labels"}

_SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_RUN_FAILED = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}
_RUN_PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_RUN_WAITING = {"QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "PENDING"}
_STATUS_STATES = {"SUCCESS": "passed", "PENDING": "pending", "EXPECTED": "pending", "FAILURE": "failed", "ERROR": "failed"}

PR_QUERY = """
query EngineeringPr($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      number url state isDraft title body headRefName baseRefName headRefOid isCrossRepository
      mergeable mergeStateStatus reviewDecision
      autoMergeRequest { enabledAt }
      mergeQueueEntry { state }
      commits(last: 1) { nodes { commit { oid committedDate } } }
    }
  }
}
"""

REVIEWS_QUERY = """
query EngineeringReviews($owner: String!, $name: String!, $number: Int!, $n: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      conn: latestOpinionatedReviews(first: $n, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { author { login } state body submittedAt commit { oid } }
      }
    }
  }
}
"""

THREADS_QUERY = """
query EngineeringThreads($owner: String!, $name: String!, $number: Int!, $n: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      conn: reviewThreads(first: $n, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { isResolved isOutdated path line comments(first: 50) { totalCount nodes { author { login } body } } }
      }
    }
  }
}
"""

COMMENTS_QUERY = """
query EngineeringComments($owner: String!, $name: String!, $number: Int!, $n: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      conn: comments(first: $n, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { author { login } body createdAt }
      }
    }
  }
}
"""

CHECKS_QUERY = """
query EngineeringChecks($owner: String!, $name: String!, $oid: GitObjectID!, $n: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    object(oid: $oid) {
      ... on Commit {
        statusCheckRollup {
          state
          conn: contexts(first: $n, after: $after) {
            pageInfo { hasNextPage endCursor }
            nodes {
              __typename
              ... on CheckRun { name status conclusion detailsUrl }
              ... on StatusContext { context state targetUrl }
            }
          }
        }
      }
    }
  }
}
"""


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
    if not branch or branch.startswith("-") or not re.match(r"^[A-Za-z0-9._/-]+$", branch) or ".." in branch:
        raise EngineeringGitHubError("ENG_GH_INPUT", f"branch name {branch!r} is not allowed", status=400)
    out = {**item, "id": str(item["id"]), "branch": branch}
    for k in ("commit", "base_sha"):
        v = str(item.get(k) or "").lower()
        if commit and not _SHA.match(v):
            raise EngineeringGitHubError("ENG_GH_INPUT", f"item {k} must be a full commit SHA", status=400)
        out[k] = v
    prior = str(item.get("published_sha") or "").lower()
    if prior and not _SHA.match(prior):
        raise EngineeringGitHubError("ENG_GH_INPUT", "item published_sha must be a full commit SHA", status=400)
    out["published_sha"] = prior or None
    n = item.get("pr_number")
    out["pr_number"] = int(n) if n not in (None, "") else None
    return out


def marker(item_id: str) -> str:
    return MARKER.format(id=re.sub(r"[^A-Za-z0-9._:-]", "_", str(item_id)))


# ---------------------------------------------------------------------- Git and gh

async def _git(cwd: str, *args: str, check: bool = True, env: dict[str, str] | None = None,
               timeout: float = GIT_TIMEOUT) -> tuple[int, str, str]:
    e = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
         "GIT_ALLOW_PROTOCOL": os.environ.get("GIT_ALLOW_PROTOCOL") or GIT_PROTOCOLS, **(env or {})}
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


async def _gh(args: list[str], *, mutation: bool = False, idempotent: bool | None = None,
              reconcile: Callable[[], Any] | None = None) -> str:
    res = await gh_limits.run_gh_async(args, timeout=120, mutation=mutation, idempotent=idempotent, reconcile=reconcile,
                                       dedupe=not mutation)
    gh_limits.raise_for(res, f"gh {' '.join(args[:2])}")
    return res.out


async def _api(path: str) -> Any:
    return json.loads(await _gh(["api", path]) or "null")


async def _graphql(query: str, **variables: Any) -> dict[str, Any]:
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        if v is not None:
            args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    data = json.loads(await _gh(args) or "{}")
    if data.get("errors"):  # (partial answers are not good enough to decide on)
        raise EngineeringGitHubError("ENG_GH_ANSWER", "; ".join(str(e.get("message")) for e in data["errors"])[:300], status=502)
    return data.get("data") or {}


async def _connection(query: str, pick: Callable[[dict[str, Any]], dict[str, Any] | None], **variables: Any) -> list[dict[str, Any]]:
    """Every node of a GraphQL connection, page by page; a missing connection or cursor fails."""
    out: list[dict[str, Any]] = []
    after = None
    for _ in range(MAX_PAGES):
        conn = pick(await _graphql(query, **variables, n=GQL_PAGE, after=after))
        if conn is None:
            return out
        out += [n for n in conn.get("nodes") or [] if n is not None]
        info = conn.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            return out
        after = info.get("endCursor")
        if not after:
            raise EngineeringGitHubError("ENG_GH_ANSWER", "GitHub returned a page without a cursor", status=502)
    raise EngineeringGitHubError("ENG_GH_TOO_MANY", "a pull request connection has too many entries", status=502)


def _url_slug(url: str, host: str) -> str | None:
    """owner/name of a GitHub remote URL on `host` over https or ssh (also scp-like), else None."""
    u = url.strip()
    m = (re.match(r"^(?:https|ssh)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.+?)/?$", u)
         or re.match(r"^(?:[^@/:]+@)?([^/:]+):(?!/)(.+?)/?$", u))
    if not m or m[1].lower() != host:
        return None
    path = m[2][:-4] if m[2].endswith(".git") else m[2]
    return path.lower() if _SLUG.match(path) else None


def _effective_ok(url: str, r: dict[str, Any]) -> bool:
    """Whether git really talks to the repository: the URL after insteadOf / pushInsteadOf rewrites. (Tests replace
    this to accept their local stand-in.)"""
    return _url_slug(url, r["host"]) == r["slug"].lower()


async def scoped_remote(repo: dict[str, Any]) -> str:
    """The checkout's remote for repo["slug"]: its configured URLs and the effective fetch / push URLs git uses after
    URL rewrites must all point at it."""
    r = _repo(repo)
    _, out, _ = await _git(r["path"], "remote")
    hits = []
    for name in out.split():
        _, urls, _ = await _git(r["path"], "config", "--get-all", f"remote.{name}.url", check=False)
        _, push, _ = await _git(r["path"], "config", "--get-all", f"remote.{name}.pushurl", check=False)
        listed = [u.strip() for u in (urls + "\n" + push).split("\n") if u.strip()]
        if not listed or not all(_url_slug(u, r["host"]) == r["slug"].lower() for u in listed):
            continue
        rc1, fetch, _ = await _git(r["path"], "remote", "get-url", name, check=False)
        rc2, pushes, _ = await _git(r["path"], "remote", "get-url", "--push", "--all", name, check=False)
        effective = [u.strip() for u in (fetch + "\n" + pushes).split("\n") if u.strip()]
        if rc1 == 0 and rc2 == 0 and effective and all(_effective_ok(u, r) for u in effective):
            hits.append(name)
    if not hits:
        raise EngineeringGitHubError("ENG_GH_REMOTE", f"no remote of {r['path']} points at {r['host']}/{r['slug']} "
                                     "(configured and after URL rewrites)")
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


def _labels(i: dict[str, Any]) -> list[str]:
    return [lb["name"] if isinstance(lb, dict) else str(lb) for lb in i.get("labels") or []]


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
        out.append({"number": n, "title": i.get("title") or "", "body": body, "labels": _labels(i),
                    "url": i.get("html_url") or f"https://{r['host']}/{r['slug']}/issues/{n}"})
    return out


def _filters(repo: dict[str, Any]) -> dict[str, set[str]]:
    f = repo.get("filters") or {}
    unknown = set(f) - FILTER_KEYS
    if unknown:  # (a filter this adapter does not apply must not be ignored silently)
        raise EngineeringGitHubError("ENG_GH_INPUT", f"unknown issue filters: {', '.join(sorted(unknown))}", status=400)
    return {k: {str(x).lower() for x in f.get(k) or []} for k in FILTER_KEYS}


async def eligible(repo: dict[str, Any], item: dict[str, Any]) -> bool:
    """Whether an autonomous run may start on the item's issue now: it still exists in this repository (not
    transferred or deleted), is open, is an issue (not a PR), is not locked, and passes repo["filters"]
    (labels: all required; exclude_labels: none present)."""
    r = _repo(repo)
    filters = _filters(r)
    n = item.get("number")
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        return False
    res = await gh_limits.run_gh_async(["api", f"repos/{r['slug']}/issues/{n}"], timeout=60, dedupe=True)
    if res.rc != 0:
        if res.status in (404, 410) or re.search(r"HTTP 4(04|10)", res.err or ""):
            return False
        gh_limits.raise_for(res, "gh api issue")
    i = json.loads(res.out or "{}")
    if not isinstance(i, dict) or i.get("number") != n:
        return False
    if not str(i.get("repository_url") or "").lower().endswith(f"/repos/{r['slug'].lower()}"):
        return False  # (a transferred issue answers through a redirect from its new repository)
    if item.get("url") and str(item["url"]).rstrip("/").lower() != str(i.get("html_url") or "").rstrip("/").lower():
        return False
    if i.get("state") != "open" or i.get("pull_request") is not None or i.get("locked"):
        return False
    labels = {x.lower() for x in _labels(i)}
    wanted = {x.lower() for x in repo.get("labels", [])}
    if wanted and not wanted.intersection(labels):
        return False
    return filters["labels"] <= labels and not (filters["exclude_labels"] & labels)


# ---------------------------------------------------------------------- PR lookup

def _rest_pr(p: dict[str, Any], slug: str) -> dict[str, Any]:
    head, base = p.get("head") or {}, p.get("base") or {}
    return {"number": int(p["number"]), "url": p.get("html_url") or "",
            "state": "MERGED" if p.get("merged_at") or p.get("merged") else str(p.get("state") or "").upper(),
            "isDraft": bool(p.get("draft")), "title": p.get("title") or "", "body": p.get("body") or "",
            "headRefName": head.get("ref") or "", "baseRefName": base.get("ref") or "", "headRefOid": head.get("sha") or "",
            "isCrossRepository": str(((head.get("repo") or {}).get("full_name")) or "").lower() != slug.lower()}


def _ours(pr: dict[str, Any], it: dict[str, Any]) -> bool:
    return marker(it["id"]) in (pr.get("body") or "") and not pr.get("isCrossRepository") and pr.get("headRefName") == it["branch"]


def _pulls_path(r: dict[str, Any], branch: str) -> str:
    return f"repos/{r['slug']}/pulls?state=all&head={quote(r['slug'].split('/')[0] + ':' + branch, safe=':/')}"


def _list_sync(r: dict[str, Any], it: dict[str, Any]) -> list[dict[str, Any]] | None:
    """(for reconciling, in the limiter's thread) this item's PRs, or None when one page cannot tell"""
    res = gh_limits.run_gh(["api", f"{_pulls_path(r, it['branch'])}&per_page=100"], timeout=60)
    if res.rc != 0:
        return None
    rows = json.loads(res.out or "[]")
    if not isinstance(rows, list) or len(rows) >= 100:
        return None
    return [p for p in (_rest_pr(x, r["slug"]) for x in rows) if _ours(p, it)]


async def _rest_view(r: dict[str, Any], number: int) -> dict[str, Any]:
    return _rest_pr(await _api(f"repos/{r['slug']}/pulls/{int(number)}"), r["slug"])


async def _find(r: dict[str, Any], it: dict[str, Any]) -> list[dict[str, Any]]:
    """This item's PRs (marker, same repository, its branch) in every state, newest first; a given pr_number must be
    one of them."""
    if it["pr_number"]:
        pr = await _rest_view(r, it["pr_number"])
        if not _ours(pr, it):
            raise EngineeringGitHubError("ENG_GH_NOT_OURS", f"PR #{it['pr_number']} is not this item's pull request")
        return [pr]
    rows = await _pages(_pulls_path(r, it["branch"]))
    return sorted([p for p in (_rest_pr(x, r["slug"]) for x in rows) if _ours(p, it)], key=lambda p: -p["number"])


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


def _rest_state_sync(r: dict[str, Any], number: int, ok: Callable[[dict[str, Any]], Any]) -> str | None:
    """(for reconciling) "done" when GitHub shows the PR in the wanted state, else None (→ GH_UNCERTAIN)"""
    res = gh_limits.run_gh(["api", f"repos/{r['slug']}/pulls/{int(number)}"], timeout=60)
    if res.rc != 0:
        return None
    try:
        return "done" if ok(_rest_pr(json.loads(res.out), r["slug"])) else None
    except (ValueError, KeyError, TypeError):
        return None


async def _set_draft(r: dict[str, Any], number: int, draft: bool) -> None:
    def done(p: dict[str, Any]) -> bool:
        return p["state"] == "OPEN" and p["isDraft"] == draft

    await _gh(["pr", "ready", str(number), "--repo", r["slug"], *(["--undo"] if draft else [])], mutation=True,
              reconcile=lambda: _rest_state_sync(r, number, done))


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


async def _push(r: dict[str, Any], remote: str, it: dict[str, Any]) -> None:
    """Put the verified commit on the item branch, leased on the SHA the item published before (none: the branch must
    not exist). Anything else on the branch is someone's work: refuse. An unclear push counts only when the branch
    is seen at the commit afterwards."""
    prior = it["published_sha"]
    head = await _remote_head(r, remote, it["branch"])
    if head == it["commit"]:
        return
    if head != prior:
        if prior is None:
            raise EngineeringGitHubError("ENG_GH_BRANCH_TAKEN", f"branch {it['branch']} on {r['slug']} already holds "
                                         f"{head[:12]}, which this item did not publish; not overwriting it",
                                         {"remote_head": head})
        raise EngineeringGitHubError("ENG_GH_BRANCH_MOVED", f"branch {it['branch']} on {r['slug']} is at "
                                     f"{(head or 'nothing')[:12]}, not the item's published {prior[:12]}: someone "
                                     "changed it; take their commits into the item first", {"remote_head": head,
                                                                                             "published_sha": prior})
    rc, _, err = await _git(r["path"], "push", "--porcelain", f"--force-with-lease=refs/heads/{it['branch']}:{prior or ''}",
                            remote, f"{it['commit']}:refs/heads/{it['branch']}", check=False)
    after = await _remote_head(r, remote, it["branch"])
    if after != it["commit"]:
        raise EngineeringGitHubError("ENG_GH_PUSH", f"pushing {it['branch']} failed: {err.strip()[-300:] or after}", status=502)


async def _create(r: dict[str, Any], it: dict[str, Any], body: str) -> dict[str, Any]:
    def reconcile() -> str | None:
        hits = [p for p in _list_sync(r, it) or [] if p["state"] == "OPEN" and p["headRefOid"] == it["commit"]]
        return hits[0]["url"] if len(hits) == 1 else None

    out = await _gh(["pr", "create", "--repo", r["slug"], "--draft", "--base", r["base"], "--head", it["branch"],
                     "--title", str(it.get("title") or it["branch"])[:250], "--body", body], mutation=True, reconcile=reconcile)
    url = (out.strip().splitlines() or [""])[-1].strip()
    m = re.search(r"/pull/(\d+)", url)
    if not m:
        raise EngineeringGitHubError("ENG_GH_ANSWER", f"gh pr create answered {url[:200]!r}", status=502)
    return {"number": int(m[1]), "url": url}


async def publish(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Create the item's draft PR from its verified commit, or bring the existing one to it. A revision (a commit
    other than item["published_sha"]) also takes the PR back to draft, checked on every call, so an interrupted
    revision is completed by calling again with the same item. Persist the returned published_sha only after this
    returns.

    -> {pr_number, pr_url, published_sha}"""
    r, it = _repo(repo), _item(item)
    await _verify_commit(r, it)
    remote = await scoped_remote(r)
    pr = _pick(await _find(r, it), it)
    done = None
    if pr and pr["state"] == "MERGED":
        if pr["headRefOid"] != it["commit"]:
            raise EngineeringGitHubError("ENG_GH_MERGED", f"PR #{pr['number']} was already merged at {pr['headRefOid'][:12]}")
        done = pr
    elif pr and pr["state"] == "CLOSED":
        raise EngineeringGitHubError("ENG_GH_CLOSED", f"PR #{pr['number']} of this item was closed on GitHub; reopen it "
                                     "there or close the item")
    if done is None:
        await _push(r, remote, it)
        body = _body(r, it)
        if pr is None:
            made = await _create(r, it, body)
            return {"pr_number": made["number"], "pr_url": made["url"], "published_sha": it["commit"]}
        title = str(it.get("title") or it["branch"])[:250]
        fields = []
        if pr["title"] != title:
            fields += ["-f", f"title={title}"]
        if pr["body"].strip() != body.strip():
            fields += ["-f", f"body={body}"]
        if pr["baseRefName"] != r["base"]:
            fields += ["-f", f"base={r['base']}"]
        if fields:  # (REST: `gh pr edit` in gh 2.46 queries the retired Projects (classic) fields)
            await _gh(["api", "-X", "PATCH", f"repos/{r['slug']}/pulls/{pr['number']}", *fields], mutation=True, idempotent=True)
        if it["published_sha"] and it["published_sha"] != it["commit"]:
            current = await _rest_view(r, pr["number"])
            if current["state"] == "OPEN" and not current["isDraft"]:
                await _set_draft(r, pr["number"], True)
    return {"pr_number": pr["number"], "pr_url": pr["url"], "published_sha": it["commit"]}


# ---------------------------------------------------------------------- status

def _check_state(c: dict[str, Any]) -> str:
    kind = c.get("__typename")
    if kind == "StatusContext":
        return _STATUS_STATES.get(str(c.get("state") or "").upper(), "unknown")
    if kind == "CheckRun":
        status = str(c.get("status") or "").upper()
        if status in _RUN_WAITING:
            return "pending"
        if status != "COMPLETED":
            return "unknown"
        conclusion = str(c.get("conclusion") or "").upper()
        return "failed" if conclusion in _RUN_FAILED else "passed" if conclusion in _RUN_PASSED else "unknown"
    return "unknown"


def _ci(contexts: list[dict[str, Any]], rollup: str | None) -> str:
    """failed > pending > unknown > passed over every check of the head; GitHub's own rollup must agree on green."""
    if not contexts:
        return "unknown"
    states = {_check_state(c) for c in contexts}
    for s in ("failed", "pending", "unknown"):
        if s in states:
            return s
    if str(rollup or "").upper() != "SUCCESS":
        return {"FAILURE": "failed", "ERROR": "failed", "PENDING": "pending", "EXPECTED": "pending"}.get(
            str(rollup or "").upper(), "unknown")
    return "passed"


def _feedback(d: dict[str, Any], it: dict[str, Any]) -> str:
    pr = d["pr"]
    out: list[str] = []
    for rv in d["reviews"]:
        if rv.get("state") == "CHANGES_REQUESTED":
            who = (rv.get("author") or {}).get("login") or "reviewer"
            out.append(f"Changes requested by @{who}:\n{(rv.get('body') or '(no summary)').strip()}")
    for t in d["threads"]:
        if t.get("isResolved") or t.get("isOutdated"):
            continue
        cs = t.get("comments") or {}
        nodes = cs.get("nodes") or []
        text = "\n".join(f"@{(c.get('author') or {}).get('login') or 'reviewer'}: {(c.get('body') or '').strip()}" for c in nodes)
        more = (cs.get("totalCount") or 0) - len(nodes)
        out.append(f"Unresolved review thread on {t.get('path') or '?'}:{t.get('line') or '?'}:\n{text}"
                   + (f"\n(+{more} more replies on GitHub)" if more > 0 else ""))
    commits = ((pr.get("commits") or {}).get("nodes")) or []
    since = str((((commits[-1] if commits else {}) or {}).get("commit") or {}).get("committedDate") or "")
    for c in d["comments"]:
        login = (c.get("author") or {}).get("login") or ""
        body = (c.get("body") or "").strip()
        if not body or login.endswith("[bot]") or login.endswith("-bot") or marker(it["id"]) in body:
            continue
        if str(c.get("createdAt") or "") > since:
            out.append(f"Comment by @{login}:\n{body}")
    for c in d["checks"]:
        if _check_state(c) == "failed":
            name = c.get("name") or c.get("context") or "check"
            link = c.get("detailsUrl") or c.get("targetUrl") or ""
            bad = str(c.get("conclusion") or c.get("state") or "").lower()
            out.append(f"Check {name} {bad}{f': {link}' if link else ''}")
    if pr.get("mergeable") == "CONFLICTING":
        out.append("The branch conflicts with the base branch: rebase it onto the base and verify again.")
    elif pr.get("mergeStateStatus") == "BEHIND":
        out.append("The branch is behind the base branch, which must be up to date: rebase it and verify again.")
    return "\n\n".join(out)


def _approved(d: dict[str, Any]) -> bool:
    """An approval of the current head by someone, and no change request standing (GitHub's aggregate decision
    alone may be stale: it can count an approval of an earlier commit)."""
    head = d["pr"].get("headRefOid") or ""
    reviews = d["reviews"]
    if d["pr"].get("reviewDecision") in ("CHANGES_REQUESTED", "REVIEW_REQUIRED"):
        return False
    if any(rv.get("state") == "CHANGES_REQUESTED" for rv in reviews):
        return False
    return bool(head) and any(rv.get("state") == "APPROVED" and ((rv.get("commit") or {}).get("oid")) == head for rv in reviews)


async def _detail(r: dict[str, Any], number: int) -> dict[str, Any]:
    owner, name = r["slug"].split("/")
    v = {"owner": owner, "name": name, "number": int(number)}
    pr = ((await _graphql(PR_QUERY, **v)).get("repository") or {}).get("pullRequest")
    if not pr:
        raise EngineeringGitHubError("ENG_GH_NO_PR", f"PR #{number} is not on {r['slug']}", status=404)

    def conn(d: dict[str, Any]) -> dict[str, Any] | None:
        c = (((d.get("repository") or {}).get("pullRequest")) or {}).get("conn")
        if c is None:
            raise EngineeringGitHubError("ENG_GH_ANSWER", f"GitHub answered PR #{number} without the requested list", status=502)
        return c

    out: dict[str, Any] = {"pr": pr, "reviews": await _connection(REVIEWS_QUERY, conn, **v), "threads": [], "comments": [],
                           "checks": [], "rollup": None}
    if pr.get("state") == "OPEN":
        out["threads"] = await _connection(THREADS_QUERY, conn, **v)
        out["comments"] = await _connection(COMMENTS_QUERY, conn, **v)
    if pr.get("headRefOid"):
        rollup: dict[str, Any] = {}

        def checks(d: dict[str, Any]) -> dict[str, Any] | None:
            roll = (((d.get("repository") or {}).get("object")) or {}).get("statusCheckRollup")
            if not roll:
                return None
            rollup["state"] = roll.get("state")
            return roll.get("conn") or {"nodes": []}

        out["checks"] = await _connection(CHECKS_QUERY, checks, owner=owner, name=name, oid=pr["headRefOid"])
        out["rollup"] = rollup.get("state")
    return out


async def _status(r: dict[str, Any], it: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    found = await _require_pr(r, it)
    d = await _detail(r, found["number"])
    pr = d["pr"]
    state = {"MERGED": "merged", "CLOSED": "closed", "OPEN": None}.get(str(pr.get("state") or ""), "unknown")
    if state == "unknown":
        raise EngineeringGitHubError("ENG_GH_ANSWER", f"PR #{pr.get('number')} is in state {pr.get('state')!r}", status=502)
    if state is None:
        state = "conflict" if pr.get("mergeable") == "CONFLICTING" else "draft" if pr.get("isDraft") else "open"
    return {"pr_state": state, "ci": _ci(d["checks"], d["rollup"]),
            "feedback": _feedback(d, it) if pr.get("state") == "OPEN" else "",
            "head_sha": pr.get("headRefOid") or "", "approved": _approved(d)}, pr


async def check_pr(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Where the item's PR stands: pr_state, ci, actionable feedback, head_sha, approved (of that head)."""
    st, pr = await _status(_repo(repo), _item(item, commit=False))
    if _queued(pr):
        st["merge_queued"] = True
    return st


# ---------------------------------------------------------------------- ready / merge

def _same_head(head: str, it: dict[str, Any], number: int) -> None:
    if head != it["commit"]:
        raise EngineeringGitHubError("ENG_GH_HEAD", f"PR #{number} is at {head[:12] or 'nothing'}, not the verified "
                                     f"commit {it['commit'][:12]}; publish the verified commit first")


async def ready(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Mark the item's draft PR ready for review (only at the verified commit). Idempotent.

    -> {pr_number, pr_url, pr_state}"""
    r, it = _repo(repo), _item(item)
    st, pr = await _status(r, it)
    if st["pr_state"] in ("merged", "closed"):
        raise EngineeringGitHubError(f"ENG_GH_{st['pr_state'].upper()}", f"PR #{pr['number']} is {st['pr_state']}")
    _same_head(st["head_sha"], it, pr["number"])
    if pr.get("isDraft"):
        await _set_draft(r, int(pr["number"]), False)
    return {"pr_number": int(pr["number"]), "pr_url": pr["url"], "pr_state": "conflict" if st["pr_state"] == "conflict" else "open"}


async def _merge_method(r: dict[str, Any]) -> str:
    want = str(r.get("merge_method") or "")
    if want in ("squash", "merge", "rebase"):
        return want
    v = await _api(f"repos/{r['slug']}")
    for key, m in (("allow_squash_merge", "squash"), ("allow_merge_commit", "merge"), ("allow_rebase_merge", "rebase")):
        if (v or {}).get(key):
            return m
    raise EngineeringGitHubError("ENG_GH_MERGE", f"{r['slug']} allows no merge method")


def _queued(pr: dict[str, Any]) -> bool:
    return bool(pr.get("autoMergeRequest") or pr.get("mergeQueueEntry"))


async def merge(repo: dict[str, Any], item: dict[str, Any]) -> None:
    """Mark ready and merge the verified head with passing CI, under the branch protections. Returns only once GitHub
    shows the PR MERGED at the verified commit; a merge GitHub has queued raises ENG_GH_MERGE_QUEUED (call again
    later). In repo["mode"] == "automatic" an approval of the verified head is required too."""
    r, it = _repo(repo), _item(item)
    st, pr = await _status(r, it)
    n = int(pr["number"])
    if st["pr_state"] == "merged":
        _same_head(st["head_sha"], it, n)
        return None
    if st["pr_state"] == "closed":
        raise EngineeringGitHubError("ENG_GH_CLOSED", f"PR #{n} was closed on GitHub")
    if st["pr_state"] == "conflict":
        raise EngineeringGitHubError("ENG_GH_CONFLICT", f"PR #{n} conflicts with {r['base']}; rebase and verify again")
    _same_head(st["head_sha"], it, n)
    if _queued(pr):
        raise EngineeringGitHubError("ENG_GH_MERGE_QUEUED", f"PR #{n} is queued to merge; not merged yet", status=202)
    if st["ci"] != "passed":
        raise EngineeringGitHubError("ENG_GH_CI", f"CI of PR #{n} is {st['ci']}, not passed", {"feedback": st["feedback"]})
    if pr.get("reviewDecision") == "CHANGES_REQUESTED" or st["feedback"]:
        raise EngineeringGitHubError("ENG_GH_FEEDBACK", f"PR #{n} has open feedback", {"feedback": st["feedback"]})
    if r.get("mode") == "automatic" and not st["approved"]:
        raise EngineeringGitHubError("ENG_GH_APPROVAL", f"PR #{n} has no approval of the verified commit {it['commit'][:12]}")
    if pr.get("isDraft"):
        await _set_draft(r, n, False)
    method = await _merge_method(r)

    def merged(p: dict[str, Any]) -> bool:
        return p["state"] == "MERGED" and p["headRefOid"] == it["commit"]

    await _gh(["pr", "merge", str(n), "--repo", r["slug"], f"--{method}", "--match-head-commit", it["commit"]], mutation=True,
              reconcile=lambda: _rest_state_sync(r, n, merged))
    after = await _rest_view(r, n)
    if after["state"] == "MERGED":
        _same_head(after["headRefOid"], it, n)
        return None
    raise EngineeringGitHubError("ENG_GH_MERGE_QUEUED", f"GitHub does not show PR #{n} merged yet (queued or pending)", status=202)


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
