"""Validate & Improve: rows of the main database (`vi_*`, docs/SCHEMA.md), their API views, history, request
receipts and change events. Synchronous; callers off the event loop use `asyncio.to_thread`."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any

from sqlalchemy import func, select

from . import improve_eval as ev
from .errors import ApiError
from .models import ViCandidate, ViCase, ViHistory, ViMessage, ViReceipt, ViResult, ViSession, ViTarget

ACTIVE = ("queued", "running", "awaiting_user")
OUTPUT_KEEP = 20_000  # characters of a run's output kept with its result
RECEIPT_DAYS = 30
RECEIPT_CLAIM_SECONDS = 1800  # an unfinished claim older than this was left by a request that died
ANY = object()  # results of any version (of the digest)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def now() -> float:
    return time.time()


def loads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def missing(what: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} not found")


def publish(ctx: Any, target_id: str, what: str) -> None:
    if getattr(ctx, "events", None) is not None:
        ctx.events.publish("global", {"type": "improve.changed", "target": target_id, "what": what})


# ====================================================================== targets
def target_dict(t: ViTarget) -> dict[str, Any]:
    return {"id": t.id, "ref": loads(t.ref_json, {}), "title": t.title, "agent": loads(t.agent_json, {}),
            "schedule": loads(t.schedule_json), "created": t.created, "updated": t.updated}


def open_target(ctx: Any, ref: dict[str, str], title: str) -> dict[str, Any]:
    key = ev.ref_key(ref)
    with ctx.db.write() as s:
        row = s.scalar(select(ViTarget).where(ViTarget.ref_key == key))
        if row is None:
            t = now()
            row = ViTarget(id=new_id("vt"), ref_key=key, ref_json=dumps(ref), kind=ref["kind"], store=ref.get("store"),
                           project=ref.get("project"), title=title or "", agent_json="{}", created=t, updated=t)
            s.add(row)
        elif title and row.title != title:
            row.title = title
        s.flush()
        return target_dict(row)


def get_target(ctx: Any, tid: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        row = s.get(ViTarget, tid)
        if row is None:
            raise missing("target")
        return target_dict(row)


def scheduled_targets(ctx: Any) -> list[dict[str, Any]]:
    """Every target with a schedule (no cap: the scheduler must see them all)."""
    with ctx.db.read() as s:
        return [target_dict(r) for r in s.scalars(select(ViTarget).where(ViTarget.schedule_json.is_not(None))
                                                   .order_by(ViTarget.id))]


def list_targets(ctx: Any, kind: str | None, store: str | None, project: str | None) -> list[dict[str, Any]]:
    q = select(ViTarget)
    if kind:
        q = q.where(ViTarget.kind == kind)
    if store:
        q = q.where(ViTarget.store == store)
    if project:
        q = q.where(ViTarget.project == project)
    with ctx.db.read() as s:
        return [target_dict(r) for r in s.scalars(q.order_by(ViTarget.updated.desc()).limit(200))]


def update_target(ctx: Any, tid: str, **fields: Any) -> dict[str, Any]:
    with ctx.db.write() as s:
        row = s.get(ViTarget, tid)
        if row is None:
            raise missing("target")
        if "title" in fields and fields["title"]:
            row.title = fields["title"]
        if "agent" in fields:
            row.agent_json = dumps(fields["agent"])
        if "schedule" in fields:
            row.schedule_json = dumps(fields["schedule"]) if fields["schedule"] is not None else None
        row.updated = now()
        s.flush()
        return target_dict(row)


def swap_schedule(ctx: Any, tid: str, expected: dict[str, Any], new: dict[str, Any],
                  keep: tuple[str, ...] = ()) -> str:
    """Compare-and-set a target's schedule in one write: "set" when it still is `expected`; otherwise, when it was
    edited meanwhile, only the `keep` fields of `new` (bookkeeping such as the last run) are merged into the edited
    schedule ("merged"); "gone" when it was removed (nothing is written)."""
    with ctx.db.write() as s:
        row = s.get(ViTarget, tid)
        cur = loads(row.schedule_json) if row is not None else None
        if cur is None:
            return "gone"
        if cur == expected:
            row.schedule_json = dumps(new)
            return "set"
        if not keep:
            return "edited"
        row.schedule_json = dumps(cur | {k: new[k] for k in keep if k in new})
        return "merged"


def session_errors(ctx: Any, sid: str) -> int:
    """How many case results of a session are errors (the case could not be run or scored)."""
    with ctx.db.read() as s:
        return s.scalar(select(func.count()).select_from(ViResult).where(ViResult.session_id == sid,
                                                                         ViResult.verdict == "error")) or 0


def session_unjudged(ctx: Any, sid: str) -> int:
    """How many case results of a session have a judged criterion without a verdict (its judge turn failed, did not
    happen or answered unknown): judged again rather than taken as the session's finding."""
    with ctx.db.read() as s:
        rows = s.scalars(select(ViResult.data_json).where(ViResult.session_id == sid))
        return sum(1 for d in rows if any(isinstance(c, dict) and c.get("basis") == "agent"
                                          and c.get("verdict") not in ("pass", "fail")
                                          for c in loads(d, {}).get("criteria") or []))


