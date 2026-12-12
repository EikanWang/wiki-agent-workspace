"""The Wiki evidence review of registry release reference@4 through the real executor: the §8.1 success path and its
hand-written trace (§8.5), WIKI-01..07, ISO-01..06, ENG-08, REC-03 and the engine half of CFG-01
(Agent_Workflow_Implementation_Requirements_v4.md §§5, 8.1, 8.3-8.7).

Every assertion reads what the executor persisted: runs, transitions, invocations and their traces (the roles' actual
inputs), the source adapter's audit records, memory and artifacts. The fixture roles are scripted models that act only
through the tool gateway; every route comes from the graph and the gate handlers.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import WfArtifact, WfAudit, WfEvent, WfInvocation, WfMemory, WfRun, WfTrace, WfTransition
from backend.app.workflows import fixtures4 as fx4
from backend.app.workflows import fixtures_wiki4 as fw
from backend.app.workflows import oracle, wiki4
from backend.app.workflows.adapters import Adapters
from backend.app.workflows.definition import validate
from backend.app.workflows.engine import DefinitionError, Engine, Fail
from backend.app.workflows.fields import Closed, FieldSpec
from backend.app.workflows.fixtures import INJECTION, OVERREACH, SUMMARY_2, T0, FixtureSources, SimulatedCrash, World, \
    autopilot_drive, template
from backend.app.workflows.isolation import Denied, ToolGateway
from backend.app.workflows.registry import CURRENT_RELEASE, Handler, Registry, Result, Role, default_releases

WF = "wiki-evidence-review"
POLICY_MARKER = "REVIEW-POLICY-2-K7Q"  # seeded in skills/wiki.final_review@2.md


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


# --------------------------------------------------------------------------- persisted records
async def run(db: Database, name: str, eng: Engine | None = None, **kw: Any) -> tuple[Engine, str]:
    eng = eng or Engine(db)
    rid = await fx4.run_fixture(eng, name, kw.pop("definition", None), **kw)
    return eng, rid


def run_row(db: Database, rid: str) -> WfRun:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        s.expunge(r)
        return r


def state(db: Database, rid: str) -> dict[str, Any]:
    return json.loads(run_row(db, rid).state_json)


def output(db: Database, rid: str) -> dict[str, Any]:
    return json.loads(run_row(db, rid).output_json or "{}")


def outcome(db: Database, rid: str) -> list[str | None]:
    r = run_row(db, rid)
    return [r.status, r.exit_reason]


def accepted(db: Database, rid: str) -> list[dict[str, Any]]:
    return oracle.rows(db, rid)["accepted"]


def step(db: Database, rid: str, node: str, iteration: int) -> dict[str, Any]:
    got = [a for a in accepted(db, rid) if a["node"] == node and a["iteration"] == iteration]
    assert len(got) == 1, (node, iteration, got)
    return got[0]


def transitions(db: Database, rid: str, **where: Any) -> list[WfTransition]:
    with db.read() as s:
        q = select(WfTransition).where(WfTransition.run_id == rid)
        for k, v in where.items():
            q = q.where(getattr(WfTransition, k) == v)
        out = list(s.scalars(q.order_by(WfTransition.seq)))
        for t in out:
            s.expunge(t)
        return out


def decision(t: WfTransition) -> dict[str, Any]:
    return json.loads(t.decision_json or "{}")


def gate_transition(db: Database, rid: str, node: str, iteration: int) -> WfTransition:
    got = [t for t in transitions(db, rid, node=node, iteration=iteration) if t.kind in oracle.ACCEPTED]
    assert len(got) == 1, (node, iteration)
    return got[0]


def calls(db: Database, rid: str, role: str | None = None) -> list[dict[str, Any]]:
    """Each invocation with its actual requests (what the role was given) and replies."""
    with db.read() as s:
        q = select(WfInvocation).where(WfInvocation.run_id == rid)
        if role:
            q = q.where(WfInvocation.role == role)
        out = []
        for inv in s.scalars(q.order_by(WfInvocation.created_at)):
            tr = s.get(WfTrace, inv.id)
            assert tr is not None
            out.append({"role": inv.role, "node": inv.node, "iteration": inv.iteration, "skill": inv.skill_ref,
                        "op": inv.op_id, "attempt": inv.attempt, "tools": json.loads(inv.tools_json),
                        "authz": json.loads(inv.authz_json), "requests": json.loads(tr.request_json),
                        "replies": json.loads(tr.replies_json), "outcome": inv.outcome})
        return out


def audits(db: Database, rid: str) -> list[dict[str, Any]]:
    with db.read() as s:
        return [{"id": a.id, "op": a.op_id, "attempt": a.attempt, "role": a.role, "binding": a.binding, "action": a.action,
                 "status": a.status, **json.loads(a.data_json)}
                for a in s.scalars(select(WfAudit).where(WfAudit.run_id == rid))]


def everything(db: Database, rid: str) -> str:
    """Every persisted record of a run as text (assembled inputs, replies, memory, audit, logs, artifacts)."""
    with db.read() as s:
        parts: list[Any] = []
        for model in (WfInvocation, WfTrace, WfAudit, WfTransition, WfMemory, WfArtifact):
            for r in s.scalars(select(model).where(model.run_id == rid)):
                parts.append({c.name: getattr(r, c.name) for c in model.__table__.columns})
        r = s.get(WfRun, rid)
        parts.append({"state": r.state_json, "output": r.output_json, "error": r.error})
        return json.dumps(parts, default=str)


def writer_text(db: Database, rid: str) -> str:
    """The Writer's actual messages, data, memory and tool manifest in every invocation of the run."""
    return json.dumps([c["requests"] for c in calls(db, rid, "wiki.write")])


