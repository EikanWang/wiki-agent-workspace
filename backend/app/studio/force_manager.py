"""Task force manager contract: the prompts of the manager (plan / update / summary) and of a worker attempt, and the
application of a successful manager reply to a mission.

A mission is a plain dict (see the Task Forces contract). The manager is asked for JSON while planning and updating,
and for plain text when summarizing. A reply is parsed leniently (code fences, surrounding prose, aliases such as
`depends_on`), then validated with every problem listed in one error so the next manager turn can correct it: the
scheduler records the error on the failed attempt and `prompt` shows it back to the manager. A reply applies
atomically: a copy of the mission is changed through `force_schedule.add_tasks` / `force_schedule.action` and only
replaces the mission when everything succeeded.

Worker prompts are independent: a worker sees its role, the objective, its place in the organization, its task, the
results of the tasks it depends on and the history of its own task; never the other tasks' outputs.
"""

from __future__ import annotations

import copy
import json
import re
import time
from typing import Any

from . import service

ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
TITLE_LIMIT = CRITERIA_LIMIT = 4000
NOTE_LIMIT = 4000
REPLY_LIMIT = 256 * 1024
RESULT_LIMIT = 200_000
PROMPT_LIMIT = 60_000
OBJECTIVE_LIMIT = 16_000
EXCERPT = 100  # result characters every task / dependency entry of a prompt keeps, besides its whole id
MAX_ITEMS = 128  # tasks or actions in one reply, checked before anything else
MANAGER_ACTIONS = ("retry", "revise", "accept", "cancelTask")
SPEC_KEYS = {"id", "title", "pool", "worker", "target", "dependsOn", "criteria"}
ACTION_KEYS = {"action", "task", "worker", "note"}
OPEN = ("blocked", "ready", "running", "waiting", "submitted", "failed")
WORKSPACES = {
    "scratch": "a fresh scratch directory for this attempt only",
    "shared": "a directory shared by all workers of this mission (other workers may change it concurrently)",
    "worktree": "a dedicated Git worktree of the configured repository; keep your changes inside it",
}

PLAN_EXAMPLE = {"tasks": [
    {"id": "gather", "title": "Collect the relevant facts about X", "pool": "analysts", "dependsOn": [],
     "criteria": "A list of at least five sourced facts"},
    {"id": "draft", "title": "Write the report from the gathered facts", "pool": "writers", "worker": "writers:1",
     "dependsOn": ["gather"], "criteria": "A report of at most two pages covering every fact"},
]}
UPDATE_EXAMPLE = {
    "tasks": [{"id": "fix-links", "title": "Fix the broken links of the report", "pool": "writers",
               "dependsOn": ["draft"], "criteria": "No broken link is left"}],
    "actions": [{"action": "retry", "task": "gather", "worker": "analysts:2", "note": "Use the 2025 data"},
                {"action": "revise", "task": "draft", "note": "Shorten the introduction"}],
}


# ====================================================================== helpers
def clip(text: Any, limit: int) -> str:
    """`text` within `limit` characters (strictly), keeping its head and, when there is room, its tail."""
    text = "" if text is None else str(text)
    limit = max(int(limit), 0)
    if len(text) <= limit:
        return text
    marker = f"\n[... {len(text) - limit} characters omitted ...]\n"
    if limit < len(marker) + 40:
        return text[:max(limit - 1, 0)] + "…" if limit else ""
    keep = limit - len(marker)
    head = keep * 2 // 3
    return f"{text[:head]}{marker}{text[len(text) - (keep - head):]}"


def _show(value: Any) -> str:
    """A short, safe rendering of a value from a reply, for an error message."""
    try:
        return clip(repr(value), 80)
    except (RecursionError, ValueError):
        return "(unreadable value)"


def _snapshot(m: dict) -> dict:
    return m.get("snapshot") or {}


def _force(m: dict) -> dict:
    return _snapshot(m).get("force") or {}


STRUCTURED = ("workflow", "hybrid")


def _flow():
    from . import force_flow
    return force_flow


def structured(m: dict) -> bool:
    """Whether mission `m` follows its force's stages (workflow or hybrid orchestration); legacy forces never do."""
    f = _force(m)
    return f.get("orchestration") in STRUCTURED and bool(_flow().structured(f))


def _stages(m: dict) -> dict[str, dict]:
    return {s["id"]: s for s in _force(m).get("stages") or [] if isinstance(s, dict) and isinstance(s.get("id"), str)}


def _template(m: dict, tid: str | None) -> dict:
    for t in _snapshot(m).get("templates") or []:
        if t.get("id") == tid:
            return t
    return {}


def _role(m: dict, template: dict) -> str:
    names = _snapshot(m).get("roleNames") or {}
    return names.get(template.get("role") or "") or template.get("name") or "Agent"


def _pools(m: dict) -> dict[str, dict]:
    return {p["id"]: p for p in _force(m).get("pools") or []}


def _task(m: dict, tid: str) -> dict | None:
    return next((t for t in m.get("tasks") or [] if t.get("id") == tid), None)


def _result(task: dict) -> dict | None:
    """The attempt whose output is `task`'s result: for a submitted or accepted task its latest completed attempt
    (even with an empty output: a superseded or withdrawn earlier one never stands in for it), otherwise the latest
    attempt that produced output (preferring a completed one)."""
    if task.get("status") in ("submitted", "accepted"):
        done = [a for a in task.get("attempts") or [] if a.get("status") == "completed"]
        return done[-1] if done else None
    attempts = [a for a in task.get("attempts") or [] if a.get("output")]
    done = [a for a in attempts if a.get("status") == "completed"]
    return (done or attempts or [None])[-1]


def _event(m: dict, message: str) -> None:
    m.setdefault("events", []).append({"at": time.time(), "message": message})


def _targets(pool: dict) -> list[dict]:
    """The repository targets of `pool` ({id, repo, revision?, commit?}), the readable ones only."""
    got = pool.get("targets") if isinstance(pool, dict) else None
    return [t for t in got or [] if isinstance(t, dict) and isinstance(t.get("id"), str)]


def _repo_name(repo: Any) -> str:
    """The folder name of a target's repository: agents see target ids and names, never local paths."""
    return _cut(str(repo or "").rstrip("/").rpartition("/")[2], 60)


def target_text(target: dict) -> str:
    """A target as an agent is told about it: its id, repository name, revision and (frozen at launch) commit."""
    return f"`{target['id']}`" + _target_details(target)


def _target_details(target: dict) -> str:
    out = ""
    if _repo_name(target.get("repo")):
        out += f" repository `{_repo_name(target.get('repo'))}`"
    if target.get("revision"):
        out += f" at `{_cut(str(target['revision']), 80)}`"
    if target.get("commit"):
        out += f" (commit `{_cut(str(target['commit']), 64)}`)"
    return out


def task_target(m: dict, task: dict) -> dict | None:
    """The target `task` selected, as its pool in the mission's snapshot defines it."""
    tid = task.get("target")
    if not isinstance(tid, str) or not tid:
        return None
    pool = _pools(m).get(task.get("pool") or "") or {}
    return next((t for t in _targets(pool) if t["id"] == tid), {"id": tid})


def _owner(m: dict, pool: dict) -> str:
    parent = _pools(m).get(pool.get("reportsTo") or "")
    if parent:
        return f"pool `{parent['id']}` \"{parent.get('name', '')}\""
    return f"the manager ({_role(m, _template(m, _force(m).get('manager')))})"