def touch(ctx: Any, tid: str) -> None:
    with ctx.db.write() as s:
        row = s.get(ViTarget, tid)
        if row is not None:
            row.updated = now()


def counts(ctx: Any, tid: str) -> dict[str, int]:
    with ctx.db.read() as s:
        cases = s.execute(select(ViCase.holdout, func.count()).where(ViCase.target_id == tid, ViCase.deleted.is_(False))
                          .group_by(ViCase.holdout)).all()
        msgs = s.scalar(select(func.count()).select_from(ViMessage).where(ViMessage.target_id == tid)) or 0
        sess = s.scalar(select(func.count()).select_from(ViSession).where(ViSession.target_id == tid)) or 0
    by = {bool(h): n for h, n in cases}
    return {"cases": by.get(False, 0) + by.get(True, 0), "holdouts": by.get(True, 0), "messages": msgs,
            "sessions": sess}


# ====================================================================== messages
def message_view(m: ViMessage) -> dict[str, Any]:
    d = loads(m.data_json, {})
    return {"id": m.id, "seq": m.seq, "role": m.role, "mode": m.mode, "status": m.status, "text": m.text,
            "error": m.error, "gaps": d.get("gaps") or [], "suggestedCases": d.get("suggestedCases") or [],
            "sessionId": m.session_id, "agent": d.get("agent"), "created": m.created}


def add_message(ctx: Any, tid: str, role: str, mode: str, status: str, text: str = "", *, data: dict | None = None,
                session_id: str | None = None, error: str | None = None) -> dict[str, Any]:
    with ctx.db.write() as s:
        m = _new_message(s, tid, role, mode, status, text, data or {})
        m.error, m.session_id = error, session_id
        s.flush()
        return message_view(m)


def update_message(ctx: Any, mid: str, **f: Any) -> dict[str, Any]:
    with ctx.db.write() as s:
        m = s.get(ViMessage, mid)
        if m is None:
            raise missing("message")
        for k in ("status", "text", "error"):
            if k in f:
                setattr(m, k, f[k])
        if "data" in f:
            m.data_json = dumps(loads(m.data_json, {}) | f["data"])
        s.flush()
        return message_view(m)


