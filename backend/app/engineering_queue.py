"""Engineering: the work queue behind /engineering (docs/ENGINEERING_QUEUE.md).

Repositories (`engineering_repos`) hold a GitHub backlog (synced in full and reconciled) and tasks of the owner's
own; each item (`engineering_items`) goes backlog → queued → running → verified → review → merged, or failed / held /
closed. Runs are Agent Force missions (`engineering_force`), pull requests are GitHub's (`engineering_github`); both
adapters are imported when used, so this module works (and reports their absence) without them.

Safety rules kept here, whatever the adapters do:
- an attempt's identity (`attempt`, `run_key` = `<item id>:<attempt>`) is stored before the mission is launched; a
  launch the server lost (restart) is sent again with the same run_key, never as a new attempt;
- attempts are counted across retries and revisions and bounded by the repository's `max_attempts`;
- an item with work that has not landed holds its conflict keys until its pull request is merged or abandoned;
- a remote action (publish, merge) records its intent first; one interrupted by a restart is never repeated
  automatically; automation re-reads the repository's mode and pause right before every action;
- automatic revisions skip feedback already revised for (by event and revision).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import importlib
import json
import logging
import re
import uuid
from pathlib import Path
from typing import Any, Callable

from . import engineering_usage
from .errors import ApiError
from .models import EngineeringItem as Item
from .models import EngineeringRepo as Repo

log = logging.getLogger("waw.engineering")

MODES = ("manual", "assisted", "development", "maintenance", "automatic")
# what the scheduler may do on its own in each mode (queued items always run; the owner's actions are never limited)
CAPS: dict[str, frozenset[str]] = {
    "manual": frozenset(),
    "assisted": frozenset({"refresh"}),
    "development": frozenset({"refresh", "publish", "republish"}),
    "maintenance": frozenset({"refresh", "retry", "queue", "publish", "republish", "revise"}),
    "automatic": frozenset({"refresh", "retry", "queue", "publish", "republish", "revise", "merge"}),
}
PRIORITIES = ("high", "medium", "low")
STATUSES = ("backlog", "queued", "running", "failed", "verified", "review", "merged", "closed", "held")
DONE = ("merged", "closed")
PR_STATES = ("draft", "open", "merged", "closed", "conflict")
CI_STATES = ("pending", "passed", "failed", "unknown")

TICK = 30.0  # seconds between scheduler passes
INSPECT_SECONDS = 5.0
SYNC_SECONDS = 1800.0  # a repository with auto_sync is synced this often
REFRESH_SECONDS = 300.0  # an open pull request is checked this often (modes with automatic refresh)
CALL_TIMEOUT = 300.0  # one adapter call
TEAMS_TIMEOUT = 20.0
MAX_CONCURRENCY = 16
MAX_ATTEMPTS = 20
MAX_KEYS = 20
PASS_LIMIT = 16
READ_TIMEOUT = 60
# The code is the client contract. Only adapter diagnostics and ordinary progress are free text.
REASONS = {
    'owner_hold': 'Held by you',
    'abandoned': 'Abandoned; queue to start over',
    'issue_closed': 'Closed on GitHub',
    'dispatch_closed': 'Issue closed during dispatch; reopen the issue on GitHub and sync',
    'issue_unavailable': 'Issue is closed, locked or unavailable here; reopen the issue on GitHub and sync, or restore access in this repository',
    'issue_read_failed': 'Held: could not confirm the issue on GitHub: {}',
    'issue_labels': 'Issue labels no longer match automatic selection; queue it yourself to override the label filter',
    'selection_changed': 'Automatic selection changed; queue it yourself to override the label filter',
    'authority_changed': 'Automatic launch no longer authorized; queue it yourself',
    'settings_changed': 'Assignment settings changed; review the repository and queue again',
    'blocked': 'Assignment blocked before launch; check capacity and dependencies, then queue again',
    'dependency': 'Waiting for {}',
    'conflict': 'Waiting: {} shares {} and has not landed',
    'budget': '{}',
    'attempts_exhausted': 'All {} attempts are used: raise Max attempts to try again',
    'team_unavailable': '{}',
    'base_fetch_failed': 'Cannot fetch remote base {}: {}',
    'launch_timeout': 'Launch timed out; checking the same attempt again next pass',
    'launch_failed': 'Launch failed: {}',
    'launch_released': 'Launch released after Studio confirmed no mission; retry to continue',
    'attempt_unknown': 'Cannot establish the launch attempt; repair the reservation before checking Studio',
    'studio_unavailable': 'Cannot confirm launch in Studio: {}',
    'recovery_blocked': 'Launch recovery blocked; inspect Studio and release the missing mission',
    'replay_failed': 'Launch recovery blocked; inspect Studio and refresh: {}',
    'snapshot_missing': 'Launch recovery blocked: frozen input unavailable; inspect Studio',
    'mission_read_failed': 'Could not check the mission: {}',
    'mission_failed': '{}',
    'base_unverified': 'Mission did not verify the pinned remote base',
    'feedback_oversized': 'Feedback {} exceeds the revision budget; review {} and revise manually',
    'feedback_withdrawn': 'No new feedback remains; revision cancelled',
    'feedback_changed': 'Selected feedback changed before launch; refresh and release to reconsider the revision',
    'feedback_exhausted': 'Feedback waits: all {} attempts are used',
    'revision_changed': 'The pull request no longer matches the selected revision; refresh before queueing again',
    'revision_read_failed': 'Cannot confirm the pull request: {}',
    'finished_read_failed': 'Cannot confirm pull request after revision: {}; refresh before release',
    'pr_read_failed': 'Could not check the pull request: {}',
    'base_unknown': 'Verified base unknown; queue it again for fresh verification',
    'target_changed': 'PR targets {}; verified for {}. Restore the base and refresh',
    'head_unverified': 'Verified commit, published commit and PR head must match; refresh before continuing',
    'head_changed': 'GitHub does not confirm the published commit as the pull request head; check the branch',
    'pr_closed': 'The pull request was closed without merging; reopen and refresh or abandon it',
    'closed_head_changed': 'PR #{} closed without merging; head {} differs from published {}; inspect GitHub before abandoning',
    'pr_reopened': 'Pull request reopened; release to resume',
    'pr_restored': 'Pull request matches the verified work again; release to resume',
    'merge_queued': 'Queued to merge on GitHub; awaiting confirmation',
    'merge_disputed': 'Publication unresolved at merge: expected {}, PR head {}; inspect GitHub before abandoning',
    'merge_confirmed': 'Verified merge found; release to accept the merge',
    'merge_description_changed': 'Verified merge found; the description was changed on GitHub. Release to accept the merge',
    'merge_failed': 'Merging failed: {}',
    'automatic_merge_failed': 'Merging failed: {} — held: check the pull request',
    'ready_failed': 'Marking ready failed: {}',
    'ready_confirmed': 'Ready for review; release to continue',
    'operation_unconfirmed': 'GitHub has not confirmed {}; inspect it before releasing',
    'operation_uncertain': '{} outcome unknown ({}); refresh to reconcile with GitHub',
    'github_error': '{}',
    'identity_unconfirmed': '{}',
    'confirmation_pending': 'Previous confirmation withdrawn; refresh to confirm the pull request',
    'publication_refused': '{}',
    'branch_taken': 'Branch name taken by GitHub history; queue a fresh attempt on a new branch or abandon. {}',
    'publication_pending': 'Publication unresolved; refresh or abandon before changing this item',
    'absence_unconfirmed': 'Publication unresolved; GitHub did not confirm the absence of pull requests',
    'branch_only': 'No PR found for {} (branch {}); refresh or abandon after checking GitHub',
    'publication_absent': 'No PR found for {} (branch missing); release to publish or abandon',
    'publication_found': 'PR #{} was found; release to continue, or close it on GitHub before abandoning',
    'publication_incomplete': 'Publication incomplete: expected {}, branch {}, PR head {}; inspect GitHub before release',
    'candidate_confirmation': '{}. Inspect every candidate; abandon again to detach without changing GitHub',
}


def _reason(it: Item, code: str, *args) -> None:
    it.reason_code, it.detail = code, REASONS[code].format(*args)


def _progress(it: Item, text: str) -> None:
    it.reason_code, it.detail = '', text


SLUG = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
BRANCH = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)(?!.*@\{)[A-Za-z0-9._/-]{1,200}(?<!/)(?<!\.lock)$")
HIGH = re.compile(r"(^|[^a-z0-9])(p0|p1|high|urgent|critical|blocker)([^a-z0-9]|$)")
LOW = re.compile(r"(^|[^a-z0-9])(p3|p4|low|minor|trivial)([^a-z0-9]|$)")
DEPS = re.compile(r"\b(?:depends\s+on|blocked\s+by)\s*:?\s*((?:#\d+(?:\s*(?:,|and)?\s*)?)+)", re.I)


# ---------------------------------------------------------------------- helpers

def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(v: dt.datetime | None) -> str:
    if v is None:
        return ""
    return (v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)).isoformat()


def _age(v: dt.datetime | None) -> float:
    if v is None:
        return float("inf")
    return (_now() - (v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc))).total_seconds()


def _list(raw: str | None) -> list:
    try:
        v = json.loads(raw or "[]")
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def _dump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


def _str(v: Any, limit: int = 100_000) -> str:
    return ("" if v is None else str(v))[:limit]


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def state(ctx: Any) -> dict[str, Any]:
    """Per-app exclusions and bounded repository workers."""
    st = ctx.extra.get("engineering")
    if st is None:
        st = ctx.extra['engineering'] = {'busy': set(), 'syncing': set(), 'passes': {}, 'cursor': {},
                                       'workers': asyncio.Semaphore(8), 'task': None, 'launching': set()}
    return st


def adapter(name: str) -> Any:
    """`engineering_force` or `engineering_github`, imported when used (tests put fakes in sys.modules)."""
    try:
        return importlib.import_module(f"{__package__}.engineering_{name}")
    except ImportError as exc:
        raise ApiError(503, "ENGINEERING_ADAPTER_MISSING",
                       f"the Engineering {'Agent Force' if name == 'force' else 'GitHub'} adapter is not available: {exc}") from exc


def notify(ctx: Any, repo_id: str = "", item_id: str = "") -> None:
    if ctx.events:
        ctx.events.publish("global", {"type": "engineering.changed", "repo": repo_id, "item": item_id})


def _err(exc: BaseException) -> str:
    if isinstance(exc, ApiError):
        return exc.message
    if isinstance(exc, asyncio.TimeoutError):
        return "timed out"
    return str(exc) or type(exc).__name__


async def _call(coro, timeout: float = CALL_TIMEOUT) -> Any:
    return await asyncio.wait_for(coro, timeout)


# ---------------------------------------------------------------------- public shapes

def repo_dict(r: Repo) -> dict[str, Any]:
    return {"id": r.id, "slug": r.slug, "path": r.path, "base": r.base, "project_id": r.project_id, "team_id": r.team_id,
            "setup": r.setup, "mode": r.mode, "paused": bool(r.paused), "concurrency": r.concurrency,
            "max_attempts": r.max_attempts, "token_limit": r.token_limit, "labels": _list(r.labels),
            "auto_sync": bool(r.auto_sync), "error": r.error,
            "synced_at": _iso(r.synced_at)}


def item_dict(i: Item, ctx=None) -> dict[str, Any]:
    intent = _intent(i)
    detail = i.detail
    if i.issue_closed and i.status not in DONE and i.reason_code != 'dispatch_closed':
        detail = (detail + ' · ' if detail else '') + 'Its issue was closed on GitHub'
    launching = bool(ctx and i.status == 'running' and not i.mission_id and
                     (i.id in state(ctx)['launching'] or i.id in state(ctx)['busy']))
    return {"id": i.id, "repo_id": i.repo_id, "source": i.source, "title": i.title, "body": i.body, "number": i.number,
            "url": i.url, "labels": _list(i.labels), "priority": i.priority, "depends_on": _list(i.depends_on),
            "conflicts": _list(i.conflicts), "status": i.status, "held_from": i.held_from, "detail": detail,
            "mission_id": i.mission_id, "missions": _list(i.missions), "attempt": i.attempt, "run_key": i.run_key,
            "commit": i.commit, "branch": i.branch, "base_sha": i.base_sha, "evidence": i.evidence,
            "merge_queued": bool(i.merge_queued), "pr_base": i.pr_base,
            'abandoned_prs': _list(i.abandoned_prs),
            'launching': launching,
            'reason_code': i.reason_code, 'issue_closed': bool(i.issue_closed), 'feedback_omitted': i.feedback_omitted,
            'publication_pending': _frozen(i),
            "pr_number": i.pr_number, "pr_url": i.pr_url, "pr_state": i.pr_state, "ci": i.ci, "feedback": i.feedback,
            "head_sha": i.head_sha, "published_sha": i.published_sha, "approved": bool(i.approved), "intent": intent.get("op", ""),
            "created_at": _iso(i.created_at), "updated_at": _iso(i.updated_at)}


def _intent(i: Item) -> dict[str, Any]:
    try:
        v = json.loads(i.intent) if i.intent else {}
    except ValueError:
        v = {"op": "unknown"}
    return v if isinstance(v, dict) else {"op": "unknown"}


def _op(it: Item) -> str:
    """The journal can retain publication evidence without an in-flight operation."""
    return _intent(it).get('op', '')


def _invalidate(it: Item) -> dict:
    """E: consume the previous confirmation before reading. Even a failed read supersedes it."""
    journal = _intent(it)
    previous = journal.pop('confirmation', {})
    it.intent = _dump(journal) if journal else ''
    if it.held_from == 'merged':
        it.held_from = 'review'
        _reason(it, 'confirmation_pending')
    return previous


# ---------------------------------------------------------------------- rules

def label_priority(labels: list[str]) -> str:
    low = [str(x).lower() for x in labels]
    if any(HIGH.search(x) for x in low):
        return "high"
    if any(LOW.search(x) for x in low):
        return "low"
    return "medium"


def body_dependencies(body: str) -> list[int]:
    out: list[int] = []
    for m in DEPS.finditer(body or ""):
        for n in re.findall(r"#(\d+)", m.group(1)):
            if int(n) not in out:
                out.append(int(n))
    return out


def _handled(it: Item) -> set[str]:
    return {key for m in _list(it.missions) if m.get('mission_id') or m.get('status') == 'released'
            for key in m.get('events', [])}


def _feedback_room() -> int:
    return 3000 - len(_base_instruction('f' * 64))


def _event_key(event: dict) -> str:
    identity = [event['id'], event['head'], event.get('content', event['text'].strip())]
    return hashlib.sha256(_dump(identity).encode()).hexdigest()


def _record_feedback(it: Item, res: dict) -> None:
    events = res.get('feedback_events') or []
    text = (res.get('feedback') or '').strip()
    if not events:
        if it.pr_state == 'conflict':
            text += '\nMerge the pinned base and resolve conflicts.'
        if it.ci == 'failed' and not text:
            text = 'CI checks failed on the pull request: fix them.'
        if text:
            events = [dict(id='summary', head=it.head_sha, text=text)]
    seen = _handled(it)
    pending = []
    events = sorted(events, key=lambda e: (not str(e['id']).startswith('base:'), not e.get('priority')))
    for event in events:
        key = _event_key(event)
        if key not in seen and event['text'].strip():
            pending.append(dict(id=event['id'], key=key, text=event['text'].strip()[:3001]))
            seen.add(key)
    pending.sort(key=lambda event: len(event['text']) > _feedback_room())
    it.feedback_events = _dump(pending[:128])
    # Keep standing feedback visible even when it has already gone to a worker.
    shown = []
    room = 49000
    for event in events:
        if len(shown) >= 128 or len(event['text']) > room:
            break
        shown.append(event['text'])
        room -= len(event['text']) + 2
    it.feedback_omitted = len(events) - len(shown)
    if it.feedback_omitted:
        shown.append(f"{it.feedback_omitted} feedback observations omitted; see {it.pr_url}")
    oversized = [str(e['id']) for e in pending if len(e['text']) > _feedback_room()]
    if oversized:
        shown.append(f"{len(oversized)} oversized feedback events (including {oversized[0][:120]}); see {it.pr_url}")
    it.feedback = '\n\n'.join(shown)


def _feedback_selection(it: Item) -> tuple[str, list[str]]:
    # Always reserve space for the same instruction, even before fetching the pinned SHA.
    room = _feedback_room()
    done = _handled(it)
    selected, keys = [], []
    for event in _list(it.feedback_events):
        key = event.get('key') or _event_key(event)
        text = event['text']
        if key in done or len(text) > room:
            continue
        selected.append(text)
        keys.append(key)
        room -= len(text) + 2
    return '\n\n'.join(selected), keys


def _base_instruction(base: str) -> str:
    return f'Merge the pinned base {base} into this PR head and resolve conflicts.\n'


def _revision_available(it: Item) -> bool:
    if _feedback_selection(it)[1]:
        return True
    pending = _list(it.feedback_events)
    it.status, it.queued_by = 'review', ''
    if pending:
        _hold(it, 'feedback_oversized', pending[0]['id'], it.pr_url)
    else:
        _reason(it, 'feedback_withdrawn')
    return False


def unlanded(i: Item) -> bool:
    """Work of the item that has not landed or been abandoned: it holds the item's conflict keys."""
    if i.status in DONE:
        return False
    if i.status in ('running', 'verified', 'review') or _frozen(i):
        return True
    return bool(i.branch or i.pr_number or i.commit or _op(i))


