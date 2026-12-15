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
from backend.app.studio import host as hostmod, runs, service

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
    def __init__(self, st: Studio, match=None, claims=None):
        self.st = st
        self.match, self.claims = match or MATCH, claims or {"Q1": "C7", "Q2": "C9"}
        st.w(service.install_packs, st.actor, ["wiki"])
        self.read = st.component("tool", "Read source", {"capability": "wiki.read@1", "scope": "read"})["revision"]
        self.search = st.component("tool", "Search sources", {"capability": "wiki.search@1", "scope": "read"})["revision"]

    def sources(self, kind, only=None):
        return self.add(rows(kind, only))

    def add(self, docs):
        return self.st.w(service.add_sources, self.st.actor, self.st.project,
                         {"rows": docs, "requestId": self.st.key("src")})

    def agent(self, name, settings=None, tools=None, allow=("read",), extra="", tag="", **front):
        """One review role (`tag` distinguishes a second binding of it). `front` overrides the Skill front matter
        (match, claims, depends, overstate)."""
        st = self.st
        role = ROLE[name]
        fm = {"name": name.replace(".", "-").replace("_", "-"), "description": f"The {role} role.", "role": role,
              "match": self.match}
        if role == "write":
            fm["claims"] = self.claims
        fm.update(front)
        text = "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n# " + name + "\n" + extra
        sk = st.skill(name + tag + " skill", text)
        mo = st.model(name + tag + " model", settings or {}, provider="provider.wiki-double@1")
        pol = st.component("policy", name + tag + " policy", {"allow": list(allow), "budget": 100})
        ins, outs = IFACES[name]
        tools = tools if tools is not None else ([] if role == "write" else
                                                 [self.read] if role == "final_review" else [self.read, self.search])
        ag = st.component("agent", name + tag, {"interface": {"inputs": ins, "outputs": outs, "outcomes": {"done": list(outs)}},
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


def launch(st, wf, question=QUESTION, **kw):
    return st.launch(wf["revision"], {"question": st.input("question", "WikiQuestion", question)}, **kw)


def states(st, rid, node="Decide", kind="wiki_state"):
    """The carried review states (or sealed release candidates) a site wrote, in commit order."""
    return [json.loads(b) for (b,) in st.r(lambda db: db.execute(
        "SELECT a.body FROM local_artifact a JOIN wf_operations o ON o.op_id=a.op_id WHERE a.run_id=? AND a.kind=? "
        "AND o.node LIKE ? ORDER BY a.seq", (rid, kind, "%" + node)).fetchall())]


def held(st, wf, site, rnd, between, question=QUESTION):
    """Run with a breakpoint before `site` in Round `rnd`; `between()` changes the world while the worker is held."""
    plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "hold", "kind": "break", "site": site, "round": rnd}]})
    rid = launch(st, wf, question, mode="debug", plan=plan["plan"])
    gate = st.run(rid)["gate"]
    assert (gate["site"], gate["round"], gate["phase"]) == (site, rnd, "before")
    between()
    asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": gate["gate"]}))
    return rid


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


def reply(st, rid, wait, value, key):
    return asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": wait, "value": value, "requestId": key}))


def event(st, rid, subject, value, reply_id):
    """A reply event delivered straight to the engine, correlated by the Wait's subject."""
    return asyncio.run(st.host.engine.deliver_event(runs.REPLY_EVENT, {"waitKey": subject, "value": value,
                                                                       "replyId": reply_id, "actor": st.actor},
                                                    f"fixture:{rid}"))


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
    progress = [x["progress"]["unchanged"] for x in states(st, rid)]
    assert progress == [0, 0, 1, 2]
    # Round 2 approves C7 alone; Rounds 3 and 4 only search again and compare unchanged results
    sealed = states(st, rid, "Decide", "release_candidate")
    assert [(x["round"], x["outcome"], [c["claimId"] for c in x["claims"]]) for x in sealed] == [
        (1, "need_evidence", []), (2, "need_evidence", ["C7"]), (3, "need_evidence", ["C7"]), (4, "unresolved", ["C7"])]
    assert {k: c["status"] for k, c in states(st, rid)[1]["claims"].items()} == {"C7": "approved"}
    rounds = lambda node: [d["iteration"] for d in runs.data(st.host, st.actor, rid)["versions"]  # noqa: E731
                           if (d["producer"] or {}).get("node") == node]
    assert sorted(set(rounds("Loop/Write"))) == [1, 2] and sorted(set(rounds("Loop/Search"))) == [1, 2, 3, 4]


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
    assert out["document"]["text"] == "Unresolved: Q1, Q2\n\nFinal review (round 1) judged not covered: Q1, Q2"


