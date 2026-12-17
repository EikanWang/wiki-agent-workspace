"""Issues and RFCs to look at, next to the pull requests of Reviews (Reviews → Issues; Reviews ⚙ → Issues).

The repositories of `repos` (default pytorch/pytorch and intel/torch-xpu-ops) are searched for open issues:
- XPU issues, always listed: labelled with one of `xpu_labels` (default "module: xpu"); every open issue of a
  repository of `xpu_repos` (default intel/torch-xpu-ops, which is only about XPU); one of `xpu_keywords` (default
  "xpu") as a word of the title, or of the description (`match_body`).
- other issues: RFCs (“RFC” in the title, or labelled with one of `rfc_labels`) and issues mentioning you or assigned
  to you, listed only when they are related to XPU: their title or description names one of `related_keywords`
  (Intel GPU, SYCL, oneAPI, Level Zero).
A description is matched without the environment that PyTorch's bug template asks for (the output of
collect_env.py: "Is XPU available: False", pytorch-triton-xpu, intel-sycl-rt, ...), which names XPU in nearly every
bug report: its "Versions" / "Environment" section, fenced blocks or <details> holding that output, and lines such as
`[pip3] ...`, `[conda] ...` and `Is XPU available: ...` are left out.

Each search reads at most MAX_PER_QUERY issues (the most recently updated first). The list is kept in kv
github_issue_watch:<owner> (shown at once after a restart) and refreshed in the background at most every
REFRESH_SECONDS, when the review list is shown or refreshed; a change of the settings refreshes it at once. It never
delays the pull requests: its searches run apart from the list's, at background priority, and give up for this time
when GitHub's quota runs low (a repository whose search failed keeps the issues found before).

Levels: issues get the review list's priority levels — set by hand, else hard rules (fields kind = issue / rfc,
xpu, assigned, label, repo, title, ...), else a default by what the issue is: an XPU issue one level more urgent
than the default level, an XPU RFC or an issue assigned to / mentioning you the default level, an issue that is
only related one level less urgent.

Root-cause analysis: the agent analyses an issue in a read-only discussion of its copy (.waw-github/<o>/<r>/issue-<n>.md
in the repository's wiki; nothing is posted to GitHub), through batch_review's queue (shared with agent reviews).
With `auto_analyze` each XPU issue (not RFCs) updated in the last `auto_days` days (0: any) that was never analysed
gets one by itself, at most `per_hour` per hour, the most urgent first. kv github_issue_analysis keeps each issue's
latest analysis (thread, job) and github_issue_auto:<owner> the issues queued automatically and the passes.

With a fake GitHub (tests, ctx.extra["gh_graphql"]) issues are searched only when ctx.extra["gh_issue_watch"] is
true, and analysed by themselves only when ctx.extra["gh_issue_analysis"] says so (True, or the issue keys).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from typing import Any, Callable

from .errors import ApiError
from .kv import kv_get, kv_put

log = logging.getLogger("waw.issue_watch")

DEFAULTS: dict[str, Any] = {
    "enabled": True, "auto_analyze": True, "per_hour": 4, "auto_days": 30, "match_body": True,
    "repos": ["pytorch/pytorch", "intel/torch-xpu-ops"], "xpu_repos": ["intel/torch-xpu-ops"], "xpu_labels": ["module: xpu"],
    "xpu_keywords": ["xpu"], "related_keywords": ["intel gpu", "sycl", "oneapi", "level zero"], "rfc_labels": ["RFC"],
}
LISTS = ("repos", "xpu_repos", "xpu_labels", "xpu_keywords", "related_keywords", "rfc_labels")
REPO_LISTS = ("repos", "xpu_repos")
MAX_LIST = 30
MAX_PER_HOUR = 60
MAX_DAYS = 3650
HOUR = 3600.0
REFRESH_SECONDS = 600.0
FORCE_SECONDS = 60.0  # ↻ of the review list: the issues too, unless searched less than this ago
PAGE = 100
MAX_PER_QUERY = 500
LOG_MAX = 30
DONE_MAX = 5000
RECORDS_MAX = 2000
ANALYSIS_KEY = "github_issue_analysis"

ROOT_CAUSE_QUESTION = ("Analyze the root cause of this issue: what fails and under which conditions, the code involved "
                       "(files, functions, lines), the most likely cause with your evidence and confidence, how to confirm it, "
                       "and how it could be fixed and tested.")
RFC_QUESTION = ("Assess this RFC for XPU (Intel GPU): what it proposes, what it means for the XPU backend and the code "
                "involved, the risks and gaps, and what we should answer or do.")

_mem: dict[str, dict[str, Any]] = {}        # owner → the list as stored
_tasks: dict[str, asyncio.Task] = {}        # owner → the refresh running


def reset() -> None:
    _mem.clear()
    _tasks.clear()


def state_key(owner: str) -> str:
    return f"github_issue_watch:{owner.lower()}"


def auto_key(owner: str) -> str:
    return f"github_issue_auto:{owner.lower()}"


def issue_key(repo: str, number: int) -> str:
    return f"{repo}#{number}".lower()


# ---------------------------------------------------------------------- settings

def _good_list(k: str, v: Any) -> list[str] | None:
    """A list setting's value, cleaned (None: not a valid one)."""
    from .github_hub import NAME

    if not isinstance(v, list) or len(v) > MAX_LIST:
        return None
    out: list[str] = []
    for x in v:
        if not isinstance(x, str):
            return None
        x = " ".join(x.split())
        if not x:
            continue
        if k in REPO_LISTS:
            parts = x.split("/")
            if len(parts) != 2 or not all(NAME.match(p) for p in parts):
                return None
        elif len(x) > 100 or '"' in x:
            return None
        if x.lower() not in {c.lower() for c in out}:
            out.append(x)
    return out


