"""Wiki evidence review (tasks W01-W03) built by hand in an empty project from the installed Wiki pack, run on the
reused engine against the synthetic corpus (`tests/fixtures/studio/wiki-corpus.json`, a copy of the V15.4 fixture).

The graph below is the S4W table drawn node by node through the ordinary service (`studio_support.Studio`). The
oracles (E12@2 / E14@1, the WIKI-01 counts, the repair counts) are the specification's; nothing in the pack knows
them."""
import asyncio
import json
from pathlib import Path

import pytest
import yaml

from backend.app.errors import ApiError
from backend.app.studio import runs, service

from studio_support import Studio

CORPUS = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "studio" / "wiki-corpus.json").read_text())
LABELS = {"wiki/release-summary": "E12", "wiki/r1-ci": "E13", "wiki/r2-ci": "E14"}
MATCH = {"Q1": ["enabled on Windows"], "Q2": ["CI kernel K suite passed"]}
QUESTION = {"text": "Does kernel K support Windows in release R2, and did Windows CI verify it in R2?",
            "questions": [{"id": "Q1", "text": "Is kernel K supported on Windows in R2?"},
                          {"id": "Q2", "text": "Did Windows CI verify kernel K in R2?"}],
            "targetScope": "R2", "scopes": ["R1", "R2"], "prefix": "wiki/"}
IFACES = {
    "wiki.research": ({"question": "WikiQuestion", "issues": "ResearchIssues"}, {"batch": "EvidenceBatch"}),
    "wiki.source_review": ({"question": "WikiQuestion", "batch": "EvidenceBatch"}, {"report": "SourceReportRef"}),
    "wiki.write": ({"question": "WikiQuestion", "verified": "ApprovedEvidence", "prior": "DraftView",
                    "issues": "WritingIssues"}, {"draft": "DraftRevision", "claims": "ClaimIndex"}),
    "wiki.final_review": ({"question": "WikiQuestion", "draft": "DraftRevision", "claims": "ClaimIndex",
                           "context": "ReviewContextRef"}, {"report": "ClaimReportRef"}),
}
ROLE = {"wiki.research": "research", "wiki.source_review": "source_review", "wiki.write": "write",
        "wiki.final_review": "final_review"}


def rows(kind, only=None):
    return [{"path": r["path"], "revision": r["revision"], "scope": r["scope"], "text": r["text"],
             **({"label": LABELS[r["path"]]} if r["revision"] == 1 else {})}
            for r in CORPUS[kind] if only is None or r["path"] in only]


class Wiki:
    def __init__(self, st: Studio):
        self.st = st
        st.w(service.install_packs, st.actor, ["wiki"])
        self.read = st.component("tool", "Read source", {"capability": "wiki.read@1", "scope": "read"})["revision"]
        self.search = st.component("tool", "Search sources", {"capability": "wiki.search@1", "scope": "read"})["revision"]

    def sources(self, kind, only=None):
        return self.st.w(service.add_sources, self.st.actor, self.st.project,
                         {"rows": rows(kind, only), "requestId": self.st.key("src")})

    def agent(self, name, settings=None, tools=None, allow=("read",), extra=""):
        st = self.st
        role = ROLE[name]
        fm = {"name": name.replace(".", "-").replace("_", "-"), "description": f"The {role} role.", "role": role,
              "match": MATCH}
        if role == "write":
            fm["claims"] = {"Q1": "C7", "Q2": "C9"}
        text = "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n# " + name + "\n" + extra
        sk = st.skill(name + " skill", text)
        mo = st.model(name + " model", settings or {}, provider="provider.wiki-double@1")
        pol = st.component("policy", name + " policy", {"allow": list(allow), "budget": 100})
        ins, outs = IFACES[name]
        tools = tools if tools is not None else ([] if role == "write" else
                                                 [self.read] if role == "final_review" else [self.read, self.search])
        ag = st.component("agent", name, {"interface": {"inputs": ins, "outputs": outs, "outcomes": {"done": list(outs)}},
                                          "instructions": f"You are {name}.", "model": mo["revision"],
                                          "skill": sk["revision"], "tools": tools, "policy": pol["revision"]})
        return ag["revision"]

    def agents(self, **over):
        return {n: over.get(n) or self.agent(n) for n in ROLE}


def agent(rev, ins, outs, nxt):
    return {"kind": "agent", "handler": f"agent.{rev}", "in": ins, "out": outs, "next": {"done": {"node": nxt}}}


