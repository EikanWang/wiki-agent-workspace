"""Run Time interaction: the service side of the Interaction Panel (Natural_Language NL-01..NL-03, NL-07, NL-10 and
Runtime §7) on the reused engine.

- `send`: one intentional message to the explicitly selected Run Time target (a frozen workflow revision). The text
  is preserved exactly, checked against the message port's declared type (only the fields it declares), frozen as
  an immutable input version (origin `message`, or `correction` linked to the run it corrects) and launched under the
  same actor-scoped request key: a lost-response retry returns the same version and run, changed content under the
  key is a conflict. References are data: an attachment names a frozen document version of the project, a context
  reference a run the actor may read; nothing is fetched or executed. Design Time is refused until it is enabled.
- `questions` / `answer`: an open Wait of purpose `clarification` is shown with its question id, revision, subject
  digest (binding run, wait, operation, path, purpose, question and deadline) and absolute deadline. An answer
  names all of them. Admission (T13b) reserves the single answer slot, freezes the reply text as its own version
  and records a receipt; resolution (T13c) rechecks authority, delivers it as the wait's one event and records the
  turn. Authority lost in between fences the slot and stops the run `access_denied`. Approval and other waits are
  refused here, and the ordinary reply route refuses clarification waits.
- `transcript`: messages, questions, answers and the result projected from the run's own event log at a cut.
- `tick`: drain admitted answers, then time out the waits whose deadline passed.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from sqlalchemy import select

from ..errors import ApiError
from ..models import WfEvent, WfTransition, WfWait
from ..workflows.native.grammar import inputs_of
from ..workflows.native.types import resolve as resolve_type
from . import message_items, release, runs, service
from .release import canonical, digest_of
from .service import bad, conflict, forbidden, missing, rejected

TARGETS = ("runtime", "design")
PURPOSE = "clarification"
MESSAGE_LIMIT = 64 * 1024
ATTACHMENT_LIMIT = 128 * 1024
MESSAGE_KEYS = {"text", "attachmentRefs", "contextRefs", "locale", "fields", "items"}
ANSWER_TYPE = "UserRequest"
URL = re.compile(r"(?i)^[a-z][a-z0-9+.-]*://")


# ====================================================================== messages
def _port_type(host: Any, rev_id: str, port: str) -> tuple[str, dict[str, Any]]:
    _, wf_id = runs._release(host, rev_id)
    d = host.definition(wf_id)
    ports = inputs_of(d)
    if port not in ports:
        raise rejected(f"{port} is not an input of this workflow", "unknown_input", location="port")
    name = d["data"][ports[port]]["type"]
    types = host.session.read(release.known_types)
    try:
        t = resolve_type({"ref": name}, types)
    except KeyError:
        raise rejected(f"{name} is not a catalog type a message can fill", "unsupported_message_type",
                       location="port") from None
    if t.get("kind") != "record" or not any(f["id"] == "text" for f in t.get("fields") or []):
        raise rejected(f"{port} ({name}) does not accept a message (a record with text)", "unsupported_message_type",
                       location="port")
    return name, t


def _refs(db, actor: str, project: str, refs: Any, where: str, kind: str) -> list[str]:
    if not isinstance(refs, list) or not all(isinstance(r, str) and r for r in refs):
        raise bad(f"{where} is a list of reference ids", location=where)
    for i, r in enumerate(refs):
        loc = f"{where}.{i}"
        if URL.match(r):
            raise rejected("a URL is not a permitted reference (nothing is fetched; attach a frozen document)",
                           "reference_not_granted", location=loc)
        if kind == "attachment":
            iv = db.execute("SELECT project_id, type, value FROM input_version WHERE ver_id=?", (r,)).fetchone()
            if iv is None or iv["project_id"] != project:
                raise rejected(f"{r} is not a frozen attachment of this project", "reference_not_granted", location=loc)
            try:
                t = resolve_type({"ref": iv["type"]}, release.known_types(db))
            except KeyError:
                t = {}
            if t.get("kind") != "document":
                raise rejected(f"{r} is not a document", "unsupported_attachment", location=loc)
            if len(iv["value"].encode()) > ATTACHMENT_LIMIT:
                raise rejected(f"{r} exceeds {ATTACHMENT_LIMIT} bytes", "attachment_too_large", location=loc)
        else:
            row = db.execute("SELECT project_id FROM run_meta WHERE run_id=?", (r,)).fetchone()
            if row is None:
                raise missing(f"{r} is not a run")
            try:
                service.require_cap(db, actor, row["project_id"], "read")
            except ApiError:
                raise forbidden(f"{r} is not readable by {actor}", "context_denied") from None
    return list(refs)


def _message_value(db, actor: str, project: str, msg: Any, t: dict[str, Any], tname: str) -> dict[str, Any]:
    if not isinstance(msg, dict) or not isinstance(msg.get("text"), str):
        raise bad("message is {text, attachmentRefs?, contextRefs?, locale?, items?}", location="message")
    extra = set(msg) - MESSAGE_KEYS
    if extra:
        raise bad(f"unknown message parts {sorted(extra)}", location="message")
    declared = {f["id"]: f for f in t.get("fields") or []}
    text = msg["text"]
    items = msg.get("items")
    mixed = message_items.is_mixed(db, tname)  # (only a MixedMessage input takes documents and pictures)
    if items is not None and not mixed:
        raise rejected(f"this input ({tname}) accepts no items: a MixedMessage input does", "unsupported_part",
                       location="message.items")
    if not text.strip() and not items:  # (documents and pictures alone are a message)
        raise rejected("the message is empty (whitespace only)", "empty_message", location="message.text")
    if len(text.encode()) > MESSAGE_LIMIT:
        raise rejected(f"the message exceeds {MESSAGE_LIMIT} bytes", "message_too_large", location="message.text")
    value: dict[str, Any] = {"text": text}
    for part, kind in (("attachmentRefs", "attachment"), ("contextRefs", "context")):
        given = msg.get(part, [])
        if given and part not in declared:
            raise rejected(f"this input accepts no {part}", "unsupported_part", location=f"message.{part}")
        if part in declared:
            value[part] = _refs(db, actor, project, given, f"message.{part}", kind)
    for part in ("locale", "fields"):
        if part in msg:
            if part not in declared:
                raise rejected(f"this input accepts no {part}", "unsupported_part", location=f"message.{part}")
            value[part] = msg[part]
    if mixed:  # checked, and its pictures kept, as the input is frozen (`message_items`)
        value["items"] = [] if items is None else items
    return value


def send(host: Any, actor: str, body: dict[str, Any], machine: dict[str, Any] | None = None) -> dict[str, Any]:
    """Freeze one message for the selected Run Time target and launch its run (idempotent by `requestId`) on
    `machine` (the workflow's assignment, resolved by the route; None: this server)."""
    target = body.get("target")
    if target not in TARGETS:
        raise bad("target is runtime or design (it is never inferred from the text)", location="target")
    if target == "design":
        raise rejected("Design Time is not available in this release: nothing was submitted", "design_time_unavailable",
                       location="target")
    project, rev, port = body.get("project"), body.get("revision"), body.get("port", "request")
    key = body.get("requestId")
    if not (isinstance(key, str) and service.REQUEST_KEY.fullmatch(key)):
        raise bad("a message needs a requestId", location="requestId")
    def check(db):
        service.require_cap(db, actor, project, "debug" if body.get("mode") == "debug" else "run")
        row = service.revision_row(db, actor, rev)
        if row["project_id"] != project or row["kind"] != "workflow":
            raise rejected("select a workflow revision of this project", "invalid_revision", location="revision")
    host.session.read(check)
    tname, t = _port_type(host, rev, port)
    base = body.get("correctionOf")

    def freeze(db):
        def make():
            value = _message_value(db, actor, project, body.get("message"), t, tname)
            origin, base_ver = "message", None
            if base is not None:
                row = db.execute("SELECT project_id, inputs FROM run_meta WHERE run_id=?", (base,)).fetchone()
                if row is None or row["project_id"] != project:
                    raise missing("the corrected run is not a run of this project")
                origin, base_ver = "correction", json.loads(row["inputs"]).get(port)
            try:
                res = service.freeze_input(db, actor, {"project": project, "port": port, "type": tname, "value": value,
                                                       "origin": origin, "baseVersion": base_ver,
                                                       "provenance": {"target": "runtime", "revision": rev,
                                                                      **({"correctionOf": base} if base else {})}})
            except ApiError as exc:  # (an item is named where the message gave it)
                if (exc.location or "").startswith("value.items"):
                    exc.location = "message." + exc.location[len("value."):]
                raise
            return {"inputVersion": res["inputVersion"], "digest": res["digest"], "origin": origin}
        return service.receipt(db, actor, "message", key, service.strip_key(body), make)
    msg = host.session.write(freeze)
    inputs = dict(body.get("inputs") or {})
    inputs[port] = msg["inputVersion"]
    launch = {"project": project, "requestId": key, "revision": rev, "inputs": inputs,
              "mode": body.get("mode", "normal"), **{k: body[k] for k in ("plan", "budget") if k in body}}
    res = runs.launch(host, actor, launch, machine)

    def turn(db):
        if not db.execute("SELECT 1 FROM turn WHERE run_id=? AND kind='message' AND ver_id=?",
                          (res["run"], msg["inputVersion"])).fetchone():
            runs._turn(db, res["run"], "message", msg["inputVersion"],
                       {"digest": msg["digest"], "origin": msg["origin"], **({"correctionOf": base} if base else {})})
    host.session.write(turn)
    return {"run": res["run"], "revision": rev, "inputVersion": msg["inputVersion"], "digest": msg["digest"],
            "origin": msg["origin"], "status": runs.status_of(host, res["run"]),
            **({"replayed": True} if res.get("replayed") else {})}


# ====================================================================== clarification questions
def _purpose(h: Any) -> str | None:
    return (h.config or {}).get("purpose") if h is not None else None


def _path_value(values: dict[str, Any], path: str | None) -> Any:
    port, _, field = (path or "").partition(".")
    v = values.get(port)
    return v.get(field) if isinstance(v, dict) and field else v


def _op_inputs(host: Any, op_id: str) -> dict[str, Any]:
    with host.db.read() as s:
        t = s.scalars(select(WfTransition).where(WfTransition.op_id == op_id, WfTransition.kind == "wait")
                      .order_by(WfTransition.id)).first()
    ins = (json.loads(t.decision_json) if t is not None and t.decision_json else {}).get("inputs") or {}
    vals = runs._values(host, [a["version"] for a in ins.values() if isinstance(a, dict) and a.get("version")])
    return {port: vals.get(a.get("version")) for port, a in ins.items() if isinstance(a, dict)}


def _question(host: Any, root: str, w: WfWait) -> dict[str, Any] | None:
    h = runs._wait_handler(host, w)
    if _purpose(h) != PURPOSE:
        return None
    ins = _op_inputs(host, w.op_id)
    q = _path_value(ins, (h.config or {}).get("questionFrom"))
    if not isinstance(q, dict) or not isinstance(q.get("id"), str):
        return None
    meta = host.session.read(lambda db: db.execute("SELECT project_id FROM run_meta WHERE run_id=?", (root,)).fetchone())
    subject = {"project": meta["project_id"] if meta else None, "run": root, "invocation": w.run_id, "wait": w.id,
               "op": w.op_id, "path": runs.author_path(runs._call_path(host, w.run_id)), "purpose": PURPOSE,
               "question": q, "deadline": w.deadline}
    return {"wait": w.id, "run": root, "invocation": w.run_id, "op": w.op_id, "node": w.node, "round": w.iteration,
            "callPath": subject["path"], "purpose": PURPOSE, "questionId": q["id"], "revision": q.get("stateVersion"),
            "subjectDigest": digest_of(subject), "deadline": w.deadline, "fields": q.get("fields") or [],
            "editable": q.get("editable") or [], "prompt": q.get("prompt") or "", "turnsLeft": q.get("turnsLeft"),
            "status": w.status, "reply": h.config.get("reply")}


def _wait_in_tree(host: Any, rid: str, wid: str) -> WfWait | None:
    ids = {r.id for r in runs._tree(host, rid)}
    with host.db.read() as s:
        w = s.get(WfWait, wid)
    return w if w is not None and w.run_id in ids else None


def questions(host: Any, actor: str, rid: str) -> list[dict[str, Any]]:
    """The open clarification questions of a run and its invocations (expired ones are not offered)."""
    runs.meta_row(host, actor, rid)
    now = _now(host)
    out = []
    for w in runs.waits(host, actor, rid):
        with host.db.read() as s:
            row = s.get(WfWait, w["wait"])
        q = _question(host, rid, row) if row is not None else None
        if q is not None and now <= q["deadline"]:
            out.append(q)
    return out


def _now(host: Any) -> float:
    return host.adapters().clock.now().timestamp()


# ====================================================================== answers (T13b admission, T13c resolution)
def _answer_body(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise bad("an answer is a JSON object")
    key = body.get("requestId")
    if not (isinstance(key, str) and service.REQUEST_KEY.fullmatch(key)):
        raise bad("an answer needs a requestId", location="requestId")
    if not isinstance(body.get("questionId"), str):
        raise bad("questionId names the question answered", location="questionId")
    if type(body.get("expectedWaitRevision")) is not int:
        raise bad("expectedWaitRevision is the question revision shown", location="expectedWaitRevision")
    if not isinstance(body.get("subjectDigest"), str):
        raise bad("subjectDigest is the digest the server provided", location="subjectDigest")
    ans = body.get("answer")
    if not isinstance(ans, dict) or not isinstance(ans.get("text"), str) or set(ans) - {"text", "attachmentRefs"}:
        raise bad("answer is {text, attachmentRefs}", location="answer")
    if not isinstance(ans.get("attachmentRefs", []), list):
        raise bad("attachmentRefs is a list", location="answer.attachmentRefs")
    return body


def admit(host: Any, actor: str, rid: str, wid: str, body: Any) -> dict[str, Any]:
    """T13b: authenticate, deduplicate by the actor's request key (before the wait head is tested), verify purpose,
    identity and head, reserve the single answer slot, freeze the reply and record the receipt."""
    from . import force_runtime
    body = _answer_body(body)
    meta = runs.meta_row(host, actor, rid)
    key = body["requestId"]
    dg = digest_of({"run": rid, "wait": wid, **service.strip_key(body)})
    prev = host.session.read(lambda db: db.execute(
        "SELECT * FROM wait_admission WHERE actor=? AND request_key=? AND kind='answer'", (actor, key)).fetchone())
    if prev is not None:
        if prev["digest"] != dg:
            raise conflict("requestId already used with another answer", "request_conflict")
        return _receipt(prev, replayed=True)
    w = _wait_in_tree(host, rid, wid)
    if w is None:
        raise missing("no such wait in this run")
    h = runs._wait_handler(host, w)
    if _purpose(h) != PURPOSE:
        raise rejected("this wait is not a clarification question (use its own control)", "wrong_purpose",
                       location="wait")
    if w.status != "active":
        raise conflict("the question is closed (answered, expired or cancelled)", "wait_closed")
    q = _question(host, rid, w)
    if q is None:
        raise conflict("the question is not available", "wait_closed")
    if body["questionId"] != q["questionId"] or body["expectedWaitRevision"] != q["revision"]:
        raise conflict("the answer addresses another question or revision", "stale_question",
                       current={"questionId": q["questionId"], "revision": q["revision"]})
    if body["subjectDigest"] != q["subjectDigest"]:
        raise conflict("the question subject changed", "stale_question")
    now = _now(host)
    if now > q["deadline"]:
        raise conflict("the question's deadline has passed", "wait_closed")
    text = body["answer"]["text"]
    if not text.strip():
        raise rejected("the answer is empty (whitespace only)", "empty_message", location="answer.text")
    if len(text.encode()) > MESSAGE_LIMIT:
        raise rejected(f"the answer exceeds {MESSAGE_LIMIT} bytes", "message_too_large", location="answer.text")

    def write(db):
        service.require_cap(db, actor, meta["project_id"], _grant(h))
        again = db.execute("SELECT * FROM wait_admission WHERE actor=? AND request_key=? AND kind='answer'",
                           (actor, key)).fetchone()
        if again is not None:
            if again["digest"] != dg:
                raise conflict("requestId already used with another answer", "request_conflict")
            return _receipt(again, replayed=True)
        if not force_runtime.accepts_input(db, rid):
            raise conflict('The assignment has stopped.', 'wait_closed')
        if db.execute("SELECT 1 FROM wait_admission WHERE op_id=? AND state IN ('admitted','won')",
                      (w.op_id,)).fetchone():
            raise conflict("another answer was already admitted for this question", "answer_slot_taken")
        atts = _refs(db, actor, meta["project_id"], body["answer"].get("attachmentRefs", []), "answer.attachmentRefs",
                     "attachment")
        base = json.loads(meta["inputs"])
        iv = _freeze_answer(db, actor, meta["project_id"], text, next(iter(base.values()), None),
                            {"run": rid, "wait": wid, "questionId": q["questionId"], "purpose": PURPOSE,
                             "attachmentRefs": atts})
        aid = "wa_" + service.new_id()[:16]
        stored = {"wait": wid, "invocation": w.run_id, "questionId": q["questionId"], "revision": q["revision"],
                  "version": iv["inputVersion"], "text": text, "attachmentRefs": atts, "admittedAt": now}
        db.execute("INSERT INTO wait_admission(adm_id,run_id,op_id,actor,request_key,digest,kind,body,state,seq) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", (aid, w.run_id, w.op_id, actor, key, dg, "answer", canonical(stored),
                                                   "admitted", service.tick(db)))
        return _receipt(db.execute("SELECT * FROM wait_admission WHERE adm_id=?", (aid,)).fetchone())
    return host.session.write(write)


def _freeze_answer(db, actor: str, project: str, text: str, base: str | None, provenance: dict[str, Any]) -> dict[str, Any]:
    """The answer text as its own immutable message version (a respondent needs the answer grant, not run)."""
    value = {"text": text}
    vid = "iv_" + service.new_id()[:16]
    dg = digest_of({"type": ANSWER_TYPE, "value": value})
    db.execute("INSERT INTO input_version(ver_id,project_id,port,type,value,digest,origin,base_ver,provenance,"
               "created_by,created_seq) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (vid, project, "answer", ANSWER_TYPE, canonical(value), dg, "message", base, canonical(provenance), actor,
                service.tick(db)))
    return {"inputVersion": vid, "digest": dg}


def _grant(h: Any) -> str:
    return (h.config or {}).get("grant") or "answer"


def _receipt(row: Any, replayed: bool = False) -> dict[str, Any]:
    b = json.loads(row["body"])
    return {"receipt": row["adm_id"], "wait": b.get("wait"), "questionId": b.get("questionId"),
            "version": b.get("version"), "state": row["state"], **({"reason": row["reason"]} if row["reason"] else {}),
            **({"replayed": True} if replayed else {})}


async def resolve(host: Any, rid: str, receipt: str) -> dict[str, Any]:
    """T13c: deliver one admitted answer as its wait's event, once. Authority is rechecked first: a respondent who
    lost it fences the slot and stops the run `access_denied` (the receipt is kept, nothing is bound). The store
    work runs in worker threads; only the engine's delivery and drive run on its event loop."""
    got = await asyncio.to_thread(_resolvable, host, rid, receipt)
    if "done" in got:
        return got["done"]
    row, b, w, won = got["row"], got["body"], got["wait"], got.get("won", False)
    if not won:
        corr = json.loads(w.correlation_json)
        value = {"text": b["text"], "attachmentRefs": b["attachmentRefs"], "questionId": b["questionId"],
                 "version": b["version"], "receipt": receipt}
        res = await host.engine.deliver_event(runs.REPLY_EVENT, {**corr, "value": value, "replyId": receipt,
                                                                 "actor": row["actor"]}, w.channel, at=b["admittedAt"])
        won = bool(res.get("resumed")) or await asyncio.to_thread(_consumed_by, host, w.id, receipt)
    await asyncio.to_thread(_settle, host, rid, receipt, won, w, b)
    await runs.drive(host, rid)
    return await asyncio.to_thread(lambda: _receipt(_row(host, receipt)))


def _resolvable(host: Any, rid: str, receipt: str, stopped: bool = False) -> dict[str, Any]:
    """`resolve` before the delivery: `done` (the receipt view) when it ends here, else the admission row, its
    body and its wait, with `won` when an earlier delivery already consumed the wait for this receipt."""
    from . import force_runtime
    row = host.session.read(lambda db: db.execute("SELECT * FROM wait_admission WHERE adm_id=?", (receipt,)).fetchone())
    if row is None or row["state"] != "admitted":
        return {"done": _receipt(row) if row is not None else {"receipt": receipt, "state": "missing"}}
    b = json.loads(row["body"])
    with host.db.read() as s:
        w = s.get(WfWait, b["wait"])
    if stopped or not host.session.read(force_runtime.accepts_input, rid):
        # A delivery that won before a crash is still part of the transcript. Settle it
        # without delivering another event or driving the cancelled workflow.
        if w is not None and _consumed_by(host, w.id, receipt):
            _settle(host, rid, receipt, True, w, b)
        else:
            _fence(host, receipt, 'assignment stopped')
        return {'done': _receipt(_row(host, receipt))}
    meta = host.session.read(lambda db: db.execute("SELECT * FROM run_meta WHERE run_id=?", (rid,)).fetchone())
    h = runs._wait_handler(host, w) if w is not None else None
    allowed = host.session.read(lambda db: _grant(h) in service.caps(db, row["actor"], meta["project_id"]))
    if not allowed:
        _fence(host, receipt, "access_denied")
        for r in sorted(runs._tree(host, rid), key=lambda r: -r.depth):
            if r.status not in runs.TERMINAL:
                host.engine.end(r.id, "access_denied",
                                f"{r.node}: the respondent's authority was revoked before the answer resolved")
        return {"done": _receipt(_row(host, receipt))}
    if w is None:
        _fence(host, receipt, "the question closed before the answer resolved")
        return {"done": _receipt(_row(host, receipt))}
    if w.status != "active":  # consumed before a crash lost the settlement, or closed by timeout or cancellation
        if not _consumed_by(host, w.id, receipt):
            _fence(host, receipt, "the question closed before the answer resolved")
            return {"done": _receipt(_row(host, receipt))}
        return {"row": row, "body": b, "wait": w, "won": True}
    return {"row": row, "body": b, "wait": w}


def _consumed_by(host: Any, wid: str, receipt: str) -> bool:
    """The wait was resolved by this receipt's delivery."""
    with host.db.read() as s:
        evs = s.scalars(select(WfEvent).where(WfEvent.type == runs.REPLY_EVENT, WfEvent.wait_id == wid,
                                              WfEvent.status == "consumed")).all()
    return any(json.loads(e.payload_json).get("replyId") == receipt for e in evs)


def _settle(host: Any, rid: str, receipt: str, won: bool, w: WfWait, b: dict[str, Any]) -> None:
    def settle(db):
        db.execute("UPDATE wait_admission SET state=?, reason=? WHERE adm_id=? AND state='admitted'",
                   ("won" if won else "fenced", None if won else "no open question matched", receipt))
        if won and not db.execute("SELECT 1 FROM turn WHERE run_id=? AND ver_id=?", (rid, b["version"])).fetchone():
            runs._turn(db, rid, "answer", b["version"], {"wait": w.id, "op": w.op_id, "questionId": b["questionId"],
                                                         "receipt": receipt})
    host.session.write(settle)


def _row(host: Any, receipt: str) -> Any:
    return host.session.read(lambda db: db.execute("SELECT * FROM wait_admission WHERE adm_id=?", (receipt,)).fetchone())


def _fence(host: Any, receipt: str, reason: str) -> None:
    host.session.write(lambda db: db.execute(
        "UPDATE wait_admission SET state='fenced', reason=? WHERE adm_id=? AND state='admitted'", (reason, receipt)))


async def answer(host: Any, actor: str, rid: str, wid: str, body: Any) -> dict[str, Any]:
    """Admit (T13b) and resolve (T13c) one answer; a replay of an admitted, unresolved receipt resolves it."""
    adm = await asyncio.to_thread(admit, host, actor, rid, wid, body)
    if adm["state"] == "admitted":
        adm = dict(await resolve(host, rid, adm["receipt"]), **({"replayed": True} if adm.get("replayed") else {}))
    return dict(adm, status=await asyncio.to_thread(runs.status_of, host, rid))


async def tick(host: Any, *, exclude_roots: set[str] | None = None) -> dict[str, list[str]]:
    """Resolve admitted answers first (an admission committed by the deadline wins), then time out the waits whose
    deadline passed. The store reads run in worker threads; the engine's tick and drives run on its event loop."""
    def admitted():
        # Ordinary run replies share the 'answer' kind, but carry just a value. Only a
        # clarification has the frozen answer version and wait id that resolve() needs.
        rows = host.session.read(lambda db: [(r["adm_id"], r["run_id"]) for r in db.execute(
            "SELECT adm_id, run_id FROM wait_admission WHERE kind='answer' AND state='admitted' "
            "AND json_extract(body,'$.wait') IS NOT NULL ORDER BY seq")])
        return [(aid, host.engine.root_of(run_id)) for aid, run_id in rows]
    if exclude_roots is None:
        from . import force_runtime
        exclude_roots = await asyncio.to_thread(force_runtime.enforce_stops, host)
    pending = await asyncio.to_thread(admitted)
    done = []
    for aid, root in pending:
        if root in exclude_roots:
            await asyncio.to_thread(_resolvable, host, root, aid, True)
        else:
            await resolve(host, root, aid)
        done.append(aid)

    def waits(ids=None):
        with host.db.read() as s:
            if ids is None:
                return {w.id: w.run_id for w in s.scalars(select(WfWait).where(WfWait.status == "active"))}
            return [w.id for w in s.scalars(select(WfWait).where(WfWait.id.in_(ids), WfWait.status == "timed_out"))]
    active = await asyncio.to_thread(waits)
    moved = set(await host.engine.tick(exclude_roots=exclude_roots))
    # the engine times a native wait out without driving its run on: continue those runs here
    moved |= {active[w] for w in await asyncio.to_thread(waits, list(active))}
    for r in sorted(moved):
        root = await asyncio.to_thread(host.engine.root_of, r)
        if root in exclude_roots:
            continue
        await host.engine.drive(r)
        if root != r:
            await host.engine.drive(root)
        await asyncio.to_thread(runs.settle_checks, host, root)
    return {"resolved": done, "timedOut": sorted(moved)}


# ====================================================================== the transcript
def transcript(host: Any, actor: str, rid: str, cut: int | None = None) -> dict[str, Any]:
    """Messages, questions, answers and the result of a run as its event log shows them up to the event `cut`
    (default: now). A later answer never appears at an earlier cut; reading sends and consumes nothing."""
    meta = runs.meta_row(host, actor, rid)
    evs = [e for e in runs.events(host, actor, rid) if cut is None or e["cursor"] <= cut]
    turns = host.session.read(lambda db: db.execute("SELECT * FROM turn WHERE run_id=? ORDER BY turn_no",
                                                    (rid,)).fetchall())
    vers = host.session.read(lambda db: {r["ver_id"]: r for r in db.execute(
        "SELECT ver_id, type, value, digest, origin, base_ver, provenance FROM input_version WHERE ver_id IN (%s)" % ",".join(
            "?" * len(turns)), [t["ver_id"] for t in turns]).fetchall()} if turns else {})
    resumed = {e["op"]: e["cursor"] for e in evs if e["kind"] != "wait" and e["op"]}
    items: list[dict[str, Any]] = []
    for t in turns:
        b = json.loads(t["body"])
        v = vers.get(t["ver_id"])
        val = json.loads(v["value"]) if v is not None else {}
        text = val.get("text") if isinstance(val, dict) else None
        if t["kind"] == "message":
            parts = val.get("items") if v is not None and isinstance(val, dict) and message_items.mixed_version(v) else None
            items.append({"kind": "message", "turn": t["turn_no"], "version": t["ver_id"], "text": text,
                          "digest": v["digest"] if v is not None else None, "origin": b.get("origin"), "cursor": 0,
                          **({"items": parts} if parts else {}),
                          **({"correctionOf": b["correctionOf"]} if b.get("correctionOf") else {})})
    for e in evs:
        if e["kind"] != "wait":
            continue
        with host.db.read() as s:
            w = s.scalars(select(WfWait).where(WfWait.op_id == e["op"])).first()
        q = _question(host, rid, w) if w is not None else None
        if q is None:
            continue
        items.append({"kind": "question", "cursor": e["cursor"], "op": e["op"], "wait": w.id,
                      "questionId": q["questionId"], "revision": q["revision"], "prompt": q["prompt"],
                      "fields": q["fields"], "deadline": q["deadline"], "callPath": q["callPath"], "round": e["round"]})
        for t in turns:
            b = json.loads(t["body"])
            if t["kind"] == "answer" and b.get("op") == e["op"] and e["op"] in resumed:
                v = vers.get(t["ver_id"])
                items.append({"kind": "answer", "turn": t["turn_no"], "version": t["ver_id"], "cursor": resumed[e["op"]],
                              "text": json.loads(v["value"]).get("text") if v is not None else None,
                              "questionId": b.get("questionId"), "receipt": b.get("receipt"), "op": e["op"]})
    root = host.engine.load(rid) if runs.status_of(host, rid) != "launching" else None
    # the transition that ended the run: its End, or the step that failed or blocked it (no operation when it was
    # stopped between steps: cancelled, out of budget, access removed), at its node's path on the canvas
    end = next((e for e in reversed(evs) if e["run"] == rid and e["kind"] in ("end", "fail", "block")), None)
    result = None
    if end is not None and root is not None and root.status in runs.TERMINAL:
        got = runs.get_run(host, actor, rid)
        out = got["outputs"] or {}
        result = {"status": got["status"], "exitReason": got["exitReason"], "outputs": out.get("outputs", out),
                  "op": end["op"], "cursor": end["cursor"],
                  "node": runs._site(end.get("loop"), end["node"]) if end.get("node") else None}
    items.sort(key=lambda i: (i["cursor"], i.get("turn") or 0))
    return {"run": rid, "project": meta["project_id"], "revision": meta["root_rev"], "mode": meta["mode"],
            "cut": cut if cut is not None else (evs[-1]["cursor"] if evs else 0), "items": items, "result": result,
            "open": [] if cut is not None else questions(host, actor, rid)}