def settings(raw: Any) -> dict[str, Any]:
    """The stored settings with the defaults filled in (values of the wrong type are the default)."""
    raw = raw if isinstance(raw, dict) else {}
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    for k, v in DEFAULTS.items():
        x = raw.get(k)
        if isinstance(v, bool):
            if isinstance(x, bool):
                out[k] = x
        elif isinstance(v, int):
            top = MAX_PER_HOUR if k == "per_hour" else MAX_DAYS
            if isinstance(x, int) and not isinstance(x, bool) and (1 if k == "per_hour" else 0) <= x <= top:
                out[k] = x
        elif k in raw:
            good = _good_list(k, x)
            if good is not None:
                out[k] = good
    return out


def clean(change: Any, current: Any = None) -> dict[str, Any]:
    """Validate a change of the settings (any of their keys) and apply it to the current ones."""
    if not isinstance(change, dict):
        raise ApiError(400, "INVALID_ISSUE_WATCH", "issue_watch: an object")
    out = settings(current)
    for k, v in change.items():
        if k not in DEFAULTS:
            raise ApiError(400, "INVALID_ISSUE_WATCH", f"issue_watch: unknown setting {k!r}")
        d = DEFAULTS[k]
        if isinstance(d, bool):
            if not isinstance(v, bool):
                raise ApiError(400, "INVALID_ISSUE_WATCH", f"issue_watch.{k}: true or false")
        elif isinstance(d, int):
            lo, hi = (1, MAX_PER_HOUR) if k == "per_hour" else (0, MAX_DAYS)
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ApiError(400, "INVALID_ISSUE_WATCH", f"issue_watch.{k}: a whole number from {lo} to {hi}")
        else:
            good = _good_list(k, v)
            if good is None:
                what = "owner/name repositories" if k in REPO_LISTS else "texts of at most 100 characters (no quotes)"
                raise ApiError(400, "INVALID_ISSUE_WATCH", f"issue_watch.{k}: a list of at most {MAX_LIST} {what}")
            v = good
        out[k] = v
    return out


def _conf(ctx: Any) -> dict[str, Any]:
    return settings((kv_get(ctx, "github_hub_prefs", {}) or {}).get("issue_watch"))


def scanning_allowed(ctx: Any) -> bool:
    return bool(ctx.extra.get("gh_issue_watch", "gh_graphql" not in ctx.extra))


def analysis_allowed(ctx: Any) -> Any:
    """Whether automatic analyses run on this server: always with the real gh; with a fake one (tests) only when asked."""
    return ctx.extra.get("gh_issue_analysis", "gh_graphql" not in ctx.extra)


