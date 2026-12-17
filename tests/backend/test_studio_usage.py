"""Agent Studio usage (MS1 T01; V13 USG-01..06, USG-09) on real runs of the reused engine.

A test capability pack (installed from a temporary catalog directory, like any pack) supplies two local providers:
`provider.metered@1` delivers exactly the usage reports its pinned Skill declares (front matter `reports`), and
`provider.opaque@1` is one opaque host invocation (`usageScope: host`) with a matching visible-text tokenizer. The
oracles are the V13 usage fixture's (`fixtures/usage.json`, `tools/check_usage.py`)."""
import json
from pathlib import Path

import pytest
import yaml

from backend.app.errors import ApiError
from backend.app.studio import impls, runs, service, usage
from backend.app.studio.impls.core import ExpressionProvider

from studio_support import LOCAL_CAPS, TAKE_IFACE, TAKE_SKILL, Studio, agent_node

FIXTURE = [  # V13 fixtures/usage.json: (case, scope, calls, expected)
    ("opaque", "host", [None], [None, None, None, None]),
    ("mixed", "request", [1000, 1000, 1500, 1500, 1000, 2000, None, None, None, None], [8000, 6, 10, None]),
    ("retry", "request", [None, 42], [42, 1, 2, None]),
    ("explicit zero", "request", [0], [0, 1, 1, 0]),
    ("missing", "request", [None], [None, 0, 1, None]),
    ("complete", "request", [10, 20], [30, 2, 2, 30]),
]
PACK = {"types": {}, "descriptors": [
    {"ref": "provider.metered@1", "kind": "provider", "impl": "test.metered", "effect": "none",
     "label": "Metered test provider", "capabilities": LOCAL_CAPS,
     "settings": {"transientFailures": "Integer"}},
    {"ref": "provider.opaque@1", "kind": "provider", "impl": "test.opaque", "effect": "none",
     "label": "Opaque test provider", "capabilities": LOCAL_CAPS, "usageScope": "host",
     "tokenizer": "utf8-bytes-4@1", "settings": {}},
]}


class Metered(ExpressionProvider):
    reports = ("input_tokens",)

    def answer(self, meta, data, settings):
        self.meta = meta
        return super().answer(meta, data, settings)

    def usage(self, request, reply):
        given = [dict(o, unit="token") for o in self.meta.get("reports") or []]
        named = {o["metric"] for o in given}
        return given + [{"metric": m, "report": "absent", "value": None, "unit": "token"}
                        for m in self.reports if m not in named]


class Opaque:
    """One opaque host invocation: it answers like the expression provider and exposes no usage at all."""
    reports = ()
    answer, bind, evaluate = ExpressionProvider.answer, ExpressionProvider.bind, ExpressionProvider.evaluate


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setitem(impls.PROVIDERS, "test.metered", Metered)
    monkeypatch.setitem(impls.PROVIDERS, "test.opaque", Opaque)
    cat = tmp_path / "catalog"
    cat.mkdir()
    (cat / "metering.json").write_text(json.dumps(PACK))
    s = Studio()
    monkeypatch.setattr(service, "CATALOG_DIR", cat)
    s.w(service.install_packs, s.actor, ["metering"])
    s.new_project("Blank")
    yield s
    s.close()


def skill_with(reports):
    head, body = TAKE_SKILL.split("---\n")[1], TAKE_SKILL.split("---\n", 2)[2]
    meta = yaml.safe_load(head)
    if reports is not None:
        meta["reports"] = reports
    return "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n" + body


def agent(st, name, reports=None, provider="provider.metered@1", settings=None):
    sk = st.skill(name + " skill", skill_with(reports))
    mo = st.model(name + " model", settings or {}, provider=provider)
    return st.component("agent", name, {"interface": TAKE_IFACE, "instructions": f"You are {name}.",
                                        "model": mo["revision"], "skill": sk["revision"], "tools": [],
                                        "policy": None})["revision"]


def chain(agents):
    """Agent sites N1..Nk in sequence, each taking `width` from what the previous left."""
    data = {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
            "o_left": {"type": "Integer"}, "o_taken": {"type": "Integer"}}
    nodes = {}
    prev = "count"
    for i, rev in enumerate(agents, 1):
        data[f"l{i}"], data[f"t{i}"] = {"type": "Integer"}, {"type": "Integer"}
        nxt = f"N{i + 1}" if i < len(agents) else "End"
        nodes[f"N{i}"] = agent_node(rev, {"remaining": prev, "width": "small"}, {"left": f"l{i}", "taken": f"t{i}"},
                                    {"done": {"node": nxt}})
        prev = f"l{i}"
    k = len(agents)
    nodes["End"] = {"kind": "end", "handler": "core.pair-end@1", "in": {"left": f"l{k}", "taken": f"t{k}"},
                    "out": {"left": "o_left", "taken": "o_taken"}}
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "N1", "returns": ["completed"], "data": data,
            "nodes": nodes}


