"""The Wiki evidence review pack (`catalog/wiki.json`): a local read-only source adapter (read and search tools over
the project's `source_doc` collection), the trusted gate tasks Open, Assess, Project, Collect and Decide, the End
that renders a sealed candidate, and a deterministic test provider.

The pack holds no graph, wiring or answer. The author draws the graph; the test provider's behaviour comes only from
the pinned Skill's front matter (`role`, `match` {question: [terms]}, `claims` {question: claim id}, optional `ports`
{name: port}, `depends` {claim id: [claim ids]} and `overstate` {claim, revision}, which narrows the `overstate`
fault to one claim or draft revision) and the data and tools it is given. Every source access goes through the Agent's granted tools and is
audited; the gate tasks check decisions against those audit records, never against what a provider says it did.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ...workflows.adapters import InvalidOutput
from ...workflows.native.registry import NativeResult
from .. import service
from . import impl, provider, tool
from .core import tokens

RESEARCH_FINDINGS = ("SOURCE_INVALID", "SOURCE_STALE", "EVIDENCE_MISSING", "SOURCE_CONFLICT")
WRITING_FINDINGS = ("CLAIM_OVERREACH", "CLAIM_MISREAD", "CITATION_ERROR")
UNCHANGED_LIMIT = 2


def _key(e: dict[str, Any]) -> str:
    return f"{e['evidenceId']}@{e['revision']}"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _exact(text: str, start: Any, end: Any, quote: str) -> bool:
    """The quote is exactly the UTF-8 bytes [start, end) of the source, both offsets on character boundaries."""
    raw = text.encode()
    if not (type(start) is int and type(end) is int and 0 <= start < end <= len(raw)):
        return False
    try:
        return raw[start:end].decode() == quote and raw[:start].decode() is not None
    except UnicodeDecodeError:
        return False


# =========================================================================== the local source adapter (tools)
@tool("wiki.read")
def read(box: Any, args: dict[str, Any], desc: dict[str, Any]) -> dict[str, Any]:
    rev = args.get("revision")
    doc = box.host.session.read(service.source_doc, box.project, str(args.get("path") or ""),
                                rev if type(rev) is int else None)
    if doc is None:
        raise LookupError(f"{args.get('path')}@{rev or 'current'} is not readable")
    cur = box.host.session.read(service.source_doc, box.project, doc["path"], None)
    return {"path": doc["path"], "revision": doc["revision"], "scope": doc["scope"], "label": doc["label"],
            "text": doc["text"], "bytes": len(doc["text"].encode()), "sha256": doc["sha256"],
            "current": bool(cur and cur["revision"] == doc["revision"])}


@tool("wiki.search")
def search(box: Any, args: dict[str, Any], desc: dict[str, Any]) -> dict[str, Any]:
    prefix = str(args.get("prefix") or "")
    if not prefix:
        raise LookupError("a search names its permitted prefix")
    terms = [t for t in args.get("terms") or [] if isinstance(t, str) and t]
    docs = box.host.session.read(service.current_sources, box.project, prefix)
    hits = [{"path": d["path"], "revision": d["revision"], "scope": d["scope"], "label": d["label"]}
            for d in docs if any(t in d["text"] for t in terms)]
    return {"questionId": args.get("questionId"), "prefix": prefix, "query": terms, "hits": hits}


# =========================================================================== the deterministic test provider
def _sentence(quote: str, terms: list[str]) -> str:
    parts = [p for p in re.split(r"(?<=\.)\s+", quote) if p]
    return next((p for p in parts if any(t in p for t in terms)), quote)


@provider("provider.wikiDouble")
class WikiDouble:
    """A local stand-in for the four review roles. `role` in the Skill selects the behaviour: research (search per
    critical question, read each hit, submit the inventory), source_review (re-read each submitted revision, check
    the exact bytes, search independently per question), write (one claim per question from verified in-scope
    evidence) and final_review (read each cited original itself and judge every claim–citation pair)."""

    uses_tools = True
    reports = ("input_tokens", "output_tokens")
    models = ("wiki-double",)  # the model identities it serves (the first answers an unnamed request)
    double = True  # a deterministic test double (`impls.is_double`)

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any], toolbox: Any):
        role = meta.get("role")
        fn = {"research": self._research, "source_review": self._source_review, "write": self._write,
              "final_review": self._final_review}.get(role)
        if fn is None:
            from ...workflows.native.registry import Rejected
            raise Rejected("invalid_skill", "the Skill names no role this provider plays",
                           [{"path": "SKILL.md", "code": "invalid_skill", "message": "role is research, source_review, "
                                                                                     "write or final_review"}])
        ports = dict(meta.get("ports") or {})
        p = lambda n: ports.get(n, n)  # noqa: E731
        outs = fn(meta, {k: data.get(p(k)) for k in ("question", "issues", "batch", "verified", "prior", "draft",
                                                     "claims", "context")}, settings, toolbox)
        return "done", {p(k): v for k, v in outs.items()}

    def _research(self, meta, d, settings, box):
        q = d["question"]
        found: dict[str, set[str]] = {}
        gaps = []
        for cq in q["questions"]:
            r = box.call("search", {"questionId": cq["id"], "terms": (meta.get("match") or {}).get(cq["id"], []),
                                    "prefix": q["prefix"]})
            hits = (r["result"] or {}).get("hits") or [] if r["status"] == "ok" else []
            if not hits:
                gaps.append(cq["id"])
            for h in hits:
                found.setdefault(h["path"], set()).add(cq["id"])
        items = []
        for path in sorted(found):
            r = box.call("read", {"path": path})
            if r["status"] != "ok":
                continue
            doc = r["result"]
            items.append({"evidenceId": doc["label"], "revision": doc["revision"], "sourceRef": path,
                          "sourceRevision": doc["revision"], "quote": doc["text"], "start": 0, "end": doc["bytes"],
                          "scope": doc["scope"], "questionIds": sorted(found[path]), "retrievedBy": r["record"]})
        return {"batch": {"items": items, "gaps": gaps, "receipt": {}}}

    def _source_review(self, meta, d, settings, box):
        q, batch = d["question"], d["batch"]
        decisions = []
        for it in batch["items"]:
            if settings.get("omitDecision") in (it["evidenceId"], _key(it)):
                continue
            r = box.call("read", {"path": it["sourceRef"], "revision": it["sourceRevision"]})
            doc = r["result"] if r["status"] == "ok" else None
            if doc is None:
                verdict, reason = "unresolved", "the submitted revision could not be read"
            elif not _exact(doc["text"], it["start"], it["end"], it["quote"]):
                verdict, reason = "rejected", "the quotation is not the exact bytes at its locator"
            elif not doc["current"]:
                verdict, reason = "rejected", "a newer revision supersedes this one"
            else:
                verdict, reason = "approved", f"exact quotation; scope {doc['scope']}"
            decisions.append({"evidenceId": it["evidenceId"], "revision": it["revision"], "verdict": verdict,
                              "checkedRevision": doc["revision"] if doc else it["sourceRevision"],
                              "scope": doc["scope"] if doc else it["scope"], "reason": reason,
                              "readRecord": it["retrievedBy"] if settings.get("borrowRead") else r["record"]})
        searches = []
        for cq in q["questions"]:
            r = box.call("search", {"questionId": cq["id"], "terms": (meta.get("match") or {}).get(cq["id"], []),
                                    "prefix": q["prefix"]})
            searches.append({"questionId": cq["id"], "record": r["record"]})
        return {"report": {"decisions": decisions, "searches": searches, "receipt": {}}}

    def _write(self, meta, d, settings, box):
        q, verified, prior, issues = d["question"], d["verified"] or [], d["prior"] or {}, d["issues"] or []
        ids, deps = meta.get("claims") or {}, meta.get("depends") or {}
        rev = int(prior.get("revision") or 0) + 1
        aim = meta.get("overstate") if isinstance(meta.get("overstate"), dict) else {}
        claims, uncovered = [], []
        for cq in q["questions"]:
            ev = sorted((e for e in verified if cq["id"] in e["questionIds"]), key=_key)
            if not ev or cq["id"] not in ids:
                uncovered.append(cq["id"])
                continue
            text = _sentence(ev[0]["quote"], (meta.get("match") or {}).get(cq["id"], []))
            if settings.get("overstate") and not issues and aim.get("revision", rev) == rev and (
                    ids[cq["id"]] == aim["claim"] if "claim" in aim else not claims):
                text = text.rstrip(".") + " in every release."
            claims.append({"claimId": ids[cq["id"]], "text": text, "questionIds": [cq["id"]],
                           "citations": [_key(ev[0])], "dependsOn": list(deps.get(ids[cq["id"]]) or [])})
        return {"draft": {"revision": rev, "claims": claims, "uncovered": uncovered},
                "claims": {"revision": rev, "claimIds": [c["claimId"] for c in claims]}}

    def _final_review(self, meta, d, settings, box):
        q, draft, ctx = d["question"], d["draft"], d["context"] or {"items": []}
        by = {i["citation"]: i for i in ctx["items"]}
        reads: dict[str, dict[str, Any]] = {}
        verdicts, findings = [], []
        stale: dict[str, list[dict[str, Any]]] = {}
        good: dict[str, bool] = {}
        for c in draft["claims"]:
            ok = True
            for k in c["citations"]:
                ci = by.get(k)
                if ci is None:
                    verdicts.append({"claimId": c["claimId"], "citation": k, "verdict": "unsupported", "readRecord": ""})
                    findings.append({"type": "CITATION_ERROR", "questionIds": c["questionIds"],
                                     "claimIds": [c["claimId"]], "evidence": [k]})
                    ok = False
                    continue
                if ci["sourceRef"] not in reads:
                    reads[ci["sourceRef"]] = box.call("read", {"path": ci["sourceRef"]})
                r = reads[ci["sourceRef"]]
                doc = r["result"] if r["status"] == "ok" else None
                if doc is None or doc["revision"] != ci["sourceRevision"]:
                    verdict = "stale"
                    stale.setdefault(k, []).append(c)
                elif c["text"] in doc["text"].encode()[ci["start"]:ci["end"]].decode(errors="replace"):
                    verdict = "supported"
                else:
                    verdict = "unsupported"
                    findings.append({"type": "CLAIM_OVERREACH", "questionIds": c["questionIds"],
                                     "claimIds": [c["claimId"]], "evidence": [k]})
                ok = ok and verdict == "supported"
                verdicts.append({"claimId": c["claimId"], "citation": k, "verdict": verdict, "readRecord": r["record"]})
            good[c["claimId"]] = ok
        for k, cs in sorted(stale.items()):
            findings.append({"type": "SOURCE_STALE", "evidence": [k], "claimIds": sorted(c["claimId"] for c in cs),
                             "questionIds": sorted({x for c in cs for x in c["questionIds"]})})
        coverage = []
        for cq in q["questions"]:
            mine = [c for c in draft["claims"] if cq["id"] in c["questionIds"]]
            coverage.append({"questionId": cq["id"], "covered": bool(mine) and all(good[c["claimId"]] for c in mine)})
            if not mine:
                findings.append({"type": "EVIDENCE_MISSING", "questionIds": [cq["id"]], "claimIds": [], "evidence": []})
        return {"report": {"verdicts": verdicts, "coverage": coverage, "findings": findings, "receipt": {}}}

    def usage(self, request: dict[str, Any], reply: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"metric": "input_tokens", "report": "final", "value": tokens(request.get("data")), "unit": "token"},
                {"metric": "output_tokens", "report": "final", "value": tokens(reply.get("data")), "unit": "token"}]


# =========================================================================== the carried state
EMPTY: dict[str, Any] = {"question": None, "evidence": {}, "searches": {}, "draft": None, "claims": {},
                         "findings": [], "coverage": {}, "progress": {"fingerprint": None, "unchanged": 0},
                         "writtenFrom": [], "sourceOutcome": None, "review": None, "researched": False, "judged": None}


def _world(ctx: Any) -> Any:
    return ctx.adapters.world


def _load(ctx: Any, state: dict[str, Any]) -> dict[str, Any]:
    if state.get("ref") is None:
        return json.loads(json.dumps(EMPTY))
    return {**json.loads(json.dumps(EMPTY)), **_world(ctx).artifacts.get(state["ref"], "wiki_state", ctx)}


def _save(ctx: Any, phase: str, st: dict[str, Any]) -> dict[str, Any]:
    return {"phase": phase, "ref": _world(ctx).artifacts.put(ctx, "wiki_state", st)}


def _approved(st: dict[str, Any], in_scope: bool = False) -> list[str]:
    target = (st.get("question") or {}).get("targetScope")
    return sorted(k for k, e in st["evidence"].items()
                  if e["status"] == "approved" and (not in_scope or e["verifiedScope"] == target))


def _usable_for(st: dict[str, Any], qid: str) -> list[str]:
    return [k for k in _approved(st, True) if qid in st["evidence"][k]["questionIds"]]


def _issue_key(f: dict[str, Any]) -> tuple:
    return (f["type"], tuple(sorted(f.get("questionIds") or [])),
            tuple(sorted(f.get("evidence") or [])) if f["type"] != "EVIDENCE_MISSING" else ())


def _fingerprint(st: dict[str, Any], blocking: list[dict[str, Any]]) -> str:
    """Sorted approved source references, revisions, locators, quote digests and verified scopes, and the open
    blocking issue types with their questions and missing requirements. Evidence and finding ids are ignored."""
    sup = sorted((e["sourceRef"], e["sourceRevision"], e["start"], e["end"], _sha(e["quote"]), e["verifiedScope"])
                 for k, e in st["evidence"].items() if e["status"] == "approved")
    return _sha(json.dumps([sup, sorted({_issue_key(f) for f in blocking})]))


def _gaps(st: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"type": "EVIDENCE_MISSING", "questionIds": [q], "claimIds": [], "evidence": []}
            for q in st["question"]["ids"]
            if not st["searches"].get(q) or not _usable_for(st, q)]


def _sanitize(f: dict[str, Any]) -> dict[str, Any]:
    return {k: list(f.get(k) or []) if k != "type" else f["type"] for k in ("type", "questionIds", "claimIds", "evidence")}


def _invalidate(st: dict[str, Any], key: str, status: str) -> None:
    e = st["evidence"].get(key)
    if e is not None and e["status"] == "approved":
        e["status"] = status
    for c in st["claims"].values():
        if key in c["citations"] and c["status"] == "approved":
            c["status"] = "open"


def _reopen_dependents(st: dict[str, Any]) -> None:
    changed = True
    while changed:
        changed = False
        for c in st["claims"].values():
            if c["status"] == "approved" and any(st["claims"].get(d, {}).get("status") != "approved"
                                                 for d in c["dependsOn"]):
                c["status"], changed = "open", True


def _fresh(ctx: Any, st: dict[str, Any]) -> None:
    """A fresh observation of every approved original (outside any write transaction): a newer current revision
    invalidates the evidence and reopens every dependent claim, unchanged prose included."""
    host, project = _world(ctx).host, _world(ctx).project_of(ctx)
    for k in _approved(st):
        e = st["evidence"][k]
        cur = host.session.read(service.source_doc, project, e["sourceRef"], None)
        if cur is None or cur["revision"] != e["sourceRevision"]:
            _invalidate(st, k, "stale")
    _reopen_dependents(st)


def _records(ctx: Any, receipt: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from ..host import tool_records

    ids = list(receipt.get("records") or [])
    recs = tool_records(_world(ctx).host, ids)
    for rid in ids:
        r = recs.get(rid)
        if r is None or r["op"] != receipt.get("op") or r["role"] != receipt.get("role"):
            raise InvalidOutput(f"{rid} is not an audit record of the attempt that reported it")
    return recs


# =========================================================================== the gate tasks
@impl("wiki.open")
def open_(desc: dict[str, Any]):
    def run(ctx, values):
        st = _load(ctx, values["state"])
        phase = values["state"]["phase"]
        issues = [_sanitize(f) for f in st["findings"] if f["type"] in RESEARCH_FINDINGS]
        ready = phase == "rewrite" and bool(st["question"]) and bool(_approved(st, True)) and st["draft"] is not None
        return NativeResult("done", {"phase": phase, "issues": issues, "ready": ready})
    return run


@impl("wiki.assess")
def assess(desc: dict[str, Any]):
    def run(ctx, values):
        q, batch, report = values["question"], values["batch"], values["report"]
        st = _load(ctx, values["state"])
        st["question"] = {"targetScope": q["targetScope"], "scopes": list(q["scopes"]),
                          "ids": [c["id"] for c in q["questions"]]}
        if report["receipt"]["role"] == batch["receipt"]["role"]:
            raise InvalidOutput("the source review is not independent of the research")
        recs = _records(ctx, report["receipt"])
        _records(ctx, batch["receipt"])
        mine = set(report["receipt"]["records"])
        submitted = {_key(i): i for i in batch["items"]}
        decided: dict[str, dict[str, Any]] = {}
        for d in report["decisions"]:
            k = _key(d)
            if k in decided:
                raise InvalidOutput(f"{k} has two source decisions")
            if k not in submitted:
                raise InvalidOutput(f"{k} was not submitted in this batch")
            decided[k] = d
        missing = sorted(set(submitted) - set(decided))
        if missing:
            raise InvalidOutput(f"no source decision for {', '.join(missing)}")
        project = _world(ctx).project_of(ctx)
        for k, d in sorted(decided.items()):
            it = submitted[k]
            rec = recs.get(d["readRecord"]) if d["readRecord"] in mine else None
            if rec is None or rec["action"] != "read" or (rec["args"] or {}).get("path") != it["sourceRef"]:
                raise InvalidOutput(f"{k}: the decision cites no read of {it['sourceRef']} by this Source Review attempt")
            if d["verdict"] not in ("approved", "rejected", "unresolved"):
                raise InvalidOutput(f"{k}: verdict is approved, rejected or unresolved")
            if d["scope"] not in q["scopes"]:
                raise InvalidOutput(f"{k}: scope {d['scope']} is outside the run's scope vocabulary")
            read_ok = rec["status"] == "ok" and (rec["result"] or {}).get("revision") == it["sourceRevision"]
            if d["verdict"] == "approved" and not read_ok:
                raise InvalidOutput(f"{k}: an approval needs a successful read")
            doc = _world(ctx).host.session.read(service.source_doc, project, it["sourceRef"], it["sourceRevision"])
            exact = doc is not None and _exact(doc["text"], it["start"], it["end"], it["quote"])
            status = "approved" if d["verdict"] == "approved" and exact else d["verdict"] if d["verdict"] != "approved" \
                else "rejected"
            for other, e in list(st["evidence"].items()):
                if e["evidenceId"] == it["evidenceId"] and e["revision"] < it["revision"]:
                    _invalidate(st, other, "stale")
            st["evidence"][k] = {**{f: it[f] for f in ("evidenceId", "revision", "sourceRef", "sourceRevision", "quote",
                                                       "start", "end", "questionIds")},
                                 "status": status, "verifiedScope": d["scope"], "readRecord": d["readRecord"]}
        searched = {}
        for qid in st["question"]["ids"]:
            s = next((s for s in report["searches"] if s["questionId"] == qid and s["record"] in mine), None)
            rec = recs.get(s["record"]) if s else None
            if rec is None or rec["action"] != "search" or (rec["args"] or {}).get("questionId") != qid:
                raise InvalidOutput(f"no independent search for {qid} by this Source Review attempt")
            searched[qid] = rec["status"] == "ok"
        st["searches"] = searched
        _reopen_dependents(st)
        st["findings"] = [f for f in st["findings"] if f["type"] in WRITING_FINDINGS]
        gaps = _gaps(st)
        fp = _fingerprint(st, gaps)
        prev = st["progress"]
        count = prev["unchanged"] + 1 if prev["fingerprint"] == fp else 0
        changed = bool(_approved(st, True)) and _approved(st, True) != sorted(st["writtenFrom"])
        repair = any(f["type"] in WRITING_FINDINGS for f in st["findings"]) and bool(_approved(st, True))
        if changed:
            outcome = "usable"
        elif gaps and count < UNCHANGED_LIMIT:
            outcome = "need_evidence"
        elif repair:
            outcome = "usable"
        else:
            outcome = "unresolved"
        if outcome != "usable":
            st["progress"] = {"fingerprint": fp, "unchanged": count}
        st.update(sourceOutcome=outcome, researched=True, review=None)
        return NativeResult("done", {"updated": _save(ctx, values["state"]["phase"], st), "ready": outcome == "usable"})
    return run


@impl("wiki.project")
def project(desc: dict[str, Any]):
    def run(ctx, values):
        st = _load(ctx, values["state"])
        keys = _approved(st, True)
        verified = [{**{f: st["evidence"][k][f] for f in ("evidenceId", "revision", "sourceRef", "sourceRevision",
                                                         "start", "end", "quote", "questionIds")},
                     "scope": st["evidence"][k]["verifiedScope"]} for k in keys]
        draft = st["draft"] or {"revision": 0, "claims": []}
        prior = {"revision": draft["revision"],
                 "claims": [c for c in draft["claims"] if all(k in keys for k in c["citations"])]}
        issues = [_sanitize(f) for f in st["findings"] if f["type"] in WRITING_FINDINGS]
        context = {"items": [{"citation": k, "sourceRef": st["evidence"][k]["sourceRef"],
                              "sourceRevision": st["evidence"][k]["sourceRevision"], "start": st["evidence"][k]["start"],
                              "end": st["evidence"][k]["end"]} for k in keys]}
        return NativeResult("done", {"verified": verified, "prior": prior, "issues": issues, "context": context})
    return run


@impl("wiki.collect")
def collect(desc: dict[str, Any]):
    def run(ctx, values):
        st = _load(ctx, values["state"])
        draft, index = values["draft"], values["claims"]
        if index["revision"] != draft["revision"] or index["claimIds"] != [c["claimId"] for c in draft["claims"]]:
            raise InvalidOutput("the claim index is not a projection of the same draft revision")
        st["review"] = {"draft": draft, "report": values["report"]}
        st["writtenFrom"] = _approved(st, True)
        return NativeResult("done", {"updated": _save(ctx, values["state"]["phase"], st)})
    return run


def _check_draft(draft: dict[str, Any]) -> None:
    ids = [c["claimId"] for c in draft["claims"]]
    if len(set(ids)) != len(ids):
        raise InvalidOutput("claim ids are not unique in the draft")
    deps = {c["claimId"]: list(c["dependsOn"]) for c in draft["claims"]}
    for c, ds in deps.items():
        for d in ds:
            if d not in deps:
                raise InvalidOutput(f"{c} depends on {d}, which is not in the draft")
    seen: dict[str, int] = {}

    def visit(n: str) -> None:
        if seen.get(n) == 1:
            raise InvalidOutput(f"the claim dependencies have a cycle through {n}")
        if seen.get(n) == 2:
            return
        seen[n] = 1
        for d in deps[n]:
            visit(d)
        seen[n] = 2
    for n in deps:
        visit(n)


def _review_gate(ctx: Any, st: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply the staged review: every claim–citation verdict backed by this reviewer's own successful read, a
    coverage judgment per critical question, invalidations and the claim statuses. Returns the open findings."""
    draft, report = st["review"]["draft"], st["review"]["report"]
    _check_draft(draft)
    recs = _records(ctx, report["receipt"])
    mine = set(report["receipt"]["records"])
    verdicts: dict[tuple[str, str], dict[str, Any]] = {}
    for v in report["verdicts"]:
        k = (v["claimId"], v["citation"])
        if k in verdicts:
            raise InvalidOutput(f"{k[0]} has two verdicts for {k[1]}")
        verdicts[k] = v
    for c in draft["claims"]:
        for cit in c["citations"]:
            v = verdicts.get((c["claimId"], cit))
            if v is None:
                raise InvalidOutput(f"no review verdict for {c['claimId']} citing {cit}")
            if v["verdict"] == "supported":
                e = st["evidence"].get(cit)
                rec = recs.get(v["readRecord"]) if v["readRecord"] in mine else None
                if e is None or rec is None or rec["action"] != "read" or rec["status"] != "ok" \
                        or (rec["args"] or {}).get("path") != e["sourceRef"] \
                        or (rec["result"] or {}).get("revision") != e["sourceRevision"]:
                    raise InvalidOutput(f"{c['claimId']}: the approval of {cit} has no read by this Final Review attempt")
    judged = {j["questionId"]: j["covered"] for j in report["coverage"]}
    if set(judged) != set(st["question"]["ids"]):
        raise InvalidOutput("the review has no coverage judgment for every critical question")
    findings = [dict(f) for f in report["findings"]]
    for f in findings:
        if f["type"] in ("SOURCE_STALE", "SOURCE_INVALID"):
            for k in f["evidence"]:
                _invalidate(st, k, "stale" if f["type"] == "SOURCE_STALE" else "rejected")
    writing = {c for f in findings if f["type"] in WRITING_FINDINGS for c in f["claimIds"]}
    st["claims"] = {}
    for c in draft["claims"]:
        ok = c["claimId"] not in writing and all(
            verdicts[(c["claimId"], k)]["verdict"] == "supported" and k in _approved(st, True) for k in c["citations"])
        st["claims"][c["claimId"]] = {**c, "status": "approved" if ok else "open"}
    st["draft"] = draft
    st["judged"] = {"coverage": {q: bool(judged[q]) for q in st["question"]["ids"]}}
    _reopen_dependents(st)
    st["coverage"] = {q: bool(judged[q]) and any(c["status"] == "approved" and q in c["questionIds"]
                                                 for c in st["claims"].values()) for q in st["question"]["ids"]}
    return findings


