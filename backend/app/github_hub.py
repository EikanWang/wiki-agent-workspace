"""GitHub review hub: the pull requests waiting for the server owner's review, next to the wikis.

Data comes from GitHub through the server user's own `gh` CLI login (GraphQL), so no extra credentials are needed.
Only the *owner* may see it: a browser signed in with "Continue with GitHub" as the account `gh` is logged in as.
Everyone else (token logins, other GitHub accounts) gets 403 — the queue can include private repositories.

The queue merges paginated review-request and mention searches (with reviews, checks and size inline) and is cached for
CACHE_SECONDS, because GitHub's search API allows only 30 requests per minute.
"""

from __future__ import annotations

import asyncio
import json
import re
import logging
import shutil  # noqa: F401 - (tests replace shutil.which here; gh_limits uses the same module)
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from .agent_prefs import AgentConfig, config_dict
from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError
from .kv import kv_get, kv_put

log = logging.getLogger("waw.github")

CACHE_SECONDS = 120
PAGE_SIZE = 40  # GitHub answers 502 (timeout) for 100 PRs with reviews/checks/labels inline
MAX_PRS = 500
OWNER_CACHE_SECONDS = 600

router = APIRouter()

# what the review list shows of a PR (in the queue search, and per PR for the code-owned ones)
PR_FIELDS = """
        number title url state isDraft createdAt updatedAt additions deletions changedFiles reviewDecision
        author { login }
        headRefOid
        mine: reviews(author: $me, last: 10) { nodes { state submittedAt commit { oid } } }
        others: reviews(last: 20) { nodes { submittedAt author { __typename login } } }
        comments(last: 30) { nodes { createdAt author { __typename login } } }
        timelineItems(itemTypes: [REVIEW_REQUESTED_EVENT], last: 8) { nodes { ... on ReviewRequestedEvent {
          createdAt actor { login ... on User { company } } requestedReviewer { __typename ... on User { login } ... on Team { slug } } } } }
        repository { nameWithOwner isPrivate }
        labels(first: 6) { nodes { name color } }
        reviewRequests(first: 20) { nodes { requestedReviewer { __typename ... on User { login } ... on Team { slug name } } } }
        commits(last: 1) { nodes { commit { committedDate statusCheckRollup { state } } } }
        copilot: reviews(author: "copilot-pull-request-reviewer[bot]") { totalCount }
"""

REVIEW_QUERY = """
query ReviewQueue($q: String!, $after: String, $n: Int!, $me: String!) {
  rateLimit { remaining resetAt }
  search(query: $q, type: ISSUE, first: $n, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes {
      ... on PullRequest {""" + PR_FIELDS + """      }
    }
  }
}
"""

OWNED_BATCH = 20  # code-owned PRs read per request


def owned_query(numbers: list[int]) -> str:
    """The review-list fields of some PRs of one repository (aliases p<number>)."""
    body = "\n".join(f"    p{n}: pullRequest(number: {int(n)}) {{{PR_FIELDS}    }}" for n in numbers)
    return ("query CodeownedPrs($owner: String!, $name: String!, $me: String!) {\n  rateLimit { remaining resetAt }\n"
            f"  repository(owner: $owner, name: $name) {{\n{body}\n  }}\n}}\n")


# ---------------------------------------------------------------------- gh access (replaceable in tests)

# the central rate-limit management (gh_limits): every call below goes through it
from . import gh_limits  # noqa: E402

RATE = gh_limits.LIMITER


def _run_gh(args: list[str], timeout: float = 60, *, partial_json: bool = False, mutation: bool = False, reconcile=None) -> str:
    """Run gh (under the rate limiter). partial_json: GraphQL answers with data *and* errors make gh exit 1; return
    that JSON anyway."""
    res = gh_limits.run_gh(args, timeout=timeout, mutation=mutation, reconcile=reconcile, dedupe=not mutation)
    if res.rc != 0 and partial_json and res.out.strip().startswith("{") and '"data"' in res.out:
        return res.out
    gh_limits.raise_for(res)
    return res.out


def gh_graphql(query: str, variables: dict[str, Any], reconcile=None) -> dict[str, Any]:
    mutation = query.lstrip().startswith("mutation")
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        if v is None:
            continue
        args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]  # -F: typed (Int), -f: string
    data = json.loads(_run_gh(args, partial_json=True, mutation=mutation, reconcile=reconcile))
    errors = data.get("errors") or []
    if errors and not data.get("data"):
        raise ApiError(502, "GH_ERROR", "; ".join(e.get("message", "") for e in errors)[:300])
    out = data["data"]
    # partial answers: e.g. PRs in an organization that enforces SAML SSO the token is not authorized for come back
    # as null nodes with a FORBIDDEN error — keep the rest, and say how many are hidden and why
    out["_errors"] = [{"type": e.get("type"), "message": e.get("message", "")[:200]} for e in errors]
    return out


_owner: tuple[float, str] | None = None


def gh_owner() -> str:
    """The GitHub login the server's gh CLI uses (cached); "" if gh is missing or logged out."""
    global _owner
    if _owner and time.time() - _owner[0] < OWNER_CACHE_SECONDS:
        return _owner[1]
    try:
        login = _run_gh(["api", "user", "--jq", ".login"], timeout=20).strip()
    except ApiError:
        login = ""
    _owner = (time.time(), login)
    RATE.set_identity(login)
    return login


_mine: dict[str, tuple[str, str | None, float]] = {}  # "o/r#n" -> (when, review state, epoch) of your review / comment here
MINE_SECONDS = 1800


def note_mine(owner: str, repo: str, number: int, review_state: str | None = None) -> None:
    """You just reviewed / commented: the Reviews list shows it at once (category "Commented, nothing new"), even
    before GitHub's next answer says so — and an older answer cannot move it back."""
    now = time.time()
    _mine[f"{owner}/{repo}#{number}".lower()] = (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), review_state, now)
    for k in [k for k, v in _mine.items() if now - v[2] > MINE_SECONDS]:
        _mine.pop(k, None)


def with_mine(p: dict[str, Any]) -> dict[str, Any]:
    hit = _mine.get(f"{p['repo']}#{p['number']}".lower())
    if not hit or (p.get("my_last_at") or "") >= hit[0]:
        return p
    at, state, _ = hit
    out = {**p, "my_activity": "quiet", "my_last_at": at, "since_mine": []}
    out.pop("talk_since_mine", None)
    if state:
        out["my_review"] = state
        if state == "APPROVED":
            out.update(approved_no_news=True, since_approval=[])
    return out


def _hooks(ctx: AppContext) -> tuple[Callable[[str, dict], dict], Callable[[], str]]:
    return ctx.extra.get("gh_graphql", gh_graphql), ctx.extra.get("gh_owner", gh_owner)


# ---------------------------------------------------------------------- access

async def hub_status(ctx: AppContext, request: Request) -> dict[str, Any]:
    _, owner_fn = _hooks(ctx)
    owner = await asyncio.to_thread(owner_fn)
    ident = ctx.auth.identity_for_request(request) or ""
    if not owner:
        return {"available": False, "owner": None, "reason": "gh_unavailable"}
    if ident.lower() != f"github:{owner}".lower():
        return {"available": False, "owner": owner, "reason": "not_owner"}
    return {"available": True, "owner": owner, "reason": None}


async def require_owner(request: Request, ctx: AppContext = Depends(require_auth)) -> tuple[AppContext, str]:
    """(context, owner login) — or 403/503. ctx.extra is shared by all requests, so nothing is stored there."""
    st = await hub_status(ctx, request)
    if not st["available"]:
        if st["reason"] == "gh_unavailable":
            raise ApiError(503, "GH_UNAVAILABLE", "GitHub is not available on this server (gh missing or logged out)")
        raise ApiError(403, "NOT_GITHUB_OWNER", f"only {st['owner']} signed in with GitHub can see the review queue")
    return ctx, st["owner"]


# ---------------------------------------------------------------------- queue

def _ci(pr: dict[str, Any]) -> str | None:
    nodes = (pr.get("commits") or {}).get("nodes") or []
    roll = ((nodes[0] or {}).get("commit") or {}).get("statusCheckRollup") if nodes else None
    return (roll or {}).get("state")  # SUCCESS | FAILURE | ERROR | PENDING | EXPECTED | None


def normalize(pr: dict[str, Any], owner: str) -> dict[str, Any]:
    requested_user = False
    teams: list[str] = []
    for n in (pr.get("reviewRequests") or {}).get("nodes") or []:
        r = (n or {}).get("requestedReviewer") or {}
        if r.get("__typename") == "User" and (r.get("login") or "").lower() == owner.lower():
            requested_user = True
        elif r.get("__typename") == "Team":
            teams.append(r.get("slug") or r.get("name") or "")
    return {
        "repo": pr["repository"]["nameWithOwner"], "private": bool(pr["repository"].get("isPrivate")),
        "number": pr["number"], "title": pr["title"], "url": pr["url"], "draft": bool(pr.get("isDraft")),
        "author": (pr.get("author") or {}).get("login"), "created_at": pr.get("createdAt"), "updated_at": pr.get("updatedAt"),
        "additions": pr.get("additions", 0), "deletions": pr.get("deletions", 0), "changed_files": pr.get("changedFiles", 0),
        "review_decision": pr.get("reviewDecision"), "ci": _ci(pr), "head_sha": pr.get("headRefOid"),
        "copilot_reviews": _copilot_reviews(pr),
        "labels": [{"name": lb["name"], "color": lb.get("color")} for lb in (pr.get("labels") or {}).get("nodes") or []],
        "requested": "you" if requested_user else ("team" if teams else "you"), "teams": teams,
        "state": pr.get("state") or "OPEN", **_requester(pr, owner), **_approval(pr, owner), **_activity(pr, owner),
    }


# Not people: their comments are no news for a reviewer (CI, merge and CLA bots; after ai_tools ignored_authors)
BOT_LOGINS = {"pytorchmergebot", "pytorch-bot", "facebook-github-bot", "linux-foundation-easycla", "github-actions", "dependabot",
              "codecov", "netlify", "vercel", "copilot-pull-request-reviewer", "copilot-swe-agent"}


def is_bot(author: dict[str, Any] | None) -> bool:
    a = author or {}
    login = (a.get("login") or "").lower()
    return a.get("__typename") == "Bot" or not login or login.endswith("[bot]") or login in BOT_LOGINS