def run_chain(st, agents, name="Chain", count=20, small=1):
    wf = st.freeze(st.draft("workflow", name, chain(agents)))
    rid = st.launch(wf["revision"], {"count": st.input("count", "Integer", count),
                                     "small": st.input("small", "Integer", small)})
    assert st.run(rid)["status"] == "completed"
    return rid


def final(v, rid="f"):
    return {"metric": "input_tokens", "report": "final", "value": v, "reportId": rid}


def four(p):
    return [p["subtotal"], p["covered"], p["eligible"], p["total"]]


def test_usage_reference_calculation_matches_the_six_fixture_cases():
    for _case, scope, calls, expected in FIXTURE:
        assert usage.calculate(scope, calls) == expected
    for bad in ([True], [-1], [1.5]):
        with pytest.raises(ValueError):
            usage.calculate("request", bad)


def test_usg01_an_opaque_provider_leaves_tokens_and_request_count_unknown(st):
    rid = run_chain(st, [agent(st, "Opaque", provider="provider.opaque@1")], count=11, small=2)
    u = runs.usage(st.host, st.actor, rid)
    for m in ("input_tokens", "output_tokens"):
        assert four(u["metrics"][m]["projection"]) == [None, None, None, None]
        assert u["metrics"][m]["projection"]["scope"] == "host"
        assert u["metrics"][m]["total"] is None and not u["metrics"][m]["complete"]
    # the internal request count is unknown; the host call, its duration and the output stay available
    assert u["requests"] == {"hostCalls": 1, "opaqueCalls": 1, "providerRequests": None}
    [att] = u["attempts"]
    assert att["state"] == "succeeded" and type(att["durationMs"]) is int and att["durationMs"] >= 0
    assert st.outputs(rid) == {"left": 9, "taken": 2}


def test_usg02_six_of_ten_report_8000_and_the_full_total_stays_unknown(st):
    by = {v: agent(st, f"T{v}", [final(v)] if v is not None else None) for v in (1000, 1500, 2000, None)}
    calls = FIXTURE[1][2]
    rid = run_chain(st, [by[v] for v in calls])
    m = runs.usage(st.host, st.actor, rid)["metrics"]["input_tokens"]
    assert four(m["projection"]) == [8000, 6, 10, None]
    assert m["coverage"] == "6/10" and m["total"] == 8000 and not m["complete"]
    assert len(m["missing"]) == 4 and {x["reason"] for x in m["missing"]} == {"absent"}
    assert "estimate" not in m  # no extrapolation: this provider names no tokenizer
    one = run_chain(st, [by[None]], name="One missing")
    assert four(runs.usage(st.host, st.actor, one)["metrics"]["input_tokens"]["projection"]) == [None, 0, 1, None]


def test_usg03_a_visible_estimate_names_its_tokenizer_and_omissions_and_keeps_no_text(st):
    before = st.r(lambda db: db.execute("SELECT count(*) FROM local_artifact").fetchone()[0])
    rid = run_chain(st, [agent(st, "Opaque", provider="provider.opaque@1")], count=11, small=2)
    m = runs.usage(st.host, st.actor, rid)["metrics"]
    request, reply = {"remaining": 11, "width": 2}, {"left": 9, "taken": 2}

    def by4(obj):  # the oracle: one token per four bytes of canonical JSON
        return (len(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()) + 3) // 4
    assert (m["input_tokens"]["estimate"]["value"], m["output_tokens"]["estimate"]["value"]) == (by4(request), by4(reply))
    est = m["input_tokens"]["estimate"]
    assert est["tokenizer"] == ["utf8-bytes-4@1"] and est["method"] == "visible-text"
    assert est["covers"] == ["request data", "reply data"]
    assert est["omits"] == ["instructions", "skill text", "tool calls and results", "provider-internal requests"]
    # the provider total stays unknown: the estimate is outside every reported figure
    assert four(m["input_tokens"]["projection"]) == [None, None, None, None] and m["input_tokens"]["total"] is None
    # metering kept counts only: its rows hold an integer and labels, and no copy of the request was stored
    rows = st.r(lambda db: [dict(r) for r in db.execute("SELECT * FROM usage_observation WHERE run_id=?", (rid,))])
    assert {(r["metric"], r["source"], r["report_id"]) for r in rows} == {
        ("input_tokens", "estimate:utf8-bytes-4@1", "estimate"), ("output_tokens", "estimate:utf8-bytes-4@1", "estimate")}
    assert all(type(r["value"]) is int for r in rows)
    # (the only new host record is the attempt's isolation record, which keeps digests and the tool manifest)
    added = st.r(lambda db: [(r[0], json.loads(r[1])) for r in db.execute(
        "SELECT kind, body FROM local_artifact ORDER BY seq").fetchall()[before:]])
    assert [k for k, _ in added] == ["assembled"]
    assert not {"messages", "data"} & set(added[0][1]) and "remaining" not in json.dumps(added[0][1])