def _signature(conf: dict[str, Any]) -> str:
    """What the list depends on: changed, the list is searched again at once."""
    keys = ("repos", "xpu_repos", "xpu_labels", "xpu_keywords", "related_keywords", "rfc_labels", "match_body")
    return hashlib.sha256(json.dumps([conf[k] for k in keys]).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------- matching

def keyword_re(words: list[str]) -> re.Pattern[str] | None:
    """Any of the words, case-insensitive, as a whole word (an "_" or "." next to it separates: torch.xpu, xpu_ops;
    a plural "s" counts) — the words of a keyword of several apart by spaces, "-" or "_"."""
    alts = [r"[\s_-]+".join(re.escape(w) for w in kw.split()) for kw in words if kw.split()]
    if not alts:
        return None
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(alts) + r")s?(?![a-z0-9])", re.I)


_ENV_MARKERS = re.compile(r"collecting environment information|pytorch version\s*:|is (cuda|xpu) available|"
                          r"versions of relevant libraries|xpu used to build pytorch", re.I)
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$", re.M | re.S)
_DETAILS = re.compile(r"<details\b.*?</details\s*>", re.I | re.S)
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s")
_ENV_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(versions?|environment|env|(environment|system|version)\s+info(rmation)?|collect_env\S*)"
                          r"\s*:?\s*$", re.I)
_NOISE_LINE = re.compile(r"^\s*(\[(pip3?|conda)\]|is xpu available\b|xpu used to build pytorch\b|collecting environment information)", re.I)


def strip_noise(body: str) -> str:
    """A description without the environment report of PyTorch's bug template (see the module's doc)."""
    text = _FENCE.sub(lambda m: "" if _ENV_MARKERS.search(m.group(0)) else m.group(0), body or "")
    text = _DETAILS.sub(lambda m: "" if _ENV_MARKERS.search(m.group(0)) else m.group(0), text)
    out: list[str] = []
    skip = 0  # inside an environment section: its heading's level
    for line in text.splitlines():
        h = _HEADING.match(line)
        if h:
            level = len(h.group(1))
            if skip and level <= skip:
                skip = 0
            if not skip and _ENV_HEADING.match(line):
                skip = level
                continue
        if skip or _NOISE_LINE.match(line):
            continue
        out.append(line)
    return "\n".join(out)


_RFC = re.compile(r"(?<![a-z0-9])rfcs?(?![a-z0-9])", re.I)


def _found(rx: re.Pattern[str] | None, text: str) -> list[str]:
    if rx is None or not text:
        return []
    seen: list[str] = []
    for m in rx.finditer(text):
        w = " ".join(re.split(r"[\s_-]+", m.group(0).lower()))
        if w not in seen:
            seen.append(w)
    return seen


def classify(node: dict[str, Any], conf: dict[str, Any], login: str, hits: set[str], any_issue: bool = False) -> dict[str, Any] | None:
    """An issue as listed (without its description), or None when it is not one to look at. hits: why searches found
    it ("mention", "assigned", ...). any_issue (a search of your own): never None, such an issue has no `why`."""
    repo = (node.get("repository") or {}).get("nameWithOwner") or ""
    labels = [{"name": x["name"], "color": x.get("color")} for x in (node.get("labels") or {}).get("nodes") or [] if x and x.get("name")]
    names = {x["name"].lower() for x in labels}
    title = node.get("title") or ""
    body = strip_noise(node.get("body") or "") if conf["match_body"] else ""
    xre, rre = keyword_re(conf["xpu_keywords"]), keyword_re(conf["related_keywords"])
    why: list[str] = []
    xpu_labels = [lb for lb in conf["xpu_labels"] if lb.lower() in names]
    if xpu_labels:
        why.append(f"label {xpu_labels[0]}")
    if repo.lower() in {r.lower() for r in conf["xpu_repos"]}:
        why.append(f"an issue of {repo}")
    in_title = _found(xre, title)
    in_body = [] if in_title else _found(xre, body)
    if in_title:
        why.append(f"“{in_title[0]}” in the title")
    elif in_body:
        why.append(f"“{in_body[0]}” in the description")
    xpu = bool(why)
    assignees = [x["login"] for x in (node.get("assignees") or {}).get("nodes") or [] if x and x.get("login")]
    assigned = login.lower() in {a.lower() for a in assignees}
    mentioned = "mention" in hits
    rfc = bool(_RFC.search(title)) or bool(names & {lb.lower() for lb in conf["rfc_labels"]})
    related = [] if xpu else [w for w in _found(rre, title) + _found(rre, body)]
    related = list(dict.fromkeys(related))
    if not xpu:
        if related and (rfc or assigned or mentioned):
            why.append(f"{'an RFC' if rfc else 'assigned to you' if assigned else 'mentions you'} about {', '.join(related[:3])}")
        elif not any_issue:
            return None  # only XPU-related issues are listed
    if xpu and assigned:
        why.append("assigned to you")
    elif xpu and mentioned:
        why.append("mentions you")
    return {
        "repo": repo, "number": node["number"], "title": title, "url": node.get("url"), "state": node.get("state") or "OPEN",
        "author": (node.get("author") or {}).get("login"), "created_at": node.get("createdAt"), "updated_at": node.get("updatedAt"),
        "labels": labels, "assignees": assignees, "comments": (node.get("comments") or {}).get("totalCount", 0),
        "kind": "rfc" if rfc else "issue", "xpu": xpu, "related": related, "keywords": in_title or in_body,
        "assigned": assigned, "mentioned": mentioned, "why": why,
    }