def caps(r: Repo) -> frozenset[str]:
    return frozenset() if r.paused else CAPS.get(r.mode, frozenset())


def _budget_left(i: Item, r: Repo) -> bool:
    return i.attempt < r.max_attempts


def _exhausted(i: Item, r: Repo) -> ApiError:
    return ApiError(409, "ATTEMPTS_EXHAUSTED", f"all {r.max_attempts} attempts are used ({i.attempt} made): raise the "
                    "repository's max attempts to try again", details={"attempt": i.attempt, "max_attempts": r.max_attempts})


def _blocker(s: Any, i: Item, items: list[Item]) -> tuple:
    """Reason and arguments for a waiting item; empty if it may start."""
    by_id = {x.id: x for x in items}
    waiting = [by_id[d] for d in _list(i.depends_on) if d in by_id and by_id[d].status != "merged"]
    if waiting:
        return 'dependency', ', '.join(_label(x) for x in waiting[:5])
    keys = set(_list(i.conflicts))
    if keys:
        for x in items:
            if x.id != i.id and unlanded(x):
                shared = keys & set(_list(x.conflicts))
                if shared:
                    return 'conflict', _label(x), ', '.join(sorted(shared))
    return ()


def _label(i: Item) -> str:
    return f"#{i.number}" if i.number is not None else f"“{i.title[:60]}”"


def _order(i: Item, wanted: set[str]) -> tuple:
    revision = 0 if (i.feedback and (i.branch or i.pr_number)) else 1
    match = 0 if wanted and wanted & {x.lower() for x in _list(i.labels)} else 1
    return (PRIORITIES.index(i.priority) if i.priority in PRIORITIES else 1, match, revision,
            i.number if i.number is not None else 1 << 40, _iso(i.created_at), i.id)


def _reaches(graph: dict[str, list[str]], start: str, goal: str) -> bool:
    seen: set[str] = set()
    stack = [start]
    while stack:
        n = stack.pop()
        if n == goal:
            return True
        if n in seen:
            continue
        seen.add(n)
        stack.extend(graph.get(n, ()))
    return False


# ---------------------------------------------------------------------- validation

def _labels_in(v: Any, field: str = "labels") -> list[str]:
    if not isinstance(v, list) or len(v) > 50:
        raise ApiError(400, "VALIDATION_ERROR", f"{field}: a list of at most 50 strings", location=field)
    out: list[str] = []
    for x in v:
        if not isinstance(x, str) or not x.strip() or len(x) > 100:
            raise ApiError(400, "VALIDATION_ERROR", f"{field}: each a non-empty string of at most 100 characters", location=field)
        if x.strip() not in out:
            out.append(x.strip())
    return out


def _path_in(v: Any) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ApiError(400, "VALIDATION_ERROR", "path: the repository's folder on this server", location="path")
    p = Path(v.strip()).expanduser()
    if not p.is_absolute():
        raise ApiError(400, "VALIDATION_ERROR", "path: an absolute folder", location="path")
    if not p.is_dir():
        raise ApiError(400, "PATH_NOT_FOUND", f"no folder {p}", location="path")
    if not (p / ".git").exists():
        raise ApiError(400, "NOT_A_GIT_REPOSITORY", f"{p} is not a Git checkout", location="path")
    return str(p.resolve())


def _base_in(v: Any) -> str:
    if not isinstance(v, str) or not BRANCH.match(v.strip()):
        raise ApiError(400, "VALIDATION_ERROR", "base: a branch name", location="base")
    return v.strip()


def _repo(s: Any, rid: str) -> Repo:
    r = s.get(Repo, rid)
    if r is None:
        raise ApiError(404, "NOT_FOUND", "no such repository")
    return r


def _item(s: Any, iid: str) -> Item:
    i = s.get(Item, iid)
    if i is None:
        raise ApiError(404, "NOT_FOUND", "no such item")
    return i


def _repo_items(s: Any, rid: str) -> list[Item]:
    return s.query(Item).filter(Item.repo_id == rid).all()


# ---------------------------------------------------------------------- repositories

def overview(ctx: Any) -> dict[str, Any]:
    with ctx.db.read() as s:
        repos = [repo_dict(r) for r in s.query(Repo).order_by(Repo.created_at, Repo.slug).all()]
        items = [item_dict(i, ctx) for i in s.query(Item).order_by(Item.created_at, Item.id).all()]
    return {"repos": repos, "items": items}


