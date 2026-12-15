"""A Model is more than an adapter (handoff Component_Editors.md §1 Model · K01): every provider descriptor declares
its capabilities (model identifiers, modalities, structured output, tool support, limits, connection use); a Model
pins its model identifier, modalities, options, limits and connection beside the adapter's settings; an option the
adapter does not declare is refused at its field (no freeze, no isolated call); the revision pins the fields and the
runtime honours the output and time limits on each provider call; an Agent that binds Tools to a Model without tool
support is refused at the binding; and the isolated test shows declared and observed capabilities apart."""

import copy
import datetime as dt
import inspect
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import editors, host as hostmod, impls, modelspec, release, service
from backend.app.studio.impls.core import ExpressionProvider

from studio_support import LOCAL_CAPS, TAKE_IFACE, TAKE_SKILL, Studio, s1_graph

PLAIN_CAPS = {"models": ["plain-a", "plain-b"], "modalities": {"input": ["text"], "output": ["text"]},
              "structuredOutput": False, "toolSupport": False, "limits": {"outputTokens": 64, "timeMs": 5000},
              "connection": "optional"}
PACK = {"types": {}, "descriptors": [
    {"ref": "provider.plain@1", "kind": "provider", "impl": "test.plain", "effect": "none", "label": "Plain test provider",
     "capabilities": PLAIN_CAPS, "settings": {}},
    {"ref": "provider.slow@1", "kind": "provider", "impl": "test.slow", "effect": "none", "label": "Slow test provider",
     "capabilities": LOCAL_CAPS, "settings": {}},
    {"ref": "provider.linked@1", "kind": "provider", "impl": "test.plain", "effect": "none", "label": "Linked provider",
     "capabilities": dict(PLAIN_CAPS, connection="required"), "settings": {}},
]}


class Clock:
    def __init__(self):
        self.t = 1_900_000_000.0

    def now(self):
        return dt.datetime.fromtimestamp(self.t, dt.timezone.utc)

    def advance(self, seconds):  # a retry's delay passes on this clock, never on the wall clock
        self.t += seconds


class Plain(ExpressionProvider):
    """Declared without structured output or tool support, it answers with a record and takes a toolbox, and it
    serves only the first of the two model identities its descriptor names: each is a declared/observed mismatch."""
    models = ("plain-a",)


class Slow(ExpressionProvider):
    """Each answer takes `SECONDS` on the run's clock."""
    clock: Clock | None = None
    SECONDS = 2.0
    models = ("test-local",)

    def answer(self, meta, data, settings, toolbox=None):
        Slow.clock.t += Slow.SECONDS
        return super().answer(meta, data, settings, toolbox=toolbox)


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setitem(impls.PROVIDERS, "test.plain", Plain)
    monkeypatch.setitem(impls.PROVIDERS, "test.slow", Slow)
    s = Studio()
    cat = tmp_path / "catalog"
    cat.mkdir()
    (cat / "models.json").write_text(json.dumps(PACK))
    monkeypatch.setattr(service, "CATALOG_DIR", cat)
    s.w(service.install_packs, s.actor, ["models"])
    s.new_project("Blank")
    s.clock = Clock()
    s.host.clock = s.clock
    Slow.clock = s.clock
    yield s
    s.close()


def shipped_providers():
    out = []
    for f in sorted(service.CATALOG_DIR.glob("*.json")):
        out += [(f.stem, d) for d in json.loads(f.read_text()).get("descriptors", []) if d.get("kind") == "provider"]
    return out


def takes_toolbox(cls) -> bool:
    return bool(getattr(cls, "uses_tools", False)) and "toolbox" in inspect.signature(cls.answer).parameters