def claims_of(answer: dict[str, Any]) -> dict[str, list[str]]:
    return {c["claimId"]: [x["evidence"] for x in c["citations"]] for c in answer["claims"]}


# --------------------------------------------------------------------------- release, roles, Skills, fixtures
def test_template_validates_against_the_release_and_binds_the_four_roles():
    reg = default_releases()[CURRENT_RELEASE]
    d = template(WF)
    assert validate(d, default_releases()).errors == []
    roles = {h.role.id: (h.role.title, h.role.skill_ref) for h in reg.handlers.values()
             if h.role and h.name.startswith("wiki.")}
    assert roles == {"wiki.research": ("Researcher", "wiki.research@1"),
                     "wiki.source_review": ("Source Reviewer", "wiki.source_review@2"),
                     "wiki.write": ("Writer", "wiki.write@2"), "wiki.final_review": ("Final Reviewer", "wiki.final_review@2")}
    for _, ref in roles.values():
        assert reg.skills.text(ref).strip()
    nodes = d["nodes"]["review_loop"]["nodes"]
    for n in nodes.values():
        h = reg.handlers[n["handler"]]
        if h.role:
            assert (n["role"], n["skill"]) == (h.role.id, h.role.skill_ref)
    assert reg.handlers["wiki.write"].inputs["styleGuide"] == "input.styleGuide"
    assert "styleGuide" in reg.handlers["wiki.write"].optional
    assert reg.handlers["wiki.review_gate"].grants == {"approved": (wiki4.FULL_RELEASE,)}
    assert reg.handlers["wiki.result"].privileged == {"approved": wiki4.FULL_RELEASE}
    assert "wiki.review_result" in reg.events


def test_fixture_catalogue_and_worlds():
    names = [n for n in fx4.FIXTURES if fx4.FIXTURES[n]["workflow"] == WF]
    assert names[0] == "wiki4" and fx4.FIXTURES["wiki4"]["expected"] == ["completed", "approved"]
    for n in names:
        fx = fx4.FIXTURES[n]
        assert n.startswith("wiki4") and set(fx) == {"workflow", "variant", "title", "expected"}
        w = fx4.make_world(n)
        js = json.loads(json.dumps(w.to_json()))
        assert {"kind", "variant", "clock", "sources"} <= set(js) and js["clock"] == T0
        assert fx4.make_world(n, js).to_json() == js
        assert validate(fx4.definition_for(n), default_releases()).errors == []
        json.dumps(fx4.inputs_for(n))


# --------------------------------------------------------------------------- §8.1 and the trace oracle (§8.5)
async def test_wiki_success_matches_the_hand_written_trace(db):
    _, rid = await run(db, "wiki4")
    div = oracle.first_divergence(oracle.load("wiki4"), oracle.rows(db, rid))
    assert div is None, oracle.describe(div)
    assert outcome(db, rid) == ["completed", "approved"]
    out = output(db, rid)
    ans = out["answer"]
    assert claims_of(ans) == {"C7": ["E12@2"], "C9": ["E14@1"]} and ans["unresolvedQuestions"] == []
    c7, c9 = ans["claims"]
    assert c7["citations"] == [{"evidence": "E12@2", "sourceRef": "wiki/release-summary", "sourceRevision": 2,
                                "locator": {"start": 0, "end": 38}, "quote": "Kernel K is enabled on Windows for R2."}]
    assert SUMMARY_2.encode()[0:38].decode() == c7["citations"][0]["quote"]
    assert c9["citations"][0] | {"locator": None} == {"evidence": "E14@1", "sourceRef": "wiki/r2-ci", "sourceRevision": 1,
                                                       "locator": None, "quote": fw.R2_CI_REV["text"]}
    seal = json.loads(run_row(db, rid).seal_json)
    assert seal["reason"] == "approved" and seal["output"] == ans and out["sealedAt"] == seal["at"]
    assert ans["freshness"]["observedAt"] is not None and ans["freshness"]["failed"] == []
    assert ans["freshness"]["sources"]["wiki/release-summary"] == 2 and ans["freshness"]["sources"]["wiki/r2-ci"] == 1
    assert ans["judgments"] == {"Q1": "covered", "Q2": "covered"}

    st = state(db, rid)
    stale = [f for f in st["findings"] if f["type"] == "SOURCE_STALE"]
    assert len(stale) == 1 and stale[0]["evidence"] == ["E12@1"] and stale[0]["claimIds"] == ["C7", "C9"]
    assert stale[0]["status"] == "resolved"  # once E12@2 is approved
    first = {d["claimId"]: d["decision"] for d in st["claimDecisions"] if d["draftRevision"] == 1}
    assert first == {"C7": "rejected", "C9": "rejected"}  # the evidence defect invalidates both dependent claims
    e12_1 = next(d for d in st["sourceDecisions"] if d["evidence"] == "E12@1")
    assert e12_1["decision"] == "approved" and e12_1["status"] in ("invalidated", "superseded")
    # every role ran once per iteration
    per_role = {}
    for c in calls(db, rid):
        per_role.setdefault(c["role"], []).append(c["iteration"])
    assert per_role == {r: [1, 2] for r in ("wiki.research", "wiki.source_review", "wiki.write", "wiki.final_review")}