def test_usg04_cumulative_10_25_then_final_30_twice_counts_30_once(st):
    reps = [{"metric": "input_tokens", "report": "cumulative", "value": 10, "reportId": "c1"},
            {"metric": "input_tokens", "report": "cumulative", "value": 25, "reportId": "c2"},
            final(30), final(30)]
    rid = run_chain(st, [agent(st, "Cumulative", reps)])
    m = runs.usage(st.host, st.actor, rid)["metrics"]["input_tokens"]
    assert four(m["projection"]) == [30, 1, 1, 30]
    rows = st.r(lambda db: db.execute("SELECT report, value FROM usage_observation WHERE run_id=? AND metric="
                                      "'input_tokens' ORDER BY recorded_seq, report_id", (rid,)).fetchall())
    assert sorted(tuple(r) for r in rows) == [("cumulative", 10), ("cumulative", 25), ("final", 30)]
    # the final report delivered again after a restart is admitted once
    st.restart()
    aid, src = st.r(lambda db: tuple(db.execute("SELECT attempt_id, provider FROM dispatch_record WHERE run_id=?",
                                                (rid,)).fetchone()))
    assert st.w(usage.record, aid, rid, src, 10**6, [dict(final(30), unit="token")]) == 0
    assert four(runs.usage(st.host, st.actor, rid)["metrics"]["input_tokens"]["projection"]) == [30, 1, 1, 30]
    # two distinct final requests of 10 and 20 also total 30, with two covered requests
    two = run_chain(st, [agent(st, "Ten", [final(10)]), agent(st, "Twenty", [final(20)])], name="Two")
    assert four(runs.usage(st.host, st.actor, two)["metrics"]["input_tokens"]["projection"]) == [30, 2, 2, 30]


def test_usg05_a_failed_attempt_without_usage_then_a_retry_reporting_42(st):
    rid = run_chain(st, [agent(st, "Flaky", [final(42)], settings={"transientFailures": 1})])
    u = runs.usage(st.host, st.actor, rid)
    assert [(a["attemptNo"], a["state"]) for a in u["attempts"]] == [(1, "transient"), (2, "succeeded")]
    assert len({a["op"] for a in u["attempts"]}) == 1  # one logical operation
    m = u["metrics"]["input_tokens"]
    assert four(m["projection"]) == [42, 1, 2, None]
    assert [(x["attemptNo"], x["state"], x["reason"]) for x in m["missing"]] == [(1, "transient", "absent")]


def test_usg06_explicit_zero_missing_and_overlapping_subsets(st):
    zero = run_chain(st, [agent(st, "Zero", [final(0)])], name="Zero")
    assert four(runs.usage(st.host, st.actor, zero)["metrics"]["input_tokens"]["projection"]) == [0, 1, 1, 0]
    gone = run_chain(st, [agent(st, "Gone", [])], name="Gone")
    m = runs.usage(st.host, st.actor, gone)["metrics"]["input_tokens"]
    assert four(m["projection"]) == [None, 0, 1, None] and m["total"] is None
    subs = [final(100), {"metric": "cached_input_tokens", "report": "final", "value": 60, "reportId": "k"},
            {"metric": "output_tokens", "report": "final", "value": 50, "reportId": "o"},
            {"metric": "reasoning_tokens", "report": "final", "value": 30, "reportId": "z"}]
    rid = run_chain(st, [agent(st, "Subsets", subs)], name="Subsets")
    m = runs.usage(st.host, st.actor, rid)["metrics"]
    assert {k: four(v["projection"]) for k, v in m.items()} == {
        "input_tokens": [100, 1, 1, 100], "cached_input_tokens": [60, 1, 1, 60],
        "output_tokens": [50, 1, 1, 50], "reasoning_tokens": [30, 1, 1, 30]}
    assert (m["cached_input_tokens"]["subsetOf"], m["reasoning_tokens"]["subsetOf"]) == ("input_tokens", "output_tokens")
    assert "subsetOf" not in m["input_tokens"] and "subsetOf" not in m["output_tokens"]


