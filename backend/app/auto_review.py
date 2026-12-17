"""Automatic agent reviews (Reviews ⚙ → Auto review; on by default).

After each refresh of the review list (also the first one after a restart), PRs of the list get the agent's review by
themselves — the same review as the PR tab's **Agent review** button, through batch_review's queue (so automatic and
selected reviews share its CONCURRENCY slots):
- a PR you have not reviewed or commented on yet (todo) that the agent never reviewed;
- a PR you reviewed / commented on with new commits since (since_mine "new commits"), at a head the agent has not
  reviewed yet (the question asks it to focus on what changed since the head it reviewed last).
Candidates are the PRs of your list (review requests, mentions, code-owned; not watched repositories, cc'd-by-bot,
hidden, deferred or your own PRs). Skipped: closed / merged PRs, drafts (unless `drafts`), PRs waiting for the author
to fix Copilot's must-fix comments (unless `copilot_blocked`), PRs the agent is reviewing or that wait in the queue,
and all of them when no wiki can be chosen. At most `per_hour` reviews start per hour (the most urgent level first).

Each head is queued at most once: kv github_auto_review:<owner> keeps the head queued per PR (with the heads in the
agent_review:<repo>#<n> runs, which also count reviews you started), the start times of the last hour, the latest
pass (what it queued and skipped) and a short log. A review that fails is not retried for that head (select the PR
to retry by hand).

The server's tests have no real agent reviews to spare: with a fake GitHub (ctx.extra["gh_graphql"]) it runs only
when ctx.extra["gh_auto_review"] says so (True, or the PR keys it may review).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from .errors import ApiError
from .kv import kv_get, kv_put

log = logging.getLogger("waw.auto_review")

DEFAULTS: dict[str, Any] = {"enabled": True, "drafts": True, "copilot_blocked": False, "per_hour": 6}
MAX_PER_HOUR = 60
HOUR = 3600.0
LOG_MAX = 30      # entries of the log of reviews started
HEADS_MAX = 2000  # PRs whose queued head is kept
SKIP_REASONS = ("closed", "draft", "copilot", "busy", "limit", "no_wiki")


def state_key(owner: str) -> str:
    return f"github_auto_review:{owner.lower()}"


def settings(raw: Any) -> dict[str, Any]:
    """The stored settings with the defaults filled in (values of the wrong type are the default)."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    for k, v in DEFAULTS.items():
        x = raw.get(k)
        if isinstance(v, bool) and isinstance(x, bool):
            out[k] = x
        elif k == "per_hour" and isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= MAX_PER_HOUR:
            out[k] = x
    return out


def clean(change: Any, current: Any = None) -> dict[str, Any]:
    """Validate a change of the settings (any of their keys) and apply it to the current ones."""
    if not isinstance(change, dict):
        raise ApiError(400, "INVALID_AUTO_REVIEW", "auto_review: an object")
    out = settings(current)
    for k, v in change.items():
        if k not in DEFAULTS:
            raise ApiError(400, "INVALID_AUTO_REVIEW", f"auto_review: unknown setting {k!r}")
        if k == "per_hour":
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_PER_HOUR:
                raise ApiError(400, "INVALID_AUTO_REVIEW", f"auto_review.per_hour: a whole number from 1 to {MAX_PER_HOUR}")
        elif not isinstance(v, bool):
            raise ApiError(400, "INVALID_AUTO_REVIEW", f"auto_review.{k}: true or false")
        out[k] = v
    return out


def allowed(ctx: Any) -> Any:
    """Whether automatic reviews run on this server: always with the real gh; with a fake one (tests) only when asked."""
    return ctx.extra.get("gh_auto_review", "gh_graphql" not in ctx.extra)


def _key(p: dict[str, Any]) -> str:
    return f"{p['repo']}#{p['number']}".lower()


def agent_heads(ctx: Any) -> dict[str, list[str | None]]:
    """"owner/repo#n" → the heads the agent's reviews of it were asked for, oldest first (None: not known)."""
    import json

    from .models import KvSetting

    out: dict[str, list[str | None]] = {}
    with ctx.db.read() as s:
        for row in s.query(KvSetting).filter(KvSetting.key.like("agent_review:%")):
            try:
                runs = json.loads(row.value) or []
            except ValueError:
                continue
            if runs:
                out[row.key.removeprefix("agent_review:")] = [r.get("target_commit") for r in runs if isinstance(r, dict)]
    return out


def pick(items: list[dict[str, Any]], conf: dict[str, Any], *, owner: str, reviewed: dict[str, list[str | None]],
         queued_heads: dict[str, dict[str, Any]], busy: set[str], room: int) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """The PRs to review now (most urgent first, at most `room`) and how many were skipped, by reason."""
    skipped = dict.fromkeys(SKIP_REASONS, 0)
    out: list[dict[str, Any]] = []
    for p in items:
        key = _key(p)
        if (p.get("author") or "").lower() == owner.lower():
            continue
        heads = reviewed.get(key) or []
        mine = queued_heads.get(key) or {}
        head = p.get("head_sha")
        if (p.get("my_activity") or "todo") == "todo":
            if heads or mine:
                continue  # the agent reviewed it (or it was queued) already
            kind, since = "new", None
        else:
            if "new commits" not in (p.get("since_mine") or []) or not head or head in heads or mine.get("head") == head:
                continue
            kind = "changed"
            since = next((h for h in reversed(heads) if h), None) or mine.get("head")
        if (p.get("state") or "OPEN") != "OPEN":
            skipped["closed"] += 1
        elif p.get("draft") and not conf["drafts"]:
            skipped["draft"] += 1
        elif p.get("copilot_blocked") and not conf["copilot_blocked"]:
            skipped["copilot"] += 1
        elif key in busy:
            skipped["busy"] += 1
        else:
            out.append({"pr": key, "repo": p["repo"], "number": p["number"], "head": head, "kind": kind, "since": since,
                        "rank": p.get("level_rank", 99), "updated_at": p.get("updated_at") or ""})
    out.sort(key=lambda c: c["updated_at"], reverse=True)
    out.sort(key=lambda c: c["rank"])
    skipped["limit"] = max(0, len(out) - max(0, room))
    return out[:max(0, room)], skipped


