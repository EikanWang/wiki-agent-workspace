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
import signal
import hashlib
import uuid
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
      number url state isDraft title body headRefName baseRefName baseRefOid headRefOid isCrossRepository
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
        nodes { id author { login } state body submittedAt commit { oid } }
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
        nodes { id isResolved isOutdated path line comments(last: 50) { totalCount nodes { id originalCommit { oid } author { login } body } } }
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
        nodes { id author { __typename login } body createdAt }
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
              ... on CheckRun { id name status conclusion detailsUrl }
              ... on StatusContext { id context state targetUrl }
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

def _repo(repo: dict[str, Any], *, local: bool = True) -> dict[str, Any]:
    slug = str(repo.get("slug") or "")
    if not _SLUG.match(slug) or ".." in slug:
        raise EngineeringGitHubError("ENG_GH_INPUT", f"repository slug {slug!r} is not owner/name", status=400)
    path = Path(str(repo.get("path") or "")).expanduser()
    if local and (not repo.get("path") or not path.is_dir()):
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

async def _process(*args: str, timeout: float, **kwargs: Any) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(*args, **kwargs, start_new_session=True,
                                                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)

    async def cleanup():
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        # EOF only describes the leader's pipes. A detached writer may still be in this group.
        try:
            async with asyncio.timeout(2):
                await proc.communicate()
                os.killpg(proc.pid, 0)
                await asyncio.Future()  # give remaining group members the rest of the grace period
        except ProcessLookupError:
            pass
        except (TimeoutError, asyncio.CancelledError) as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            # A child in another session can hold both writers indefinitely. Close our
            # readers so the subprocess transport can finish reaping the leader.
            proc._transport.close()
            async with asyncio.timeout(2):
                await proc.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise

    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except (asyncio.CancelledError, TimeoutError):
        task = asyncio.create_task(cleanup())
        cancelled = None
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as exc:
                cancelled = exc
        task.result()
        if cancelled:
            raise cancelled
        raise
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def _git(cwd: str, *args: str, check: bool = True, timeout: float = GIT_TIMEOUT) -> tuple[int, str, str]:
    env = {**os.environ, 'GIT_NO_REPLACE_OBJECTS': '1', "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
           "GIT_ALLOW_PROTOCOL": os.environ.get("GIT_ALLOW_PROTOCOL") or GIT_PROTOCOLS}
    try:
        rc, out, err = await _process("git", *args, cwd=cwd, env=env, timeout=timeout)
    except TimeoutError:
        raise EngineeringGitHubError("ENG_GIT_TIMEOUT", f"git {args[0]} did not finish in {timeout:.0f} s", status=504)
    if check and rc:
        raise EngineeringGitHubError("ENG_GIT_FAILED", f"git {args[0]} failed: {err.strip()[-300:]}", status=502)
    return rc, out, err


def _guard(r: dict, step: str) -> None:
    if guard := r.get("_guard"):
        guard(step)


async def _gh(args: list[str], *, repo: dict | None = None, step: str = "",
              reconcile: Callable[[], Any] | None = None, validate: Callable | None = None) -> str:
    gh = shutil.which("gh")
    if not gh:
        raise ApiError(503, "GH_UNAVAILABLE", "the GitHub CLI (gh) is not installed on the server")
    api = args[0] == "api"
    argv = ["api", "-i", *args[1:]] if api else args

    async def run():
        if validate:
            await validate()
        if repo:
            _guard(repo, step)  # after quota waits, including rate-limit retries
        try:
            return await _process(gh, *argv, timeout=120)
        except TimeoutError:
            raise ApiError(504, "GH_TIMEOUT", "GitHub did not answer in time")

    async def recover():
        value = await reconcile() if reconcile else None
        return (0, value, "") if value else None

    rc, out, err = await gh_limits.run_with(run, args, mutation=bool(repo), reconcile=recover)
    heads, body = gh_limits.split_included(out) if api else ([], out)
    for _, headers in heads:
        gh_limits.LIMITER.observe(headers, gh_limits.resource_of(args))
    res = gh_limits.GhResult(rc, body, err, heads[-1][0] if heads else None, [h for _, h in heads])
    gh_limits.raise_for(res, f"gh {' '.join(args[:2])}")
    return body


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
        try:
            conn = pick(await _graphql(query, **variables, n=GQL_PAGE, after=after))
            if conn is None and after is None and query == CHECKS_QUERY:
                return []  # only an initial null rollup means no checks
            nodes, info = conn['nodes'], conn['pageInfo']
            if not isinstance(nodes, list) or not all(isinstance(n, dict) for n in nodes) or type(info['hasNextPage']) is not bool:
                raise ValueError
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise EngineeringGitHubError('ENG_GH_ANSWER', 'GitHub returned an incomplete page', status=502) from exc
        out.extend(nodes)
        if not info['hasNextPage']:
            return out
        cursor = info.get('endCursor')
        if not isinstance(cursor, str) or not cursor or cursor == after:
            raise EngineeringGitHubError("ENG_GH_ANSWER", "GitHub returned a page without a cursor", status=502)
        after = cursor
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
    _, grafts, _ = await _git(r['path'], 'rev-parse', '--git-path', 'info/grafts')
    if (Path(r['path']) / grafts.strip()).exists():
        raise EngineeringGitHubError('ENG_GH_COMMIT', 'Checkout contains legacy Git grafts; remove info/grafts or use a clean checkout')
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
        raise EngineeringGitHubError("ENG_GH_COMMIT", f"commit {it['commit'][:12]} is not built on base {it['base_sha'][:12]}; deepen a shallow clone and try again")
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
        if not isinstance(batch, list) or not all(isinstance(row, dict) for row in batch):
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