def test_w03_check_report_wired_to_write_is_rejected_before_any_provider_call(st, wk):
    a = wk.agents()
    d = st.draft("workflow", "Wiki review", review_graph(a, write_from={"issues": "c_report"}))
    v = st.validate(d)
    assert not v["valid"] and any("Write" in json.dumps(p) and "issues" in json.dumps(p) for p in v["diagnostics"])
    with pytest.raises(ApiError):
        st.freeze(d)
    assert st.r(lambda db: db.execute("SELECT count(*) FROM dispatch_record").fetchone()[0]) == 0


@pytest.fixture
def seen(monkeypatch):
    """Every provider call's actual request (role binding, Skill, messages, data) and its reply, per site and Round."""
    out = []
    real = hostmod.LocalModel.invoke

    async def spy(self, request, tools, context):
        reply = await real(self, request, tools, context)
        out.append({"node": context.node.split("/")[-1], "round": context.run.iteration,
                    "request": json.loads(json.dumps(request, default=str)), "reply": reply})
        return reply
    monkeypatch.setattr(hostmod.LocalModel, "invoke", spy)
    return out


def sealed(st, rid):
    return [(x["round"], x["outcome"], [(c["claimId"], c["citations"]) for c in x["claims"]], x["unresolved"])
            for x in states(st, rid, "Decide", "release_candidate")]


def claim_status(x):
    return {k: (c["status"], c["citations"]) for k, c in x["claims"].items()}


def test_w01_sources_every_submission_is_checked_and_the_writer_sees_only_eligible_evidence(st, wk, seen):
    wk.sources("initial")
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(wk.agents())))
    rid = launch(st, wf)
    assert result(st, rid)[:2] == ("completed", "approved")
    one = {c["node"]: c for c in seen if c["round"] == 1}
    submitted = sorted(f"{i['evidenceId']}@{i['revision']}" for i in one["Check"]["request"]["data"]["batch"]["items"])
    assert submitted == ["E12@1", "E13@1"]
    report = one["Check"]["reply"]["data"]["report"]
    assert sorted((d["evidenceId"], d["revision"], d["verdict"], d["scope"]) for d in report["decisions"]) == [
        ("E12", 1, "approved", "R2"), ("E13", 1, "approved", "R1")]
    assert [x["questionId"] for x in report["searches"]] == ["Q1", "Q2"]
    [assessed] = states(st, rid, "Assess")
    assert {k: (e["status"], e["verifiedScope"]) for k, e in assessed["evidence"].items()} == {
        "E12@1": ("approved", "R2"), "E13@1": ("approved", "R1")}
    # the Writer's actual input holds only the approved evidence of the target scope (E13 is verified for R1 only)
    verified = one["Write"]["request"]["data"]["verified"]
    assert [(e["evidenceId"], e["revision"], e["scope"]) for e in verified] == [("E12", 1, "R2")]
    review = one["Review"]["reply"]["data"]["report"]
    assert sorted((v["claimId"], v["citation"], v["verdict"]) for v in review["verdicts"]) == [
        ("C7", "E12@1", "supported"), ("C9", "E12@1", "supported")]
    assert [(c["questionId"], c["covered"]) for c in review["coverage"]] == [("Q1", True), ("Q2", True)]


def test_wiki02_claims_a_favorable_review_before_sealing_cannot_release_the_stale_claims(st, wk):
    wk.sources("initial")
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(wk.agents())))
    # the correction lands after the favorable review of both claims citing E12@1 and before the gate seals
    rid = held(st, wf, "Loop/Decide", 1, lambda: wk.sources("correction"))
    [first, _] = states(st, rid, "Collect")
    assert sorted((v["claimId"], v["citation"], v["verdict"]) for v in first["review"]["report"]["verdicts"]) == [
        ("C7", "E12@1", "supported"), ("C9", "E12@1", "supported")]
    # both claims reopen at that gate and neither stale claim is released; the late approval does not undo it
    assert claim_status(states(st, rid)[0]) == {"C7": ("open", ["E12@1"]), "C9": ("open", ["E12@1"])}
    assert sealed(st, rid) == [(1, "need_evidence", [], ["Q1", "Q2"]),
                               (2, "approved", [("C7", ["E12@2"]), ("C9", ["E14@1"])], [])]
    status, reason, out = result(st, rid)
    assert (status, reason) == ("completed", "approved")
    assert [(c["claimId"], c["citation"]) for c in out["citations"]] == [("C7", "E12@2"), ("C9", "E14@1")]
    assert "E12@1" not in json.dumps(out)
    assert calls(st, rid) == {"Search": 2, "Check": 2, "Write": 2, "Review": 2}