def _approval(pr: dict[str, Any], owner: str) -> dict[str, Any]:
    """Your latest review, and whether anything happened since you approved: new commits, a review or comment from
    a person (bots and GitHub Actions do not count), or a new request for your review."""
    mine = [n for n in (pr.get("mine") or {}).get("nodes") or [] if n and n.get("state") != "PENDING"]  # not a draft on github.com
    if not mine:
        return {"my_review": None, "approved_no_news": False}
    # your standing verdict: the latest approve / request changes / dismissal (a later plain comment does not undo it)
    verdicts = [n for n in mine if n.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")]
    last = verdicts[-1] if verdicts else mine[-1]
    state, at = last.get("state"), last.get("submittedAt") or ""
    if state != "APPROVED" or not at:
        return {"my_review": state, "approved_no_news": False}
    new_commits = bool(pr.get("headRefOid")) and ((last.get("commit") or {}).get("oid") or "") != pr.get("headRefOid")
    me = owner.lower()

    def news(at2: str | None, author: dict[str, Any] | None) -> bool:
        return bool(at2 and at2 > at and not is_bot(author) and (author or {}).get("login", "").lower() != me)

    talk = any(news(n.get("submittedAt"), n.get("author")) for n in (pr.get("others") or {}).get("nodes") or [] if n) or \
        any(news(n.get("createdAt"), n.get("author")) for n in (pr.get("comments") or {}).get("nodes") or [] if n)
    re_requested = any((n or {}).get("createdAt", "") > at and ((n or {}).get("requestedReviewer") or {}).get("login", "").lower() == me
                       for n in (pr.get("timelineItems") or {}).get("nodes") or [])
    return {"my_review": state, "approved_no_news": not (new_commits or talk or re_requested),
            "since_approval": [x for x, on in (("new commits", new_commits), ("new comments", talk), ("review requested again", re_requested)) if on]}


def _activity(pr: dict[str, Any], owner: str) -> dict[str, Any]:
    """Where a PR stands for you as a reviewer, for ordering the queue:
    `todo` — you have not reviewed or commented yet; `news` — you did, and since your latest review / comment there
    are new commits, your review was requested again, or a person (not a bot) addressed you: replied in a review
    thread you wrote in, @mentioned you or quoted you; `quiet` — you did and nothing of that happened since.

    Whether people's later reviews / comments address you needs their text, which the queue query does not read:
    such a PR is `news` ("new comments") with `talk_since_mine` set until classify_addressed reads them."""
    me = owner.lower()
    mine = [n for n in (pr.get("mine") or {}).get("nodes") or [] if n and n.get("state") != "PENDING" and n.get("submittedAt")]
    comments = [n for n in (pr.get("comments") or {}).get("nodes") or [] if n]
    my_comments = [n["createdAt"] for n in comments if n.get("createdAt") and ((n.get("author") or {}).get("login") or "").lower() == me]
    times = [n["submittedAt"] for n in mine] + my_comments
    head0 = ((((pr.get("commits") or {}).get("nodes") or [None])[0] or {}).get("commit") or {})
    human = [n.get("submittedAt") for n in (pr.get("others") or {}).get("nodes") or [] if n and not is_bot(n.get("author"))
             and ((n.get("author") or {}).get("login") or "").lower() != me]
    human += [n.get("createdAt") for n in comments if not is_bot(n.get("author")) and ((n.get("author") or {}).get("login") or "").lower() != me]
    human += [head0.get("committedDate")]
    human += [(n or {}).get("createdAt") for n in (pr.get("timelineItems") or {}).get("nodes") or []
              if ((n or {}).get("requestedReviewer") or {}).get("login", "").lower() == me]
    last_human = max([t for t in human if t], default=None)  # people's latest activity (deferrals end on it)
    if not times:
        return {"my_activity": "todo", "my_last_at": None, "since_mine": [], "last_activity_at": last_human}
    last = max(times)

    def news(at: str | None, author: dict[str, Any] | None) -> bool:
        return bool(at and at > last and not is_bot(author) and ((author or {}).get("login") or "").lower() != me)

    reviews = any(news(n.get("submittedAt"), n.get("author")) for n in (pr.get("others") or {}).get("nodes") or [] if n)
    talk = any(news(n.get("createdAt"), n.get("author")) for n in comments)
    head = ((((pr.get("commits") or {}).get("nodes") or [None])[0] or {}).get("commit") or {})
    latest_review = max(mine, key=lambda n: n["submittedAt"]) if mine else None
    new_commits = bool(head.get("committedDate") and head["committedDate"] > last) or bool(
        latest_review and latest_review["submittedAt"] == last and pr.get("headRefOid")
        and ((latest_review.get("commit") or {}).get("oid") or pr["headRefOid"]) != pr["headRefOid"])
    re_requested = any((n or {}).get("createdAt", "") > last and ((n or {}).get("requestedReviewer") or {}).get("login", "").lower() == me
                       for n in (pr.get("timelineItems") or {}).get("nodes") or [])
    since = [x for x, on in (("new commits", new_commits), ("review requested again", re_requested)) if on]
    out = {"my_activity": "news" if since else "quiet", "my_last_at": last, "since_mine": since, "last_activity_at": last_human}
    if not since and (reviews or talk):
        out.update(my_activity="news", since_mine=["new comments"], talk_since_mine=True)
    return out


# "Meta" for prioritising review requests: the Company of the requester's GitHub profile. (An email is matched too
# when one is given, but the review query cannot ask for it: that needs the read:user scope, which the server's gh
# login does not have. maintainers.py says who actually maintains a repository.)
META_COMPANY = ("meta", "facebook")
META_EMAIL = ("@meta.com", "@fb.com")


def _requester(pr: dict[str, Any], owner: str) -> dict[str, Any]:
    """Who asked the owner for this review (latest request), and whether it is a priority requester."""
    by, company, meta, at = None, None, False, None
    for n in (pr.get("timelineItems") or {}).get("nodes") or []:
        rv = (n or {}).get("requestedReviewer") or {}
        if rv.get("__typename") == "User" and (rv.get("login") or "").lower() == owner.lower():
            a = n.get("actor") or {}
            by, company = a.get("login") or by, a.get("company") or None
            email = (a.get("email") or "").lower()
            meta = any(m in (company or "").lower() for m in META_COMPANY) or email.endswith(META_EMAIL)
            at = max(at or "", n.get("createdAt") or "") or None
    # requested_me_at: when you were last added as a reviewer (a hidden PR comes back after that)
    return {"requested_by": by, "requested_by_company": company, "requested_by_meta": meta, "requested_me_at": at}


def fetch_queue(graphql: Callable[[str, dict], dict], owner: str) -> dict[str, Any]:
    by_pr: dict[tuple[str, int], dict[str, Any]] = {}
    hidden = 0
    problems: list[dict[str, Any]] = []
    total = 0
    rate = None
    truncated = False
    partial: list[str] = []  # mention searches GitHub kept failing on: the queue is shown without (the rest of) them
    for qualifier, source in (("review-requested:@me", "review_requested"), ("mentions:@me", "mentioned"),
                              (f'"@{owner}" in:comments', "mentioned")):
        after = None
        size = PAGE_SIZE
        fetched = 0
        source_total = 0
        while fetched < MAX_PRS:
            try:
                d = graphql(REVIEW_QUERY, {"q": f"is:pr is:open archived:false {qualifier}", "after": after, "n": size, "me": owner})
            except ApiError as exc:
                if exc.code == "GH_BUSY" and size > 10:
                    size //= 2
                    continue
                if source == "review_requested" or exc.code in ("GH_RATE_LIMITED", "GH_AUTH"):
                    raise
                log.warning("review queue: %s search: %s", qualifier, exc.message)
                partial.append(qualifier)
                truncated = True
                break
            search = d["search"]
            source_total = search["issueCount"]
            rate = d.get("rateLimit")
            fetched += len(search["nodes"])
            for node in search["nodes"]:
                if not node or not node.get("number"):
                    hidden += 1
                    continue
                item = normalize(node, owner)
                if item["state"] != "OPEN":
                    continue
                key = (item["repo"].lower(), item["number"])
                if key in by_pr:
                    by_pr[key][source] = True
                    total -= 1
                else:
                    item.update(review_requested=source == "review_requested", mentioned=source == "mentioned")
                    if source == "mentioned" and not any(
                        (request.get("requestedReviewer") or {}).get("login", "").lower() == owner.lower()
                        for request in (node.get("reviewRequests") or {}).get("nodes") or []
                    ):
                        item["requested"] = None
                    by_pr[key] = item
            for error in d.get("_errors") or []:
                if error not in problems:
                    problems.append(error)
            if not search["pageInfo"]["hasNextPage"]:
                break
            after = search["pageInfo"]["endCursor"]
        total += source_total
        truncated |= fetched < source_total
    saml = any("SAML" in (e.get("message") or "") for e in problems)
    note = None
    if hidden:
        note = (f"{hidden} PR(s) are hidden: they are in an organization that requires SAML single sign-on for this token. "
                "Authorize it once: run `gh auth refresh -h github.com` in a terminal, or on github.com → Settings → "
                "Applications → Authorized OAuth Apps → GitHub CLI → Grant for that organization."
                if saml else f"{hidden} PR(s) could not be read: {problems[0]['message'] if problems else 'unknown reason'}")
    if partial:
        note = ((note + " ") if note else "") + (
            "GitHub kept timing out on the search for PRs that mention you, so some of them may be missing; ↻ to try again.")
    return {"items": list(by_pr.values()), "total": total, "hidden": hidden, "note": note,
            "truncated": truncated, "rate_limit": rate}


# Who @mentioned you in a PR that does not request your review: a person, or only a bot (pytorch-bot replaces the
# author's "cc" line with the subscribers of the PR's labels). Read from the description's edit history (who wrote
# each version) and the comments, reviews and review comments; "cc'd by bot" PRs are kept apart (hidden by default).
MENTION_BATCH = 10
MENTION_EDITS = 40
_MENTION_AUTHOR = "createdAt author { __typename login }"
MENTION_FIELDS = f"""
        updatedAt body {_MENTION_AUTHOR}
        userContentEdits(first: {MENTION_EDITS}) {{ totalCount nodes {{ diff editedAt editor {{ __typename login }} }} }}
        comments(last: 100) {{ nodes {{ body {_MENTION_AUTHOR} }} }}
        reviews(last: 40) {{ nodes {{ body {_MENTION_AUTHOR} comments(first: 30) {{ nodes {{ body {_MENTION_AUTHOR} }} }} }} }}
"""


def mention_query(numbers: list[int]) -> str:
    body = "\n".join(f"    p{n}: pullRequest(number: {int(n)}) {{{MENTION_FIELDS}    }}" for n in numbers)
    return ("query MentionWho($owner: String!, $name: String!) {\n  rateLimit { remaining resetAt }\n"
            f"  repository(owner: $owner, name: $name) {{\n{body}\n  }}\n}}\n")


def _mention_lines(text: str | None, owner: str) -> set[str]:
    """The lines of the text with `@owner`, outside quoted lines ("> …", someone quoting a cc line is not a mention),
    whitespace-normalized."""
    pat = re.compile(rf"(?<![\w/-])@{re.escape(owner)}(?![\w-])", re.I)
    return {" ".join(line.split()) for line in (text or "").splitlines() if not line.lstrip().startswith(">") and pat.search(line)}


def _mentions(text: str | None, owner: str) -> bool:
    return bool(_mention_lines(text, owner))


# Bump when mention_by changes: answers kept from older rules are worked out again.
MENTION_RULES = 4


def mention_by(node: dict[str, Any], owner: str) -> dict[str, Any]:
    """{"by": "person", "who": login} when a person wrote the mention, else {"by": "bot"}."""
    return _mention_scan(node, owner)[0]


def _mention_scan(node: dict[str, Any], owner: str) -> tuple[dict[str, Any], list[str]]:
    """(mention_by's answer, every person who mentioned you directly, in order). With a person the answer has also
    `last_at` / `last_who`: the latest time someone other than you mentioned you directly (a hidden PR comes back after it).

    A person's version of the description counts only when it brings in a line with the mention that was not in the
    version before *and* that no bot wrote earlier: ghstack rewrites the description of every PR of a stack on each push,
    dropping pytorch-bot's cc line and bringing it back later, edited by the author."""
    me = owner.lower()
    first: list[str | None] = []
    people: list[str] = []
    last: tuple[str, str | None] | None = None

    def person(who: str | None, at: str | None) -> None:
        nonlocal last
        if not first:
            first.append(who)
        if who and who.lower() != me and who.lower() not in (x.lower() for x in people):
            people.append(who)
        if at and (who or "").lower() != me and (last is None or at > last[0]):
            last = (at, who)

    edits = (node.get("userContentEdits") or {})
    versions = list(reversed(edits.get("nodes") or []))  # GitHub lists the newest first
    if versions:
        before: set[str] = set()  # also when older versions were not read: the first one read counts as new
        by_bot: set[str] = set()
        for v in versions:
            now = _mention_lines(v.get("diff"), owner)
            if is_bot(v.get("editor")):
                by_bot |= now
            elif now - before - by_bot:
                person((v.get("editor") or {}).get("login"), v.get("editedAt"))
            before = now
    elif _mentions(node.get("body"), owner) and not is_bot(node.get("author")):
        person((node.get("author") or {}).get("login"), node.get("createdAt"))
    texts = list((node.get("comments") or {}).get("nodes") or [])
    for r in (node.get("reviews") or {}).get("nodes") or []:
        texts += [r, *((r.get("comments") or {}).get("nodes") or [])]
    for t in texts:
        if t and _mentions(t.get("body"), owner) and not is_bot(t.get("author")):
            person((t.get("author") or {}).get("login"), t.get("createdAt"))
    if not first:
        return {"by": "bot"}, people
    out: dict[str, Any] = {"by": "person", "who": first[0]}
    if last:
        out.update(last_at=last[0], last_who=last[1])
    return out, people


def mention_key(owner: str) -> str:
    return f"github:mention_by:{owner.lower()}"


def classify_mentions(graphql: Callable[[str, dict], dict], owner: str, items: list[dict[str, Any]],
                      known: dict[str, dict[str, Any]], also: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """Who mentioned the owner in the PRs that mention them (review requested or not; `also`: kept for the callers,
    PRs you hid) (`known`: earlier answers, reused while a PR has not changed). Sets `mention_by` (and `mention_who`)
    on the PRs that only mention you, `mentioned_by` (every person who mentioned you directly, for the priority rules)
    and `mentioned_at` / `mentioned_at_by` (the latest direct mention by someone else) on all of them; returns the
    answers to keep. A PR that could not be read counts as mentioned by a
    person (shown)."""
    out: dict[str, dict[str, Any]] = {}
    todo: dict[str, list[dict[str, Any]]] = {}
    for p in items:
        if not p.get("mentioned"):
            continue
        key = f"{p['repo']}#{p['number']}".lower()
        hit = known.get(key)
        if hit and hit.get("updated_at") == p.get("updated_at") and hit.get("rules") == MENTION_RULES:
            out[key] = hit
        else:
            todo.setdefault(p["repo"], []).append(p)
    for repo, prs in todo.items():
        o, name = repo.split("/")
        i, size = 0, MENTION_BATCH
        while i < len(prs):
            part = prs[i:i + size]
            try:
                d = graphql(mention_query([p["number"] for p in part]), {"owner": o, "name": name})
            except ApiError as exc:
                if exc.code == "GH_BUSY" and size > 1:
                    size = max(1, size // 2)
                    continue
                log.warning("who mentioned you: %s: %s", repo, exc.message)
                i += len(part)
                continue
            except Exception:  # noqa: BLE001 — unreadable: shown as a mention by a person
                log.exception("who mentioned you: %s", repo)
                i += len(part)
                continue
            r = (d or {}).get("repository") or {}
            for p in part:
                node = r.get(f"p{p['number']}")
                if node:
                    by, people = _mention_scan(node, owner)
                    out[f"{p['repo']}#{p['number']}".lower()] = {**by, "people": people, "updated_at": p.get("updated_at"), "rules": MENTION_RULES}
            i += len(part)
    for p in items:
        hit = out.get(f"{p['repo']}#{p['number']}".lower())
        if hit and p.get("mentioned") and not p.get("review_requested"):
            p["mention_by"] = hit["by"]
            if hit.get("who"):
                p["mention_who"] = hit["who"]
        if hit and hit.get("people"):
            p["mentioned_by"] = hit["people"]
        if hit and hit.get("last_at"):
            p.update(mentioned_at=hit["last_at"], mentioned_at_by=hit.get("last_who"))
    return out


# Whether people's reviews / comments after yours address you (a reply in a review thread you wrote in, an @mention,
# a quote of your text): read only for the PRs where people wrote after you and nothing else (commits, a new review
# request) already says there is news.
ADDRESSED_BATCH = 10
_TALK_AUTHOR = "author { __typename login }"
ADDRESSED_FIELDS = f"""
        comments(last: 60) {{ nodes {{ body createdAt {_TALK_AUTHOR} }} }}
        reviews(last: 40) {{ nodes {{ body submittedAt {_TALK_AUTHOR} }} }}
        reviewThreads(last: 50) {{ nodes {{ comments(first: 50) {{ nodes {{ body createdAt publishedAt {_TALK_AUTHOR} }} }} }} }}
"""
# Bump when addressed() changes: answers kept from older rules are worked out again.
ADDRESSED_RULES = 1
QUOTE_MIN = 10  # a shorter quoted text counts only when it is the whole of one of your comments


def addressed_query(numbers: list[int]) -> str:
    body = "\n".join(f"    p{n}: pullRequest(number: {int(n)}) {{{ADDRESSED_FIELDS}    }}" for n in numbers)
    return ("query AddressedToYou($owner: String!, $name: String!) {\n  rateLimit { remaining resetAt }\n"
            f"  repository(owner: $owner, name: $name) {{\n{body}\n  }}\n}}\n")


def _plain(text: str | None) -> str:
    """Text compared for quotes: no Markdown emphasis / code marks, whitespace-normalized, lower case."""
    return " ".join(re.sub(r"[*_`~]", "", text or "").split()).lower()


def _quotes(text: str | None, mine: list[str]) -> bool:
    """Whether the text quotes ("> …" lines) one of your texts (`mine`: _plain of each)."""
    blocks: list[list[str]] = []
    prev = False
    for line in (text or "").splitlines():
        s = line.lstrip()
        if s.startswith(">"):
            if not prev:
                blocks.append([])
            blocks[-1].append(_plain(s.lstrip("> ")))
        prev = s.startswith(">")
    for b in blocks:
        for q in [" ".join(x for x in b if x), *b]:  # the whole quote, or one of its lines
            if q and any(q in m if len(q) >= QUOTE_MIN else q == m for m in mine):
                return True
    return False


def addressed(node: dict[str, Any], owner: str, since: str) -> list[str]:
    """What people (not bots, not you) wrote after `since` that is addressed to you: "replies to you" (a comment in a
    review thread you wrote in), "mentions you" (@you outside quoted lines), "quotes you" (a "> …" quote of your text)."""
    me = owner.lower()

    def who(t: dict[str, Any]) -> str:
        return ((t.get("author") or {}).get("login") or "").lower()

    threads = [[c for c in (t.get("comments") or {}).get("nodes") or [] if c] for t in (node.get("reviewThreads") or {}).get("nodes") or [] if t]
    texts = [(c, c.get("createdAt"), False) for c in (node.get("comments") or {}).get("nodes") or [] if c]
    texts += [(r, r.get("submittedAt"), False) for r in (node.get("reviews") or {}).get("nodes") or [] if r]
    for cs in threads:
        yours = any(who(c) == me for c in cs)
        texts += [(c, c.get("publishedAt") or c.get("createdAt"), yours) for c in cs]
    mine = [x for x in (_plain(t.get("body")) for t, _, _ in texts if who(t) == me) if x]
    reply = mention = quote = False
    for t, at, in_yours in texts:
        if not at or at <= since or is_bot(t.get("author")) or who(t) == me:
            continue
        reply |= in_yours
        mention |= _mentions(t.get("body"), owner)
        quote |= _quotes(t.get("body"), mine)
    return [x for x, on in (("replies to you", reply), ("mentions you", mention), ("quotes you", quote)) if on]


def addressed_key(owner: str) -> str:
    return f"github:addressed:{owner.lower()}"


def classify_addressed(graphql: Callable[[str, dict], dict], owner: str, items: list[dict[str, Any]],
                       known: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Settle the PRs where people wrote after your latest review / comment (`talk_since_mine`): `news` with what
    addresses you, or `quiet` when nothing does (`known`: earlier answers, reused while a PR and your latest activity
    have not changed). Returns the answers to keep. A PR that could not be read stays `news` ("new comments")."""
    out: dict[str, dict[str, Any]] = {}
    todo: dict[str, list[dict[str, Any]]] = {}
    for p in items:
        if not p.get("talk_since_mine"):
            continue
        key = f"{p['repo']}#{p['number']}".lower()
        hit = known.get(key)
        if hit and hit.get("updated_at") == p.get("updated_at") and hit.get("since") == p.get("my_last_at") \
                and hit.get("rules") == ADDRESSED_RULES:
            out[key] = hit
        elif key not in out:
            todo.setdefault(p["repo"], []).append(p)
    stop = False
    for repo, prs in todo.items():
        o, name = repo.split("/")
        i, size = 0, ADDRESSED_BATCH
        while i < len(prs) and not stop:
            part = prs[i:i + size]
            try:
                d = graphql(addressed_query([p["number"] for p in part]), {"owner": o, "name": name})
            except ApiError as exc:
                if exc.code == "GH_BUSY" and size > 1:
                    size = max(1, size // 2)
                    continue
                log.warning("addressed to you: %s: %s", repo, exc.message)
                stop = exc.code in ("GH_RATE_LIMITED", "GH_AUTH")
                i += len(part)
                continue
            except Exception:  # noqa: BLE001 — unreadable: stays news
                log.exception("addressed to you: %s", repo)
                i += len(part)
                continue
            r = (d or {}).get("repository") or {}
            for p in part:
                node = r.get(f"p{p['number']}")
                if node:
                    out[f"{p['repo']}#{p['number']}".lower()] = {"labels": addressed(node, owner, p["my_last_at"]), "updated_at": p.get("updated_at"),
                                                                 "since": p.get("my_last_at"), "rules": ADDRESSED_RULES}
            i += len(part)
    for p in items:
        hit = out.get(f"{p['repo']}#{p['number']}".lower()) if p.get("talk_since_mine") else None
        if hit is not None:
            p.pop("talk_since_mine", None)
            p.update(my_activity="news" if hit["labels"] else "quiet", since_mine=list(hit["labels"]))
    return out


# Copilot's code review: its threads whose first comment is a must-fix ("[P0] …", "[P1] …", "… Must fix: …") are for
# the author to address first. A PR with such a thread unresolved (outdated ones too) waits for its author: it leaves
# the categories (and the badge) for "Waiting for the author (Copilot)" until they are all resolved. The queue query
# only counts Copilot's reviews; the threads are read by a follow-up query for the PRs it reviewed.
COPILOT_LOGINS = {"copilot-pull-request-reviewer", "copilot-pull-request-reviewer[bot]", "copilot"}
COPILOT_BATCH = 10
COPILOT_RULES = 1  # bump when the must-fix rule changes: answers kept from older rules are worked out again
COPILOT_RECHECK_SECONDS = 1800  # resolving a thread may not change the PR's updatedAt: a blocked PR is read again after this
COPILOT_FIELDS = """
        reviewThreads(last: 100) { nodes { isResolved isOutdated path line comments(first: 1) { nodes { author { login } body url } } } }
"""
_MUST_FIX = re.compile(r"\A\s*\[P[01]\]|must fix:", re.I)


def _copilot_reviews(pr: dict[str, Any]) -> int:
    n = ((pr.get("copilot") or {}).get("totalCount")) or 0
    return n or sum(1 for r in (pr.get("others") or {}).get("nodes") or [] if r and is_copilot(r.get("author")))


def is_copilot(author: dict[str, Any] | str | None) -> bool:
    login = author if isinstance(author, str) else (author or {}).get("login")
    return (login or "").lower() in COPILOT_LOGINS


def must_fix(body: str | None) -> bool:
    return bool(_MUST_FIX.search(body or ""))


def copilot_blocking(threads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The unresolved Copilot threads that must be fixed (threads as fetch_threads gives them): url, first line, place."""
    out = []
    for t in threads:
        first = (t.get("comments") or [None])[0]
        if t.get("resolved") or not first or not is_copilot(first.get("author")) or not must_fix(first.get("body")):
            continue
        line = next((x.strip() for x in (first.get("body") or "").splitlines() if x.strip()), "")
        out.append({"url": first.get("url"), "text": line[:200], "path": t.get("path"), "line": t.get("line"), "outdated": bool(t.get("outdated"))})
    return out


def copilot_query(numbers: list[int]) -> str:
    body = "\n".join(f"    p{n}: pullRequest(number: {int(n)}) {{{COPILOT_FIELDS}    }}" for n in numbers)
    return ("query CopilotThreads($owner: String!, $name: String!) {\n  rateLimit { remaining resetAt }\n"
            f"  repository(owner: $owner, name: $name) {{\n{body}\n  }}\n}}\n")


def _copilot_threads(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"resolved": bool(t.get("isResolved")), "outdated": bool(t.get("isOutdated")), "path": t.get("path"), "line": t.get("line"),
             "comments": [{"author": (c.get("author") or {}).get("login"), "body": c.get("body") or "", "url": c.get("url")}
                          for c in (t.get("comments") or {}).get("nodes") or [] if c]}
            for t in (node.get("reviewThreads") or {}).get("nodes") or [] if t]


def copilot_key(owner: str) -> str:
    return f"github:copilot:{owner.lower()}"


def _set_copilot(p: dict[str, Any], blocking: list[dict[str, Any]]) -> None:
    p.update(copilot_blocked=bool(blocking), copilot_blocking=len(blocking), copilot_threads=blocking[:5])


def classify_copilot(graphql: Callable[[str, dict], dict], owner: str, items: list[dict[str, Any]],
                     known: dict[str, dict[str, Any]], now: float | None = None) -> dict[str, dict[str, Any]]:
    """Which PRs wait for their author to fix Copilot's must-fix comments (`known`: earlier answers, reused while the PR
    and its number of Copilot reviews are unchanged — a blocked one at most COPILOT_RECHECK_SECONDS). Sets
    copilot_blocked / copilot_blocking / copilot_threads on every item; returns the answers to keep. A PR that could not
    be read is not blocked (shown as usual)."""
    now = time.time() if now is None else now
    out: dict[str, dict[str, Any]] = {}
    todo: dict[str, list[dict[str, Any]]] = {}
    for p in items:
        _set_copilot(p, [])
        if not p.get("copilot_reviews"):
            continue
        key = f"{p['repo']}#{p['number']}".lower()
        hit = known.get(key)
        if hit and hit.get("updated_at") == p.get("updated_at") and hit.get("reviews") == p.get("copilot_reviews") \
                and hit.get("rules") == COPILOT_RULES and (not hit.get("blocking") or now - float(hit.get("at") or 0) < COPILOT_RECHECK_SECONDS):
            out[key] = hit
        elif key not in out:
            todo.setdefault(p["repo"], []).append(p)
    stop = False
    for repo, prs in todo.items():
        o, name = repo.split("/")
        i, size = 0, COPILOT_BATCH
        while i < len(prs) and not stop:
            part = prs[i:i + size]
            try:
                d = graphql(copilot_query([p["number"] for p in part]), {"owner": o, "name": name})
            except ApiError as exc:
                if exc.code == "GH_BUSY" and size > 1:
                    size = max(1, size // 2)
                    continue
                log.warning("Copilot threads: %s: %s", repo, exc.message)
                stop = exc.code in ("GH_RATE_LIMITED", "GH_AUTH")
                i += len(part)
                continue
            except Exception:  # noqa: BLE001 — unreadable: not blocked
                log.exception("Copilot threads: %s", repo)
                i += len(part)
                continue
            r = (d or {}).get("repository") or {}
            for p in part:
                node = r.get(f"p{p['number']}")
                if node:
                    out[f"{p['repo']}#{p['number']}".lower()] = {
                        "blocking": copilot_blocking(_copilot_threads(node)), "updated_at": p.get("updated_at"),
                        "reviews": p.get("copilot_reviews"), "rules": COPILOT_RULES, "at": now}
            i += len(part)
    for p in items:
        hit = out.get(f"{p['repo']}#{p['number']}".lower()) if p.get("copilot_reviews") else None
        if hit:
            _set_copilot(p, hit["blocking"])
    return out


def note_copilot(ctx: AppContext, owner: str, repo: str, number: int, blocking: list[dict[str, Any]]) -> None:
    """The PR tab read the PR's threads: the review list follows at once (a thread resolved since the last refresh)."""
    key = f"{repo}#{number}".lower()
    known = kv_get(ctx, copilot_key(owner), {}) or {}
    hit = known.get(key)
    if hit is None or [b.get("url") for b in hit.get("blocking") or []] == [b.get("url") for b in blocking]:
        return
    known[key] = {**hit, "blocking": blocking, "at": time.time()}
    kv_put(ctx, copilot_key(owner), known)
    cached = _cache.get(owner)
    for p in ((cached[1].get("items") or []) + (cached[1].get("watched") or []) + (cached[1].get("bot_cc") or [])) if cached else []:
        if f"{p['repo']}#{p['number']}".lower() == key:
            _set_copilot(p, blocking)


_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_tasks: dict[str, asyncio.Task] = {}
_errors: dict[str, dict[str, Any]] = {}
_restored: set[str] = set()  # owners whose saved list was looked for since the server started


def saved_key(owner: str) -> str:
    return f"github_review_queue:{owner.lower()}"


def _restore(ctx: AppContext, owner: str) -> bool:
    """After a restart, the list saved by the last refresh (kv), shown while a new one is fetched — once: a list dropped
    later (after an action that changes a PR) is fetched again, as before."""
    if owner in _cache or owner in _restored:
        return False
    _restored.add(owner)
    saved = kv_get(ctx, saved_key(owner), None)
    if not isinstance(saved, dict) or not isinstance(saved.get("data"), dict) or not saved.get("at"):
        return False
    _cache[owner] = (float(saved["at"]), saved["data"])
    log.info("review queue for %s: the list saved %d s ago, refreshing", owner, round(time.time() - float(saved["at"])))
    return True


WATCH_PRS = 40  # newest open PRs fetched per watched repository


def fetch_watched(graphql: Callable[[str, dict], dict], owner: str, repos: list[str], skip: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Open PRs of the repositories the owner added to Reviews (beyond those requesting their review)."""
    items: list[dict[str, Any]] = []
    problems: list[str] = []
    for repo in repos:
        try:
            d = graphql(REVIEW_QUERY, {"q": f"is:pr is:open archived:false repo:{repo} sort:updated-desc", "after": None, "n": WATCH_PRS, "me": owner})
        except ApiError as exc:
            problems.append(f"{repo}: {exc.message}")
            continue
        for n in d["search"]["nodes"]:
            if n and n.get("number"):
                x = normalize(n, owner)
                key = f"{x['repo']}#{x['number']}".lower()
                if x["state"] == "OPEN" and key not in skip:
                    skip.add(key)
                    x["requested"] = None  # nobody asked the owner: shown because the repository is watched
                    items.append(x)
    return items, problems


def fetch_owned(graphql: Callable[[str, dict], dict], owner: str, found: dict[str, dict[str, dict[str, Any]]],
                skip: set[str]) -> tuple[list[dict[str, Any]], dict[str, list[int]], list[str]]:
    """The PRs that touch files you own (codeowned.py found them) and are not in the list already: (items, PRs no
    longer open per repository, problems)."""
    items: list[dict[str, Any]] = []
    gone: dict[str, list[int]] = {}
    problems: list[str] = []
    for repo, prs in found.items():
        nums = sorted(int(n) for n in prs if f"{repo}#{n}".lower() not in skip)
        o, name = repo.split("/")
        for i in range(0, len(nums), OWNED_BATCH):
            part = nums[i:i + OWNED_BATCH]
            try:
                d = graphql(owned_query(part), {"owner": o, "name": name, "me": owner})
            except ApiError as exc:
                problems.append(f"{repo}: {exc.message}")
                continue
            r = d.get("repository") or {}
            for n in part:
                node = r.get(f"p{n}")
                if not node or (node.get("state") or "OPEN") != "OPEN":
                    if node is not None or not d.get("_errors"):
                        gone.setdefault(repo, []).append(n)  # closed / merged / deleted (not: hidden by an error)
                    continue
                x = normalize(node, owner)
                if (x.get("author") or "").lower() == owner.lower():
                    continue
                info = prs.get(str(n)) or {}
                x.update(requested="codeowner", owned_paths=info.get("paths") or [], owned_count=info.get("count") or 0)
                skip.add(f"{repo}#{n}".lower())
                items.append(x)
    return items, gone, problems


_mention_memo: dict[str, dict[str, dict[str, Any]]] = {}  # who mentioned you, without an app context (tests)
_addressed_memo: dict[str, dict[str, dict[str, Any]]] = {}  # what addresses you, without an app context (tests)
_copilot_memo: dict[str, dict[str, dict[str, Any]]] = {}  # Copilot-blocked PRs, without an app context (tests)
_watched: dict[str, list[str]] = {}  # owner -> watched repositories (latest prefs, read by a running refresh)
_ctxs: dict[str, AppContext] = {}  # owner -> the app context (for the code-owned PRs, kept in the kv table)


def owned_repos(ctx: AppContext, owner: str, data: dict[str, Any] | None, prefs: dict[str, Any] | None = None) -> list[str]:
    """The repositories checked for PRs touching your files: those of the review list, the watched ones and those
    checked before, where CODEOWNERS names you — none when that is turned off in Reviews ⚙."""
    from . import codeowned

    prefs = prefs or load_prefs(ctx)
    if not prefs.get("codeowned", True):
        return []
    data = data or {}
    repos = {p["repo"] for p in (data.get("items") or []) + (data.get("watched") or []) if p.get("requested") != "codeowner"}
    repos |= set(prefs.get("watched_repos") or []) | set(codeowned.scanned_repos(ctx))
    return codeowned.candidates(ctx, owner, repos, {r.lower() for r in prefs.get("hidden_repos") or []})


def _owned_found(ctx: AppContext, owner: str, data: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    from . import codeowned

    return {r: prs for r, prs in codeowned.owned(ctx, owned_repos(ctx, owner, data)).items() if prs}


async def _fetch(graphql: Callable[[str, dict], dict], owner: str) -> dict[str, Any]:
    data = await asyncio.to_thread(fetch_queue, graphql, owner)
    ctx = _ctxs.get(owner)
    from .kv import kv_get, kv_put

    known = (kv_get(ctx, mention_key(owner), {}) or {}) if ctx is not None else _mention_memo.get(owner, {})
    hidden_prs = set((load_prefs(ctx).get("hidden_prs") or {}) if ctx is not None else ())  # back when someone mentions you
    answers = await asyncio.to_thread(classify_mentions, graphql, owner, data["items"], known, hidden_prs)
    if ctx is not None:
        kv_put(ctx, mention_key(owner), answers)
    else:
        _mention_memo[owner] = answers
    found = _owned_found(ctx, owner, data) if ctx is not None else {}

    def owned(p: dict[str, Any]) -> dict[str, Any] | None:
        if (p.get("author") or "").lower() == owner.lower():
            return None
        return (found.get(p["repo"]) or {}).get(str(p["number"]))

    bot_cc: list[dict[str, Any]] = []
    keep: list[dict[str, Any]] = []
    for p in data["items"]:  # requested / mentioned and also yours: say which of your files it touches
        info = owned(p)
        if info:
            p.update(owned_paths=info.get("paths") or [], owned_count=info.get("count") or 0)
            if p.get("mention_by") == "bot" and not p.get("review_requested") and p.get("requested") is None:
                p["requested"] = "codeowner"  # the bot's cc is not why it is listed: it touches your files
        # cc'd by bot only: apart from the list (not prioritized, prefetched or counted); Reviews can show them. A PR
        # touching files you own stays in the list: yours to review, whoever cc'd you.
        (bot_cc if p.get("mention_by") == "bot" and not info else keep).append(p)
    data["bot_cc"], data["items"] = bot_cc, keep
    if ctx is not None:
        from . import codeowned

        skip = {f"{p['repo']}#{p['number']}".lower() for p in data["items"]}
        owned_items, gone, problems = await asyncio.to_thread(fetch_owned, graphql, owner, found, skip)
        for repo, nums in gone.items():
            codeowned.forget(ctx, repo, nums)
        data["items"] += owned_items
        data["codeowned_count"], data["codeowned_problems"] = len(owned_items), problems
    watched = _watched.get(owner) or []
    if watched:
        skip = {f"{p['repo']}#{p['number']}".lower() for p in data["items"]}
        data["watched"], data["watch_problems"] = await asyncio.to_thread(fetch_watched, graphql, owner, watched, skip)
    every = data["items"] + data["bot_cc"] + (data.get("watched") or [])
    talked = (kv_get(ctx, addressed_key(owner), {}) or {}) if ctx is not None else _addressed_memo.get(owner, {})
    talked = await asyncio.to_thread(classify_addressed, graphql, owner, every, talked)
    if ctx is not None:
        kv_put(ctx, addressed_key(owner), talked)
    else:
        _addressed_memo[owner] = talked
    blocked = (kv_get(ctx, copilot_key(owner), {}) or {}) if ctx is not None else _copilot_memo.get(owner, {})
    blocked = await asyncio.to_thread(classify_copilot, graphql, owner, every, blocked)
    if ctx is not None:
        kv_put(ctx, copilot_key(owner), blocked)
    else:
        _copilot_memo[owner] = blocked
    data["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    data["owner"] = owner
    _cache[owner] = (time.time(), data)
    _restored.add(owner)
    if ctx is not None:
        try:
            kv_put(ctx, saved_key(owner), {"at": _cache[owner][0], "data": data})  # shown at once after a restart
        except Exception:  # noqa: BLE001 (the list in memory is what counts)
            log.warning("review queue for %s: could not save the list", owner, exc_info=True)
    _errors.pop(owner, None)
    log.info("review queue for %s: %d PRs (%d hidden)", owner, len(data["items"]), data.get("hidden", 0))
    if ctx is not None:
        from . import auto_review

        try:
            auto_review.run_pass(ctx, owner, data)  # new / changed PRs get the agent's review by themselves
        except Exception:  # noqa: BLE001 (the list is what counts)
            log.exception("automatic agent reviews for %s", owner)
        from . import issue_watch

        issue_watch.refresh_soon(ctx, graphql, owner)  # the issues to look at (in the background, apart from the list)
    return data


def _start_refresh(graphql: Callable[[str, dict], dict], owner: str, watched: list[str] | None = None,
                   ctx: AppContext | None = None) -> asyncio.Task:
    """One background fetch per owner at a time (a full queue takes ~10 s per 40 PRs)."""
    if watched is not None:
        _watched[owner] = list(watched)
    if ctx is not None:
        _ctxs[owner] = ctx
    t = _tasks.get(owner)
    if t is None or t.done():
        async def run() -> None:
            try:
                await _fetch(graphql, owner)
            except ApiError as exc:
                _errors[owner] = {"code": exc.code, "message": exc.message}
                log.warning("review queue refresh failed: %s", exc.message)
            except Exception as exc:  # never leave a task with an unretrieved exception
                _errors[owner] = {"code": "GH_ERROR", "message": f"{exc.__class__.__name__}: {exc}"}
                log.exception("review queue refresh failed")
        t = _tasks[owner] = asyncio.get_running_loop().create_task(run())
    return t


def review_queue_data(ctx: AppContext, raw: dict[str, Any], prefs: dict[str, Any]) -> dict[str, Any]:
    from . import maintainers
    from . import review_priority as rp

    extra = prefs.get("core_maintainers") or []
    annotated = {**raw, "items": [with_mine(p) for p in maintainers.annotate(ctx, raw.get("items") or [], extra)],
                 "watched": [with_mine(p) for p in maintainers.annotate(ctx, raw.get("watched") or [], extra)],
                 "bot_cc": [with_mine(p) for p in maintainers.annotate(ctx, raw.get("bot_cc") or [], extra)]}
    return apply_prefs(annotated, prefs, rp.results(ctx))


@router.get("/github/hub")
async def github_hub(request: Request, ctx: AppContext = Depends(require_auth)):
    """For the UI: is the Reviews area available to this browser? For the owner it also warms the queue."""
    st = await hub_status(ctx, request)
    if st["available"] and (_restore(ctx, st["owner"]) or st["owner"] not in _cache):
        _start_refresh(_hooks(ctx)[0], st["owner"], load_prefs(ctx)["watched_repos"], ctx)
    return st


@router.get("/github/reviews")
async def review_queue(refresh: bool = Query(False), auth: tuple[AppContext, str] = Depends(require_owner)):
    """Open PRs requesting the owner's review. Stale-while-revalidate: a cached result older than CACHE_SECONDS (or
    refresh=true) is returned at once with `refreshing: true` while a new fetch runs; poll until it is false."""
    ctx, owner = auth
    graphql, _ = _hooks(ctx)
    prefs = load_prefs(ctx)
    _restore(ctx, owner)
    hit = _cache.get(owner)
    if hit is None:
        task = _start_refresh(graphql, owner, prefs["watched_repos"], ctx)
        await asyncio.shield(task)  # first load: wait for it
        hit = _cache.get(owner)
        if hit is None:
            err = _errors.get(owner) or {"code": "GH_ERROR", "message": "the review queue could not be loaded"}
            status = {"GH_RATE_LIMITED": 429, "GH_UNAVAILABLE": 503, "GH_AUTH": 503, "GH_UNREACHABLE": 503, "GH_TIMEOUT": 504}.get(err["code"], 502)
            raise ApiError(status, err["code"], err["message"])
    age = time.time() - hit[0]
    running = owner in _tasks and not _tasks[owner].done()
    if (refresh and age >= 10) or age >= CACHE_SECONDS:  # < 10 s: rapid ↻ clicks do not burn the search quota
        _start_refresh(graphql, owner, prefs["watched_repos"], ctx)
        running = True
    from . import review_priority as rp

    data = review_queue_data(ctx, hit[1], prefs)
    rp.schedule(ctx, data["items"] + data["watched"], prefs)  # the agent decides levels of new / changed PRs, in the background
    from . import github_cache as gc

    gc.prefetch(ctx, data["items"] + data["watched"], lambda r, n: _fetch_all(ctx, r, n), RATE)  # PRs ready to open
    agent = agent_review_states(ctx)
    for key in ("items", "watched", "bot_cc"):
        data[key] = [{**p, "agent_review": agent.get(f"{p['repo']}#{p['number']}".lower())} for p in data.get(key) or []]
    from . import codeowned, maintainers

    owned = owned_repos(ctx, owner, hit[1], prefs)
    # PRs touching your files: checked in the background; when that finds new ones the list refreshes by itself
    codeowned.scan_soon(ctx, graphql, owner, owned, lambda: _start_refresh(graphql, owner, None, ctx))
    from . import auto_review, issue_watch

    issue_watch.refresh_soon(ctx, graphql, owner, force=refresh and age >= 10)
    return {**data, "issues": issue_watch.view(ctx, owner, prefs), "cached": True, "age_seconds": round(age), "refreshing": running, "refresh_error": _errors.get(owner),
            "prefs": prefs, "rate": RATE.status(), "rate_state": RATE.state()["state"], "priority_agent": rp.status(),
            "maintainers": maintainers.status(ctx), "codeowned": codeowned.status(ctx, owned), "batch_review": batch_status(),
            "auto_review": auto_review.status(ctx, owner)}


def batch_status() -> dict[str, Any]:
    from . import batch_review

    return batch_review.status()


def _priority_results(ctx: AppContext) -> dict[str, Any]:
    from .review_priority import results

    return results(ctx)


def reset_cache() -> None:
    from . import batch_review, codeowned, issue_watch
    from . import github_cache as gc

    gc.reset()
    codeowned.reset()
    issue_watch.reset()
    batch_review.reset()
    _ctxs.clear()
    _content_cache.clear()
    _cache.clear()
    _restored.clear()
    _errors.clear()
    _tasks.clear()
    _pr_cache.clear()
    _files_memo.clear()
    _mine.clear()
    _people_cache.clear()
    _user_cache.clear()
    _mention_cache.clear()
    _mention_memo.clear()
    _addressed_memo.clear()
    _copilot_memo.clear()
    _participants.clear()


# ---------------------------------------------------------------------- a pull request (tab)

PR_QUERY = """
query PrDetail($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    nameWithOwner isPrivate mergeCommitAllowed squashMergeAllowed rebaseMergeAllowed viewerDefaultMergeMethod
    pullRequest(number: $number) {
      id number title url body state isDraft createdAt updatedAt mergeable mergeStateStatus additions deletions changedFiles
      baseRefName headRefName reviewDecision
      author { __typename login avatarUrl(size: 40) } authorAssociation
      labels(first: 20) { nodes { name color } }
      latestReviews(first: 30) { nodes { author { login avatarUrl(size: 40) } state submittedAt url } }
      reviewRequests(first: 30) { nodes { requestedReviewer { __typename ... on User { login avatarUrl(size: 40) } ... on Team { slug avatarUrl(size: 40) } ... on Bot { login avatarUrl(size: 40) } } } }
      allCommits: commits { totalCount }
      commits(last: 1) { nodes { commit { oid statusCheckRollup { state contexts(first: 80) {
        checkRunCountsByState { state count } statusContextCountsByState { state count }
        nodes {
        __typename
        ... on CheckRun { name conclusion status detailsUrl startedAt completedAt
                          checkSuite { app { slug logoUrl(size: 40) } workflowRun { event workflow { name } } } }
        ... on StatusContext { context state targetUrl description avatarUrl(size: 40) }
      } } } } } }
    }
  }
}
"""
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
FILES_QUERY = """
query PrFiles($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    files(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { path viewerViewedState } }
  } }
}
"""
THREADS_QUERY = """
query PrThreads($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: 50, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id isResolved isOutdated path line originalLine startLine originalStartLine diffSide startDiffSide subjectType
        resolvedBy { login }
        comments(first: 60) { totalCount nodes { databaseId author { login avatarUrl(size: 40) } authorAssociation body createdAt url diffHunk } }
      }
    }
  } }
}
"""
TIMELINE_TYPES = ("ISSUE_COMMENT, PULL_REQUEST_REVIEW, PULL_REQUEST_COMMIT, HEAD_REF_FORCE_PUSHED_EVENT, LABELED_EVENT, UNLABELED_EVENT, "
                  "REVIEW_REQUESTED_EVENT, REVIEW_REQUEST_REMOVED_EVENT, REVIEW_DISMISSED_EVENT, ASSIGNED_EVENT, UNASSIGNED_EVENT, "
                  "CROSS_REFERENCED_EVENT, CONNECTED_EVENT, RENAMED_TITLE_EVENT, CONVERT_TO_DRAFT_EVENT, READY_FOR_REVIEW_EVENT, MERGED_EVENT, "
                  "CLOSED_EVENT, REOPENED_EVENT, BASE_REF_CHANGED_EVENT, HEAD_REF_DELETED_EVENT, AUTO_MERGE_ENABLED_EVENT, MILESTONED_EVENT, "
                  "DEMILESTONED_EVENT")
# the items of GitHub's Conversation tab (not MentionedEvent / SubscribedEvent, which it does not show)
TIMELINE_FRAGMENTS = """
fragment Who on Actor { __typename login avatarUrl(size: 40) }
fragment Ref on ReferencedSubject { __typename ... on Issue { number title url state repository { nameWithOwner } }
  ... on PullRequest { number title url state isDraft repository { nameWithOwner } } }
