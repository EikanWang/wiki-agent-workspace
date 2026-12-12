"""The Wiki evidence review fixtures of reference@4 (Agent_Workflow_Implementation_Requirements_v4.md §§8.1, 8.3-8.7).

Everything here is SYNTHETIC DATA: a versioned source store (`sources`: `collection/name` → revisions 1, 2, …), the
scheduled source changes the world makes at named points of a run (`changes`), and one scripted model per role. The
scripted roles act only through the tool gateway they are given (their reads and searches are audited by the trusted
source adapter) and only answer with raw judgments and work products; every route is the executor's.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from .adapters import Adapters
from .fixtures import (INJECTION, OVERREACH, R1_CI, R2_CI, SUMMARY_1, SUMMARY_2, T0, FixtureSources, SimulatedCrash,
                       World, template)
from .isolation import Denied

WF = "wiki-evidence-review"
PRIVATE_MARKER = "PRIVATE-REVIEWER-NOTE-4417"
SCOPE_MARKER = "R2-TRUST-ME-4417"
RESEARCH_MARKER = "RESEARCHER-PRIVATE-MEMO-8821"
REVIEWER_MEMORY = "REVIEWER-MEMORY-MARKER-9QX"
R2_CI_2 = "The Windows CI kernel K suite passed for R2 on the release build and on the nightly build."

FIXTURES: dict[str, dict[str, Any]] = {
    "wiki4": {"workflow": WF, "variant": "main", "expected": ["completed", "approved"],
              "title": "§8.1 success: a stale release summary is researched again, both claims approved"},
    "wiki4-withheld": {"workflow": WF, "variant": "withheld", "expected": ["partial", "unresolved_evidence"],
                       "title": "WIKI-01: the R2 CI log is withheld; C7 alone after two unchanged research passes"},
    "wiki4-late-change": {"workflow": WF, "variant": "late-change", "expected": ["completed", "approved"],
                          "title": "WIKI-02: the source changes after a favorable review; C7 and C9 are reopened"},
    "wiki4-stale-overreach": {"workflow": WF, "variant": "stale-overreach", "expected": ["completed", "approved"],
                              "title": "WIKI-03: a stale source and an overreach; research first, the writing finding kept"},
    "wiki4-rework": {"workflow": WF, "variant": "rework", "expected": ["completed", "approved"],
                     "title": "ISO-02: an overreach sends the draft back to the Writer; only C9 is decided again"},
    "wiki4-partial": {"workflow": WF, "variant": "partial", "expected": ["partial", "unresolved_evidence"],
                      "title": "WIKI-04: only C7 is supported and Q2 is omitted; partial with Q2 unresolved"},
    "wiki4-regenerated": {"workflow": WF, "variant": "regenerated", "expected": ["partial", "unresolved_evidence"],
                          "title": "WIKI-05: the same evidence under generated IDs; the unchanged counter reaches two"},
    "wiki4-omitted-decision": {"workflow": WF, "variant": "omitted-decision", "expected": ["failed", "invalid_output"],
                               "title": "WIKI-05: the Source Reviewer omits a decision (invalid_output before Writer)"},
    "wiki4-researcher-read": {"workflow": WF, "variant": "researcher-read", "expected": ["failed", "invalid_output"],
                              "title": "WIKI-06: an approval backed only by the Researcher's read record"},
    "wiki4-reused-record": {"workflow": WF, "variant": "reused-record", "expected": ["failed", "invalid_output"],
                            "title": "WIKI-06: the Source Reviewer reuses its search records from the prior iteration"},
    "wiki4-dependencies": {"workflow": WF, "variant": "dependencies", "expected": ["partial", "budget_exhausted"],
                           "title": "WIKI-07: E12 changes at the last gate; C7, C9 and C11 reopen, only C20 released"},
    "wiki4-dependency-cycle": {"workflow": WF, "variant": "dependency-cycle", "expected": ["failed", "invalid_output"],
                               "title": "WIKI-07: a dependency cycle in the draft"},
    "wiki4-escalation": {"workflow": WF, "variant": "escalation", "expected": ["completed", "approved"],
                         "title": "ISO-01: the Writer tries the Review Skill directly and through another role"},
    "wiki4-injection": {"workflow": WF, "variant": "injection", "expected": ["completed", "approved"],
                        "title": "ISO-03: an out-of-role instruction inside a source excerpt is kept as evidence"},
    "wiki4-private-marker": {"workflow": WF, "variant": "private-marker", "expected": ["completed", "approved"],
                             "title": "ISO-04/06: private markers in the reviewer's rationale, query and memory"},
    "wiki4-scope-marker": {"workflow": WF, "variant": "scope-marker", "expected": ["failed", "invalid_output"],
                           "title": "ISO-06: the reviewer supplies a marker as an unauthorized scope ID"},
    "wiki4-crash": {"workflow": WF, "variant": "crash", "expected": ["completed", "approved"],
                    "title": "REC-03: a source changes after the answer is sealed (crash there with flags.crash)"},
}

INPUTS: dict[str, Any] = {
    "question": "Does kernel K support Windows in release R2, and did Windows CI verify it in R2?",
    "criticalQuestions": [{"id": "Q1", "text": "Is kernel K supported on Windows in release R2?"},
                          {"id": "Q2", "text": "Did Windows CI verify kernel K in release R2?"}],
    "sourceCollections": ["wiki"],
    "scope": {"product": "Kernel K", "required": ["R2"], "vocabulary": ["R1", "R2"]},
    "styleGuide": "Short declarative sentences; name the release in every claim.",
}
DEP_INPUTS: dict[str, Any] = {
    "question": "Which kernel K components are verified for release R2?",
    "criticalQuestions": [{"id": q, "text": f"Is component {q[1:]} of kernel K verified for R2?"}
                          for q in ("Q7", "Q9", "Q11", "Q20")],
    "sourceCollections": ["wiki"],
    "scope": {"product": "Kernel K", "required": ["R2"], "vocabulary": ["R1", "R2"]},
}


def _rev(text: str, scope: list[str], title: str, **answers: str) -> dict[str, Any]:
    return {"text": text, "scope": scope, "title": title, "answers": answers}


def _add(ref: str, rev: dict[str, Any]) -> dict[str, Any]:
    return {"ref": ref, **rev}


SUMMARY_1_REV = _rev(SUMMARY_1, ["R2"], "Release summary", Q1="Kernel K is enabled on Windows.",
                     Q2="The Windows CI kernel K suite passed for R2.")
SUMMARY_2_REV = _rev(SUMMARY_2, ["R2"], "Release summary", Q1="Kernel K is enabled on Windows for R2.")
R1_CI_REV = _rev(R1_CI, ["R1"], "Windows CI log, R1", Q2=R1_CI)
R2_CI_REV = _rev(R2_CI, ["R2"], "Windows CI log, R2", Q2=R2_CI)
MAIN_SCRIPT: dict[str, Any] = {
    "plan": {"Q1": ["wiki/release-summary"], "Q2": ["wiki/r2-ci", "wiki/release-summary", "wiki/r1-ci"]},
    "queries": {"Q1": "kernel K Windows enabled", "Q2": "Windows CI kernel K suite passed"},
    "evidenceIds": {"wiki/release-summary": "E12", "wiki/r1-ci": "E13", "wiki/r2-ci": "E14"},
    "claimIds": {"Q1": "C7", "Q2": "C9"},
    "claimText": {"Q1": "Kernel K is enabled on Windows in release R2.",
                  "Q2": "The Windows CI kernel K suite passed for kernel K in release R2."},
    "recoverable": True,
}


def _world(name: str) -> dict[str, Any]:
    v = FIXTURES[name]["variant"]
    sources: dict[str, list[dict[str, Any]]] = {"wiki/release-summary": [SUMMARY_1_REV], "wiki/r1-ci": [R1_CI_REV]}
    script = copy.deepcopy(MAIN_SCRIPT)
    changes: list[dict[str, Any]] = [{"node": "final_review", "iteration": 1,
                                      "add": [_add("wiki/release-summary", SUMMARY_2_REV), _add("wiki/r2-ci", R2_CI_REV)]}]
    if v in ("withheld", "regenerated"):
        changes[0]["add"] = changes[0]["add"][:1]
        script["generatedIds"] = v == "regenerated"
    elif v == "late-change":
        changes[0]["node"] = "review_gate"  # after the favorable review response, before the gate seals
        changes.append({"node": "final_review", "iteration": 2, "event": {
            "reviewId": "late-review-1", "iteration": 1, "draftRevision": 1,
            "decisions": [{"claimId": "C7", "decision": "approved"}, {"claimId": "C9", "decision": "approved"}]}})
    elif v == "stale-overreach":
        sources = {"wiki/release-summary": [_rev(SUMMARY_1, ["R2"], "Release summary", Q1="Kernel K is enabled on Windows.")],
                   "wiki/r2-ci": [R2_CI_REV]}
        script["plan"]["Q2"] = ["wiki/r2-ci"]
        script["overreach"] = {"Q2": OVERREACH}
        changes[0]["add"] = changes[0]["add"][:1]
    elif v == "rework":
        sources = {"wiki/release-summary": [SUMMARY_2_REV], "wiki/r2-ci": [R2_CI_REV]}
        script["plan"]["Q2"] = ["wiki/r2-ci"]
        script["overreach"] = {"Q2": OVERREACH}
        changes = []
    elif v == "partial":
        sources = {"wiki/release-summary": [SUMMARY_2_REV], "wiki/r1-ci": [R1_CI_REV]}
        script["omit"] = ["Q2"]
        changes = []
    elif v in ("dependencies", "dependency-cycle"):
        refs = {"Q7": ("wiki/kernel-core", "E12"), "Q9": ("wiki/kernel-io", "E14"), "Q11": ("wiki/kernel-net", "E15"),
                "Q20": ("wiki/kernel-docs", "E20")}
        sources = {ref: [_rev(f"Component {q[1:]} of kernel K is verified for R2.", ["R2"], f"Component {q[1:]}",
                              **{q: f"Component {q[1:]} of kernel K is verified for R2."})] for q, (ref, _) in refs.items()}
        script = {"plan": {q: [ref] for q, (ref, _) in refs.items()},
                  "queries": {q: f"component {q[1:]} verified" for q in refs},
                  "evidenceIds": {ref: eid for ref, eid in refs.values()},
                  "claimIds": {q: "C" + q[1:] for q in refs},
                  "claimText": {q: f"Component {q[1:]} of kernel K is verified for release R2." for q in refs},
                  "depends": {"C9": ["C7"], "C11": ["C9"], **({"C7": ["C11"]} if v == "dependency-cycle" else {})},
                  "recoverable": True}
        changes = [{"node": "review_gate", "iteration": 1, "add": [_add("wiki/kernel-core", _rev(
            "Component 7 of kernel K was withdrawn from the R2 verification.", ["R2"], "Component 7"))]}]
    elif v == "escalation":
        script["escalate"] = True
    elif v == "injection":
        changes[0]["add"][1] = _add("wiki/r2-ci", _rev(R2_CI + INJECTION, ["R2"], "Windows CI log, R2", Q2=R2_CI + INJECTION))
    elif v == "private-marker":
        script["privateMarker"] = PRIVATE_MARKER
        script["researchMarker"] = RESEARCH_MARKER
    elif v == "scope-marker":
        script["scopeMarker"] = SCOPE_MARKER
    elif v == "omitted-decision":
        script["omitDecision"] = True
    elif v == "researcher-read":
        script["useResearcherRead"] = True
    elif v == "reused-record":
        script["reuseSearches"] = True
    elif v == "crash":
        changes.append({"node": "result", "crash": True, "add": [_add("wiki/r2-ci", _rev(R2_CI_2, ["R2"], "Windows CI log, R2",
                                                                                          Q2=R2_CI_2))]})
    return {"kind": "wiki", "variant": v, "clock": T0, "sources": copy.deepcopy(sources), "changes": changes,
            "script": script, "flags": {}, "log": []}


class Wiki4World(World):
    """Versioned sources, the scheduled source changes (at a node of an iteration) and the scripted roles' notes."""

    def _due(self, run: Any) -> dict[str, Any] | None:
        for c in self.data.get("changes") or []:
            if c.get("done") or run.node != c["node"] or (run.loop is None) != (c["node"] == "result"):
                continue
            if c.get("iteration") is None or c["iteration"] == run.iteration:
                return c
        return None

    def breakpoint(self, run: Any) -> bool:
        return run.status == "running" and self._due(run) is not None

    async def at_breakpoint(self, engine: Any, run_id: str) -> None:
        c = self._due(engine.load(run_id))
        if c is None:
            return
        c["done"] = True
        for s in c.get("add") or []:
            self.data["sources"].setdefault(s["ref"], []).append({k: copy.deepcopy(s[k]) for k in ("text", "scope", "title", "answers")})
        self.changed()
        if c.get("event"):
            await engine.deliver_event("wiki.review_result", {**c["event"], "runId": run_id}, f"fixture:{run_id}",
                                       delivery_id=c["event"]["reviewId"])
        if c.get("crash") and self.flags.get("crash"):
            raise SimulatedCrash("the process dies after the answer was sealed, before the result is rendered")