SUBJECT_SKILL = """---
name: sign-off-subject
description: Name the reviewed draft revision and what each claim cites.
parameters: [draft]
outputs:
  subject: 'concat("draft ", draft.revision, ": ", draft.claims[0].claimId, " ", draft.claims[0].citations[0], ", ",
    draft.claims[1].claimId, " ", draft.claims[1].citations[0])'
---
# Sign-off subject
"""


def signoff_graph(a, subject_agent):
    """The S4W table with a human sign-off of each reviewed draft: after Collect, a Subject step names the draft
    revision and its citations and an Approval Wait (`core.approval@1`, correlated by that subject) waits for a
    reviewer. Every route of the Wait goes on to Decide, the only gate that seals: it re-checks every cited source
    revision whatever the reviewer decided."""
    g = review_graph(a)
    loop = g["nodes"]["Loop"]
    loop["data"] |= {"so_subject": {"type": "Text"}, "so_reviewer": {"type": "Text"}}
    body = loop["nodes"]
    body["Collect"]["next"] = {"done": {"node": "Subject"}}
    body["Subject"] = agent(subject_agent, {"draft": "w_draft"}, {"subject": "so_subject"}, "SignOff")
    body["SignOff"] = {"kind": "wait", "handler": "core.approval@1", "in": {"subject": "so_subject"},
                       "out": {"reviewer": "so_reviewer"},
                       "next": {r: {"node": "DraftMerge"} for r in ("approved", "refused", "timeout")}}
    return g


def test_wiki02_claims_a_late_approval_after_the_invalidation_is_refused_or_has_no_effect(st, wk, seen):
    wk.sources("initial")
    subj = st.agent("Subject", {"inputs": {"draft": "DraftRevision"}, "outputs": {"subject": "Text"},
                                "outcomes": {"done": ["subject"]}}, SUBJECT_SKILL)["agent"]["revision"]
    wf = st.freeze(st.draft("workflow", "Wiki review with sign-off", signoff_graph(wk.agents(), subj)))
    rid = launch(st, wf)
    [w1] = st.run(rid)["waits"]
    assert (w1["node"], w1["round"], w1["prompt"]) == ("SignOff", 1, "draft 1: C7 E12@1, C9 E12@1")
    wk.sources("correction")  # E12 changes to revision 2: both claims now cite a stale revision

    # (my first reading, kept) the Round-1 approval arrives after the source changed but before the gate: it is
    # admitted and wins its Wait, yet the gate reopens both claims and seals nothing
    first = reply(st, rid, w1["wait"], True, "approve-r1")
    assert first["state"] == "won"
    assert claim_status(states(st, rid)[0]) == {"C7": ("open", ["E12@1"]), "C9": ("open", ["E12@1"])}
    assert sealed(st, rid) == [(1, "need_evidence", [], ["Q1", "Q2"])]
    [w2] = st.run(rid)["waits"]
    assert (w2["node"], w2["round"], w2["prompt"]) == ("SignOff", 2, "draft 2: C7 E12@2, C9 E14@1")

    # after the invalidation: every approval of the stale state is refused or has no effect
    before = st.r(lambda db: db.execute("SELECT adm_id, state FROM wait_admission ORDER BY seq").fetchall())
    replayed = reply(st, rid, w1["wait"], True, "approve-r1")  # the earlier approval receipt, replayed
    assert replayed == {"admission": first["admission"], "state": "won", "replayed": True}
    with pytest.raises(ApiError) as e:  # a new approval of the closed Round-1 sign-off
        reply(st, rid, w1["wait"], True, "approve-r1-again")
    assert (e.value.status, e.value.code) == (409, "wait_closed")
    with pytest.raises(ApiError) as e:  # the old receipt aimed at the current sign-off
        reply(st, rid, w2["wait"], True, "approve-r1")
    assert (e.value.status, e.value.code) == (409, "request_conflict")
    # a reply event correlated with the stale subject reaches no Wait
    assert event(st, rid, "draft 1: C7 E12@1, C9 E12@1", True, "stale-subject").get("resumed") == []
    st.drive(rid)
    assert st.r(lambda db: db.execute("SELECT adm_id, state FROM wait_admission ORDER BY seq").fetchall()) == before
    assert st.run(rid)["status"] == "waiting" and [w["wait"] for w in st.run(rid)["waits"]] == [w2["wait"]]
    assert len(states(st, rid)) == 1 and sealed(st, rid) == [(1, "need_evidence", [], ["Q1", "Q2"])]
    assert claim_status(states(st, rid)[0]) == {"C7": ("open", ["E12@1"]), "C9": ("open", ["E12@1"])}

    # the reopened claims cite only the new revisions; only the current sign-off continues the run
    [w_r2] = [c for c in seen if c["node"] == "Write" and c["round"] == 2]
    assert [(c["claimId"], c["citations"]) for c in w_r2["reply"]["data"]["draft"]["claims"]] == [
        ("C7", ["E12@2"]), ("C9", ["E14@1"])]
    assert reply(st, rid, w2["wait"], True, "approve-r2")["status"] == "completed"
    assert claim_status(states(st, rid)[1]) == {"C7": ("approved", ["E12@2"]), "C9": ("approved", ["E14@1"])}
    assert sealed(st, rid) == [(1, "need_evidence", [], ["Q1", "Q2"]),
                               (2, "approved", [("C7", ["E12@2"]), ("C9", ["E14@1"])], [])]
    status, reason, out = result(st, rid)
    assert (status, reason) == ("completed", "approved")
    assert [(c["claimId"], c["citation"]) for c in out["citations"]] == [("C7", "E12@2"), ("C9", "E14@1")]
    assert "E12@1" not in json.dumps(out)
    assert calls(st, rid) == {"Search": 2, "Check": 2, "Write": 2, "Review": 2, "Subject": 2}