# ====================================================================== capability declarations
def test_every_provider_of_every_pack_declares_its_capabilities():
    impls.load()
    found = shipped_providers()
    assert {pack for pack, _ in found} >= {"core", "intake", "perf", "profile", "wiki"}
    for pack, d in found:
        assert modelspec.descriptor_problems(d) == [], (pack, d["ref"])
        c = d["capabilities"]
        cls = impls.PROVIDERS[d["impl"]]
        # what the implementation does agrees with what its descriptor declares
        assert list(cls.models) == c["models"], d["ref"]
        assert takes_toolbox(cls) is c["toolSupport"], d["ref"]
        assert c["connection"] == "none", d["ref"]  # a local provider needs no connection
    # every provider registered in code is declared by a shipped descriptor
    shipped = {d["impl"] for _, d in found}
    assert {k for k in impls.PROVIDERS if not k.startswith("test.")} <= shipped


def test_a_provider_that_declares_no_capabilities_is_refused_by_the_catalog(tmp_path, monkeypatch):
    _, d = next(x for x in shipped_providers() if x[1]["ref"] == "provider.expr@1")
    bare = {k: v for k, v in d.items() if k != "capabilities"} | {"ref": "provider.bare@1"}
    assert modelspec.descriptor_problems(bare) == [
        "provider.bare@1.capabilities: declare models, modalities, structuredOutput, toolSupport, limits and connection"]
    # an older build's list of tags declares no model identifier or limit: refused as well
    assert modelspec.descriptor_problems(dict(bare, capabilities=["structured", "text"]))
    partial = copy.deepcopy(dict(bare, capabilities=d["capabilities"]))
    del partial["capabilities"]["limits"]
    assert [p.split(":")[0] for p in modelspec.descriptor_problems(partial)] == ["provider.bare@1.capabilities.limits"]
    s = Studio()
    try:
        cat = tmp_path / "catalog"
        cat.mkdir()
        (cat / "bare.json").write_text(json.dumps({"types": {}, "descriptors": [bare]}))
        monkeypatch.setattr(service, "CATALOG_DIR", cat)
        with pytest.raises(ValueError, match="capabilities"):
            s.w(service.install_packs, s.actor, ["bare"])
    finally:
        s.close()


def test_an_older_list_of_tags_reads_as_its_tags_with_no_identifier_or_limit():
    impls.load()
    d = modelspec.declared({"ref": "provider.expr@1", "impl": "provider.expr", "capabilities": ["structured", "text"]})
    assert d == {"models": [], "modalities": {"input": ["text"], "output": ["text"]}, "structuredOutput": True,
                 "toolSupport": True, "limits": {}, "connection": "none", "legacy": True}
    # a body that pins none of the fields resolves to the declaration (no identifier, no limit)
    assert modelspec.spec({"capabilities": ["structured"]}, {"provider": "x"})["limits"] == {
        "outputTokens": None, "timeMs": None}


# ====================================================================== field-level rejection
UNSUPPORTED = [
    # (provider, the fields beside it, the field that is refused, its code)
    ("provider.expr@1", {"model": "elsewhere-9"}, "model", "unsupported_model"),
    ("provider.expr@1", {"model": ""}, "model", "invalid_model"),
    ("provider.expr@1", {"modalities": {"input": ["text"], "output": ["text", "image"]}}, "modalities.output",
     "unsupported_modality"),
    ("provider.expr@1", {"modalities": {"input": []}}, "modalities.input", "invalid_modalities"),
    ("provider.plain@1", {"structuredOutput": True}, "structuredOutput", "unsupported_option"),
    ("provider.plain@1", {"toolSupport": True}, "toolSupport", "unsupported_option"),
    ("provider.expr@1", {"toolSupport": "yes"}, "toolSupport", "invalid_option"),
    ("provider.expr@1", {"limits": {"outputTokens": 65537}}, "limits.outputTokens", "limit_exceeded"),
    ("provider.expr@1", {"limits": {"timeMs": 600001}}, "limits.timeMs", "limit_exceeded"),
    ("provider.expr@1", {"limits": {"timeMs": 0}}, "limits.timeMs", "invalid_limit"),
    ("provider.expr@1", {"limits": {"retries": 2}}, "limits.retries", "unsupported_option"),
    ("provider.expr@1", {"connection": "lab-gateway"}, "connection", "unsupported_connection"),
    ("provider.plain@1", {"connection": "lab-gateway"}, "connection", "unauthorized_connection"),
    ("provider.plain@1", {"connection": "Lab Gateway"}, "connection", "invalid_connection"),
    ("provider.linked@1", {}, "connection", "missing_connection"),
    ("provider.expr@1", {"settings": {"temperature": 1}}, "settings.temperature", "unsupported_setting"),
]