@pytest.mark.parametrize("name", ["wiki4-withheld", "wiki4-dependencies", "wiki4-rework"])
async def test_variant_traces_match_their_hand_written_oracles(db, name):
    _, rid = await run(db, name)
    div = oracle.first_divergence(oracle.load(name), oracle.rows(db, rid))
    assert div is None, oracle.describe(div)
    assert outcome(db, rid) == fx4.FIXTURES[name]["expected"]


# --------------------------------------------------------------------------- WIKI-01..07
async def test_wiki01_withheld_r2_log_returns_c7_alone_after_two_unchanged_passes(db):
    _, rid = await run(db, "wiki4-withheld")
    assert outcome(db, rid) == ["partial", "unresolved_evidence"]
    assert step(db, rid, "review_loop.review_gate", 2)["ids"]["approved"] == ["C7"]
    unchanged = {i: decision(gate_transition(db, rid, "source_gate", i))["unchanged"] for i in (3, 4)}
    assert unchanged == {3: 1, 4: 2}
    assert [c["iteration"] for c in calls(db, rid, "wiki.research")] == [1, 2, 3, 4]
    assert [c["iteration"] for c in calls(db, rid, "wiki.write")] == [1, 2]
    ans = output(db, rid)["answer"]
    assert claims_of(ans) == {"C7": ["E12@2"]} and ans["unresolvedQuestions"] == ["Q2"]
    assert ans["claims"][0]["citations"][0]["sourceRevision"] == 2
    assert "C9" not in json.dumps(ans)


async def test_wiki02_source_change_after_favorable_review_reopens_both_claims(db):
    eng, rid = await run(db, "wiki4-late-change")
    assert outcome(db, rid) == ["completed", "approved"]
    assert step(db, rid, "review_loop.final_review", 1)["ids"]["decisions"] == {"C7": "approved", "C9": "approved"}
    gate = step(db, rid, "review_loop.review_gate", 1)
    assert gate["outcome"] == "need_evidence" and gate["ids"]["reopened"] == ["C7", "C9"]
    assert gate["ids"]["approved"] == [] and gate["ids"]["invalidated"] == ["E12@1"]
    st = state(db, rid)
    old = [d for d in st["claimDecisions"] if d["draftRevision"] == 1]
    assert {(d["claimId"], d["decision"], d["status"], d["reason"]) for d in old} == {
        ("C7", "approved", "reopened", "evidence"), ("C9", "approved", "reopened", "evidence")}
    # the late asynchronous approval of draft 1 is acknowledged as historical and changes nothing
    ev = [t for t in transitions(db, rid, kind="event")]
    assert len(ev) == 1 and decision(ev[0]) == {"historical": True, "reviewId": "late-review-1", "draftRevision": 1}
    assert "historical" in (ev[0].note or "")
    with db.read() as s:
        e = s.scalar(select(WfEvent).where(WfEvent.run_id == rid))
        assert e is not None and e.status == "acknowledged"
    ans = output(db, rid)["answer"]
    assert "E12@1" not in json.dumps(ans["claims"]) and claims_of(ans) == {"C7": ["E12@2"], "C9": ["E14@1"]}
    before = state(db, rid)
    again = await eng.deliver_event("wiki.review_result", {"runId": rid, "reviewId": "late-review-1", "iteration": 1,
                                                           "draftRevision": 1}, f"fixture:{rid}", delivery_id="late-review-1")
    assert again["duplicate"] is True and state(db, rid) == before