def test_wiki03_repair_mixed_findings_research_first_and_the_writing_finding_is_kept_until_reviewed(st, seen):
    """A stale source behind C7 and an overreach in the independent C9 (which cites E14) in one review."""
    wk = Wiki(st, match={"Q1": ["enabled on Windows"], "Q2": ["on the release build"]})
    wk.sources("initial")
    wk.sources("correction", only={"wiki/r2-ci"})
    a = wk.agents(**{"wiki.write": wk.agent("wiki.write", settings={"overstate": True}, overstate={"claim": "C9"})})
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(a)))
    rid = held(st, wf, "Loop/Review", 1, lambda: wk.sources("correction", only={"wiki/release-summary"}))
    first = states(st, rid)[0]
    assert [(f["type"], f["claimIds"]) for f in first["findings"]] == [
        ("SOURCE_STALE", ["C7"]), ("EVIDENCE_MISSING", []), ("CLAIM_OVERREACH", ["C9"])]
    assert claim_status(first) == {"C7": ("open", ["E12@1"]), "C9": ("open", ["E14@1"])}
    assert sealed(st, rid)[0][:3] == (1, "need_evidence", [])
    # research runs first in Round 2; the writing finding survives the source pass and reaches the Writer
    assert [(c["node"], c["round"]) for c in seen] == [
        ("Search", 1), ("Check", 1), ("Write", 1), ("Review", 1), ("Search", 2), ("Check", 2), ("Write", 2),
        ("Review", 2)]
    assert [(f["type"], f["claimIds"]) for f in states(st, rid, "Assess")[1]["findings"]] == [
        ("CLAIM_OVERREACH", ["C9"])]
    [w2] = [c for c in seen if c["node"] == "Write" and c["round"] == 2]
    assert w2["request"]["data"]["issues"] == [{"type": "CLAIM_OVERREACH", "questionIds": ["Q2"], "claimIds": ["C9"],
                                                "evidence": ["E14@1"]}]
    # the current review of Round 2 resolves it
    assert states(st, rid)[1]["findings"] == []
    status, reason, out = result(st, rid)
    assert (status, reason) == ("completed", "approved")
    assert [(c["claimId"], c["citation"]) for c in out["citations"]] == [("C7", "E12@2"), ("C9", "E14@1")]
    assert "every release" not in out["document"]["text"]