def task(ref, ins, outs, nxt):
    return {"kind": "task", "handler": ref, "in": ins, "out": outs, "next": {"done": {"node": nxt}}}


def review_graph(a, limit=6, write_from=None):
    """The S4W table, node by node. `write_from` rebinds one Write input (the preflight rejection check)."""
    data = {"round": "Iteration", "S": "WikiState", "o_phase": "ReviewPhase", "o_issues": "ResearchIssues",
            "o_ready": "Boolean", "path_case": "Text", "s_batch": "EvidenceBatch", "c_report": "SourceReportRef",
            "a_updated": "WikiState", "a_ready": "Boolean", "sm_base": "WikiState", "sm_ready": "Boolean",
            "wn_case": "Text", "p_verified": "ApprovedEvidence", "p_prior": "DraftView", "p_issues": "WritingIssues",
            "p_context": "ReviewContextRef", "w_draft": "DraftRevision", "w_claims": "ClaimIndex",
            "r_report": "ClaimReportRef", "c_updated": "WikiState", "dm_proposed": "WikiState", "d_next": "WikiState",
            "d_snapshot": "ReleaseCandidateRef", "d_findings": "PermittedFindingIds"}
    write_in = {"question": "q", "verified": "p_verified", "prior": "p_prior", "issues": "p_issues", **(write_from or {})}
    nodes = {
        "Open": task("wiki.open@1", {"state": "S"}, {"phase": "o_phase", "issues": "o_issues", "ready": "o_ready"}, "Path"),
        "Path": {"kind": "branch", "in": {"selector": "o_phase"}, "out": {"selected": "path_case"},
                 "next": {"research": {"node": "Search"}, "rewrite": {"node": "SourceMerge"}}},
        "Search": agent(a["wiki.research"], {"question": "q", "issues": "o_issues"}, {"batch": "s_batch"}, "Check"),
        "Check": agent(a["wiki.source_review"], {"question": "q", "batch": "s_batch"}, {"report": "c_report"}, "Assess"),
        "Assess": task("wiki.assess@1", {"question": "q", "state": "S", "batch": "s_batch", "report": "c_report"},
                       {"updated": "a_updated", "ready": "a_ready"}, "SourceMerge"),
        "SourceMerge": {"kind": "merge", "branch": "Path",
                        "cases": {"research": {"base": "a_updated", "ready": "a_ready"},
                                  "rewrite": {"base": "S", "ready": "o_ready"}},
                        "out": {"base": "sm_base", "ready": "sm_ready"}, "next": {"done": {"node": "WriteNow"}}},
        "WriteNow": {"kind": "branch", "in": {"selector": "sm_ready"}, "out": {"selected": "wn_case"},
                     "next": {"true": {"node": "Project"}, "false": {"node": "DraftMerge"}}},
        "Project": task("wiki.project@1", {"state": "sm_base"}, {"verified": "p_verified", "prior": "p_prior",
                                                                  "issues": "p_issues", "context": "p_context"}, "Write"),
        "Write": agent(a["wiki.write"], write_in, {"draft": "w_draft", "claims": "w_claims"}, "Review"),
        "Review": agent(a["wiki.final_review"], {"question": "q", "draft": "w_draft", "claims": "w_claims",
                                                 "context": "p_context"}, {"report": "r_report"}, "Collect"),
        "Collect": task("wiki.collect@1", {"state": "sm_base", "draft": "w_draft", "claims": "w_claims",
                                           "report": "r_report"}, {"updated": "c_updated"}, "DraftMerge"),
        "DraftMerge": {"kind": "merge", "branch": "WriteNow",
                       "cases": {"true": {"proposed": "c_updated"}, "false": {"proposed": "sm_base"}},
                       "out": {"proposed": "dm_proposed"}, "next": {"done": {"node": "Decide"}}},
        "Decide": {"kind": "task", "handler": "wiki.decide@1", "in": {"question": "q", "state": "dm_proposed",
                                                                      "round": "round"},
                   "out": {"next": "d_next", "snapshot": "d_snapshot", "findings": "d_findings"},
                   "next": {"need_evidence": {"repeat": "Open"}, "rewrite": {"repeat": "Open"},
                            "approved": {"exit": "approved"}, "unresolved": {"exit": "unresolved_evidence"}}},
    }
    exits = ("approved", "unresolved_evidence", "budget_exhausted")
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Loop", "returns": ["completed", "partial"],
        "data": {"q": {"type": "WikiQuestion", "input": "question"},
                 "init": {"type": "WikiState", "literal": {"phase": "research", "ref": None}},
                 "snap": {"type": "ReleaseCandidateRef"}, "why": {"type": "ExitReason"},
                 "document": {"type": "EvidenceDocument"}, "citations": {"type": "CitationManifest"},
                 "unresolved": {"type": "QuestionIds"}},
        "nodes": {
            "Loop": {"kind": "loop", "entry": "Open", "maxIterations": limit, "iteration": "round",
                     "slots": {"state": {"initial": "init", "current": "S", "feedback": {"Open": "d_next"}}},
                     "data": {k: {"type": t} for k, t in data.items()}, "nodes": nodes,
                     "publish": {e: {"snapshot": "d_snapshot"} for e in exits},
                     "out": {"snapshot": "snap", "reason": "why"}, "next": {e: "End" for e in exits}},
            "End": {"kind": "end", "handler": "wiki.render@1", "in": {"snapshot": "snap", "reason": "why"},
                    "out": {"document": "document", "citations": "citations", "unresolved": "unresolved"}},
        }}


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


