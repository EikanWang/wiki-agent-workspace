"""Test-fault hooks act only through a deterministic test double or the store's test-only flag: a real provider's
profile that carries the fault settings and `Host.faults` change nothing for it, recorded `fault` observations are
inert without the flag, and a slow fault advances the run's clock without any wall-clock wait. (The real
interpreter's forge settings: `test_studio_intake.py::
test_rt07_only_the_test_double_advertises_and_acts_on_the_test_fault_settings`.)"""

import json
import time

import pytest

from backend.app.studio import impls, service
from backend.app.studio.impls.core import ExpressionProvider

from studio_support import LOCAL_CAPS, Studio, TAKE_IFACE, TAKE_SKILL, s1_graph
from test_studio_perf_recovery import Clock
from test_studio_perf_rounds import CHECK_FAULT, SEVEN, Diag, check_ops, end

FAULTS = {"transientFailures": 2, "permanentFailure": True}
PACK = {"types": {}, "descriptors": [
    {"ref": "provider.real@1", "kind": "provider", "impl": "test.real", "effect": "none", "label": "A real provider",
     "capabilities": LOCAL_CAPS, "settings": {"transientFailures": "Integer", "permanentFailure": "Boolean"}}]}


class Real(ExpressionProvider):
    """Stands for a real model provider: not a test double, so no test fault may act on it."""
    double = False


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setitem(impls.PROVIDERS, "test.real", Real)
    s = Studio()
    cat = tmp_path / "catalog"
    cat.mkdir()
    (cat / "real.json").write_text(json.dumps(PACK))
    monkeypatch.setattr(service, "CATALOG_DIR", cat)
    s.w(service.install_packs, s.actor, ["real"])
    s.new_project("Blank")
    yield s
    s.close()


def launch(st, provider):
    name = provider.split("@")[0]
    sk = st.skill("Take skill " + name, TAKE_SKILL)
    mo = st.model("Take model " + name, FAULTS, provider=provider)
    ag = st.component("agent", "Take " + name, {"interface": TAKE_IFACE, "instructions": "You are Take.",
                                                    "model": mo["revision"], "skill": sk["revision"], "tools": [],
                                                    "policy": None})
    wf = st.freeze(st.draft("workflow", "S1 " + name, s1_graph(ag["revision"])))
    return st.launch(wf["revision"], {p: st.input(p, "Integer", v) for p, v in (("count", 9), ("small", 2),
                                                                                  ("large", 3))})


def test_a_real_provider_profile_with_fault_settings_and_host_faults_triggers_no_fault(st):
    st.host.faults = [{"transient": 3}, {"transient": 2, "after": True}]
    rid = launch(st, "provider.real@1")
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("completed", None)
    assert [e for e in st.events(rid) if e["kind"] == "retry"] == []
    # the same profile on the test double fails permanently: the hooks act there only
    dbl = st.run(launch(st, "provider.expr@1"))
    assert (dbl["status"], dbl["exitReason"]) == ("failed", "provider_failed")


def test_recorded_fault_observations_are_inert_without_the_test_only_flag():
    d = Diag(SEVEN, faults=[CHECK_FAULT])
    st = d.st
    st.host.test_faults = False
    try:
        rid = d.launch(130)
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
        op = check_ops(st, rid)[(6, 5)]
        assert [e["kind"] for e in st.events(rid) if e["op"] == op] == ["node"]
    finally:
        st.close()


def test_a_slow_fault_advances_the_run_clock_and_waits_on_no_wall_clock():
    slow = {"id": "slow-check-6-5", "kind": "fault", "body": {"target": "check", "outer": 6, "round": 5, "slow": 1,
                                                              "seconds": 3600}}
    d = Diag(SEVEN, faults=[slow])
    st = d.st
    clock = st.host.clock = Clock()
    try:
        start, wall = clock.t, time.monotonic()
        rid = d.launch(130)
        assert time.monotonic() - wall < 600  # an hour of run time, no hour of wall time
        assert clock.t - start >= 3600
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
        op = check_ops(st, rid)[(6, 5)]
        assert [(e["kind"], e["attempt"]) for e in st.events(rid) if e["op"] == op] == [("retry", 1), ("node", 2)]
    finally:
        st.close()
    # on the system clock nothing can be advanced, so the slow fault fails the run instead of sleeping
    d = Diag(SEVEN, faults=[slow])
    st = d.st
    try:
        wall = time.monotonic()
        rid = d.launch(130)
        assert time.monotonic() - wall < 600
        assert end(st, rid)[:2] == ("failed", "invalid_fault")
    finally:
        st.close()