def test_wiki04_only_c7_answered_returns_partial_at_the_search_limit_with_the_reviewers_q2_judgment(st, seen):
    wk = Wiki(st, match={"Q1": ["enabled on Windows"], "Q2": ["on the release build"]}, claims={"Q1": "C7"})
    wk.sources("initial")
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(wk.agents())))
    rid = launch(st, wf)
    [review] = [c["reply"]["data"]["report"] for c in seen if c["node"] == "Review"]
    assert [(v["claimId"], v["verdict"]) for v in review["verdicts"]] == [("C7", "supported")]
    assert [(c["questionId"], c["covered"]) for c in review["coverage"]] == [("Q1", True), ("Q2", False)]
    status, reason, out = result(st, rid)
    assert (status, reason) == ("partial", "unresolved_evidence")  # no full release
    assert [(c["claimId"], c["citation"]) for c in out["citations"]] == [("C7", "E12@1")]
    assert out["unresolved"] == ["Q2"]
    assert out["document"]["text"] == ("Kernel K is enabled on Windows. [E12@1]\n\nUnresolved: Q2\n\n"
                                       "Final review (round 1) judged not covered: Q2")
    # the search limit: two unchanged searches after the reviewed round
    assert [x["progress"]["unchanged"] for x in states(st, rid)] == [0, 1, 2]
    assert calls(st, rid) == {"Search": 3, "Check": 3, "Write": 1, "Review": 1}
    assert [x["judgments"] for x in states(st, rid, "Decide", "release_candidate")][-1] == [
        {"questionId": "Q1", "covered": True, "round": 1}, {"questionId": "Q2", "covered": False, "round": 1}]


W07 = {"text": "Are the four features available in R2?", "targetScope": "R2", "scopes": ["R2"], "prefix": "wiki/",
       "questions": [{"id": q, "text": f"Is the feature of {q} available in R2?"} for q in ("Q7", "Q9", "Q11", "Q20")]}
W07_TERMS = {"Q7": "alpha", "Q9": "beta", "Q11": "gamma", "Q20": "delta"}
W07_LABELS = {"Q7": "E12", "Q9": "E14", "Q11": "E15", "Q20": "E20"}


def test_wiki07_invalidating_e12_reopens_its_dependent_chain_and_releases_only_c20(st):
    wk = Wiki(st, match={q: [f"feature {t}"] for q, t in W07_TERMS.items()}, claims={q: "C" + q[1:] for q in W07_TERMS})
    wk.add([{"path": f"wiki/{W07_LABELS[q].lower()}", "revision": 1, "scope": "R2", "label": W07_LABELS[q],
             "text": f"The feature {t} is supported in R2."} for q, t in W07_TERMS.items()])
    a = wk.agents(**{"wiki.write": wk.agent("wiki.write", depends={"C9": ["C7"], "C11": ["C9"]})})
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(a, limit=1)))
    # one iteration; E12's source changes to revision 2 after the review response, before the last gate
    rid = held(st, wf, "Loop/Decide", 1, lambda: wk.add([{"path": "wiki/e12", "revision": 2, "scope": "R2",
                                                         "text": "The feature alpha is withdrawn."}]), W07)
    [reviewed] = states(st, rid, "Collect")
    assert [(c["claimId"], c["citations"], c["dependsOn"]) for c in reviewed["review"]["draft"]["claims"]] == [
        ("C7", ["E12@1"], []), ("C9", ["E14@1"], ["C7"]), ("C11", ["E15@1"], ["C9"]), ("C20", ["E20@1"], [])]
    assert all(v["verdict"] == "supported" for v in reviewed["review"]["report"]["verdicts"])
    [gate] = states(st, rid)
    assert {k: c["status"] for k, c in gate["claims"].items()} == {"C7": "open", "C9": "open", "C11": "open",
                                                                    "C20": "approved"}
    assert gate["evidence"]["E12@1"]["status"] == "stale"
    # the gap is recoverable, so the gate asks for research; with no Round left that is budget_exhausted
    assert sealed(st, rid) == [(1, "need_evidence", [("C20", ["E20@1"])], ["Q7", "Q9", "Q11"])]
    status, reason, out = result(st, rid)
    assert (status, reason) == ("partial", "budget_exhausted")
    assert [(c["claimId"], c["citation"], c["sourceRef"], c["sourceRevision"]) for c in out["citations"]] == [
        ("C20", "E20@1", "wiki/e20", 1)]
    assert out["unresolved"] == ["Q7", "Q9", "Q11"]
    assert out["document"]["text"] == "The feature delta is supported in R2. [E20@1]\n\nUnresolved: Q7, Q9, Q11"
    # a draft whose claim dependencies form a cycle fails with invalid_output at the gate, before anything is sealed
    cyc = {**a, "wiki.write": wk.agent("wiki.write", tag=" cyclic", depends={"C9": ["C11"], "C11": ["C9"]})}
    wf = st.freeze(st.draft("workflow", "Wiki cycle", review_graph(cyc, limit=1)))
    rid = launch(st, wf, W07)
    assert st.run(rid)["status"] == "failed" and st.run(rid)["exitReason"] == "invalid_output"
    [fail] = [e for e in st.events(rid) if e["kind"] == "fail"]
    assert (fail["node"], fail["outcome"]) == ("Decide", "invalid_output") and "cycle" in (fail["note"] or "")
    assert states(st, rid, "Decide", "release_candidate") == []