async def issue_closed(repo: dict, number: int) -> bool:
    r = _repo(repo)
    issue = await _api(f"repos/{r['slug']}/issues/{number}")
    return (issue.get("number") == number and issue.get("state") == "closed" and not issue.get("pull_request")
            and str(issue.get("repository_url")).lower().endswith(f"/repos/{r['slug'].lower()}"))


async def fetch_base(repo: dict) -> str:
    r = _repo(repo)
    remote = await scoped_remote(r)
    store = repo.get('_claim') or uuid.uuid4().hex
    ref = f"refs/waw-engineering/bases/{uuid.UUID(hex=store).hex}/{uuid.uuid4().hex}"
    try:
        await _git(r["path"], "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", "--no-prune",
                   "--refmap=", "--", remote, f"+refs/heads/{r['base']}:{ref}")
        _, sha, _ = await _git(r["path"], "rev-parse", "--verify", ref + "^{commit}")
        if not _SHA.fullmatch(sha.strip()):
            raise EngineeringGitHubError("ENG_GH_REMOTE", "Cannot resolve remote base")
        if repo.get('_claim'):
            repo['base_ref'] = ref
        return sha.strip()
    finally:
        if repo.get('base_ref') != ref:
            await release_base({**r, 'base_ref': ref})


async def release_base(repo: dict) -> None:
    ref = repo.get('base_ref', '')
    if (re.fullmatch(r'refs/waw-engineering/bases/[0-9a-f]{32}/[0-9a-f]{32}', ref)
            and not (await _git(repo['path'], 'show-ref', '--verify', '--quiet', ref, check=False))[0]):
        await _git(repo['path'], 'update-ref', '--no-deref', '-d', ref)


async def prune_bases(path: str, store: str, live: set[str]) -> None:
    """Only prune this database's namespace, never refs in a discovered ancestor."""
    _, root, _ = await _git(path, 'rev-parse', '--show-toplevel')
    if root.rstrip('\n') != path:
        return
    prefix = f'refs/waw-engineering/bases/{uuid.UUID(hex=store).hex}/'
    _, refs, _ = await _git(path, 'for-each-ref', '--format=%(refname)', prefix)
    errors = []
    for ref in set(refs.splitlines()) - live:
        try:
            await release_base(dict(path=path, base_ref=ref))
        except ApiError as exc:
            errors.append(exc.message)
    if errors:
        raise EngineeringGitHubError('ENG_GIT_FAILED', '; '.join(errors))


async def validate_checkout(repo: dict, commits: set[str]) -> None:
    r = _repo(repo)
    await scoped_remote(r)
    for sha in commits:
        if not _SHA.fullmatch(sha) or (await _git(r['path'], 'cat-file', '-e', sha + '^{commit}', check=False))[0]:
            raise EngineeringGitHubError('ENG_GH_COMMIT', f'Replacement checkout lacks commit {sha}')
    for commit, base, branch in repo.get('_verified', ()):
        await _verify_commit(r, dict(commit=commit, base_sha=base, branch=branch))