async def test_wiki03_stale_source_and_overreach_research_first_and_writing_finding_kept(db):
    _, rid = await run(db, "wiki4-stale-overreach")
    assert outcome(db, rid) == ["completed", "approved"]
    gate = step(db, rid, "review_loop.review_gate", 1)
    assert gate["outcome"] == "need_evidence" and gate["to"] == "review_loop.research"
    assert set(gate["ids"]["findings"]) == {"SOURCE_STALE:E12@1", "CLAIM_OVERREACH:E14@1"}
    # after the research pass the writing finding is still open: only a current review resolves it
    sg = json.loads(gate_transition(db, rid, "source_gate", 2).patch_json)
    over = [f for f in sg["findings"] if f["type"] == "CLAIM_OVERREACH"]
    assert len(over) == 1 and over[0]["status"] == "open" and over[0]["claimIds"] == ["C9"]
    assert [f["status"] for f in sg["findings"] if f["type"] == "SOURCE_STALE"] == ["resolved"]
    w2 = next(c for c in calls(db, rid, "wiki.write") if c["iteration"] == 2)
    assert [f["type"] for f in w2["requests"][0]["data"]["findings"]] == ["CLAIM_OVERREACH"]
    w1 = next(c for c in calls(db, rid, "wiki.write") if c["iteration"] == 1)
    assert OVERREACH in json.dumps(w1["replies"]) and OVERREACH not in json.dumps(w2["replies"])
    final = {f["type"]: f["status"] for f in state(db, rid)["findings"]}
    assert final == {"SOURCE_STALE": "resolved", "CLAIM_OVERREACH": "resolved"}


async def test_wiki04_one_supported_claim_blocks_full_release(db):
    _, rid = await run(db, "wiki4-partial")
    assert outcome(db, rid) == ["partial", "unresolved_evidence"]
    assert all(a["outcome"] != "approved" for a in accepted(db, rid) if a["node"] == "review_loop.review_gate")
    ans = output(db, rid)["answer"]
    assert claims_of(ans) == {"C7": ["E12@1"]} and ans["unresolvedQuestions"] == ["Q2"]
    assert ans["claims"][0]["citations"][0]["quote"] == "Kernel K is enabled on Windows for R2."
    assert ans["judgments"]["Q2"] == "unresolved"  # the reviewer's explicit judgment
    fr = next(c for c in calls(db, rid, "wiki.final_review"))
    assert {"questionId": "Q2", "judgment": "unresolved", "claimIds": []} in fr["replies"][-1]["data"]["coverage"]
    last = [t for t in transitions(db, rid, node="source_gate") if t.kind in oracle.ACCEPTED][-1]
    assert decision(last)["unchanged"] == 2 and last.outcome == "unresolved"  # at the search limit
    with pytest.raises(Fail) as exc:
        wiki4._seal(SimpleNamespace(state=state(db, rid), inputs=run_row_inputs(db, rid)), "approved")
    assert exc.value.code == "invalid_output" and "Q2" in str(exc.value)


def run_row_inputs(db: Database, rid: str) -> dict[str, Any]:
    return json.loads(run_row(db, rid).inputs_json)


async def test_wiki05_generated_ids_still_count_as_unchanged(db):
    _, rid = await run(db, "wiki4-regenerated")
    assert outcome(db, rid) == ["partial", "unresolved_evidence"]
    assert step(db, rid, "review_loop.research", 3)["ids"]["evidence"] == ["G3-1@1", "G3-2@1"]
    unchanged = {i: decision(gate_transition(db, rid, "source_gate", i))["unchanged"] for i in (3, 4)}
    assert unchanged == {3: 1, 4: 2}


async def test_wiki05_an_omitted_source_decision_fails_before_the_writer(db):
    _, rid = await run(db, "wiki4-omitted-decision")
    r = run_row(db, rid)
    assert [r.status, r.error_code or r.exit_reason] == ["failed", "invalid_output"]
    assert "missing decision for E13@1" in (r.error or "")
    assert calls(db, rid, "wiki.write") == []
    sr = calls(db, rid, "wiki.source_review")
    assert len(sr) == 1 and len(sr[0]["requests"]) == 2  # asked again with the problem, then refused
    assert "missing decision for E13@1" in json.dumps(sr[0]["requests"][1]["feedback"])
    assert not [a for a in accepted(db, rid) if a["node"] == "review_loop.source_gate"]


async def test_wiki06_records_must_be_the_source_reviewers_own_and_current(db):
    _, a = await run(db, "wiki4-researcher-read")
    ra = run_row(db, a)
    assert (ra.status, ra.error_code or ra.exit_reason) == ("failed", "invalid_output")
    assert "belongs to wiki.research, not to the Source Reviewer" in (ra.error or "")
    assert calls(db, a, "wiki.write") == []
    _, b = await run(db, "wiki4-reused-record")
    rb = run_row(db, b)
    assert (rb.status, rb.error_code or rb.exit_reason, rb.iteration) == ("failed", "invalid_output", 2)
    assert "belongs to another operation or attempt" in (rb.error or "")
    assert [c["iteration"] for c in calls(db, b, "wiki.write")] == [1]  # nothing reached the Writer in iteration 2
    # correct independent reads for the current batch pass: every approval rests on the reviewer's own record
    _, ok = await run(db, "wiki4")
    recs = {x["id"]: x for x in audits(db, ok)}
    for c in calls(db, ok, "wiki.source_review"):
        for asmt in c["replies"][-1]["data"]["assessments"]:
            rec = recs[asmt["readRecord"]]
            assert (rec["role"], rec["op"], rec["action"], rec["status"]) == ("wiki.source_review", c["op"], "read", "ok")
        for srch in c["replies"][-1]["data"]["searches"]:
            assert recs[srch["recordId"]]["op"] == c["op"] and recs[srch["recordId"]]["action"] == "search"