def test_int01_repair_source_defect_to_research_wording_to_writer_and_no_private_material_crosses(st, wk, seen):
    wk.sources("initial")
    marker = "PRIVATE-REVIEWER-MARKER-7f3"
    a = wk.agents(**{"wiki.write": wk.agent("wiki.write", settings={"overstate": True}, overstate={"revision": 2}),
                     "wiki.final_review": wk.agent("wiki.final_review", extra=marker + "\n")})
    wf = st.freeze(st.draft("workflow", "Wiki review", review_graph(a)))
    # the cited source goes stale after the review approved both dependent claims
    rid = held(st, wf, "Loop/Decide", 1, lambda: wk.sources("correction"))
    gates = states(st, rid)
    assert claim_status(gates[0]) == {"C7": ("open", ["E12@1"]), "C9": ("open", ["E12@1"])}  # all affected reopen
    # a wording-only error in Round 2's draft reopens only that claim and returns to the Writer without research
    assert claim_status(gates[1]) == {"C7": ("open", ["E12@2"]), "C9": ("approved", ["E14@1"])}
    assert [(f["type"], f["claimIds"]) for f in gates[1]["findings"]] == [("CLAIM_OVERREACH", ["C7"])]
    assert [x[:2] for x in sealed(st, rid)] == [(1, "need_evidence"), (2, "rewrite"), (3, "approved")]
    assert [(c["node"], c["round"]) for c in seen] == [
        ("Search", 1), ("Check", 1), ("Write", 1), ("Review", 1), ("Search", 2), ("Check", 2), ("Write", 2),
        ("Review", 2), ("Write", 3), ("Review", 3)]
    # release only with complete source and claim coverage: Round 2 left Q1 uncovered and was not released whole
    assert sealed(st, rid)[1][2:] == ([("C9", ["E14@1"])], ["Q1"])
    status, reason, out = result(st, rid)
    assert (status, reason, out["unresolved"]) == ("completed", "approved", [])
    assert [(c["claimId"], c["citation"]) for c in out["citations"]] == [("C7", "E12@2"), ("C9", "E14@1")]
    # isolation on the actual role bindings: each call carries its own Agent's Skill only, and the reviewer's
    # private Skill text reaches no other role's prompt, data or reply
    skills = {}
    for c in seen:
        skills.setdefault(c["node"], set()).add(c["request"]["skill"]["ref"])
    assert all(len(v) == 1 for v in skills.values()) and len(set.union(*skills.values())) == 4
    for c in seen:
        text = json.dumps(c["request"])
        assert [n for n, refs in skills.items() if any(r in text for r in refs)] == [c["node"]]
        assert (marker in text) == (c["node"] == "Review")
        if c["node"] != "Review":
            assert marker not in json.dumps(c["reply"], default=str)
    assert marker not in json.dumps(out)
    # the Writer gets the sanitized finding only, never the reviewer's verdicts or read records
    [w3] = [c for c in seen if c["node"] == "Write" and c["round"] == 3]
    assert w3["request"]["data"]["issues"] == [{"type": "CLAIM_OVERREACH", "questionIds": ["Q1"], "claimIds": ["C7"],
                                                "evidence": ["E12@2"]}]
    assert "readRecord" not in json.dumps(w3["request"]["data"]) and "verdict" not in json.dumps(w3["request"]["data"])
    # wiring the reviewer's report into the Writer is refused before any provider call
    before = len(seen)
    d = st.draft("workflow", "Leaky review", review_graph(a, write_from={"issues": "r_report"}))
    v = st.validate(d)
    assert not v["valid"] and [p["path"] for p in v["diagnostics"] if p["severity"] == "error"][:1] == [
        "nodes.Loop.nodes.Write.in.issues"]
    with pytest.raises(ApiError):
        st.freeze(d)
    assert len(seen) == before
