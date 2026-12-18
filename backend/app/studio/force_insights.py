"""Task force insights: what a project's mission history says about its forces, templates and roles, improvement
suggestions drawn from those measurements, and the lessons the owner curates for future launches.

Nothing here feeds a mission by itself. History is only read and summarised for the owner; a lesson reaches a launch
(`context`) only after the owner has written or edited it and switched it on. Every count is computed over the
missions actually read (the newest `SCAN` of the project) and each rate carries its sample, so the UI never shows a
number without its basis. Suggestions need a minimum sample and quote the evidence (mission, task, attempt) they rest
on.
"""

from __future__ import annotations

import json
from statistics import median
from typing import Any

from . import service

SCAN = 500  # newest missions analysed per request
HISTORY = 30  # missions offered for curation
EVIDENCE = 5  # quotes per suggestion
EXCERPT = 280
OBJECTIVE = 160
RESULT = 600
SNIPPETS = 6
MAX_LESSONS = 100
MAX_ENABLED = 12
MAX_BODY = 1000
CONTEXT_CHARS = 6000
MIN_ATTEMPTS = 4  # finished work attempts before a template's failure rate is judged
MIN_REVIEWS = 3  # completed submissions before a revision rate is judged
MIN_MISSIONS = 3  # missions before a force-level pattern is judged
TERMINAL = ("completed", "failed", "cancelled")
ACTIONS = ("add", "edit", "remove")
MANAGER_FAILED = ("failed", "rejected")  # a run that failed, or a reply the scheduler could not apply