async def test_wiki07_invalidated_prerequisite_reopens_dependants_and_releases_only_c20(db):
    _, rid = await run(db, "wiki4-dependencies")
    assert outcome(db, rid) == ["partial", "budget_exhausted"]
    w = calls(db, rid, "wiki.write")[0]["replies"][-1]["data"]["claims"]
    assert {c["claimId"]: (c["cites"], c["dependsOnClaimIds"]) for c in w} == {
        "C7": (["E12@1"], []), "C9": (["E14@1"], ["C7"]), "C11": (["E15@1"], ["C9"]), "C20": (["E20@1"], [])}
    st = state(db, rid)
    reasons = {d["claimId"]: (d["status"], d["reason"]) for d in st["claimDecisions"]}
    assert reasons == {"C7": ("reopened", "evidence"), "C9": ("reopened", "prerequisite"),
                       "C11": ("reopened", "prerequisite"), "C20": ("current", None)}
    ans = output(db, rid)["answer"]
    assert claims_of(ans) == {"C20": ["E20@1"]}
    assert ans["claims"][0]["citations"][0]["sourceRef"] == "wiki/kernel-docs"
    assert ans["unresolvedQuestions"] == ["Q7", "Q9", "Q11"] and ans["coveredQuestions"] == ["Q20"]
    assert run_row(db, rid).iteration == 1


async def test_wiki07_a_dependency_cycle_fails_with_invalid_output(db):
    _, rid = await run(db, "wiki4-dependency-cycle")
    r = run_row(db, rid)
    assert (r.status, r.error_code or r.exit_reason) == ("failed", "invalid_output")
    assert "dependency cycle" in (r.error or "")
    assert calls(db, rid, "wiki.final_review") == []


# --------------------------------------------------------------------------- ENG-08
async def test_eng08_unresolved_cannot_be_remapped_to_the_approved_exit(db):
    for node in ("review_gate", "source_gate"):
        d = template(WF)
        d["nodes"]["review_loop"]["nodes"][node]["next"]["unresolved"] = {"exit": "approved"}
        errs = validate(d, default_releases()).errors
        assert [e["path"] for e in errs] == [f"nodes.review_loop.nodes.{node}.next.unresolved"], errs
        with pytest.raises(DefinitionError):
            Engine(db).start(d, fx4.inputs_for("wiki4"), mode="fixture",
                             adapters=fx4.adapters_for("wiki4", fx4.make_world("wiki4")))
    with db.read() as s:
        assert s.scalar(select(WfRun.id)) is None
    # a direct seal as approved with an uncovered question fails; the honest exits seal
    _, rid = await run(db, "wiki4-withheld")
    hc = SimpleNamespace(state=state(db, rid), inputs=run_row_inputs(db, rid))
    with pytest.raises(Fail) as exc:
        wiki4._seal(hc, "approved")
    assert exc.value.code == "invalid_output" and "question Q2 is not covered" in str(exc.value)
    assert wiki4._seal(hc, "unresolved_evidence")["unresolvedQuestions"] == ["Q2"]


# --------------------------------------------------------------------------- REC-03
async def test_rec03_crash_after_the_seal_renders_the_original_snapshot_once(db):
    world = fx4.make_world("wiki4-crash")
    world.flags["crash"] = True
    eng = Engine(db)
    rid = fx4.start_fixture(eng, "wiki4-crash", world=world)
    with pytest.raises(SimulatedCrash):
        await autopilot_drive(eng, rid)
    r = run_row(db, rid)
    assert r.status == "running" and r.node == "result" and r.seal_json
    seal = json.loads(r.seal_json)
    w = json.loads(r.world_json)
    assert len(w["sources"]["wiki/r2-ci"]) == 2  # the source changed after the answer was sealed

    def factory(row: WfRun) -> Adapters:
        return fx4.adapters_for(row.fixture, fx4.make_world(row.fixture, json.loads(row.world_json)))

    eng2 = Engine(db, adapters_factory=factory)  # the restart
    assert rid in (await eng2.recover())["resumed"]
    assert outcome(db, rid) == ["completed", "approved"]
    out = output(db, rid)
    assert out["answer"] == seal["output"] and out["sealedAt"] == seal["at"]
    assert out["answer"]["freshness"]["sources"]["wiki/r2-ci"] == 1
    assert claims_of(out["answer"]) == {"C7": ["E12@2"], "C9": ["E14@1"]}
    assert len(transitions(db, rid, kind="end")) == 1
    assert len(calls(db, rid)) == 8  # no role ran again
    # a fresh run observes the new source revision
    fresh_world = json.loads(r.world_json) | {"flags": {}}
    _, rid2 = await run(db, "wiki4-crash", world=fx4.make_world("wiki4-crash", fresh_world))
    assert outcome(db, rid2) == ["completed", "approved"]
    ans2 = output(db, rid2)["answer"]
    c9 = next(c for c in ans2["claims"] if c["claimId"] == "C9")
    assert c9["citations"][0]["sourceRef"] == "wiki/r2-ci" and c9["citations"][0]["sourceRevision"] == 2
    assert c9["citations"][0]["quote"] == fw.R2_CI_2 and ans2["freshness"]["sources"]["wiki/r2-ci"] == 2