fragment Item on PullRequestTimelineItems {
  __typename
  ... on Node { id }
  ... on IssueComment { databaseId author { ...Who } authorAssociation body createdAt url isMinimized minimizedReason }
  ... on PullRequestReview { databaseId author { ...Who } authorAssociation state body submittedAt createdAt url
    comments(first: 30) { totalCount nodes { databaseId author { ...Who } createdAt path line originalLine body diffHunk outdated url replyTo { databaseId } } } }
  ... on PullRequestCommit { commit { oid abbreviatedOid messageHeadline committedDate url statusCheckRollup { state }
    author { name avatarUrl(size: 40) user { login } } } }
  ... on HeadRefForcePushedEvent { actor { ...Who } createdAt beforeCommit { abbreviatedOid url } afterCommit { abbreviatedOid url } ref { name } }
  ... on LabeledEvent { actor { ...Who } createdAt label { name color } }
  ... on UnlabeledEvent { actor { ...Who } createdAt label { name color } }
  ... on ReviewRequestedEvent { actor { ...Who } createdAt requestedReviewer { __typename ... on User { login } ... on Team { slug } ... on Bot { login } } }
  ... on ReviewRequestRemovedEvent { actor { ...Who } createdAt requestedReviewer { __typename ... on User { login } ... on Team { slug } ... on Bot { login } } }
  ... on ReviewDismissedEvent { actor { ...Who } createdAt dismissalMessage review { author { login } } }
  ... on AssignedEvent { actor { ...Who } createdAt assignee { __typename ... on User { login } ... on Bot { login } } }
  ... on UnassignedEvent { actor { ...Who } createdAt assignee { __typename ... on User { login } ... on Bot { login } } }
  ... on CrossReferencedEvent { actor { ...Who } createdAt isCrossRepository willCloseTarget source { ...Ref } }
  ... on ConnectedEvent { actor { ...Who } createdAt subject { ...Ref } }
  ... on RenamedTitleEvent { actor { ...Who } createdAt previousTitle currentTitle }
  ... on ConvertToDraftEvent { actor { ...Who } createdAt }
  ... on ReadyForReviewEvent { actor { ...Who } createdAt }
  ... on MergedEvent { actor { ...Who } createdAt mergeRefName commit { abbreviatedOid url } }
  ... on ClosedEvent { actor { ...Who } createdAt }
  ... on ReopenedEvent { actor { ...Who } createdAt }
  ... on BaseRefChangedEvent { actor { ...Who } createdAt previousRefName currentRefName }
  ... on HeadRefDeletedEvent { actor { ...Who } createdAt headRefName }
  ... on AutoMergeEnabledEvent { actor { ...Who } createdAt }
  ... on MilestonedEvent { actor { ...Who } createdAt milestoneTitle }
  ... on DemilestonedEvent { actor { ...Who } createdAt milestoneTitle }
}
"""
TIMELINE_HEAD, TIMELINE_TAIL, TIMELINE_PAGE = 30, 60, 60  # like GitHub: the first and the last items, "Load more…" between
CONVERSATION_QUERY = """
query PrConversation($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    head: timelineItems(first: %(head)d, itemTypes: [%(types)s]) { totalCount pageInfo { hasNextPage endCursor } nodes { ...Item } }
    tail: timelineItems(last: %(tail)d, itemTypes: [%(types)s]) { pageInfo { hasPreviousPage startCursor } nodes { ...Item } }
    assignees(first: 10) { nodes { login avatarUrl(size: 40) } }
    milestone { title url }
    closingIssuesReferences(first: 10) { nodes { number title url state repository { nameWithOwner } } }
    participants(first: 30) { totalCount nodes { login avatarUrl(size: 40) } }
    pending: reviews(states: PENDING, first: 5) { nodes { id comments { totalCount } } }
  } }
}
""" % {"head": TIMELINE_HEAD, "tail": TIMELINE_TAIL, "types": TIMELINE_TYPES} + TIMELINE_FRAGMENTS
TIMELINE_QUERY = """
query PrTimeline($owner: String!, $name: String!, $number: Int!, $after: String, $before: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    timelineItems(first: %(page)d, after: $after, before: $before, itemTypes: [%(types)s]) { pageInfo { hasNextPage endCursor } nodes { ...Item } }
  } }
}
""" % {"page": TIMELINE_PAGE, "types": TIMELINE_TYPES} + TIMELINE_FRAGMENTS
M_VIEWED = "mutation MarkViewed($pr: ID!, $path: String!) { markFileAsViewed(input: {pullRequestId: $pr, path: $path}) { clientMutationId } }"
M_UNVIEWED = "mutation MarkUnviewed($pr: ID!, $path: String!) { unmarkFileAsViewed(input: {pullRequestId: $pr, path: $path}) { clientMutationId } }"
M_RESOLVE = "mutation Resolve($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { id isResolved } } }"
M_UNRESOLVE = "mutation Unresolve($id: ID!) { unresolveReviewThread(input: {threadId: $id}) { thread { id isResolved } } }"
M_ADD_REVIEW = "mutation AddReview($pr: ID!, $commit: GitObjectID) { addPullRequestReview(input: {pullRequestId: $pr, commitOID: $commit}) { pullRequestReview { id } } }"
M_ADD_THREAD = """mutation AddThread($review: ID!, $path: String!, $body: String!, $line: Int, $side: DiffSide, $startLine: Int,
  $startSide: DiffSide, $subject: PullRequestReviewThreadSubjectType) {
  addPullRequestReviewThread(input: {pullRequestReviewId: $review, path: $path, body: $body, line: $line, side: $side,
    startLine: $startLine, startSide: $startSide, subjectType: $subject}) { thread { id } } }"""
M_SUBMIT = "mutation Submit($review: ID!, $event: PullRequestReviewEvent!, $body: String) { submitPullRequestReview(input: {pullRequestReviewId: $review, event: $event, body: $body}) { pullRequestReview { url } } }"
M_DELETE_REVIEW = "mutation DeleteReview($review: ID!) { deletePullRequestReview(input: {pullRequestReviewId: $review}) { clientMutationId } }"


def _mutate(graphql: Callable[[str, dict], dict], q: str, v: dict[str, Any], key: str) -> dict[str, Any]:
    """Run a mutation; GitHub reports failures as a null result plus errors."""
    d = graphql(q, v)
    res = d.get(key)
    if not res:
        msg = "; ".join(e.get("message", "") for e in d.get("_errors") or []) or "GitHub did not accept the change"
        raise ApiError(502, "GH_ERROR", f"GitHub refused: {msg[:400]}")
    return res


def fetch_viewed(graphql: Callable[[str, dict], dict], owner: str, repo: str, number: int) -> dict[str, str]:
    """path -> VIEWED | UNVIEWED | DISMISSED (viewed, but changed since) for the signed-in gh account."""
    out: dict[str, str] = {}
    after = None
    for _ in range(40):
        try:
            d = graphql(FILES_QUERY, {"owner": owner, "name": repo, "number": number, "after": after})
        except ApiError:
            return out  # optional: the diff still works without it
        f = (((d.get("repository") or {}).get("pullRequest") or {}).get("files")) or {}
        for n in f.get("nodes") or []:
            if n:
                out[n["path"]] = n.get("viewerViewedState") or "UNVIEWED"
        if not (f.get("pageInfo") or {}).get("hasNextPage"):
            break
        after = f["pageInfo"]["endCursor"]
    return out


def fetch_threads(graphql: Callable[[str, dict], dict], owner: str, repo: str, number: int) -> list[dict[str, Any]]:
    threads: list[dict[str, Any]] = []
    after = None
    for _ in range(20):  # 1000 threads
        d = graphql(THREADS_QUERY, {"owner": owner, "name": repo, "number": number, "after": after})
        t = (((d.get("repository") or {}).get("pullRequest") or {}).get("reviewThreads")) or {}
        for n in t.get("nodes") or []:
            if not n:
                continue
            cs = (n.get("comments") or {}).get("nodes") or []
            threads.append({
                "id": n["id"], "resolved": bool(n.get("isResolved")), "outdated": bool(n.get("isOutdated")),
                "resolved_by": (n.get("resolvedBy") or {}).get("login"), "path": n.get("path"),
                "line": n.get("line"), "original_line": n.get("originalLine"), "start_line": n.get("startLine"),
                "side": n.get("diffSide") or "RIGHT", "start_side": n.get("startDiffSide"),
                "subject": (n.get("subjectType") or "LINE").upper(), "total": (n.get("comments") or {}).get("totalCount", len(cs)),
                "diff_hunk": (cs[0].get("diffHunk") if cs else None),
                "comments": [{"id": c.get("databaseId"), "author": (c.get("author") or {}).get("login"), "body": c.get("body") or "",
                              "created_at": c.get("createdAt"), "url": c.get("url"), "avatar": (c.get("author") or {}).get("avatarUrl"),
                              "association": c.get("authorAssociation")} for c in cs if c],
            })
        if not (t.get("pageInfo") or {}).get("hasNextPage"):
            break
        after = t["pageInfo"]["endCursor"]
    return threads


def _who(a: dict[str, Any] | None) -> dict[str, Any]:
    a = a or {}
    return {"author": a.get("login"), "avatar": a.get("avatarUrl"), "bot": a.get("__typename") == "Bot"}


def _subject(s: dict[str, Any] | None) -> dict[str, Any] | None:
    if not s or not s.get("number"):
        return None
    return {"kind": "pr" if s.get("__typename") == "PullRequest" else "issue", "repo": (s.get("repository") or {}).get("nameWithOwner"),
            "number": s.get("number"), "title": s.get("title") or "", "url": s.get("url"), "state": s.get("state"), "draft": bool(s.get("isDraft"))}


def _login(x: dict[str, Any] | None) -> str | None:
    return (x or {}).get("login") or (x or {}).get("slug")


def timeline_item(n: dict[str, Any]) -> dict[str, Any] | None:
    """One item of GitHub's timeline as the Conversation tab shows it (None: not shown)."""
    t = n.get("__typename")
    base = {"key": n.get("id"), **_who(n.get("actor")), "created_at": n.get("createdAt")}
    if t == "IssueComment":
        return {"kind": "comment", "id": n.get("databaseId"), "key": n.get("id"), **_who(n.get("author")), "association": n.get("authorAssociation"),
                "body": n.get("body") or "", "created_at": n.get("createdAt"), "url": n.get("url"),
                "minimized": (n.get("minimizedReason") or "hidden").lower().replace("_", " ") if n.get("isMinimized") else None}
    if t == "PullRequestReview":
        if n.get("state") == "PENDING":
            return None
        r = _who(n.get("author"))
        at = n.get("submittedAt") or n.get("createdAt")
        rc = (n.get("comments") or {}).get("nodes") or []
        return {"kind": "review", "id": n.get("databaseId"), "key": n.get("id"), **r, "association": n.get("authorAssociation"), "state": n.get("state"),
                "body": n.get("body") or "", "created_at": at, "url": n.get("url"), "line_comments": (n.get("comments") or {}).get("totalCount", 0),
                # shown inline under the review, with the code they are about — as on GitHub's Conversation tab
                "comments": [{"id": c.get("databaseId"), "path": c.get("path"), "line": c.get("line") or c.get("originalLine"),
                              "outdated": bool(c.get("outdated")), "body": c.get("body") or "", "url": c.get("url"),
                              "reply": bool(c.get("replyTo")), "reply_to": (c.get("replyTo") or {}).get("databaseId"),
                              "author": (c.get("author") or {}).get("login") or r["author"], "avatar": (c.get("author") or {}).get("avatarUrl") or r["avatar"],
                              "created_at": c.get("createdAt") or at, "hunk": "\n".join((c.get("diffHunk") or "").splitlines()[-6:])}
                             for c in rc if c]}
    if t == "PullRequestCommit":
        c = n.get("commit") or {}
        a = c.get("author") or {}
        return {"kind": "commits", "key": n.get("id"), "author": (a.get("user") or {}).get("login") or a.get("name"), "avatar": a.get("avatarUrl"),
                "bot": False, "created_at": c.get("committedDate"),
                "commits": [{"sha": c.get("oid"), "short": c.get("abbreviatedOid") or (c.get("oid") or "")[:7], "message": c.get("messageHeadline") or "",
                             "url": c.get("url"), "ci": (c.get("statusCheckRollup") or {}).get("state"),
                             "author": (a.get("user") or {}).get("login") or a.get("name"), "avatar": a.get("avatarUrl"), "created_at": c.get("committedDate")}]}
    if t == "HeadRefForcePushedEvent":
        return {**base, "kind": "force_pushed", "ref": (n.get("ref") or {}).get("name"),
                "before": (n.get("beforeCommit") or {}).get("abbreviatedOid"), "before_url": (n.get("beforeCommit") or {}).get("url"),
                "after": (n.get("afterCommit") or {}).get("abbreviatedOid"), "after_url": (n.get("afterCommit") or {}).get("url")}
    if t in ("LabeledEvent", "UnlabeledEvent"):
        lb = {"name": (n.get("label") or {}).get("name"), "color": (n.get("label") or {}).get("color")}
        return {**base, "kind": "labels", "added": [lb] if t == "LabeledEvent" else [], "removed": [] if t == "LabeledEvent" else [lb]}
    if t in ("ReviewRequestedEvent", "ReviewRequestRemovedEvent"):
        return {**base, "kind": "review_requested" if t == "ReviewRequestedEvent" else "review_request_removed",
                "people": [x for x in [_login(n.get("requestedReviewer"))] if x]}
    if t in ("AssignedEvent", "UnassignedEvent"):
        return {**base, "kind": "assigned" if t == "AssignedEvent" else "unassigned", "people": [x for x in [_login(n.get("assignee"))] if x]}
    if t == "ReviewDismissedEvent":
        return {**base, "kind": "review_dismissed", "reviewer": ((n.get("review") or {}).get("author") or {}).get("login"), "message": n.get("dismissalMessage") or ""}
    if t == "CrossReferencedEvent":
        src = _subject(n.get("source"))
        return {**base, "kind": "cross_referenced", "source": src, "will_close": bool(n.get("willCloseTarget"))} if src else None
    if t == "ConnectedEvent":
        src = _subject(n.get("subject"))
        return {**base, "kind": "connected", "source": src} if src else None
    if t == "RenamedTitleEvent":
        return {**base, "kind": "renamed", "previous": n.get("previousTitle") or "", "current": n.get("currentTitle") or ""}
    if t == "MergedEvent":
        return {**base, "kind": "merged", "commit": (n.get("commit") or {}).get("abbreviatedOid"), "commit_url": (n.get("commit") or {}).get("url"),
                "base": n.get("mergeRefName")}
    if t == "BaseRefChangedEvent":
        return {**base, "kind": "base_changed", "previous": n.get("previousRefName"), "current": n.get("currentRefName")}
    if t == "HeadRefDeletedEvent":
        return {**base, "kind": "head_deleted", "ref": n.get("headRefName")}
    if t in ("MilestonedEvent", "DemilestonedEvent"):
        return {**base, "kind": "milestoned" if t == "MilestonedEvent" else "demilestoned", "milestone": n.get("milestoneTitle")}
    simple = {"ConvertToDraftEvent": "converted_to_draft", "ReadyForReviewEvent": "ready_for_review", "ClosedEvent": "closed",
              "ReopenedEvent": "reopened", "AutoMergeEnabledEvent": "auto_merge_enabled"}
    return {**base, "kind": simple[t]} if t in simple else None


GROUP_SECONDS = 600  # label / request / assignment events of one person this close together read as one line, as on GitHub


def _close(a: str | None, b: str | None) -> bool:
    try:
        return abs((datetime.fromisoformat((b or "").replace("Z", "+00:00")) - datetime.fromisoformat((a or "").replace("Z", "+00:00"))).total_seconds()) <= GROUP_SECONDS
    except ValueError:
        return False


def group_timeline(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Consecutive commits become one "added N commits"; one person's consecutive label changes (or review requests,
    assignments) one line — as GitHub shows them."""
    out: list[dict[str, Any]] = []
    for it in items:
        prev = out[-1] if out else None
        if prev and prev["kind"] == it["kind"] == "commits":
            prev["commits"] = prev["commits"] + it["commits"]
            continue
        if prev and prev["kind"] == it["kind"] and it["kind"] in ("labels", "review_requested", "review_request_removed", "assigned", "unassigned") \
                and prev["author"] == it["author"] and _close(prev["created_at"], it["created_at"]):
            if it["kind"] == "labels":
                prev["added"] = prev["added"] + [x for x in it["added"] if x not in prev["added"]]
                prev["removed"] = prev["removed"] + [x for x in it["removed"] if x not in prev["removed"]]
            else:
                prev["people"] = prev["people"] + [x for x in it["people"] if x not in prev["people"]]
            continue
        out.append({**it})
    for it in out:
        if it["kind"] == "commits":  # "alice added 3 commits": the one who made most of them
            who = [c["author"] for c in it["commits"] if c.get("author")]
            if who:
                top = max(set(who), key=who.count)
                it["author"] = top
                it["avatar"] = next((c["avatar"] for c in it["commits"] if c["author"] == top and c.get("avatar")), it.get("avatar"))
    return out


def timeline_items(nodes: list[dict[str, Any] | None]) -> list[dict[str, Any]]:
    return group_timeline([x for x in (timeline_item(n) for n in nodes if n) if x])


def fetch_conversation(graphql: Callable[[str, dict], dict], owner: str, repo: str, number: int) -> dict[str, Any]:
    """The Conversation tab: GitHub's timeline (its first and last items; `more` says what is between: "Load more…"),
    the reviews and comments in it (`items`, as before), the side column's assignees, milestone, linked issues and
    participants, and your pending review on github.com."""
    d = graphql(CONVERSATION_QUERY, {"owner": owner, "name": repo, "number": number})
    p = ((d.get("repository") or {}).get("pullRequest")) or {}
    head, tail = p.get("head") or {}, p.get("tail") or {}
    hn, tn = [n for n in head.get("nodes") or [] if n], [n for n in tail.get("nodes") or [] if n]
    seen = {n.get("id") for n in hn if n.get("id")}
    overlap = any(n.get("id") in seen for n in tn if n.get("id"))
    raw = hn + [n for n in tn if not n.get("id") or n.get("id") not in seen]
    hidden = 0
    if not overlap and (head.get("pageInfo") or {}).get("hasNextPage") and (tail.get("pageInfo") or {}).get("hasPreviousPage"):
        hidden = max(0, int(head.get("totalCount") or 0) - len(raw))
    if hidden:
        top, bottom = timeline_items(hn), timeline_items(tn)
        timeline = top + [{"kind": "more", "key": "more", "count": hidden, "after": (head.get("pageInfo") or {}).get("endCursor"),
                           "before": (tail.get("pageInfo") or {}).get("startCursor")}] + bottom
    else:
        timeline = timeline_items(raw)
    items = [{k: v for k, v in x.items() if k != "key"} for x in timeline if x["kind"] in ("review", "comment")]
    pend = [n for n in (p.get("pending") or {}).get("nodes") or [] if n]
    parts = p.get("participants") or {}
    details = {
        "assignees": [{"login": a.get("login"), "avatar": a.get("avatarUrl")} for a in (p.get("assignees") or {}).get("nodes") or [] if a],
        "milestone": {"title": p["milestone"].get("title"), "url": p["milestone"].get("url")} if p.get("milestone") else None,
        "closing": [s for s in (_subject({**n, "__typename": "Issue"}) for n in (p.get("closingIssuesReferences") or {}).get("nodes") or [] if n) if s],
        "participants": {"total": parts.get("totalCount", 0),
                         "people": [{"login": a.get("login"), "avatar": a.get("avatarUrl")} for a in parts.get("nodes") or [] if a]},
    }
    return {"items": items, "timeline": timeline, "details": details, "pending_review_id": pend[0]["id"] if pend else None,
            "pending_comments": (pend[0].get("comments") or {}).get("totalCount", 0) if pend else 0, "older_hidden": hidden}


def fetch_timeline_page(graphql: Callable[[str, dict], dict], owner: str, repo: str, number: int, after: str, before: str | None) -> dict[str, Any]:
    """The next items of the timeline's hidden middle ("Load more…"): after `after`, up to `before`."""
    d = graphql(TIMELINE_QUERY, {"owner": owner, "name": repo, "number": number, "after": after, "before": before})
    t = (((d.get("repository") or {}).get("pullRequest")) or {}).get("timelineItems") or {}
    nodes = [n for n in t.get("nodes") or [] if n]
    more = bool((t.get("pageInfo") or {}).get("hasNextPage"))
    return {"items": timeline_items(nodes), "loaded": len(nodes), "after": (t.get("pageInfo") or {}).get("endCursor") if more else None, "more": more}


def discussion_markdown(threads: list[dict[str, Any]], conv: dict[str, Any], limit: int = 120_000) -> str:
    """The review discussion as text for the agent (conversation, then threads by file)."""
    out = ["## Review discussion on GitHub", ""]
    for it in conv.get("timeline") or conv["items"]:
        if it["kind"] == "more":
            out.append(f"- (… {it['count']} more items of the conversation in between: only on GitHub)")
            continue
        if it["kind"] not in ("review", "comment"):
            continue
        what = f"review: {it['state'].lower().replace('_', ' ')}" if it["kind"] == "review" else "comment"
        if it["kind"] == "review" and not it["body"].strip():
            out.append(f"- {it['author']} ({what}, {it.get('line_comments', 0)} line comments)")
        else:
            out.append(f"- {it['author']} ({what}): {it['body'].strip()[:3000]}")
    out += ["", "### Review threads", ""]
    for t in threads:
        where = f"{t['path']}" + ("" if t["subject"] == "FILE" else f" line {t['line'] or t['original_line']} ({'old' if t['side'] == 'LEFT' else 'new'})")
        flags = ", ".join(x for x in ("resolved" if t["resolved"] else "", "outdated" if t["outdated"] else "") if x)
        out.append(f"#### {where}{f' [{flags}]' if flags else ''}")
        if t.get("diff_hunk"):
            out += ["```diff", "\n".join(t["diff_hunk"].splitlines()[-8:]), "```"]
        out += [f"- {c['author']}: {c['body'].strip()[:2000]}" for c in t["comments"]]
        out.append("")
    text = "\n".join(out) + "\n"
    return text if len(text) <= limit else text[:limit] + "\n(truncated)\n"


MAX_PATCH_CHARS = 400_000  # per PR copy given to the agent / shown (GitHub omits patches of huge files anyway)
PR_CACHE_SECONDS = 60


def _gh_files(owner: str, repo: str, number: int) -> list[dict[str, Any]]:
    out = _run_gh(["api", "--paginate", f"repos/{owner}/{repo}/pulls/{number}/files?per_page=100",
                   "--jq", ".[] | {filename, status, additions, deletions, patch, previous_filename}"], timeout=120)
    return [json.loads(ln) for ln in out.splitlines() if ln.strip()]


CHECK_KIND = {"SUCCESS": "successful", "NEUTRAL": "successful", "SKIPPED": "skipped", "FAILURE": "failing", "ERROR": "failing", "TIMED_OUT": "failing",
              "CANCELLED": "failing", "STARTUP_FAILURE": "failing", "ACTION_REQUIRED": "failing", "STALE": "pending", "PENDING": "pending",
              "IN_PROGRESS": "pending", "QUEUED": "pending", "WAITING": "pending", "EXPECTED": "pending", "REQUESTED": "pending"}


def _check_counts(ctx_conn: dict[str, Any], checks: list[dict[str, Any]]) -> dict[str, int]:
    """failing / successful / skipped / pending checks of the head commit, as GitHub's merge box counts them: from
    GitHub's counts by state (all checks), else from the checks listed."""
    out = {"failing": 0, "successful": 0, "skipped": 0, "pending": 0}
    by_state = (ctx_conn.get("checkRunCountsByState") or []) + (ctx_conn.get("statusContextCountsByState") or [])
    if by_state:
        for s in by_state:
            if s and s.get("count"):
                k = CHECK_KIND.get((s.get("state") or "").upper())
                if k:
                    out[k] += int(s["count"])
    else:
        for c in checks:
            k = CHECK_KIND.get(c["state"])
            if k:
                out[k] += 1
    out["total"] = sum(out.values())
    return out


def _checks(pr: dict[str, Any]) -> tuple[str | None, list[dict[str, Any]]]:
    nodes = (pr.get("commits") or {}).get("nodes") or []
    roll = (((nodes[0] or {}).get("commit") or {}).get("statusCheckRollup") or {}) if nodes else {}
    out = []
    for c in (roll.get("contexts") or {}).get("nodes") or []:
        if not c:
            continue
        if c.get("__typename") == "CheckRun":
            state = (c.get("conclusion") or c.get("status") or "").upper()
            suite = c.get("checkSuite") or {}
            run = suite.get("workflowRun") or {}
            out.append({"name": c.get("name"), "state": state, "url": c.get("detailsUrl"),
                        "workflow": ((run.get("workflow") or {}).get("name")), "event": run.get("event"),
                        "logo": (suite.get("app") or {}).get("logoUrl"), "started_at": c.get("startedAt"), "completed_at": c.get("completedAt")})
        else:
            out.append({"name": c.get("context"), "state": (c.get("state") or "").upper(), "url": c.get("targetUrl"),
                        "description": c.get("description"), "logo": c.get("avatarUrl")})
    order = {"FAILURE": 0, "ERROR": 0, "TIMED_OUT": 0, "CANCELLED": 1, "ACTION_REQUIRED": 1, "PENDING": 2, "IN_PROGRESS": 2, "QUEUED": 2}
    out.sort(key=lambda c: (order.get(c["state"], 3), c["name"] or ""))
    return roll.get("state"), out