async def teams(app: Any) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        rows = await _call(adapter("force").teams(app), TEAMS_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - reported to the owner, the rest of the page still works
        return [], [f"Agent Force teams: {_err(exc)}"]
    out = [{"project_id": _str(t.get("project_id")), "team_id": _str(t.get("team_id")), "name": _str(t.get("name")),
            "description": _str(t.get("description")), "project_name": _str(t.get("project_name")),
            "provider": _str(t.get("provider")), "rehearsal": bool(t.get("rehearsal"))}
           for t in rows or [] if isinstance(t, dict)]
    return out, []


def create_repo(ctx: Any, slug: Any, path: Any, base: Any) -> dict[str, Any]:
    if not isinstance(slug, str) or not SLUG.match(slug.strip()):
        raise ApiError(400, "VALIDATION_ERROR", "slug: owner/name of the GitHub repository", location="slug")
    slug = slug.strip()
    path = _path_in(path)
    base = _base_in(base or "main")
    with ctx.db.write() as s:
        if s.query(Repo).filter(Repo.slug.ilike(slug)).first() is not None:
            raise ApiError(409, "REPO_EXISTS", f"{slug} is already added")
        r = Repo(id=str(uuid.uuid4()), slug=slug, path=path, base=base)
        s.add(r)
        s.flush()
        out = repo_dict(r)
    notify(ctx, out["id"])
    return out


SETTINGS = ("path", "base", "project_id", "team_id", "setup", "mode", "paused", "concurrency", "max_attempts",
            "token_limit", "labels", "auto_sync")


def update_repo(ctx: Any, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    unknown = [k for k in body if k not in SETTINGS]
    if unknown:
        raise ApiError(400, "VALIDATION_ERROR", f"unknown settings: {', '.join(unknown)}", location=unknown[0])
    ch: dict[str, Any] = {}
    for k, v in body.items():
        if k == "path":
            ch[k] = _path_in(v)
        elif k == "base":
            ch[k] = _base_in(v)
        elif k in ("project_id", "team_id", "setup"):
            if not isinstance(v, str) or len(v) > (20_000 if k == "setup" else 200):
                raise ApiError(400, "VALIDATION_ERROR", f"{k}: a string", location=k)
            ch[k] = v.strip() if k != "setup" else v
        elif k == "mode":
            if v not in MODES:
                raise ApiError(400, "VALIDATION_ERROR", f"mode: one of {', '.join(MODES)}", location=k)
            ch[k] = v
        elif k in ("paused", "auto_sync"):
            if not isinstance(v, bool):
                raise ApiError(400, "VALIDATION_ERROR", f"{k}: true or false", location=k)
            ch[k] = v
        elif k == "token_limit":
            if type(v) is not int or not 0 <= v < 2**63:
                raise ApiError(400, "VALIDATION_ERROR", "token_limit: a non-negative integer", location=k)
            ch[k] = v
        elif k in ("concurrency", "max_attempts"):
            hi = MAX_CONCURRENCY if k == "concurrency" else MAX_ATTEMPTS
            if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= hi:
                raise ApiError(400, "VALIDATION_ERROR", f"{k}: a whole number from 1 to {hi}", location=k)
            ch[k] = v
        elif k == "labels":
            ch[k] = _dump(_labels_in(v))
    with ctx.db.write() as s:
        r = _repo(s, rid)
        if any(k in ch and ch[k] != getattr(r, k) for k in ("base", "path")) and any(
                unlanded(i) for i in _repo_items(s, rid)):
            raise ApiError(409, "REPO_BUSY", "Land or abandon outstanding work before changing the base or checkout")
        if ch.get("team_id", r.team_id) and not ch.get("project_id", r.project_id):
            raise ApiError(400, "VALIDATION_ERROR", "A team requires its project", location="project_id")
        for k, v in ch.items():
            setattr(r, k, v)
        if "team_id" in ch and r.team_id and r.error.startswith("Choose"):
            r.error = ""
        s.flush()
        out = repo_dict(r)
    notify(ctx, rid)
    return out


async def replace_checkout(ctx: Any, rid: str, path: str) -> dict:
    def required(s):
        work = [i for i in _repo_items(s, rid) if unlanded(i)]
        if any(i.status == 'running' or i.id in state(ctx)['busy'] for i in work):
            raise ApiError(409, 'REPO_BUSY', 'Wait for active operations before replacing the checkout')
        return ({sha for i in work for sha in (i.commit, i.base_sha, i.published_sha, _intent(i).get('commit')) if sha},
                {(i.commit, i.base_sha, i.branch) for i in work if i.commit and i.base_sha})

    path = _path_in(path)
    with ctx.db.read() as s:
        repo, (commits, pairs) = repo_dict(_repo(s, rid)), required(s)
    await _call(adapter('github').validate_checkout({**repo, 'path': path, '_verified': pairs}, commits), READ_TIMEOUT)
    with ctx.db.write() as s:
        r = _repo(s, rid)
        if r.path != repo['path'] or (commits, pairs) != required(s):
            raise ApiError(409, 'REPO_BUSY', 'Outstanding work changed; validate the replacement again')
        r.path = path
        s.flush()
        out = repo_dict(r)
    notify(ctx, rid)
    return out


def delete_repo(ctx: Any, rid: str) -> dict[str, Any]:
    with ctx.db.write() as s:
        r = _repo(s, rid)
        if any(i.status == 'running' or _op(i) or _frozen(i) for i in _repo_items(s, rid)) or rid in state(ctx)['syncing']:
            raise ApiError(409, "REPO_BUSY", "a run or a GitHub action of this repository is in progress")
        s.query(Item).filter(Item.repo_id == rid).delete()
        s.delete(r)
    notify(ctx, rid)
    return {"ok": True}


# ---------------------------------------------------------------------- backlog sync

async def sync_repo(app: Any, rid: str) -> dict[str, Any]:
    """Fetch the complete list of open issues and reconcile the backlog with it."""
    ctx = app.state.ctx
    st = state(ctx)
    if rid in st["syncing"]:
        raise ApiError(409, "SYNC_RUNNING", "this repository is being synced")
    st["syncing"].add(rid)
    try:
        with ctx.db.read() as s:
            repo = repo_dict(_repo(s, rid))
        try:
            issues = await _call(adapter("github").sync_issues(repo), READ_TIMEOUT)
            if not isinstance(issues, list):
                raise ValueError("the GitHub adapter did not return a list of issues")
        except Exception as exc:  # noqa: BLE001
            msg = f"Sync failed: {_err(exc)}"
            with ctx.db.write() as s:
                r = s.get(Repo, rid)
                if r is not None:
                    r.error, r.synced_at = msg, _now()
            notify(ctx, rid)
            raise ApiError(502, "SYNC_FAILED", msg) from exc
        seen = {_int(row.get("number")) for row in issues if isinstance(row, dict)}
        with ctx.db.read() as s:
            missing = [it.number for it in _repo_items(s, rid) if it.number and it.number not in seen and it.status not in DONE]
        closed = set()
        errors = []
        cursor = st['cursor'].get(rid, 0)
        missing = sorted(missing, key=lambda n: (n <= cursor, n))
        deadline = asyncio.get_running_loop().time() + READ_TIMEOUT
        for number in missing[:PASS_LIMIT]:
            st['cursor'][rid] = number
            try:
                async with asyncio.timeout_at(deadline):
                    confirmed = await adapter('github').issue_closed(repo, number)
                if confirmed:
                    closed.add(number)
            except Exception as exc:
                errors.append(f"#{number}: {_err(exc)}")
                break
        out = _reconcile(ctx, rid, issues, closed, "; ".join(errors)[:1000])
    finally:
        st["syncing"].discard(rid)
    notify(ctx, rid)
    return out


def _reconcile(ctx: Any, rid: str, issues: list[Any], closed: set[int], error: str) -> dict[str, Any]:
    counts = {"added": 0, "updated": 0, "closed": 0, "reopened": 0}
    with ctx.db.write() as s:
        r = _repo(s, rid)
        items = _repo_items(s, rid)
        existing = {i.number: i for i in items if i.number is not None}
        seen: dict[int, Item] = {}
        bodies: dict[int, str] = {}
        for iss in issues:
            n = _int(iss.get("number")) if isinstance(iss, dict) else None
            if n is None or n <= 0 or n in seen:
                continue
            labels = [str(x)[:100] for x in (iss.get("labels") or []) if isinstance(x, (str, int))][:50]
            title = _str(iss.get("title"), 500).strip() or f"Issue #{n}"
            body = _str(iss.get("body"))
            url = _str(iss.get("url"), 1000)
            it = existing.get(n)
            if it is None:
                it = Item(id=str(uuid.uuid4()), repo_id=rid, source="github", number=n, title=title, body=body, url=url,
                          labels=_dump(labels), priority=label_priority(labels), status="backlog")
                s.add(it)
                items.append(it)
                counts["added"] += 1
            else:
                if (it.title, it.body, it.url, _list(it.labels)) != (title, body, url, labels):
                    counts["updated"] += 1
                it.title, it.body, it.url, it.labels = title, body, url, _dump(labels)
                if not it.pinned:
                    it.priority = label_priority(labels)
                if it.status == "closed":
                    it.status, it.detail, it.reason_code = json.loads(it.closed_from) if it.closed_from else ('backlog', 'Reopened on GitHub', '')
                    it.closed_from = ""
                    counts["reopened"] += 1
            it.issue_closed = False
            seen[n] = it
            bodies[n] = body
        s.flush()
        # dependencies written in issue bodies ("depends on #12", "blocked by #3, #4"), never making a cycle
        graph = {i.id: list(_list(i.depends_on)) for i in items}
        for n, it in seen.items():
            if it.pinned:
                continue
            deps: list[str] = []
            graph[it.id] = []
            for d in body_dependencies(bodies[n]):
                dep = seen.get(d) or existing.get(d)
                if dep is None or dep.id == it.id or _reaches(graph, dep.id, it.id):
                    continue
                deps.append(dep.id)
                graph[it.id] = deps
            it.depends_on = _dump(deps)
        for n, it in existing.items():
            if n not in closed or n in seen or it.status in DONE:
                continue
            it.issue_closed = True
            if it.status in ("backlog", "queued", "held", "failed") and not unlanded(it):
                it.closed_from = _dump([it.status, it.detail, it.reason_code])
                it.status = 'closed'
                _reason(it, 'issue_closed')
                counts["closed"] += 1
        r.synced_at, r.error = _now(), error
    return {"ok": True, **counts}


# ---------------------------------------------------------------------- the owner's tasks and edits

def create_task(ctx: Any, rid: str, title: Any, body: Any, queue: bool = True) -> dict[str, Any]:
    body = body if isinstance(body, str) else ""
    title = title.strip() if isinstance(title, str) else ""
    if not title:
        title = next((ln.strip().lstrip("#").strip() for ln in body.splitlines() if ln.strip()), "")
        title = title[:120]
    if not title:
        raise ApiError(400, "VALIDATION_ERROR", "describe the task", location="title")
    if len(title) > 500 or len(body) > 100_000:
        raise ApiError(400, "VALIDATION_ERROR", "the task is too long", location="body")
    with ctx.db.write() as s:
        _repo(s, rid)
        it = Item(id=str(uuid.uuid4()), repo_id=rid, source="manual", title=title, body=body, number=None,
                  status="queued" if queue else "backlog", priority="medium")
        s.add(it)
        s.flush()
        out = item_dict(it)
    notify(ctx, rid, out["id"])
    return out


def edit_item(ctx: Any, iid: str, body: dict[str, Any]) -> dict[str, Any]:
    unknown = [k for k in body if k not in ("priority", "depends_on", "conflicts")]
    if unknown:
        raise ApiError(400, "VALIDATION_ERROR", f"unknown fields: {', '.join(unknown)}", location=unknown[0])
    with ctx.db.write() as s:
        it = _item(s, iid)
        _require_resolved(it)
        if _op(it) or iid in state(ctx)['busy']:
            raise ApiError(409, 'ITEM_BUSY', 'a run or GitHub action of this item is in progress')
        if it.merge_queued:
            raise ApiError(409, 'ENG_GH_MERGE_QUEUED', 'Awaiting merge confirmation; refresh first')
        if "priority" in body:
            if body["priority"] not in PRIORITIES:
                raise ApiError(400, "VALIDATION_ERROR", "priority: high, medium or low", location="priority")
            it.priority = body["priority"]
        if "depends_on" in body:
            deps = body["depends_on"]
            if not isinstance(deps, list) or len(deps) > 50 or not all(isinstance(d, str) for d in deps):
                raise ApiError(400, "VALIDATION_ERROR", "depends_on: a list of item ids", location="depends_on")
            items = _repo_items(s, it.repo_id)
            ids = {x.id for x in items}
            deps = list(dict.fromkeys(deps))
            bad = [d for d in deps if d not in ids or d == it.id]
            if bad:
                raise ApiError(400, "VALIDATION_ERROR", "depends_on: other items of the same repository", location="depends_on")
            graph = {x.id: _list(x.depends_on) for x in items}
            graph[it.id] = []
            if any(_reaches(graph, d, it.id) for d in deps):
                raise ApiError(409, "DEPENDENCY_CYCLE", "these dependencies would make a cycle")
            it.depends_on = _dump(deps)
        if "conflicts" in body:
            keys = _labels_in(body["conflicts"], "conflicts")
            if len(keys) > MAX_KEYS:
                raise ApiError(400, "VALIDATION_ERROR", f"conflicts: at most {MAX_KEYS} keys", location="conflicts")
            it.conflicts = _dump(list(dict.fromkeys(k.lower() for k in keys)))
        it.pinned = True  # a sync no longer changes what you set
        s.flush()
        out = item_dict(it, ctx)
    notify(ctx, out["repo_id"], iid)
    return out


def _fresh(it: Item) -> None:
    """Start over: the previous work was abandoned (missions and the attempt count are kept)."""
    it.mission_id = it.commit = it.branch = it.base_sha = it.evidence = ""
    it.run_key = it.launch_input = it.queued_by = ''
    it.pr_number, it.pr_url, it.pr_state, it.ci, it.head_sha, it.approved = None, "", "", "", "", False
    it.published_sha = it.verified_base = it.pr_base = it.closed_from = ""
    it.merge_queued = False
    it.publication_started = False
    it.intent = ''
    it.feedback_events = '[]'
    it.feedback_omitted = 0
    it.feedback, it.revised_head, it.checked_at = "", "", None


def _transition(ctx: Any, iid: str, fn: Callable[[Any, Item, Repo], None]) -> dict[str, Any]:
    with ctx.db.write() as s:
        it = _item(s, iid)
        r = _repo(s, it.repo_id)
        _require_resolved(it)
        if iid in state(ctx)["busy"] or _op(it):
            raise ApiError(409, "ITEM_BUSY", "a run or GitHub action of this item is in progress")
        fn(s, it, r)
        if it.status == "queued":
            it.queued_by = ""
        s.flush()
        out = item_dict(it)
    notify(ctx, out["repo_id"], iid)
    return out


async def queue_item(app: Any, iid: str) -> dict[str, Any]:
    ctx = app.state.ctx
    with ctx.db.read() as s:
        it = _item(s, iid)
        accept = it.status == 'held' and it.held_from == 'merged' and _intent(it).get('confirmation')
    if accept:
        return await refresh_item(app, iid, accept=True)

    def fn(s, it: Item, r: Repo) -> None:
        if it.status == 'held' and it.pr_state == 'merged':
            raise ApiError(409, 'ENG_GH_MERGED', 'Merge unconfirmed; refresh before accepting or abandoning it')
        if it.pr_state == "closed":
            raise ApiError(409, "ENG_GH_CLOSED", "Reopen and refresh this pull request or explicitly abandon it")
        if it.status == "queued":
            return
        if it.status == "held" and it.held_from in ("verified", "review"):
            it.status, it.held_from = it.held_from, ''
            _progress(it, 'Released')
            return
        if it.issue_closed or it.status == 'closed':
            raise ApiError(409, 'ISSUE_CLOSED', 'Issue closed; reopen the issue on GitHub and sync')
        if it.status not in ('backlog', 'held', 'failed'):
            raise ApiError(409, "BAD_STATUS", f"a {it.status} item cannot be queued")
        if not _budget_left(it, r):
            raise _exhausted(it, r)
        if it.status == 'backlog' or _intent(it).get('new_branch'):
            _fresh(it)
        it.status, it.held_from = 'queued', ''
        _progress(it, 'Queued')
    return _transition(ctx, iid, fn)


def hold_item(ctx: Any, iid: str) -> dict[str, Any]:
    def fn(s, it: Item, r: Repo) -> None:
        if it.status == "held":
            return
        if it.status == "running":
            raise ApiError(409, "BAD_STATUS", "a running item is held when its mission ends: wait for it")
        if it.status in DONE:
            raise ApiError(409, "BAD_STATUS", f"a {it.status} item cannot be held")
        it.held_from, it.status = it.status, 'held'
        _reason(it, 'owner_hold')
    return _transition(ctx, iid, fn)


def retry_item(ctx: Any, iid: str) -> dict[str, Any]:
    def fn(s, it: Item, r: Repo) -> None:
        if it.issue_closed or it.status == 'closed':
            raise ApiError(409, 'ISSUE_CLOSED', 'Issue closed; reopen the issue on GitHub and sync')
        if not (it.status == "failed" or (it.status == "held" and it.held_from == "failed")):
            raise ApiError(409, "BAD_STATUS", "only a failed item is retried")
        if not _budget_left(it, r):
            raise _exhausted(it, r)
        it.status, it.held_from = 'queued', ''
        _progress(it, f'Retry queued (attempt {it.attempt + 1} of {r.max_attempts})')
    return _transition(ctx, iid, fn)


def revise_item(ctx: Any, iid: str, feedback: Any) -> dict[str, Any]:
    def fn(s, it: Item, r: Repo) -> None:
        if it.merge_queued:
            raise ApiError(409, "ENG_GH_MERGE_QUEUED", "Awaiting merge confirmation; refresh first")
        text = feedback.strip() if isinstance(feedback, str) else ""
        text = text or it.feedback.strip()
        if not text:
            raise ApiError(400, "VALIDATION_ERROR", "feedback: what to change", location="feedback")
        if len(text) > 50_000:
            raise ApiError(400, "VALIDATION_ERROR", "feedback: too long", location="feedback")
        if it.status not in ("verified", "review", "failed", "held") or not (it.branch or it.pr_number):
            raise ApiError(409, "BAD_STATUS", "only finished work (a branch or pull request) can be revised")
        if it.pr_state in ("merged", "closed"):
            raise ApiError(409, "BAD_STATUS", f"its pull request is {it.pr_state}")
        if not _budget_left(it, r):
            raise _exhausted(it, r)
        _mark_revision(it, text)
        it.feedback_omitted = 0
        _progress(it, 'Revision queued')
    return _transition(ctx, iid, fn)


def _mark_revision(it: Item, text: str) -> None:
    it.feedback, it.revised_head = text, it.head_sha
    it.status, it.held_from = "queued", ""


# ---------------------------------------------------------------------- runs (Agent Force missions)

def _mission_entry(it: Item, **ch: Any) -> None:
    ms = _list(it.missions)
    for m in reversed(ms):
        if isinstance(m, dict) and (m.get('attempt') == it.attempt or
                                   ('attempt' not in m and it.run_key and m.get('run_key') == it.run_key)):
            m.update(ch)
            break
    it.missions = _dump(ms)


def _missions(it: Item) -> dict[str, list[str]]:
    groups = {}
    for m in _list(it.missions):
        if m.get("mission_id"):
            groups.setdefault(m.get("project_id") or '', []).append(m["mission_id"])
    return groups


async def _usage(app: Any, groups: dict[str, list[str]]) -> dict:
    rows = [await engineering_usage.usage(app, project, ids) for project, ids in groups.items() if project]
    if '' in groups:
        rows.append({'tokens': None, 'cost_usd': None, 'complete': False,
                     'detail': {'tokensComplete': False, 'reasons': ['Mission project unknown']}})

    def subtotal(key):
        values = [row[key] for row in rows if row[key] is not None]
        return sum(values) if values else None

    return {"tokens": subtotal("tokens"), "cost_usd": subtotal("cost_usd"),
            "complete": all(row["complete"] for row in rows),
            "detail": {"tokensComplete": all(row["detail"]["tokensComplete"] for row in rows),
                       "reasons": [reason for row in rows for reason in row["detail"]["reasons"]]}}


async def repo_usage(app: Any, rid: str) -> dict[str, Any]:
    with app.state.ctx.db.read() as s:
        _repo(s, rid)
        histories = {it.id: _missions(it) for it in _repo_items(s, rid)}
    items = {}
    for iid, ids in histories.items():
        if ids:
            u = await _usage(app, ids)
            items[iid] = {"tokens": u["tokens"], "tokens_complete": u["detail"]["tokensComplete"],
                          "cost_usd": u["cost_usd"], "complete": u["complete"], "reasons": u["detail"]["reasons"]}
    return {"items": items}


async def _release_pin(repo: dict) -> None:
    if repo.get('base_ref'):
        try:
            await adapter('github').release_base(repo)
        except Exception as exc:
            log.warning('Cannot remove Engineering base pin %s: %s', repo['base_ref'], exc)


async def launch_item(app: Any, iid: str) -> bool:
    """Claim a queued item (stored attempt and run_key first), then launch its mission. False: not launched."""
    ctx = app.state.ctx
    st = state(ctx)
    if iid in st["busy"]:
        return False
    st["busy"].add(iid)
    try:
        return await _first_execution(app, iid)
    finally:
        st['busy'].discard(iid)


async def _first_execution(app: Any, iid: str, replay: tuple[dict, dict] | None = None) -> bool:
    """D: Studio has never received this assignment. Apply one gate whether or not a claim exists.

    Project the unreceived reservation back to queued inside the decision transaction. A refusal
    refunds it; success restores the original claim and sends the exact frozen request.
    """
    ctx = app.state.ctx
    reason = ()
    snapshot = {}
    claimed = False
    refunded = False
    try:
        with ctx.db.read() as s:
            it = s.get(Item, iid)
            expected = 'running' if replay else 'queued'
            if it is None or it.status != expected or _op(it) or _frozen(it):
                return False
            r = _repo(s, it.repo_id)
            snapshot = repo_dict(r)
            project, limit, ids = r.project_id, r.token_limit, _missions(it)
            history = _list(it.missions)
            last = history[-1] if history else {}
            origin = last['authority'] if replay else it.queued_by or 'owner'
            automatic = origin != 'owner'
            selected = last.get('events', []) if replay else []
            feedback_revision = origin == 'revise' or bool(selected) or bool(
                it.pr_number and not replay and last.get('reselect') and not last.get('mission_id') and not it.revised_head)
            item = item_dict(it)
        observed = None
        if item['pr_number']:
            try:
                observed = await _call(adapter('github').check_pr(snapshot, item), READ_TIMEOUT)
                if observed.get('pr_state') not in PR_STATES:
                    raise ValueError('GitHub did not confirm the pull request state')
            except Exception as exc:
                observed = None
                reason = 'revision_read_failed', _err(exc)
        if item['source'] == 'github' and not reason:
            selection = snapshot if automatic else {**snapshot, 'labels': []}
            reason = await _eligibility(selection, item)
        if limit and not reason:
            measured = await _usage(app, ids or {project: []})
            if budget := engineering_usage.budget_block(measured, limit, 0):
                reason = 'budget', budget
        if not reason:
            available, errors = await teams(app)
            if not any(t["project_id"] == project and t["team_id"] == snapshot["team_id"] for t in available):
                reason = 'team_unavailable', '; '.join(errors) or 'Choose an available team in this project, then queue again'
        if not reason and not replay:
            try:
                snapshot['_claim'] = True
                base = await _call(adapter("github").fetch_base(snapshot), READ_TIMEOUT)
                if not base:
                    raise ValueError("no remote commit")
            except Exception as exc:
                reason = 'base_fetch_failed', snapshot['base'], _err(exc)
        with ctx.db.write() as s:
            it = s.get(Item, iid)
            r = s.get(Repo, it.repo_id) if it else None
            if it is None or r is None or it.status != expected or _op(it) or _frozen(it):
                return False
            if r.paused and not automatic:
                return False
            if replay:
                if it.mission_id or it.run_key != item['run_key']:
                    return False
                frozen = it.launch_input
                it.attempt -= 1
                it.status, it.queued_by = 'queued', origin if automatic else ''
                it.missions, it.run_key, it.launch_input = _dump(history[:-1]), '', ''
                refunded = True
            if item['pr_number']:
                _invalidate(it)
                if observed:
                    apply_pr(it, observed, reselect=feedback_revision)
                    if it.status != 'queued':
                        return False
                    if it.pr_base != r.base or (replay and replay[1].get('commit') != it.head_sha):
                        reason = ('revision_changed',)
                    if selected and not set(selected) <= {e['key'] for e in _list(it.feedback_events)}:
                        reason = ('feedback_changed',)
                        it.status = 'review'
            config = replay[0] if replay else snapshot
            if (any(getattr(r, k) != config.get(k) for k in ('base', 'path', 'team_id', 'project_id'))
                    or (limit, ids) != (r.token_limit, _missions(it)) or item['url'] != it.url
                    or (replay and replay[1].get('url', '') != it.url)):
                reason = ('settings_changed',)
            if automatic and origin not in caps(r) and not reason:
                reason = ('authority_changed',)
            if it.issue_closed:
                reason = ('dispatch_closed',)
            if automatic and snapshot['labels'] != _list(r.labels) and not reason:
                reason = ('selection_changed',)
            if reason:
                _hold(it, *reason)
                return False
            items = _repo_items(s, r.id)
            if not r.team_id or sum(x.status == "running" for x in items) >= r.concurrency or _blocker(s, it, items):
                if replay:
                    _hold(it, 'blocked')
                return False
            if not _budget_left(it, r):
                it.status = "failed"
                _reason(it, 'attempts_exhausted', r.max_attempts)
                return False
            if replay:
                repo, item = replay
                it.status, it.queued_by, it.run_key = 'running', '', item['run_key']
                it.attempt += 1
                it.missions, it.launch_input = _dump(history), frozen
            else:
                repo, item = _claim(it, r, snapshot, base, origin, feedback_revision)
        claimed = True
        notify(ctx, repo["id"], iid)
        await _send_launch(app, repo, item, replay=bool(replay))
        return True
    finally:
        if refunded and not claimed:
            # A rolled-back decision still owns its pin.
            with ctx.db.read() as s:
                refunded = _item(s, iid).status != 'running'
        if not claimed and (not replay or refunded):
            await _release_pin(replay[0] if replay else snapshot)
        if reason or not claimed:
            notify(ctx, item_id=iid)


def _claim(it: Item, r: Repo, snapshot: dict, base: str, origin: str, feedback_revision: bool) -> tuple[dict, dict]:
    prefix = ''
    if it.pr_number and it.published_sha and (base != it.base_sha or it.pr_state == 'conflict'):
        prefix = _base_instruction(base)
    feedback, handled = _feedback_selection(it) if feedback_revision else (it.feedback, [])
    it.attempt += 1
    it.queued_by = ''
    it.run_key = f'{it.id}:{it.attempt}'
    it.status, it.mission_id = 'running', ''
    _progress(it, f'Launching (attempt {it.attempt} of {r.max_attempts})')
    entry = dict(project_id=r.project_id, attempt=it.attempt, run_key=it.run_key, mission_id='',
                 authority=origin, events=handled, kind='revision' if it.feedback and (it.branch or it.pr_number) else 'run',
                 status='launching', started_at=_iso(_now()), finished_at='')
    it.missions = _dump([*_list(it.missions), entry])
    repo, item = repo_dict(r), item_dict(it)
    if 'base_ref' in snapshot:
        repo['base_ref'] = snapshot['base_ref']
    repo['base_sha'] = repo['start_sha'] = base
    if it.pr_number and it.published_sha:
        item['commit'] = repo['start_sha'] = it.published_sha
    item['feedback'] = prefix + feedback
    if handled:
        item['body'] = item['body'][:10000]
    it.launch_input = _dump([repo, item])
    return repo, item


async def _send_launch(app: Any, repo: dict[str, Any], item: dict[str, Any], *, replay: bool = False) -> None:
    ctx = app.state.ctx
    key = item["run_key"]
    try:
        active = state(ctx)['launching']
        job = asyncio.create_task(adapter('force').launch(app, repo, item))
        active.add(item['id'])

        def finished(task):
            active.discard(item['id'])
            notify(ctx, repo['id'], item['id'])
            if not task.cancelled():
                task.exception()

        job.add_done_callback(finished)
        mid = _str(await _call(asyncio.shield(job)), 200).strip()
        if not mid:
            raise TimeoutError("Agent Force returned no mission id")
    except asyncio.TimeoutError:
        # A Studio write can finish in its worker thread after wait_for times out. Reconcile the same attempt.
        _note(ctx, item['id'], 'launch_timeout')
        notify(ctx, repo["id"], item["id"])
        return
    except Exception as exc:  # noqa: BLE001
        with ctx.db.write() as s:
            it = s.get(Item, item["id"])
            if it is not None and it.status == "running" and it.run_key == key and not it.mission_id:
                if replay:
                    _reason(it, 'replay_failed', _err(exc))
                    _mission_entry(it, status="recovery_blocked", detail=it.detail)
                else:
                    it.status = 'failed'
                    _reason(it, 'launch_failed', _err(exc))
                    it.launch_input = ""
                    _mission_entry(it, status='failed', events=[], reselect=bool(_list(it.missions)[-1].get('events')),
                                   finished_at=_iso(_now()), detail=it.detail)
                    it.revised_head = ''
        if not replay:
            await _release_pin(repo)
        notify(ctx, repo["id"], item["id"])
        return
    with ctx.db.write() as s:
        it = s.get(Item, item["id"])
        if it is not None and it.status == "running" and it.run_key == key:
            it.mission_id = mid
            _progress(it, 'Running')
            _mission_entry(it, mission_id=mid, status="running", detail="")
    notify(ctx, repo["id"], item["id"])


async def release_launch(app: Any, iid: str) -> dict:
    await relaunch_item(app, iid, manual=True, release=True)
    with app.state.ctx.db.read() as s:
        return item_dict(_item(s, iid))


async def relaunch_item(app: Any, iid: str, *, manual: bool = False, release: bool = False) -> bool:
    """A claimed attempt whose launch the server lost (it stopped meanwhile): send it again with the same run_key."""
    ctx = app.state.ctx
    st = state(ctx)
    if iid in st['busy'] or iid in st['launching']:
        if release:
            raise ApiError(409, 'ITEM_BUSY', 'Launch still in progress')
        return False
    st["busy"].add(iid)
    discard = False
    try:
        with ctx.db.read() as s:
            it = s.get(Item, iid)
            r = s.get(Repo, it.repo_id) if it else None
            if it is None or r is None or it.status != 'running' or it.mission_id:
                if release:
                    raise ApiError(409, 'BAD_STATUS', 'Only a launch without a mission id can be released')
                return False
            if not manual and any(m.get('attempt') == it.attempt and m.get("status") == "recovery_blocked"
                                  for m in _list(it.missions)):
                return False
            raw = it.launch_input
            key = it.run_key
            rid, attempt = it.repo_id, it.attempt
            history = _list(it.missions)
            origin = history[-1].get('authority') if history and history[-1].get('attempt') == attempt else None
        if attempt <= 0:
            message = _note(ctx, iid, 'attempt_unknown')
            if release:
                raise ApiError(409, 'LAUNCH_UNKNOWN', message)
            return False
        try:
            found = await _call(adapter('force').lookup_attempt(app, rid, iid, attempt), READ_TIMEOUT)
            mid, receipt = found['mission_id'], found['receipt']
        except Exception as exc:
            message = _note(ctx, iid, 'studio_unavailable', _err(exc))
            if release:
                raise ApiError(503, 'LAUNCH_UNKNOWN', message) from exc
            return False
        with ctx.db.write() as s:
            it = _item(s, iid)
            r = _repo(s, rid)
            if mid:
                if release:
                    raise ApiError(409, 'MISSION_EXISTS', 'Studio has this mission; refresh to resume inspection')
                it.run_key = key or f'{iid}:{attempt}'
                it.mission_id = mid
                _progress(it, 'Running')
                _mission_entry(it, mission_id=mid, project_id=found['project_id'], status='running', detail='')
                try:
                    frozen = json.loads(raw)[0]
                    if frozen['project_id'] != found['project_id']:
                        raise ValueError
                except (ValueError, KeyError, IndexError, TypeError):
                    it.launch_input = _dump([{**repo_dict(r), 'project_id': found['project_id']}, item_dict(it)])
                return True
            if release:
                _mission_entry(it, status='released', finished_at=_iso(_now()), detail=it.detail)
                if not receipt:
                    _mission_entry(it, events=[], reselect=bool(history and history[-1].get('events')))
                    it.revised_head = ''
                discard = True
                it.launch_input = ''
                it.status, it.held_from = 'held', 'failed'
                _reason(it, 'launch_released')
                return True
            if receipt or not key or origin not in ('owner', 'queue', 'revise', 'retry'):
                _reason(it, 'recovery_blocked')
                _mission_entry(it, status='recovery_blocked', detail=it.detail)
                return False
        try:
            repo, item = json.loads(raw)
            if item["id"] != iid or item["run_key"] != key or not repo.get("base_sha"):
                raise ValueError("missing frozen identity or base")
        except (ValueError, TypeError, AttributeError, KeyError):
            _note(ctx, iid, 'snapshot_missing')
            return False
        return await _first_execution(app, iid, (repo, item))
    finally:
        st["busy"].discard(iid)
        if discard:
            frozen = _list(raw)
            if frozen and isinstance(frozen[0], dict):
                await _release_pin(frozen[0])
        notify(ctx, item_id=iid)


async def inspect_item(app: Any, iid: str) -> dict[str, Any] | None:
    busy = state(app.state.ctx)["busy"]
    if iid in busy:
        return None
    busy.add(iid)
    try:
        return await _inspect_item(app, iid)
    finally:
        busy.discard(iid)


async def _inspect_item(app: Any, iid: str) -> dict[str, Any] | None:
    ctx = app.state.ctx
    with ctx.db.read() as s:
        it = s.get(Item, iid)
        if it is None or it.status != "running" or not it.mission_id:
            return None
        repo = json.loads(it.launch_input)[0] if it.launch_input else repo_dict(_repo(s, it.repo_id))
        item = item_dict(it)
    res = await _call(adapter("force").inspect_mission(app, repo, item))
    res = res if isinstance(res, dict) else {}
    status = res.get("status")
    if status not in ("running", "failed", "verified"):
        raise ValueError(f"unknown mission status {status!r}")
    with ctx.db.write() as s:
        it = s.get(Item, iid)
        if it is None or it.status != "running" or it.mission_id != item["mission_id"]:
            return None
        detail = _str(res.get("detail"), 5000)
        if status == "running":
            _progress(it, detail or 'Running')
        else:
            it.launch_input = ""
            it.checked_at = None
            if _frozen(it):
                status = 'failed'
                _reason(it, 'publication_pending')
            elif status == 'verified' and (not repo.get('base_sha') or repo['base_sha'] != res.get('base_sha') or not res.get('commit')):
                status = 'failed'
                _reason(it, 'base_unverified')
            elif status == 'failed':
                _reason(it, 'mission_failed', detail or 'The mission failed')
            else:
                _progress(it, detail or 'Verified')
            if status == 'verified':
                it.verified_base = repo['base']
            elif res.get('commit'):
                _mission_entry(it, candidate=res['commit'])
            for k in ("commit", "branch", "base_sha", "evidence"):
                if status != 'verified' and k != 'branch':
                    continue
                if k == "branch" and (it.pr_number or _frozen(it)):
                    continue  # each mission has its own worktree branch; the PR keeps its original remote ref
                v = _str(res.get(k)).strip()
                if v or status == "verified":
                    setattr(it, k, v or getattr(it, k))
            it.status = status
            _mission_entry(it, status=status, finished_at=_iso(_now()), detail=it.detail[:500])
            if _frozen(it):
                _hold(it, 'publication_pending')
        s.flush()
        out = item_dict(it)
    if status != 'running':
        await _release_pin(repo)
    notify(ctx, out["repo_id"], iid)
    return out


# ---------------------------------------------------------------------- GitHub (pull requests)

def _frozen(it: Item) -> bool:
    intent = _intent(it)
    return not it.pr_number and bool(it.publication_started or (intent.get('op') == 'publish' and intent.get('step')))


def _require_resolved(it: Item) -> None:
    if _frozen(it):
        raise ApiError(409, 'PUBLICATION_PENDING', REASONS['publication_pending'])


def _begin_remote(ctx: Any, iid: str, op: str, check: Callable[[Item, Repo], None], cap: str | None) -> tuple[dict, dict] | None:
    """Record the intent of a remote action, checking the item (and, for automation, the repository's current
    policy) in the same transaction. None: automation is no longer allowed."""
    with ctx.db.write() as s:
        it = _item(s, iid)
        r = _repo(s, it.repo_id)
        _require_resolved(it)
        if _op(it):
            raise ApiError(409, "ITEM_BUSY", f"a {_intent(it).get('op', 'GitHub')} of this item is in progress or was interrupted")
        if it.merge_queued:
            raise ApiError(409, "ENG_GH_MERGE_QUEUED", "Awaiting merge confirmation; refresh first")
        if it.verified_base and it.verified_base != r.base:
            raise ApiError(409, "ENG_GH_BASE", f"Verified for {it.verified_base}, not {r.base}")
        check(it, r)
        if cap is not None and cap not in caps(r):
            return None
        if not it.verified_base:
            _hold(it, 'base_unknown')
            it.held_from = 'queued'
            return None
        if op in ('ready', 'merge') and not (it.commit and it.commit == it.published_sha == it.head_sha):
            _hold(it, 'head_unverified')
            return None
        _invalidate(it)
        it.intent = _dump({**_intent(it), "op": op, "key": it.run_key, "repo": r.slug, "base": r.base, "branch": it.branch,
                           "expected_head": it.published_sha, "commit": it.commit, "pr_number": it.pr_number,
                           'fingerprint': adapter('github').fingerprint(repo_dict(r), item_dict(it)) if op == 'publish' else '',
                           "at": _iso(_now())})
        s.flush()
        return repo_dict(r), item_dict(it)


def _hold(it: Item, code: str, *args) -> None:
    if it.status != "held":
        it.held_from, it.status = it.status, "held"
    _reason(it, code, *args)
    it.approved, it.ci, it.checked_at = False, 'unknown', None


def _uncertain(it: Item, message: str) -> None:
    op = _intent(it).get("op")
    _hold(it, 'operation_uncertain', op, message)
    if op == "merge":
        it.merge_queued = True


def _preflight_refusal(it: Item, message: str, code: str) -> None:
    """F: without a persisted send step there is no new publication to recover."""
    prior = _intent(it).get('publication')
    it.intent = _dump({'publication': prior}) if prior else ''
    _hold(it, 'publication_refused', message)
    if not it.pr_number and not prior and code in ('ENG_GH_AMBIGUOUS', 'ENG_GH_BRANCH_TAKEN'):
        it.intent = _dump({'new_branch': True})
        it.held_from = 'queued'
        _reason(it, 'branch_taken', message)
    elif code == 'ENG_GH_CLOSED' and it.pr_state == 'closed':
        _remember(it, _pr_identity(it))


def _observe_publication(ctx, iid, pr):
    """Keep the marked PR address even if the next check fails or the server stops."""
    with ctx.db.write() as s:
        it = _item(s, iid)
        it.pr_number, it.pr_url = pr['number'], pr['url']
        it.pr_state = 'draft' if pr['state'] == 'OPEN' and pr['isDraft'] else pr['state'].lower()
        it.head_sha, it.pr_base = pr['headRefOid'], pr['baseRefName']
        if it.intent:
            it.intent = _dump({**_intent(it), 'pr_number': pr['number']})


async def _remote(app: Any, iid: str, op: str, check: Callable[[Item, Repo], None], cap: str | None,
                  call: Callable[[dict, dict], Any], done: Callable[[Item, Any], None]) -> dict[str, Any] | None:
    ctx = app.state.ctx
    st = state(ctx)
    if iid in st["busy"]:
        raise ApiError(409, "ITEM_BUSY", "a run or GitHub action of this item is in progress")
    st["busy"].add(iid)
    try:
        begun = _begin_remote(ctx, iid, op, check, cap)
        if begun is None:
            with ctx.db.read() as s:
                row = item_dict(_item(s, iid))
            if row['status'] == 'held':
                notify(ctx, item_id=iid)
                if cap is None:
                    raise ApiError(409, 'UNVERIFIED_WORK', row['detail'])
            return None
        repo, item = begun
        notify(ctx, repo["id"], iid)

        def guard(step: str) -> None:
            with ctx.db.write() as s:
                it = _item(s, iid)
                r = _repo(s, it.repo_id)
                intent = _intent(it)
                if (intent.get("op") != op or intent.get("key") != it.run_key or
                        (cap and cap not in caps(r)) or (r.paused and not repo["paused"]) or r.mode != repo["mode"]):
                    raise ApiError(409, "POLICY_CHANGED", "Automation or pause changed; check GitHub before continuing")
                it.intent = _dump({**intent, "step": step})
                if op == 'publish':
                    it.publication_started = True

        try:
            # Git and gh own their deadlines and reap children even on cancellation.
            if op == 'publish':
                repo['_observe'] = lambda pr: _observe_publication(ctx, iid, pr)
            res = await call({**repo, "_guard": guard}, item)
            if op == "publish" and (not isinstance(res, dict) or not res.get('complete') or not _int(res.get("pr_number"))
                                    or res.get("published_sha", item["commit"]) != item["commit"]
                                    or (item["pr_number"] and res.get("pr_number") != item["pr_number"])):
                raise ApiError(502, "GH_UNCERTAIN", "Publication did not confirm the expected pull request and commit")
            if op == "ready" and (not isinstance(res, dict) or res.get("pr_state") not in ("open", "conflict")):
                raise ApiError(502, "GH_UNCERTAIN", "GitHub did not confirm ready for review")
            if op == "merge" and res is not None:
                raise ApiError(502, "GH_UNCERTAIN", "GitHub did not confirm the merge")
        except (Exception, asyncio.CancelledError) as exc:
            msg = _err(exc)
            code = exc.code if isinstance(exc, ApiError) else ""
            queued = code == "ENG_GH_MERGE_QUEUED"
            with ctx.db.write() as s:
                it = _item(s, iid)
                step = _intent(it).get("step")
                if queued and op != 'publish':
                    it.intent, it.merge_queued = '', True
                    it.checked_at, it.approved = None, False
                    _reason(it, 'merge_queued')
                elif step:
                    _uncertain(it, msg)
                elif op == 'publish':
                    _preflight_refusal(it, msg, code)
                else:
                    it.intent = ""
                    if code in ("ENG_GH_BASE", "ENG_GH_HEAD", "ENG_GH_CLOSED", "ENG_GH_BRANCH_MOVED", 'ENG_GH_MERGED'):
                        _hold(it, 'github_error', msg)
                    elif cap:
                        _hold(it, 'automatic_merge_failed', msg)
                    else:
                        _reason(it, 'ready_failed' if op == 'ready' else 'merge_failed', msg)
                if code == "ENG_GH_BASE":
                    it.pr_base = exc.details.get("pr_base", "")
                s.flush()
                out = item_dict(it)
            notify(ctx, repo["id"], iid)
            if isinstance(exc, asyncio.CancelledError):
                raise
            if queued and op == "merge":
                return out
            if cap is None:
                if isinstance(exc, ApiError):
                    raise
                raise ApiError(502, "GITHUB_FAILED", msg) from exc
            return None

        with ctx.db.write() as s:
            it = s.get(Item, iid)
            if it is None:
                return None
            it.intent = ""
            done(it, res)
            s.flush()
            out = item_dict(it)
        notify(ctx, repo["id"], iid)
        return out
    finally:
        st["busy"].discard(iid)


async def publish_item(app: Any, iid: str, auto: bool = False) -> dict[str, Any] | None:
    updated = False

    def check(it: Item, r: Repo) -> None:
        nonlocal updated
        updated = it.pr_number is not None
        if it.status != "verified":
            raise ApiError(409, "BAD_STATUS", "only verified work is published")
        if not it.branch:
            raise ApiError(409, "NO_BRANCH", "the run left no branch to publish")

    def done(it: Item, res: Any) -> None:
        n = int(res["pr_number"])
        it.pr_number, it.pr_url = n, _str(res.get("pr_url"), 1000) or it.pr_url
        it.published_sha = it.commit or it.published_sha
        it.publication_started = False
        it.status = 'review'
        apply_pr(it, res)
        if it.status == 'review' and not it.merge_queued:
            _progress(it, f"Pull request #{n} {'updated' if updated else 'opened'}")
            it.checked_at, it.approved = None, False

    with app.state.ctx.db.read() as s:
        cap = ("republish" if _item(s, iid).pr_number else "publish") if auto else None
    return await _remote(app, iid, "publish", check, cap, lambda r, i: adapter("github").publish(r, i), done)


def apply_pr(it: Item, res: dict[str, Any], *, observe_only=False, reselect=False) -> None:
    if res.get("pr_state") not in PR_STATES:
        raise ApiError(502, "ENG_GH_ANSWER", "GitHub did not confirm the pull request state")
    previous = it.pr_state
    it.pr_state = res["pr_state"]
    it.pr_base = res.get("pr_base", "")
    it.ci = res.get("ci") if res.get("ci") in CI_STATES else "unknown"
    it.head_sha = _str(res.get("head_sha"), 64).strip()
    feedback_revision = reselect or it.queued_by == 'revise'
    if it.status not in ('queued', 'running') or feedback_revision:
        _record_feedback(it, res)
    it.merge_queued = bool(res.get("merge_queued")) and it.pr_state not in ("merged", "closed")
    it.approved = bool(res.get("approved")) and not it.merge_queued
    it.checked_at = _now()
    if it.pr_state in ('merged', 'closed') and it.head_sha and it.pr_base:
        _remember(it, _pr_identity(it))
    if it.status == "running" or observe_only:
        return  # mission still owns the slot until inspection finishes
    if it.held_from == 'merged':
        it.held_from = 'review'
    if it.pr_state == 'closed':
        if it.head_sha != it.published_sha:
            _hold(it, 'closed_head_changed', it.pr_number, it.head_sha, it.published_sha or 'unknown')
        else:
            _hold(it, 'pr_closed')
        if it.held_from == 'queued' and it.verified_base and it.commit == it.published_sha:
            history = _list(it.missions)
            it.held_from = 'failed' if history and history[-1].get('status') in ('failed', 'released') else 'review'
        it.checked_at = _now()
    elif not it.verified_base and (it.status != 'queued' or it.pr_state == 'merged'):
        _hold(it, 'base_unknown')
        it.held_from = 'queued'
    elif it.verified_base and it.pr_base != it.verified_base:
        _hold(it, 'target_changed', it.pr_base or 'an unknown base', it.verified_base)
    elif (it.publication_started or it.commit != it.published_sha) and it.pr_state == 'merged':
        _hold(it, 'merge_disputed', it.commit, it.head_sha)
    elif not it.published_sha or it.head_sha != it.published_sha:
        _hold(it, 'head_changed')
    elif it.pr_state == "merged":
        if it.status == 'held':
            it.held_from = 'merged'
            _reason(it, 'merge_confirmed')
        else:
            it.status, it.held_from = 'merged', ''
            _progress(it, 'Merged')
    elif it.merge_queued:
        if it.status == 'queued':
            if feedback_revision:
                it.status, it.queued_by = 'review', ''
            else:
                _hold(it, 'merge_queued')
        _reason(it, 'merge_queued')
    elif it.status == 'queued' and feedback_revision:
        _revision_available(it)
    elif previous == "closed" and it.status == "held":
        _reason(it, 'pr_reopened')
    elif it.status == 'held' and it.reason_code in ('target_changed', 'head_changed', 'head_unverified', 'merge_queued',
                                                  'identity_unconfirmed', 'github_error', 'confirmation_pending', 'candidate_confirmation'):
        _reason(it, 'pr_restored')
    elif it.status == "review":
        bits = [f"CI {it.ci}"]
        if it.approved:
            bits.append("approved")
        if it.feedback:
            bits.append("changes requested")
        if it.pr_state == "conflict":
            bits.append("conflicts with the base")
        _progress(it, 'Pull request: ' + ', '.join(bits))


async def refresh_item(app: Any, iid: str, *, abandon: bool = False, number=None, finished=False, accept=False) -> dict[str, Any] | None:
    ctx = app.state.ctx
    busy = state(ctx)["busy"]
    with ctx.db.read() as s:
        it = _item(s, iid)
        if number is not None and (abandon or not _frozen(it) or type(number) is not int or number <= 0):
            raise ApiError(409, 'BAD_STATUS', 'Choose a positive PR number only when refreshing an unidentified publication')
        item = item_dict(it, ctx)
        confirming = bool(_intent(it).get('confirmation'))
    if item["status"] == "running" and not abandon:
        if item["mission_id"]:
            item = await inspect_item(app, iid) or item
            if item['status'] == 'running' or not item['pr_number']:
                return item
        else:
            await relaunch_item(app, iid, manual=True)
            with ctx.db.read() as s:
                return item_dict(_item(s, iid), ctx)
    if iid in busy:
        if finished:
            return None
        raise ApiError(409, "ITEM_BUSY", "Another operation is in progress")
    busy.add(iid)
    try:
        return await _call(_refresh(app, iid, abandon=abandon, number=number, accept=accept), READ_TIMEOUT)
    except Exception as exc:
        conflict = isinstance(exc, ApiError) and exc.code in ('ENG_GH_AMBIGUOUS', 'ENG_GH_CHANGED', 'ENG_GH_NOT_OURS')
        if finished or conflict or confirming:
            with ctx.db.write() as s:
                it = _item(s, iid)
                if conflict or (confirming and not _intent(it).get('confirmation')):
                    if not it.pr_number and _intent(it).get('publication'):
                        it.publication_started = True
                    _hold(it, 'identity_unconfirmed' if conflict else 'github_error', _err(exc))
                elif it.status in ('verified', 'failed') and not _op(it):
                    _hold(it, 'finished_read_failed', _err(exc))
                out = item_dict(it)
            notify(ctx, item_id=iid)
            if finished:
                return out
        if accept and not isinstance(exc, ApiError):
            raise ApiError(502, 'REFRESH_FAILED', _err(exc)) from exc
        raise
    finally:
        busy.discard(iid)


def _pr_identity(it: Item) -> dict:
    return dict(pr_number=it.pr_number, pr_url=it.pr_url, pr_state=it.pr_state, head_sha=it.head_sha, pr_base=it.pr_base)


def _remember(it: Item, observation: dict) -> None:
    it.intent = _dump({**_intent(it), 'confirmation': observation})


def _abandon(it: Item, candidates=()) -> None:
    if candidates or it.pr_number:
        rows = [{**pr, 'attempt': it.attempt, 'detail': it.detail} for pr in candidates or [_pr_identity(it)]]
        it.abandoned_prs = _dump(_list(it.abandoned_prs) + rows)
    _fresh(it)
    it.status, it.held_from = 'held', 'backlog'
    _reason(it, 'abandoned')


async def _refresh(app: Any, iid: str, *, abandon: bool = False, number=None, accept=False) -> dict[str, Any]:
    ctx = app.state.ctx
    with ctx.db.write() as s:
        it = _item(s, iid)
        repo, item = repo_dict(_repo(s, it.repo_id)), item_dict(it)
        op = _op(it)
        disputed = it.reason_code in ('identity_unconfirmed', 'candidate_confirmation')
        if abandon and ((op and op != 'publish') or it.status in (*DONE, 'running') or not unlanded(it) or
                        (it.pr_number and (it.status != 'held' or it.held_from == 'merged' or
                         (it.pr_state not in ('closed', 'merged') and not disputed)))):
            raise ApiError(409, 'BAD_STATUS', 'Abandon requires idle unpublished work or a held closed pull request')
        if it.status == 'merged':
            return item
        before = _invalidate(it)
        journal = _intent(it)
        proof = journal if op == 'publish' else journal.get('publication')
        if not proof and _frozen(it):
            proof = dict(op='publish', branch=item['branch'], commit=item['commit'], base=repo['base'])
    candidates = []
    try:
        if proof:
            repo.update(base=proof.get('base', repo['base']), slug=proof.get('repo', repo['slug']))
            item.update(commit=proof.get('commit', item['commit']), branch=proof.get('branch', item['branch']),
                        fingerprint=proof.get('fingerprint', ''), pr_number=number or item['pr_number'])
            res = await adapter('github').publication(repo, item)
        elif item['pr_number']:
            res = await adapter('github').check_pr(repo, item)
        elif not abandon:
            return item
    except ApiError as exc:
        if not abandon or exc.code not in ('ENG_GH_AMBIGUOUS', 'ENG_GH_NOT_OURS') or not exc.details.get('candidates'):
            raise
        candidates, message = exc.details['candidates'], exc.message
    with ctx.db.write() as s:
        it = _item(s, iid)
        if candidates:
            if not it.pr_number:
                it.publication_started = True
            _hold(it, 'candidate_confirmation', message)
            _remember(it, {'candidates': candidates})
        elif proof:
            _recover_publication(it, proof, res)
        elif it.pr_number:
            it.intent = ''
            apply_pr(it, res)
            if op in ('ready', 'merge') and it.status == 'held' and it.pr_state in ('open', 'draft', 'conflict') and not it.merge_queued:
                if it.verified_base and it.verified_base == it.pr_base and it.commit == it.published_sha == it.head_sha:
                    if op == 'ready' and it.pr_state == 'open':
                        _reason(it, 'ready_confirmed')
                    else:
                        _reason(it, 'operation_unconfirmed', op)
        elif abandon:
            _abandon(it)
        current = _intent(it).get('confirmation')
        if current and current == before:
            if abandon and it.held_from != 'merged':
                _abandon(it, candidates)
            elif accept and it.held_from == 'merged':
                it.status, it.held_from = 'merged', ''
                _progress(it, 'Merged')
                it.published_sha, it.publication_started, it.intent = it.commit, False, ''
        s.flush()
        out = item_dict(it)
    notify(ctx, out["repo_id"], iid)
    return out


def _recover_publication(it: Item, intent: dict, res: dict) -> None:
    expected, remote = intent.get('commit', it.commit), res.get('remote_head')
    proof = {k: v for k, v in intent.items() if k not in ('confirmation', 'publication', 'remote_head')}
    if not res.get('pr_number'):
        if not res.get('absent') or it.pr_number or 'remote_head' not in res:
            _hold(it, 'absence_unconfirmed')
            return
        it.publication_started = bool(remote)
        it.intent = _dump(proof if remote else {'publication': proof})
        _remember(it, {'branch': it.branch, 'remote_head': remote})
        if remote:
            _hold(it, 'branch_only', it.branch, remote)
        else:
            _hold(it, 'publication_absent', it.branch)
        it.held_from = 'verified'
        return
    it.pr_number, it.pr_url = res['pr_number'], res['pr_url']
    complete = (res.get('complete') and intent.get('fingerprint') and expected and res.get('head_sha') == expected == it.commit
                and it.verified_base and res.get('pr_base') == it.verified_base)
    it.intent = '' if complete and res.get('pr_state') != 'merged' else _dump({'publication': proof})
    it.publication_started = not complete
    _hold(it, 'publication_found', it.pr_number)
    it.held_from = 'review' if complete else 'verified'
    if complete:
        it.published_sha = it.commit
    apply_pr(it, res, observe_only=not complete)
    if (res.get('changed_payload') and it.pr_state == 'merged' and it.head_sha == expected == it.commit
            and it.pr_base == it.verified_base and it.verified_base):
        it.held_from = 'merged'
        _reason(it, 'merge_description_changed')
        _remember(it, {**_pr_identity(it), 'changed_payload': res['changed_payload']})
    elif not complete:
        _hold(it, 'publication_incomplete', expected, remote or 'missing', it.head_sha or 'missing')


async def merge_item(app: Any, iid: str, auto: bool = False) -> dict[str, Any] | None:
    def check(it: Item, r: Repo) -> None:
        if it.status != "review" or it.pr_number is None:
            raise ApiError(409, "BAD_STATUS", "only an item in review is merged")
        if it.pr_state != "open":
            raise ApiError(409, "PR_NOT_OPEN", f"the pull request is {it.pr_state or 'unknown'}: refresh it first")
        if auto and not (it.approved and it.ci == "passed" and not it.feedback and it.checked_at is not None):
            raise ApiError(409, "NOT_READY", "not approved with passing checks")

    def done(it: Item, res: Any) -> None:
        it.status, it.pr_state = 'merged', 'merged'
        _progress(it, 'Merged')

    return await _remote(app, iid, "merge", check, "merge" if auto else None,
                         lambda r, i: adapter("github").merge(r, i), done)


async def ready_item(app: Any, iid: str) -> dict[str, Any] | None:
    """Mark a draft pull request ready for review."""
    def check(it: Item, r: Repo) -> None:
        if it.status != "review" or it.pr_number is None:
            raise ApiError(409, "BAD_STATUS", "only an item in review has a pull request to mark ready")
        if it.pr_state != "draft":
            raise ApiError(409, "PR_NOT_DRAFT", f"the pull request is {it.pr_state or 'unknown'}, not a draft")

    def done(it: Item, res: Any) -> None:
        res = res if isinstance(res, dict) else {}
        st_ = res.get("pr_state")
        it.pr_state = st_ if st_ in PR_STATES else "open"
        it.pr_url = _str(res.get("pr_url"), 1000) or it.pr_url
        it.pr_number = _int(res.get("pr_number")) or it.pr_number
        it.pr_base = res.get("pr_base", it.pr_base)
        it.checked_at = None  # checked again before any automatic merge
        _progress(it, 'Pull request marked ready for review')

    return await _remote(app, iid, "ready", check, None, lambda r, i: adapter("github").ready(r, i), done)


# ---------------------------------------------------------------------- restart

def recover(ctx: Any) -> int:
    """After a restart: remote actions that may or may not have happened are never repeated automatically. Runs
    keep going (their missions are inspected again; a lost launch is re-sent with its run_key by the scheduler)."""
    n = 0
    with ctx.db.write() as s:
        for it in s.query(Item).filter(Item.intent != "").all():
            if not _op(it):
                continue
            if _op(it) == 'publish' and not _intent(it).get('step'):
                _preflight_refusal(it, 'Publication interrupted before sending by restart', '')
                continue
            _uncertain(it, "interrupted by restart")
            n += 1
    return n


# ---------------------------------------------------------------------- the scheduler

async def tick(app: Any, *, wait=True) -> None:
    ctx = app.state.ctx
    st = state(ctx)
    with ctx.db.read() as s:
        rids = [r.id for r in s.query(Repo).order_by(Repo.created_at).all()]

    async def run(rid):
        try:
            async with st['workers']:
                await _tick_repo(app, rid)
        except Exception as exc:
            log.warning('engineering: pass of %s failed: %r', rid, exc)
        finally:
            st['passes'].pop(rid, None)

    started = []
    for rid in rids:
        if rid not in st['passes']:
            st['passes'][rid] = asyncio.create_task(run(rid))
            started.append(st['passes'][rid])
    if wait:
        await asyncio.gather(*started)


def _ids(ctx: Any, rid: str, phase: str, pred: Callable[[Item], bool]) -> list[str]:
    """Rotate bounded batches so one persistently failing read cannot starve later items."""
    with ctx.db.read() as s:
        ids = [i.id for i in _repo_items(s, rid) if pred(i)]
    cursor = state(ctx)['cursor']
    last = cursor.get((rid, phase))
    if last in ids:
        start = ids.index(last) + 1
        ids = ids[start:] + ids[:start]
    if ids:
        cursor[rid, phase] = ids[:PASS_LIMIT][-1]
    return ids[:PASS_LIMIT]


def _repo_now(ctx: Any, rid: str) -> Repo | None:
    with ctx.db.read() as s:
        r = s.get(Repo, rid)
        if r is not None:
            s.expunge(r)
        return r


async def _tick_repo(app: Any, rid: str) -> None:
    ctx = app.state.ctx
    st = state(ctx)
    r = _repo_now(ctx, rid)
    if r is None:
        return
    if r.auto_sync and _age(r.synced_at) >= SYNC_SECONDS and rid not in st["syncing"]:
        try:
            await sync_repo(app, rid)
        except ApiError:
            pass  # recorded in the repository's error
    await _inspect_running(app, rid)
    for iid in _ids(ctx, rid, 'finished', lambda i: i.pr_number and i.status in ('failed', 'verified') and not i.checked_at and not _op(i)):
        await refresh_item(app, iid, finished=True)
    for iid in _ids(ctx, rid, 'recover', lambda i: i.status == "running" and not i.mission_id and bool(i.run_key)):
        await relaunch_item(app, iid)
    r = _repo_now(ctx, rid)
    if r is None:
        return
    can = caps(r)
    if "refresh" in CAPS.get(r.mode, ()):  # read-only: also while paused
        for iid in _ids(ctx, rid, 'refresh', lambda i: (i.status == "review" or i.pr_state == "closed" or i.merge_queued or _op(i))
                        and (i.pr_number is not None or _op(i)) and i.status != "merged" and i.id not in st["busy"]
                        and _age(i.checked_at) >= REFRESH_SECONDS):
            try:
                await refresh_item(app, iid)
            except Exception as exc:  # noqa: BLE001
                _note(ctx, iid, 'pr_read_failed', _err(exc))
    if r.paused:
        return
    if "retry" in can:
        _auto_requeue(ctx, rid, "retry", lambda i, rr: i.status == "failed" and (not i.pr_number or i.checked_at), "Retrying automatically")
    if "queue" in can:
        wanted = {x.lower() for x in _list(r.labels)}
        _auto_requeue(ctx, rid, "queue", lambda i, rr: i.source == "github" and i.status == "backlog" and (
            not wanted or bool(wanted & {x.lower() for x in _list(i.labels)})), "Queued automatically")
    if "publish" in can or "republish" in can:
        for iid in _ids(ctx, rid, 'publish', lambda i: i.status == 'verified' and bool(i.branch) and not _op(i)
                        and not i.merge_queued and (not i.pr_number or i.checked_at)):
            try:
                await publish_item(app, iid, auto=True)
            except ApiError:
                pass
    if "revise" in can:
        for iid in _ids(ctx, rid, 'revise', lambda i: i.status == "review" and not _op(i)):
            _auto_revise(ctx, iid)
    if "merge" in can:
        for iid in _ids(ctx, rid, 'merge', lambda i: i.status == "review" and not i.merge_queued and i.pr_state == "open" and i.approved
                        and i.ci == "passed" and not i.feedback and i.checked_at is not None and not _op(i)):
            try:
                await merge_item(app, iid, auto=True)
            except ApiError:
                pass
    await _dispatch(app, rid)


def _note(ctx: Any, iid: str, code: str, *args) -> str:
    with ctx.db.write() as s:
        it = s.get(Item, iid)
        if it is not None:
            _reason(it, code, *args)
            return it.detail
    return ''


def _auto_requeue(ctx: Any, rid: str, cap: str, pred: Callable[[Item, Repo], bool], detail: str) -> None:
    changed = 0
    with ctx.db.write() as s:
        r = s.get(Repo, rid)
        if r is None or cap not in caps(r):
            return
        wanted = {label.lower() for label in _list(r.labels)}
        eligible = (it for it in _repo_items(s, rid) if pred(it, r) and not _frozen(it) and not _op(it)
                    and not it.merge_queued and it.id not in state(ctx)['busy'] and _budget_left(it, r))
        for it in sorted(eligible, key=lambda i: _order(i, wanted))[:PASS_LIMIT]:
            if it.status == "backlog":
                _fresh(it)
            it.status = 'queued'
            _progress(it, detail)
            it.queued_by = cap
            changed += 1
    if changed:
        notify(ctx, rid)


def _auto_revise(ctx: Any, iid: str) -> None:
    with ctx.db.write() as s:
        it = s.get(Item, iid)
        r = s.get(Repo, it.repo_id) if it else None
        if it is None or r is None or it.status != "review" or _op(it) or "revise" not in caps(r) or it.checked_at is None:
            return
        if it.merge_queued or iid in state(ctx)["busy"] or it.pr_state not in ("open", "draft", "conflict"):
            return
        if not it.feedback and not _list(it.feedback_events):
            return
        if not _revision_available(it):
            return
        if not _budget_left(it, r):
            _reason(it, 'feedback_exhausted', r.max_attempts)
            return
        _mark_revision(it, it.feedback)
        it.queued_by = "revise"
        _progress(it, "Revising for the pull request's feedback (automatic)")
        rid = it.repo_id
    notify(ctx, rid, iid)


async def _dispatch(app: Any, rid: str) -> None:
    ctx = app.state.ctx
    for _ in range(PASS_LIMIT):
        with ctx.db.write() as s:
            r = s.get(Repo, rid)
            if r is None or r.paused:
                return
            items = _repo_items(s, rid)
            queued = sorted((i for i in items if i.status == 'queued' and not _op(i) and not _frozen(i) and not i.merge_queued), key=lambda i: _order(i, {x.lower() for x in _list(r.labels)}))
            if not queued:
                return
            if not r.team_id or not r.project_id:
                if not r.error:
                    r.error = "Choose an Agent Force team to run queued items"
                return
            running = sum(1 for i in items if i.status == "running")
            pick = None
            for i in queued:
                why = _blocker(s, i, items)
                if why:
                    _reason(i, *why)
                    continue
                if pick is None and running < r.concurrency and i.id not in state(ctx)["busy"]:
                    pick = i.id
            if pick is None:
                return
        if not await launch_item(app, pick):
            with ctx.db.read() as s:
                it = s.get(Item, pick)
                if it and it.reason_code == 'base_fetch_failed':
                    return
                if it and it.status != "queued":
                    continue
            return


async def _eligibility(repo: dict, item: dict) -> tuple:
    """The owner can override labels, never a closed, locked or transferred issue."""
    try:
        check = adapter('github').eligible
        if await _call(check(repo, item), READ_TIMEOUT):
            return ()
        if repo['labels'] and await _call(check({**repo, 'labels': []}, item), READ_TIMEOUT):
            return ('issue_labels',)
        return ('issue_unavailable',)
    except Exception as exc:
        return 'issue_read_failed', _err(exc)


async def _inspect_running(app: Any, rid: str | None = None) -> None:
    ctx = app.state.ctx
    with ctx.db.read() as s:
        rows = s.query(Item.id).filter(Item.status == "running", Item.mission_id != "")
        if rid is not None:
            rows = rows.filter(Item.repo_id == rid)
        ids = [row.id for row in rows]

    async def inspect(iid: str) -> None:
        try:
            await inspect_item(app, iid)
        except Exception as exc:  # noqa: BLE001
            _note(ctx, iid, 'mission_read_failed', _err(exc))

    await asyncio.gather(*(inspect(iid) for iid in ids))


async def _loop(app: Any, interval: float, action: Callable) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await action(app)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("engineering scheduler pass failed: %r", exc)


async def _prune_pins(ctx: Any) -> None:
    with ctx.db.read() as s:
        paths = {str(Path(r.path).resolve()) for r in s.query(Repo)}
        # Linked worktrees may share the same ref store. Protect every live UUID across paths.
        live = {snap[0]['base_ref'] for it in s.query(Item).filter_by(status='running')
                if (snap := _list(it.launch_input)) and isinstance(snap[0], dict) and snap[0].get('base_ref')}
    for path in paths:
        try:
            await adapter('github').prune_bases(path, live)
        except Exception as exc:
            log.warning('Cannot prune Engineering pins in %s: %s', path, exc)


async def start(app: Any) -> None:
    ctx = app.state.ctx
    n = await asyncio.to_thread(recover, ctx)
    await _prune_pins(ctx)
    if n:
        log.info("engineering: %d GitHub actions interrupted by the restart need checking", n)
    state(ctx)["task"] = asyncio.gather(_loop(app, TICK, lambda a: tick(a, wait=False)), _loop(app, INSPECT_SECONDS, _inspect_running))


async def stop(app: Any) -> None:
    st = state(app.state.ctx)
    t, st["task"] = st["task"], None
    if t is not None:
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
    passes = list(st['passes'].values())
    for task in passes:
        task.cancel()
    await asyncio.gather(*passes, return_exceptions=True)