@pytest.mark.parametrize("provider,fields,path,code", UNSUPPORTED, ids=[f"{u[2]}-{u[3]}" for u in UNSUPPORTED])
def test_each_unsupported_option_is_refused_at_its_field_frozen_never_and_called_never(st, provider, fields, path, code):
    sk = st.skill("Take skill", TAKE_SKILL)
    body = {"provider": provider, "settings": {}, **fields}
    d = st.draft("model", "M", body)
    v = st.validate(d)
    assert [(x["path"], x["code"]) for x in v["diagnostics"]] == [(path, code)]
    assert [(x["path"], x["code"]) for x in st.r(service.check_body, st.actor, st.project, "model", body)["diagnostics"]] \
        == [(path, code)]
    with pytest.raises(ApiError):
        st.freeze(d)
    t = st.r(editors.model_test, st.actor, st.project, {"model": body, "skill": sk["revision"],
                                                         "inputs": {"remaining": 5, "width": 3}})
    assert (t["ran"], t["providerCalls"], "values" in t) == (False, 0, False)
    assert [(x["path"], x["code"]) for x in t["diagnostics"]] == [(path, code)]


def test_a_connection_the_host_authorizes_is_accepted(st, monkeypatch):
    monkeypatch.setattr(modelspec, "HOST_CONNECTIONS", frozenset({"lab-gateway"}))
    for provider in ("provider.plain@1", "provider.linked@1"):
        body = {"provider": provider, "settings": {}, "connection": "lab-gateway"}
        assert st.r(service.check_body, st.actor, st.project, "model", body)["diagnostics"] == []
    # the local doubles still take none
    body = {"provider": "provider.expr@1", "settings": {}, "connection": "lab-gateway"}
    assert [x["code"] for x in st.r(service.check_body, st.actor, st.project, "model", body)["diagnostics"]] == [
        "unsupported_connection"]
    # the editor offers what the host authorizes
    caps = {c["ref"]: c for c in st.r(service.capabilities, st.actor, "provider")}
    assert caps["provider.plain@1"]["options"]["connections"] == ["lab-gateway"]
    assert caps["provider.plain@1"]["declared"]["connection"] == "optional"


# ====================================================================== the revision pins the fields
FULL = {"provider": "provider.plain@1", "settings": {}, "model": "plain-b",
        "modalities": {"input": ["text"], "output": ["text"]}, "structuredOutput": False, "toolSupport": False,
        "limits": {"outputTokens": 32, "timeMs": 2500}}


def test_the_model_revision_pins_its_fields_and_the_release_profile_carries_them(st):
    mo = st.component("model", "Plain", FULL)
    assert st.r(lambda db: json.loads(release._rev(db, mo["revision"])["body"])) == FULL
    sk = st.skill("Take skill", TAKE_SKILL)
    ag = st.component("agent", "Take", {"interface": TAKE_IFACE, "instructions": "Take.", "model": mo["revision"],
                                        "skill": sk["revision"], "tools": [], "policy": None})
    wf = st.component("workflow", "S1", s1_graph(ag["revision"]))
    _, reg = st.r(lambda db: hostmod._closure_and_build(db, wf["revision"], st.path))
    prof = reg.model_profile(release.model_ref(mo["revision"]))
    assert prof["spec"] == {k: FULL[k] for k in modelspec.FIELDS if k != "connection"} | {"connection": None}
    # a body that pins none of them (an older Model) resolves to what the adapter declares
    old = st.component("model", "Old", {"provider": "provider.expr@1", "settings": {"seed": 7}})
    assert st.r(lambda db: json.loads(release._rev(db, old["revision"])["body"])) == {
        "provider": "provider.expr@1", "settings": {"seed": 7}}
    assert modelspec.spec(json.loads(st.r(lambda db: db.execute(
        "SELECT descriptor FROM capability WHERE ref='provider.expr@1'").fetchone()[0])),
        {"provider": "provider.expr@1"}) == {
        "model": "expr-local", "modalities": {"input": ["text"], "output": ["text"]}, "structuredOutput": True,
        "toolSupport": True, "limits": {"outputTokens": 65536, "timeMs": 600000}, "connection": None}
    # a field changed is a new revision
    again = st.edit(mo["revision"], lambda b: b.update(model="plain-a"))
    assert again["number"] == 2