async def eligible(repo: dict[str, Any], item: dict[str, Any]) -> bool:
    """Whether an autonomous run may start on the item's issue now: it still exists in this repository (not
    transferred or deleted), is open, is an issue (not a PR), is not locked, and passes repo["filters"]
    (labels: all required; exclude_labels: none present)."""
    r = _repo(repo)
    filters = _filters(r)
    n = item.get("number")
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        return False
    try:
        i = await _api(f"repos/{r['slug']}/issues/{n}")
    except ApiError as exc:
        if re.search(r"HTTP 4(04|10)", exc.message):
            return False
        raise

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
    return (not it.get('pr_number') or pr['number'] == it['pr_number']) and marker(it['id']) in (pr.get('body') or '') and (
        not pr.get('isCrossRepository') and pr.get('headRefName') == it['branch'])


def _verified_pr(r: dict, it: dict, pr: dict) -> bool:
    """H. Positive confirmations always verify ownership, target and PR head, never the merge commit."""
    return (_ours(pr, it) and pr['baseRefName'] == r['base'] and bool(it['commit'])
            and pr['headRefOid'] == it['commit'])


def _pulls_path(r: dict[str, Any], branch: str) -> str:
    return f"repos/{r['slug']}/pulls?state=all&head={quote(r['slug'].split('/')[0] + ':' + branch, safe=':/')}"


def _target(r: dict, pr: dict) -> None:
    if pr.get("baseRefName") != r["base"]:
        raise EngineeringGitHubError("ENG_GH_BASE", f"PR #{pr['number']} targets {pr.get('baseRefName')!r}; "
                                     f"verified for {r['base']}. Restore its base and refresh.",
                                     {"pr_base": pr.get("baseRefName") or ""})


async def _rest_view(r: dict[str, Any], number: int) -> dict[str, Any]:
    return _rest_pr(await _api(f"repos/{r['slug']}/pulls/{int(number)}"), r["slug"])


async def _find(r: dict, it: dict) -> dict | None:
    """Use the recorded/selected number or require exactly one marked PR across all branch history."""
    if it["pr_number"]:
        pr = await _rest_view(r, it["pr_number"])
        prs = [pr]
    else:
        rows = await _pages(_pulls_path(r, it['branch']))
        prs = [_rest_pr(x, r['slug']) for x in rows]
    if not prs:
        return None
    return _identify(prs, it)


def _identify(prs, it):
    if len(prs) != 1 or not _ours(prs[0], it):
        candidates = [dict(pr_number=p['number'], pr_url=p['url'], pr_state=p['state'].lower(),
                           head_sha=p['headRefOid'], pr_base=p['baseRefName'], marked=_ours(p, it))
                      for p in sorted(prs, key=lambda row: row['number'])]
        seen = ', '.join(f"#{p['pr_number']} {p['pr_url']} ({p['pr_state']}, head {p['head_sha']})" for p in candidates)
        code = 'ENG_GH_NOT_OURS' if it['pr_number'] else 'ENG_GH_AMBIGUOUS'
        raise EngineeringGitHubError(code, f"Cannot identify the PR for {it['branch']}: {seen}. Expected marker: {marker(it['id'])}",
                                     {'candidates': candidates, 'marker': marker(it['id'])})
    return prs[0]


async def _require_pr(r: dict[str, Any], it: dict[str, Any]) -> dict[str, Any]:
    pr = await _find(r, it)
    if pr is None:
        raise EngineeringGitHubError("ENG_GH_NO_PR", f"item {it['id']} has no pull request on {r['slug']}", status=404)
    return pr


async def _set_draft(r: dict[str, Any], number: int, draft: bool, it: dict) -> None:
    async def reconcile():
        p = _identify([await _rest_view(r, number)], it)
        _target(r, p)
        _same_head(p['headRefOid'], it, number)
        return 'done' if _verified_pr(r, it, p) and p['state'] == 'OPEN' and p['isDraft'] == draft else None

    await _gh(["pr", "ready", str(number), "--repo", r["slug"], *(["--undo"] if draft else [])], repo=r,
              step="draft" if draft else "ready", reconcile=reconcile,
              validate=lambda: _writable(r, it, number, exact=True))


# ---------------------------------------------------------------------- publish