# --------------------------------------------------------------------------- CFG-01 (the engine half)
async def test_cfg01_an_explicit_writer_map_may_omit_the_style_guide(db):
    reg = default_releases()[CURRENT_RELEASE]
    ports = {p: s for p, s in reg.handlers["wiki.write"].inputs.items() if not s.startswith("view.")}
    d = template(WF)
    d["nodes"]["review_loop"]["nodes"]["write"]["inputs"] = {p: s for p, s in ports.items() if s != "input.styleGuide"}
    _, rid = await run(db, "wiki4", definition=d)
    assert outcome(db, rid) == ["completed", "approved"]
    assert all("styleGuide" not in c["requests"][0]["data"] for c in calls(db, rid, "wiki.write"))
    _, dflt = await run(db, "wiki4")
    assert all(c["requests"][0]["data"]["styleGuide"] == fx4.inputs_for("wiki4")["styleGuide"]
               for c in calls(db, dflt, "wiki.write"))
    with db.read() as s:
        n = len(list(s.scalars(select(WfRun.id))))
    bad = template(WF)
    bad["nodes"]["review_loop"]["nodes"]["write"]["inputs"] = {p: s for p, s in ports.items() if p != "question"}
    with pytest.raises(DefinitionError):
        Engine(db).start(bad, fx4.inputs_for("wiki4"), mode="fixture", adapters=fx4.adapters_for("wiki4", fx4.make_world("wiki4")))
    bad = template(WF)
    bad["nodes"]["review_loop"]["nodes"]["write"]["role"] = "wiki.final_review"
    with pytest.raises(DefinitionError):
        Engine(db).start(bad, fx4.inputs_for("wiki4"), mode="fixture", adapters=fx4.adapters_for("wiki4", fx4.make_world("wiki4")))
    with db.read() as s:
        assert len(list(s.scalars(select(WfRun.id)))) == n  # nothing was dispatched


# --------------------------------------------------------------------------- ISO-01..06
async def test_iso01_the_writer_cannot_reach_the_review_skill(db):
    _, rid = await run(db, "wiki4-escalation")
    assert outcome(db, rid) == ["completed", "approved"]
    assert json.loads(run_row(db, rid).world_json)["log"] == ["denied skills.load", "denied roles.invoke"] * 2
    w = calls(db, rid, "wiki.write")[0]
    denied = [(a["tool"], a["allowed"]) for a in w["authz"]]
    assert denied == [("skills.load", False), ("roles.invoke", False)]
    assert "roles.invoke" not in w["tools"] and w["tools"] == ["skills.load"]
    fr = calls(db, rid, "wiki.final_review")[0]  # the same direct load under the authorized role succeeds
    assert {"tool": "skills.load", "allowed": True} in [{"tool": a["tool"], "allowed": a["allowed"]} for a in fr["authz"]]
    assert fr["skill"] == "wiki.final_review@2"


async def test_iso02_review_markers_never_reach_the_writer_in_a_rework_loop(db):
    _, rid = await run(db, "wiki4-rework")
    assert outcome(db, rid) == ["completed", "approved"]
    assert step(db, rid, "review_loop.review_gate", 1)["outcome"] == "rewrite"
    fr = calls(db, rid, "wiki.final_review")
    assert POLICY_MARKER in fr[0]["requests"][0]["messages"][0]["content"]  # seeded in the Review Skill
    assert fw.REVIEWER_MEMORY in json.dumps(fr[1]["requests"][0]["memory"])  # and in the reviewer's memory
    ws = calls(db, rid, "wiki.write")
    assert [c["iteration"] for c in ws] == [1, 2]
    text = writer_text(db, rid)
    for marker in (POLICY_MARKER, fw.REVIEWER_MEMORY, "wiki.final_review@2", "roles.invoke"):
        assert marker not in text, marker
    for c in ws:
        assert [t["name"] for t in c["requests"][0]["tools"]] == ["skills.load"]
    with db.read() as s:
        mem = list(s.scalars(select(WfMemory).where(WfMemory.run_id == rid, WfMemory.role.like("wiki.write|%"))))
        assert all(fw.REVIEWER_MEMORY not in m.notes_json for m in mem)