@impl("wiki.decide")
def decide(desc: dict[str, Any]):
    def run(ctx, values):
        st = _load(ctx, values["state"])
        if st["question"] is None:
            raise InvalidOutput("no source pass has run: the state has no question")
        rnd = int(values["round"])
        reviewed = st["review"] is not None
        findings = _review_gate(ctx, st) if reviewed else list(st["findings"])
        if reviewed:
            st["judged"]["round"] = rnd
        _fresh(ctx, st)
        for c in st["claims"].values():
            if any(k not in _approved(st, True) for k in c["citations"]):
                c["status"] = "open"
        _reopen_dependents(st)
        qids = st["question"]["ids"]
        st["coverage"] = {q: st["coverage"].get(q, False) and any(
            c["status"] == "approved" and q in c["questionIds"] for c in st["claims"].values()) for q in qids}
        uncovered = [q for q in qids if not st["coverage"][q]]
        research = [f for f in findings if f["type"] in RESEARCH_FINDINGS and
                    (f["type"] != "EVIDENCE_MISSING" or any(not _usable_for(st, q) for q in f["questionIds"]))]
        research += [g for g in _gaps(st) if _issue_key(g) not in {_issue_key(f) for f in research}]
        writing = [f for f in findings if f["type"] in WRITING_FINDINGS
                   and any(st["claims"].get(c, {}).get("status") != "approved" for c in f["claimIds"])]
        if reviewed:
            if st["researched"]:
                fp = _fingerprint(st, research)
                prev = st["progress"]
                st["progress"] = {"fingerprint": fp,
                                  "unchanged": prev["unchanged"] + 1 if prev["fingerprint"] == fp else 0}
            remaining = st["progress"]["unchanged"] < UNCHANGED_LIMIT
            surviving_ok = all(c["status"] == "approved" for c in st["claims"].values())
            if not uncovered and surviving_ok and not research and not writing:
                outcome = "approved"
            elif research and remaining:
                outcome = "need_evidence"
            elif writing:
                outcome = "rewrite"
            else:
                outcome = "unresolved"
        else:
            outcome = st["sourceOutcome"] if st["sourceOutcome"] in ("need_evidence", "unresolved") else "unresolved"
        open_ = research + writing
        for i, f in enumerate(open_, 1):
            f["id"] = f"F{rnd}.{i}"
        claims = [c for c in st["claims"].values() if c["status"] == "approved"]
        by = st["evidence"]
        snapshot = {"round": rnd, "outcome": outcome,
                    "claims": [{"claimId": c["claimId"], "text": c["text"], "questionIds": c["questionIds"],
                                "citations": c["citations"]} for c in claims],
                    "citations": [{"claimId": c["claimId"], "citation": k, "sourceRef": by[k]["sourceRef"],
                                   "sourceRevision": by[k]["sourceRevision"], "start": by[k]["start"], "end": by[k]["end"]}
                                  for c in claims for k in c["citations"]],
                    "unresolved": [q for q in qids if not any(q in c["questionIds"] for c in claims)]
                    if outcome != "approved" else uncovered,
                    "judgments": [{"questionId": q, "covered": c, "round": st["judged"]["round"]}
                                  for q, c in st["judged"]["coverage"].items()] if st["judged"] else []}
        sealed = _world(ctx).artifacts.put(ctx, "release_candidate", snapshot)
        st.update(findings=open_, review=None, researched=False, sourceOutcome=None)
        nxt = _save(ctx, "rewrite" if outcome == "rewrite" else "research", st)
        return NativeResult(outcome, {"next": nxt, "snapshot": sealed, "findings": [f["id"] for f in open_]},
                            note=f"{outcome}: {len(claims)} surviving claim(s), unresolved {', '.join(uncovered) or '-'}")
    return run


@impl("wiki.render")
def render(desc: dict[str, Any]):
    def run(ctx, values):
        snap = _world(ctx).artifacts.get(values["snapshot"], "release_candidate", ctx)
        reason = values["reason"]
        lines = [f"{c['text']} [{', '.join(c['citations'])}]" for c in snap["claims"]]
        if snap["unresolved"]:
            lines.append("Unresolved: " + ", ".join(snap["unresolved"]))
            judged = [j for j in snap.get("judgments") or [] if not j["covered"]]
            if judged:
                lines.append(f"Final review (round {judged[0]['round']}) judged not covered: "
                             + ", ".join(j["questionId"] for j in judged))
        status = "completed" if reason == "approved" and not snap["unresolved"] else "partial"
        return NativeResult("end", {"document": {"mediaType": "text/markdown", "text": "\n\n".join(lines)},
                                    "citations": snap["citations"], "unresolved": snap["unresolved"]}, status=status)
    return run