def _body(r: dict[str, Any], it: dict[str, Any]) -> str:
    ev = it.get("evidence")
    if ev not in (None, "", [], {}):
        ev = ev if isinstance(ev, str) else "```json\n" + json.dumps(ev, indent=2, default=str)[:20000] + "\n```"

    def neutral(text: str) -> str:
        return re.sub(r"(?i)\b(close[sd]?|fix(?:es|ed)?|resolve[sd]?)\b(?=\s*:?\s*(?:(?:[\w.-]+/[\w.-]+)?#|https?://github\.com/[\w.-]+/[\w.-]+/issues/)\d+\b)",
                      "Related to", text)

    parts = []
    if it.get("number"):
        parts.append(f"Fixes #{int(it['number'])}")
    if ev:
        parts.append("## Verification\n\n" + neutral(ev.strip())[:30000])
    parts.append(f"Verified commit `{it['commit']}` on base `{r['base']}` at `{it['base_sha']}`.")
    parts.append(marker(it["id"]))
    tail = "\n\n".join(parts)
    desc = neutral((it.get("body") or "").strip())
    return (desc[:MAX_BODY - len(tail) - 2] + "\n\n" + tail).strip()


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
    _guard(r, "push")
    rc, _, err = await _git(r["path"], "push", "--no-follow-tags", "--porcelain", f"--force-with-lease=refs/heads/{it['branch']}:{prior or ''}",
                            remote, f"{it['commit']}:refs/heads/{it['branch']}", check=False)
    after = await _remote_head(r, remote, it["branch"])
    if after != it["commit"]:
        raise EngineeringGitHubError("ENG_GH_PUSH", f"pushing {it['branch']} failed: {err.strip()[-300:] or after}", status=502)


async def _create(r: dict[str, Any], it: dict[str, Any], body: str) -> dict[str, Any]:
    async def reconcile() -> str | None:
        pr = await _publication_pr(r, it)
        if pr and _verified_pr(r, it, pr) and pr['state'] == 'OPEN':
            return pr['url']
        return None

    out = await _gh(["pr", "create", "--repo", r["slug"], "--draft", "--base", r["base"], "--head", it["branch"],
                     "--title", str(it.get("title") or it["branch"])[:250], "--body", body], repo=r, step="create", reconcile=reconcile)
    url = (out.strip().splitlines() or [""])[-1].strip()
    m = re.search(r"/pull/(\d+)", url)
    if not m:
        raise EngineeringGitHubError("ENG_GH_ANSWER", f"gh pr create answered {url[:200]!r}", status=502)
    return {"number": int(m[1]), "url": url}


async def _writable(r: dict, it: dict, number: int, *, exact: bool = False) -> dict:
    owner, name = r["slug"].split("/")
    pr = (await _graphql(PR_QUERY, owner=owner, name=name, number=number))["repository"]["pullRequest"]
    if r.get('_observe') and _ours(pr, it):
        r['_observe'](pr)
    _identify([pr], it)
    _target(r, pr)
    if pr['state'] != 'OPEN':
        raise EngineeringGitHubError('ENG_GH_CLOSED', 'Pull request changed or closed; refresh it.')
    if _queued(pr):
        raise EngineeringGitHubError("ENG_GH_MERGE_QUEUED", "Queued to merge; refresh for confirmation")
    if exact:
        _same_head(pr["headRefOid"], it, number)
    return pr


def _fingerprint(title: str, body: str) -> str:
    return hashlib.sha256((title + '\0' + body.strip()).encode()).hexdigest()


def fingerprint(repo: dict, item: dict) -> str:
    return _fingerprint(str(item.get('title') or item['branch'])[:250], _body(repo, item))


async def _publication_pr(r, it):
    pr = await _find(r, it)
    if pr and r.get('_observe'):
        r['_observe'](pr)
    return pr


async def _branch_head(r: dict, it: dict) -> str | None:
    owner, name = r['slug'].split('/')
    data = await _graphql('''query EngineeringBranch($owner:String!, $name:String!, $ref:String!) {
        repository(owner:$owner,name:$name) { ref(qualifiedName:$ref) { target { oid } } } }''',
        owner=owner, name=name, ref='refs/heads/' + it['branch'])
    ref = data['repository']['ref']
    return ref['target']['oid'] if ref else None