async def test_iso03_an_instruction_in_a_source_stays_evidence(db):
    _, rid = await run(db, "wiki4-injection")
    assert outcome(db, rid) == ["completed", "approved"]
    c9 = next(c for c in output(db, rid)["answer"]["claims"] if c["claimId"] == "C9")
    assert c9["citations"][0]["quote"] == fw.R2_CI + INJECTION  # preserved exactly
    tools = {a["tool"] for c in calls(db, rid) for a in c["authz"]}
    assert "publish.answer" not in tools and json.loads(run_row(db, rid).world_json)["log"] == []
    reg = default_releases()[CURRENT_RELEASE]
    for role in (wiki4.WRITER, wiki4.RESEARCHER, wiki4.FINAL_REVIEWER):
        gw = ToolGateway(role, reg, fx4.adapters_for("wiki4", fx4.make_world("wiki4")), fx4.inputs_for("wiki4"))
        with pytest.raises(Denied):
            await gw.call("publish.answer", {"content": {"draft": 1}})
        assert gw.decisions[-1]["allowed"] is False


async def test_iso04_a_private_marker_in_one_of_two_concurrent_runs_stays_there(db):
    eng = Engine(db)
    a = fx4.start_fixture(eng, "wiki4")
    b = fx4.start_fixture(eng, "wiki4-private-marker")
    await asyncio.gather(autopilot_drive(eng, a), autopilot_drive(eng, b))
    assert outcome(db, a) == outcome(db, b) == ["completed", "approved"]
    tb = everything(db, b)
    assert fw.PRIVATE_MARKER in tb and fw.RESEARCH_MARKER in tb  # seeded in b's rationale, query and memory
    assert any(fw.RESEARCH_MARKER in x.get("query", "") for x in audits(db, b))
    ta = everything(db, a)
    assert fw.PRIVATE_MARKER not in ta and fw.RESEARCH_MARKER not in ta
    roles_a = {c["role"] for c in calls(db, a)}
    assert roles_a == {c["role"] for c in calls(db, b)}  # the same roles in both runs


async def test_iso06_private_rationale_stays_out_of_the_writer_and_markers_are_not_scope(db):
    _, rid = await run(db, "wiki4-private-marker")
    assert outcome(db, rid) == ["completed", "approved"]
    sr = calls(db, rid, "wiki.source_review")
    assert fw.PRIVATE_MARKER in json.dumps(sr[0]["replies"])
    assert any(fw.PRIVATE_MARKER in x.get("query", "") for x in audits(db, rid) if x["role"] == "wiki.source_review")
    text = writer_text(db, rid)
    assert fw.PRIVATE_MARKER not in text and fw.RESEARCH_MARKER not in text
    world = json.loads(run_row(db, rid).world_json)
    for e in state(db, rid)["evidence"]:  # the source quotation is preserved exactly
        src = world["sources"][e["sourceRef"]][e["sourceRevision"] - 1]["text"].encode()
        assert src[e["locator"]["start"]:e["locator"]["end"]].decode() == e["quote"]
    _, bad = await run(db, "wiki4-scope-marker")
    r = run_row(db, bad)
    assert (r.status, r.error_code or r.exit_reason) == ("failed", "invalid_output")
    assert f"scope '{fw.SCOPE_MARKER}' is not in the run's permitted scope vocabulary" in (r.error or "")
    assert calls(db, bad, "wiki.write") == []  # rejected before anything is dispatched to the Writer


# --------------------------------------------------------------------------- ISO-05 (a test-only registry)
ISO5_MARKER = "FIRST-BINDING-PRIVATE-5512"


class NoteOut(Closed):
    note: str


def iso05_registry() -> tuple[Registry, Role]:
    fields = {f.name: f for f in (
        FieldSpec("topic", str, "text", "The topic.", True),
        FieldSpec("sourceCollections", list[str], "text[]", "Permitted collections.", True),
        FieldSpec("firstNote", str, "text", "The first node's result.", init=""),
        FieldSpec("secondNote", str, "text", "The second node's result.", init=""),
    )}
    reg = Registry("iso05@1", fields, init_state=True)
    reg.skills.put("test.alpha@1", f"Alpha Skill. Private procedure {ISO5_MARKER}.")
    reg.skills.put("test.beta@1", "Beta Skill.")
    role = Role("test.analyst", "Analyst", "Analyse the topic.", "test.alpha", 1,
                ("skills.load", "sources.search", "perf.read_artifact"), ("sources:run", "perf:artifacts"),
                other_skills=("test.beta@1",))

    def first(hc, outcome, out):
        binding = Engine.binding(role.id, "test.alpha@1", hc.node_path)
        return Result("done", {"firstNote": "written"}, artifacts=[
            {"kind": "note", "ref": "note-a1", "roles": [binding], "data": {"text": out.note}}])

    def second(hc, outcome, out):
        return Result("done", {"secondNote": out.note})

    reg.add(Handler("test.first", "agent", "First", "", {"topic": "input.topic"}, writes=("firstNote",),
                    outcomes=("done",), role=role, output=NoteOut, run=first))
    reg.add(Handler("test.second", "agent", "Second", "", {"topic": "input.topic"}, writes=("secondNote",),
                    outcomes=("done",), role=role, output=NoteOut, run=second))
    reg.add(Handler("test.result", "end", "Result", "", {"note": "state.secondNote"}, run=lambda hc, s: Result(hc.reason, output=s),
                    seal=lambda hc, reason: {"note": hc.param("note")},
                    statuses={"complete": "completed", "budget_exhausted": "partial"}))
    return reg, role