def default_wiki(ctx: Any) -> str | None:
    """The wiki for a repository without one: the one most repositories use for their PRs, else the first open one."""
    from collections import Counter

    from .models import GithubRepoWiki

    reg = ctx.workspaces
    if reg is None or not reg.runtimes:
        return None
    with ctx.db.read() as s:
        used = Counter(w for (w,) in s.query(GithubRepoWiki.workspace_id) if w in reg.runtimes)
    if used:
        return used.most_common(1)[0][0]
    return reg.order[0] if getattr(reg, "order", None) and reg.order[0] in reg.runtimes else next(iter(reg.runtimes))


def question(c: dict[str, Any]) -> str:
    from .batch_review import DEFAULT_QUESTION

    if c["kind"] == "changed" and c.get("since"):
        return (f"{DEFAULT_QUESTION} The pull request changed since the agent's last review (at {c['since'][:12]}); "
                f"focus on what changed since that commit.")
    return DEFAULT_QUESTION


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run_pass(ctx: Any, owner: str, raw: dict[str, Any] | None) -> list[str]:
    """Queue the automatic reviews the review list `raw` (as fetched) calls for; → the PRs queued. Synchronous between
    reading what is queued and queuing, so two passes cannot queue the same PR."""
    from . import batch_review
    from .github_hub import agent_review_states, load_prefs, review_queue_data

    gate = allowed(ctx)
    if not gate or not raw:
        return []
    prefs = load_prefs(ctx)
    conf = prefs["auto_review"]
    if not conf["enabled"]:
        return []
    items = review_queue_data(ctx, raw, prefs)["items"]
    if not isinstance(gate, bool):
        items = [p for p in items if _key(p) in gate]
    st = kv_get(ctx, state_key(owner), {}) or {}
    now = time.time()
    started = [t for t in st.get("started") or [] if now - t < HOUR]
    heads: dict[str, dict[str, Any]] = st.get("heads") or {}
    bs = batch_review.status()
    busy = {k for k, v in agent_review_states(ctx).items() if v.get("state") == "running"} | set(bs["queued"]) | set(bs["running"])
    cands, skipped = pick(items, conf, owner=owner, reviewed=agent_heads(ctx), queued_heads=heads, busy=busy,
                          room=conf["per_hour"] - len(started))
    wiki = default_wiki(ctx) if cands else None
    if cands and not wiki:
        skipped["no_wiki"], cands = len(cands), []
    queued: list[dict[str, Any]] = []
    for c in cands:
        o, r = c["repo"].split("/")
        why = batch_review.add(o, r, c["number"], question=question(c), workspace_id=wiki, login=owner, active={}, auto=c["kind"])
        if why:
            skipped["busy"] += 1
            continue
        queued.append(c)
        heads.pop(c["pr"], None)
        heads[c["pr"]] = {"head": c["head"], "at": _now_iso(), "kind": c["kind"]}
        started.append(now)
    log_ = (st.get("log") or []) + [{"pr": c["pr"], "head": c["head"], "kind": c["kind"], "at": _now_iso()} for c in queued]
    kv_put(ctx, state_key(owner), {
        "heads": dict(list(heads.items())[-HEADS_MAX:]), "started": started, "log": log_[-LOG_MAX:],
        "last": {"at": _now_iso(), "queued": [c["pr"] for c in queued], "skipped": {k: v for k, v in skipped.items() if v}}})
    if queued:
        log.info("automatic agent reviews for %s: queued %s", owner, ", ".join(c["pr"] for c in queued))
        batch_review.start_workers(ctx)
    return [c["pr"] for c in queued]


def status(ctx: Any, owner: str) -> dict[str, Any]:
    """For Reviews ⚙: the latest pass, the reviews started recently, how many more may start this hour."""
    st = kv_get(ctx, state_key(owner), {}) or {}
    now = time.time()
    conf = settings((kv_get(ctx, "github_hub_prefs", {}) or {}).get("auto_review"))
    used = sum(1 for t in st.get("started") or [] if now - t < HOUR)
    from .review_agents import per_wiki, safe_resolve

    return {"active": bool(allowed(ctx)) and conf["enabled"], "last": st.get("last"), "recent": list(reversed(st.get("log") or []))[:10],
            "started_last_hour": used, "room": max(0, conf["per_hour"] - used),
            # what automatic reviews run with: the review preferences of the wiki each one runs in
            "agent_config": safe_resolve(ctx, "review", project=default_wiki(ctx)), "agent_scopes": per_wiki(ctx, "review", default_wiki(ctx))}