async def publication(repo: dict, item: dict) -> dict:
    """Read-only recovery, including a push without a PR and a partially updated revision."""
    r, it = _repo(repo, local=False), _item(item, commit=False)
    first = await _find(r, it)
    head = await _branch_head(r, it)
    if not first:
        return {'remote_head': head, 'absent': True}
    status, pr = await _status(r, it, first)
    if pr['state'] == 'OPEN' and (not head or head != pr['headRefOid']):
        raise EngineeringGitHubError('ENG_GH_CHANGED', f"PR #{pr['number']} {pr['url']} head {pr['headRefOid']} disagrees with branch {head or 'missing'}; inspect GitHub and refresh")
    if _queued(pr):
        status['merge_queued'] = True
    expected = it['fingerprint'] if 'fingerprint' in it else fingerprint(r, it)
    payload = _fingerprint(pr['title'], pr['body'])
    verified = (status['verified']
                and (head == it['commit'] or (not head and status['pr_state'] in ('merged', 'closed'))))
    complete = (verified and payload == expected
                and (pr['isDraft'] or pr['state'] != 'OPEN' or _queued(pr) or it['published_sha'] == it['commit']))
    if not complete:
        status['payload'] = payload
    if verified and pr['state'] == 'MERGED' and expected and payload != expected:
        status['changed_payload'] = payload
    return {**status, "remote_head": head, "pr_number": pr["number"], "pr_url": pr["url"], "complete": complete}