def get_message(ctx: Any, mid: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        m = s.get(ViMessage, mid)
        if m is None:
            raise missing("message")
        return message_view(m) | {"targetId": m.target_id}


def messages(ctx: Any, tid: str, after: int = 0, limit: int = 500, before: int | None = None
             ) -> tuple[list[dict[str, Any]], bool]:
    """(messages in order, whether older ones exist). Without `after`: the latest `limit` (before `before`, to page
    back); with it: the next `limit` after that seq (polling)."""
    with ctx.db.read() as s:
        q = select(ViMessage).where(ViMessage.target_id == tid)
        if after:
            rows = list(s.scalars(q.where(ViMessage.seq > after).order_by(ViMessage.seq).limit(limit)))
            return [message_view(m) for m in rows], False
        if before is not None:
            q = q.where(ViMessage.seq < before)
        rows = list(s.scalars(q.order_by(ViMessage.seq.desc()).limit(limit + 1)))
        more = len(rows) > limit
        return [message_view(m) for m in reversed(rows[:limit])], more


def recent_messages(ctx: Any, tid: str, n: int = 60) -> list[dict[str, Any]]:
    with ctx.db.read() as s:
        rows = list(s.scalars(select(ViMessage).where(ViMessage.target_id == tid).order_by(ViMessage.seq.desc())
                              .limit(n)))
        return [message_view(m) for m in reversed(rows)]


def _pending(s: Any, tid: str) -> bool:
    return s.scalar(select(func.count()).select_from(ViMessage).where(
        ViMessage.target_id == tid, ViMessage.status == "pending", ViMessage.mode != "session")) > 0


def pending_reply(ctx: Any, tid: str) -> bool:
    with ctx.db.read() as s:
        return _pending(s, tid)


def _busy() -> ApiError:
    return ApiError(409, "agent_busy", "the agent is still answering the last message")


def _new_message(s: Any, tid: str, role: str, mode: str, status: str, text: str, data: dict) -> ViMessage:
    seq = (s.scalar(select(func.max(ViMessage.seq)).where(ViMessage.target_id == tid)) or 0) + 1
    m = ViMessage(id=new_id("vm"), target_id=tid, seq=seq, role=role, mode=mode, status=status, text=text,
                  data_json=dumps(data), created=now())
    s.add(m)
    s.flush()
    return m


def ask_agent(ctx: Any, tid: str, mode: str, text: str, data: dict[str, Any]) -> tuple[dict, dict]:
    """The user's message and the pending reply, in one write: refused (agent_busy) while another reply is pending,
    so two messages at once never both start the agent."""
    with ctx.db.write() as s:
        if _pending(s, tid):
            raise _busy()
        user = _new_message(s, tid, "user", mode, "done", text, {})
        rep = _new_message(s, tid, "agent", mode, "pending", "", data)
        return message_view(user), message_view(rep)


def claim_retry(ctx: Any, mid: str) -> tuple[dict[str, Any], str]:
    """A failed discussion reply back to pending, in one write: (the message, its question)."""
    with ctx.db.write() as s:
        m = s.get(ViMessage, mid)
        if m is None:
            raise missing("message")
        if m.role != "agent" or m.status != "failed" or m.mode == "session":
            raise ApiError(409, "not_retryable", "only a failed agent reply of the discussion can be retried")
        if _pending(s, m.target_id):
            raise _busy()
        m.status, m.error = "pending", None
        s.flush()
        return message_view(m), loads(m.data_json, {}).get("ask") or ""


# ====================================================================== cases
def case_view(c: ViCase, last: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"id": c.id, "targetId": c.target_id, "generation": c.generation, "title": c.title,
            "input": loads(c.input_json, {}), "criteria": loads(c.criteria_json, []), "holdout": c.holdout,
            "enabled": c.enabled, "notes": c.notes, "source": loads(c.source_json, {}), "last": last,
            "created": c.created, "updated": c.updated}


def cases(ctx: Any, tid: str, digest: str | None = None, version: Any = ANY) -> list[dict[str, Any]]:
    """The target's live cases, each with its latest baseline result on that version and digest (none without)."""
    with ctx.db.read() as s:
        rows = list(s.scalars(select(ViCase).where(ViCase.target_id == tid, ViCase.deleted.is_(False))
                              .order_by(ViCase.created)))
        last = latest_results(s, tid, digest, {c.id: c.generation for c in rows}, version) if digest else {}
        return [case_view(c, last.get(c.id)) for c in rows]


def get_case(ctx: Any, cid: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        c = s.get(ViCase, cid)
        if c is None or c.deleted:
            raise missing("case")
        return case_view(c)


def add_case(ctx: Any, tid: str, draft: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    with ctx.db.write() as s:
        n = s.scalar(select(func.count()).select_from(ViCase).where(ViCase.target_id == tid,
                                                                    ViCase.deleted.is_(False))) or 0
        if n >= CASES_LIMIT:
            raise ApiError(409, "too_many_cases", f"a target keeps at most {CASES_LIMIT} cases")
        t = now()
        c = ViCase(id=new_id("vc"), target_id=tid, generation=1, title=draft["title"],
                   input_json=dumps(draft["input"]), criteria_json=dumps(draft["criteria"]), holdout=draft["holdout"],
                   enabled=draft["enabled"], notes=draft["notes"], source_json=dumps(source), deleted=False,
                   created=t, updated=t)
        s.add(c)
        _history(s, tid, "case", {"caseId": c.id, "summary": f"Case added: {c.title}"
                                  + (" (holdout)" if c.holdout else "")})
        s.flush()
        return case_view(c)


CASES_LIMIT = 100


def update_case(ctx: Any, cid: str, generation: Any, draft: dict[str, Any]) -> dict[str, Any]:
    with ctx.db.write() as s:
        c = s.get(ViCase, cid)
        if c is None or c.deleted:
            raise missing("case")
        if generation != c.generation:
            raise ApiError(409, "stale_case", "the case was changed since it was read; reload it",
                           {"generation": c.generation})
        c.title, c.input_json, c.criteria_json = draft["title"], dumps(draft["input"]), dumps(draft["criteria"])
        c.holdout, c.enabled, c.notes = draft["holdout"], draft["enabled"], draft["notes"]
        c.generation += 1
        c.updated = now()
        s.flush()
        return case_view(c)


def delete_case(ctx: Any, cid: str) -> str:
    with ctx.db.write() as s:
        c = s.get(ViCase, cid)
        if c is None or c.deleted:
            raise missing("case")
        c.deleted, c.updated = True, now()
        _history(s, c.target_id, "case", {"caseId": c.id, "summary": f"Case removed: {c.title}"})
        return c.target_id


def cases_digest(cs: list[dict[str, Any]]) -> str:
    return ev.digest(sorted((c["id"], c["generation"], c["enabled"], c["holdout"]) for c in cs))


# ====================================================================== results
def result_view(r: ViResult) -> dict[str, Any]:
    d = loads(r.data_json, {})
    return {"id": r.id, "caseId": r.case_id, "caseGeneration": r.case_generation, "holdout": r.holdout,
            "subject": r.subject, "candidateId": r.candidate_id, "sessionId": r.session_id, "version": d.get("version"),
            "digest": r.digest, "execution": d.get("execution") or {}, "verdict": r.verdict,
            "criteria": d.get("criteria") or [], "synthetic": bool(d.get("synthetic")), "exit": d.get("exit"),
            "usage": d.get("usage") or {}, "errors": d.get("errors") or [], "output": d.get("output"),
            "agent": d.get("agent"), "created": r.created}


def _vid(v: Any) -> str | None:
    return None if v is None else str(v)


def latest_results(s: Any, tid: str, digest: str, gens: dict[str, int], version: Any = ANY
                   ) -> dict[str, dict[str, Any]]:
    """The latest baseline result of each case (at its current generation) on that digest and version."""
    out: dict[str, dict[str, Any]] = {}
    rows = s.scalars(select(ViResult).where(ViResult.target_id == tid, ViResult.digest == digest,
                                            ViResult.subject == "baseline").order_by(ViResult.created.desc()))
    for r in rows:
        if r.case_id in gens and r.case_id not in out and r.case_generation == gens[r.case_id]:
            v = result_view(r)
            if version is ANY or _vid(v["version"]) == _vid(version):
                out[r.case_id] = v
    return out


def baseline_results(ctx: Any, tid: str, digest: str, gens: dict[str, int], version: Any = ANY
                     ) -> dict[str, dict[str, Any]]:
    with ctx.db.read() as s:
        return latest_results(s, tid, digest, gens, version)


def add_result(ctx: Any, tid: str, case: dict[str, Any], session_id: str | None, subject: str,
               candidate_id: str | None, digest: str, version: str | None, res: dict[str, Any]) -> dict[str, Any]:
    out = res.get("output")
    text = dumps(out)
    if len(text) > OUTPUT_KEEP:
        out = {"truncated": True, "text": text[:OUTPUT_KEEP]}
    data = {"version": version, "execution": res.get("execution") or {}, "criteria": res.get("criteria") or [],
            "synthetic": bool(res.get("synthetic")), "exit": res.get("exit"), "usage": res.get("usage") or {},
            "errors": [str(e)[:2000] for e in (res.get("errors") or [])[:50]], "output": out}
    if res.get("agent"):  # who judged its judged criteria
        data["agent"] = res["agent"]
    with ctx.db.write() as s:
        r = ViResult(id=new_id("vr"), target_id=tid, case_id=case["id"], case_generation=case["generation"],
                     session_id=session_id, subject=subject, candidate_id=candidate_id, holdout=case["holdout"],
                     digest=digest, verdict=res["verdict"], data_json=dumps(data), created=now())
        s.add(r)
        s.flush()
        return result_view(r)


def results_by_ids(ctx: Any, tid: str, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Results by id (of any session of the target: a session may reuse the baseline results of an earlier one)."""
    if not ids:
        return {}
    with ctx.db.read() as s:
        rows = s.scalars(select(ViResult).where(ViResult.target_id == tid, ViResult.id.in_(list(ids))))
        return {r.id: result_view(r) for r in rows}


def case_results(ctx: Any, cid: str, limit: int) -> list[dict[str, Any]]:
    with ctx.db.read() as s:
        return [result_view(r) for r in s.scalars(select(ViResult).where(ViResult.case_id == cid)
                                                  .order_by(ViResult.created.desc()).limit(limit))]


def session_results(ctx: Any, sid: str) -> list[dict[str, Any]]:
    with ctx.db.read() as s:
        return [result_view(r) for r in s.scalars(select(ViResult).where(ViResult.session_id == sid)
                                                  .order_by(ViResult.created))]


# ====================================================================== sessions
def session_dict(r: ViSession) -> dict[str, Any]:
    return {"id": r.id, "targetId": r.target_id, "mode": r.mode, "trigger": r.trigger, "status": r.status,
            "phase": r.phase, "maxIterations": r.max_iterations, "iteration": r.iteration,
            "bestCandidateId": r.best_candidate_id, "error": r.error, "created": r.created, "updated": r.updated,
            "finished": r.finished, "data": loads(r.data_json, {})}


def session_view(ctx: Any, sid: str) -> dict[str, Any]:
    d = get_session(ctx, sid)
    data = d.pop("data")
    want = [*(data.get("baseline") or []), *(data.get("final") or [])]
    for it in data.get("iterations") or []:
        want += it.get("results") or []
    res = {r["id"]: r for r in session_results(ctx, sid)} | results_by_ids(ctx, d["targetId"],
                                                                             [i for i in want if isinstance(i, str)])

    def sc(ids: Any) -> dict[str, Any] | None:
        if ids is None:
            return None
        return ev.score([res[i] for i in ids if i in res])
    its = [{"n": it["n"], "status": it["status"], "messageId": it.get("messageId"), "gaps": it.get("gaps") or [],
            "candidateId": it.get("candidateId"), "score": sc(it.get("results")), "note": it.get("note", "")}
           for it in data.get("iterations") or []]
    return d | {"progress": data.get("progress") or {"done": 0, "total": 0}, "base": data.get("base"),
                "caseIds": data.get("caseIds") or [], "holdoutIds": data.get("holdoutIds") or [],
                "candidateId": data.get("candidateId"), "goal": data.get("goal", ""),
                "baseline": sc(data.get("baseline") or []),
                "final": sc(data.get("final")), "iterations": its, "outcome": data.get("outcome"),
                "usage": data.get("usage") or {}, "agent": data.get("agent")}


def session_summary(d: dict[str, Any]) -> dict[str, Any]:
    data = d.get("data") or {}
    return {k: d[k] for k in ("id", "mode", "trigger", "status", "iteration", "maxIterations", "bestCandidateId",
                              "created", "finished")} | {"outcome": data.get("outcome"), "agent": data.get("agent")}


def get_session(ctx: Any, sid: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        r = s.get(ViSession, sid)
        if r is None:
            raise missing("session")
        return session_dict(r)


def sessions(ctx: Any, tid: str, limit: int = 100) -> list[dict[str, Any]]:
    with ctx.db.read() as s:
        return [session_dict(r) for r in s.scalars(select(ViSession).where(ViSession.target_id == tid)
                                                   .order_by(ViSession.created.desc()).limit(limit))]


def active_session(ctx: Any, tid: str) -> dict[str, Any] | None:
    with ctx.db.read() as s:
        r = s.scalar(select(ViSession).where(ViSession.target_id == tid, ViSession.status.in_(ACTIVE)))
        return session_dict(r) if r else None


def create_session(ctx: Any, tid: str, mode: str, trigger: str, max_iterations: int, data: dict[str, Any]) -> dict:
    with ctx.db.write() as s:
        if s.scalar(select(ViSession).where(ViSession.target_id == tid, ViSession.status.in_(ACTIVE))) is not None:
            raise ApiError(409, "session_active", "a session of this target is still running or awaiting you")
        t = now()
        r = ViSession(id=new_id("vs"), target_id=tid, mode=mode, trigger=trigger, status="queued", phase=None,
                      max_iterations=max_iterations, iteration=0, data_json=dumps(data), created=t, updated=t)
        s.add(r)
        s.flush()
        return session_dict(r)


def update_session(ctx: Any, sid: str, *, data: dict[str, Any] | None = None, expect: tuple[str, ...] | None = None,
                   **f: Any) -> dict[str, Any] | None:
    """Update a session; with `expect`, only while its status is one of those (else None, nothing changed): the
    check and the change are one write, so two transitions never both happen."""
    with ctx.db.write() as s:
        r = s.get(ViSession, sid)
        if r is None:
            raise missing("session")
        if expect is not None and r.status not in expect:
            return None
        for k, col in (("status", "status"), ("phase", "phase"), ("iteration", "iteration"),
                       ("best", "best_candidate_id"), ("error", "error"), ("finished", "finished")):
            if k in f:
                setattr(r, col, f[k])
        if data is not None:
            r.data_json = dumps(loads(r.data_json, {}) | data)
        r.updated = now()
        s.flush()
        return session_dict(r)


def interrupt_sessions(ctx: Any) -> int:
    """At start: sessions that were running in a process that is gone fail (awaiting ones keep waiting)."""
    with ctx.db.write() as s:
        rows = list(s.scalars(select(ViSession).where(ViSession.status.in_(("queued", "running")))))
        for r in rows:
            r.status, r.error, r.phase, r.finished = "failed", "interrupted by a server restart", None, now()
            d = loads(r.data_json, {})
            d["outcome"] = {"verdict": "error", "summary": "Interrupted by a server restart."}
            for it in d.get("iterations") or []:
                if it.get("status") == "running":
                    it["status"], it["note"] = "interrupted", "interrupted by a server restart"
            r.data_json = dumps(d)
        for c in s.scalars(select(ViCandidate).where(ViCandidate.state == "applying")):
            d = loads(c.data_json, {})
            c.state = d.pop("applyingFrom", None) or "evaluated"  # re-checked against the target when next read
            c.data_json = dumps(d)
        for m in s.scalars(select(ViMessage).where(ViMessage.status == "pending")):
            m.status, m.error = "failed", "interrupted by a server restart"
        return len(rows)


# ====================================================================== candidates
def candidate_view(c: ViCandidate, full: bool = False) -> dict[str, Any]:
    d = loads(c.data_json, {})
    out = {"id": c.id, "targetId": c.target_id, "sessionId": c.session_id, "iteration": c.iteration, "state": c.state,
           "base": loads(c.base_json, {}), "digest": c.digest, "summary": d.get("summary", ""),
           "rationale": d.get("rationale", ""), "gaps": d.get("gaps") or [], "diff": d.get("diff") or [],
           "diagnostics": d.get("diagnostics") or [], "score": d.get("score"), "final": d.get("final"),
           "regressions": d.get("regressions") or [], "fixed": d.get("fixed") or [], "unsure": d.get("unsure") or [],
           "checked": d.get("checked"), "applied": d.get("applied"),
           "created": c.created}
    if full:
        out["definition"] = loads(c.definition_json)
    return out


def add_candidate(ctx: Any, tid: str, sid: str | None, iteration: int, state: str, base: dict[str, Any],
                  definition: Any, data: dict[str, Any]) -> dict[str, Any]:
    with ctx.db.write() as s:
        c = ViCandidate(id=new_id("vk"), target_id=tid, session_id=sid, iteration=iteration, state=state,
                        base_json=dumps(base), base_digest=str(base.get("digest") or ""), digest=ev.digest(definition),
                        definition_json=dumps(definition), data_json=dumps(data), created=now())
        s.add(c)
        s.flush()
        return candidate_view(c)


def get_candidate(ctx: Any, cid: str, full: bool = True) -> dict[str, Any]:
    with ctx.db.read() as s:
        c = s.get(ViCandidate, cid)
        if c is None:
            raise missing("candidate")
        return candidate_view(c, full)


CLOSED = ("applied", "discarded")


def update_candidate(ctx: Any, cid: str, state: str | None = None, **data: Any) -> dict[str, Any]:
    """Change a candidate, unless it is closed: an applied or discarded candidate never changes again, and a stale
    one may only be discarded (a session finishing late cannot revive or rescore it)."""
    with ctx.db.write() as s:
        c = s.get(ViCandidate, cid)
        if c is None:
            raise missing("candidate")
        if c.state in CLOSED or (c.state == "stale" and state != "discarded") or c.state == "applying":
            return candidate_view(c)
        if state:
            c.state = state
        if data:
            c.data_json = dumps(loads(c.data_json, {}) | data)
        s.flush()
        return candidate_view(c)


def reserve_candidate(ctx: Any, cid: str, expect_state: str) -> bool:
    """Mark a candidate `applying` (one write) if it is still in the state the apply checks were made on: while
    applying, nothing else (discard, stale marking, a session) can change it."""
    with ctx.db.write() as s:
        c = s.get(ViCandidate, cid)
        if c is None or c.state != expect_state:
            return False
        c.data_json = dumps(loads(c.data_json, {}) | {"applyingFrom": c.state})
        c.state = "applying"
        return True


def settle_candidate(ctx: Any, cid: str, applied: dict[str, Any] | None) -> dict[str, Any]:
    """End an apply: `applied` (the new version) or, when it failed, back to the state it had."""
    with ctx.db.write() as s:
        c = s.get(ViCandidate, cid)
        if c is None:
            raise missing("candidate")
        d = loads(c.data_json, {})
        prev = d.pop("applyingFrom", None) or "evaluated"
        if c.state == "applying":
            c.state = "applied" if applied is not None else prev
            if applied is not None:
                d["applied"] = applied
            c.data_json = dumps(d)
        s.flush()
        return candidate_view(c)


def candidates(ctx: Any, tid: str, limit: int = 200) -> list[dict[str, Any]]:
    with ctx.db.read() as s:
        return [candidate_view(c) for c in s.scalars(select(ViCandidate).where(ViCandidate.target_id == tid)
                                                     .order_by(ViCandidate.created.desc()).limit(limit))]


def stale_others(ctx: Any, tid: str, base_digest: str, keep: str) -> None:
    with ctx.db.write() as s:
        for c in s.scalars(select(ViCandidate).where(ViCandidate.target_id == tid, ViCandidate.id != keep,
                                                     ViCandidate.base_digest == base_digest,
                                                     ViCandidate.state.notin_(("applied", "discarded", "stale",
                                                                               "applying")))):
            c.state = "stale"


# ====================================================================== history
def _history(s: Any, tid: str, kind: str, data: dict[str, Any]) -> None:
    s.add(ViHistory(id=new_id("vh"), target_id=tid, at=now(), kind=kind, data_json=dumps(data)))


def add_history(ctx: Any, tid: str, kind: str, **data: Any) -> None:
    with ctx.db.write() as s:
        _history(s, tid, kind, data)


def history(ctx: Any, tid: str, limit: int) -> list[dict[str, Any]]:
    with ctx.db.read() as s:
        return [{"at": h.at, "kind": h.kind, **loads(h.data_json, {})}
                for h in s.scalars(select(ViHistory).where(ViHistory.target_id == tid)
                                   .order_by(ViHistory.at.desc()).limit(limit))]


# ====================================================================== receipts
def _key(scope: str, request_id: str) -> str:
    return hashlib.sha256(f"{scope}\0{request_id}".encode()).hexdigest()


def _body_digest(body: Any) -> str:
    return ev.digest({k: v for k, v in (body or {}).items() if k != "requestId"})


def receipt_claim(ctx: Any, scope: str, request_id: Any, body: Any) -> tuple[str, int, Any]:
    """Claim a requestId in one write: ("new", 0, None) when this request is the first (its receipt is pending
    until `receipt_put`), ("done", status, response) for a repeat of a finished one, ("busy", 0, None) while the
    first is still running. A requestId reused for another body is a request_conflict."""
    if request_id is None:
        return "new", 0, None
    if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
        raise ev.bad("requestId: a string of at most 128 characters", location="requestId")
    key, dg = _key(scope, request_id), _body_digest(body)
    with ctx.db.write() as s:
        r = s.get(ViReceipt, key)
        if r is not None:
            if r.body_digest != dg:
                raise ApiError(409, "request_conflict", "this requestId was used for another request")
            if r.status != 0:
                return "done", r.status, loads(r.response_json)
            if r.created > now() - RECEIPT_CLAIM_SECONDS:
                return "busy", 0, None
            r.created = now()  # the first request died: this one takes over
            return "new", 0, None
        s.add(ViReceipt(key=key, status=0, response_json="null", created=now(), body_digest=dg))
        old = now() - RECEIPT_DAYS * 86400
        for x in s.scalars(select(ViReceipt).where(ViReceipt.created < old).limit(100)):
            s.delete(x)
        return "new", 0, None


def receipt_get(ctx: Any, scope: str, request_id: Any, body: Any) -> tuple[int, Any] | None:
    """A finished receipt's (status, response), if any."""
    if request_id is None:
        return None
    with ctx.db.read() as s:
        r = s.get(ViReceipt, _key(scope, request_id))
        if r is None or r.status == 0:
            return None
        if r.body_digest != _body_digest(body):
            raise ApiError(409, "request_conflict", "this requestId was used for another request")
        return r.status, loads(r.response_json)


def receipt_put(ctx: Any, scope: str, request_id: Any, body: Any, status: int, response: Any) -> None:
    """Finish a claimed receipt with the first answer."""
    if request_id is None:
        return
    with ctx.db.write() as s:
        r = s.get(ViReceipt, _key(scope, request_id))
        if r is None:
            s.add(ViReceipt(key=_key(scope, request_id), status=status, response_json=dumps(response), created=now(),
                            body_digest=_body_digest(body)))
        elif r.status == 0:
            r.status, r.response_json, r.created = status, dumps(response), now()


def receipt_release(ctx: Any, scope: str, request_id: Any) -> None:
    """Drop a pending claim whose request failed, so the same requestId can be tried again."""
    if request_id is None:
        return
    with ctx.db.write() as s:
        r = s.get(ViReceipt, _key(scope, request_id))
        if r is not None and r.status == 0:
            s.delete(r)