# ---------------------------------------------------------------------- searching

SEARCH_QUERY = """query IssueWatch($q: String!, $n: Int!, $after: String) {
  search(query: $q, type: ISSUE, first: $n, after: $after) {
    issueCount pageInfo { hasNextPage endCursor }
    nodes { __typename ... on Issue { number title url state body createdAt updatedAt author { login } repository { nameWithOwner }
      labels(first: 20) { nodes { name color } } assignees(first: 10) { nodes { login } } comments { totalCount } } }
  }
}"""


def _q(text: str) -> str:
    return f'"{text}"' if re.search(r"[\s:]", text) else text


def queries(conf: dict[str, Any], repo: str, login: str) -> list[tuple[str, str]]:
    """(why, query) of the searches for one repository."""
    base = f"repo:{repo} is:issue is:open"
    if repo.lower() in {r.lower() for r in conf["xpu_repos"]}:
        return [("repo", base)]  # every issue: the rest are matched on these
    where = "in:title,body" if conf["match_body"] else "in:title"
    out = [("label", f"{base} label:{_q(lb)}") for lb in conf["xpu_labels"]]
    out += [("keyword", f"{base} {_q(kw)} {where}") for kw in conf["xpu_keywords"]]
    out += [("rfc", f"{base} RFC in:title")] + [("rfc", f"{base} label:{_q(lb)}") for lb in conf["rfc_labels"]]
    out += [("mention", f"{base} mentions:{login}"), ("assigned", f"{base} assignee:{login}")]
    return out


def search(graphql: Callable[[str, dict], dict], q: str, limit: int = MAX_PER_QUERY) -> tuple[list[dict[str, Any]], int]:
    """The issues one search finds (at most `limit`) and how many it found in all."""
    out: list[dict[str, Any]] = []
    after: str | None = None
    total = 0
    while len(out) < limit:
        d = graphql(SEARCH_QUERY, {"q": q, "n": min(PAGE, limit - len(out)), "after": after})
        s = d.get("search") or {}
        total = s.get("issueCount", 0) or 0
        out += [n for n in s.get("nodes") or [] if n and n.get("number") and n.get("__typename", "Issue") == "Issue"]
        pi = s.get("pageInfo") or {}
        if not pi.get("hasNextPage") or not pi.get("endCursor"):
            break
        after = pi["endCursor"]
    return out, total