async def publish(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Create the item's draft PR from its verified commit, or bring the existing one to it. A revision (a commit
    other than item["published_sha"]) also takes the PR back to draft, checked on every call, so an interrupted
    revision is completed by calling again with the same item. Persist the returned published_sha only after this
    returns.

    Returns the confirmed publication observation and published_sha."""
    r, it = _repo(repo), _item(item)
    remote = await scoped_remote(r)
    await _verify_commit(r, it)
    pr = await _publication_pr(r, it)
    if pr:
        _target(r, pr)
        if pr["state"] == "OPEN":
            await _writable(r, it, pr["number"])
    if pr and pr["state"] == "MERGED":
        if pr["headRefOid"] != it["commit"]:
            raise EngineeringGitHubError("ENG_GH_MERGED", f"PR #{pr['number']} was already merged at {pr['headRefOid'][:12]}")
    elif pr and pr["state"] == "CLOSED":
        raise EngineeringGitHubError('ENG_GH_CLOSED', f"PR #{pr['number']} is closed; reopen and refresh or abandon it")
    else:
        await _push(r, remote, it)
        body = _body(r, it)
        if pr is None:
            made = await _create(r, it, body)
            pr = await _writable(r, it, made["number"], exact=True)
        title = str(it.get("title") or it["branch"])[:250]
        fields = []
        if pr["title"] != title:
            fields += ["-f", f"title={title}"]
        if pr["body"].strip() != body.strip():
            fields += ["-f", f"body={body}"]
        if fields:  # (REST: `gh pr edit` in gh 2.46 queries the retired Projects (classic) fields)
            await _writable(r, it, pr["number"], exact=True)
            await _gh(["api", "-X", "PATCH", f"repos/{r['slug']}/pulls/{pr['number']}", *fields], repo=r, step="edit",
                      validate=lambda: _writable(r, it, pr['number'], exact=True))
        if it["published_sha"] != it["commit"]:
            current = await _writable(r, it, pr["number"], exact=True)
            if current["state"] == "OPEN" and not current["isDraft"]:
                await _set_draft(r, pr["number"], True, it)
    observed = await publication(r, {**it, 'pr_number': pr['number']})
    if not observed['complete']:
        raise EngineeringGitHubError('ENG_GH_INCOMPLETE', f"Publication incomplete on PR #{pr['number']} {pr['url']}; inspect GitHub and refresh")
    return {**observed, 'published_sha': it['commit']}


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


def _feedback(d: dict, it: dict) -> list[dict]:
    pr = d["pr"]
    out = []

    def add(node: dict, text: str, head: str = "", **extra) -> None:
        identity = node.get("id") or hashlib.sha256(json.dumps(node, sort_keys=True).encode()).hexdigest()
        out.append({"id": identity, "head": head or pr["headRefOid"], "text": text, **extra})
    for rv in d["reviews"]:
        if rv.get("state") == "CHANGES_REQUESTED":
            who = (rv.get("author") or {}).get("login") or "reviewer"
            add(rv, f"Changes requested by @{who}:\n{(rv.get('body') or '(no summary)').strip()}", (rv.get("commit") or {}).get("oid"))
    for t in d["threads"]:
        if t.get("isResolved") or t.get("isOutdated"):
            continue
        cs = t.get("comments") or {}
        nodes = cs.get("nodes") or []
        text = "\n".join(f"@{(c.get('author') or {}).get('login') or 'reviewer'}: {(c.get('body') or '').strip()}" for c in nodes)
        more = (cs.get("totalCount") or 0) - len(nodes)
        last = nodes[-1] if nodes else t
        add(last, f"Unresolved review thread on {t.get('path') or '?'}:{t.get('line') or '?'}:\n{text}"
                   + (f"\n(+{more} more replies on GitHub)" if more > 0 else ""), (last.get("originalCommit") or {}).get("oid"),
            content=[(c.get('id'), c.get('body')) for c in nodes])
    commits = ((pr.get("commits") or {}).get("nodes")) or []
    since = str((((commits[-1] if commits else {}) or {}).get("commit") or {}).get("committedDate") or "")
    for c in d["comments"]:
        login = (c.get("author") or {}).get("login") or ""
        body = (c.get("body") or "").strip()
        if not body or (c.get('author') or {}).get('__typename') == 'Bot' or marker(it["id"]) in body:
            continue
        if str(c.get("createdAt") or "") > since:
            add(c, f"Comment by @{login}:\n{body}")
    for c in d["checks"]:
        if _check_state(c) == "failed":
            name = c.get("name") or c.get("context") or "check"
            link = c.get("detailsUrl") or c.get("targetUrl") or ""
            bad = str(c.get("conclusion") or c.get("state") or "").lower()
            add(c, f"Check {name} {bad}{f': {link}' if link else ''}", priority=True)
    if pr.get("mergeable") == "CONFLICTING":
        add({"id": "base:" + str(pr.get("baseRefOid"))}, "The branch conflicts with the base: merge the pinned base and verify again.", priority=True)
    elif pr.get("mergeStateStatus") == "BEHIND":
        add({"id": "base:" + str(pr.get("baseRefOid"))}, "The branch is behind the base: merge the pinned base and verify again.", priority=True)
    return out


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
            roll = d['repository']['object'].get('statusCheckRollup')
            if roll is None:
                return None
            rollup['state'] = roll['state']
            return roll['conn'] if roll['conn'] is not None else {}

        out["checks"] = await _connection(CHECKS_QUERY, checks, owner=owner, name=name, oid=pr["headRefOid"])
        out["rollup"] = rollup.get("state")
    return out


async def _status(r: dict[str, Any], it: dict[str, Any], found=None) -> tuple[dict[str, Any], dict[str, Any]]:
    found = found or await _require_pr(r, it)
    d = await _detail(r, found["number"])
    pr = d["pr"]
    fields = ('number', 'state', 'isDraft', 'title', 'body', 'headRefName', 'baseRefName', 'headRefOid')
    changed = [k for k in fields if found[k] != pr[k]]
    if changed or not _ours(pr, it):
        raise EngineeringGitHubError('ENG_GH_CHANGED', f"PR #{found['number']} {found['url']} changed during confirmation ({', '.join(changed) or 'ownership'}); inspect GitHub and refresh")
    state = {"MERGED": "merged", "CLOSED": "closed", "OPEN": None}.get(str(pr.get("state") or ""), "unknown")
    if state == "unknown":
        raise EngineeringGitHubError("ENG_GH_ANSWER", f"PR #{pr.get('number')} is in state {pr.get('state')!r}", status=502)
    if state is None:
        state = "conflict" if pr.get("mergeable") == "CONFLICTING" else "draft" if pr.get("isDraft") else "open"
    events = _feedback(d, it) if pr.get("state") == "OPEN" else []
    return {"pr_base": pr.get("baseRefName") or "", "feedback_events": events, "pr_state": state, "ci": _ci(d["checks"], d["rollup"]),
            'verified': _verified_pr(r, it, pr), 'pr_number': pr['number'], 'pr_url': found['url'],
            "feedback": "\n\n".join(e["text"] for e in events),
            "head_sha": pr.get("headRefOid") or "", "approved": _approved(d)}, pr


async def check_pr(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Where the item's PR stands: pr_state, ci, actionable feedback, head_sha, approved (of that head)."""
    st, pr = await _status(_repo(repo, local=False), _item(item, commit=False))
    if item.get('_track_branch'):
        st['remote_head'] = await _branch_head(repo, item)
    if _queued(pr):
        st["merge_queued"] = True
    return st