# ====================================================================== budgeted composition
def _fill(needs: list[int], budget: int) -> list[int]:
    """Share `budget` among `needs` (water filling): small needs are met in full, large ones get equal shares."""
    out = [0] * len(needs)
    left = max(budget, 0)
    for k, i in enumerate(sorted(range(len(needs)), key=lambda i: needs[i])):
        out[i] = min(needs[i], left // (len(needs) - k))
        left -= out[i]
    return out


def _cut(text: str, size: int) -> str:
    """The start of `text` within `size` characters."""
    return text if len(text) <= size else (text[:size - 1] + "…" if size > 0 else "")


def _full(item: tuple[str, str, str]) -> int:
    key, detail, body = item
    return len(key) + (len(detail) + 1 if detail else 0) + (len(body) + 1 if body else 0)


def _least(item: tuple[str, str, str], detail_floor: int, excerpt: int = EXCERPT) -> int:
    """What an entry always keeps: its whole key (id and state), the start of its detail and a body excerpt."""
    key, detail, body = item
    return (len(key) + (min(len(detail), detail_floor) + 1 if detail and detail_floor else 0)
            + (min(len(body), excerpt) + 1 if body else 0))


def _entry(item: tuple[str, str, str], size: int, excerpt: int = EXCERPT) -> str:
    """One entry, `key detail` then `body` on the next line, within `size`: the key is never cut, the body gets at
    least an excerpt, the detail (a title, a note) gets what is left."""
    key, detail, body = item
    if _full(item) <= size:
        return key + (f" {detail}" if detail else "") + (f"\n{body}" if body else "")
    room = max(size - len(key), 0)
    b = min(len(body) + 1, max(excerpt + 1, room * 3 // 5), room) if body else 0
    d = min(len(detail) + 1, room - b) if detail else 0
    b = min(len(body) + 1, room - d) if body else 0
    out = key + (f" {_cut(detail, d - 1)}" if d > 1 else "")
    return out + (f"\n{clip(body, b - 1)}" if b > 1 else "")


def _entries(items: list[tuple[str, str, str]], budget: int, detail_floor: int = 0, excerpt: int = EXCERPT) -> str:
    """Every entry of `items` within `budget` (separators included): each first gets its least, then the rest is
    shared by water filling."""
    if not items:
        return ""
    least = [_least(i, detail_floor, excerpt) for i in items]
    extra = _fill([_full(i) - f for i, f in zip(items, least)], budget - (len(items) - 1) - sum(least))
    return "\n".join(_entry(i, f + x, excerpt) for i, f, x in zip(items, least, extra))


def _compose(parts: list[dict], limit: int = PROMPT_LIMIT) -> str:
    """Sections in order within `limit`. A part is {head, text, floor, prio} or {head, items, detail, prio}: a text
    part keeps at least `floor` characters, an item list keeps every entry's least (`_least`); the rest goes to
    parts by ascending `prio`. Parts without `prio` are fixed and kept whole (headers, phase instructions)."""
    parts = [p for p in parts if p.get("text") or p.get("items")]
    need, floor = [], []
    for p in parts:
        if "items" in p:
            gaps = len(p["items"]) - 1
            n = sum(_full(i) for i in p["items"]) + gaps
            f = sum(_least(i, p.get("detail", 0), p.get("excerpt", EXCERPT)) for i in p["items"]) + gaps
        else:
            n = len(p["text"])
            f = n if p.get("prio") is None else p.get("floor", 0)
        need.append(n)
        floor.append(min(n, f))
    overhead = sum(len(p["head"]) + 1 for p in parts if p.get("head")) + 2 * max(len(parts) - 1, 0)
    left = limit - overhead - sum(floor)
    if left < 0:
        # A dense board and a large resource map can exhaust the budget together. Shorten
        # excerpts before sacrificing any task key or the final instructions.
        smaller = [dict(p, detail=p.get('detail', 0) // 2, excerpt=p.get('excerpt', EXCERPT) // 2)
                   if 'items' in p else p for p in parts]
        if any('items' in p and (p.get('detail') or p.get('excerpt', EXCERPT)) for p in parts):
            return _compose(smaller, limit)
    sizes = list(floor)
    for i in sorted((i for i, p in enumerate(parts) if p.get("prio") is not None), key=lambda i: parts[i]["prio"]):
        extra = min(need[i] - floor[i], max(left, 0))
        sizes[i] += extra
        left -= extra
    out = []
    for p, size in zip(parts, sizes):
        body = (_entries(p["items"], size, p.get("detail", 0), p.get("excerpt", EXCERPT)) if "items" in p
                else clip(p["text"], size))
        out.append(f"{p['head']}\n{body}" if p.get("head") else body)
    return clip("\n\n".join(out), limit)


# ====================================================================== prompts
def _who(m: dict, tid: str | None, names: int | None = None) -> str:
    """A template as the manager tells it apart: its name, role title and (never shortened) workflow. `names` is
    None for the full form, else the compact form with the name and role title cut to `names` characters."""
    t = _template(m, tid)
    name, role, wf = str(t.get("name") or tid), _role(m, t), t.get("workflow") or "?"
    if names is None:
        return f"template \"{clip(name, 80)}\" (role {clip(role, 80)}, workflow `{wf}`)"
    return f"\"{_cut(name, names)}\"/{_cut(role, names)} `{wf}`"


def _focus(m: dict, tid: str | None) -> str:
    return _cut(" ".join(str(_template(m, tid).get("instructions") or "").split()), 160)


def _default_used(p: dict, overrides: list[tuple[int, str]]) -> bool:
    """Whether some slot of pool `p` runs its default template (not every slot is overridden)."""
    return len({n for n, _ in overrides if 1 <= n <= int(p.get("max") or 1)}) < int(p.get("max") or 1)


def _pool_key(m: dict, p: dict, depth: int, overrides: list[tuple[int, str]], names: int | None) -> str:
    """The never-cut line of a pool: its id, slots and the templates of its default and overridden slots. The full
    form names worker ids; the compact one prints the pool id once and slot numbers, and drops a default template
    that no slot uses."""
    pid, mx, mn, conc = p["id"], int(p.get("max") or 1), int(p.get("min") or 0), p.get("concurrency", 1)
    indent = "  " * depth
    if names is None:
        slots = (f"{mn} standing + {mx - mn} on-demand slot(s) `{pid}:1`..`{pid}:{mx}`" if mn else
                 f"{mx} on-demand slot(s) `{pid}:1`..`{pid}:{mx}`")
        default = f"; default {_who(m, p.get('template'))}" if _default_used(p, overrides) else ""
        return (f"{indent}- pool `{pid}`: {slots}, at most {conc} at a time{default}"
                + "".join(f"; `{pid}:{n}` is {_who(m, o)}" for n, o in overrides) + _target_ids(p))
    default = f" default {_who(m, p.get('template'), names)};" if _default_used(p, overrides) else ""
    return (f"{indent}- `{pid}` slots 1-{mx} ({mn} standing, {conc} at once):{default}"
            + "".join(f" {n}: {_who(m, o, names)};" for n, o in overrides)).rstrip(";") + _target_ids(p)


def _target_ids(p: dict) -> str:
    ids = [t["id"] for t in _targets(p)]
    if not ids:
        return ""
    if len(ids) == 1:
        return f"; target `{ids[0]}` (the default)"
    return "; target required, one of " + ", ".join(f"`{i}`" for i in ids)


ORG_KEYS = 16_000  # the never-cut pool lines switch to the compact form (with shorter names) beyond this


def _target_refs(m: dict) -> dict[tuple[str, str], str]:
    pairs = ((p['id'], t['id']) for p in _pools(m).values() for t in _targets(p))
    return {pair: f'R{i}' for i, pair in enumerate(pairs, 1)}


def organization(m: dict) -> list[tuple[str, str, str]]:
    """The reporting tree as entries: the manager, then each pool under the pool (or the manager) it reports to.
    An entry's key, kept whole under any prompt pressure, has the pool id, its slots and the template (name, role,
    workflow) of its default and overridden slots; the pool name and the focus lines may be shortened. When the full
    keys of a large organization exceed `ORG_KEYS`, compact keys with names cut ever shorter are used instead."""
    pools = _pools(m)
    children: dict[str, list[dict]] = {}
    for p in pools.values():
        parent = p.get("reportsTo") if p.get("reportsTo") in pools else ""
        children.setdefault(parent, []).append(p)
    rows: list[tuple[dict, int, list[tuple[int, str]]]] = []
    stack = [(p, 1) for p in reversed(children.get("", []))]
    seen: set[str] = set()
    while stack:
        p, depth = stack.pop()
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        overrides = sorted((int(n), o) for n, o in (p.get("overrides") or {}).items()
                           if str(n).isdigit() and o != p.get("template"))
        rows.append((p, depth, overrides))
        stack.extend((c, depth + 1) for c in reversed(children.get(p["id"], [])))
    manager = _force(m).get("manager")
    for names in (None, 60, 32, 16, 8):
        keys = [_pool_key(m, p, depth, ov, names) for p, depth, ov in rows]
        if sum(map(len, keys)) <= ORG_KEYS:
            break
    from .force_resource_context import pool_aliases
    aliases = pool_aliases(m)
    refs = _target_refs(m) if m.get('tasks') else {}
    out = [(f"- Manager (you): {_who(m, manager, names)}", "", "")]
    for key, (p, _, overrides) in zip(keys, rows):
        if refs and _targets(p):
            labels = [refs[p['id'], t['id']] for t in _targets(p)]
            key += f" [{', '.join(labels)}]"
        if aliases:
            key += f" [resources {aliases[p['id']]}]"
        # Focus of the templates in use only: the default (unless every slot is overridden), then each override.
        labelled = [("focus", p.get("template"))] if _default_used(p, overrides) else []
        labelled += [(f"`{p['id']}:{n}` focus" if names is None else f"slot {n} focus", o) for n, o in overrides]
        focus = [f"{label}: {text}" for label, tid in labelled if (text := _focus(m, tid))]
        focus += [f"target {target_text(t)}" for t in _targets(p)]
        out.append((key, f"\"{p.get('name', '')}\"", "\n".join(focus)))
    return out


ORG_HEAD = ("ORGANIZATION (assign each task to a pool, optionally to one exact worker `<pool>:<n>` to pick its "
            "template; automatic assignment prefers the previous worker if free, then the lowest free slot; "
            "standing slots are the first ones, on-demand slots start only when needed; a pool with repository "
            "targets works on the `target` its task names, by id; [R numbers] refer to targets in listed order)")


def _limits(m: dict) -> str:
    f = _force(m)
    used = len(m.get("tasks") or [])
    review = ("every successful submission waits for the user's acceptance; you cannot accept it"
              if f.get("review") else "successful submissions are accepted without the user's review"
              + approvals(m))
    return (f"- tasks: {used} of at most {f.get('maxTasks', 0)} used\n"
            f"- attempts per task: at most {f.get('maxAttempts', 1)}\n"
            f"- concurrent workers: at most {f.get('concurrency', 1)}\n"
            f"- review: {review}\n"
            f"- fail fast: {'yes, the first failure stops new work' if f.get('failFast') else 'no'}"
            + (f"\n- orchestration: {f.get('orchestration')} (the stages are mandatory gates; only the user "
               "retries, revises or approves their tasks)" if structured(m) else ""))


def approvals(m: dict) -> str:
    """The exception a structured force's approval stages make to a review that is off, or ''."""
    ids = [s["id"] for s in _stages(m).values() if s.get("approval")] if structured(m) else []
    if not ids:
        return ""
    return (", except the results of the stage(s) " + ", ".join(f"`{i}`" for i in ids)
            + ", which wait for the user's approval")


def _task_detail(task: dict) -> str:
    """Keep the expected result alongside the task title so reviewers can interpret the actual output."""
    title = clip(' '.join(str(task.get('title') or '').split()), TITLE_LIMIT)
    criteria = str(task.get('criteria') or '').strip()
    return title + (f"\n  Acceptance criteria: {clip(criteria, CRITERIA_LIMIT)}" if criteria else "")


def stage_items(m: dict) -> list[tuple[str, str, str]]:
    """One (key, detail, body) entry per stage of a structured force: its id, pool, pinned target / worker and
    prerequisites (kept whole); its title; then its criteria, artifacts and gate rules."""
    out = []
    after = _reduced(_stages(m))
    refs = stage_refs(m)
    for s in _stages(m).values():
        key = (f"- stage {refs[s['id']]} `{s['id']}` pool `{s.get('pool')}`"
               + (f" target `{s['target']}`" if s.get("target") else "")
               + (f" worker `{s['worker']}`" if s.get("worker") else "")
               + (f" after {_ranges(refs, after[s['id']])}" if after[s["id"]] else " (no prerequisite)"))
        body = [f"criteria: {clip(s['criteria'], CRITERIA_LIMIT)}"] if s.get("criteria") else []
        body += [f"{k}: {clip(s[k], 1000)}" for k in ("input", "output", "evidence") if s.get(k)]
        rules = []
        if s.get("approval"):
            rules.append("the user must approve its result")
        if s.get("retries"):
            rules.append(f"a failed attempt is retried automatically up to {s['retries']} time(s)")
        if s.get("rework"):
            rules.append(f"a `REWORK:` line in its result sends the work back to stage `{s['rework']}`")
        if rules:
            body.append("gate: " + "; ".join(rules))
        out.append((key, clip(" ".join(str(s.get("title") or "").split()), TITLE_LIMIT), "\n".join(body)))
    return out


def stage_refs(m: dict) -> dict[str, str]:
    """The numbered reference of each stage (`#1`.. in stage order): prerequisites and long stage lists use them
    instead of repeating stage ids."""
    return {sid: f"#{n}" for n, sid in enumerate(_stages(m), 1)}


def _ranges(refs: dict[str, str], ids: list[str]) -> str:
    """`ids` as stage references, consecutive ones joined into ranges (`#1-#16, #20`)."""
    nums = sorted({int(refs[i][1:]) for i in ids if i in refs})
    runs: list[list[int]] = []
    for n in nums:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ", ".join(f"#{a}" if a == b else f"#{a}-#{b}" for a, b in runs)


NAMES = 600  # characters of stage ids a list names in full; a longer list uses the stage references


def stage_names(m: dict, ids: list[str]) -> str:
    """Stages `ids` for an instruction: their ids when short, else their references (see `stage_refs`)."""
    named = ", ".join(f"`{i}`" for i in ids)
    return named if len(named) <= NAMES else _ranges(stage_refs(m), ids) + " (see WORKFLOW STAGES)"


def _reduced(stages: dict[str, dict]) -> dict[str, list[str]]:
    """Each stage's prerequisites without those implied by another one (a transitive reduction): the same order in
    far fewer words when stages depend on every earlier stage."""
    graph = {sid: [d for d in s.get("dependsOn") or [] if d in stages] for sid, s in stages.items()}
    up: dict[str, set[str]] = {}

    def ancestors(sid: str) -> set[str]:
        if sid not in up:
            seen, todo = set(), list(graph[sid])
            while todo:
                n = todo.pop()
                if n not in seen:
                    seen.add(n)
                    todo.extend(graph[n])
            up[sid] = seen
        return up[sid]

    return {sid: [d for d in deps if not any(d in ancestors(o) for o in deps if o != d)]
            for sid, deps in graph.items()}


STAGES_HEAD = ("WORKFLOW STAGES (set by the user; every stage is mandatory, a stage starts once all the stages it "
               "comes after are accepted, stages without prerequisites run in parallel)")


def _stage_of(m: dict, task: dict) -> dict:
    sid = task.get("stage")
    return _stages(m).get(sid) or {} if isinstance(sid, str) else {}


def _target_note(m: dict, task: dict) -> str:
    """`task`'s target as its pool defines it (bounded: id, repository name, revision, commit), or ''."""
    target = task_target(m, task)
    return f" target {target_text(target)}" if target else ""


def _board(m: dict, results_first: bool = False) -> list[tuple[str, str, str]]:
    """One (key, detail, body) entry per task: its id and state; its pool, worker, attempts, dependencies and
    title; then its error, feedback and output (the output first with `results_first`, so that a shortened entry
    keeps the start of its result rather than of its feedback)."""
    out = []
    refs = _target_refs(m)
    for t in m.get("tasks") or []:
        attempts = t.get("attempts") or []
        key = f"- `{t['id']}` [{t.get('status')}]"
        if selected := task_target(m, t):
            key += f" [{refs[t['pool'], selected['id']]}]"
        detail = ((f"stage `{t['stage']}`, " if t.get("stage") else "")
                  + f"pool `{t.get('pool')}`"
                  + (f" worker `{t['worker']}`" if t.get("worker") else "")
                  + _target_note(m, t)
                  + f", {len(attempts)} attempt(s)"
                  + (f", depends on {', '.join(t['dependsOn'])}" if t.get("dependsOn") else "")
                  + f": {_task_detail(t)}")
        body = []
        last = attempts[-1] if attempts else {}
        if t.get("status") == "submitted" and last.get("reviewRequired"):
            body.append("Only the user may accept this submission.")
        if t.get("status") in ("failed", "cancelled") and last.get("error"):
            body.append(f"error: {clip(last['error'], 600)}")
        if t.get("feedback"):
            body.append(f"feedback: {clip(t['feedback'], 600)}")
        r = _result(t) if t.get("status") in ("submitted", "accepted") else None
        if r:
            body.insert(0 if results_first else len(body), f"output: {r.get('output') or '(empty)'}")
        out.append((key, detail, "\n".join(body)))
    return out


def _previous_failure(m: dict, phase: str) -> str:
    """The rejection of the latest manager attempt of `phase`, if that attempt failed."""
    same = [a for a in m.get("manager") or [] if a.get("phase") == phase and a.get("status") != "running"]
    if not (same and same[-1].get("status") in ("failed", "rejected") and same[-1].get("error")):
        return ""
    again = ("Reply again with the final result as plain text." if phase == "summary" else
             "Correct these problems and reply again with the complete JSON.")
    return f"{clip(same[-1]['error'], 3000)}\n{again}"


def _notes(m: dict) -> list[tuple[str, str, str]]:
    """Project lessons recorded at launch and the user's messages (`m['notes']`, latest last)."""
    notes = [n.strip() for n in m.get("notes") or [] if isinstance(n, str) and n.strip()]
    return [("-", clip(n, 1500), "") for n in notes[-12:]]


NOTES_HEAD = "CONTEXT: PROJECT LESSONS AND MESSAGES FROM THE USER (latest last)"


def _single(m: dict) -> list[str]:
    """The stages on a rework loop (from a gate's `rework` stage through the gate): one task each."""
    stages = list(_stages(m).values())
    return list(dict.fromkeys(s for g in stages for s in _flow().segment(stages, g["id"])))


EXAMPLE_LIMIT = 6000  # characters of a hybrid example plan; beyond, it shows the first stages and lists the rest


def _example_task(m: dict, s: dict) -> dict:
    task = {"id": s["id"], "stage": s["id"], "title": _cut(" ".join(str(s.get("title") or "").split()), 80),
            "dependsOn": [], "criteria": _cut(" ".join(str(s.get("criteria") or "").split()), 80)}
    ids = [t["id"] for t in _targets(_pools(m).get(s.get("pool") or "") or {})]
    if not s.get("target") and len(ids) > 1:
        task["target"] = ids[0]  # required: the stage pins none and its pool has several
    return task


def needs_target(m: dict) -> list[str]:
    """The stages whose tasks must name a `target`: no pinned one, and a pool of several targets."""
    return [s["id"] for s in _stages(m).values()
            if not s.get("target") and len(_targets(_pools(m).get(s.get("pool") or "") or {})) > 1]


def hybrid_example(m: dict, limit: int = EXAMPLE_LIMIT) -> tuple[list[dict], str]:
    """Example tasks of a hybrid plan, one per stage (pool, pinned target and worker left to the stage; a required
    target filled in), and, when every stage does not fit in `limit` characters, the guidance naming what the shortened
    example leaves out."""
    stages = list(_stages(m).values())
    tasks = [_example_task(m, s) for s in stages]
    shown = len(tasks)
    while shown > 1 and len(json.dumps(tasks[:shown], indent=2)) > limit:
        shown -= 1
    if shown == len(tasks):
        return tasks, ""
    rest = [s["id"] for s in stages[shown:]]
    targeted = needs_target(m)
    note = (f"(The example shows {shown} of the {len(stages)} stages. Your plan must also cover every other stage: "
            + stage_names(m, rest) + "."
            + (" Tasks of the stages " + stage_names(m, targeted) + " must name a `target`."
               if targeted else "") + ")")
    return tasks[:shown], note


def _structured_job(m: dict, phase: str) -> str:
    mode = _force(m).get("orchestration")
    if phase == "update":
        return ("YOUR JOB\nThis mission follows the user's fixed workflow: you cannot add, retry, revise, accept or "
                "cancel tasks, and every stage gate (criteria, evidence, approval, retries, rework) is enforced by the "
                "system. Note anything the user should know in your final summary instead.\nReply with only the JSON "
                "object {\"tasks\": [], \"actions\": []}.")
    if phase != "plan":
        return ""
    if mode == "workflow":
        try:
            fixed = _flow().plan(copy.deepcopy(_force(m)))
        except service.ApiError:
            fixed = []
        return ("YOUR JOB\nThis mission follows the user's fixed workflow: one task per stage, exactly as defined. "
                "Reply with only this JSON object, unchanged:\n" + json.dumps({"tasks": fixed}))
    single = _single(m)
    example, note = hybrid_example(m)
    return ("YOUR JOB\nBreak the objective into tasks along the WORKFLOW STAGES above. Each task belongs to one stage "
            "(`stage`, required) and is done by one worker who sees only its own task, its stage's rules, the "
            "objective and the results of the tasks it depends on, so make titles self-contained and give verifiable "
            "acceptance criteria that refine the stage's criteria.\n"
            "Reply with only a JSON object (no prose) of the form:\n"
            + json.dumps({"tasks": example}, indent=2) + "\n" + (f"{note}\n" if note else "")
            + "Rules: every stage gets at least one task" + (
                " and the stages " + stage_names(m, single)
                + " (a rework loop) exactly one task each" if single else "")
            + "; `id` uses letters, digits, '-' or '_' (at most 64) and is unique; `pool` is the stage's pool "
            "(omit it to use the stage's); a stage's pinned `target` and `worker` apply to all of its tasks (omit "
            "them); otherwise `target` is a target id of that pool, required when the pool lists several targets"
            + (" (stages " + stage_names(m, needs_target(m)) + ")" if needs_target(m) else "")
            + "; `dependsOn` may only name tasks of the same stage or of an earlier stage, without a cycle; the system "
            "makes each task wait for every task of the stages its stage comes after, so you need not list those. "
            "This is your only plan: no tasks can be added later. `title` and `criteria` are at most 4000 "
            "characters.")


def _job(m: dict, phase: str) -> str:
    if phase != "summary" and structured(m):
        return _structured_job(m, phase)
    if phase == "plan":
        return ("YOUR JOB\nBreak the objective into tasks for the workers. Each task is done by one worker who sees "
                "only its own task, the objective and the results of the tasks it depends on, so make titles "
                "self-contained and give verifiable acceptance criteria. Tasks without dependencies run in parallel.\n"
                "Reply with only a JSON object (no prose) of the form:\n"
                + json.dumps(PLAN_EXAMPLE, indent=2) + "\n"
                "Rules: `id` uses letters, digits, '-' or '_' (at most 64) and is unique; `pool` is a pool id from "
                "the organization; `worker` is optional (an exact worker id of that pool); `target` is a target id of "
                "that pool, required when the pool lists several targets (its only target is the default) and not "
                "allowed when it lists none; `dependsOn` lists ids of "
                "other tasks and must not form a cycle; `title` and `criteria` are at most 4000 characters.")
    if phase == "update":
        review = _force(m).get("review")
        allowed = "retry, revise, cancelTask" + ("" if review else ", accept")
        return ("YOUR JOB\nReview the progress and the user's messages. You may add tasks and act on existing ones: "
                "`retry` a failed or cancelled task (optionally on another `worker`, of any pool unless the task or that pool has "
                "repository targets, or "
                "`\"worker\": \"\"` for any free worker, with a `note`), `revise` a submitted, accepted or failed task (the `note` tells the "
                "worker what to change), " + ("" if review else "`accept` a submitted task, ")
                + "`cancelTask` an unfinished task that is no longer needed. Failed tasks you leave alone wait for "
                f"the user.\nAllowed actions: {allowed}. Reply with only a JSON object (no prose) of the form:\n"
                + json.dumps(UPDATE_EXAMPLE, indent=2) + "\n"
                "Use {\"tasks\": [], \"actions\": []} when nothing needs to change.")
    return ("YOUR JOB\nWrite the final result of the mission for the user from the task results above: what was "
            "achieved against the objective, the key outputs, and anything left open. Reply in plain text "
            "(Markdown allowed), not JSON.")


def prompt(m: dict, phase: str) -> str:
    """The Text input of a manager attempt for `phase` ('plan', 'update' or 'summary')."""
    from . import force_resource_context as resources
    if phase not in ("plan", "update", "summary"):
        raise service.bad(f"unknown manager phase {phase!r}")
    manager = _template(m, _force(m).get("manager"))
    events = [("-", clip(e.get("message"), 300), "") for e in (m.get("events") or [])[-15:]]
    flow = structured(m)
    # A structured summary needs the results, not the team: the stage graph, the organization and the resource map
    # are left out, and every task keeps a larger share of its output.
    lean = flow and phase == "summary"
    board = _board(m, results_first=phase == "summary") if phase != "plan" or m.get("tasks") else []
    excerpt = max(EXCERPT, min(2000, (PROMPT_LIMIT - 24_000) // max(len(board), 1) // 2)) if lean else EXCERPT
    return _compose([
        {"text": f"TASK FORCE PHASE: {phase}\n"},
        {"text": f"You are the {_role(m, manager)}, the manager of the task force \"{_force(m).get('name', '')}\"."},
        {"head": "INSTRUCTIONS", "text": clip(manager.get("instructions"), 8000), "prio": 1, "floor": 1000},
        {"head": "OBJECTIVE", "text": clip(m.get("objective"), OBJECTIVE_LIMIT), "prio": 0, "floor": 2000},
        {"head": ORG_HEAD, "items": [] if lean else organization(m), "prio": 4, "detail": 20, "excerpt": 40},
        {"head": STAGES_HEAD, "items": stage_items(m) if flow and not lean else [], "prio": 1, "detail": 60,
         "excerpt": 200},
        {"head": resources.MAP_HEAD, "items": [] if lean else resources.slot_map(m), "prio": 3,
         "detail": resources.MAP_DETAIL},
        {"head": "LIMITS (set by the user, you cannot change them)", "text": _limits(m)},
        {"head": "TASKS", "items": board, "prio": 0 if lean else 2, "excerpt": excerpt},
        {"head": "RECENT EVENTS", "items": events if phase == "update" else [], "prio": 6, "detail": 40},
        {"head": NOTES_HEAD, "items": _notes(m), "prio": 3, "detail": 100},
        {"head": "YOUR PREVIOUS REPLY WAS REJECTED", "text": _previous_failure(m, phase), "prio": 0, "floor": 600},
        {"text": _job(m, phase)},
    ])


def work_prompt(m: dict, task: dict, attempt: dict) -> str:
    """The Text input of a worker attempt: role, objective, position, task, dependency results and own history."""
    template = _template(m, attempt.get("template"))
    pool = _pools(m).get(task.get("pool") or "") or {}
    position = (f"You belong to pool `{pool.get('id', task.get('pool'))}` \"{pool.get('name', '')}\" and report to "
                f"{_owner(m, pool)}.")
    reports = [p for p in _pools(m).values() if p.get("reportsTo") == pool.get("id")]
    if reports:
        position += " Pools reporting to you: " + ", ".join(f"`{p['id']}` \"{p.get('name', '')}\"" for p in reports)
        position += "."
    deps = []
    for d in (_task(m, i) for i in task.get("dependsOn") or []):
        if d:
            r = _result(d)
            key = f"- `{d['id']}` [{d.get('status')}]"
            detail = _task_detail(d)
            if selected := task_target(m, d):
                key += f" pool `{d['pool']}` target `{selected['id']}`"
                detail = f"{_target_details(selected).strip()}: {detail}"
            if r and (result := r.get("worktree")):
                detail += f" (submitted commit {result['commit']}" + (", uncommitted edits)" if result["dirty"] else ")")
            deps.append((key, detail, (r.get("output") if r else "") or "(no output)"))
    history = [a for a in task.get("attempts") or [] if a.get("id") != attempt.get("id")]
    lines = []
    for n, a in enumerate(history[-3:], max(len(history) - 2, 1)):
        lines.append(f"- attempt {n} by `{a.get('worker')}`: {a.get('status')}")
        if a.get("error"):
            lines.append(f"  error: {clip(a['error'], 800)}")
        if a.get("feedback"):
            lines.append(f"  feedback: {clip(a['feedback'], 1500)}")
    last = _result({"attempts": history})
    if last:
        lines.append(f"  latest output:\n{clip(last['output'], 6000)}")
    target = task_target(m, task)
    if target:  # a targeted task always works in a worktree of its target, whatever the template's workspace
        ws = (f"a dedicated Git worktree of the repository target {target_text(target)} on this task's own branch; "
              "keep your changes inside it")
    else:
        ws = WORKSPACES.get(template.get("workspace") or "scratch", WORKSPACES["scratch"])
    if target or template.get("workspace") == "worktree":
        ws += (". Only committed changes can reach dependent worktrees. Check your actual HEAD before testing"
               " and report any uncommitted changes")
    stage = _stage_of(m, task)
    return (_inert_compose if structured(m) else _compose)([
        {"text": f"You are a {_role(m, template)}, worker `{attempt.get('worker') or ''}` of the task force "
                 f"\"{_force(m).get('name', '')}\"."},
        {"head": "INSTRUCTIONS", "text": clip(template.get("instructions"), 8000), "prio": 2, "floor": 1000},
        {"head": "MISSION OBJECTIVE (context only; do just your task)", "text": clip(m.get("objective"),
                                                                                    OBJECTIVE_LIMIT),
         "prio": 3, "floor": 2000},
        {"head": "POSITION", "text": clip(position, 2000)},
        {"head": f"YOUR TASK (`{task.get('id')}`)", "text": clip(task.get("title"), TITLE_LIMIT), "prio": 0,
         "floor": 1000},
        {"head": "ACCEPTANCE CRITERIA", "text": clip(task.get("criteria"), CRITERIA_LIMIT), "prio": 1,
         "floor": 1000},
        {"head": f"WORKFLOW STAGE (`{stage.get('id')}`)", "text": stage_text(m, stage), "prio": 1, "floor": 1500},
        {"head": "REQUESTED CHANGES (address these first)",
         "text": clip(attempt.get("feedback") or task.get("feedback"), NOTE_LIMIT), "prio": 0, "floor": 1000},
        {"head": "RESULTS OF THE TASKS YOU DEPEND ON", "items": deps, "prio": 4},
        {"head": "EARLIER ATTEMPTS OF THIS TASK", "text": "\n".join(lines), "prio": 5, "floor": 500},
        {"head": NOTES_HEAD, "items": _notes(m), "prio": 6, "detail": 100},
        {"head": "WORKSPACE", "text": f"Your working directory is {ws}."
                                      + (f" Path: {attempt['workspace']}" if attempt.get("workspace") else "")},
        {"text": "Reply with your complete result for this task as text; it is what your manager and the tasks "
                 "that depend on yours will see. Start with one line: Task verdict: PASS, Task verdict: FAIL, "
                 "or Task verdict: BLOCKED. Use PASS only if all criteria were met. Explain the evidence or "
                 "what prevented completion."
                 + (" Include the `Evidence:` line your stage requires." if stage.get("evidence") else "")},
    ])


# A line a stage gate reads as a control line (`force_stage.check`: after invisible characters and surrounding
# whitespace are dropped, `REWORK:` or an optionally bulleted `Evidence:`), matched here case-insensitively, or as
# a code fence (``` or ~~~), which hides the lines after it from the gate until it is closed.
CONTROL = re.compile(r"(?:[-*+]\s+)?\**(?:Evidence\**\s*:|REWORK\s*:)|```|~~~", re.I)
QUOTED = "Context | "


def _control(line: str) -> bool:
    from .force_stage import INVISIBLE
    return bool(CONTROL.match(INVISIBLE.sub("", line).strip()))


def inert(text: str) -> str:
    """`text` with every line a gate would read as `Evidence:`, `REWORK:` or a code fence prefixed by `QUOTED`, so
    that quoted material (objective, feedback, earlier outputs, a cut resource with an unclosed fence) can neither be
    echoed back as a control line by example nor hide a genuine one. Other lines, code included, are kept as they
    are. Lines break as the gate breaks them (`str.splitlines`)."""
    if not text:
        return text
    lines = text.splitlines(keepends=True)
    if not any(map(_control, lines)):
        return text
    return "".join(QUOTED + line if _control(line) else line for line in lines)


def _inert_part(p: dict) -> dict:
    p = dict(p)
    if p.get("text"):
        p["text"] = inert(p["text"])
    if p.get("items"):
        p["items"] = [tuple(inert(x) for x in item) for item in p["items"]]
    return p


def _inert_compose(parts: list[dict], limit: int = PROMPT_LIMIT) -> str:
    """`_compose` of `parts` with no control line left anywhere, the cuts of the composition included, within
    `limit`."""
    parts = [_inert_part(p) for p in parts]
    room = limit
    for _ in range(4):
        out = inert(_compose(parts, room))
        if len(out) <= limit:
            return out
        room -= len(out) - limit
    return out[:limit]


def stage_text(m: dict, stage: dict) -> str:
    """What a worker of `stage` must know: its purpose and criteria, the artifacts it consumes and delivers, the
    evidence it must give and its gate (approval, rework). '' for a task outside any stage."""
    if not stage:
        return ""
    lines = [f"Stage: {clip(' '.join(str(stage.get('title') or '').split()), TITLE_LIMIT)}"]
    if stage.get("criteria"):
        lines.append(f"Stage criteria (your result must meet them): {clip(stage['criteria'], CRITERIA_LIMIT)}")
    if stage.get("input"):
        lines.append(f"Input you work from (in the results of the tasks you depend on): {clip(stage['input'], 1000)}")
    if stage.get("output"):
        lines.append(f"Output you must deliver (a non-empty result is required): {clip(stage['output'], 1000)}")
    if stage.get("evidence"):
        lines.append(f"Evidence required: {clip(stage['evidence'], 1000)}\nYour reply must contain a line that "
                     "starts with `Evidence:` followed by that evidence; without it the attempt fails.")
    if stage.get("approval"):
        lines.append("The user reviews and must approve your result before the next stages start.")
    if stage.get("rework"):
        back = _stages(m).get(stage["rework"]) or {}
        lines.append(f"You are the gate for stage `{stage['rework']}`"
                     + (f" ({clip(' '.join(str(back.get('title') or '').split()), TITLE_LIMIT)})" if back else "")
                     + ": if that work must be redone, put a line of its own `REWORK: <reason>` in your reply; the "
                     "work then goes back to that stage with your reason, and the stages in between run again. Do not "
                     "write such a line otherwise.")
    return "\n".join(lines)


# ====================================================================== replies
WORKER_N = re.compile(r"[0-9]{1,3}")
READ_ERRORS = (ValueError, TypeError, KeyError, AttributeError, RecursionError)


def _problems(problems: list[tuple[str, str]], what: str):
    shown = problems[:20]
    text = "; ".join(f"{loc}: {msg}" if loc else msg for loc, msg in shown)
    if len(problems) > len(shown):
        text += f"; and {len(problems) - len(shown)} more"
    return service.rejected(f"The manager's {what} was rejected: {text}", code="bad_manager_reply",
                            diagnostics=[{"severity": "error", "location": loc, "message": msg} for loc, msg in shown])


def _loads(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def parse_json(output: str, what: str) -> dict:
    """The JSON object of a manager reply: the whole reply, a fenced block or the first object in prose."""
    text = (output or "").strip()
    if not text:
        raise _problems([("", "the reply is empty; reply with a JSON object")], what)
    if len(text) > REPLY_LIMIT:
        raise _problems([("", f"the reply is longer than {REPLY_LIMIT} characters")], what)
    candidates = [text] + [b.strip() for b in re.findall(r"```(?:json|JSON)?[ \t]*\n?(.*?)```", text, re.S)][:8]
    for c in candidates:
        value = _loads(c)
        if isinstance(value, list):
            value = {"tasks": value}
        if isinstance(value, dict):
            return value
    decoder = json.JSONDecoder()
    starts = [i for i, ch in enumerate(text) if ch == "{"][:32]
    for i in starts:
        try:
            value, _ = decoder.raw_decode(text, i)
        except (ValueError, RecursionError):
            continue
        if isinstance(value, dict) and ("tasks" in value or "actions" in value):
            return value
    raise _problems([("", "no JSON object found; reply with only a JSON object such as "
                          + json.dumps({"tasks": [PLAN_EXAMPLE["tasks"][0]]}))], what)


def _worker(pool: dict, value: Any) -> str | bool:
    """A normalized worker id of `pool` ('' / None = any), or False if invalid."""
    if value in (None, ""):
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return False
    raw = str(value).strip()
    n = raw[len(pool["id"]) + 1:] if raw.startswith(pool["id"] + ":") else raw
    if not WORKER_N.fullmatch(n) or not 1 <= int(n) <= int(pool.get("max") or 1):
        return False
    return f"{pool['id']}:{int(n)}"


def _pool_of(m: dict, value: Any) -> dict | None:
    pools = _pools(m)
    if value in (None, "") and len(pools) == 1:
        return next(iter(pools.values()))
    if isinstance(value, str):
        if value in pools:
            return pools[value]
        by_name = [p for p in pools.values() if (p.get("name") or "").casefold() == value.strip().casefold()]
        if len(by_name) == 1:
            return by_name[0]
    return None


def _reassign(m: dict, task: dict, value: Any) -> str | bool:
    """The worker a retry / revise moves `task` to: '' (any free worker), a slot of the task's pool given by number,
    or an exact worker id of any pool; False if invalid."""
    if value == "":
        return ""
    pools = _pools(m)
    if isinstance(value, str) and ":" in value:
        pool = pools.get(value.split(":", 1)[0].strip())
    else:
        pool = pools.get(task.get("pool") or "")
    return _worker(pool, value) if pool else False


def _changed(m: dict, task: dict) -> str:
    """Why `task` differs from what the manager reviewed in its prompt (`reviewed` of the latest manager attempt:
    {task id: [status, latest attempt id or None, revision]}, revision 0 when an older entry lacks it), or '' when it is unchanged or nothing was recorded."""
    managers = m.get("manager") or []
    reviewed = managers[-1].get("reviewed") if managers else None
    if not isinstance(reviewed, dict):
        return ""
    attempts = task.get("attempts") or []
    now = [task.get("status"), attempts[-1].get("id") if attempts else None, task.get("revision", 0)]
    seen = reviewed.get(task["id"])
    if not isinstance(seen, (list, tuple)):
        return "the task was added after your prompt; act on it in a later update"
    seen = list(seen[:3])
    seen += [None, None, 0][len(seen):]  # an older entry has no revision: 0
    if seen != now:
        newer = len(seen) > 1 and seen[1] != now[1]
        return (f"the task changed since your prompt (it is now {now[0]}{', with a newer attempt' if newer else ''})"
                "; act on it in a later update")
    return ""


def _capacity(m: dict, raw: Any, what: str) -> None:
    """Reject an oversized task list before looking at its entries."""
    if not isinstance(raw, list):
        raise _problems([("tasks", "must be a list of task objects")], what)
    existing = len(m.get("tasks") or [])
    limit = int(_force(m).get("maxTasks") or 0)
    if existing + len(raw) > min(limit, MAX_ITEMS):
        raise _problems([("tasks", f"{len(raw)} new task(s) exceed the limit of {limit} tasks per mission "
                                   f"({existing} already exist); combine related work into fewer tasks")], what)


def specs(m: dict, raw: Any, what: str) -> list[dict]:
    """Normalized, validated task specs of a reply (raises listing every problem). For a structured mission the
    specs are its one complete plan: each names its `stage` (in workflow mode, by default the stage of its id), takes the stage's pool,
    target and worker when it omits them, and the batch is checked and completed by `force_flow.plan`."""
    _capacity(m, raw, what)
    problems: list[tuple[str, str]] = []
    flow = structured(m)
    if flow and raw:
        raw = _pinned(m, raw, problems)
    existing = {t["id"] for t in m.get("tasks") or []}
    named = {str(x.get("id")) for x in raw if isinstance(x, dict) and isinstance(x.get("id"), (str, int))}
    pools = _pools(m)
    out: list[dict] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        loc = f"tasks[{i}]"
        if not isinstance(item, dict):
            problems.append((loc, "must be an object"))
            continue
        tid = item.get("id")
        if isinstance(tid, int) and not isinstance(tid, bool):
            tid = str(tid)
        if tid in (None, ""):
            tid = next(f"t{n}" for n in range(i + 1, i + 2 + 2 * MAX_ITEMS)
                       if f"t{n}" not in existing | seen | named)
        if not isinstance(tid, str) or not ID.fullmatch(tid):
            problems.append((f"{loc}.id", f"{_show(tid)} must be 1..64 letters, digits, '-' or '_'"))
            tid = f"#{i}"
        elif tid in existing or tid in seen:
            problems.append((f"{loc}.id", f"{tid!r} is already used by another task"))
        seen.add(tid)
        loc = f"tasks[{i}] ({tid})"
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            problems.append((f"{loc}.title", "is required"))
        elif len(title) > TITLE_LIMIT:
            problems.append((f"{loc}.title", f"is longer than {TITLE_LIMIT} characters"))
        criteria = item.get("criteria")
        if criteria is None:
            criteria = ""
        if not isinstance(criteria, str):
            problems.append((f"{loc}.criteria", "must be text"))
        elif len(criteria) > CRITERIA_LIMIT:
            problems.append((f"{loc}.criteria", f"is longer than {CRITERIA_LIMIT} characters"))
        pool = _pool_of(m, item.get("pool"))
        worker: str | bool = ""
        target = None
        if pool is None:
            problems.append((f"{loc}.pool", f"{_show(item.get('pool'))} is not a pool; use one of "
                                            + ", ".join(f"`{p}`" for p in pools)))
        else:
            worker = _worker(pool, item.get("worker"))
            if worker is False:
                problems.append((f"{loc}.worker", f"{_show(item.get('worker'))} is not a worker of pool "
                                                  f"`{pool['id']}`; use `{pool['id']}:1`..`{pool['id']}:"
                                                  f"{pool.get('max', 1)}` or omit it"))
            target = _target_of(pool, item.get("target"), f"{loc}.target", problems)
        deps = item.get("dependsOn", item.get("depends_on"))
        if deps is None:
            deps = []
        if isinstance(deps, (str, int)) and not isinstance(deps, bool):
            deps = [deps]
        if (not isinstance(deps, list) or len(deps) > MAX_ITEMS
                or not all(isinstance(d, (str, int)) and not isinstance(d, bool) for d in deps)):
            problems.append((f"{loc}.dependsOn", "must be a list of task ids"))
            deps = []
        deps = list(dict.fromkeys(str(d) for d in deps))
        if tid in deps:
            problems.append((f"{loc}.dependsOn", "a task cannot depend on itself"))
        spec = {"id": tid, "title": title.strip() if isinstance(title, str) else "",
                "pool": pool["id"] if pool else "", "dependsOn": deps,
                "criteria": criteria.strip() if isinstance(criteria, str) else ""}
        if worker:
            spec["worker"] = worker
        if target:
            spec["target"] = target
        if flow and isinstance(item.get("stage"), str):
            spec["stage"] = item["stage"]
        out.append(spec)
    known = existing | {s["id"] for s in out}
    for s in out:
        unknown = [clip(d, 70) for d in s["dependsOn"] if d not in known]
        if unknown:
            problems.append((f"tasks ({s['id']}).dependsOn", "unknown task(s) " + ", ".join(unknown[:10])))
    cycle = _cycle(out)
    if cycle:
        problems.append(("tasks", "dependencies form a cycle: " + " -> ".join(cycle)))
    if problems:
        raise _problems(problems, what)
    if flow and out:
        try:
            out = _flow().plan(copy.deepcopy(_force(m)), out)
        except service.ApiError as e:
            got = (e.details or {}).get("diagnostics") or []
            raise _problems([(d.get("location") or "", d.get("message") or "") for d in got]
                            or [(e.location or "", e.message)], what) from None
    return out


def _pinned(m: dict, raw: list, problems: list[tuple[str, str]]) -> list:
    """`raw` with each task's stage resolved and the stage's pool, target and worker filled in where the task omits
    them; a task of no stage, a later batch or a task contradicting its stage's pins is recorded in `problems`."""
    stages = _stages(m)
    workflow = _force(m).get("orchestration") == "workflow"  # one task per stage, by the stage's id
    if m.get("tasks"):
        problems.append(("tasks", "this mission follows a fixed workflow plan; no task can be added to it"))
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            out.append(item)
            continue
        item = dict(item)
        sid = item.get("stage")
        if workflow and sid in (None, "") and isinstance(item.get("id"), str) and item["id"] in stages:
            sid = item["stage"] = item["id"]
        loc = f"tasks[{i}]" + (f" ({item['id']})" if isinstance(item.get("id"), str) else "")
        stage = stages.get(sid) if isinstance(sid, str) else None
        if stage is None:
            problems.append((f"{loc}.stage", ("is required" if sid in (None, "") else f"{_show(sid)} is not a stage")
                             + "; use one of " + ", ".join(f"`{s}`" for s in stages)))
            out.append(item)
            continue
        pool = _pools(m).get(stage.get("pool") or "")
        if workflow:  # the stage is the task: what is left out is the stage's
            for key in ("title", "criteria", "dependsOn"):
                if item.get(key) in (None, "") and not (key == "dependsOn" and "depends_on" in item):
                    item[key] = copy.deepcopy(stage.get(key))
        if item.get("pool") in (None, ""):
            item["pool"] = stage.get("pool")
        elif pool is not None and _pool_of(m, item["pool"]) is not pool:
            problems.append((f"{loc}.pool", f"stage `{sid}` works in pool `{stage.get('pool')}`; use it or omit "
                                            "`pool`"))
        for key in ("target", "worker"):
            pin = stage.get(key)
            if not pin:
                continue
            given = item.get(key)
            if given in (None, ""):
                item[key] = pin
            elif (_worker(pool, given) if key == "worker" and pool else str(given).strip()) != pin:
                problems.append((f"{loc}.{key}", f"stage `{sid}` always uses {key} `{pin}`; omit `{key}`"))
        out.append(item)
    return out


def _target_of(pool: dict, value: Any, loc: str, problems: list[tuple[str, str]]) -> str | None:
    """The target id a spec of `pool` selects (its sole target by default; as `force_schedule.task_target` checks
    it), recording a problem when it is missing, unknown or given for a pool without targets."""
    if isinstance(value, str):
        value = value.strip()
    ids = [t["id"] for t in _targets(pool)]
    if value in (None, "") and len(ids) <= 1:
        return ids[0] if ids else None
    if isinstance(value, str) and value in ids:
        return value
    if not ids:
        problems.append((loc, f"pool `{pool['id']}` has no repository targets; omit `target`"))
    elif value in (None, ""):
        problems.append((loc, f"is required for pool `{pool['id']}`; use one of " + ", ".join(f"`{i}`" for i in ids)))
    else:
        problems.append((loc, f"{_show(value)} is not a target of pool `{pool['id']}`; use one of "
                              + ", ".join(f"`{i}`" for i in ids)))
    return None


def _cycle(specs_: list[dict]) -> list[str]:
    """A dependency cycle among `specs_` (iterative depth-first search), or []."""
    graph = {s["id"]: [d for d in s["dependsOn"] if d != s["id"]] for s in specs_}
    state: dict[str, int] = {}
    for root in graph:
        if state.get(root):
            continue
        path, stack = [root], [iter(graph[root])]
        state[root] = 1
        while stack:
            nxt = next((d for d in stack[-1] if d in graph and state.get(d) != 2), None)
            if nxt is None:
                state[path.pop()] = 2
                stack.pop()
            elif state.get(nxt) == 1:
                return path[path.index(nxt):] + [nxt]
            else:
                state[nxt] = 1
                path.append(nxt)
                stack.append(iter(graph[nxt]))
    return []


def actions(m: dict, raw: Any, what: str) -> list[dict]:
    """Normalized, validated manager actions (only on existing tasks; never bypassing the user's review)."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _problems([("actions", "must be a list of action objects")], what)
    if len(raw) > MAX_ITEMS:
        raise _problems([("actions", f"{len(raw)} actions; at most {MAX_ITEMS} in one reply, one per task")], what)
    if raw and structured(m):
        raise _problems([("actions", "this mission follows a fixed workflow: its stage gates decide, and only the "
                                     "user retries, revises, accepts or cancels its tasks; reply with an empty list")],
                        what)
    f = _force(m)
    problems: list[tuple[str, str]] = []
    out: list[dict] = []
    targeted: set[str] = set()
    for i, item in enumerate(raw):
        loc = f"actions[{i}]"
        if not isinstance(item, dict):
            problems.append((loc, "must be an object"))
            continue
        kind = item.get("action")
        if not isinstance(kind, str) or kind not in MANAGER_ACTIONS:
            problems.append((f"{loc}.action", f"{_show(kind)} is not allowed; use one of "
                             + ", ".join(MANAGER_ACTIONS)))
            continue
        tid = item.get("task")
        task = _task(m, tid) if isinstance(tid, str) else None
        if task is None:
            problems.append((f"{loc}.task", f"{_show(tid)} is not an existing task"))
            continue
        loc = f"actions[{i}] ({kind} {task['id']})"
        if task["id"] in targeted:
            problems.append((loc, "only one action per task in one reply"))
            continue
        targeted.add(task["id"])
        status = task.get("status")
        note = item.get("note") or ""
        if not isinstance(note, str):
            problems.append((f"{loc}.note", "must be text"))
            note = ""
        if len(note) > NOTE_LIMIT:
            problems.append((f"{loc}.note", f"is longer than {NOTE_LIMIT} characters"))
        act: dict[str, Any] = {"action": kind, "task": task["id"]}
        if note.strip():
            act["note"] = note.strip()
        if kind in ("retry", "revise") and item.get("worker") is not None:
            worker = _reassign(m, task, item["worker"])
            if worker is False:
                problems.append((f"{loc}.worker", f"{_show(item['worker'])} is not a worker; use `<pool>:<n>` "
                                                  "of a pool of the organization, or \"\" for any free worker"))
            else:
                act["worker"] = worker  # '' = any free worker of the task's pool
                moved = worker.rpartition(":")[0] if worker else task.get("pool")
                if moved != task.get("pool") and (task.get("target") or _targets(_pools(m).get(moved) or {})):
                    problems.append((f"{loc}.worker", f"a task with a repository target stays in pool "
                                                      f"`{task.get('pool')}`, and a pool with targets only takes "
                                                      "its own tasks; choose a worker of that pool or add a new "
                                                      "task"))
        changed = _changed(m, task)
        if changed:
            problems.append((loc, changed))
        if kind == "retry":
            if status not in ("failed", "cancelled"):
                problems.append((loc, f"only a failed or cancelled task can be retried (it is {status})"))
            elif len(task.get("attempts") or []) >= int(f.get("maxAttempts") or 1):
                problems.append((loc, f"the task already used all {f.get('maxAttempts')} attempts; add a new, "
                                      "different task instead"))
        elif kind == "revise":
            if status not in ("submitted", "accepted", "failed"):
                problems.append((loc, f"only a submitted, accepted or failed task can be revised (it is {status})"))
            elif not act.get("note"):
                problems.append((f"{loc}.note", "say what the worker should change"))
            elif len(task.get("attempts") or []) >= int(f.get("maxAttempts") or 1):
                problems.append((loc, f"the task already used all {f.get('maxAttempts')} attempts"))
        elif kind == "accept":
            if f.get("review"):
                problems.append((loc, "the user reviews every submission of this force; leave it for the user"))
            elif task.get("attempts") and task["attempts"][-1].get("reviewRequired"):
                problems.append((loc, "only the user can accept a report flagged for review"))
            elif status != "submitted":
                problems.append((loc, f"only a submitted task can be accepted (it is {status})"))
        elif kind == "cancelTask" and status not in OPEN:
            problems.append((loc, f"the task is already {status}"))
        out.append(act)
    if problems:
        raise _problems(problems, what)
    return out


def _read(m: dict, phase: str, output: str, what: str) -> tuple[list[dict], list[dict]]:
    body = parse_json(output, what)
    if phase == "plan" and "tasks" not in body:
        raise _problems([("tasks", "is required: a list of task objects")], what)
    raw = body.get("tasks")
    new = specs(m, [] if raw is None else raw, what)
    acts = actions(m, body.get("actions"), what) if phase == "update" else []
    if phase == "plan" and not new:
        raise _problems([("tasks", "the plan needs at least one task")], what)
    return new, acts


def apply(m: dict, phase: str, output: str) -> None:
    """Apply a successful manager reply of `phase` to mission `m` atomically (raises ApiError for a bad reply and
    leaves `m` unchanged)."""
    from . import force_schedule

    if phase == "summary":
        text = (output or "").strip()
        if text.startswith("{"):
            value = _loads(text)
            if isinstance(value, dict) and isinstance(value.get("summary"), str):
                text = value["summary"].strip()
        if not text:
            raise _problems([("", "the summary is empty; reply with the final result as plain text")], "summary")
        m["result"] = clip(text, RESULT_LIMIT)
        m["status"] = "completed"
        _event(m, "Manager wrote the final summary")
        return
    if phase not in ("plan", "update"):
        raise service.bad(f"unknown manager phase {phase!r}")
    what = "plan" if phase == "plan" else "update"
    try:
        new, acts = _read(m, phase, output, what)
    except READ_ERRORS as e:
        raise _problems([("", f"the reply could not be read ({type(e).__name__}); reply with a JSON object "
                              "of the documented form")], what) from e
    work = copy.deepcopy(m)
    try:
        if new:
            force_schedule.add_tasks(work, new)
        for a in acts:
            force_schedule.action(work, a)
    except service.ApiError as e:
        raise _problems([("", e.message)], what) from e
    work["status"] = "running"
    if phase == "plan":
        _event(work, f"Manager planned {len(new)} task(s)")
    else:
        done = [f"added {len(new)} task(s)"] if new else []
        done += [f"{a['action']} {a['task']}" for a in acts]
        _event(work, "Manager update: " + (", ".join(done) if done else "no changes"))
        failed = [t["id"] for t in work.get("tasks") or [] if t.get("status") == "failed"]
        if failed:
            work["status"] = "attention"
            _event(work, "Waiting for the user: failed task(s) " + ", ".join(failed))
    m.clear()
    m.update(work)