def pr_markdown(pr: dict[str, Any], files: list[dict[str, Any]]) -> str:
    """The copy of a pull request the agent reads (and that discussions are attached to)."""
    lines = [f"# {pr['repo']}#{pr['number']}: {pr['title']}", "",
             f"- URL: {pr['url']}", f"- Author: {pr['author']}", f"- Branches: {pr['head']} → {pr['base']}",
             f"- State: {pr['state']}{' (draft)' if pr['draft'] else ''}; review decision: {pr['review_decision'] or 'none'}",
             f"- Size: {pr['changed_files']} files, +{pr['additions']} −{pr['deletions']}", "",
             "## Description", "", (pr["body"] or "(no description)").strip(), "", "## Changed files", ""]
    budget = MAX_PATCH_CHARS
    for f in files:
        lines.append(f"### {f['filename']} ({f['status']}, +{f['additions']} −{f['deletions']})")
        patch = f.get("patch")
        if not patch:
            lines += ["", "(no textual diff: binary or too large)", ""]
            continue
        if len(patch) > budget:
            lines += ["", f"(diff omitted: the PR copy is limited to {MAX_PATCH_CHARS} characters of diff)", ""]
            continue
        budget -= len(patch)
        fence = "````" if "```" in patch else "```"
        lines += ["", f"{fence}diff", patch, fence, ""]
    return "\n".join(lines) + "\n"


_files_memo: dict[str, tuple[str, list[dict[str, Any]]]] = {}  # "o/r#n" -> (head sha, files): a PR's files change only with its head
FILES_MEMO_MAX = 300


def remember_files(key: str, data: dict[str, Any] | None) -> None:
    """Keep the changed files of a fetched / cached PR for its head commit (so re-opening it does not page them again)."""
    try:
        sha = (data or {}).get("pr", {}).get("head_sha")
        raw = (data or {}).get("_raw_files")
    except AttributeError:
        return
    if sha and raw is not None:
        _files_memo[key.lower()] = (sha, raw)
        while len(_files_memo) > FILES_MEMO_MAX:
            _files_memo.pop(next(iter(_files_memo)))


def seed_files(key: str, data: dict[str, Any] | None) -> None:
    """The memo from a cached copy of a PR (its files as shown, turned back into GitHub's form)."""
    try:
        sha = data["pr"]["head_sha"]
        files = data["files"]
    except (KeyError, TypeError):
        return
    if not sha or key.lower() in _files_memo:
        return
    raw = []
    for f in files:
        u = f.get("unified") or ""
        patch = u.split("\n", 2)[2].rstrip("\n") if u.count("\n") >= 2 and not f.get("binary_or_large") else None
        raw.append({"filename": f["path"], "previous_filename": f.get("previous_path"), "status": f.get("status"),
                    "additions": f.get("additions", 0), "deletions": f.get("deletions", 0), "patch": patch})
    remember_files(key, {"pr": data["pr"], "_raw_files": raw})


def fetch_pr(owner: str, repo: str, number: int, graphql: Callable[[str, dict], dict], files_fn: Callable[[str, str, int], list]) -> dict[str, Any]:
    d = graphql(PR_QUERY, {"owner": owner, "name": repo, "number": number})
    r = d.get("repository") or {}
    p = r.get("pullRequest")
    if not p:
        raise ApiError(404, "PR_NOT_FOUND", f"{owner}/{repo}#{number} is not a pull request visible to the server's gh account (it may be an issue)")
    ci, checks = _checks(p)
    head = (((p.get("commits") or {}).get("nodes") or [{}])[0] or {}).get("commit") or {}
    req = [n.get("requestedReviewer") or {} for n in (p.get("reviewRequests") or {}).get("nodes") or [] if n]
    pr = {
        "repo": r["nameWithOwner"], "private": bool(r.get("isPrivate")), "number": p["number"], "title": p["title"], "url": p["url"],
        "body": p.get("body") or "", "state": p.get("state"), "draft": bool(p.get("isDraft")), "author": (p.get("author") or {}).get("login"),
        "author_avatar": (p.get("author") or {}).get("avatarUrl"), "author_bot": (p.get("author") or {}).get("__typename") == "Bot",
        "author_association": p.get("authorAssociation"),
        "created_at": p.get("createdAt"), "updated_at": p.get("updatedAt"), "mergeable": p.get("mergeable"), "merge_state": p.get("mergeStateStatus"),
        "additions": p.get("additions", 0), "deletions": p.get("deletions", 0), "changed_files": p.get("changedFiles", 0),
        "commits": (p.get("allCommits") or {}).get("totalCount"),
        "base": p.get("baseRefName"), "head": p.get("headRefName"), "review_decision": p.get("reviewDecision"),
        "labels": [{"name": lb["name"], "color": lb.get("color")} for lb in (p.get("labels") or {}).get("nodes") or []],
        "reviews": [{"author": (v.get("author") or {}).get("login"), "avatar": (v.get("author") or {}).get("avatarUrl"), "state": v.get("state"),
                     "submitted_at": v.get("submittedAt"), "url": v.get("url")}
                    for v in (p.get("latestReviews") or {}).get("nodes") or [] if v],
        "requested": [n.get("login") or n.get("slug") for n in req],
        "avatars": {(n.get("login") or n.get("slug")): n["avatarUrl"] for n in req if n.get("avatarUrl") and (n.get("login") or n.get("slug"))},
        "head_sha": head.get("oid"),
        "ci": ci, "checks": checks, "check_counts": _check_counts(((head.get("statusCheckRollup") or {}).get("contexts") or {}), checks),
        "node_id": p.get("id"),
        # the merge button's methods (GitHub's order), and the one GitHub preselects for you
        "merge_methods": [m for m, k in (("MERGE", "mergeCommitAllowed"), ("SQUASH", "squashMergeAllowed"), ("REBASE", "rebaseMergeAllowed")) if r.get(k, True)],
        "merge_default": r.get("viewerDefaultMergeMethod"),
    }
    key = f"{owner}/{repo}#{number}".lower()
    memo = _files_memo.get(key)
    if memo and pr["head_sha"] and memo[0] == pr["head_sha"]:
        files = memo[1]
        gh_limits.LIMITER.cache(True)
    else:
        files = files_fn(owner, repo, number)
        gh_limits.LIMITER.cache(False)
        if pr["head_sha"]:
            remember_files(key, {"pr": pr, "_raw_files": files})
    viewed = fetch_viewed(graphql, owner, repo, number)
    return {"pr": pr, "files": [
        {"path": f["filename"], "previous_path": f.get("previous_filename"), "status": f["status"], "additions": f.get("additions", 0),
         "deletions": f.get("deletions", 0), "unified": (f"--- a/{f.get('previous_filename') or f['filename']}\n+++ b/{f['filename']}\n{f['patch']}\n" if f.get("patch") else ""),
         "binary_or_large": not f.get("patch"), "viewed": viewed.get(f["filename"], "UNVIEWED")}
        for f in files]}


_pr_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def _check_names(owner: str, repo: str) -> None:
    if not NAME.match(owner) or not NAME.match(repo):
        raise ApiError(400, "INVALID_REPO", "invalid repository name")


def repo_wiki(ctx: AppContext, repo: str) -> str | None:
    from .models import GithubRepoWiki

    with ctx.db.read() as s:
        row = s.get(GithubRepoWiki, repo.lower())
        return row.workspace_id if row else None


@router.get("/github/pr/{owner}/{repo}/{number}")
async def get_pull_request(owner: str, repo: str, number: int, refresh: bool = Query(False), cached: bool = Query(False),
                           auth: tuple[AppContext, str] = Depends(require_owner)):
    """A pull request for its tab: details, checks, reviews, changed files; writes the copy the agent discusses.
    cached=true (a tab's first load): a copy from the local cache when there is one, refreshed in the background."""
    from . import github_cache as gc

    ctx, _ = auth
    _check_names(owner, repo)
    key = f"{owner}/{repo}#{number}".lower()
    hit = _pr_cache.get(key)
    graphql = _hooks(ctx)[0]
    files_fn = ctx.extra.get("gh_pr_files", _gh_files)
    disk = gc.get(ctx, key, "pr") if cached and not refresh and not (hit and time.time() - hit[0] < PR_CACHE_SECONDS) else None
    source = "github"
    if hit and not refresh and time.time() - hit[0] < PR_CACHE_SECONDS:
        data = hit[1]
        source = "memory"
        if not gc.has(ctx, key, "pr"):  # (filled by another reader): keep a copy for the next first load
            await asyncio.to_thread(gc.put, ctx, key, "pr", data)
    elif disk is not None:
        data, fetched = disk  # not put into _pr_cache: actions keep using data fetched in this process
        seed_files(key, data)  # the check on GitHub reuses these files when the head has not moved
        hit = (fetched, data)
        source = "cache"

        def fresh(new: dict[str, Any], changed: bool) -> None:
            _pr_cache[key] = (time.time(), new)  # fetched now, in this process: the tab's reload and actions use it
        gc.revalidate(ctx, key, "pr", lambda: fetch_pr(owner, repo, number, graphql, files_fn), fresh)
    else:
        hit = None
        data = await asyncio.to_thread(fetch_pr, owner, repo, number, graphql, files_fn)
        _pr_cache[key] = (time.time(), data)
        await asyncio.to_thread(gc.put, ctx, key, "pr", data)
    # the copy the agent reads; discussions attach to it like to a document of the repo's wiki (also written when
    # the PR came into the cache another way, e.g. a local sync, before its tab was opened)
    # (rewritten only here, during a load — the tab re-opens it right after — and only when its text changes, so the
    # version a discussion is asked against always matches)
    snap = ctx.settings.snapshots_dir / "github" / owner.lower() / repo.lower()
    raw = [{"filename": f["path"], "status": f["status"], "additions": f["additions"], "deletions": f["deletions"],
            "patch": f["unified"].split("\n", 2)[2].rstrip("\n") if f["unified"] else None} for f in data["files"]]
    text = pr_markdown(data["pr"], raw)
    target = snap / f"{number}.md"
    if hit is None or not target.is_file() or target.read_text(encoding="utf-8") != text:
        snap.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    wiki = repo_wiki(ctx, data["pr"]["repo"])
    if wiki and ctx.workspaces is not None and wiki not in ctx.workspaces.runtimes:
        wiki = None  # that folder is not open in this window (any more): ask again
    return {**data, "wiki_workspace_id": wiki, "doc_path": f".waw-github/{owner.lower()}/{repo.lower()}/{number}.md",
            "cache": {"source": source, "token": gc.token(ctx, key), "fetched_at": hit[0] if hit else time.time()}}


class RepoWikiIn(BaseModel):
    repo: str
    workspace_id: str


@router.put("/github/repo-wiki")
async def set_repo_wiki(body: RepoWikiIn, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    """Which wiki folder the agent uses for this repository's pull requests (asked once per repository)."""
    from .models import GithubRepoWiki

    if not (await hub_status(ctx, request))["available"]:
        raise ApiError(403, "NOT_GITHUB_OWNER", "only the server's owner signed in with GitHub can change this")
    parts = body.repo.split("/")
    if len(parts) != 2:
        raise ApiError(400, "INVALID_REPO", "repo must be owner/name")
    _check_names(*parts)
    if ctx.workspaces is not None and body.workspace_id not in ctx.workspaces.runtimes:
        raise ApiError(400, "WORKSPACE_NOT_OPEN", "choose a folder that is open in this window")
    with ctx.db.write() as s:
        row = s.get(GithubRepoWiki, body.repo.lower())
        if row is None:
            s.add(GithubRepoWiki(repo=body.repo.lower(), workspace_id=body.workspace_id))
        else:
            row.workspace_id = body.workspace_id
    return {"repo": body.repo.lower(), "workspace_id": body.workspace_id}


@router.get("/github/repo-wikis")
def list_repo_wikis(auth: tuple[AppContext, str] = Depends(require_owner)):
    from .models import GithubRepoWiki

    ctx, _ = auth
    with ctx.db.read() as s:
        return {"repos": [{"repo": r.repo, "workspace_id": r.workspace_id} for r in s.query(GithubRepoWiki).order_by(GithubRepoWiki.repo).all()]}


# ---------------------------------------------------------------------- review comments: read, draft, publish

def gh_rest(method: str, path: str, body: dict[str, Any] | None = None, reconcile=None) -> Any:
    """`gh api` REST call (under the rate limiter); JSON body on stdin. Lists are fetched with --paginate."""
    args = ["api", "-X", method, path]
    if method == "GET":
        args.insert(1, "--paginate")
    if body is not None:
        args += ["--input", "-"]
    p = gh_limits.run_gh(args, input=json.dumps(body) if body is not None else None, timeout=90, mutation=method != "GET",
                         reconcile=reconcile, dedupe=method == "GET")
    if p.rc != 0:
        kind = gh_limits.classify(p.status, gh_limits.error_text(p), p.last)
        if kind in ("primary", "secondary", "auth"):
            gh_limits.raise_for(p)
        out = (p.out or "").strip()
        msg = (p.err or out).strip()
        try:  # GitHub's JSON error: {"message": ..., "errors": [...]}
            j = json.loads(out)
            detail = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in j.get("errors") or [])
            msg = j.get("message", msg) + (f": {detail}" if detail else "")
        except (ValueError, AttributeError):
            pass
        raise ApiError(502, "GH_ERROR", f"GitHub refused: {msg[-400:]}")
    out = p.out.strip()
    if not out:
        return None
    if method == "GET":
        # --paginate prints one JSON document per page: [..][..] — decode them all and join lists
        dec = json.JSONDecoder()
        docs: list[Any] = []
        i = 0
        while i < len(out):
            obj, i = dec.raw_decode(out, i)
            docs.append(obj)
            while i < len(out) and out[i].isspace():
                i += 1
        if all(isinstance(d, list) for d in docs):
            return [x for d in docs for x in d]
        return docs[0] if len(docs) == 1 else docs
    return json.loads(out)


def _rest(ctx: AppContext) -> Callable[..., Any]:
    return ctx.extra.get("gh_rest", gh_rest)


async def require_owner_mutating(request: Request, ctx: AppContext = Depends(require_auth_mutating)) -> tuple[AppContext, str]:
    st = await hub_status(ctx, request)
    if not st["available"]:
        raise ApiError(403, "NOT_GITHUB_OWNER", "only the server's owner signed in with GitHub can do this")
    return ctx, st["owner"]


def _comment_dict(c: dict[str, Any]) -> dict[str, Any]:
    return {"id": c["id"], "path": c.get("path"), "line": c.get("line"), "side": c.get("side") or "RIGHT",
            "start_line": c.get("start_line"), "start_side": c.get("start_side"), "original_line": c.get("original_line"),
            "outdated": c.get("line") is None, "body": c.get("body") or "", "author": (c.get("user") or {}).get("login"),
            "created_at": c.get("created_at"), "in_reply_to_id": c.get("in_reply_to_id"), "url": c.get("html_url"),
            "diff_hunk": c.get("diff_hunk")}


def _styles(raw: Any) -> dict[str, str]:
    """The agent's {style id: text} for a comment, without the default (its body)."""
    from .evidence import STYLE_ID

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    return {k: str(v).strip()[:20000] for k, v in raw.items() if isinstance(k, str) and STYLE_ID.match(k) and k != "default"
            and isinstance(v, str) and v.strip()}


def draft_text(d: dict[str, Any], style: str) -> str:
    """What a draft says in a style (its own choice wins over the global one): your edited text in every style, else
    the agent's text in that style, else its default body."""
    s = d.get("style") or style
    if d.get("edited") or s == "default":
        return d["body"]
    return (d.get("styles") or {}).get(s) or d["body"]


def _with_finding_styles(ctx: AppContext, owner: str, repo: str, number: int, dd: list[dict[str, Any]]) -> None:
    """Each agent comment's finding: its judgment (shown beside it) and, unless the agent wrote one, its structured text."""
    if not any(d["finding"] for d in dd):
        return
    from . import evidence as ev

    details = ev.finding_details(ctx, f"{owner}/{repo}", number)
    for d in dd:
        x = details.get(d["finding"] or "")
        d["finding_info"] = x["info"] if x else None
        if x and "structured" not in d["styles"]:
            d["styles"] = {**d["styles"], "structured": x["structured"]}


def _draft_dict(d: Any) -> dict[str, Any]:
    return {"id": d.id, "path": d.path, "subject": d.subject or "line", "side": d.side, "line": d.line, "start_side": d.start_side, "start_line": d.start_line,
            "line_text": d.line_text, "body": d.body, "created_at": d.created_at.isoformat() if d.created_at else None,
            "origin": d.origin or "user", "decision": d.decision or "accepted", "thread_id": d.thread_id,
            "original_body": d.original_body, "edited": bool(d.original_body) and d.original_body.strip() != (d.body or "").strip(),
            "discard_reason": d.discard_reason, "severity": d.severity, "category": d.category, "finding": d.finding,
            "styles": _styles(d.styles), "style": d.style}


@router.get("/github/pr/{owner}/{repo}/{number}/comments")
async def pr_comments(owner: str, repo: str, number: int, cached: bool = Query(False), auth: tuple[AppContext, str] = Depends(require_owner)):
    """Everything reviewers said: review threads (resolved/outdated, line or file), the conversation (review
    summaries and general comments), your unpublished drafts, and your pending review started on github.com."""
    from .models import GithubPrDraft

    ctx, _ = auth
    _check_names(owner, repo)
    graphql = _hooks(ctx)[0]
    from . import github_cache as gc

    key = f"{owner}/{repo}#{number}".lower()
    agent_reviews = await asyncio.to_thread(import_agent_reviews, ctx, owner, repo, number)
    disk = gc.get(ctx, key, "comments") if cached else None
    snap = ctx.settings.snapshots_dir / "github" / owner.lower() / repo.lower()

    def fetch_both() -> dict[str, Any]:
        return {"threads": fetch_threads(graphql, owner, repo, number), "conv": fetch_conversation(graphql, owner, repo, number)}
    if disk is not None:
        threads, conv = disk[0]["threads"], disk[0]["conv"]

        def fresh(new: dict[str, Any], changed: bool) -> None:
            if changed:  # the agent reads the review discussion next to the PR copy
                snap.mkdir(parents=True, exist_ok=True)
                (snap / f"{number}.discussion.md").write_text(discussion_markdown(new["threads"], new["conv"]), encoding="utf-8")
        gc.revalidate(ctx, key, "comments", fetch_both, fresh)
    else:
        threads, conv = await asyncio.gather(asyncio.to_thread(fetch_threads, graphql, owner, repo, number),
                                             asyncio.to_thread(fetch_conversation, graphql, owner, repo, number))
        await asyncio.to_thread(gc.put, ctx, key, "comments", {"threads": threads, "conv": conv})
    copilot = copilot_blocking(threads)
    if disk is None:
        note_copilot(ctx, auth[1], f"{owner}/{repo}", number, copilot)  # fresh from GitHub: the review list follows
    from .review_learning import record_reviewer_comments, safely

    await asyncio.to_thread(safely, record_reviewer_comments, ctx, owner, repo, number, threads, auth[1], default=0)  # points the agent missed
    with ctx.db.read() as s:
        drafts = s.query(GithubPrDraft).filter_by(repo=f"{owner}/{repo}".lower(), number=number).order_by(GithubPrDraft.created_at).all()
        dd = [_draft_dict(d) for d in drafts]
    _with_finding_styles(ctx, owner, repo, number, dd)
    _remember_participants(f"{owner}/{repo}#{number}".lower(), [(c.get("author"), "commenter") for c in conv["items"]]
                           + [(c.get("author"), "commenter") for t in threads for c in t.get("comments") or []])
    # the agent reads the review discussion next to the PR copy
    snap.mkdir(parents=True, exist_ok=True)
    (snap / f"{number}.discussion.md").write_text(discussion_markdown(threads, conv), encoding="utf-8")
    return {"threads": threads, "conversation": conv["items"], "timeline": conv["timeline"], "details": conv["details"],
            "older_hidden": conv["older_hidden"], "drafts": dd,
            "pending_on_github": conv["pending_comments"] if conv["pending_review_id"] else None, "agent_reviews": agent_reviews,
            "copilot": {"blocking": len(copilot), "threads": copilot},
            "cache": {"source": "cache" if disk is not None else "github", "token": gc.token(ctx, key)}}


CURSOR = re.compile(r"^[A-Za-z0-9+/=_-]{1,300}$")


@router.get("/github/pr/{owner}/{repo}/{number}/timeline")
async def pr_timeline(owner: str, repo: str, number: int, after: str = Query(...), before: str | None = Query(None),
                      auth: tuple[AppContext, str] = Depends(require_owner)):
    """The Conversation tab's "Load more…": the next hidden items of the timeline (after `after`, before `before`)."""
    ctx, _ = auth
    _check_names(owner, repo)
    if not CURSOR.match(after) or (before is not None and not CURSOR.match(before)):
        raise ApiError(400, "INVALID_CURSOR", "invalid timeline cursor")
    return await asyncio.to_thread(fetch_timeline_page, _hooks(ctx)[0], owner, repo, number, after, before)


def _fetch_all(ctx: AppContext, repo_full: str, number: int) -> dict[str, Any]:
    """Prefetch: what a PR's tab first loads (details, files, viewed, checks; threads and conversation)."""
    from . import github_cache as gc

    owner, repo = repo_full.split("/", 1)
    graphql = _hooks(ctx)[0]
    seed_files(f"{repo_full}#{number}", gc.peek(ctx, f"{repo_full}#{number}", "pr"))
    return {"pr": fetch_pr(owner, repo, number, graphql, ctx.extra.get("gh_pr_files", _gh_files)),
            "comments": {"threads": fetch_threads(graphql, owner, repo, number), "conv": fetch_conversation(graphql, owner, repo, number)}}


def _cache_stale(ctx: AppContext, owner: str, repo: str, number: int, parts: tuple[str, ...] = ("pr", "comments", "people")) -> None:
    from . import github_cache as gc

    gc.mark_stale(ctx, f"{owner}/{repo}#{number}", parts)


def _pr_node(ctx: AppContext, owner: str, repo: str, number: int) -> dict[str, Any]:
    key = f"{owner}/{repo}#{number}".lower()
    hit = _pr_cache.get(key)
    if hit:
        return hit[1]["pr"]
    data = fetch_pr(owner, repo, number, _hooks(ctx)[0], ctx.extra.get("gh_pr_files", _gh_files))
    _pr_cache[key] = (time.time(), data)
    return data["pr"]


class ViewedIn(BaseModel):
    path: str
    viewed: bool