# ====================================================================== small helpers
def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _str(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _cut(text: Any, n: int = EXCERPT) -> str:
    s = " ".join(_str(text).split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _median(values: list[float]) -> float | None:
    return round(median(values), 1) if values else None


def _duration(a: dict[str, Any]) -> float | None:
    s, e = _num(a.get("started")), _num(a.get("ended"))
    return e - s if s is not None and e is not None and e >= s else None


def _evidence(m: dict[str, Any], task: dict[str, Any] | None = None, attempt: dict[str, Any] | None = None,
              text: Any = "") -> dict[str, Any]:
    ev: dict[str, Any] = {"mission": m["id"], "objective": _cut(m.get("objective"), OBJECTIVE)}
    if task is not None:
        ev["task"] = _str(task.get("id"))
        ev["taskTitle"] = _cut(task.get("title"), OBJECTIVE)
    if attempt is not None:
        ev["attempt"] = _str(attempt.get("id"))
        if _str(attempt.get("run")):
            ev["run"] = attempt["run"]
    if _str(text).strip():
        ev["text"] = _cut(text)
    return ev


def _missions(db, project: str) -> tuple[list[dict[str, Any]], int, int]:
    total = db.execute("SELECT COUNT(*) FROM force_mission WHERE project_id=?", (project,)).fetchone()[0]
    rows = db.execute("SELECT mission_id,status,created,updated,body FROM force_mission WHERE project_id=? "
                      "ORDER BY updated DESC, mission_id LIMIT ?", (project, SCAN)).fetchall()
    out, unreadable = [], 0
    for r in rows:
        try:
            m = json.loads(r["body"])
        except (TypeError, ValueError):
            m = None
        if not isinstance(m, dict):
            unreadable += 1
            continue
        m = dict(m, id=r["mission_id"], status=r["status"] or _str(m.get("status")),
                 created=_num(r["created"]) or _num(m.get("created")) or 0.0,
                 updated=_num(r["updated"]) or _num(m.get("updated")) or 0.0)
        out.append(m)
    return out, total, unreadable


# ====================================================================== aggregation
def _template_stat(tid: str) -> dict[str, Any]:
    return {"id": tid, "name": tid, "role": "", "roleName": "", "workflow": "", "missions": set(), "attempts": 0,
            "completed": 0, "failed": 0, "cancelled": 0, "open": 0, "revisions": 0, "accepted": 0,
            "firstPass": 0, "managerTurns": 0, "managerFailures": 0, "durations": [], "failures": [],
            "feedback": [], "managerEvidence": [], "roleNames": []}


def _force_stat(fid: str) -> dict[str, Any]:
    return {"id": fid, "name": fid, "missions": 0, "completed": 0, "failed": 0, "cancelled": 0, "active": 0,
            "tasks": 0, "accepted": 0, "failedTasks": 0, "firstPass": 0, "exhausted": [], "managerTurns": 0,
            "managerFailures": [], "durations": [], "lastMission": None, "failedMissions": [], "pools": {},
            "withTasks": 0}


def _analyse(missions: list[dict[str, Any]]) -> dict[str, Any]:
    templates: dict[str, dict[str, Any]] = {}
    forces: dict[str, dict[str, Any]] = {}
    statuses: dict[str, int] = {}
    roles: dict[str, dict[str, Any]] = {}
    totals = dict(tasks=0, accepted=0, failedTasks=0, attempts=0, completedAttempts=0, failedAttempts=0,
                  cancelledAttempts=0, revisions=0, managerTurns=0, managerFailures=0)
    for m in missions:  # newest first: the first name seen for an id is its current one
        status = m["status"]
        statuses[status] = statuses.get(status, 0) + 1
        snap = _dict(m.get("snapshot"))
        force = _dict(snap.get("force"))
        role_names = _dict(snap.get("roleNames"))
        pinned = {_str(t.get("id")): t for t in map(_dict, _list(snap.get("templates"))) if _str(t.get("id"))}
        fid = _str(force.get("id")) or "(unknown)"
        f = forces.setdefault(fid, _force_stat(fid))
        if f["missions"] == 0:
            f["name"] = _str(force.get("name")) or fid
            f["lastMission"] = m["id"]
        f["missions"] += 1
        if status in TERMINAL:
            f[status] += 1
            span = m["updated"] - m["created"]
            if status == "completed" and span >= 0:
                f["durations"].append(span)
            if status == "failed":
                f["failedMissions"].append(_evidence(m, text=m.get("error")))
        else:
            f["active"] += 1
        max_attempts = _num(force.get("maxAttempts"))

        def tstat(tid: str) -> dict[str, Any]:
            t = templates.setdefault(tid, _template_stat(tid))
            p = _dict(pinned.get(tid))
            if not t["missions"] and p:
                t["name"] = _str(p.get("name")) or tid
                t["role"] = _str(p.get("role"))
                t["roleName"] = _str(role_names.get(t["role"]))
                t["workflow"] = _str(p.get("workflow"))
            name = _str(role_names.get(_str(p.get("role")))) or _str(p.get("role"))
            if name and name not in t["roleNames"]:
                t["roleNames"].append(name)
            t["missions"].add(m["id"])
            return t

        def rstat(tid: str) -> dict[str, Any] | None:  # the role this mission pinned for the template
            role = _str(_dict(pinned.get(tid)).get("role"))
            if not role:
                return None
            r = roles.setdefault(role, {"role": role, "name": _str(role_names.get(role)) or role, "templates": [],
                                        "attempts": 0, "completed": 0, "failed": 0, "revisions": 0})
            if tid not in r["templates"]:
                r["templates"].append(tid)
            return r

        tasks = [t for t in map(_dict, _list(m.get("tasks"))) if t]
        pool_ids = {_str(p.get("id")) for p in map(_dict, _list(force.get("pools"))) if _str(p.get("id"))}
        if tasks:
            f["withTasks"] += 1
            for pid in pool_ids:
                f["pools"].setdefault(pid, {"missions": 0, "tasks": 0})["missions"] += 1
        for task in tasks:
            totals["tasks"] += 1
            f["tasks"] += 1
            pool = _str(task.get("pool"))
            if pool in pool_ids:
                f["pools"][pool]["tasks"] += 1
            attempts = [a for a in map(_dict, _list(task.get("attempts"))) if a]
            work = [a for a in attempts if _str(a.get("phase")) in ("", "work")]
            for a in work:
                tid = _str(a.get("template")) or "(unknown)"
                t, r = tstat(tid), rstat(tid)
                t["attempts"] += 1
                totals["attempts"] += 1
                st = _str(a.get("status"))
                note = _str(a.get("revisionNote")).strip()  # set on the submission the revise decision was about
                if r is not None:
                    r["attempts"] += 1
                    r["completed"] += st == "completed"
                    r["failed"] += st == "failed"
                    r["revisions"] += bool(note) and st == "completed"
                if st == "completed":
                    t["completed"] += 1
                    totals["completedAttempts"] += 1
                    d = _duration(a)
                    if d is not None:
                        t["durations"].append(d)
                elif st == "failed":
                    t["failed"] += 1
                    totals["failedAttempts"] += 1
                    t["failures"].append(_evidence(m, task, a, a.get("error")))
                elif st == "cancelled":
                    t["cancelled"] += 1
                    totals["cancelledAttempts"] += 1
                else:
                    t["open"] += 1
                if note and st == "completed":
                    t["revisions"] += 1
                    totals["revisions"] += 1
                    t["feedback"].append(_evidence(m, task, a, note))
            tstatus = _str(task.get("status"))
            if tstatus == "accepted":
                totals["accepted"] += 1
                f["accepted"] += 1
                last = next((a for a in reversed(work) if _str(a.get("status")) == "completed"), None)
                if last is not None:
                    t = tstat(_str(last.get("template")) or "(unknown)")
                    t["accepted"] += 1
                    if len(work) == 1 and not last.get("reviewRequired"):
                        t["firstPass"] += 1
                        f["firstPass"] += 1
            elif tstatus == "failed":
                totals["failedTasks"] += 1
                f["failedTasks"] += 1
                if max_attempts and len(work) >= max_attempts:
                    last = work[-1] if work else None
                    f["exhausted"].append(_evidence(m, task, last, last.get("error") if last else ""))
        for a in map(_dict, _list(m.get("manager"))):
            if not a:
                continue
            totals["managerTurns"] += 1
            f["managerTurns"] += 1
            tid = _str(a.get("template")) or _str(force.get("manager"))
            t = tstat(tid or "(unknown)")
            t["managerTurns"] += 1
            if _str(a.get("status")) in MANAGER_FAILED:
                totals["managerFailures"] += 1
                t["managerFailures"] += 1
                ev = _evidence(m, None, a, a.get("error"))
                t["managerEvidence"].append(ev)
                f["managerFailures"].append(ev)
    return {"templates": templates, "forces": forces, "statuses": statuses, "totals": totals, "roles": roles}


def _roles(roles: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    for r in roles.values():
        r["failureRate"] = _rate(r["failed"], r["completed"] + r["failed"])
        r["revisionRate"] = _rate(r["revisions"], r["completed"])
    return sorted(roles.values(), key=lambda r: (-r["attempts"], r["name"]))


def _suggestions(templates: dict[str, dict[str, Any]], forces: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(sid, severity, kind, target, title, detail, label, value, sample, evidence):
        out.append({"id": sid, "severity": severity, "target": {"kind": kind, "id": target["id"],
                                                                "name": target["name"]},
                    "title": title, "detail": detail,
                    "metric": {"label": label, "value": value, "sample": sample}, "evidence": evidence[:EVIDENCE]})

    for t in templates.values():
        finished = t["completed"] + t["failed"]
        rate = _rate(t["failed"], finished)
        if finished >= MIN_ATTEMPTS and t["failed"] * 5 >= finished * 2:  # at least 40 %
            add(f"template-failures:{t['id']}", "warning", "template", t, f"{t['name']} often fails",
                f"{t['failed']} of {finished} finished work attempts failed. Read the errors below: if they share "
                "a cause, state the missing context or constraint in the template instructions, or pin a workflow "
                "revision that handles it.", "failure rate", rate, finished, t["failures"])
        rev = _rate(t["revisions"], t["completed"])
        if t["completed"] >= MIN_REVIEWS and t["revisions"] * 3 >= t["completed"]:  # at least a third
            add(f"template-revisions:{t['id']}", "warning" if t["revisions"] * 2 >= t["completed"] else "info", "template", t,
                f"Work from {t['name']} is often sent back",
                f"{t['revisions']} of {t['completed']} completed submissions received revision feedback. Move the "
                "recurring expectations into the template instructions or the tasks' acceptance criteria, or save "
                "them as a lesson below.", "revision rate", rev, t["completed"], t["feedback"])
        turns, failed = t["managerTurns"], t["managerFailures"]
        if turns >= MIN_REVIEWS and failed * 3 >= turns:
            add(f"manager-failures:{t['id']}", "warning", "template", t, f"Manager turns of {t['name']} often fail",
                f"{failed} of {turns} manager turns failed. Keep a complete JSON reply example in the manager "
                "instructions and check that the pinned workflow returns plain text.", "manager failure rate",
                _rate(failed, turns), turns, t["managerEvidence"])
    for f in forces.values():
        done = f["completed"] + f["failed"] + f["cancelled"]
        rate = _rate(f["failed"], done)
        if done >= MIN_MISSIONS and f["failed"] * 2 >= done:
            add(f"force-failures:{f['id']}", "warning", "force", f, f"Missions of {f['name']} often fail",
                f"{f['failed']} of {done} finished missions failed. Compare the mission errors below; consider "
                "narrower objectives or a hand-written task plan.", "mission failure rate", rate, done,
                f["failedMissions"])
        if len(f["exhausted"]) >= 2:
            add(f"force-exhausted:{f['id']}", "warning", "force", f, f"Tasks of {f['name']} run out of attempts",
                f"{len(f['exhausted'])} tasks failed after using every allowed attempt. Split such tasks, sharpen "
                "their acceptance criteria or assign a stronger template; raise the attempt limit only when the "
                "errors are transient.", "exhausted tasks", len(f["exhausted"]), f["tasks"], f["exhausted"])
        for pid, p in sorted(f["pools"].items()):
            if p["missions"] >= MIN_MISSIONS and p["tasks"] == 0:
                add(f"pool-unused:{f['id']}:{pid}", "info", "force", f, f"Pool {pid} of {f['name']} is never used",
                    f"No task was assigned to pool {pid} in {p['missions']} missions that had tasks. Lower its "
                    "maximum or remove it to keep the plan focused.", "missions without work", p["missions"],
                    p["missions"], [])
    rank = {"warning": 0, "info": 1}
    return sorted(out, key=lambda s: (rank[s["severity"]], -s["metric"]["sample"], s["id"]))


def _history(missions: list[dict[str, Any]], lesson_count: dict[str, int]) -> list[dict[str, Any]]:
    out = []
    for m in missions[:HISTORY]:
        snippets = []
        tasks = [t for t in map(_dict, _list(m.get("tasks"))) if t]
        for task in tasks:
            for a in map(_dict, _list(task.get("attempts"))):
                if _str(a.get("revisionNote")).strip():
                    snippets.append({"kind": "feedback", "task": _str(task.get("id")), "text": _cut(a["revisionNote"])})
                if _str(a.get("status")) == "failed" and _str(a.get("error")).strip():
                    snippets.append({"kind": "error", "task": _str(task.get("id")), "text": _cut(a["error"])})
        for a in map(_dict, _list(m.get("manager"))):  # kept after the mission recovered
            if _str(a.get("status")) in MANAGER_FAILED and _str(a.get("error")).strip():
                snippets.append({"kind": "manager", "text": _cut(a["error"])})
        if _str(m.get("error")).strip():
            snippets.append({"kind": "error", "text": _cut(m["error"])})
        force = _dict(_dict(m.get("snapshot")).get("force"))
        item = {"id": m["id"], "objective": _cut(m.get("objective"), OBJECTIVE), "status": m["status"],
                "forceName": _str(force.get("name")), "created": m["created"], "updated": m["updated"],
                "tasks": len(tasks), "accepted": sum(1 for t in tasks if t.get("status") == "accepted"),
                "failedTasks": sum(1 for t in tasks if t.get("status") == "failed"),
                "snippets": snippets[:SNIPPETS], "lessons": lesson_count.get(m["id"], 0)}
        if _str(m.get("result")).strip():
            item["result"] = _cut(m["result"], RESULT)
        out.append(item)
    return out


def _lessons(db, project: str) -> list[dict[str, Any]]:
    rows = db.execute("SELECT l.lesson_id,l.mission_id,l.body,l.enabled,l.created,m.status,m.body AS mbody "
                      "FROM force_lesson l LEFT JOIN force_mission m ON m.mission_id=l.mission_id "
                      "AND m.project_id=l.project_id WHERE l.project_id=? ORDER BY l.created DESC, l.lesson_id",
                      (project,)).fetchall()
    out = []
    for r in rows:
        lesson = {"id": r["lesson_id"], "mission": r["mission_id"] or None, "body": r["body"],
                  "enabled": bool(r["enabled"]), "created": r["created"]}
        if r["mission_id"]:
            try:
                objective = _dict(json.loads(r["mbody"])).get("objective") if r["mbody"] else None
            except ValueError:
                objective = None
            lesson["missionStatus"] = r["status"]
            lesson["missionObjective"] = _cut(objective, OBJECTIVE) if objective else None
        out.append(lesson)
    return out


def _public(stat: dict[str, Any], drop: tuple[str, ...]) -> dict[str, Any]:
    return {k: v for k, v in stat.items() if k not in drop}


# ====================================================================== API
def insights(db, actor: str, project: str) -> dict[str, Any]:
    service.require_cap(db, actor, project, "read")
    missions, total, unreadable = _missions(db, project)
    a = _analyse(missions)
    lessons = _lessons(db, project)
    counts: dict[str, int] = {}
    for lesson in lessons:
        if lesson["mission"]:
            counts[lesson["mission"]] = counts.get(lesson["mission"], 0) + 1
    templates = []
    for t in a["templates"].values():
        finished = t["completed"] + t["failed"]
        templates.append(dict(_public(t, ("missions", "durations", "failures", "feedback", "managerEvidence")),
                              missions=len(t["missions"]), failureRate=_rate(t["failed"], finished),
                              revisionRate=_rate(t["revisions"], t["completed"]),
                              firstPassRate=_rate(t["firstPass"], t["accepted"]),
                              medianSeconds=_median(t["durations"]), timed=len(t["durations"])))
    templates.sort(key=lambda t: (-(t["attempts"] + t["managerTurns"]), t["name"]))
    forces = []
    for f in a["forces"].values():
        forces.append(dict(_public(f, ("exhausted", "managerFailures", "durations", "failedMissions", "pools")),
                           exhausted=len(f["exhausted"]), managerFailures=len(f["managerFailures"]),
                           failureRate=_rate(f["failed"], f["completed"] + f["failed"] + f["cancelled"]),
                           acceptRate=_rate(f["accepted"], f["tasks"]),
                           medianSeconds=_median(f["durations"]), timed=len(f["durations"])))
    forces.sort(key=lambda f: (-f["missions"], f["name"]))
    return {
        "generated": service.now(),
        "scope": {"missions": total, "analyzed": len(missions), "unreadable": unreadable, "limit": SCAN,
                  "since": min((m["created"] for m in missions), default=None),
                  "until": max((m["updated"] for m in missions), default=None)},
        "statuses": a["statuses"], "totals": a["totals"], "forces": forces, "templates": templates,
        "roles": _roles(a["roles"]), "suggestions": _suggestions(a["templates"], a["forces"]),
        "lessons": lessons, "history": _history(missions, counts),
        "limits": {"lessons": MAX_LESSONS, "enabled": MAX_ENABLED, "body": MAX_BODY, "contextChars": CONTEXT_CHARS,
                   "minAttempts": MIN_ATTEMPTS, "minReviews": MIN_REVIEWS, "minMissions": MIN_MISSIONS},
    }


def _body_text(v: Any) -> str:
    if not isinstance(v, str) or not v.strip():
        raise service.bad("Write the lesson text.", location="body")
    text = v.strip()
    if len(text) > MAX_BODY:
        raise service.bad(f"A lesson holds at most {MAX_BODY} characters.", location="body")
    return text


def _check_enabled(db, project: str, length: int, lesson: str | None = None, newly: bool = True) -> None:
    """Whether one more (or a changed) included lesson of `length` characters keeps launches within the bounds."""
    count, used = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(body)),0) FROM force_lesson WHERE project_id=? "
                             "AND enabled=1 AND lesson_id!=?", (project, lesson or "")).fetchone()
    if newly and count >= MAX_ENABLED:
        raise service.rejected(f"At most {MAX_ENABLED} lessons can be included in launches. Switch one off first.",
                               "too_many_lessons", location="enabled")
    if used + length > CONTEXT_CHARS:
        raise service.rejected(f"Included lessons hold at most {CONTEXT_CHARS} characters together ({used} are "
                               f"used by the others). Shorten this lesson or switch another off.",
                               "lessons_too_long", location="body")


def update(db, actor: str, project: str, body: Any) -> dict[str, Any]:
    """Add, edit or remove one curated lesson: {requestId, action, lesson?, mission (add), body?, enabled?}."""
    service.require_cap(db, actor, project, "edit")
    if not isinstance(body, dict):
        raise service.bad("expected a JSON object")
    req = service.strip_key(body)

    def apply() -> dict[str, Any]:
        action = req.get("action")
        if action not in ACTIONS:
            raise service.bad("action must be add, edit or remove", location="action")
        enabled = req.get("enabled")
        if enabled is not None and not isinstance(enabled, bool):
            raise service.bad("enabled must be true or false", location="enabled")
        if action == "add":
            text = _body_text(req.get("body"))
            mission = req.get("mission")
            if not isinstance(mission, str) or not db.execute(
                    "SELECT 1 FROM force_mission WHERE mission_id=? AND project_id=?", (mission, project)).fetchone():
                raise service.missing("Choose the mission this lesson comes from.", "mission_not_found")
            if db.execute("SELECT COUNT(*) FROM force_lesson WHERE project_id=?", (project,)).fetchone()[0] \
                    >= MAX_LESSONS:
                raise service.rejected(f"A project keeps at most {MAX_LESSONS} lessons. Remove one first.",
                                       "too_many_lessons")
            if enabled:
                _check_enabled(db, project, len(text))
            lid = service.new_id()
            db.execute("INSERT INTO force_lesson(lesson_id,project_id,mission_id,body,enabled,created) "
                       "VALUES(?,?,?,?,?,?)", (lid, project, mission, text, 1 if enabled else 0, service.now()))
            return {"lesson": lid}
        lid = req.get("lesson")
        row = db.execute("SELECT enabled,body FROM force_lesson WHERE lesson_id=? AND project_id=?",
                         (lid, project)).fetchone() if isinstance(lid, str) else None
        if row is None:
            raise service.missing("lesson not found")
        if action == "remove":
            db.execute("DELETE FROM force_lesson WHERE lesson_id=?", (lid,))
            return {"lesson": lid}
        if "body" not in req and enabled is None:
            raise service.bad("nothing to change: give body or enabled")
        text = _body_text(req["body"]) if "body" in req else row["body"]
        on = bool(row["enabled"]) if enabled is None else enabled
        if on:
            _check_enabled(db, project, len(text), lid, newly=not row["enabled"])
        db.execute("UPDATE force_lesson SET body=?, enabled=? WHERE lesson_id=?", (text, 1 if on else 0, lid))
        return {"lesson": lid}

    ref = service.receipt(db, actor, f"force-insights:{project}", body.get("requestId"), req, apply)
    return dict(ref, lessons=_lessons(db, project))  # the receipt keeps a reference: a replay shows current lessons


def context(db, actor: str, project: str) -> list[str]:
    """The lessons the owner switched on, oldest first, bounded in number and total size, for a new mission's
    notes. Only curated text: never mission output itself."""
    service.require_cap(db, actor, project, "read")
    rows = db.execute("SELECT body FROM force_lesson WHERE project_id=? AND enabled=1 ORDER BY created, lesson_id "
                      "LIMIT ?", (project, MAX_ENABLED)).fetchall()
    notes, used = [], 0
    for r in rows:
        text = _str(r["body"]).strip()[:MAX_BODY]
        if not text or used + len(text) > CONTEXT_CHARS:
            continue
        notes.append(text)
        used += len(text)
    return notes