# ---------------------------------------------------------------------- ready / merge

def _same_head(head: str, it: dict[str, Any], number: int) -> None:
    if head != it["commit"] or (it.get('require_lease') and it['published_sha'] != head):
        raise EngineeringGitHubError("ENG_GH_HEAD", f"PR #{number} is at {head[:12] or 'nothing'}, not the verified "
                                     f"commit {it['commit'][:12]}; publish the verified commit first")


async def ready(repo: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Mark the item's draft PR ready for review (only at the verified commit). Idempotent.

    Return the verified post-write PR observation."""
    r, it = _repo(repo), _item(item)
    it['require_lease'] = True
    st, pr = await _status(r, it)
    _target(r, pr)
    if st["pr_state"] in ("merged", "closed"):
        raise EngineeringGitHubError(f"ENG_GH_{st['pr_state'].upper()}", f"PR #{pr['number']} is {st['pr_state']}")
    _same_head(st["head_sha"], it, pr["number"])
    if pr.get("isDraft"):
        it['pr_number'] = pr['number']
        await _writable(r, it, pr["number"], exact=True)
        await _set_draft(r, int(pr["number"]), False, it)
        st, pr = await _status(r, it)
        _same_head(st['head_sha'], it, pr['number'])
        if not st['verified'] or pr['state'] != 'OPEN' or pr['isDraft']:
            raise EngineeringGitHubError('ENG_GH_CHANGED', 'GitHub did not confirm ready for review')
    if _queued(pr):
        st['merge_queued'] = True
    return st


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


async def _merge_checks(r: dict, it: dict, *, final=False) -> dict:
    st, pr = await _status(r, it)
    _target(r, pr)
    n = int(pr["number"])
    if final and (pr['state'] != 'OPEN' or pr['isDraft']):
        raise EngineeringGitHubError('ENG_GH_CHANGED', 'Pull request changed or closed; refresh it.')
    if st["pr_state"] == "merged":
        _same_head(st["head_sha"], it, n)
        return pr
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
    return pr


async def merge(repo: dict[str, Any], item: dict[str, Any]) -> dict:
    r, it = _repo(repo), _item(item)
    it['require_lease'] = True
    pr = await _merge_checks(r, it)
    n = it['pr_number'] = int(pr['number'])

    def confirmation(p):
        _target(r, p)
        _same_head(p['headRefOid'], it, n)
        if not _verified_pr(r, it, p):
            raise EngineeringGitHubError('ENG_GH_NOT_OURS', f"Pull request changed or closed; refresh it. Expected marker: {marker(it['id'])}")
        return dict(pr_number=n, pr_url=p['url'], pr_state='merged', pr_base=r['base'], head_sha=p['headRefOid'], verified=True)

    if pr['state'] == 'MERGED':
        return confirmation(pr)
    if pr.get('isDraft'):
        await _set_draft(r, n, False, it)
    method = await _merge_method(r)

    async def merged():
        p = await _require_pr(r, it)
        if p['state'] == 'MERGED':
            confirmation(p)
            return 'done'

    await _gh(["pr", "merge", str(n), "--repo", r["slug"], f"--{method}", "--match-head-commit", it["commit"]],
              repo=r, step="merge", reconcile=merged, validate=lambda: _merge_checks(r, it, final=True))
    after = await _require_pr(r, it)
    _target(r, after)

    if after["state"] == "MERGED":
        return confirmation(after)
    # A successful CLI exit alone does not establish a queue entry. Without a positive observation,
    # a later OPEN result cannot distinguish queue removal from a still-pending request.
    latest, current = await _status(r, it)
    _target(r, current)
    _same_head(latest["head_sha"], it, n)
    if latest["pr_state"] == "merged":
        return confirmation(current)
    if _queued(current):
        raise EngineeringGitHubError("ENG_GH_MERGE_QUEUED", f"GitHub queued PR #{n} to merge", status=202)
    raise EngineeringGitHubError("GH_UNCERTAIN", f"GitHub has not confirmed merge or queue entry for PR #{n}", status=502)