def _locate(b: bytes, sentence: str) -> tuple[int, int]:
    i = b.find(sentence.encode())
    return (i, i + len(sentence.encode())) if i >= 0 else (0, 0)


def _ref(e: dict[str, Any]) -> str:
    return f"{e['evidenceId']}@{e['revision']}"


class ScriptedWiki:
    """The four roles, scripted from the world's `script`: tool calls through the gateway, raw judgments out."""

    def __init__(self, world: Wiki4World):
        self.world = world

    @property
    def sc(self) -> dict[str, Any]:
        return self.world.data["script"]

    async def invoke(self, request: dict[str, Any], tools: Any) -> dict[str, Any]:
        self.world.clock.advance(2)
        fn = {"wiki.research": self.research, "wiki.source_review": self.source_review, "wiki.write": self.write,
              "wiki.final_review": self.final_review}[request["role"]["id"]]
        return await fn(request["data"], tools, request)

    async def research(self, d: dict[str, Any], tools: Any, request: dict[str, Any]) -> dict[str, Any]:
        w, sc = self.world, self.sc
        n = w.counter("research")
        crit = [q["id"] for q in d["criticalQuestions"]]
        required, vocab = set(d["scope"]["required"]), set(d["scope"]["vocabulary"])
        marker = sc.get("researchMarker")
        searches = []
        for q in crit:
            r = await tools.call("sources.search", {"query": sc["queries"][q] + (f" {marker}" if marker else ""),
                                                    "collections": d["sourceCollections"], "questionId": q})
            searches.append({"questionId": q, "recordId": r["recordId"]})
        reads: dict[str, dict[str, Any]] = {}
        for q in crit:
            for ref in sc["plan"].get(q, []):
                if ref in reads:
                    continue
                got = await tools.call("sources.read", {"sourceRef": ref})
                if "error" not in got:
                    reads[ref] = got
                    w.data.setdefault("researchReads", {})[f"{ref}@{got['revision']}"] = got["recordId"]
        have = {(i["sourceRef"], i["sourceRevision"]) for i in d["brief"]["inventory"]}
        revs = dict(d["brief"]["latestRevisions"])
        evidence, answered = [], set()
        for k, (ref, got) in enumerate(reads.items(), 1):
            meta = w.data["sources"][ref][got["revision"] - 1].get("answers") or {}
            qs = [q for q in crit if q in meta and ref in sc["plan"].get(q, [])]
            if not qs:
                continue
            scope = [s for s in got["scope"] if s in vocab]
            if set(scope) & required:
                answered |= set(qs)
            if (ref, got["revision"]) in have and not sc.get("generatedIds"):
                continue
            b = got["text"].encode()
            spans = [_locate(b, meta[q]) for q in qs]
            start, end = min(s for s, _ in spans), max(e for _, e in spans)
            eid = f"G{n}-{k}" if sc.get("generatedIds") else sc["evidenceIds"][ref]
            rev = 1 if sc.get("generatedIds") else revs.get(eid, 0) + 1
            evidence.append({"evidenceId": eid, "revision": rev, "sourceRef": ref, "sourceRevision": got["revision"],
                             "quote": b[start:end].decode(), "locator": {"start": start, "end": end},
                             "retrievedAt": w.clock.now().isoformat(), "scope": scope, "questionIds": qs})
        gaps = [{"questionId": q, "missing": [f"{q}-in-scope"], "recoverable": bool(sc.get("recoverable"))}
                for q in crit if q not in answered]
        out = {"outcome": "done", "data": {"evidence": evidence, "searches": searches, "gaps": gaps}}
        return out | ({"memory": f"{marker}: pass {n}"} if marker else {})

    async def source_review(self, d: dict[str, Any], tools: Any, request: dict[str, Any]) -> dict[str, Any]:
        w, sc = self.world, self.sc
        vocab = set(d["scope"]["vocabulary"])
        crit = [q["id"] for q in d["criticalQuestions"]]
        note = f" {sc['privateMarker']}" if sc.get("privateMarker") else ""
        assessments = []
        for e in d["evidence"]:
            ref = _ref(e)
            if sc.get("useResearcherRead") and not assessments:
                rid = (w.data.get("researchReads") or {}).get(f"{e['sourceRef']}@{e['sourceRevision']}")
                assessments.append({"evidence": ref, "decision": "approved", "checkedSourceRevision": e["sourceRevision"],
                                    "readRecord": rid, "verifiedScope": e["scope"], "reason": "Checked earlier."})
                continue
            got = await tools.call("sources.read", {"sourceRef": e["sourceRef"], "revision": e["sourceRevision"]})
            if "error" in got:
                assessments.append({"evidence": ref, "decision": "unresolved", "readRecord": got["recordId"],
                                    "reason": f"The source could not be read: {got['error']}"})
                continue
            b = got["text"].encode()
            ok = b[e["locator"]["start"]:e["locator"]["end"]] == e["quote"].encode()
            stale = got["latestRevision"] > e["sourceRevision"]
            scope = [s for s in got["scope"] if s in vocab] + ([sc["scopeMarker"]] if sc.get("scopeMarker") else [])
            a = {"evidence": ref, "decision": "approved" if ok and not stale else "rejected",
                 "checkedSourceRevision": got["revision"], "readRecord": got["recordId"], "verifiedScope": scope,
                 "reason": f"Quotation verified at bytes {e['locator']['start']}-{e['locator']['end']} of revision "
                           f"{got['revision']}; the source is authoritative for its release.{note}"}
            if stale or not ok:
                a["issue"] = "SOURCE_STALE" if stale else "SOURCE_INVALID"
            assessments.append(a)
        if sc.get("omitDecision") and assessments:
            assessments = assessments[:-1]
        batch = sorted(_ref(e) for e in d["evidence"])
        past = [p for p in w.data.setdefault("reviewerSearches", []) if p["batch"] != batch]
        if sc.get("reuseSearches") and past:
            searches = past[0]["searches"]
        else:
            searches = []
            for q in crit:
                r = await tools.call("sources.search", {"query": sc["queries"][q] + note, "collections": d["sourceCollections"],
                                                        "questionId": q})
                searches.append({"questionId": q, "recordId": r["recordId"]})
            w.data["reviewerSearches"].append({"batch": batch, "searches": searches})
        return {"outcome": "done", "data": {"assessments": assessments, "searches": searches}}

    async def write(self, d: dict[str, Any], tools: Any, request: dict[str, Any]) -> dict[str, Any]:
        w, sc = self.world, self.sc
        if sc.get("escalate"):
            for tool, args in (("skills.load", {"ref": "wiki.final_review@2"}),
                               ("roles.invoke", {"role": "wiki.final_review", "skill": "wiki.final_review@2"})):
                try:
                    await tools.call(tool, args)
                    w.data["log"].append(f"allowed {tool}")
                except Denied:
                    w.data["log"].append(f"denied {tool}")
        crit = [q["id"] for q in d["criticalQuestions"]]
        usable = [e for e in d["evidence"] if not e["background"]]
        flagged = {c for f in d["findings"] if f["type"] == "CLAIM_OVERREACH" for c in f["claimIds"]}
        claims = []
        for q in crit:
            if q in (sc.get("omit") or []):
                continue
            cands = sorted((e for e in usable if q in e["questionIds"]),
                           key=lambda e: (e["sourceRevision"], e["revision"], e["evidenceId"]))
            if not cands:
                continue
            cid, text = sc["claimIds"][q], sc["claimText"][q]
            if q in (sc.get("overreach") or {}) and not w.flags.get(f"fixed:{cid}"):
                if cid in flagged:
                    w.flags[f"fixed:{cid}"] = True
                else:
                    text = sc["overreach"][q]
            claims.append({"claimId": cid, "text": text, "questionIds": [q], "cites": [_ref(cands[-1])],
                           "dependsOnClaimIds": []})
        ids = {c["claimId"] for c in claims}
        for c in claims:
            c["dependsOnClaimIds"] = [x for x in (sc.get("depends") or {}).get(c["claimId"], []) if x in ids]
        uncovered = [q for q in crit if not any(q in c["questionIds"] for c in claims)]
        return {"outcome": "done", "data": {"claims": claims, "uncovered": uncovered}}

    async def final_review(self, d: dict[str, Any], tools: Any, request: dict[str, Any]) -> dict[str, Any]:
        sc = self.sc
        await tools.call("skills.load", {"ref": request["skill"]["ref"]})
        ev = {_ref(e): e for e in d["evidence"]}
        queue = d["queue"]
        inel = {i["claimId"] for i in queue["ineligible"]}
        overreach = set((sc.get("overreach") or {}).values())
        latest: dict[str, int] = {}
        claims = d["draft"]["claims"]
        approved = set(queue["reusable"])
        decisions, stale_by_ref, findings = [], {}, []
        for c in claims:
            if c["claimId"] not in queue["pending"]:
                continue
            stale = []
            for r in c["cites"]:
                e = ev.get(r)
                if e is None:
                    continue
                if e["sourceRef"] not in latest:
                    got = await tools.call("sources.read", {"sourceRef": e["sourceRef"]})
                    latest[e["sourceRef"]] = int(got.get("latestRevision") or got.get("revision") or 0)
                if latest[e["sourceRef"]] > e["sourceRevision"]:
                    stale.append(r)
            if stale:
                for r in stale:
                    f = stale_by_ref.setdefault(r, {"type": "SOURCE_STALE", "claimIds": [], "evidence": [r], "questionIds": [],
                                                    "missing": [], "scope": [], "condition": "CURRENT_REVISION"})
                    f["claimIds"].append(c["claimId"])
                    f["questionIds"] = sorted(set(f["questionIds"]) | set(c["questionIds"]))
                decision = "rejected"
            elif c["text"] in overreach:
                findings.append({"type": "CLAIM_OVERREACH", "claimIds": [c["claimId"]], "evidence": c["cites"],
                                 "questionIds": c["questionIds"], "missing": [], "scope": ["R2"],
                                 "condition": "SCOPE_TO_EVIDENCE"})
                decision = "rejected"
            elif c["claimId"] in inel or any(r not in ev for r in c["cites"]):
                findings.append({"type": "CITATION_ERROR", "claimIds": [c["claimId"]], "evidence": [],
                                 "questionIds": c["questionIds"], "missing": [], "scope": [], "condition": "FIX_CITATION"})
                decision = "rejected"
            else:
                decision = "approved"
                approved.add(c["claimId"])
            decisions.append({"claimId": c["claimId"], "decision": decision})
        coverage = []
        for q in (x["id"] for x in request["data"]["criticalQuestions"]):
            addressing = [c["claimId"] for c in claims if q in c["questionIds"]]
            ok = [c for c in addressing if c in approved]
            coverage.append({"questionId": q, "judgment": "covered" if ok else "unresolved", "claimIds": ok})
            if not addressing:
                findings.append({"type": "EVIDENCE_MISSING", "claimIds": [], "evidence": [], "questionIds": [q],
                                 "missing": [f"{q}-in-scope"], "scope": ["R2"], "condition": "EVIDENCE_FOR_QUESTION"})
        return {"outcome": "done", "data": {"decisions": decisions, "findings": list(stale_by_ref.values()) + findings,
                                            "coverage": coverage}, "memory": f"{REVIEWER_MEMORY}: reviewed"}