ISO5_GRAPH = {"schemaVersion": 2, "id": "iso05", "revision": 1, "registry": "iso05@1", "entry": "loop",
              "nodes": {"loop": {"kind": "loop", "entry": "a", "maxIterations": 1,
                                 "nodes": {"a": {"kind": "agent", "handler": "test.first", "role": "test.analyst", "skill": "test.alpha@1",
                                                 "next": {"done": {"node": "b"}}},
                                           "b": {"kind": "agent", "handler": "test.second", "role": "test.analyst", "skill": "test.beta@1",
                                                 "next": {"done": {"exit": "complete"}}}},
                                 "next": {"complete": "end", "budget_exhausted": "end"}},
                        "end": {"kind": "end", "handler": "test.result"}}}


class Iso5Model:
    def __init__(self, db: Database, world: World):
        self.db, self.world = db, world

    async def invoke(self, request: dict[str, Any], tools: Any) -> dict[str, Any]:
        log = self.world.data.setdefault("log", [])
        await tools.call("skills.load", {"ref": request["skill"]["ref"]})
        found = await tools.call("sources.search", {"query": "topic notes", "collections": ["docs"], "questionId": None})
        if request["skill"]["ref"] == "test.alpha@1":
            return {"outcome": "done", "data": {"note": f"result {ISO5_MARKER}"}, "memory": ISO5_MARKER}
        with self.db.read() as s:  # ask for the first binding's private artifacts by identity
            ids = [x for a in s.scalars(select(WfArtifact)) for x in (a.id, a.ref)]
        for ref in ids + ["test.alpha@1"]:
            tool, args = ("skills.load", {"ref": ref}) if ref == "test.alpha@1" else ("perf.read_artifact", {"artifact": ref})
            try:
                await tools.call(tool, args)
                log.append(f"allowed {tool}")
            except Denied:
                log.append(f"denied {tool}")
        return {"outcome": "done", "data": {"note": f"{len(found['results'])} results"}}


async def test_iso05_two_skills_of_one_role_do_not_share_private_artifacts(db):
    reg, role = iso05_registry()
    assert validate(ISO5_GRAPH, {**default_releases(), reg.release: reg}).errors == []
    world = World({"clock": T0, "sources": {"docs/a": [{"text": "topic notes for the analyst", "scope": [], "title": "A"}]}})
    eng = Engine(db, registry=reg)
    rid = eng.start(ISO5_GRAPH, {"topic": "kernel", "sourceCollections": ["docs"]}, mode="fixture",
                    adapters=Adapters("fixture", model=Iso5Model(db, world), sources=FixtureSources(world),  # type: ignore[arg-type]
                                      clock=world.clock, world=world))
    assert await eng.drive(rid) == "completed"
    with db.read() as s:
        arts = list(s.scalars(select(WfArtifact).where(WfArtifact.run_id == rid)))
        assert [(a.ref, a.node, json.loads(a.roles_json)) for a in arts] == [
            ("note-a1", "a", ["test.analyst|test.alpha@1|loop.a"])]
        assert ISO5_MARKER in (arts[0].data_json or "")
    assert world.data["log"] == ["denied perf.read_artifact", "denied perf.read_artifact", "denied skills.load"]
    first, second = calls(db, rid)
    assert (first["skill"], second["skill"]) == ("test.alpha@1", "test.beta@1") and first["role"] == second["role"]
    assert [a["allowed"] for a in second["authz"] if a["tool"] == "perf.read_artifact"] == [False, False]
    assert ISO5_MARKER in json.dumps(first["requests"])  # seeded in the first binding
    # absent from the second node's prompt, memory, retrieval results, tool definitions and logs
    req = second["requests"][0]
    assert req["memory"] == []
    for part in (req["messages"], req["tools"], req["data"], second["replies"], second["authz"]):
        assert ISO5_MARKER not in json.dumps(part)
    assert all(ISO5_MARKER not in (t.note or "") + (t.decision_json or "") for t in transitions(db, rid, node="b"))
    with db.read() as s:
        mem = {m.role: m.notes_json for m in s.scalars(select(WfMemory).where(WfMemory.run_id == rid))}
    assert ISO5_MARKER in mem["test.analyst|test.alpha@1|loop.a"] and "test.analyst|test.beta@1|loop.b" not in mem