def fetch(graphql: Callable[[str, dict], dict], login: str, conf: dict[str, Any],
          previous: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The issues of every repository (a repository whose search failed keeps the issues found before) and the
    problems."""
    items: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    for repo in conf["repos"]:
        nodes: dict[str, dict[str, Any]] = {}
        hits: dict[str, set[str]] = {}
        capped: list[str] = []
        try:
            for why, q in queries(conf, repo, login):
                found, total = search(graphql, q)
                if total > len(found):
                    capped.append(f"{why} search: {len(found)} of {total}")
                for n in found:
                    k = issue_key((n.get("repository") or {}).get("nameWithOwner") or repo, n["number"])
                    nodes[k] = n
                    hits.setdefault(k, set()).add(why)
        except Exception as exc:  # noqa: BLE001 - shown with the list; tried again at the next refresh
            msg = str(getattr(exc, "message", None) or exc)[:300]
            log.info("issues of %s: %s", repo, msg)
            problems.append({"repo": repo, "error": msg})
            items += [i for i in previous if i["repo"].lower() == repo.lower()]
            continue
        if capped:
            problems.append({"repo": repo, "capped": capped})
        for k, n in nodes.items():
            it = classify(n, conf, login, hits[k])
            if it:
                items.append(it)
    return items, problems


def load(ctx: Any, owner: str) -> dict[str, Any]:
    hit = _mem.get(owner.lower())
    if hit is None:
        hit = kv_get(ctx, state_key(owner), {}) or {}
        _mem[owner.lower()] = hit
    return hit


def refresh_soon(ctx: Any, graphql: Callable[[str, dict], dict], owner: str, force: bool = False) -> bool:
    """Search the issues again in the background when the list is older than REFRESH_SECONDS, its settings changed,
    or `force`; then queue the automatic analyses. → whether a refresh runs."""
    if not scanning_allowed(ctx):
        return False
    conf = _conf(ctx)
    if not conf["enabled"]:
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    key = owner.lower()
    t = _tasks.get(key)
    if t is not None and not t.done():
        return True
    st = load(ctx, owner)
    sig = _signature(conf)
    age = time.time() - (st.get("checked") or 0)
    if st.get("sig") == sig and age < (FORCE_SECONDS if force else REFRESH_SECONDS):
        return False

    async def run() -> None:
        from . import gh_limits

        cur = load(ctx, owner)
        previous = cur.get("items") or [] if cur.get("sig") == sig else []
        try:
            items, problems = await asyncio.to_thread(gh_limits.in_priority, gh_limits.BACKGROUND, False, "issue-watch",
                                                      fetch, graphql, owner, conf, previous)
            data = {"sig": sig, "checked": time.time(), "at": time.time(), "items": items, "problems": problems, "error": None,
                    "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        except Exception as exc:  # noqa: BLE001 - shown with the list
            log.warning("issues for %s: %s", owner, exc)
            data = {**cur, "checked": time.time(), "error": str(getattr(exc, "message", None) or exc)[:300]}
        _mem[key] = data
        try:
            kv_put(ctx, state_key(owner), data)
        except Exception:  # noqa: BLE001 (the list in memory is what counts)
            log.warning("issues for %s: could not save the list", owner, exc_info=True)
        log.info("issues for %s: %d listed", owner, len(data.get("items") or []))
        try:
            run_pass(ctx, owner)
        except Exception:  # noqa: BLE001 (the list is what counts)
            log.exception("automatic issue analyses for %s", owner)

    _tasks[key] = loop.create_task(run())
    return True


def refreshing(owner: str) -> bool:
    t = _tasks.get(owner.lower())
    return t is not None and not t.done()


# ---------------------------------------------------------------------- levels and the list as shown

def level_of(it: dict[str, Any], prefs: dict[str, Any]) -> dict[str, Any]:
    """The issue with its level (github_hub.with_level), the default depending on what the issue is."""
    from .github_hub import with_level

    ids = [lv["id"] for lv in prefs["priority_levels"]]
    d = ids.index(prefs["priority_default"]) if prefs.get("priority_default") in ids else len(ids) // 2
    if it.get("xpu") and it.get("kind") == "issue":
        base, what = ids[max(0, d - 1)], "XPU issues"
    elif it.get("xpu") or it.get("assigned") or it.get("mentioned"):
        base, what = ids[d], "XPU RFCs" if it.get("xpu") else "related issues of yours"
    else:
        base, what = ids[min(len(ids) - 1, d + 1)], "related RFCs"
    out = with_level(it, {**prefs, "priority_default": base}, None)
    out["priority"] = out["level_rank"] < d
    out["level_reasons"] = [f"default level for {what}" if r == "default level" else r for r in out["level_reasons"]]
    return out


def view(ctx: Any, owner: str, prefs: dict[str, Any]) -> dict[str, Any]:
    """For Reviews: the issues (most urgent first; hidden ones apart), with their analyses, and how the list is."""
    conf = prefs.get("issue_watch") or settings(None)
    st = load(ctx, owner)
    base = {"enabled": conf["enabled"], "refreshing": refreshing(owner), "fetched_at": st.get("fetched_at"),
            "error": st.get("error"), "problems": st.get("problems") or [], "auto": status(ctx, owner, conf)}
    if not conf["enabled"]:
        return {**base, "items": [], "hidden": []}
    states = analysis_states(ctx)
    hid = prefs.get("hidden_prs") or {}
    items: list[dict[str, Any]] = []
    hidden: list[dict[str, Any]] = []
    for it in st.get("items") or []:
        k = issue_key(it["repo"], it["number"])
        if k in hid:
            hidden.append({"repo": it["repo"], "number": it["number"], "title": it["title"], "kind": it.get("kind")})
            continue
        items.append({**level_of(it, prefs), "analysis": states.get(k)})
    items.sort(key=lambda i: i.get("updated_at") or "", reverse=True)
    items.sort(key=lambda i: (i["level_rank"], not i.get("xpu")))
    return {**base, "items": items, "hidden": hidden}


def kind_of(ctx: Any, owner: str, key: str) -> str:
    return next((i.get("kind") or "issue" for i in load(ctx, owner).get("items") or [] if issue_key(i["repo"], i["number"]) == key.lower()), "issue")


def question(kind: str) -> str:
    return RFC_QUESTION if kind == "rfc" else ROOT_CAUSE_QUESTION


# ---------------------------------------------------------------------- analyses

def register_analysis(ctx: Any, key: str, *, job_id: str, thread_id: str, workspace_id: str, doc_path: str, auto: bool,
                      updated_at: str | None) -> None:
    """Called when an analysis starts (batch_review.start_review): the issue's latest analysis."""
    recs = dict(kv_get(ctx, ANALYSIS_KEY, {}) or {})
    recs.pop(key.lower(), None)
    recs[key.lower()] = {"job_id": job_id, "thread_id": thread_id, "workspace_id": workspace_id, "doc_path": doc_path, "auto": auto,
                         "issue_updated_at": updated_at, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    kv_put(ctx, ANALYSIS_KEY, dict(list(recs.items())[-RECORDS_MAX:]))


def analysis_states(ctx: Any) -> dict[str, dict[str, Any]]:
    """"owner/repo#n" → its analysis: {state: queued | preparing | running | done | failed, ...} (the queue's state
    first, else the latest analysis's job)."""
    from . import batch_review
    from .models import Job

    recs: dict[str, dict[str, Any]] = kv_get(ctx, ANALYSIS_KEY, {}) or {}
    from .review_agents import config_of

    jobs: dict[str, tuple[str, str | None, dict[str, Any] | None]] = {}
    ids = [r["job_id"] for r in recs.values() if isinstance(r, dict) and r.get("job_id")]
    if ids:
        with ctx.db.read() as s:
            for i in range(0, len(ids), 500):
                for j in s.query(Job).filter(Job.id.in_(ids[i:i + 500])):
                    jobs[j.id] = (j.status, j.error_message, config_of(j.context_json))
    out: dict[str, dict[str, Any]] = {}
    for k, r in recs.items():
        if not isinstance(r, dict):
            continue
        st, err, cfg = jobs.get(r.get("job_id") or "", ("failed", "its run is gone", None))
        state = "done" if st == "completed" else "failed" if st in ("failed", "cancelled", "interrupted") else "running"
        out[k] = {**r, "state": state, "agent_config": cfg, **({"error": err} if state == "failed" and err else {})}
    bs = batch_review.status()
    for k, cfg in (bs.get("agent_configs") or {}).items():  # chosen for an analysis that has not started its run yet
        if k in (bs.get("issues") or {}) and (k in bs["queued"] or k in bs["running"]):
            out[k] = {**(out.get(k) or {}), "agent_action": cfg}
    for k in bs.get("issues") or {}:
        if k in bs["running"]:
            out[k] = {**(out.get(k) or {}), "state": "preparing" if bs["running"][k] == "preparing" else "running", "auto": k in bs["auto"]}
        elif k in bs["queued"]:
            out[k] = {**(out.get(k) or {}), "state": "queued", "auto": k in bs["auto"]}
        elif k in bs["failed"]:
            out[k] = {**(out.get(k) or {}), "state": "failed", "error": bs["failed"][k].get("error")}
    return out


def analysis_state(ctx: Any, key: str) -> dict[str, Any] | None:
    return analysis_states(ctx).get(key.lower())


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _days_ago(iso: str | None) -> float:
    from datetime import datetime, timezone

    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return 1e9
    return (datetime.now(timezone.utc) - t).total_seconds() / 86400


def run_pass(ctx: Any, owner: str) -> list[str]:
    """Queue the automatic root-cause analyses the list calls for; → the issues queued."""
    from . import batch_review
    from .auto_review import default_wiki
    from .github_hub import load_prefs

    gate = analysis_allowed(ctx)
    if not gate:
        return []
    prefs = load_prefs(ctx)
    conf = prefs["issue_watch"]
    if not conf["enabled"] or not conf["auto_analyze"]:
        return []
    items = [i for i in view(ctx, owner, prefs)["items"] if i["kind"] == "issue" and i["xpu"]]
    if not isinstance(gate, bool):
        items = [i for i in items if issue_key(i["repo"], i["number"]) in gate]
    st = kv_get(ctx, auto_key(owner), {}) or {}
    now = time.time()
    started = [t for t in st.get("started") or [] if now - t < HOUR]
    done: dict[str, Any] = st.get("done") or {}
    skipped = {"old": 0, "busy": 0, "limit": 0, "no_wiki": 0}
    cands = []
    for i in items:
        k = issue_key(i["repo"], i["number"])
        if k in done or i.get("analysis"):
            continue  # analysed (or queued) already, by itself or by you
        if conf["auto_days"] and _days_ago(i.get("updated_at")) > conf["auto_days"]:
            skipped["old"] += 1
            continue
        cands.append(i)
    room = max(0, conf["per_hour"] - len(started))
    skipped["limit"] = max(0, len(cands) - room)
    cands = cands[:room]  # (the list is most urgent first)
    wiki = default_wiki(ctx) if cands else None
    if cands and not wiki:
        skipped["no_wiki"], cands = len(cands), []
    queued: list[str] = []
    for i in cands:
        k = issue_key(i["repo"], i["number"])
        o, r = i["repo"].split("/")
        if batch_review.add(o, r, i["number"], question=question("issue"), workspace_id=wiki, login=owner, active={}, auto="issue", kind="issue"):
            skipped["busy"] += 1
            continue
        queued.append(k)
        done.pop(k, None)
        done[k] = {"at": _now_iso(), "updated_at": i.get("updated_at")}
        started.append(now)
    log_ = (st.get("log") or []) + [{"issue": k, "at": _now_iso()} for k in queued]
    kv_put(ctx, auto_key(owner), {"done": dict(list(done.items())[-DONE_MAX:]), "started": started, "log": log_[-LOG_MAX:],
                                  "last": {"at": _now_iso(), "queued": queued, "skipped": {k: v for k, v in skipped.items() if v}}})
    if queued:
        log.info("automatic issue analyses for %s: queued %s", owner, ", ".join(queued))
        batch_review.start_workers(ctx)
    return queued


def status(ctx: Any, owner: str, conf: dict[str, Any] | None = None) -> dict[str, Any]:
    """For Reviews ⚙: the latest pass, the analyses started recently, how many more may start this hour."""
    conf = conf or _conf(ctx)
    st = kv_get(ctx, auto_key(owner), {}) or {}
    now = time.time()
    used = sum(1 for t in st.get("started") or [] if now - t < HOUR)
    from .auto_review import default_wiki
    from .review_agents import per_wiki, safe_resolve

    wiki = default_wiki(ctx)
    return {"active": bool(analysis_allowed(ctx)) and conf["enabled"] and conf["auto_analyze"], "last": st.get("last"),
            "recent": list(reversed(st.get("log") or []))[:10], "started_last_hour": used, "room": max(0, conf["per_hour"] - used),
            # what automatic analyses run with: the root-cause preferences of the wiki each one runs in
            "agent_config": safe_resolve(ctx, "root_cause", project=wiki), "agent_scopes": per_wiki(ctx, "root_cause", wiki)}