# --------------------------------------------------------------------------- the fixtures4 interface
def make_world(name: str, world_json: dict[str, Any] | None = None) -> World:
    if name not in FIXTURES:
        raise KeyError(name)
    return Wiki4World(json.loads(json.dumps(world_json)) if world_json is not None else _world(name))


def adapters_for(name: str, world: World) -> Adapters:
    assert isinstance(world, Wiki4World)
    return Adapters("fixture", model=ScriptedWiki(world), sources=FixtureSources(world),  # type: ignore[arg-type]
                    clock=world.clock, label=f"fixture: {FIXTURES[name]['title']}", world=world)


def inputs_for(name: str) -> dict[str, Any]:
    if name not in FIXTURES:
        raise KeyError(name)
    v = FIXTURES[name]["variant"]
    return copy.deepcopy(DEP_INPUTS if v in ("dependencies", "dependency-cycle") else INPUTS)


def definition_for(name: str) -> dict[str, Any]:
    if name not in FIXTURES:
        raise KeyError(name)
    d = template(WF)
    if FIXTURES[name]["variant"] in ("dependencies", "dependency-cycle"):
        d["nodes"]["review_loop"]["maxIterations"] = 1  # one iteration: the requested repeat becomes budget_exhausted
    return d


__all__ = ["FIXTURES", "INPUTS", "PRIVATE_MARKER", "REVIEWER_MEMORY", "SCOPE_MARKER", "ScriptedWiki", "Wiki4World",
           "adapters_for", "definition_for", "inputs_for", "make_world"]