class Broken(Metered):
    def answer(self, meta, data, settings):
        raise ValueError("a provider bug")


def failed_chain(st, agents, name):
    wf = st.freeze(st.draft("workflow", name, chain(agents)))
    rid = st.launch(wf["revision"], {"count": st.input("count", "Integer", 20), "small": st.input("small", "Integer", 1)})
    assert st.run(rid)["status"] == "failed", st.run(rid)
    return rid


def test_an_unexpected_provider_error_is_a_failed_attempt_with_its_error_class(st, monkeypatch):
    """Regression: an exception other than a rejection, a transient failure or a denial left the attempt recorded as
    `succeeded`. It is a failed (`permanent`) attempt naming the exception's class, with no usage."""
    rev = agent(st, "Broken", [final(5)])
    monkeypatch.setitem(impls.PROVIDERS, "test.metered", Broken)
    rid = failed_chain(st, [rev], "Broken")
    u = runs.usage(st.host, st.actor, rid)
    assert {(a["state"], a["error"]) for a in u["attempts"]} == {("permanent", "unexpected_error: ValueError")}
    assert u["metrics"]["input_tokens"]["projection"]["covered"] == 0


def test_an_attempt_that_never_reached_a_provider_has_no_dispatch_record(st, monkeypatch):
    """Regression: an attempt refused or failed before dispatch (no registered implementation, an access denial
    before the call) wrote a dispatch record, so usage counted a request no provider saw."""
    from backend.app.studio import access
    from backend.app.workflows.isolation import Denied

    rev = agent(st, "Unseen", [final(5)])
    records = lambda: st.r(lambda db: db.execute("SELECT count(*) FROM dispatch_record").fetchone()[0])  # noqa: E731
    before = records()
    monkeypatch.delitem(impls.PROVIDERS, "test.metered")  # provider_unavailable
    gone = failed_chain(st, [rev], "Unavailable")
    assert "provider_unavailable" in json.dumps(st.run(gone))
    monkeypatch.setitem(impls.PROVIDERS, "test.metered", Metered)

    def deny(*_a, **_k):
        raise Denied("refused before the call")
    monkeypatch.setattr(access, "check_dispatch", deny)  # a pre-dispatch denial
    denied = failed_chain(st, [rev], "Denied")
    assert "access_denied" in json.dumps(st.run(denied))
    assert records() == before
    for rid in (gone, denied):
        u = runs.usage(st.host, st.actor, rid)
        assert u["attempts"] == [] and u["requests"]["hostCalls"] == 0 and u["metrics"] == {}


def test_usg09_an_unenforceable_token_ceiling_is_refused_before_dispatch(st):
    wf = st.freeze(st.draft("workflow", "Chain", chain([agent(st, "Plain", [final(5)])])))
    ins = {"count": st.input("count", "Integer", 5), "small": st.input("small", "Integer", 1)}
    count = lambda: st.r(lambda db: (db.execute("SELECT count(*) FROM dispatch_record").fetchone()[0],  # noqa: E731
                                     db.execute("SELECT count(*) FROM run_meta").fetchone()[0]))
    before = count()
    with pytest.raises(ApiError) as e:
        st.launch(wf["revision"], ins, limits={"tokens": {"max": 1000, "strict": True}})
    assert (e.value.status, e.value.code, e.value.location) == (422, "unenforceable_limit", "limits.tokens")
    [diag] = e.value.details["diagnostics"]
    assert diag["providers"] == ["provider.metered@1"]
    # the selectable alternatives are exactly the engine's attempt bounds; no time bound is offered
    assert [(a["field"], a["unit"], a["min"], a["max"], a.get("default"), a["enforcedBy"])
            for a in diag["alternatives"]] == [("budget", "activation", 1, service.MAX_BUDGET, None, "engine"),
                                               ("retries", "retry", 0, service.MAX_RETRIES, 2, "engine")]
    assert diag["timeBound"] is None
    assert count() == before  # zero dispatches, no run reserved
    with pytest.raises(ApiError) as e:
        st.launch(wf["revision"], ins, retries=service.MAX_RETRIES + 1)
    assert (e.value.status, e.value.location) == (400, "retries") and count() == before  # like an invalid budget
    # each offered bound, selected explicitly, is enforced: the activation budget ...
    rid = st.launch(wf["revision"], ins, budget=1)
    assert (st.run(rid)["status"], st.run(rid)["exitReason"]) == ("blocked", "root_budget_exhausted")
    assert runs.usage(st.host, st.actor, rid)["budget"]["activations"] == {"limit": 1, "used": 1}
    # ... and the retry limit: two transient failures exhaust retries=1 after two attempts; retries=2 succeeds
    flaky = st.freeze(st.draft("workflow", "Flaky chain", chain([agent(st, "Flaky", [final(5)],
                                                                       settings={"transientFailures": 2})])))
    for n, status, reason, attempts in ((1, "failed", "retry_exhausted", ["transient", "transient"]),
                                        (2, "completed", None, ["transient", "transient", "succeeded"])):
        rid = st.launch(flaky["revision"], ins, retries=n)
        r = st.run(rid)
        assert (r["status"], r["exitReason"], r["retries"]) == (status, reason, n)
        assert [a["state"] for a in runs.usage(st.host, st.actor, rid)["attempts"]] == attempts