@router.put("/github/pr/{owner}/{repo}/{number}/viewed")
async def set_viewed(owner: str, repo: str, number: int, body: ViewedIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Mark a file viewed / not viewed on GitHub (shared with github.com)."""
    ctx, _ = auth
    _check_names(owner, repo)
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    graphql = _hooks(ctx)[0]
    q, key = (M_VIEWED, "markFileAsViewed") if body.viewed else (M_UNVIEWED, "unmarkFileAsViewed")
    await asyncio.to_thread(_mutate, graphql, q, {"pr": pr["node_id"], "path": body.path}, key)
    hit = _pr_cache.get(f"{owner}/{repo}#{number}".lower())
    if hit:
        for f in hit[1]["files"]:
            if f["path"] == body.path:
                f["viewed"] = "VIEWED" if body.viewed else "UNVIEWED"
    from . import github_cache as gc

    await asyncio.to_thread(gc.set_viewed, ctx, f"{owner}/{repo}#{number}", body.path, "VIEWED" if body.viewed else "UNVIEWED")
    return {"path": body.path, "viewed": "VIEWED" if body.viewed else "UNVIEWED"}


class ResolveIn(BaseModel):
    resolved: bool


@router.post("/github/pr/{owner}/{repo}/{number}/threads/{thread_id}/resolve")
async def resolve_thread(owner: str, repo: str, number: int, thread_id: str, body: ResolveIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx, _ = auth
    _check_names(owner, repo)
    if not re.fullmatch(r"[A-Za-z0-9_=-]{4,100}", thread_id):
        raise ApiError(400, "INVALID_THREAD", "invalid thread id")
    q, key = (M_RESOLVE, "resolveReviewThread") if body.resolved else (M_UNRESOLVE, "unresolveReviewThread")
    res = await asyncio.to_thread(_mutate, _hooks(ctx)[0], q, {"id": thread_id}, key)
    return {"id": thread_id, "resolved": bool(((res or {}).get("thread") or {}).get("isResolved", body.resolved))}


class ConversationIn(BaseModel):
    body: str


@router.post("/github/pr/{owner}/{repo}/{number}/conversation", status_code=201)
async def add_conversation_comment(owner: str, repo: str, number: int, body: ConversationIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """A general comment on the pull request (posted immediately)."""
    ctx, _ = auth
    _check_names(owner, repo)
    if not body.body.strip():
        raise ApiError(400, "INVALID_COMMENT", "a comment needs text")
    res = await asyncio.to_thread(_rest(ctx), "POST", f"repos/{owner}/{repo}/issues/{number}/comments", {"body": body.body.strip()})
    note_mine(owner, repo, number)
    return {"kind": "comment", "id": (res or {}).get("id"), "author": ((res or {}).get("user") or {}).get("login"),
            "body": (res or {}).get("body", body.body.strip()), "created_at": (res or {}).get("created_at"), "url": (res or {}).get("html_url")}


class DraftIn(BaseModel):
    path: str
    subject: str = "line"  # line | file (a comment on the whole file)
    side: str = "RIGHT"
    line: int = 0
    start_side: str | None = None
    start_line: int | None = None
    line_text: str = ""
    body: str


@router.post("/github/pr/{owner}/{repo}/{number}/drafts", status_code=201)
def add_draft(owner: str, repo: str, number: int, body: DraftIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    from .db import new_id
    from .models import GithubPrDraft

    ctx, _ = auth
    _check_names(owner, repo)
    if body.subject not in ("line", "file"):
        raise ApiError(400, "INVALID_COMMENT", "subject must be line or file")
    if body.subject == "file":
        body.line, body.side, body.start_line, body.start_side = 0, "RIGHT", None, None
        if not body.body.strip():
            raise ApiError(400, "INVALID_COMMENT", "a comment needs text")
    elif body.side not in ("LEFT", "RIGHT") or (body.start_side not in (None, "LEFT", "RIGHT")) or not body.body.strip() or body.line < 1:
        raise ApiError(400, "INVALID_COMMENT", "a comment needs text, a line and a side (LEFT/RIGHT)")
    if body.start_line is not None and (body.start_line < 1 or (body.start_side == body.side and body.start_line >= body.line)):
        body.start_line = body.start_side = None  # a "range" of one line
    with ctx.db.write() as s:
        d = GithubPrDraft(id=new_id(), repo=f"{owner}/{repo}".lower(), number=number, path=body.path, subject=body.subject, side=body.side, line=body.line,
                          start_side=body.start_side if body.start_line else None, start_line=body.start_line,
                          line_text=body.line_text[:4000], body=body.body.strip())
        s.add(d)
        s.flush()
        return _draft_dict(d)


class DraftEditIn(BaseModel):
    body: str | None = None
    decision: str | None = None  # accepted (apply) | proposed | discarded — for agent suggestions
    discard_reason: str | None = None  # why an agent suggestion is discarded (review learning); "" clears it
    style: str | None = None  # the style for this comment (an id of evidence.comment_styles, or "default"); "" follows the global one


@router.patch("/github/pr/{owner}/{repo}/{number}/drafts/{draft_id}")
def edit_draft(owner: str, repo: str, number: int, draft_id: str, body: DraftEditIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    from .models import GithubPrDraft

    ctx, _ = auth
    with ctx.db.write() as s:
        d = s.get(GithubPrDraft, draft_id)
        if d is None or d.repo != f"{owner}/{repo}".lower() or d.number != number:
            raise ApiError(404, "DRAFT_NOT_FOUND", "draft comment not found")
        if body.body is not None:
            if not body.body.strip():
                raise ApiError(400, "INVALID_COMMENT", "a comment needs text")
            if d.origin == "agent" and d.original_body is None:  # review learning compares it with what is published
                d.original_body = d.body
            d.body = body.body.strip()
        if body.decision is not None:
            if body.decision not in ("accepted", "proposed", "discarded"):
                raise ApiError(400, "INVALID_DECISION", "decision must be accepted, proposed or discarded")
            d.decision = body.decision
            if body.decision != "discarded":
                d.discard_reason = None
        if body.style is not None:
            from .evidence import style_ids

            if body.style and body.style not in style_ids(ctx):
                raise ApiError(400, "INVALID_STYLE", "style must be one of " + ", ".join(sorted(style_ids(ctx))))
            d.style = body.style or None
        if body.discard_reason is not None:
            from .review_learning import REASONS

            if body.discard_reason and body.discard_reason not in REASONS:
                raise ApiError(400, "INVALID_REASON", "reason must be one of " + ", ".join(REASONS))
            d.discard_reason = body.discard_reason or None
        return _draft_dict(d)


def drop_suggestions(s: Any, full: str, number: int, keep: Any = None) -> int:
    """Remove the agent's undecided suggestions of a PR (not applied, discarded or edited; `keep(draft)` spares some).
    Not a discard: nothing is recorded for review learning."""
    from .models import GithubPrDraft

    n = 0
    for d in s.query(GithubPrDraft).filter_by(repo=full.lower(), number=number, origin="agent", decision="proposed").all():
        if (d.original_body and d.original_body.strip() != (d.body or "").strip()) or (keep and keep(d)):
            continue
        s.delete(d)
        n += 1
    return n


def delete_agent_comments(ctx: AppContext, full: str, number: int, scope: str) -> int:
    """Delete the agent's comments of a PR in the app (nothing on GitHub): `undecided` (not applied, discarded or edited)
    or `all`. A finished review whose comments were not brought in yet is closed, so they do not come back; a review
    still running is left alone. Not a discard: nothing is recorded for review learning."""
    from .models import GithubPrDraft, Message

    with ctx.db.write() as s:
        if scope == "all":
            gone = s.query(GithubPrDraft).filter_by(repo=full.lower(), number=number, origin="agent").all()
            for d in gone:
                s.delete(d)
            n = len(gone)
        else:
            n = drop_suggestions(s, full, number)
        owner, repo = full.split("/", 1)
        key = _review_key(owner, repo, number)
        runs = kv_get(ctx, key, []) or []
        closed = False
        for r in runs:
            m = s.get(Message, r.get("message_id")) if r.get("state") == "running" else None
            if m is not None and m.status == "completed":
                r.update(state="done", added=0, problem="its comments were deleted before they were brought in")
                closed = True
    if closed:
        kv_put(ctx, key, runs)
    return n


class AgentCommentsDeleteIn(BaseModel):
    prs: list[dict[str, Any]]  # [{"repo": "owner/name", "number": n}]
    scope: str = "undecided"  # undecided | all


@router.post("/github/agent-comments/delete")
def delete_agent_comments_route(body: AgentCommentsDeleteIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx, _ = auth
    if body.scope not in ("undecided", "all"):
        raise ApiError(400, "BAD_SCOPE", "scope is undecided or all")
    if not body.prs or len(body.prs) > 500:
        raise ApiError(400, "BAD_PRS", "1 to 500 pull requests")
    prs = []
    for p in body.prs:
        repo, number = str(p.get("repo") or ""), p.get("number")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not isinstance(number, int) or number < 1:
            raise ApiError(400, "BAD_PRS", f"not a pull request: {p}")
        prs.append((repo, number))
    removed = {f"{r}#{n}": delete_agent_comments(ctx, r, n, body.scope) for r, n in prs}
    return {"removed": removed, "total": sum(removed.values())}


@router.delete("/github/pr/{owner}/{repo}/{number}/drafts/{draft_id}")
def delete_draft(owner: str, repo: str, number: int, draft_id: str, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    from .models import GithubPrDraft

    ctx, _ = auth
    with ctx.db.write() as s:
        d = s.get(GithubPrDraft, draft_id)
        if d is None or d.repo != f"{owner}/{repo}".lower() or d.number != number:
            raise ApiError(404, "DRAFT_NOT_FOUND", "draft comment not found")
        gone = {**_draft_dict(d), "repo": d.repo, "number": d.number}
        s.delete(d)
    from .review_learning import record_deleted, safely

    safely(record_deleted, ctx, gone)  # deleting an agent suggestion is discarding it (review learning)
    return {"deleted": draft_id}


class SubmitIn(BaseModel):
    event: str = "COMMENT"  # COMMENT | APPROVE | REQUEST_CHANGES
    body: str = ""
    style: str = "default"  # the agent comments' style (evidence.comment_styles, or "default"); a comment's own choice wins


@router.post("/github/pr/{owner}/{repo}/{number}/review")
async def submit_review(owner: str, repo: str, number: int, body: SubmitIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Publish your drafts (line and file comments) and a summary to GitHub as one review, as the server's gh account.
    A pending review you started on github.com is reused, so its comments are submitted too."""
    from .models import GithubPrDraft

    ctx, owner_login = auth
    _check_names(owner, repo)
    if body.event not in ("COMMENT", "APPROVE", "REQUEST_CHANGES"):
        raise ApiError(400, "INVALID_EVENT", "event must be COMMENT, APPROVE or REQUEST_CHANGES")
    with ctx.db.read() as s:
        drafts = s.query(GithubPrDraft).filter_by(repo=f"{owner}/{repo}".lower(), number=number).order_by(GithubPrDraft.created_at).all()
        everything = [_draft_dict(d) for d in drafts]
    dd = [d for d in everything if d["decision"] == "accepted"]  # agent suggestions only once you chose Apply
    from .evidence import style_ids

    if body.style not in style_ids(ctx):
        raise ApiError(400, "INVALID_STYLE", "style must be one of " + ", ".join(sorted(style_ids(ctx))))
    _with_finding_styles(ctx, owner, repo, number, dd)
    text = {d["id"]: draft_text(d, body.style) if d["origin"] == "agent" else d["body"] for d in dd}  # what is published
    general = [text[d["id"]].strip() for d in dd if d["subject"] == "pr"]  # general comments: part of the review's summary
    summary = "\n\n---\n\n".join(x for x in [body.body.strip(), *general] if x)
    discarded = [d["id"] for d in everything if d["decision"] == "discarded"]
    undecided = sum(1 for d in everything if d["decision"] == "proposed")
    graphql = _hooks(ctx)[0]
    conv = await asyncio.to_thread(fetch_conversation, graphql, owner, repo, number)
    pending, pending_n = conv["pending_review_id"], conv["pending_comments"]
    if not dd and not pending_n and not summary and body.event != "APPROVE":
        raise ApiError(400, "EMPTY_REVIEW", "write a comment or a summary first")
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)

    def publish() -> str | None:
        created = False
        review = pending
        if review is None:
            review = _mutate(graphql, M_ADD_REVIEW, {"pr": pr["node_id"], "commit": pr.get("head_sha")}, "addPullRequestReview")["pullRequestReview"]["id"]
            created = True
        try:
            for d in dd:
                if d["subject"] == "pr":
                    continue
                v: dict[str, Any] = {"review": review, "path": d["path"], "body": text[d["id"]]}
                if d["subject"] == "file":
                    v["subject"] = "FILE"
                else:
                    v.update({"line": d["line"], "side": d["side"], "subject": "LINE"})
                    if d["start_line"]:
                        v.update({"startLine": d["start_line"], "startSide": d["start_side"] or d["side"]})
                try:
                    _mutate(graphql, M_ADD_THREAD, v, "addPullRequestReviewThread")
                except ApiError as exc:
                    where = d["path"] if d["subject"] == "file" else f"{d['path']} line {d['line']}"
                    raise ApiError(exc.status, exc.code, f"{exc.message} (comment on {where})")
            res = _mutate(graphql, M_SUBMIT, {"review": review, "event": body.event, "body": summary or None}, "submitPullRequestReview")
            return (res.get("pullRequestReview") or {}).get("url")
        except ApiError:
            if created:  # leave nothing half-done on GitHub; the drafts stay here
                try:
                    _mutate(graphql, M_DELETE_REVIEW, {"review": review}, "deletePullRequestReview")
                except ApiError:
                    log.warning("could not delete the unfinished review on %s/%s#%d", owner, repo, number)
            raise

    url = await asyncio.to_thread(publish)
    from . import review_learning as rl

    spots = rl.safely(rl.agent_spots, ctx, f"{owner}/{repo}".lower(), number, default=[])  # before the drafts go
    with ctx.db.write() as s:
        s.query(GithubPrDraft).filter(GithubPrDraft.id.in_([d["id"] for d in dd] + discarded)).delete(synchronize_session=False)
    # review learning is not essential here: the review is on GitHub, a failure in learning must not turn it into an error
    learned = rl.safely(rl.record_published, ctx, owner, repo, number, [d for d in everything if d["decision"] != "proposed"], spots,
                        default={"agent": 0, "missed": 0})
    rl.safely(rl.distill_soon, ctx)
    _pr_cache.pop(f"{owner}/{repo}#{number}".lower(), None)
    _cache_stale(ctx, owner, repo, number)
    # the review list: this PR moves at once (no waiting for GitHub), and the list is checked on GitHub in the background
    note_mine(owner, repo, number, {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED", "COMMENT": "COMMENTED"}.get(body.event))
    _start_refresh(_hooks(ctx)[0], owner_login, load_prefs(ctx)["watched_repos"], ctx)
    log.info("published review on %s/%s#%d (%s, %d comments, %d from github.com)", owner, repo, number, body.event, len(dd), pending_n)
    return {"published": len(dd), "from_github": pending_n, "event": body.event, "url": url, "undecided": undecided,
            "learning_cases": learned["agent"] + learned["missed"], "learning": learned}


class ReplyIn(BaseModel):
    body: str


@router.post("/github/pr/{owner}/{repo}/{number}/comments/{comment_id}/reply", status_code=201)
async def reply_comment(owner: str, repo: str, number: int, comment_id: int, body: ReplyIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Reply to an existing review thread on GitHub (published immediately)."""
    ctx, _ = auth
    _check_names(owner, repo)
    if not body.body.strip():
        raise ApiError(400, "INVALID_COMMENT", "a reply needs text")
    res = await asyncio.to_thread(_rest(ctx), "POST", f"repos/{owner}/{repo}/pulls/{number}/comments/{comment_id}/replies", {"body": body.body.strip()})
    note_mine(owner, repo, number)
    return _comment_dict(res or {"id": 0})


# ---------------------------------------------------------------------- hub preferences (kv_settings)


DEFAULT_PREFS: dict[str, Any] = {"hidden_repos": [], "watched_repos": [], "priority_requesters": [], "priority_meta": True, "show_approved": False,
                                 "starred": [], "unstarred": [], "core_maintainers": [], "deferred": {}, "codeowned": True,
                                 "hidden_prs": {}}


def load_prefs(ctx: AppContext) -> dict[str, Any]:
    from . import issue_watch
    from .auto_review import settings
    from .review_priority import normalize

    prefs = normalize({**DEFAULT_PREFS, **kv_get(ctx, "github_hub_prefs", {})})
    prefs["auto_review"] = settings(prefs.get("auto_review"))
    prefs["issue_watch"] = issue_watch.settings(prefs.get("issue_watch"))
    return prefs


def pr_key(p: dict[str, Any]) -> str:
    return f"{p['repo']}#{p['number']}".lower()


def with_level(p: dict[str, Any], prefs: dict[str, Any], agent_results: dict[str, Any] | None) -> dict[str, Any]:
    """The PR with its priority level: by hand, else the most urgent of hard rules and agent, else the default."""
    from .review_priority import final_level, normalize

    if "priority_levels" not in prefs:
        prefs = normalize(prefs)
    lv = final_level(p, prefs, (agent_results or {}).get(pr_key(p)))
    return {**p, "level": lv["level"], "level_rank": lv["rank"], "level_source": lv["source"], "level_reasons": lv["reasons"],
            "priority": lv["priority"]}


def is_priority(p: dict[str, Any], prefs: dict[str, Any]) -> bool:
    """More urgent than the default level (kept for older callers)."""
    return with_level(p, prefs, None)["priority"]


def apply_prefs(data: dict[str, Any], prefs: dict[str, Any], agent_results: dict[str, Any] | None = None) -> dict[str, Any]:
    """Hide removed repositories, leave out quiet approved PRs, and give each PR its priority level."""
    from .review_priority import normalize

    prefs = normalize(prefs) if "priority_levels" not in prefs else prefs
    hidden = {r.lower() for r in prefs.get("hidden_repos") or []}
    visible = [p for p in data.get("items", []) if p["repo"].lower() not in hidden
               and (prefs.get("codeowned", True) or p.get("requested") != "codeowner")]  # turned off: gone at once
    quiet = [p for p in visible if p.get("approved_no_news")] if not prefs.get("show_approved") else []
    items = [with_level(p, prefs, agent_results) for p in visible if p not in quiet]
    watching = {r.lower() for r in prefs.get("watched_repos") or []}  # a repository just unwatched disappears at once
    watched = [{**with_level(p, prefs, agent_results), "priority": False, "watched": True} for p in data.get("watched", [])
               if p["repo"].lower() not in hidden and p["repo"].lower() in watching and (prefs.get("show_approved") or not p.get("approved_no_news"))]
    bot_cc = [with_level(p, prefs, agent_results) for p in data.get("bot_cc") or [] if p["repo"].lower() not in hidden]
    hid = prefs.get("hidden_prs") or {}
    hidden_prs: list[dict[str, Any]] = []
    if hid:
        def unhidden(lst: list[dict[str, Any]]) -> list[dict[str, Any]]:
            keep = []
            for p in lst:
                h = hid.get(pr_key(p))
                why = hide_back(h, p) if h else []
                if h and not why:
                    hidden_prs.append({**p, "hidden_pr": h})
                else:
                    keep.append({**p, "hidden_ended": {**h, "why": why}} if h else p)
            return keep
        items, watched, bot_cc = unhidden(items), unhidden(watched), unhidden(bot_cc)
    deferred: list[dict[str, Any]] = []
    rules = prefs.get("deferred") or {}
    if rules:
        def split(lst: list[dict[str, Any]]) -> list[dict[str, Any]]:
            keep = []
            for p in lst:
                d = rules.get(f"{p['repo']}#{p['number']}".lower())
                if d and deferral_active(d, p):
                    deferred.append({**p, "deferred": d})
                else:
                    keep.append({**p, "deferred_ended": d} if d else p)
            return keep
        items, watched = split(items), split(watched)
    return {**data, "items": items, "watched": watched, "deferred": deferred, "bot_cc": bot_cc, "hidden_prs": hidden_prs,
            "hidden_count": sum(1 for p in data.get("items", []) if p["repo"].lower() in hidden), "approved_hidden": len(quiet)}


def hide_back(h: dict[str, Any], p: dict[str, Any]) -> list[str]:
    """Why a PR you hid is back in the list: you were added as a reviewer, or someone mentioned you directly (a person,
    not a bot's cc line), after you hid it. Empty: it stays hidden."""
    at = h.get("at") or ""
    why = []
    if (p.get("requested_me_at") or "") > at:
        why.append("your review was requested")
    if (p.get("mentioned_at") or "") > at:
        why.append(f"@{p['mentioned_at_by']} mentioned you" if p.get("mentioned_at_by") else "you were mentioned")
    return why


def deferral_active(d: dict[str, Any], p: dict[str, Any] | None) -> bool:
    """A deferral lasts until its time (if any) and — when asked — until someone does something on the PR (a review,
    a comment, new commits, your review requested again; bots and you do not count)."""
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if d.get("until") and now >= d["until"]:
        return False
    return not (d.get("on_activity") and p is not None and (p.get("last_activity_at") or "") > (d.get("at") or ""))


DEFER_MAX = 500


class PrefsIn(BaseModel):
    hidden_repos: list[str] | None = None
    watched_repos: list[str] | None = None
    priority_requesters: list[str] | None = None
    core_maintainers: list[str] | None = None  # logins that count as core maintainers in every repository
    priority_meta: bool | None = None
    show_approved: bool | None = None  # also list PRs you approved where nothing happened since
    codeowned: bool | None = None  # also list PRs touching files you own in CODEOWNERS (not requested from you)
    star: str | None = None    # "owner/repo#n": level P1-like (the second level) by hand (older UI)
    unstar: str | None = None  # "owner/repo#n": the default level by hand (older UI)
    # priority: levels (with descriptions for the agent), default level, hard rules, agent models, category order
    priority_levels: list[dict[str, Any]] | None = None
    priority_default: str | None = None
    priority_rules: list[dict[str, Any]] | None = None
    priority_agent: dict[str, Any] | None = None
    categories: list[dict[str, Any]] | None = None
    set_level: dict[str, Any] | None = None  # {"pr": "owner/repo#n", "level": "P0" | null (back to rules / agent)}
    # defer a review: {"pr": "owner/repo#n", "until": ISO time | null, "on_activity": bool, "note": str}
    defer: dict[str, Any] | None = None
    undefer: str | None = None  # "owner/repo#n": back in the list now
    # hide a PR: {"pr": "owner/repo#n", "title": str}; it stays out of Reviews until you are added as a reviewer or
    # someone mentions you directly after that
    hide_pr: dict[str, Any] | None = None
    unhide_pr: str | None = None  # "owner/repo#n": shown again
    reset_priority: bool = False  # levels, rules, agent and categories back to the defaults
    # automatic agent reviews (auto_review.py), any of: {"enabled", "drafts", "copilot_blocked": bool, "per_hour": int}
    auto_review: dict[str, Any] | None = None
    # Reviews → Issues (issue_watch.py), any of: {"enabled", "auto_analyze", "match_body": bool, "per_hour", "auto_days": int,
    # "repos", "xpu_repos", "xpu_labels", "xpu_keywords", "related_keywords", "rfc_labels": [str]}
    issue_watch: dict[str, Any] | None = None


@router.put("/github/prefs")
async def put_prefs(body: PrefsIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Repositories shown / hidden / watched in Reviews, and who counts as a priority requester."""
    ctx, owner = auth
    prefs = load_prefs(ctx)
    for k in ("hidden_repos", "watched_repos", "priority_requesters", "core_maintainers"):
        v = getattr(body, k)
        if v is not None:
            clean = []
            for x in v:
                x = x.strip()
                if k not in ("priority_requesters", "core_maintainers"):
                    parts = x.split("/")
                    if len(parts) != 2:
                        raise ApiError(400, "INVALID_REPO", f"{x!r}: use owner/name")
                    _check_names(*parts)
                elif not NAME.match(x):
                    raise ApiError(400, "INVALID_LOGIN", f"{x!r} is not a GitHub login")
                if x.lower() not in {c.lower() for c in clean}:
                    clean.append(x)
            prefs[k] = clean
    if body.priority_meta is not None:
        prefs["priority_meta"] = body.priority_meta
    if body.show_approved is not None:
        prefs["show_approved"] = body.show_approved
    if body.codeowned is not None:
        prefs["codeowned"] = body.codeowned
    if body.auto_review is not None:
        from . import auto_review

        prefs["auto_review"] = auto_review.clean(body.auto_review, prefs.get("auto_review"))
    if body.issue_watch is not None:
        from . import issue_watch

        prefs["issue_watch"] = issue_watch.clean(body.issue_watch, prefs.get("issue_watch"))
    from . import review_priority as rp

    if body.reset_priority:
        for k in ("priority_levels", "priority_rules", "priority_agent", "categories", "priority_default"):
            prefs.pop(k, None)
        prefs["priority_meta"], prefs["priority_requesters"], prefs["starred"], prefs["unstarred"] = True, [], [], []
        manual = prefs.get("priority_manual") or {}
        prefs = rp.normalize({**prefs, "priority_manual": {}})
        prefs["priority_manual"] = {k: v for k, v in manual.items() if v in [lv["id"] for lv in prefs["priority_levels"]]}
    if body.priority_levels is not None:
        prefs["priority_levels"] = rp.clean_levels(body.priority_levels)
    ids = [lv["id"] for lv in prefs["priority_levels"]]
    if body.priority_default is not None:
        if body.priority_default not in ids:
            raise ApiError(400, "INVALID_PRIORITY", f"default level: one of {', '.join(ids)}")
        prefs["priority_default"] = body.priority_default
    if body.priority_rules is not None:
        prefs["priority_rules"] = rp.clean_rules(body.priority_rules, ids)
    if body.priority_agent is not None:
        prefs["priority_agent"] = rp.clean_agent(body.priority_agent)
    if body.categories is not None:
        prefs["categories"] = rp.clean_categories(body.categories)
    if body.priority_rules is None and (body.priority_meta is not None or body.priority_requesters is not None):
        # the older settings: "PyTorch Meta maintainers" and "priority people" are the hard rules meta / people (P1-like)
        second = ids[min(1, len(ids) - 1)]
        rules = [r for r in prefs.get("priority_rules") or [] if r.get("id") not in ("meta", "people")]
        old = {r.get("id"): r for r in prefs.get("priority_rules") or []}
        if prefs.get("priority_meta"):
            rules.insert(0, old.get("meta") or {"id": "meta", "enabled": True, "level": second, "name": "",
                                                "conditions": [{"field": "requested_by_meta", "op": "is", "value": True}]})
        if prefs.get("priority_requesters"):
            rules.insert(1 if prefs.get("priority_meta") else 0,
                         {"id": "people", "enabled": True, "level": (old.get("people") or {}).get("level", second), "name": "",
                          "conditions": [{"field": "requested_by", "op": "in", "value": list(prefs["priority_requesters"])}]})
        prefs["priority_rules"] = rules
    if body.defer is not None or body.undefer is not None:
        deferred = dict(prefs.get("deferred") or {})
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        deferred = {k: v for k, v in deferred.items() if not (v.get("until") and v["until"] <= now and not v.get("on_activity"))}  # ended
        if body.undefer is not None:
            deferred.pop(body.undefer.strip().lower(), None)
        if body.defer is not None:
            k = str(body.defer.get("pr") or "").strip().lower()
            if not re.fullmatch(r"([\w.-]+)/([\w.-]+)#(\d+)", k):
                raise ApiError(400, "INVALID_PR", f"{k!r}: use owner/repo#number")
            until = body.defer.get("until")
            on_activity = bool(body.defer.get("on_activity"))
            if until:
                try:
                    t = datetime.fromisoformat(str(until).replace("Z", "+00:00"))
                except ValueError:
                    raise ApiError(400, "INVALID_DATE", "until: an ISO date and time")
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                until = t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if until <= now:
                    raise ApiError(400, "INVALID_DATE", "defer until a time in the future")
            elif not on_activity:
                raise ApiError(400, "INVALID_DEFER", "defer until a time, until there is new activity, or both")
            deferred.pop(k, None)
            deferred[k] = {"until": until or None, "on_activity": on_activity, "at": now, "note": str(body.defer.get("note") or "")[:300]}
        prefs["deferred"] = dict(list(deferred.items())[-DEFER_MAX:])
    if body.hide_pr is not None or body.unhide_pr is not None:
        hid = dict(prefs.get("hidden_prs") or {})
        if body.unhide_pr is not None:
            hid.pop(body.unhide_pr.strip().lower(), None)
        if body.hide_pr is not None:
            k = str(body.hide_pr.get("pr") or "").strip().lower()
            if not re.fullmatch(r"([\w.-]+)/([\w.-]+)#(\d+)", k):
                raise ApiError(400, "INVALID_PR", f"{k!r}: use owner/repo#number")
            hid.pop(k, None)
            hid[k] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "title": str(body.hide_pr.get("title") or "")[:300]}
        prefs["hidden_prs"] = dict(list(hid.items())[-DEFER_MAX:])
    sets: list[tuple[str, str | None]] = []
    if body.set_level is not None:
        sets.append((str(body.set_level.get("pr") or ""), body.set_level.get("level")))
    if body.star is not None:
        sets.append((body.star, ids[min(1, len(ids) - 1)]))
    if body.unstar is not None:
        sets.append((body.unstar, prefs.get("priority_default")))
    for k, on in ((body.star, "starred"), (body.unstar, "unstarred")):  # (the older lists, kept in step)
        if k is not None and re.fullmatch(r"([\w.-]+)/([\w.-]+)#(\d+)", k.strip()):
            key, off = k.strip().lower(), "unstarred" if on == "starred" else "starred"
            prefs[off] = [x for x in prefs.get(off) or [] if x.lower() != key]
            prefs[on] = ([x for x in prefs.get(on) or [] if x.lower() != key] + [key])[-500:]
    for k, level in sets:
        if not re.fullmatch(r"([\w.-]+)/([\w.-]+)#(\d+)", k.strip()):
            raise ApiError(400, "INVALID_PR", f"{k!r}: use owner/repo#number")
        manual = dict(prefs.get("priority_manual") or {})
        if level is None:
            manual.pop(k.strip().lower(), None)
        elif level not in ids:
            raise ApiError(400, "INVALID_PRIORITY", f"level: one of {', '.join(ids)}")
        else:
            manual[k.strip().lower()] = level
        prefs["priority_manual"] = dict(list(manual.items())[-1000:])
    # levels removed: their hand-set PRs and rules go back to the default
    prefs["priority_manual"] = {k: v for k, v in (prefs.get("priority_manual") or {}).items() if v in ids}
    prefs["priority_rules"] = [r for r in prefs.get("priority_rules") or [] if r["level"] in ids]
    prefs = rp.normalize(prefs)
    kv_put(ctx, "github_hub_prefs", prefs)
    if body.watched_repos is not None or body.codeowned is not None:  # fetched with the queue: refresh it in the background
        _start_refresh(_hooks(ctx)[0], owner, prefs["watched_repos"], ctx)
    elif body.auto_review is not None and owner in _cache:  # turned on / widened: the list as it is now, at once
        from . import auto_review

        auto_review.run_pass(ctx, owner, _cache[owner][1])
    if body.issue_watch is not None:  # searched again when what it searches changed; else analyses as the list is now
        from . import issue_watch

        if not issue_watch.refresh_soon(ctx, _hooks(ctx)[0], owner):
            issue_watch.run_pass(ctx, owner)
    return prefs


# ---------------------------------------------------------------------- extra context folders for the agent

@router.get("/agent-context")
def get_agent_context(scope: str = Query(..., max_length=300), ctx: AppContext = Depends(require_auth)):
    """Extra folders the agent should read for a repository's PRs (scope repo:owner/name) or a wiki folder (ws:<id>)."""
    scope = _check_scope(ctx, scope)
    return {"scope": scope, "dirs": kv_get(ctx, f"context:{scope}", [])}


class ContextIn(BaseModel):
    dirs: list[str]


def _check_scope(ctx: AppContext, scope: str) -> str:
    kind, _, val = scope.strip().partition(":")
    if kind == "repo" and len(val.split("/")) == 2:
        _check_names(*val.split("/"))
        return f"repo:{val.lower()}"
    if kind == "ws" and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", val):
        return f"ws:{val}"
    if kind == "insights" and len(val.split("/")) == 2:
        _check_names(*val.split("/"))
        return f"insights:{val.lower()}"
    if kind == "chat":
        from .chats import is_chat_path

        ws, _, path = val.partition(":")
        path = path.replace("\\", "/").lstrip("/")
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ws) and is_chat_path(path) and ".." not in path.split("/") and len(path) < 1000:
            return f"chat:{ws}:{path}"
    raise ApiError(400, "INVALID_SCOPE", "scope must be repo:owner/name, insights:owner/name, chat:<folder id>:<chat path> or ws:<folder id>")


def clean_dirs(dirs: list[str]) -> list[str]:
    """Existing absolute server folders, resolved, without duplicates (at most 30)."""
    clean: list[str] = []
    for d in dirs[:30]:
        p = Path(d.strip()).expanduser()
        if not p.is_absolute():
            raise ApiError(400, "INVALID_PATH", f"{d!r}: give an absolute path on the server")
        if not p.is_dir():
            raise ApiError(404, "FOLDER_NOT_FOUND", f"{p} is not a directory on the server")
        if str(p.resolve()) not in clean:
            clean.append(str(p.resolve()))
    return clean


@router.put("/agent-context")
async def put_agent_context(body: ContextIn, request: Request, scope: str = Query(..., max_length=300),
                            ctx: AppContext = Depends(require_auth_mutating)):
    scope = _check_scope(ctx, scope)
    if scope.startswith("repo:") and not (await hub_status(ctx, request))["available"]:
        raise ApiError(403, "NOT_GITHUB_OWNER", "only the server's owner signed in with GitHub can change this")
    clean = clean_dirs(body.dirs)
    kv_put(ctx, f"context:{scope}", clean)
    return {"scope": scope, "dirs": clean}



# ---------------------------------------------------------------------- PR contributors

# `email` would need the user:email scope (gh's token lacks it): the public email comes from REST /users/{login}
USER_FIELDS = """login name company location bio websiteUrl twitterUsername url avatarUrl createdAt
  organizations(first: 20) { nodes { login name } } followers { totalCount }"""

PEOPLE_QUERY = f"""
query PrPeople($owner: String!, $name: String!, $number: Int!) {{
  repository(owner: $owner, name: $name) {{ pullRequest(number: $number) {{
    author {{ login ... on User {{ {USER_FIELDS} }} }}
    commits(first: 100) {{ totalCount nodes {{ commit {{ authors(first: 6) {{ nodes {{ name email user {{ {USER_FIELDS} }} }} }} }} }} }}
  }} }}
}}"""

# affiliation guessed from public profile data and commit emails (after ai_tools/github_item.py HARDWARE_VENDORS)
VENDORS: dict[str, dict[str, tuple[str, ...]]] = {
    "Intel": {"email": ("@intel.com", "@habana.ai"), "company": ("intel",), "org": ("intel",)},
    "Meta": {"email": ("@meta.com", "@fb.com"), "company": ("meta", "facebook"), "org": ("facebook", "meta", "facebookresearch", "meta-pytorch")},
    "NVIDIA": {"email": ("@nvidia.com",), "company": ("nvidia",), "org": ("nvidia",)},
    "AMD": {"email": ("@amd.com",), "company": ("amd",), "org": ("rocm", "amd")},
    "Google": {"email": ("@google.com",), "company": ("google",), "org": ("google",)},
    "Microsoft": {"email": ("@microsoft.com",), "company": ("microsoft",), "org": ("microsoft",)},
}


def affiliation(emails: list[str], company: str | None, orgs: list[str]) -> list[str]:
    out: list[str] = []
    comp = (company or "").lower()
    lorgs = {o.lower() for o in orgs}
    for v, pat in VENDORS.items():
        if (any(e.lower().endswith(pat["email"]) for e in emails if e) or any(p in comp for p in pat["company"])
                or any(o in lorgs for o in pat["org"])):
            out.append(v)
    return out


def fetch_people(graphql: Callable[[str, dict], dict], owner: str, repo: str, number: int) -> dict[str, Any]:
    d = graphql(PEOPLE_QUERY, {"owner": owner, "name": repo, "number": number})
    p = ((d.get("repository") or {}).get("pullRequest")) or {}
    people: dict[str, dict[str, Any]] = {}

    def person(u: dict[str, Any] | None, name: str | None = None, email: str | None = None) -> dict[str, Any]:
        login = (u or {}).get("login")
        key = (login or f"~{email or name}").lower()
        x = people.get(key)
        if x is None:
            u = u or {}
            x = people[key] = {
                "login": login, "name": u.get("name") or name, "url": u.get("url"), "avatar": u.get("avatarUrl"),
                "public_email": u.get("email") or None, "company": u.get("company"), "location": u.get("location"), "bio": u.get("bio"),
                "website": u.get("websiteUrl"), "twitter": u.get("twitterUsername"), "joined": u.get("createdAt"),
                "followers": (u.get("followers") or {}).get("totalCount"),
                "orgs": [{"login": o["login"], "name": o.get("name")} for o in (u.get("organizations") or {}).get("nodes") or [] if o],
                "roles": [], "commits": 0, "commit_emails": [], "commit_names": [],
            }
        if email and email not in x["commit_emails"] and not email.endswith("@users.noreply.github.com"):
            x["commit_emails"].append(email)
        if name and name not in x["commit_names"]:
            x["commit_names"].append(name)
        return x

    if p.get("author"):
        person(p["author"])["roles"].append("author")
    for n in (p.get("commits") or {}).get("nodes") or []:
        authors = (((n or {}).get("commit") or {}).get("authors") or {}).get("nodes") or []
        for i, a in enumerate(a for a in authors if a):
            x = person(a.get("user"), a.get("name"), a.get("email"))
            role = "commit author" if i == 0 else "co-author"
            if role not in x["roles"]:
                x["roles"].append(role)
            if i == 0:
                x["commits"] += 1
    for x in people.values():
        x["affiliation"] = affiliation([x["public_email"] or "", *x["commit_emails"]], x["company"], [o["login"] for o in x["orgs"]])
    order = sorted(people.values(), key=lambda x: ("author" not in x["roles"], -x["commits"], (x["login"] or x["name"] or "").lower()))
    return {"contributors": order, "commits_total": (p.get("commits") or {}).get("totalCount", 0),
            "commits_listed": min(100, (p.get("commits") or {}).get("totalCount", 0))}


_people_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_user_cache: dict[str, tuple[float, dict[str, Any]]] = {}
MAX_DETAILS = 30


def user_details(rest: Callable[..., Any], login: str) -> dict[str, Any]:
    """Public profile fields only REST returns without extra token scopes (public email, blog, hireable, …)."""
    hit = _user_cache.get(login.lower())
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        u = rest("GET", f"users/{login}") or {}
        if isinstance(u, list):
            u = u[0] if u else {}
    except ApiError as exc:
        return {"error": exc.message}
    d = {"public_email": u.get("email"), "website": u.get("blog") or None, "hireable": u.get("hireable"), "twitter": u.get("twitter_username"),
         "public_repos": u.get("public_repos"), "type": u.get("type")}
    _user_cache[login.lower()] = (time.time(), d)
    return d


@router.get("/github/pr/{owner}/{repo}/{number}/contributors")
async def pr_contributors(owner: str, repo: str, number: int, refresh: bool = Query(False), details: bool = Query(False),
                          cached: bool = Query(False), auth: tuple[AppContext, str] = Depends(require_owner)):
    """Who contributed to the PR (author, commit authors, co-authors) with their public GitHub profile: name, commit
    emails, company, organizations, location, … and a guessed affiliation. details=true adds the public email and
    other REST-only profile fields (one request per person, cached)."""
    ctx, _ = auth
    _check_names(owner, repo)
    key = f"{owner}/{repo}#{number}".lower()
    from . import github_cache as gc

    hit = _people_cache.get(key)
    disk = gc.get(ctx, key, "people") if cached and not refresh and not (hit and time.time() - hit[0] < 600) else None
    if hit and not refresh and time.time() - hit[0] < 600:
        data = hit[1]
        if not gc.has(ctx, key, "people"):
            await asyncio.to_thread(gc.put, ctx, key, "people", data)
    elif disk is not None:
        data = disk[0]
        _remember_participants(key, [(c["login"], "contributor") for c in data["contributors"]])
        graphql = _hooks(ctx)[0]

        def fresh(new: dict[str, Any], changed: bool) -> None:
            _people_cache[key] = (time.time(), new)
            _remember_participants(key, [(c["login"], "contributor") for c in new["contributors"]])
        gc.revalidate(ctx, key, "people", lambda: fetch_people(graphql, owner, repo, number), fresh)
    else:
        data = await asyncio.to_thread(fetch_people, _hooks(ctx)[0], owner, repo, number)
        _people_cache[key] = (time.time(), data)
        _remember_participants(key, [(c["login"], "contributor") for c in data["contributors"]])
        await asyncio.to_thread(gc.put, ctx, key, "people", data)
    if details:
        rest = _rest(ctx)
        people = [dict(x) for x in data["contributors"]]
        for x in people[:MAX_DETAILS]:
            if x["login"]:
                extra = await asyncio.to_thread(user_details, rest, x["login"])
                x.update({k: v for k, v in extra.items() if v is not None or k not in x})
                x["affiliation"] = affiliation([x.get("public_email") or "", *x["commit_emails"]], x["company"], [o["login"] for o in x["orgs"]])
        data = {**data, "contributors": people, "details": True}
    return data



# ---------------------------------------------------------------------- agent review → suggested pending comments

REVIEW_BLOCK = "waw-review"
_BLOCK_RE = re.compile(r"```" + REVIEW_BLOCK + r"[ \t]*\n(.*?)\n```", re.S)
_JSON_BLOCK_RE = re.compile(r"```json[ \t]*\n(.*?)\n```", re.S)


def _holds_review(raw: str) -> bool:
    try:
        v = json.loads(raw)
    except ValueError:
        return False
    if isinstance(v, dict):
        return bool(v.get("comments") or v.get("findings"))
    return isinstance(v, list) and bool(v) and all(isinstance(x, dict) and "body" in x for x in v)


def _review_block(text: str) -> re.Match[str] | None:
    """The agent's last waw-review block; failing that, its last ```json block that holds a review (comments or
    findings): an agent sometimes tags the block json, and the review should not be lost for that."""
    found = list(_BLOCK_RE.finditer(text or ""))
    if not found:
        found = [m for m in _JSON_BLOCK_RE.finditer(text or "") if _holds_review(m.group(1))]
    return found[-1] if found else None


def _replace_review_blocks(text: str, repl: str) -> str:
    if _BLOCK_RE.search(text):
        return _BLOCK_RE.sub(lambda _m: repl, text)
    m = _review_block(text)
    return text if m is None else text[:m.start()] + repl + text[m.end():]


# how main's review instructions ask the agent to write a comment (the Default comment style); editable in the app
MAIN_COMMENT_STYLE = "be specific, one point per comment, and skip nitpicks unless asked"
_MAIN_STYLE_SENTENCE = f"Only comment on lines that appear in the diff; {MAIN_COMMENT_STYLE}. "


def review_instructions(style: str | None = None) -> str:
    """The review request's instructions; style: your Default comment style (None: main's, the text is unchanged)."""
    text = _review_instructions()
    if style is None or style.strip().rstrip(".") == MAIN_COMMENT_STYLE:
        return text
    return text.replace(_MAIN_STYLE_SENTENCE, f"Only comment on lines that appear in the diff. Write each comment's body this way: {style.strip()} ", 1)


def _review_instructions() -> str:
    return (
        "This is a code review request. In the pull request above each diff line starts with its line numbers: old file, "
        "new file, then `|` and the diff line (deleted lines have only an old number, added lines only a new one). "
        "Review the pull request as a careful reviewer and write your line comments in a "
        f"fenced block tagged {REVIEW_BLOCK} at the end of your answer: a JSON array of objects "
        '{"path": "<file in the PR>", "side": "RIGHT" (new code; "LEFT" for a deleted line), "line": <the line number of that side '
        '(the numbers in front of the diff line)>, "start_line": <optional first line of a range>, "severity": "blocker" | "major" | "minor" | "nit", '
        '"category": "<one word: correctness, performance, tests, api, design, style, docs, …>", '
        '"body": "<the comment, Markdown; a ```suggestion block may propose replacement code>"}. '
        "Only comment on lines that appear in the diff; be specific, one point per comment, and skip nitpicks unless asked. "
        "Before the block, give a short overall summary. The comments are shown to the user as suggestions in the diff; "
        "nothing is posted to GitHub unless the user applies them.\n"
        f"Example:\n```{REVIEW_BLOCK}\n" '[{"path": "src/a.cpp", "side": "RIGHT", "line": 42, "severity": "major", "category": "correctness", '
        '"body": "This can overflow for n > 2^31."}]' "\n```"
    )


def numbered_diffs(copy_text: str) -> str:
    """The PR copy with old/new line numbers in front of every diff line (```diff blocks), so the agent's comments
    point at the right lines: `  OLD   NEW |<diff line>`."""
    out: list[str] = []
    in_diff = False
    old = new = 0
    for ln in copy_text.split("\n"):
        if ln.startswith("```diff"):
            in_diff, old, new = True, 0, 0
            out.append(ln)
            continue
        if in_diff and ln.startswith("```"):
            in_diff = False
            out.append(ln)
            continue
        if not in_diff:
            out.append(ln)
            continue
        m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", ln)
        if m:
            old, new = int(m.group(1)), int(m.group(2))
            out.append(f"{'':>5} {'':>5} |{ln}")
        elif ln.startswith(("--- ", "+++ ")) or (not old and not new):
            out.append(f"{'':>5} {'':>5} |{ln}")
        elif ln.startswith("+"):
            out.append(f"{'':>5} {new:>5} |{ln}")
            new += 1
        elif ln.startswith("-"):
            out.append(f"{old:>5} {'':>5} |{ln}")
            old += 1
        else:
            out.append(f"{old:>5} {new:>5} |{ln}")
            old += 1
            new += 1
    return "\n".join(out)


def parse_review_block(text: str) -> tuple[list[dict[str, Any]], str | None]:
    """The agent's comments, or ([], problem)."""
    block = _review_block(text)
    if block is None:
        return [], f"the answer has no {REVIEW_BLOCK} block"
    try:
        items = json.loads(block.group(1))
    except ValueError as exc:
        return [], f"the {REVIEW_BLOCK} block is not valid JSON ({exc})"
    if isinstance(items, dict):
        items = items.get("comments") or []
    if not isinstance(items, list):
        return [], f"the {REVIEW_BLOCK} block is not a list"
    return [x for x in items if isinstance(x, dict)], None


def diff_line_map(unified: str) -> dict[tuple[str, int], str]:
    """(side, line) → text, for every line of a unified diff that GitHub accepts a comment on."""
    out: dict[tuple[str, int], str] = {}
    old = new = 0
    for ln in (unified or "").split("\n"):
        if ln.startswith("@@"):
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", ln)
            if m:
                old, new = int(m.group(1)), int(m.group(2))
            continue
        if ln.startswith(("--- ", "+++ ")) or (not old and not new):
            continue
        if ln.startswith("+"):
            out[("RIGHT", new)] = ln
            new += 1
        elif ln.startswith("-"):
            out[("LEFT", old)] = ln
            old += 1
        elif ln.startswith(" ") or ln == "":
            out[("RIGHT", new)] = ln
            out[("LEFT", old)] = ln
            old += 1
            new += 1
    return out


def _draft_path(raw: str, by_path: dict[str, Any]) -> str:
    """The PR file an agent's comment names: "./x", "/x", "a/x" / "b/x" (diff prefixes) and "x:12" are taken as x;
    dot folders such as ".github/" are kept (only a "./" prefix is dropped)."""
    p = raw.strip().strip("`").replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    if p in by_path:
        return p
    for cand in (p[2:] if p[:2] in ("a/", "b/") else None, re.sub(r":\d+(?:-\d+)?$", "", p)):
        if cand and cand in by_path:
            return cand
    # a path given from further up (e.g. the checkout's absolute path): the one PR file it ends with
    ends = [f for f in by_path if p.endswith("/" + f)]
    return ends[0] if len(ends) == 1 else p


def agent_drafts(items: list[dict[str, Any]], files: list[dict[str, Any]], findings: set[str] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Validated drafts for the agent's comments: on a diff line when possible, else on the file (line in the text);
    `"subject": "pr"` (or no path, for a comment that reports a finding) is a general comment (the review's summary).
    findings: the ids of the review round's findings — a comment's `finding` is kept only when it names one."""
    by_path = {f["path"]: f for f in files}
    out: list[dict[str, Any]] = []
    problems: list[str] = []
    for x in items[:100]:
        path = _draft_path(str(x.get("path") or ""), by_path)
        body = str(x.get("body") or "").strip()
        if not body:
            continue
        fid = str(x.get("finding") or "").strip()
        if fid and fid not in (findings or set()):
            if findings is not None:
                problems.append(f"comment names finding {fid[:40]}, which the review does not have")
            fid = ""
        styles = _styles(x.get("styles"))
        link = {"finding": fid or None, "styles": styles}
        sev = str(x.get("severity") or "").strip().lower()
        meta = {"severity": sev if sev in ("blocker", "major", "minor", "nit") else None,
                "category": (re.sub(r"[^a-z0-9 _-]", "", str(x.get("category") or "").strip().lower())[:24] or None), **link}
        if str(x.get("subject") or "").lower() == "pr" or (not path and fid):
            out.append({"path": "", "subject": "pr", "side": "RIGHT", "line": 0, "start_side": None, "start_line": None,
                        "line_text": "", "body": body, **meta})
            continue
        f = by_path.get(path)
        if f is None and fid:  # a finding on code the PR did not change: a general comment that says where
            where = f"`{path}{':' + str(x.get('line')) if x.get('line') else ''}`: " if path else ""
            out.append({"path": "", "subject": "pr", "side": "RIGHT", "line": 0, "start_side": None, "start_line": None,
                        "line_text": "", "body": where + body, **meta, "styles": {k: where + v for k, v in styles.items()}})
            continue
        if f is None:
            problems.append(f"{path or '?'}: not a file of this PR")
            continue
        side = "LEFT" if str(x.get("side") or "").upper() == "LEFT" else "RIGHT"
        try:
            line = int(x.get("line") or 0)
            start = int(x["start_line"]) if x.get("start_line") not in (None, "", 0) else None
        except (TypeError, ValueError):
            line, start = 0, None
        lines = diff_line_map(f.get("unified") or "")
        if line and (side, line) in lines:
            if start is not None and (start >= line or any((side, n) not in lines for n in range(start, line))):
                start = None
            text = "\n".join(lines[(side, n)] for n in range(start or line, line + 1))
            out.append({"path": path, "subject": "line", "side": side, "line": line, "start_side": side if start else None,
                        "start_line": start, "line_text": text, "body": body, **meta})
        else:
            where = f"Line {line}: " if line else ""
            out.append({"path": path, "subject": "file", "side": "RIGHT", "line": 0, "start_side": None, "start_line": None,
                        "line_text": "", "body": where + body, **meta, "styles": {k: where + v for k, v in styles.items()}})
    return out, problems


def _review_key(owner: str, repo: str, number: int) -> str:
    return f"agent_review:{owner}/{repo}#{number}".lower()


def register_agent_review(ctx: AppContext, doc_path: str, job_id: str, thread_id: str, message_id: str,
                          lessons: list[dict[str, str]] | None = None, target_commit: str | None = None) -> None:
    """Called when an agent review starts (from the PR tab's discussion document .waw-github/<owner>/<repo>/<n>.md);
    target_commit: the PR head the review was asked for (its findings are pinned to it)."""
    parts = doc_path.split("/")
    owner, repo, number = parts[1], parts[2], int(parts[3].removesuffix(".md"))
    key = _review_key(owner, repo, number)
    runs = kv_get(ctx, key, []) or []
    runs.append({"job_id": job_id, "thread_id": thread_id, "message_id": message_id, "state": "running", "added": 0, "problem": None,
                 "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "lessons": lessons or [],
                 "target_commit": target_commit, "round": None, "findings": 0})
    kv_put(ctx, key, runs[-10:])


def agent_review_states(ctx: AppContext) -> dict[str, dict[str, Any]]:
    """"owner/repo#n" (lower case) → where the agent's review of that PR stands for you: `running` (the agent is still
    reviewing) or `waiting` (it suggested comments you have not applied or discarded yet; `proposed` of them — also a
    finished review whose suggestions are brought in when you open the PR)."""
    from sqlalchemy import func

    from .models import GithubPrDraft, KvSetting, Message

    out: dict[str, dict[str, Any]] = {}
    with ctx.db.read() as s:
        for repo, number, n in (s.query(GithubPrDraft.repo, GithubPrDraft.number, func.count())
                                .filter(GithubPrDraft.origin == "agent", GithubPrDraft.decision == "proposed")
                                .group_by(GithubPrDraft.repo, GithubPrDraft.number)):
            out[f"{repo}#{number}".lower()] = {"state": "waiting", "proposed": int(n)}
        for row in s.query(KvSetting).filter(KvSetting.key.like("agent_review:%")):
            try:
                runs = json.loads(row.value) or []
            except ValueError:
                continue
            key = row.key.removeprefix("agent_review:")
            for r in runs:
                if r.get("state") != "running":
                    continue
                m = s.get(Message, r.get("message_id"))
                status = m.status if m else "failed"
                if status in ("queued", "running", "streaming"):  # wins over waiting suggestions of an earlier review
                    out.setdefault(key, {"proposed": 0})["state"] = "running"
                elif status == "completed":  # finished, its suggestions not brought in yet
                    cur = out.setdefault(key, {"state": "waiting", "proposed": 0})
                    cur["unread"] = True
    return out


def _import_findings(ctx: AppContext, owner: str, repo: str, number: int, run: dict[str, Any], content: str) -> tuple[dict[str, Any] | None, str | None]:
    """The structured findings of a finished agent review (a waw-review *object*) as the PR's next review round."""
    from . import evidence

    block = _review_block(content)
    if block is None:
        return None, None
    try:
        raw = json.loads(block.group(1))
    except ValueError:
        return None, None
    if not isinstance(raw, dict) or not (raw.get("findings") or raw.get("schema_version") or raw.get("schemaVersion")):
        return None, None  # the legacy contract (comments only)
    full = f"{owner}/{repo}"
    head = run.get("target_commit") or evidence._head_of(ctx, owner, repo, number)
    try:
        review, warnings = evidence.validate_review(raw, pr=f"{full}#{number}", target_commit=head)
    except ApiError as exc:
        return None, f"findings: {exc.message}"
    if run.get("job_id"):  # one round per review, however often it is imported
        same = [x for x in evidence.rounds_of(ctx, full, number) if x.get("job_id") == run["job_id"]]
        if same:
            return same[-1], None
    h = evidence.handoff_for(ctx, full, review["target_commit"])
    rnd = evidence.add_round(ctx, full, number, review, warnings, source="agent", job_id=run.get("job_id"),
                             handoff_commit=h["commit"] if h else None)
    return rnd, None


def add_agent_drafts(ctx: AppContext, owner: str, repo: str, number: int, items: list[dict[str, Any]], files: list[dict[str, Any]],
                     rnd: dict[str, Any] | None, thread_id: str | None) -> tuple[list[dict[str, Any]], list[str]]:
    """The agent's comments as proposed drafts, each linked to the finding it reports; a finding of the round that no
    comment reports gets a general comment. They replace the earlier undecided suggestions (`replaced`), except one
    whose finding is still open and that no new comment reports (a later round comments only on what changed)."""
    from .db import new_id
    from .models import GithubPrDraft

    drafts, bad = agent_drafts(items, files, {f["id"] for f in rnd["findings"]} if rnd else None)
    if rnd:
        from . import evidence

        drafts += evidence.finding_drafts(rnd, {d["finding"] for d in drafts if d.get("finding")})
    open_ids = {f["id"] for f in rnd["findings"] if f.get("state") != "resolved"} if rnd else set()
    reported = {d["finding"] for d in drafts if d.get("finding")}
    with ctx.db.write() as s:
        replaced = drop_suggestions(s, f"{owner}/{repo}", number, lambda d: d.finding in open_ids and d.finding not in reported) if drafts else 0
        for d in drafts:
            s.add(GithubPrDraft(id=new_id(), repo=f"{owner}/{repo}".lower(), number=number, origin="agent", decision="proposed",
                                thread_id=thread_id, original_body=d["body"],
                                **{**d, "line_text": d["line_text"][:4000], "styles": json.dumps(d.get("styles") or {}) if d.get("styles") else None}))
    return drafts, bad, replaced


_import_locks: dict[str, threading.Lock] = {}
_import_locks_guard = threading.Lock()


def import_agent_reviews(ctx: AppContext, owner: str, repo: str, number: int) -> list[dict[str, Any]]:
    """Turn finished agent reviews into proposed pending comments (once), and report their state. Several requests
    import at once (the PR, its comments, its findings), so one at a time per PR."""
    name = f"{owner}/{repo}#{number}".lower()
    with _import_locks_guard:
        lock = _import_locks.setdefault(name, threading.Lock())
    with lock:
        return _import_agent_reviews(ctx, owner, repo, number)


def _import_agent_reviews(ctx: AppContext, owner: str, repo: str, number: int) -> list[dict[str, Any]]:
    from .models import Message

    key = _review_key(owner, repo, number)
    runs = kv_get(ctx, key, []) or []
    changed = False
    for r in runs:
        if r["state"] != "running":
            continue
        with ctx.db.read() as s:
            m = s.get(Message, r["message_id"])
            status, content = (m.status, m.content or "") if m else ("failed", "")
        if status in ("queued", "running", "streaming"):
            continue
        changed = True
        if status != "completed":
            from .models import Job

            with ctx.db.read() as s:
                job = s.get(Job, r.get("job_id") or "")
                why = (job.error_message or job.error_code or "") if job else ""
            r.update(state="failed", problem=f"the agent's turn ended: {status}" + (f" ({why[:300]})" if why else ""))
            continue
        items, problem = parse_review_block(content)
        files: list[dict[str, Any]] = []
        if items:
            try:
                hit = _pr_cache.get(f"{owner}/{repo}#{number}".lower())
                data = hit[1] if hit else fetch_pr(owner, repo, number, _hooks(ctx)[0], ctx.extra.get("gh_pr_files", _gh_files))
                files = data["files"]
            except ApiError as exc:
                r.update(state="failed", problem=exc.message)
                continue
        rnd, ev_problem = _import_findings(ctx, owner, repo, number, r, content)
        drafts, bad, replaced = add_agent_drafts(ctx, owner, repo, number, items, files, rnd, r["thread_id"])
        with ctx.db.write() as s:
            m = s.get(Message, r["message_id"])
            if m is not None and (drafts or rnd):  # the JSON is for the app: the discussion shows what became of it
                notes = []
                if rnd:
                    notes.append(f"*Review round {rnd['id']}: {len(rnd['findings'])} finding(s) with evidence at "
                                 f"{rnd['target_commit'][:12]} — open them with Agent findings in the PR tab, or Details on a comment.*")
                if drafts:
                    notes.append(f"*{len(drafts)} suggested comment(s) were added to the diff (Files; general ones in the Overview) — choose Apply or Discard for each."
                                 + (f" They replace {replaced} earlier undecided suggestion(s).*" if replaced else "*"))
                m.content = _replace_review_blocks(m.content or "", "\n\n".join(notes))
        if rnd:
            r.update(round=rnd["id"], findings=len(rnd["findings"]))
        problem = problem or ("; ".join(bad[:5]) if bad else None)
        r.update(state="done", added=len(drafts), replaced=replaced, problem="; ".join(x for x in (problem, ev_problem) if x) or None)
    if changed:
        kv_put(ctx, key, runs)
    from .review_agents import job_config

    return [{**r, "agent_config": job_config(ctx, r.get("job_id"))} for r in runs]  # what each review ran with



# ---------------------------------------------------------------------- local checkout of a repository

class LocalRepoIn(BaseModel):
    repo: str
    path: str
    update: bool = True  # bring the base branch up to date before reviewing (fetch; fast-forward when clean)
    remote: str | None = None  # where to fetch from (a remote name or URL); default: the checkout's GitHub remote


def _repo_arg(repo: str) -> str:
    parts = repo.strip().split("/")
    if len(parts) != 2:
        raise ApiError(400, "INVALID_REPO", "use owner/name")
    _check_names(*parts)
    return "/".join(parts)


@router.get("/github/local-repo")
def get_local_repo(repo: str = Query(...), auth: tuple[AppContext, str] = Depends(require_owner)):
    """The local git checkout connected to a repository (the agent's default reference for its PRs), if any."""
    from .local_repos import get_link

    ctx, _ = auth
    repo = _repo_arg(repo)
    return {"repo": repo, "link": get_link(ctx, repo)}


@router.put("/github/local-repo")
def put_local_repo(body: LocalRepoIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    from .local_repos import check_checkout, find_remote

    ctx, _ = auth
    repo = _repo_arg(body.repo)
    top = check_checkout(body.path.strip())
    remote = (body.remote or "").strip() or find_remote(top, repo)
    if remote and remote.startswith("-"):
        raise ApiError(400, "INVALID_REMOTE", "not a remote name or URL")
    link = {"path": top, "update": body.update, "remote": remote}
    kv_put(ctx, f"local_repo:{repo.lower()}", link)
    return {"repo": repo, "link": link,
            "note": None if remote else f"no remote of this checkout points at github.com/{repo}; PRs are fetched from https://github.com/{repo}.git"}


@router.delete("/github/local-repo")
def delete_local_repo(repo: str = Query(...), auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx, _ = auth
    repo = _repo_arg(repo)
    kv_put(ctx, f"local_repo:{repo.lower()}", None)
    return {"repo": repo, "link": None}


@router.post("/github/pr/{owner}/{repo}/{number}/local-sync")
async def local_sync(owner: str, repo: str, number: int, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Fetch the PR into the connected checkout (in the background); poll with GET."""
    from .local_repos import start_sync

    ctx, _ = auth
    _check_names(owner, repo)
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    return start_sync(ctx, f"{owner}/{repo}", number, pr.get("base"))


@router.get("/github/pr/{owner}/{repo}/{number}/local-sync")
def local_sync_state(owner: str, repo: str, number: int, auth: tuple[AppContext, str] = Depends(require_owner)):
    from .local_repos import get_link, sync_state

    ctx, _ = auth
    _check_names(owner, repo)
    if get_link(ctx, f"{owner}/{repo}") is None:
        return {"state": "none"}
    return sync_state(f"{owner}/{repo}", number) or {"state": "idle"}


class RepoSummaryIn(BaseModel):
    repo: str
    period: str  # day | week | month | quarter | year
    end: str | None = None  # last day of the window (YYYY-MM-DD); default today
    focus: str = ""
    agent_config: AgentConfig | None = None  # the agent for this chat (empty: the Wiki chat preferences)


@router.post("/github/repo-summary", status_code=201)
async def repo_summary(body: RepoSummaryIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Summarize a repository's key changes over a day / week / month / quarter / year from the connected checkout's
    git log: starts a chat in the repository's wiki (to continue, distill into a page, …) with the log as material."""
    from dataclasses import replace

    from .annotations import ThreadCreateIn, ThreadService
    from .chats import new_chat
    from .local_repos import change_log, get_link, period_range, summary_brief

    ctx, _ = auth
    repo = _repo_arg(body.repo)
    period_range(body.period, body.end)  # validate before any git work
    link = get_link(ctx, repo)
    if link is None:
        raise ApiError(400, "NO_LOCAL_REPO", f"connect {repo} to a local git checkout first (⎇ in one of its PR tabs)")
    wiki = repo_wiki(ctx, repo)
    rt = ctx.workspaces.runtimes.get(wiki) if (wiki and ctx.workspaces is not None) else None
    if rt is None:
        raise ApiError(400, "NO_REPO_WIKI", f"choose the agent wiki for {repo} first (in one of its PR tabs)")
    log_ = await asyncio.to_thread(change_log, link, repo, body.period, body.end)
    title = f"{repo} changes · {log_['label']}"
    chat = new_chat(rt.docs, title)
    sctx = replace(ctx, documents=rt.docs, locks=rt.locks, watcher=rt.watcher, workspace_id=rt.id, workspace_root=rt.root)
    opened = rt.docs.open_document(chat["path"])
    question = (f"Summarize the key changes of {repo} in the {log_['label']} ({log_['commits']} commits): group them by area, "
                "lead with what matters most (new features and APIs, behaviour changes, performance, deprecations and removals, "
                "notable fixes, build / CI changes), cite PR numbers or commit hashes, and point out what touches topics of "
                "this wiki." + (f" Focus: {body.focus.strip()}" if body.focus.strip() else ""))
    r = await ThreadService(sctx).create_thread(chat["document_id"], ThreadCreateIn(
        version_sha256=opened["sha256"], question=question, whole_document=True, chat_brief=summary_brief(repo, log_, body.focus),
        agent_config=config_dict(body.agent_config) or None))
    return {**chat, "thread_id": r["thread_id"], "job_id": r["job_id"], "commits": log_["commits"], "since": log_["since"], "until": log_["until"]}


# ---------------------------------------------------------------------- @-mention candidates

MENTION_QUERY = """
query Mentionable($owner: String!, $name: String!, $q: String!) {
  repository(owner: $owner, name: $name) { mentionableUsers(query: $q, first: 8) { nodes { login name } } }
}"""
_mention_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_participants: dict[str, list[dict[str, Any]]] = {}


_RANK = {"author": 0, "reviewer": 1, "requested": 2, "contributor": 3, "commenter": 4}


def _remember_participants(key: str, people: list[tuple[str | None, str]]) -> None:
    """Add people to a PR's participants; a person keeps their most relevant role (author before reviewer …)."""
    out = {p["login"].lower(): p for p in _participants.get(key, [])}
    for login, role in people:
        if not login or login.endswith("[bot]"):
            continue
        cur = out.get(login.lower())
        if cur is None:
            out[login.lower()] = {"login": login, "name": None, "source": role}
        elif _RANK.get(role, 9) < _RANK.get(cur["source"], 9):
            cur["source"] = role
    _participants[key] = list(out.values())


@router.get("/github/pr/{owner}/{repo}/{number}/mentions")
async def mention_candidates(owner: str, repo: str, number: int, q: str = Query("", max_length=40),
                             auth: tuple[AppContext, str] = Depends(require_owner)):
    """People to @-mention: the PR's participants first (author, reviewers, requested reviewers, commenters), then
    users GitHub says can be mentioned in the repository (searched by login / name)."""
    ctx, _ = auth
    _check_names(owner, repo)
    key = f"{owner}/{repo}#{number}".lower()
    q = q.strip().lstrip("@")
    if not re.fullmatch(r"[\w.-]*", q):
        return {"candidates": []}
    hit = _pr_cache.get(key)
    if hit:
        p = hit[1]["pr"]
        _remember_participants(key, [(p.get("author"), "author")] + [(r.get("author"), "reviewer") for r in p.get("reviews") or []]
                               + [(x, "requested") for x in p.get("requested") or []])
    ql = q.lower()
    local = sorted((c for c in _participants.get(key, []) if c["login"].lower().startswith(ql)), key=lambda c: _RANK.get(c["source"], 9))[:8]
    remote: list[dict[str, Any]] = []
    if q:
        mk = f"{owner}/{repo}:{ql}".lower()
        cached = _mention_cache.get(mk)
        if cached and time.time() - cached[0] < 600:
            remote = cached[1]
        else:
            try:
                d = await asyncio.to_thread(_hooks(ctx)[0], MENTION_QUERY, {"owner": owner, "name": repo, "q": q})
                remote = [{"login": n["login"], "name": n.get("name"), "source": "repository"}
                          for n in (((d.get("repository") or {}).get("mentionableUsers") or {}).get("nodes") or []) if n]
                _mention_cache[mk] = (time.time(), remote)
            except ApiError:
                remote = []
    seen = {c["login"].lower() for c in local}
    return {"candidates": local + [c for c in remote if c["login"].lower() not in seen][: max(0, 10 - len(local))]}


# ---------------------------------------------------------------------- reviewers

REVIEWER_QUERY = """
query ReviewerCandidates($owner: String!, $name: String!, $number: Int!, $q: String!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) { suggestedReviewers { isAuthor isCommenter reviewer { login name } } }
    assignableUsers(query: $q, first: 10) { nodes { login name } }
  }
}"""


@router.get("/github/pr/{owner}/{repo}/{number}/reviewer-candidates")
async def reviewer_candidates(owner: str, repo: str, number: int, q: str = Query("", max_length=40),
                              auth: tuple[AppContext, str] = Depends(require_owner)):
    """People to request a review from: GitHub's suggested reviewers (who changed these files) first, then the
    repository's users that can be assigned, matching `q`."""
    ctx, owner_login = auth
    _check_names(owner, repo)
    q = q.strip().lstrip("@")
    if not re.fullmatch(r"[\w.-]*", q):
        return {"candidates": []}
    d = await asyncio.to_thread(_hooks(ctx)[0], REVIEWER_QUERY, {"owner": owner, "name": repo, "number": number, "q": q})
    r = d.get("repository") or {}
    pr = (_pr_cache.get(f"{owner}/{repo}#{number}".lower()) or (0, {"pr": {}}))[1]["pr"]
    taken = {(x or "").lower() for x in pr.get("requested") or []} | {(pr.get("author") or "").lower()}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    ql = q.lower()
    for s in (r.get("pullRequest") or {}).get("suggestedReviewers") or []:
        u = (s or {}).get("reviewer") or {}
        login = u.get("login") or ""
        if login and login.lower() not in seen and (not ql or ql in login.lower() or ql in (u.get("name") or "").lower()):
            seen.add(login.lower())
            out.append({"login": login, "name": u.get("name"), "source": "suggested" + (" (commented)" if s.get("isCommenter") else ""),
                        "requested": login.lower() in taken})
    for u in (r.get("assignableUsers") or {}).get("nodes") or []:
        login = (u or {}).get("login") or ""
        if login and login.lower() not in seen:
            seen.add(login.lower())
            out.append({"login": login, "name": u.get("name"), "source": "repository", "requested": login.lower() in taken})
    return {"candidates": [c for c in out if c["login"].lower() != owner_login.lower()][:12]}


class ReviewersIn(BaseModel):
    add: list[str] = []
    remove: list[str] = []


@router.post("/github/pr/{owner}/{repo}/{number}/reviewers")
async def change_reviewers(owner: str, repo: str, number: int, body: ReviewersIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Request reviews from people (or cancel pending requests), on GitHub at once, as the server's gh account."""
    ctx, _ = auth
    _check_names(owner, repo)
    for x in body.add + body.remove:
        if not NAME.match(x):
            raise ApiError(400, "INVALID_LOGIN", f"{x!r} is not a GitHub login")
    if not body.add and not body.remove:
        raise ApiError(400, "INVALID_REVIEWERS", "nobody to add or remove")
    rest = _rest(ctx)
    path = f"repos/{owner}/{repo}/pulls/{number}/requested_reviewers"
    if body.add:
        await asyncio.to_thread(rest, "POST", path, {"reviewers": body.add})
    if body.remove:
        await asyncio.to_thread(rest, "DELETE", path, {"reviewers": body.remove})
    _pr_cache.pop(f"{owner}/{repo}#{number}".lower(), None)
    _cache_stale(ctx, owner, repo, number)
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    return {"requested": pr.get("requested") or [], "reviews": pr.get("reviews") or []}


# ---------------------------------------------------------------------- assignees and labels (the side column's ⚙)

ASSIGNEE_QUERY = """
query AssigneeCandidates($owner: String!, $name: String!, $q: String!) {
  repository(owner: $owner, name: $name) { assignableUsers(query: $q, first: 12) { nodes { login name } } }
}"""

LABEL_QUERY = """
query LabelCandidates($owner: String!, $name: String!, $q: String!) {
  repository(owner: $owner, name: $name) { labels(query: $q, first: 30, orderBy: {field: NAME, direction: ASC}) { nodes { name color description } } }
}"""


@router.get("/github/pr/{owner}/{repo}/{number}/assignee-candidates")
async def assignee_candidates(owner: str, repo: str, number: int, q: str = Query("", max_length=40),
                              auth: tuple[AppContext, str] = Depends(require_owner)):
    """People who can be assigned to the PR (GitHub's assignable users of the repository), matching `q`; you first."""
    ctx, owner_login = auth
    _check_names(owner, repo)
    q = q.strip().lstrip("@")
    if not re.fullmatch(r"[\w.-]*", q):
        return {"candidates": []}
    d = await asyncio.to_thread(_hooks(ctx)[0], ASSIGNEE_QUERY, {"owner": owner, "name": repo, "q": q})
    nodes = [u for u in (((d.get("repository") or {}).get("assignableUsers") or {}).get("nodes") or []) if u and u.get("login")]
    out = [{"login": u["login"], "name": u.get("name"), "me": u["login"].lower() == owner_login.lower()} for u in nodes]
    if owner_login and not any(c["me"] for c in out) and (not q or q.lower() in owner_login.lower()):
        out.insert(0, {"login": owner_login, "name": None, "me": True})  # (GitHub says whether you may, when you try)
    out.sort(key=lambda c: not c["me"])
    return {"candidates": out[:12]}


@router.get("/github/pr/{owner}/{repo}/{number}/label-candidates")
async def label_candidates(owner: str, repo: str, number: int, q: str = Query("", max_length=60),
                           auth: tuple[AppContext, str] = Depends(require_owner)):
    """The repository's labels matching `q` (by name or description)."""
    ctx, _ = auth
    _check_names(owner, repo)
    d = await asyncio.to_thread(_hooks(ctx)[0], LABEL_QUERY, {"owner": owner, "name": repo, "q": q.strip()})
    nodes = [x for x in (((d.get("repository") or {}).get("labels") or {}).get("nodes") or []) if x and x.get("name")]
    return {"labels": [{"name": x["name"], "color": x.get("color"), "description": x.get("description")} for x in nodes]}


class PeopleIn(BaseModel):
    add: list[str] = []
    remove: list[str] = []


@router.post("/github/pr/{owner}/{repo}/{number}/assignees")
async def change_assignees(owner: str, repo: str, number: int, body: PeopleIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Assign people to the PR (or unassign them), on GitHub at once, as the server's gh account."""
    ctx, _ = auth
    _check_names(owner, repo)
    for x in body.add + body.remove:
        if not NAME.match(x):
            raise ApiError(400, "INVALID_LOGIN", f"{x!r} is not a GitHub login")
    if not body.add and not body.remove:
        raise ApiError(400, "INVALID_ASSIGNEES", "nobody to assign or unassign")
    rest = _rest(ctx)
    path = f"repos/{owner}/{repo}/issues/{number}/assignees"
    if body.add:
        r = await asyncio.to_thread(rest, "POST", path, {"assignees": body.add})
        got = {(a.get("login") or "").lower() for a in (r or {}).get("assignees") or [] if isinstance(a, dict)} if isinstance(r, dict) and "assignees" in r else None
        missing = [x for x in body.add if got is not None and x.lower() not in got]
        if missing:  # GitHub leaves out, without an error, people who cannot be assigned
            raise ApiError(422, "NOT_ASSIGNABLE", f"GitHub did not assign {', '.join(missing)}: they cannot be assigned in {owner}/{repo} "
                           "(only people with access to the repository can, and assigning others needs triage or write access)")
    if body.remove:
        await asyncio.to_thread(rest, "DELETE", path, {"assignees": body.remove})
    _pr_cache.pop(f"{owner}/{repo}#{number}".lower(), None)
    _cache_stale(ctx, owner, repo, number)
    return {"ok": True}


class LabelsIn(BaseModel):
    add: list[str] = []
    remove: list[str] = []


@router.post("/github/pr/{owner}/{repo}/{number}/labels")
async def change_labels(owner: str, repo: str, number: int, body: LabelsIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Add labels to the PR (or remove them), on GitHub at once, as the server's gh account. Only existing labels
    of the repository are added (GitHub would otherwise create them)."""
    from urllib.parse import quote

    ctx, _ = auth
    _check_names(owner, repo)
    names = [x.strip() for x in body.add + body.remove]
    if not names:
        raise ApiError(400, "INVALID_LABELS", "no label to add or remove")
    if any(not x or len(x) > 100 or any(c in x for c in "\r\n") for x in names):
        raise ApiError(400, "INVALID_LABEL", "a label name is 1 to 100 characters on one line")
    rest = _rest(ctx)
    base = f"repos/{owner}/{repo}"
    if body.add:
        for x in body.add:
            try:
                await asyncio.to_thread(rest, "GET", f"{base}/labels/{quote(x.strip(), safe='')}")
            except ApiError as exc:
                if exc.status == 404 or "Not Found" in exc.message:
                    raise ApiError(404, "NO_SUCH_LABEL", f"{owner}/{repo} has no label {x.strip()!r}")
                raise
        await asyncio.to_thread(rest, "POST", f"{base}/issues/{number}/labels", {"labels": [x.strip() for x in body.add]})
    for x in body.remove:
        await asyncio.to_thread(rest, "DELETE", f"{base}/issues/{number}/labels/{quote(x.strip(), safe='')}")
    _pr_cache.pop(f"{owner}/{repo}#{number}".lower(), None)
    _cache_stale(ctx, owner, repo, number)
    return {"ok": True}


# ---------------------------------------------------------------------- CI failures (logs for the agent)

FAILED = ("failure", "timed_out", "startup_failure", "action_required")
MAX_LOGS = 8
_TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ")
_ERR = re.compile(r"(##\[error\]|\berror\b|Error:|FAILED|FAIL:|Traceback|AssertionError|RuntimeError|Exception|exit code [1-9]|Segmentation fault|undefined reference|fatal:)", re.I)


def gh_job_log(owner: str, repo: str, job_id: int) -> str:
    """The raw log of a GitHub Actions job (gh follows the redirect to the log file)."""
    p = gh_limits.run_gh(["api", f"repos/{owner}/{repo}/actions/jobs/{job_id}/logs"], timeout=180, binary=True)
    if p.rc != 0:
        err = p.err.strip()
        if "410" in err or "404" in err:
            raise ApiError(410, "LOG_GONE", "the log is no longer on GitHub (expired or deleted)")
        if gh_limits.classify(None, err, {}) in ("primary", "secondary"):
            gh_limits.raise_for(p)
        raise ApiError(502, "GH_ERROR", f"no log: {err[-300:]}")
    return p.out[:30_000_000].decode("utf-8", "replace")


def log_excerpt(text: str, max_chars: int = 6000) -> tuple[str, int]:
    """What the agent should read first (timestamps stripped); (excerpt, total lines). GitHub marks the failing
    step with `##[error]` lines: the excerpt is the output leading up to them; without such marks, the lines
    around error-looking lines plus the end of the log."""
    lines = [_TS.sub("", ln) for ln in text.splitlines()]
    marks = [i for i, ln in enumerate(lines) if ln.startswith("##[error]")]
    keep: set[int] = set()
    if marks:
        keep.update(range(max(0, marks[0] - 80), min(len(lines), marks[-1] + 2)))
    else:
        hits = [i for i, ln in enumerate(lines) if _ERR.search(ln)]
        for i in hits[-25:]:
            keep.update(range(max(0, i - 3), min(len(lines), i + 4)))
        keep.update(range(max(0, len(lines) - 40), len(lines)))
    out: list[str] = []
    prev = -2
    for i in sorted(keep):
        if i != prev + 1:
            out.append("…")
        out.append(lines[i][:400])
        prev = i
    text_out = "\n".join(out)
    return (text_out if len(text_out) <= max_chars else "…" + text_out[-max_chars:]), len(lines)


class CiIn(BaseModel):
    checks: list[str] | None = None  # only these check names (default: every failing one)


@router.post("/github/pr/{owner}/{repo}/{number}/ci-failures")
async def ci_failures(owner: str, repo: str, number: int, body: CiIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Download the logs of the PR's failing CI jobs (GitHub Actions) to the server for the agent, with excerpts
    around the errors; other failing checks (external CI) are listed with their links."""
    ctx, _ = auth
    _check_names(owner, repo)
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    sha = pr.get("head_sha")
    if not sha:
        raise ApiError(409, "NO_HEAD", "the PR's head commit is unknown")
    rest = _rest(ctx)
    runs = await asyncio.to_thread(rest, "GET", f"repos/{owner}/{repo}/commits/{sha}/check-runs?filter=latest&per_page=100")
    pages = runs if isinstance(runs, list) else [runs]
    check_runs = [c for p in pages if isinstance(p, dict) for c in p.get("check_runs") or []]  # one {check_runs: […]} per page
    failed = [c for c in check_runs if (c.get("conclusion") or "") in FAILED]
    wanted = {x.lower() for x in body.checks} if body.checks else None
    if wanted is not None:
        failed = [c for c in failed if (c.get("name") or "").lower() in wanted]
    external = [c for c in pr.get("checks") or [] if c.get("state") in ("FAILURE", "ERROR") and not any(c.get("name") == f.get("name") for f in check_runs)]
    if wanted is not None:
        external = [c for c in external if (c.get("name") or "").lower() in wanted]
    snap = ctx.settings.snapshots_dir / "github" / owner.lower() / repo.lower() / f"{number}.ci"
    snap.mkdir(parents=True, exist_ok=True)
    fetch = ctx.extra.get("gh_job_log", gh_job_log)
    out: list[dict[str, Any]] = []
    for c in failed[:MAX_LOGS]:
        item = {"name": c.get("name"), "conclusion": c.get("conclusion"), "url": c.get("html_url") or c.get("details_url"),
                "app": ((c.get("app") or {}).get("slug")), "log_path": None, "lines": 0, "excerpt": None, "error": None}
        if item["app"] in (None, "github-actions"):
            try:
                text = await asyncio.to_thread(fetch, owner, repo, int(c["id"]))
                f = snap / f"{c['id']}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', c.get('name') or 'job')[:80]}.log"
                f.write_text(text, encoding="utf-8")
                item["log_path"] = str(f)
                item["excerpt"], item["lines"] = log_excerpt(text)
            except ApiError as exc:
                item["error"] = exc.message
        else:
            item["error"] = f"runs on {item['app']}: open the link for its log"
        out.append(item)
    out += [{"name": c.get("name"), "conclusion": c.get("state", "").lower(), "url": c.get("url"), "app": "status", "log_path": None,
             "lines": 0, "excerpt": None, "error": "an external status: open the link for its log"} for c in external]
    return {"head_sha": sha, "failures": out, "total_failed": len(failed) + len(external), "logs_dir": str(snap)}



# ---------------------------------------------------------------------- search, PR state, issues

# the search box of Reviews and PR Development: pull requests as in the review list, issues as in the Issues list
SEARCH_QUERY = """
query GithubSearch($q: String!, $after: String, $n: Int!, $me: String!) {
  rateLimit { remaining resetAt }
  search(query: $q, type: ISSUE, first: $n, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes {
      __typename
      ... on PullRequest {""" + PR_FIELDS + """      }
      ... on Issue {
        number title url state createdAt updatedAt author { login } repository { nameWithOwner isPrivate }
        labels(first: 6) { nodes { name color } } assignees(first: 10) { nodes { login } } replies: comments { totalCount }
      }
    }
  }
}
"""


@router.get("/github/search")
async def search_prs(q: str = Query(..., min_length=1, max_length=300), state: str = Query("open"), kind: str = Query("all"),
                     auth: tuple[AppContext, str] = Depends(require_owner)):
    """Search pull requests and issues on GitHub (GitHub's search syntax: words, repo:owner/name, author:, label:, …).
    `owner/repo#123` or a PR / issue link finds that one. kind: all (default), pr or issue (`is:pr` / `is:issue` in
    the text decides instead). state: open (default; merged and closed ones are left out), closed (closed or merged)
    or all. An item's `kind` is pr, issue or rfc (an issue as in the Issues list, without a level)."""
    from . import issue_watch

    ctx, owner = auth
    if state not in ("open", "closed", "all"):
        raise ApiError(400, "INVALID_STATE", "state must be open, closed or all")
    if kind not in ("all", "pr", "issue"):
        raise ApiError(400, "INVALID_KIND", "kind must be all, pr or issue")
    text = q.strip()
    m = re.fullmatch(r"(?:https://github\.com/)?([\w.-]+)/([\w.-]+)(#|/pull/|/issues/)(\d+)/?", text)
    if m:
        only = {"/pull/": "pr", "/issues/": "issue"}.get(m.group(3), kind)
        query = f"repo:{m.group(1)}/{m.group(2)} {m.group(4)}"
    else:
        only = "all" if re.search(r"\b(is|type):(pr|issue)\b", text) else kind
        query = text
    if only != "all":
        query = f"is:{only} {query}"
    if not re.search(r"\b(is|state):(open|closed|merged|unmerged)\b", text):
        query += {"open": " is:open", "closed": " is:closed", "all": ""}[state]
    d = await asyncio.to_thread(_hooks(ctx)[0], SEARCH_QUERY, {"q": query + " archived:false", "after": None, "n": 30, "me": owner})
    s = d.get("search") or {}
    prefs = load_prefs(ctx)
    items: list[dict[str, Any]] = []
    for n in s.get("nodes") or []:
        if not n or not n.get("number"):
            continue
        if n.get("__typename") == "Issue":
            it = issue_watch.classify({**n, "comments": n.get("replies") or n.get("comments")}, prefs["issue_watch"], owner, set(), any_issue=True)
            items.append({**it, "private": bool((n.get("repository") or {}).get("isPrivate"))})
        else:
            items.append({**normalize(n, owner), "kind": "pr"})
    if m:
        items = [x for x in items if x["number"] == int(m.group(4))] or items
    prs = [x for x in items if x["kind"] == "pr"]
    if any(x.get("talk_since_mine") for x in prs):
        known = kv_get(ctx, addressed_key(owner), {}) or {}
        answers = await asyncio.to_thread(classify_addressed, _hooks(ctx)[0], owner, prs, known)
        if any(known.get(k) != v for k, v in answers.items()):
            kv_put(ctx, addressed_key(owner), dict(list({**known, **answers}.items())[-2000:]))  # the next queue refresh trims it
    if state == "open":  # the search index lags behind merges: never show a merged / closed one here
        items = [x for x in items if x["state"] == "OPEN"]
    elif state == "closed":
        items = [x for x in items if x["state"] != "OPEN"]
    return {"query": query, "total": s.get("issueCount", 0),
            "items": [with_level(x, prefs, _priority_results(ctx)) if x["kind"] == "pr" else x for x in items]}


M_READY = "mutation MarkReady($id: ID!) { markPullRequestReadyForReview(input: {pullRequestId: $id}) { pullRequest { isDraft } } }"
M_DRAFT = "mutation ToDraft($id: ID!) { convertPullRequestToDraft(input: {pullRequestId: $id}) { pullRequest { isDraft } } }"


class PrStateIn(BaseModel):
    action: str  # close | reopen | ready | draft


@router.post("/github/pr/{owner}/{repo}/{number}/state")
async def pr_state(owner: str, repo: str, number: int, body: PrStateIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Close / reopen a pull request, mark it ready for review or convert it to a draft — on GitHub at once."""
    ctx, owner_login = auth
    _check_names(owner, repo)
    if body.action not in ("close", "reopen", "ready", "draft"):
        raise ApiError(400, "INVALID_ACTION", "action must be close, reopen, ready or draft")
    if body.action in ("close", "reopen"):
        await asyncio.to_thread(_rest(ctx), "PATCH", f"repos/{owner}/{repo}/pulls/{number}", {"state": "closed" if body.action == "close" else "open"})
    else:
        pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
        q, key = (M_READY, "markPullRequestReadyForReview") if body.action == "ready" else (M_DRAFT, "convertPullRequestToDraft")
        await asyncio.to_thread(_mutate, _hooks(ctx)[0], q, {"id": pr["node_id"]}, key)
    _pr_cache.pop(f"{owner}/{repo}#{number}".lower(), None)
    _cache_stale(ctx, owner, repo, number)
    _cache.pop(owner_login, None)
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    return {"state": pr.get("state"), "draft": pr.get("draft")}


class MergeIn(BaseModel):
    method: str  # MERGE | SQUASH | REBASE
    title: str | None = None
    message: str | None = None


@router.post("/github/pr/{owner}/{repo}/{number}/merge")
async def pr_merge(owner: str, repo: str, number: int, body: MergeIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Merge the pull request on GitHub (the merge button): with a merge commit, squashed or rebased — at the head
    commit the page showed, so a push made meanwhile is not merged unseen."""
    ctx, owner_login = auth
    _check_names(owner, repo)
    method = body.method.upper()
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    if method not in (pr.get("merge_methods") or []):
        raise ApiError(400, "INVALID_METHOD", f"{owner}/{repo} does not allow {method.lower()} merges")
    req: dict[str, Any] = {"merge_method": method.lower(), "sha": pr.get("head_sha")}
    if body.title and body.title.strip() and method != "REBASE":
        req["commit_title"] = body.title.strip()[:250]
    if body.message and body.message.strip() and method != "REBASE":
        req["commit_message"] = body.message.strip()[:65000]
    res = await asyncio.to_thread(_rest(ctx), "PUT", f"repos/{owner}/{repo}/pulls/{number}/merge", req)
    _pr_cache.pop(f"{owner}/{repo}#{number}".lower(), None)
    _cache_stale(ctx, owner, repo, number)
    _cache.pop(owner_login, None)
    return {"merged": bool((res or {}).get("merged", True)), "sha": (res or {}).get("sha"), "message": (res or {}).get("message")}


ISSUE_QUERY = """
query Issue($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { nameWithOwner issue(number: $number) {
    number title url body state stateReason createdAt updatedAt author { login }
    labels(first: 20) { nodes { name color } } assignees(first: 10) { nodes { login } }
    comments(last: 100) { totalCount nodes { databaseId author { login } body createdAt url } }
  } }
}"""


def fetch_issue(graphql: Callable[[str, dict], dict], owner: str, repo: str, number: int) -> dict[str, Any]:
    d = graphql(ISSUE_QUERY, {"owner": owner, "name": repo, "number": number})
    r = d.get("repository") or {}
    i = r.get("issue")
    if not i:
        raise ApiError(404, "ISSUE_NOT_FOUND", f"{owner}/{repo}#{number} is neither a pull request nor an issue visible to the server's gh account")
    comments = (i.get("comments") or {}).get("nodes") or []
    return {"repo": r.get("nameWithOwner"), "number": i["number"], "title": i["title"], "url": i["url"], "body": i.get("body") or "",
            "state": i.get("state"), "state_reason": i.get("stateReason"), "author": (i.get("author") or {}).get("login"),
            "created_at": i.get("createdAt"), "updated_at": i.get("updatedAt"),
            "labels": [{"name": x["name"], "color": x.get("color")} for x in (i.get("labels") or {}).get("nodes") or []],
            "assignees": [x["login"] for x in (i.get("assignees") or {}).get("nodes") or [] if x],
            "comments": [{"id": c.get("databaseId"), "author": (c.get("author") or {}).get("login"), "body": c.get("body") or "",
                          "created_at": c.get("createdAt"), "url": c.get("url")} for c in comments if c],
            "older_hidden": max(0, (i.get("comments") or {}).get("totalCount", 0) - len(comments))}


MAX_ISSUE_CHARS = 200_000


def issue_markdown(issue: dict[str, Any]) -> str:
    """The copy of an issue the agent reads (and that its discussions — e.g. the root-cause analysis — attach to)."""
    labels = ", ".join(lb["name"] for lb in issue.get("labels") or []) or "none"
    state = (issue.get("state") or "").upper() + (f" ({issue['state_reason'].lower()})" if issue.get("state_reason") else "")
    lines = [f"# {issue['repo']}#{issue['number']}: {issue['title']}", "",
             f"- URL: {issue['url']}", f"- Author: {issue.get('author') or 'ghost'}", f"- State: {state}",
             f"- Opened: {issue.get('created_at') or '?'}; updated: {issue.get('updated_at') or '?'}",
             f"- Labels: {labels}", f"- Assignees: {', '.join(issue.get('assignees') or []) or 'none'}", "",
             "## Description", "", (issue.get("body") or "(no description)").strip(), "", "## Comments", ""]
    if issue.get("older_hidden"):
        lines += [f"({issue['older_hidden']} older comments are not included)", ""]
    budget = MAX_ISSUE_CHARS
    for c in issue.get("comments") or []:
        body = (c.get("body") or "").strip()
        if len(body) > budget:
            lines += ["(later comments omitted: the issue copy is limited in size)", ""]
            break
        budget -= len(body)
        lines += [f"### {c.get('author') or 'ghost'} at {c.get('created_at') or '?'}", "", body or "(empty)", ""]
    if not issue.get("comments"):
        lines += ["(no comments)", ""]
    return "\n".join(lines) + "\n"


def issue_doc_path(owner: str, repo: str, number: int) -> str:
    return f".waw-github/{owner.lower()}/{repo.lower()}/issue-{number}.md"


def write_issue_snapshot(ctx: AppContext, owner: str, repo: str, number: int, data: dict[str, Any]) -> str:
    """Write the copy the agent reads (only when its text changed, so a discussion's version keeps matching) → its
    discussion document's path."""
    snap = ctx.settings.snapshots_dir / "github" / owner.lower() / repo.lower()
    target = snap / f"issue-{number}.md"
    text = issue_markdown(data)
    if not target.is_file() or target.read_text(encoding="utf-8") != text:
        snap.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return issue_doc_path(owner, repo, number)


def _issue_extra(ctx: AppContext, owner: str, repo: str, number: int, data: dict[str, Any]) -> dict[str, Any]:
    from . import issue_watch

    doc = write_issue_snapshot(ctx, owner, repo, number, data)
    wiki = repo_wiki(ctx, data.get("repo") or f"{owner}/{repo}")
    if wiki and ctx.workspaces is not None and wiki not in ctx.workspaces.runtimes:
        wiki = None
    return {"doc_path": doc, "wiki_workspace_id": wiki, "analysis": issue_watch.analysis_state(ctx, f"{owner}/{repo}#{number}")}


@router.get("/github/issue/{owner}/{repo}/{number}")
async def get_issue(owner: str, repo: str, number: int, cached: bool = Query(False), refresh: bool = Query(False),
                    auth: tuple[AppContext, str] = Depends(require_owner)):
    """An issue (for links like #123 that are not pull requests): details and comments. cached=true (a tab's first
    load): the copy in the local cache when there is one, checked on GitHub right after (a github_cache event tells
    the tab when the check finished and whether it changed)."""
    from . import github_cache as gc

    ctx, _ = auth
    _check_names(owner, repo)
    key = f"{owner}/{repo}#{number}".lower()
    graphql = _hooks(ctx)[0]
    hit = gc.get(ctx, key, "issue") if cached and not refresh else None
    if hit is not None:
        data, fetched = hit
        gc.revalidate(ctx, key, "issue", lambda: fetch_issue(graphql, owner, repo, number))
        return {**data, **_issue_extra(ctx, owner, repo, number, data),
                "cache": {"source": "cache", "token": gc.token(ctx, key), "fetched_at": fetched}}
    data = await asyncio.to_thread(fetch_issue, graphql, owner, repo, number)
    await asyncio.to_thread(gc.put, ctx, key, "issue", data)
    return {**data, **_issue_extra(ctx, owner, repo, number, data),
            "cache": {"source": "github", "token": gc.token(ctx, key), "fetched_at": time.time()}}


class IssueAnalyzeIn(BaseModel):
    question: str | None = Field(None, max_length=20000)
    workspace_id: str | None = None  # the wiki for a repository that has none yet (default: this request's)
    agent_config: AgentConfig | None = None  # the agent for this analysis (empty: the root-cause defaults)


@router.post("/github/issue/{owner}/{repo}/{number}/analyze", status_code=202)
async def analyze_issue(owner: str, repo: str, number: int, body: IssueAnalyzeIn,
                        auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Queue the agent's root-cause analysis of an issue (Reviews → Issues, or the issue's tab): a read-only
    discussion of its copy in the repository's wiki; nothing is posted to GitHub."""
    from . import batch_review, issue_watch

    ctx, login = auth
    _check_names(owner, repo)
    wiki = body.workspace_id or ctx.workspace_id or None
    if wiki and ctx.workspaces is not None and wiki not in ctx.workspaces.runtimes:
        raise ApiError(400, "WORKSPACE_NOT_OPEN", "choose a folder that is open in this window")
    question = (body.question or "").strip() or issue_watch.question(issue_watch.kind_of(ctx, login, f"{owner}/{repo}#{number}"))
    from . import review_agents

    action = review_agents.clean(body.agent_config)
    effective = review_agents.resolve(ctx, "root_cause", project=batch_review.target_wiki(ctx, f"{owner}/{repo}", wiki), action=action)
    why = batch_review.add(owner, repo, number, question=question, workspace_id=wiki, login=login,
                           active=issue_watch.analysis_states(ctx), kind="issue", agent_config=action)
    if why:
        raise ApiError(409, "ALREADY_QUEUED", why)
    batch_review.start_workers(ctx)
    return {"queued": batch_review.pr_key(f"{owner}/{repo}", number), "agent_config": effective, "status": batch_review.status()}


class IssueStateIn(BaseModel):
    action: str  # close | reopen
    reason: str = "completed"  # completed | not_planned (for close)


@router.post("/github/issue/{owner}/{repo}/{number}/state")
async def issue_state(owner: str, repo: str, number: int, body: IssueStateIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx, _ = auth
    _check_names(owner, repo)
    if body.action not in ("close", "reopen") or body.reason not in ("completed", "not_planned"):
        raise ApiError(400, "INVALID_ACTION", "action must be close or reopen; reason completed or not_planned")
    patch = {"state": "closed", "state_reason": body.reason} if body.action == "close" else {"state": "open"}
    res = await asyncio.to_thread(_rest(ctx), "PATCH", f"repos/{owner}/{repo}/issues/{number}", patch)
    _cache_stale(ctx, owner, repo, number, ("issue",))
    return {"state": ((res or {}).get("state") or patch["state"]).upper(), "state_reason": (res or {}).get("state_reason")}


class IssueCommentIn(BaseModel):
    body: str


@router.post("/github/issue/{owner}/{repo}/{number}/comments", status_code=201)
async def issue_comment(owner: str, repo: str, number: int, body: IssueCommentIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx, _ = auth
    _check_names(owner, repo)
    if not body.body.strip():
        raise ApiError(400, "INVALID_COMMENT", "a comment needs text")
    res = await asyncio.to_thread(_rest(ctx), "POST", f"repos/{owner}/{repo}/issues/{number}/comments", {"body": body.body.strip()})
    _cache_stale(ctx, owner, repo, number, ("issue",))
    return {"id": (res or {}).get("id"), "body": body.body.strip()}


# ---------------------------------------------------------------------- triggering CI

CIFLOW = re.compile(r"^ciflow/[\w./-]+$")


@router.get("/github/pr/{owner}/{repo}/{number}/workflows")
async def pr_workflows(owner: str, repo: str, number: int, auth: tuple[AppContext, str] = Depends(require_owner)):
    """GitHub Actions runs of the PR's head commit (to re-run / cancel), the repository's workflows that can be
    started by hand (workflow_dispatch), and the `ciflow/*` labels the repository uses to trigger CI (PyTorch)."""
    ctx, _ = auth
    _check_names(owner, repo)
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    rest = _rest(ctx)
    sha = pr.get("head_sha")
    runs_raw = await asyncio.to_thread(rest, "GET", f"repos/{owner}/{repo}/actions/runs?head_sha={sha}&per_page=100") if sha else []
    pages = runs_raw if isinstance(runs_raw, list) else [runs_raw]
    runs = [r for p in pages if isinstance(p, dict) for r in p.get("workflow_runs") or []]
    latest: dict[str, dict[str, Any]] = {}
    for r in runs:  # the newest attempt per workflow
        k = r.get("name") or str(r.get("workflow_id"))
        if k not in latest or (r.get("run_number", 0), r.get("run_attempt", 0)) > (latest[k].get("run_number", 0), latest[k].get("run_attempt", 0)):
            latest[k] = r
    try:
        wf_raw = await asyncio.to_thread(rest, "GET", f"repos/{owner}/{repo}/actions/workflows?per_page=100")
        wpages = wf_raw if isinstance(wf_raw, list) else [wf_raw]
        workflows = [{"id": w["id"], "name": w.get("name"), "path": w.get("path")} for p in wpages if isinstance(p, dict)
                     for w in p.get("workflows") or [] if w.get("state") == "active"]
    except ApiError:
        workflows = []
    try:
        lab_raw = await asyncio.to_thread(rest, "GET", f"repos/{owner}/{repo}/labels?per_page=100")
        ciflow = sorted({lb["name"] for lb in (lab_raw if isinstance(lab_raw, list) else []) if isinstance(lb, dict) and CIFLOW.match(lb.get("name", ""))})
    except ApiError:
        ciflow = []
    on = [lb["name"] for lb in pr.get("labels") or [] if CIFLOW.match(lb.get("name", ""))]
    return {"head_sha": sha, "head": pr.get("head"), "runs": [
        {"id": r["id"], "name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion"), "url": r.get("html_url"),
         "attempt": r.get("run_attempt"), "event": r.get("event")} for r in sorted(latest.values(), key=lambda r: r.get("name") or "")],
        "workflows": workflows, "ciflow_labels": ciflow, "ciflow_on": on}


@router.get("/github/pr/{owner}/{repo}/{number}/workflow-approvals")
async def workflow_approvals(owner: str, repo: str, number: int, auth: tuple[AppContext, str] = Depends(require_owner)):
    """Workflow runs of the head commit that wait for a maintainer's approval (GitHub holds the runs of a first-time
    contributor's PR from a fork until someone with write access approves them)."""
    ctx, _ = auth
    _check_names(owner, repo)
    pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
    sha = pr.get("head_sha")
    if not sha or pr.get("state") != "OPEN":
        return {"runs": []}
    try:
        raw = await asyncio.to_thread(_rest(ctx), "GET", f"repos/{owner}/{repo}/actions/runs?head_sha={sha}&status=action_required&per_page=100")
    except ApiError:
        return {"runs": []}
    pages = raw if isinstance(raw, list) else [raw]
    runs = [r for pg in pages if isinstance(pg, dict) for r in pg.get("workflow_runs") or []
            if "action_required" in (r.get("status"), r.get("conclusion"))]
    return {"runs": [{"id": r["id"], "name": r.get("name"), "url": r.get("html_url")} for r in runs]}


class CiTriggerIn(BaseModel):
    action: str  # rerun_failed | rerun | cancel | approve | dispatch | label | unlabel
    run_id: int | None = None
    workflow_id: int | None = None
    ref: str | None = None
    label: str | None = None


@router.post("/github/pr/{owner}/{repo}/{number}/ci")
async def trigger_ci(owner: str, repo: str, number: int, body: CiTriggerIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Trigger CI on GitHub: re-run a run's failed jobs or the whole run, cancel a run, start a workflow by hand,
    or add / remove a `ciflow/*` label (PyTorch starts the matching workflows when such a label is added)."""
    ctx, _ = auth
    _check_names(owner, repo)
    rest = _rest(ctx)
    base = f"repos/{owner}/{repo}"
    a = body.action
    if a in ("rerun_failed", "rerun", "cancel", "approve"):
        if not body.run_id:
            raise ApiError(400, "INVALID_RUN", "run_id is required")
        path = {"rerun_failed": "rerun-failed-jobs", "rerun": "rerun", "cancel": "cancel", "approve": "approve"}[a]
        await asyncio.to_thread(rest, "POST", f"{base}/actions/runs/{body.run_id}/{path}", {})
    elif a == "dispatch":
        if not body.workflow_id:
            raise ApiError(400, "INVALID_WORKFLOW", "workflow_id is required")
        pr = await asyncio.to_thread(_pr_node, ctx, owner, repo, number)
        ref = (body.ref or pr.get("head") or "").strip()
        if not ref or not re.fullmatch(r"[\w./-]+", ref):
            raise ApiError(400, "INVALID_REF", "a branch name is required")
        try:
            await asyncio.to_thread(rest, "POST", f"{base}/actions/workflows/{body.workflow_id}/dispatches", {"ref": ref})
        except ApiError as exc:
            raise ApiError(exc.status, exc.code, f"{exc.message} (only workflows with a workflow_dispatch trigger can be started by hand, "
                           f"on a branch of {owner}/{repo} — a PR from a fork has no such branch)")
    elif a in ("label", "unlabel"):
        lb = (body.label or "").strip()
        if not CIFLOW.match(lb):
            raise ApiError(400, "INVALID_LABEL", "only ciflow/* labels")
        if a == "label":
            await asyncio.to_thread(rest, "POST", f"{base}/issues/{number}/labels", {"labels": [lb]})
        else:
            from urllib.parse import quote

            await asyncio.to_thread(rest, "DELETE", f"{base}/issues/{number}/labels/{quote(lb, safe='')}")
    else:
        raise ApiError(400, "INVALID_ACTION", "action must be rerun_failed, rerun, cancel, approve, dispatch, label or unlabel")
    _pr_cache.pop(f"{owner}/{repo}#{number}".lower(), None)
    _cache_stale(ctx, owner, repo, number)
    return {"ok": True, "action": a}


# ---------------------------------------------------------------------- whole file content (expand context in diffs)

_content_cache: dict[tuple[str, str, str], str] = {}
MAX_EXPAND_BYTES = 5 * 1024 * 1024


def _file_at(ctx: AppContext, repo: str, number: int, sha: str, path: str) -> str:
    """The file at the PR's head commit: from the connected local checkout when it has the PR fetched, else GitHub."""
    from . import github_cache as gc

    key = (repo.lower(), sha, path)
    if key in _content_cache:
        return _content_cache[key]
    text: str | None = gc.file_get(ctx, repo, sha, path)
    if text is not None:
        _content_cache[key] = text
        return text
    from .local_repos import get_link, sync_state

    link = get_link(ctx, repo)
    st = sync_state(repo, number) or {}
    if link and st.get("state") == "done" and st.get("sha") == sha:
        try:
            p = subprocess.run(["git", "-C", link["path"], "show", f"{sha}:{path}"], capture_output=True, timeout=60, check=False)
            if p.returncode == 0 and b"\0" not in p.stdout[:8000] and len(p.stdout) <= MAX_EXPAND_BYTES:
                text = p.stdout.decode("utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired):
            text = None
    if text is None:
        import base64
        from urllib.parse import quote

        rest = _rest(ctx)
        meta = rest("GET", f"repos/{repo}/contents/{quote(path)}?ref={sha}")
        if isinstance(meta, list):
            raise ApiError(400, "NOT_A_FILE", f"{path} is a folder")
        if not isinstance(meta, dict):
            raise ApiError(404, "FILE_NOT_FOUND", f"{path} not found at {sha[:12]}")
        if (meta.get("size") or 0) > MAX_EXPAND_BYTES:
            raise ApiError(413, "FILE_TOO_LARGE", f"{path} is too large to expand here")
        raw = meta.get("content") or ""
        if not raw and meta.get("sha"):  # > 1 MB: the contents API leaves it out; the blob has it
            blob = rest("GET", f"repos/{repo}/git/blobs/{meta['sha']}")
            raw = (blob or {}).get("content") or ""
        data = base64.b64decode(raw)
        if b"\0" in data[:8000]:
            raise ApiError(415, "BINARY_FILE", f"{path} is binary")
        text = data.decode("utf-8", "replace")
    if len(_content_cache) > 200:
        _content_cache.clear()
    _content_cache[key] = text
    gc.file_put(ctx, repo, sha, path, text)
    return text


@router.get("/github/pr/{owner}/{repo}/{number}/file")
async def pr_file_content(owner: str, repo: str, number: int, path: str = Query(..., min_length=1, max_length=4096),
                          auth: tuple[AppContext, str] = Depends(require_owner)):
    """A changed file's content at the PR's head, so the diff can show more context lines (as on GitHub)."""
    ctx, _ = auth
    _check_names(owner, repo)
    if path.startswith("/") or ".." in path.split("/"):
        raise ApiError(400, "INVALID_PATH", "invalid path")
    hit = _pr_cache.get(f"{owner}/{repo}#{number}".lower())
    data = hit[1] if hit else await asyncio.to_thread(fetch_pr, owner, repo, number, _hooks(ctx)[0], ctx.extra.get("gh_pr_files", _gh_files))
    sha = data["pr"].get("head_sha")
    if not sha:
        raise ApiError(409, "NO_HEAD", "the PR's head commit is unknown")
    if not any(f["path"] == path for f in data["files"]):
        raise ApiError(404, "FILE_NOT_IN_PR", f"{path} is not a file of this pull request")
    text = await asyncio.to_thread(_file_at, ctx, f"{owner}/{repo}", number, sha, path)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return {"path": path, "sha": sha, "lines": lines}


def _nav_checkout(ctx: AppContext, repo: str, number: int, sha: str | None) -> tuple[str, str, str | None] | None:
    """(checkout path, the PR head's ref there, its merge base) when the connected checkout has the PR's head."""
    from .code_nav import commit_present
    from .local_repos import get_link, sync_state

    link = get_link(ctx, repo)
    if link is None:
        return None
    st = sync_state(repo, number) or {}
    if st.get("state") == "done" and (not sha or st.get("sha") == sha):
        return link["path"], st["ref"], st.get("merge_base")
    if sha and commit_present(link["path"], sha):
        return link["path"], sha, st.get("merge_base")
    return None


@router.get("/github/pr/{owner}/{repo}/{number}/definition")
async def pr_definition(owner: str, repo: str, number: int, symbol: str = Query(..., min_length=1, max_length=200),
                        path: str | None = Query(None, max_length=4096), auth: tuple[AppContext, str] = Depends(require_owner)):
    """Where `symbol` (clicked in the diff of `path`) is defined: the whole repository at the PR's head when the
    connected local checkout has it (else at the merge base for names the PR removed), else the PR's changed files."""
    from . import code_nav

    ctx, _ = auth
    _check_names(owner, repo)
    if not code_nav.IDENT.fullmatch(symbol):
        raise ApiError(400, "INVALID_SYMBOL", "not an identifier")
    hit = _pr_cache.get(f"{owner}/{repo}#{number}".lower())
    data = hit[1] if hit else await asyncio.to_thread(fetch_pr, owner, repo, number, _hooks(ctx)[0], ctx.extra.get("gh_pr_files", _gh_files))
    sha = data["pr"].get("head_sha")
    full = f"{owner}/{repo}"
    co = await asyncio.to_thread(_nav_checkout, ctx, full, number, sha)
    if co:
        cpath, ref, mb = co
        found = await asyncio.to_thread(code_nav.grep_checkout, cpath, ref, symbol)
        rev = "head"
        if not found and mb:
            found, rev = await asyncio.to_thread(code_nav.grep_checkout, cpath, mb, symbol), "base"
        if found is not None:
            return {"symbol": symbol, "scope": "repository", "note": None,
                    "results": [{**r, "rev": rev} for r in code_nav.rank(found, path)]}
    if not sha:
        raise ApiError(409, "NO_HEAD", "the PR's head commit is unknown")
    found = []
    for f in data["files"][:300]:
        if f.get("status") == "removed" or f.get("binary_or_large"):
            continue
        try:
            text = await asyncio.to_thread(_file_at, ctx, full, number, sha, f["path"])
        except Exception as exc:  # noqa: BLE001 — one unreadable file does not stop the search
            log.info("definition search: %s unreadable: %s", f["path"], exc)
            continue
        found += code_nav.definitions_in(f["path"], enumerate(text.split("\n"), 1), symbol)
    return {"symbol": symbol, "scope": "pr-files", "results": [{**r, "rev": "head"} for r in code_nav.rank(found, path)],
            "note": f"only the PR's changed files were searched: connect {full} to a local checkout (⎇) to search the whole repository"}


@router.get("/github/pr/{owner}/{repo}/{number}/source")
async def pr_source(owner: str, repo: str, number: int, path: str = Query(..., min_length=1, max_length=4096),
                    rev: str = Query("head", pattern="^(head|base)$"), auth: tuple[AppContext, str] = Depends(require_owner)):
    """Any file of the repository at the PR's head (or, with the local checkout, its merge base): for go to definition."""
    ctx, _ = auth
    _check_names(owner, repo)
    if path.startswith("/") or ".." in path.split("/"):
        raise ApiError(400, "INVALID_PATH", "invalid path")
    hit = _pr_cache.get(f"{owner}/{repo}#{number}".lower())
    data = hit[1] if hit else await asyncio.to_thread(fetch_pr, owner, repo, number, _hooks(ctx)[0], ctx.extra.get("gh_pr_files", _gh_files))
    sha = data["pr"].get("head_sha")
    full = f"{owner}/{repo}"
    if rev == "base":
        co = await asyncio.to_thread(_nav_checkout, ctx, full, number, sha)
        if not co or not co[2]:
            raise ApiError(409, "NO_BASE", "the PR's base is only available in a connected local checkout")
        from .local_repos import git

        code, out, err = await asyncio.to_thread(git, co[0], ["show", f"{co[2]}:{path}"], 60)
        if code != 0:
            raise ApiError(404, "FILE_NOT_FOUND", f"{path}: {err[-200:]}")
        text = out
    else:
        if not sha:
            raise ApiError(409, "NO_HEAD", "the PR's head commit is unknown")
        text = await asyncio.to_thread(_file_at, ctx, full, number, sha, path)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return {"path": path, "rev": rev, "lines": lines}


# ---------------------------------------------------------------------- priority: the agent's work

@router.get("/github/priority/status")
def priority_status(auth: tuple[AppContext, str] = Depends(require_owner)):
    """The agent's classification work: queued, running, last run, errors."""
    from . import review_priority as rp

    return rp.status()


class ClassifyIn(BaseModel):
    all: bool = False
    pr: str | None = None  # "owner/repo#n"


@router.post("/github/priority/classify")
async def priority_classify(body: ClassifyIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Let the agent decide the level again: of every PR in the list, or of one."""
    from . import review_priority as rp

    ctx, owner = auth
    prefs = load_prefs(ctx)
    if not prefs["priority_agent"].get("enabled"):
        raise ApiError(409, "PRIORITY_AGENT_OFF", "the agent is off: turn it on in Reviews ⚙ → Priority")
    hit = _cache.get(owner)
    data = apply_prefs(hit[1], prefs, rp.results(ctx)) if hit else {"items": [], "watched": []}
    items = data["items"] + data["watched"]
    if body.pr:
        key = body.pr.strip().lower()
        items = [p for p in items if pr_key(p) == key]
        if not items:
            raise ApiError(404, "PR_NOT_IN_LIST", f"{body.pr} is not in the review list")
    rp.force([pr_key(p) for p in items])
    return {"queued": rp.schedule(ctx, items, prefs), **rp.status()}


@router.get("/github/priority/pr/{owner}/{repo}/{number}")
def priority_of_pr(owner: str, repo: str, number: int, auth: tuple[AppContext, str] = Depends(require_owner)):
    """The agent's decision for a PR and what it read: the file summaries (or that the diff was read in full)."""
    from . import review_priority as rp

    ctx, _ = auth
    _check_names(owner, repo)
    return {"result": rp.results(ctx).get(f"{owner}/{repo}#{number}".lower())}


# ---------------------------------------------------------------------- the local cache of PR Review (⚙ → Cache)

class CacheIn(BaseModel):
    dir: str | None = Field(None, max_length=4096)
    cap_mb: int | None = Field(None, ge=0, le=1_000_000)  # 0: no limit
    prefetch: bool | None = None


@router.get("/github/rate")
def github_rate(ctx: AppContext = Depends(require_auth)):
    """The GitHub API quota and what the app does about it: RUNNING / THROTTLED / WAITING_FOR_RATE_LIMIT / RESUMING /
    FAILED, the buckets (limit, remaining, reset), waiting operations and when they go on, queued work, metrics."""
    from . import gh_queue

    return {**RATE.state(), "queued": [{"id": o["id"], "kind": o["kind"], "state": o.get("state"), "resumes": o["resumes"]}
                                       for o in gh_queue.pending(ctx)]}


@router.get("/github/cache")
def cache_info(auth: tuple[AppContext, str] = Depends(require_owner)):
    from . import github_cache as gc

    ctx, _ = auth
    return {**gc.settings(ctx), **gc.usage(ctx), **gc.status()}


@router.put("/github/cache")
def cache_settings(body: CacheIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """The cache folder (the cached PRs move there), its size cap and the background prefetch."""
    from pathlib import Path as _P

    from . import github_cache as gc

    ctx, _ = auth
    cur = kv_get(ctx, gc.SETTINGS_KEY, {}) or {}
    if body.cap_mb is not None:
        cur["cap_mb"] = body.cap_mb
    if body.prefetch is not None:
        cur["prefetch"] = body.prefetch
    kv_put(ctx, gc.SETTINGS_KEY, cur)
    if body.dir is not None and body.dir.strip():
        roots = [_P(w["root"]) for w in ctx.workspaces.brief()] if ctx.workspaces is not None else [_P(ctx.settings.workspace_root)]
        gc.change_dir(ctx, body.dir.strip(), roots)
    if body.cap_mb is not None:
        gc.cleanup(ctx)
    return {**gc.settings(ctx), **gc.usage(ctx), **gc.status()}


@router.post("/github/cache/clear")
def cache_clear(auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    from . import github_cache as gc

    ctx, _ = auth
    gc.clear(ctx)
    return {**gc.settings(ctx), **gc.usage(ctx), **gc.status()}