# ====================================================================== the runtime honours the limits
def run_with(st, provider, limits):
    tag = st.key("m")
    sk = st.skill(f"Take skill {tag}", TAKE_SKILL)
    mo = st.component("model", f"M {tag}", {"provider": provider, "settings": {}, "limits": limits})
    ag = st.component("agent", f"Take {tag}", {
        "interface": TAKE_IFACE, "instructions": "Take.", "model": mo["revision"], "skill": sk["revision"], "tools": [],
        "policy": None})
    wf = st.component("workflow", f"S1 {tag}", s1_graph(ag["revision"]))
    rid = st.launch(wf["revision"], {p: st.input(p, "Integer", v) for p, v in (("count", 9), ("small", 2),
                                                                                ("large", 3))})
    rows = st.r(lambda db: [tuple(r) for r in db.execute(
        "SELECT op_id, attempt_no, state, error FROM dispatch_record WHERE run_id=? ORDER BY recorded_seq", (rid,))])
    return st.run(rid), rows


def test_the_output_limit_rejects_an_oversized_answer_on_the_provider_call(st):
    # each answer {left, taken} is 5 output tokens (the provider's own report)
    r, rows = run_with(st, "provider.expr@1", {"outputTokens": 5})
    assert r["status"] == "completed" and [s for _, _, s, _ in rows] == ["succeeded", "succeeded"]
    r, rows = run_with(st, "provider.expr@1", {"outputTokens": 4})
    assert r["status"] == "failed"
    assert [(s, e.split(":")[0]) for _, _, s, e in rows] == [("invalid", "output_limit")]
    assert "5 output tokens (the Model allows 4)" in rows[0][3]


def test_the_time_limit_discards_a_late_answer_and_retries_on_the_run_clock(st):
    r, rows = run_with(st, "provider.slow@1", {"timeMs": 2500})
    assert r["status"] == "completed" and [s for _, _, s, _ in rows] == ["succeeded", "succeeded"]
    r, rows = run_with(st, "provider.slow@1", {"timeMs": 1500})
    assert r["status"] == "failed"
    assert len(rows) == service.DEFAULT_RETRIES + 1 and len({op for op, _, _, _ in rows}) == 1
    assert [(s, e.split(":")[0]) for _, _, s, e in rows] == [("transient", "time_limit")] * len(rows)
    assert "after 2000 ms (the Model allows 1500 ms)" in rows[0][3]