@pytest.fixture
def wk(st):
    return Wiki(st)


def launch(st, wf, **kw):
    return st.launch(wf["revision"], {"question": st.input("question", "WikiQuestion", QUESTION)}, **kw)


def calls(st, rid):
    """Provider dispatches per Agent site (transport retries excluded: attempt 1 of each operation)."""
    out = {}
    for (node,) in st.r(lambda db: db.execute(
            "SELECT o.node FROM dispatch_record d JOIN wf_operations o ON o.op_id=d.op_id WHERE d.run_id=? "
            "AND d.call_no=1 AND d.attempt_no=1", (rid,)).fetchall()):
        out[node.split("/")[-1]] = out.get(node.split("/")[-1], 0) + 1
    return out


def searches(st, rid, role_name):
    return [json.loads(b) for (b,) in st.r(lambda db: db.execute(
        "SELECT body FROM local_artifact WHERE run_id=? AND kind='tool_call' ORDER BY seq", (rid,)).fetchall())
            if json.loads(b)["title"] == role_name and json.loads(b)["action"] == "search"]


def result(st, rid):
    r = st.run(rid)
    return r["status"], r["exitReason"], st.outputs(rid)


def test_w01_w02_r2_correction_reopens_both_claims_and_cites_the_current_revisions(st, wk):
    wk.sources("initial")
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(wk.agents())))
    plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "before-review", "kind": "break", "site": "Loop/Review", "round": 1}]})
    rid = launch(st, wf, mode="debug", plan=plan["plan"])
    r = st.run(rid)
    assert r["gate"] is not None and r["gate"]["site"] == "Loop/Review" and r["gate"]["phase"] == "before"
    # Round 1: E12@1 (summary) and E13@1 (R1 log) were reviewed; C7 and C9 both cite E12@1
    first = st.host.engine.load(r["gate"]["run"])
    held = runs._node_inputs(st.host, first)
    assert [(c["claimId"], c["citations"]) for c in held["draft"]["claims"]] == [("C7", ["E12@1"]), ("C9", ["E12@1"])]
    # the operator appends the correction while the worker is held, then continues
    wk.sources("correction")
    res = asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": r["gate"]["gate"]}))
    assert res["status"] == "completed"
    status, reason, out = result(st, rid)
    assert (status, reason) == ("completed", "approved")
    assert [(c["claimId"], c["citation"], c["sourceRef"], c["sourceRevision"]) for c in out["citations"]] == [
        ("C7", "E12@2", "wiki/release-summary", 2), ("C9", "E14@1", "wiki/r2-ci", 1)]
    assert out["unresolved"] == []
    assert "E12@1" not in out["document"]["text"]
    assert max(d["iteration"] or 0 for d in runs.data(st.host, st.actor, rid)["versions"]) == 2
    # both reviews read the originals themselves: the Final Reviewer's reads are its own audit records
    reads = [json.loads(b) for (b,) in st.r(lambda db: db.execute(
        "SELECT body FROM local_artifact WHERE run_id=? AND kind='tool_call'", (rid,)).fetchall())]
    final = [x for x in reads if x["title"] == "wiki.final_review"]
    assert {x["action"] for x in final} == {"read"} and len({x["op"] for x in final}) == 2
    assert {x["result"]["revision"] for x in final if x["args"]["path"] == "wiki/release-summary"} == {2}
    # the R1 log never supports Q2 for R2: it is approved within its own scope only
    assert all(c["sourceRef"] != "wiki/r1-ci" for c in out["citations"])