# ---------------------------------------------------------------- providers and packs (NATIVE/PROVIDERS, task B01)
def test_native_providers_descriptors_only_unimplemented_cannot_run_no_seeded_roles_and_writes_isolated(
        st, tmp_path, monkeypatch):
    shipped = sorted(Path(service.__file__).parent.joinpath("catalog").glob("*.json"))
    assert [p.stem for p in shipped] == ["core", "intake", "kbench", "perf", "perftask", "profile", "wiki", "wikitask"]
    for p in shipped:  # a pack is typed interfaces and their implementations' names: no graph, role or wiring
        data = json.loads(p.read_text())
        assert set(data) <= {"pack", "note", "types", "descriptors"}
        assert {d["kind"] for d in data["descriptors"]} <= {"task", "end", "wait", "provider", "tool"}
        assert all(d.get("sink") == "isolated" for d in data["descriptors"] if d["effect"] == "write")
        assert not [d for d in data["descriptors"] if {"nodes", "graph", "agent", "skill", "model"} & set(d)]
    temp = service.CATALOG_DIR
    monkeypatch.setattr(service, "CATALOG_DIR", shipped[0].parent)
    fresh = Studio()
    try:
        fresh.w(service.install_packs, fresh.actor, ["wiki"])
        fresh.new_project("Fresh")
        assert fresh.r(lambda db: db.execute("SELECT count(*) FROM definition").fetchone()[0]) == 0
        # an installed interface is immutable in the store itself
        with pytest.raises(Exception, match="descriptor interface is frozen"):
            fresh.w(lambda db: db.execute("UPDATE capability SET descriptor='{}' WHERE ref='wiki.open@1'"))
    finally:
        fresh.close()
        monkeypatch.setattr(service, "CATALOG_DIR", temp)

    # a pack naming an implementation this build does not register, or an external write, is refused whole
    def refused(desc, why):
        before = st.r(lambda db: db.execute("SELECT count(*) FROM capability").fetchone()[0])
        (service.CATALOG_DIR / "broken.json").write_text(json.dumps({"types": {}, "descriptors": [
            {"ref": "provider.fine@1", "kind": "provider", "impl": "test.metered", "effect": "none", "label": "Fine",
             "capabilities": LOCAL_CAPS, "settings": {}}, desc]}))
        with pytest.raises(ValueError, match=why):
            st.w(service.install_packs, st.actor, ["broken"])
        assert st.r(lambda db: db.execute("SELECT count(*) FROM capability").fetchone()[0]) == before
        assert "broken" not in [p["pack"] for p in st.r(service.installed_packs)]
    refused({"ref": "task.ghost@1", "kind": "task", "impl": "test.ghost", "effect": "none", "label": "Ghost",
             "inputs": {}, "outputs": {}, "outcomes": {"done": []}}, "no registered implementation 'test.ghost'")
    refused({"ref": "task.post@1", "kind": "task", "impl": "core.record", "effect": "write", "label": "Post",
             "inputs": {"subject": "Text"}, "outputs": {"receipt": "Text"}, "outcomes": {"done": ["receipt"]}},
            "writes only to the isolated sink")

    # an installed provider whose implementation is gone cannot run: the call fails before any answer
    rev = agent(st, "Orphan")
    monkeypatch.delitem(impls.PROVIDERS, "test.metered")
    wf = st.freeze(st.draft("workflow", "Orphan run", chain([rev])))
    rid = st.launch(wf["revision"], {"count": st.input("count", "Integer", 5), "small": st.input("small", "Integer", 1)})
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "provider_unavailable")
    # no provider saw a request, so the attempt ledger has no record of it
    assert st.r(lambda db: db.execute("SELECT count(*) FROM dispatch_record WHERE run_id=?", (rid,)).fetchone()[0]) == 0
    assert st.outputs(rid).get("o_left") is None
