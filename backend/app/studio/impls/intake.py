"""The natural-language intake pack (`catalog/intake.json`): typed message, state, proposal, validation,
clarification, task and response records; a deterministic local interpreter; the trusted Open, Validate, Seal,
Limit, Unavailable, Expire and Append tasks; the clarification Wait; the response End.

The pack holds no graph, sentence, vocabulary or answer. The interpreter reads its patterns only from the pinned
Skill's front matter; the validator reads its rules only from the pinned task contract (a literal of the author's
graph) and checks every proposed value against the exact bytes of the immutable message it cites. State, reports and
sealed task specifications are host-held artifacts (`world.artifacts`): the graph carries their references, so an
Agent cannot forge an intake state, a verdict or a TaskSpec.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from ...workflows.adapters import InvalidOutput
from ...workflows.native.registry import NativeResult, Rejected
from ..release import canonical
from . import impl, provider
from .core import tokens

VALIDATOR = "intake.validate@1"
QUANTITY = re.compile(r"(?P<n>[+-]?[0-9]+(?:\.[0-9]+)?)\s*(?P<u>.*?)\s*")


def _digest(v: Any) -> str:
    return hashlib.sha256(canonical(v).encode()).hexdigest()


def _artifacts(ctx: Any) -> Any:
    return ctx.adapters.world.artifacts


def _ledger(ctx: Any) -> Any:
    return ctx.adapters.world.ledger


def _span(text: str, start: Any, end: Any) -> str | None:
    """The exact UTF-8 bytes [start, end) of `text` on character boundaries, else None."""
    raw = text.encode()
    if not (type(start) is int and type(end) is int and 0 <= start < end <= len(raw)):
        return None
    try:
        raw[:start].decode()
        return raw[start:end].decode()
    except UnicodeDecodeError:
        return None


def _bytes(text: str, i: int) -> int:
    return len(text[:i].encode())


# =========================================================================== the frozen message identity
def _request_version(ctx: Any, request: dict[str, Any]) -> str:
    """The immutable input version the run was launched with for this request value (the durable message
    identity); a request computed inside the graph has a content identity instead."""
    want = canonical(request)
    for iv in _ledger(ctx).launch_inputs(ctx.run.root or ctx.run.id).values():
        if canonical(iv.value) == want:
            return iv.id
    return "sha256:" + _digest(request)[:32]


def _admitted(ctx: Any, answer: dict[str, Any]) -> bool:
    """The Answer names an admitted answer receipt of this run tree (a Wait of any other run admitted none for it)
    and the frozen message version it recorded."""
    led = _ledger(ctx)
    adm = led.admission(answer.get("receipt"), tree=ctx.run.root or ctx.run.id)
    if adm is None or adm.kind != "answer" or adm.state not in ("admitted", "won"):
        return False
    iv = led.input_version(answer.get("version"))
    return (adm.body.get("version") == answer.get("version") and iv is not None
            and isinstance(iv.value, dict) and iv.value.get("text") == answer.get("text"))


# =========================================================================== the local interpreter
@provider("provider.intakeLocal")
class LocalInterpreter:
    """Proposes field candidates from separately matched spans of each message in the history. Front matter of the
    pinned Skill: `taskType`; `fields` {field: [expressions with a group v, optionally u]}; `values` {field:
    {lower-case spelling: value}}; `units` {lower-case spelling: unit}; `corrections` {field: [expressions with groups
    old and new]}. Spans inside a matched correction are not proposed again. No sentence is looked up."""

    reports = ("input_tokens", "output_tokens")
    models = ("intake-local",)  # the model identities it serves (the first answers an unnamed request)

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        return "done", {"proposal": self._proposal(meta, data, self._candidates(meta, data))}

    def _candidates(self, meta: dict[str, Any], data: dict[str, Any]) -> list[dict[str, Any]]:
        history = data.get("history") or []
        pats = meta.get("fields") or {}
        if not isinstance(pats, dict) or not pats:
            raise Rejected("invalid_skill", "the Skill declares no field patterns",
                           [{"path": "SKILL.md", "code": "invalid_skill", "message": "declare fields"}])
        values = meta.get("values") or {}
        units = {str(k).lower(): v for k, v in (meta.get("units") or {}).items()}
        out: list[dict[str, Any]] = []
        for m in history:
            text = m.get("text") or ""
            taken: list[tuple[str, int, int]] = []
            for field, exprs in (meta.get("corrections") or {}).items():
                for e in exprs or []:
                    for mt in re.finditer(e, text):
                        new, old = mt.group("new"), mt.group("old")
                        norm = (values.get(field) or {})
                        out.append({"field": field, "value": norm.get(new.lower(), new), "unit": None,
                                    "quote": mt.group(0), "version": m["version"], "start": _bytes(text, mt.start()),
                                    "end": _bytes(text, mt.end()), "transform": "correction", "correction": True,
                                    "replaces": norm.get(old.lower(), old)})
                        taken.append((field, mt.start(), mt.end()))
            for field, exprs in pats.items():
                for e in exprs or []:
                    for mt in re.finditer(e, text):
                        s, end = mt.span("v")
                        if any(f == field and a <= s and end <= b for f, a, b in taken):
                            continue
                        v = mt.group("v")
                        unit = None
                        if "u" in mt.re.groupindex and mt.group("u"):
                            end = mt.end("u")
                            unit = units.get(mt.group("u").lower())
                        quote = text[s:end]
                        value = (values.get(field) or {}).get(v.lower(), v)
                        out.append({"field": field, "value": value, "unit": unit, "quote": quote,
                                    "version": m["version"], "start": _bytes(text, s), "end": _bytes(text, end),
                                    "transform": "identity" if value == quote else "synonym", "correction": False,
                                    "replaces": None})
        return _dedupe(out)

    def _proposal(self, meta: dict[str, Any], data: dict[str, Any], out: list[dict[str, Any]],
                  claim: bool = False) -> dict[str, Any]:
        contract = data.get("contract") or {}
        seen: dict[str, set[str]] = {}
        for c in out:
            seen.setdefault(c["field"], set()).add(c["value"])
        kinds = {f.get("id"): f.get("kind") for f in contract.get("fields") or []}
        unsure = sorted(f for f, vs in seen.items() if len(vs) > 1 and kinds.get(f) != "set")
        need = [f.get("id") for f in contract.get("fields") or [] if f.get("required") and f.get("id") not in seen]
        return {"taskType": str(meta.get("taskType") or contract.get("taskType") or ""), "candidates": out,
                "uncertainties": unsure, "questions": [f"Which {f}?" for f in need + unsure],
                "complete": claim or not (need or unsure)}

    def usage(self, request: dict[str, Any], reply: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"metric": "input_tokens", "report": "final", "value": tokens(request.get("data")), "unit": "token"},
                {"metric": "output_tokens", "report": "final", "value": tokens(reply.get("data")), "unit": "token"}]


@provider("provider.intakeDouble")
class IntakeDouble(LocalInterpreter):
    """The local interpreter as a deterministic test double of an Agent that misbehaves, through its test-fault
    settings: `malformed` (an unparsed proposal), `forgeSpan` (the first candidate's span moved by one byte),
    `forgeValue` "field=value" (a value quoted as the whole last message) and `claimComplete` (claims completeness).
    Only a double acts on them (`impls.is_double`); the real interpreter has no such settings."""

    double = True
    models = ("intake-double",)  # the model identities it serves (the first answers an unnamed request)

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if settings.get("malformed"):
            return "done", {"proposal": {"taskType": meta.get("taskType"), "candidates": "unparsed"}}
        out = self._candidates(meta, data)
        history = data.get("history") or []
        if settings.get("forgeSpan") and out:
            out[0] = dict(out[0], start=out[0]["start"] + 1)
        forged = settings.get("forgeValue")
        if forged and "=" in str(forged) and history:
            field, value = str(forged).split("=", 1)
            text = history[-1]["text"]
            out.append({"field": field, "value": value, "unit": None, "quote": text, "version": history[-1]["version"],
                        "start": 0, "end": len(text.encode()), "transform": "identity", "correction": False,
                        "replaces": None})
        return "done", {"proposal": self._proposal(meta, data, out, bool(settings.get("claimComplete")))}


def _dedupe(cs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen, out = set(), []
    for c in cs:
        k = (c["field"], c["version"], c["start"], c["end"], c["correction"])
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


# =========================================================================== state and reports
def _put(ctx: Any, kind: str, body: Any) -> dict[str, Any]:
    return _artifacts(ctx).put(ctx, kind, body)


def _state(ctx: Any, state: dict[str, Any]) -> dict[str, Any]:
    body = _artifacts(ctx).get(state.get("ref"), "intake_state", ctx)
    if state.get("answers") != len(body["answers"]) or list(state.get("unresolved") or []) != body["unresolved"]:
        raise InvalidOutput("the intake state does not match its sealed record")
    return body


def _report(ctx: Any, report: dict[str, Any]) -> dict[str, Any]:
    body = _artifacts(ctx).get(report.get("ref"), "intake_report", ctx)
    if canonical(_plain(_visible(body, report["ref"]))) != canonical(_plain(report)):
        raise InvalidOutput("the validation report does not match its sealed record")
    return body


def _plain(v: Any) -> Any:
    """A value with the engine's annotations of artifact references (their size) left out."""
    if isinstance(v, dict):
        if "ref" in v and "sha256" in v and set(v) <= {"ref", "version", "sha256", "size"}:
            return {k: v[k] for k in ("ref", "version", "sha256")}
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


def _visible(body: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    return {"ref": ref, "disposition": body["disposition"], "fields": body["display"], "missing": body["missing"],
            "conflicts": body["conflicts"], "diagnostics": body["diagnostics"], "question": body["question"],
            "spec": body["spec"], "deadline": body["deadline"]}


def _view(st: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    return {"ref": ref, "answers": len(st["answers"]), "unresolved": list(st["unresolved"])}


@impl("intake.open")
def open_(desc: dict[str, Any]):
    return _opener(mixed=False)


@impl("intake.open-mixed")
def open_mixed(desc: dict[str, Any]):
    """Open for a MixedMessage request: the same state (sealed over the whole request, items included, so a repeat
    verifies them too), and a history whose entries carry their message's items: the request's in order, an
    answer's none (an answer is text)."""
    return _opener(mixed=True)


def _documents(ver: str, req: dict[str, Any]) -> list[dict[str, Any]]:
    """The document items of a MixedMessage request as messages of their own: version `<request>#items[i]` (i its
    place among all the items), the document's exact frozen text, so a candidate cites a span of one document by its
    own byte offsets and never spans two documents or a document and the text."""
    return [{"version": f"{ver}#items[{i}]", "name": it.get("name"), "text": it["text"]}
            for i, it in enumerate(req.get("items") or []) if isinstance(it, dict) and isinstance(it.get("text"), str)]


def _messages(st: dict[str, Any]) -> list[tuple[str, str, dict[str, Any] | None]]:
    """The citable messages of an intake state in order: the request text, its documents, then the answers."""
    return ([(st["request"]["version"], st["request"]["text"], None)] +
            [(d["version"], d["text"], None) for d in st["request"].get("documents") or []] +
            [(a["version"], a["text"], a) for a in st["answers"]])


def _label(c: dict[str, Any]) -> str:
    return c["value"] + (f" {c['unit']}" if c.get("unit") else "")


def _held(old: dict[str, Any] | None) -> set[str]:
    """The readings a combined field holds: its value, or every value of its conflict."""
    if old is None:
        return set()
    return set(old["conflict"]) if "conflict" in old else {_label(old)}


def _opener(mixed: bool):
    def run(ctx, values):
        req, slot, contract = values["request"], values["slot"], values["contract"]
        if slot.get("tag") == "uninitialized":
            if slot.get("state") is not None:
                raise InvalidOutput("an uninitialized slot carries no state")
            ver = _request_version(ctx, req)
            body = {"request": {"version": ver, "digest": _digest(req), "text": req["text"],
                                **({"documents": _documents(ver, req)} if mixed else {})},
                    "contract": _digest(contract), "taskType": contract["taskType"], "answers": [],
                    "unresolved": [f["id"] for f in contract["fields"] if f["required"]], "deadline": None}
            ref = _put(ctx, "intake_state", body)
        else:
            if slot.get("state") is None:
                raise InvalidOutput("an active slot carries its state")
            ref = slot["state"]["ref"]
            body = _state(ctx, slot["state"])
            if body["request"]["digest"] != _digest(req) or body["contract"] != _digest(contract):
                raise InvalidOutput("the carried intake state belongs to another request or contract")
        history = [{"version": body["request"]["version"], "kind": "request", "text": body["request"]["text"],
                    "questionId": None}]
        if mixed:  # the request carries its items; each document is then its own citable message
            history[0]["items"] = list(req.get("items") or [])
            history += [{"version": d["version"], "kind": "document", "text": d["text"], "questionId": None,
                         "items": []} for d in body["request"].get("documents") or []]
        history += [{"version": a["version"], "kind": "answer", "text": a["text"], "questionId": a["questionId"],
                     **({"items": []} if mixed else {})} for a in body["answers"]]
        return NativeResult("done", {"state": _view(body, ref), "history": history},
                            note=f"{len(body['answers'])} replies so far")
    return run


# =========================================================================== the trusted validator
def _check(c: dict[str, Any], fields: dict[str, Any], texts: dict[str, str]) -> str | None:
    """Why the candidate is not supported by the bytes it cites under the contract (None: supported)."""
    f = fields.get(c.get("field"))
    if f is None:
        return "not a field of the task contract"
    if c.get("version") not in texts:
        return "cites a message that is not in this intake"
    quote = _span(texts[c["version"]], c.get("start"), c.get("end"))
    if quote is None or quote != c.get("quote"):
        return "the quoted bytes are not the message's"
    if c.get("correction"):
        for e in f["corrections"]:
            mt = re.fullmatch(e, quote)
            if mt and _norm(f, mt.group("new")) == c.get("value") and _norm(f, mt.group("old")) == c.get("replaces"):
                return _allowed(f, c["value"])
        return "not an explicit correction under the contract"
    if f["kind"] == "quantity":
        mt = QUANTITY.fullmatch(quote)
        if mt is None:
            return "not a number"
        try:
            if float(mt.group("n")) != float(c.get("value")):
                return "the value is not the quoted number"
        except (TypeError, ValueError):
            return "the value is not a number"
        spelled = mt.group("u")
        unit = f["units"].get(spelled.lower()) if spelled else None
        if spelled and unit is None:
            return f"{spelled!r} is not a supported unit spelling"
        if unit != c.get("unit"):
            return "the unit is not the quoted one"
        if unit is not None and unit != f["unit"]:
            return f"{unit} has no declared conversion to {f['unit']}"
        return None
    if _norm(f, quote) != c.get("value"):
        return "the value is not the quoted text or its declared spelling"
    return _allowed(f, c["value"])


def _norm(f: dict[str, Any], spelled: str) -> str:
    return f["aliases"].get(spelled.lower(), spelled) if f["aliases"] else spelled


def _allowed(f: dict[str, Any], value: str) -> str | None:
    if f["values"] and value not in f["values"]:
        return f"{value!r} is not an allowed value"
    if f.get("pattern") and not re.fullmatch(f["pattern"], value):
        return f"{value!r} does not have the declared form"
    return None


def _origin(c: dict[str, Any]) -> dict[str, Any]:
    return {"source": "message", "version": c["version"], "bytes": [c["start"], c["end"]], "quote": c["quote"],
            "transform": c["transform"] if c["transform"] in ("identity", "synonym", "correction") else "identity"}


def _combine(contract: dict[str, Any], st: dict[str, Any], accepted: list[dict[str, Any]],
             diagnostics: list[str]) -> dict[str, dict[str, Any]]:
    """Field values in message order: a later message adds compatible facts, an addressed answer settles its asked
    fields, an explicit correction supersedes the value it cites; two readings without precedence conflict."""
    fields = {f["id"]: f for f in contract["fields"]}
    docs = {d["version"] for d in st["request"].get("documents") or []}
    order = [(ver, ans) for ver, _, ans in _messages(st)]
    cur: dict[str, dict[str, Any]] = {}
    for ver, ans in order:
        cs = [c for c in accepted if c["version"] == ver]
        fixes = [c for c in cs if c["correction"]]
        plain = [c for c in cs if not c["correction"] and not any(
            x["field"] == c["field"] and x["start"] <= c["start"] and c["end"] <= x["end"] for x in fixes)]
        asked = set((ans or {}).get("asked") or [])
        for fid, f in fields.items():
            mine = [c for c in plain if c["field"] == fid]
            if f["kind"] == "set":
                if mine:
                    slot = cur.setdefault(fid, {"values": [], "origins": []})
                    for c in mine:
                        if c["value"] not in slot["values"]:
                            slot["values"].append(c["value"])
                        slot["origins"].append(_origin(c))
                continue
            readings: dict[str, list[dict[str, Any]]] = {}
            for c in mine:
                readings.setdefault(canonical([c["value"], c["unit"]]), []).append(c)
            old = cur.get(fid)
            doc_conflict = old is not None and "conflict" in old and any(o["version"] in docs for o in old["origins"])
            if mine and old is not None and (ver in docs or (doc_conflict and fid not in asked)):
                # a request's documents are read together: a reading never replaces another one of the request, the
                # field holds every reading (a conflict) until an addressed answer or an explicit correction settles it
                held = _held(old) | {_label(c) for c in mine}
                origins = old["origins"] + [_origin(c) for c in mine]
                # agreeing evidence keeps the field's metadata (what a correction superseded); a conflict keeps it too
                meta = {k: v for k, v in old.items() if k not in ("value", "unit", "conflict", "origins")}
                cur[fid] = ({**meta, "value": old["value"], "unit": old["unit"], "origins": origins} if len(held) == 1
                            else {**meta, "conflict": sorted(held), "origins": origins})
            elif len(readings) > 1:
                cur[fid] = {"conflict": sorted({c["value"] + (f" {c['unit']}" if c["unit"] else "") for c in mine}),
                            "origins": [_origin(c) for c in mine]}
            elif readings:
                (k, group), = readings.items()
                c = group[0]
                new = {"value": c["value"], "unit": c["unit"], "origins": [_origin(x) for x in group]}
                old = cur.get(fid)
                if old is None or "conflict" in old or fid in asked:
                    cur[fid] = new
                elif canonical([old["value"], old["unit"]]) == k:
                    old["origins"] += new["origins"]
                else:
                    cur[fid] = {"conflict": sorted({old["value"], c["value"]}), "origins": old["origins"] + new["origins"]}
            for c in (x for x in fixes if x["field"] == fid):
                old = cur.get(fid)
                held = [old["value"]] if old and "value" in old else (old or {}).get("conflict") or []
                if c["replaces"] not in held:
                    diagnostics.append(f"{fid}: the correction replaces {c['replaces']!r}, which the task does not hold")
                    continue
                cur[fid] = {"value": c["value"], "unit": None if f["kind"] != "quantity" else (old or {}).get("unit"),
                            "origins": [_origin(c)], "supersedes": (old or {}).get("origins") or []}
    return cur


def _display(f: dict[str, Any], v: dict[str, Any]) -> str:
    if "conflict" in v:
        return " | ".join(v["conflict"])
    if f["kind"] == "set":
        return ", ".join(v["values"])
    return v["value"] + (f" {v['unit']}" if v.get("unit") else "")


def _required(f: dict[str, Any], cur: dict[str, Any]) -> bool:
    """A required field is waived while a field it names in `unless` holds a value (an explicitly selected profile
    supplies what the user would otherwise state)."""
    return f["required"] and not any("value" in (cur.get(k) or {}) for k in f.get("unless") or ())


@impl("intake.validate")
def validate(desc: dict[str, Any]):
    def run(ctx, values):
        st = _state(ctx, values["state"])
        contract, proposal, profiles = values["contract"], values["proposal"], values["profiles"]
        if st["contract"] != _digest(contract):
            raise InvalidOutput("the intake state was opened under another task contract")
        fields = {f["id"]: f for f in contract["fields"]}
        texts = {ver: text for ver, text, _ in _messages(st)}
        diagnostics: list[str] = []
        if proposal["taskType"] != contract["taskType"]:
            diagnostics.append(f"the proposal names task type {proposal['taskType']!r}; the contract's is used")
        accepted = []
        for c in proposal["candidates"]:
            why = _check(c, fields, texts)
            if why:
                diagnostics.append(f"{c.get('field')} {c.get('value')!r}: {why}")
            else:
                accepted.append(c)
        cur = _combine(contract, st, accepted, diagnostics)
        missing, conflicts = [], []
        for fid, f in fields.items():
            v = cur.get(fid)
            if v is not None and "conflict" in v:
                conflicts.append(fid)
            elif f["kind"] == "quantity" and v is not None and v.get("unit") is None:
                diagnostics.append(f"{fid}: {v['value']} has no unit; a bare number supplies neither unit nor metric")
                missing.append(fid)
            elif _required(f, cur) and (v is None or (f["kind"] == "set" and not v["values"])):
                missing.append(fid)
        unresolved = [fid for fid in fields if fid in missing or fid in conflicts]
        answers = len(st["answers"])
        spec_ref = question = None
        deadline = st["deadline"]
        profile = None
        if not unresolved:
            keys = list(contract["profileFields"])
            if keys:
                want = {k: _display(fields[k], cur[k]) for k in keys if k in cur}
                profile = next((p for p in profiles if all(p["fields"].get(k) == want.get(k) for k in keys)), None)
            disposition = "unavailable" if keys and profile is None else "ready"
            if disposition == "unavailable":
                diagnostics.append("no supplied profile matches " + ", ".join(f"{k}={want.get(k)}" for k in keys))
        else:
            disposition = "ask" if answers < contract["maxReplies"] else "limit"
        if disposition == "ready":
            params = {}
            for fid, v in cur.items():
                f = fields[fid]
                params[fid] = (list(v["values"]) if f["kind"] == "set" else
                               {"value": float(v["value"]), "unit": v["unit"]} if f["kind"] == "quantity" else v["value"])
            spec = {"taskType": contract["taskType"], "parameters": params,
                    "constraints": {fid: params[fid] for fid in params if fields[fid]["kind"] == "set"},
                    "validatorRevision": f"{VALIDATOR}/{contract['revision']}",
                    "origins": {fid: v["origins"] for fid, v in cur.items()},
                    "superseded": {fid: v["supersedes"] for fid, v in cur.items() if v.get("supersedes")},
                    "openFields": [], "profile": profile["id"] if profile else None,
                    "messages": list(texts), "request": st["request"]["version"], "contract": st["contract"]}
            spec_ref = _put(ctx, "task_spec", spec)
        if disposition == "ask":
            if deadline is None:
                deadline = ctx.now() + contract["windowSeconds"]
            labels = {fid: fields[fid]["label"] for fid in fields}
            parts = [f"Which {labels[fid]}: {' or '.join(cur[fid]['conflict'])}?" for fid in conflicts]
            if missing:
                parts.insert(0, "Please give " + ", ".join(labels[fid] for fid in missing) + ".")
            question = {"id": f"q{answers + 1}", "fields": unresolved, "editable": list(fields), "prompt": " ".join(parts),
                        "stateVersion": answers + 1, "turnsLeft": contract["maxReplies"] - answers, "deadline": deadline}
        body = {"revision": f"{VALIDATOR}/{contract['revision']}", "disposition": disposition,
                "display": {fid: _display(fields[fid], v) for fid, v in cur.items()},
                "origins": {fid: v["origins"] for fid, v in cur.items()}, "missing": missing, "conflicts": conflicts,
                "unresolved": unresolved, "diagnostics": diagnostics, "question": question, "spec": spec_ref,
                "deadline": deadline, "state": values["state"]["ref"], "answers": answers,
                "profile": profile["id"] if profile else None, "proposal": _digest(proposal)}
        ref = _put(ctx, "intake_report", body)
        key = "cq-" + hashlib.sha256(ctx.op_id.encode()).hexdigest()[:24]
        return NativeResult("done", {"report": _visible(body, ref), "disposition": disposition, "key": key},
                            note=f"{disposition}: " + (", ".join(unresolved) or "complete"))
    return run


# =========================================================================== results
def _result(tag: str, spec: Any, gaps: list[str], reason: str) -> dict[str, Any]:
    return {"tag": tag, "spec": spec, "gaps": list(gaps), "reason": reason}


@impl("intake.seal")
def seal(desc: dict[str, Any]):
    def run(ctx, values):
        rep = _report(ctx, values["report"])
        if rep["disposition"] != "ready" or rep["spec"] is None:
            raise InvalidOutput("only a ready report carries a TaskSpec to seal")
        _artifacts(ctx).get(rep["spec"], "task_spec", ctx)
        return NativeResult("done", {"result": _result("ready", rep["spec"], [], "ready")})
    return run


@impl("intake.gapResult")
def gap_result(desc: dict[str, Any]):
    reason = desc["reason"]
    want = {"clarification_limit": "limit", "profile_unavailable": "unavailable", "clarification_timeout": "ask"}[reason]

    def run(ctx, values):
        rep = _report(ctx, values["report"])
        if rep["disposition"] != want:
            raise InvalidOutput(f"{desc['ref']} takes a {want} report, not {rep['disposition']}")
        gaps = rep["unresolved"] if reason != "profile_unavailable" else ["profile"]
        return NativeResult("done", {"result": _result("incomplete", None, gaps, reason)}, note=reason)
    return run


@impl("intake.ask")
def ask(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        ans = payload.get("value")
        if payload.get("waitKey") != values["key"] or not isinstance(ans, dict):
            return None
        rep = _report(ctx, values["report"])
        if rep["question"] is None or ans.get("questionId") != rep["question"]["id"] or not _admitted(ctx, ans):
            return None  # only an admitted answer to this question resolves it (no callback or approval payload)
        return NativeResult("answered", {"answer": ans}, note=f"answered by {payload.get('actor') or 'respondent'}")
    return resolve


@impl("intake.append")
def append(desc: dict[str, Any]):
    def run(ctx, values):
        return _append(ctx, values)
    return run


def _append(ctx: Any, values: dict[str, Any]) -> NativeResult:
    st = _state(ctx, values["state"])
    rep = _report(ctx, values["report"])
    ans = values["answer"]
    if rep["state"] != values["state"]["ref"] or rep["question"] is None or ans["questionId"] != rep["question"]["id"]:
        raise InvalidOutput("the answer does not address this state's question")
    if not _admitted(ctx, ans):
        raise InvalidOutput("the answer is not bound to an admitted answer receipt")
    if any(a["receipt"] == ans["receipt"] or a["version"] == ans["version"] for a in st["answers"]):
        raise InvalidOutput("this answer was already appended")
    nxt = dict(st, answers=st["answers"] + [{"version": ans["version"], "text": ans["text"],
                                               "questionId": ans["questionId"], "receipt": ans["receipt"],
                                               "fields": rep["question"]["editable"],
                                               "asked": rep["question"]["fields"]}],
               unresolved=rep["unresolved"], deadline=rep["deadline"])
    ref = _put(ctx, "intake_state", nxt)
    return NativeResult("done", {"next": {"tag": "active", "state": _view(nxt, ref)},
                                 "fallback": _result("incomplete", None, rep["unresolved"], "budget_exhausted")},
                        note=f"reply {len(nxt['answers'])} appended")


@impl("intake.end")
def end(desc: dict[str, Any]):
    def run(ctx, values):
        res, reason = dict(values["result"]), values["reason"]
        ready = res["tag"] == "ready"
        if ready != (reason == "ready") or ready != (res["spec"] is not None):
            raise InvalidOutput(f"an intake result tagged {res['tag']} cannot leave through {reason}")
        res["reason"] = reason
        return NativeResult("end", {"ready": ready, "result": res}, status="completed" if ready else "partial",
                            note=reason)
    return run


def _spec(ctx: Any, result: dict[str, Any]) -> dict[str, Any]:
    if result.get("tag") != "ready" or result.get("spec") is None:
        raise InvalidOutput("an incomplete intake result carries no dispatchable task")
    return _artifacts(ctx).get(result["spec"], "task_spec", ctx)


@impl("intake.parameters")
def parameters(desc: dict[str, Any]):
    def run(ctx, values):
        spec = _spec(ctx, values["result"])
        out = {k: (", ".join(v) if isinstance(v, list) else f"{v['value']:g} {v['unit']}" if isinstance(v, dict) else v)
               for k, v in spec["parameters"].items()}
        return NativeResult("done", {"params": out})
    return run


@impl("intake.gaps")
def gaps(desc: dict[str, Any]):
    def run(ctx, values):
        res = values["result"]
        if res["tag"] != "incomplete" or res["spec"] is not None:
            raise InvalidOutput("a ready result is not a gap response")
        text = f"Not started: {res['reason']}." + (" Unresolved: " + ", ".join(res["gaps"]) + "." if res["gaps"] else "")
        return NativeResult("done", {"response": {"text": text, "citations": [], "unresolved": list(res["gaps"]),
                                                  "outcome": "partial", "reason": res["reason"], "sources": []}})
    return run


@impl("intake.textResponse")
def text_response(desc: dict[str, Any]):
    def run(ctx, values):
        _spec(ctx, values["result"])
        return NativeResult("done", {"response": {"text": values["text"], "citations": [], "unresolved": [],
                                                  "outcome": "completed", "reason": "ready", "sources": []}})
    return run


@impl("intake.responseEnd")
def response_end(desc: dict[str, Any]):
    def run(ctx, values):
        r = values["response"]
        if r["outcome"] not in ("completed", "partial"):
            raise InvalidOutput(f"a response's outcome is completed or partial, not {r['outcome']}")
        return NativeResult("end", {"response": r}, status=r["outcome"], note=r["reason"])
    return run