def test_w03_wiki01_unchanged_searches_end_at_round_4_with_c7_only(st, wk):
    wk.sources("initial")
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(wk.agents())))
    plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "before-review", "kind": "break", "site": "Loop/Review", "round": 1}]})
    rid = launch(st, wf, mode="debug", plan=plan["plan"])
    gate = st.run(rid)["gate"]
    wk.sources("correction", only={"wiki/release-summary"})  # the R2 log is withheld
    asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": gate["gate"]}))
    status, reason, out = result(st, rid)
    assert (status, reason) == ("partial", "unresolved_evidence")
    assert [(c["claimId"], c["citation"]) for c in out["citations"]] == [("C7", "E12@2")]
    assert out["unresolved"] == ["Q2"]
    assert "C9" not in json.dumps(out) and "CI" not in out["document"]["text"].split("Unresolved")[0]
    assert calls(st, rid) == {"Search": 4, "Check": 4, "Write": 2, "Review": 2}
    assert len(searches(st, rid, "wiki.source_review")) == 8
    progress = [json.loads(b)["progress"]["unchanged"] for (b,) in st.r(lambda db: db.execute(
        "SELECT a.body FROM local_artifact a JOIN wf_operations o ON o.op_id=a.op_id WHERE a.run_id=? AND "
        "a.kind='wiki_state' AND o.node LIKE '%Decide' ORDER BY a.seq", (rid,)).fetchall())]
    assert progress == [0, 0, 1, 2]


def test_w03_writer_only_repair_skips_research(st, wk):
    wk.sources("initial")
    wk.sources("correction")
    a = wk.agents(**{"wiki.write": wk.agent("wiki.write", settings={"overstate": True})})
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(a)))
    rid = launch(st, wf)
    status, reason, out = result(st, rid)
    assert (status, reason) == ("completed", "approved")
    assert calls(st, rid) == {"Search": 1, "Check": 1, "Write": 2, "Review": 2}
    assert [c["citation"] for c in out["citations"]] == ["E12@2", "E14@1"]
    assert "every release" not in out["document"]["text"]


@pytest.mark.parametrize("fault", [{"omitDecision": "E13"}, {"borrowRead": True}])
def test_w01_a_missing_verdict_or_borrowed_read_fails_closed_before_writer(st, wk, fault):
    wk.sources("initial")
    a = wk.agents(**{"wiki.source_review": wk.agent("wiki.source_review", settings=fault)})
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(a)))
    rid = launch(st, wf)
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "invalid_output")
    assert "Write" not in calls(st, rid)


def test_w03_a_denied_source_capability_fails_with_access_denied(st, wk):
    wk.sources("initial")
    a = wk.agents(**{"wiki.source_review": wk.agent("wiki.source_review", allow=())})
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(a)))
    rid = launch(st, wf)
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "access_denied")
    denied = [json.loads(b) for (b,) in st.r(lambda db: db.execute(
        "SELECT body FROM local_artifact WHERE run_id=? AND kind='tool_call' AND state='denied'", (rid,)).fetchall())]
    assert len(denied) == 1 and denied[0]["title"] == "wiki.source_review"
    assert st.r(lambda db: db.execute("SELECT count(*) FROM wf_operations WHERE run_id=? AND node LIKE '%Assess'",
                                      (rid,)).fetchone()[0]) == 0


def test_w03_a_capped_repeat_yields_partial_budget_exhausted(st, wk):
    wk.sources("initial")
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(wk.agents(), limit=1)))
    plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "before-review", "kind": "break", "site": "Loop/Review", "round": 1}]})
    rid = launch(st, wf, mode="debug", plan=plan["plan"])
    gate = st.run(rid)["gate"]
    wk.sources("correction")
    asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": gate["gate"]}))
    status, reason, out = result(st, rid)
    assert (status, reason) == ("partial", "budget_exhausted")
    assert out["citations"] == [] and out["unresolved"] == ["Q1", "Q2"]
    assert out["document"]["text"] == "Unresolved: Q1, Q2"


def test_w03_check_report_wired_to_write_is_rejected_before_any_provider_call(st, wk):
    a = wk.agents()
    d = st.draft("workflow", "Wiki review", review_graph(a, write_from={"issues": "c_report"}))
    v = st.validate(d)
    assert not v["valid"] and any("Write" in json.dumps(p) and "issues" in json.dumps(p) for p in v["diagnostics"])
    with pytest.raises(ApiError):
        st.freeze(d)
    assert st.r(lambda db: db.execute("SELECT count(*) FROM dispatch_record").fetchone()[0]) == 0