# ====================================================================== tool support at the binding
def test_an_agent_that_binds_tools_to_a_model_without_tool_support_is_refused_at_the_binding(st):
    sk = st.skill("Take skill", TAKE_SKILL)
    echo = st.component("tool", "Echo", {"capability": "tool.read-echo@1", "scope": "read"})
    plain = st.component("model", "Plain", {"provider": "provider.plain@1", "settings": {}})
    off = st.component("model", "Off", {"provider": "provider.expr@1", "settings": {}, "toolSupport": False})
    on = st.component("model", "On", {"provider": "provider.expr@1", "settings": {}, "toolSupport": True})

    def agent(model, tools):
        return {"interface": TAKE_IFACE, "instructions": "Take.", "model": model["revision"],
                "skill": sk["revision"], "tools": tools, "policy": None}
    for model in (plain, off):
        diags = st.r(service.check_body, st.actor, st.project, "agent", agent(model, [echo["revision"]]))["diagnostics"]
        assert [(d["path"], d["code"]) for d in diags] == [("tools", "tools_unsupported")]
        with pytest.raises(ApiError):
            st.freeze(st.draft("agent", f"Take {model['revision']}", agent(model, [echo["revision"]])))
        # without Tools the same Model is fine
        assert st.r(service.check_body, st.actor, st.project, "agent", agent(model, []))["diagnostics"] == []
    assert st.r(service.check_body, st.actor, st.project, "agent", agent(on, [echo["revision"]]))["diagnostics"] == []
    # an Agent's needs read the Model's pinned fields
    diags = st.r(service.check_body, st.actor, st.project, "agent", dict(agent(off, []), needs=["tools"]))["diagnostics"]
    assert [(d["path"], d["code"]) for d in diags] == [("model", "missing_capability")]


# ====================================================================== declared vs observed
def test_the_isolated_test_shows_declared_and_observed_capabilities_apart_and_flags_a_mismatch(st):
    sk = st.skill("Take skill", TAKE_SKILL)
    ins = {"remaining": 5, "width": 3}
    t = st.r(editors.model_test, st.actor, st.project, {"model": {"provider": "provider.expr@1", "settings": {}},
                                                         "skill": sk["revision"], "inputs": ins})
    assert t["ran"] and t["error"] is None and t["providerCalls"] == 1 and t["recorded"] is False
    assert t["requested"]["model"] == "expr-local" and t["observed"]["model"] == "expr-local"
    assert t["declared"]["models"] == ["expr-local"] and t["declared"]["toolSupport"] is True
    rows = {r["capability"]: r for r in t["comparison"]}
    assert list(rows) == ["model", "structuredOutput", "modalities.output", "toolSupport", "limits.outputTokens",
                          "limits.timeMs"]
    assert {k: r["state"] for k, r in rows.items()} == dict.fromkeys(rows, "match")
    assert (rows["limits.outputTokens"]["requested"], rows["limits.outputTokens"]["observed"]) == (65536, 5)

    # the plain provider: the request names plain-b, the implementation answers as plain-a; it declares neither
    # structured output nor tool support, and gives a record and takes a toolbox
    t = st.r(editors.model_test, st.actor, st.project, {"model": dict(FULL), "skill": sk["revision"], "inputs": ins})
    assert t["ran"] and t["error"] is None
    rows = {r["capability"]: r for r in t["comparison"]}
    assert (rows["model"]["requested"], rows["model"]["declared"], rows["model"]["observed"], rows["model"]["state"]) == (
        "plain-b", ["plain-a", "plain-b"], "plain-a", "mismatch")
    assert (rows["structuredOutput"]["declared"], rows["structuredOutput"]["observed"],
            rows["structuredOutput"]["state"]) == (False, True, "mismatch")
    assert (rows["toolSupport"]["declared"], rows["toolSupport"]["observed"], rows["toolSupport"]["state"]) == (
        False, True, "mismatch")
    assert rows["modalities.output"]["state"] == "match" and rows["limits.timeMs"]["state"] == "match"
    assert t["declared"]["capabilities"] == ["text"] and t["observed"]["capabilities"] == ["structured"]

    # the Model's output limit holds in the test as well: the answer is shown, refused
    t = st.r(editors.model_test, st.actor, st.project, {"model": dict(FULL, limits={"outputTokens": 4}),
                                                         "skill": sk["revision"], "inputs": ins})
    assert t["error"]["code"] == "output_limit" and rows["limits.outputTokens"]["state"] == "match"
    assert {r["capability"]: r["state"] for r in t["comparison"]}["limits.outputTokens"] == "mismatch"
