"""Validate & Improve (`backend/app/improve*.py`): targets, discussion, cases, evaluation, sessions (Discuss /
Assisted / Autopilot), holdout protection, regressions, stale and draft checks on apply, idempotent requests, caps,
schedules and restart. The target adapters (`improve_targets`) and the agent CLI are replaced by in-memory fakes."""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from backend.app import improve_agent, improve_eval as ev, improve_sessions, improve_targets
from backend.app.errors import ApiError

B = "/api/v1/improve"
REF = {"kind": "workflow", "wfId": "wf-1"}
HOLDOUT_MARK = "SECRET-HOLDOUT-INPUT-42"


class FakeTarget:
    """One target: definition {"factor": n}; a case `{"inputs": {"x": k}}` outputs {"value": n*k}."""

    def __init__(self):
        self.definition = {"factor": 1, "steps": ["a"]}
        self.version = 1
        self.draft = False
        self.draft_token: str | None = "dr-1"  # the pending draft's token (None: the adapter gives none)
        self.overwrites: list = []
        self.available = True
        self.denied: set[str] = set()
        self.applied: list = []
        self.executed: list = []
        self.delay = 0.0
        self.exists = True

    def current(self):
        cur = {"version": str(self.version), "digest": ev.digest(self.definition), "label": f"v{self.version}",
               "draftPending": self.draft}
        if self.draft and self.draft_token:
            cur["draftToken"] = self.draft_token
        return cur

    def snapshot(self, app, ref, token, access):
        if access in self.denied or token == "bad":
            raise ApiError(403, "access_denied", "no access")
        return {"title": "Fake workflow", "exists": self.exists, "current": self.current(),
                "execution": {"available": self.available, "kind": "fixture",
                              "reason": None if self.available else "no runner", "notes": []},
                "definition": copy.deepcopy(self.definition)}

    def validate(self, app, ref, token, definition):
        if not isinstance(definition.get("factor"), int):
            return [{"severity": "error", "location": "factor", "message": "factor must be an integer"}]
        return []

    async def execute(self, app, ref, token, definition, case_input):
        self.executed.append((copy.deepcopy(definition), copy.deepcopy(case_input)))
        if self.delay:
            await asyncio.sleep(self.delay)
        x = case_input["inputs"].get("x", 0)
        return {"execution": {"kind": "fixture", "runId": None, "status": "completed", "seconds": 0.01, "error": None},
                "synthetic": True, "output": {"value": definition["factor"] * x}, "usage": {"calls": 1, "tokens": 10},
                "exit": "done", "errors": []}

    def apply(self, app, ref, token, definition, base, overwrite_draft, note):
        self.overwrites.append(overwrite_draft)
        improve_targets.check_base(self.current(), base, overwrite_draft)
        self.definition = copy.deepcopy(definition)
        self.version += 1
        self.draft = False
        self.applied.append(note)
        return self.current()

    def import_run(self, app, ref, token, run_id):
        return {"title": f"From {run_id}", "input": {"mode": "fixture", "inputs": {"x": 3}}, "criteria": [],
                "source": {"kind": "run", "runId": run_id, "observed": {"status": "completed"}}}


class FakeAgent:
    def __init__(self):
        self.prompts: list[str] = []
        self.replies: list = []
        self.available = True

    async def ask(self, ctx, pick, prompt):
        self.prompts.append(prompt)
        if "MODE: judge" in prompt:
            ids = [line.split(":")[0][2:] for line in prompt.split("CRITERIA:\n")[1].split("\n\n")[0].splitlines()]
            return json.dumps({"verdicts": [{"id": i, "verdict": "pass", "detail": "fine"} for i in ids]})
        if not self.replies:
            return json.dumps({"reply": "ok", "definition": {"factor": 2, "steps": ["a"]}, "summary": "double"})
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)

    def availability(self, ctx):
        return {"available": self.available, "reason": None if self.available else "no CLI",
                "providers": ["claude"] if self.available else []}


@pytest.fixture
def fake(monkeypatch):
    t, a = FakeTarget(), FakeAgent()
    for name in ("snapshot", "validate", "execute", "apply", "import_run"):
        monkeypatch.setattr(improve_targets, name, getattr(t, name))
    monkeypatch.setattr(improve_agent, "ask", a.ask)
    monkeypatch.setattr(improve_agent, "availability", a.availability)
    monkeypatch.setattr(improve_sessions, "SNAP_TTL", 0.0)
    improve_sessions._SNAPS.clear()
    return t, a


def case(title, x, expected, holdout=False, **kw):
    return {"title": title, "input": {"mode": "fixture", "inputs": {"x": x}},
            "criteria": [{"kind": "status", "expected": "completed"},
                         {"kind": "output", "path": "value", "op": "equals", "expected": expected}],
            "holdout": holdout, **kw}


async def open_target(api):
    r = await api.post(f"{B}/targets", json={"ref": REF})
    assert r.status_code == 200, r.text
    return r.json()


async def add(api, tid, body):
    r = await api.post(f"{B}/targets/{tid}/cases", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def wait(api, sid, until=("completed", "stopped", "failed", "stale", "awaiting_user"), timeout=10.0):
    for _ in range(int(timeout / 0.02)):
        r = await api.get(f"{B}/sessions/{sid}")
        assert r.status_code == 200, r.text
        if r.json()["status"] in until:
            return r.json()
        await asyncio.sleep(0.02)
    raise AssertionError(f"session {sid} did not finish: {r.json()['status']}")


async def wait_reply(api, tid):
    for _ in range(500):
        r = await api.get(f"{B}/targets/{tid}/messages")
        if not any(m["status"] == "pending" for m in r.json()["messages"]):
            return r.json()["messages"]
        await asyncio.sleep(0.02)
    raise AssertionError("no reply")


# ====================================================================== pure parts
def test_scoring_and_diff():
    res = {"execution": {"status": "completed"}, "output": {"a": {"b": [1, "two"]}, "n": 5}, "exit": "done",
           "errors": [], "usage": {"tokens": 50}}
    sc = lambda c: ev.score_criterion(ev.criterion(c, "c", 1), res)["verdict"]  # noqa: E731
    assert sc({"kind": "status", "expected": "completed"}) == "pass"
    assert sc({"kind": "exit", "expected": "other"}) == "fail"
    assert sc({"kind": "output", "path": "a.b.1", "op": "equals", "expected": "two"}) == "pass"
    assert sc({"kind": "output", "path": "a.b", "op": "contains", "expected": 1}) == "pass"
    assert sc({"kind": "output", "path": "a.x", "op": "exists"}) == "fail"
    assert sc({"kind": "output", "path": "n", "op": "gte", "expected": 6}) == "fail"
    assert sc({"kind": "output", "path": "n", "op": "lte", "expected": 5}) == "pass"
    assert sc({"kind": "output", "path": "a.b.1", "op": "matches", "expected": "^t.o$"}) == "pass"
    assert sc({"kind": "max-usage", "metric": "tokens", "limit": 10}) == "fail"
    assert sc({"kind": "max-usage", "metric": "calls", "limit": 10}) == "unknown"
    assert sc({"kind": "no-errors"}) == "pass"
    assert ev.combine(False, []) == "error"
    assert ev.combine(True, [{"verdict": "pass"}, {"verdict": "unknown"}]) == "unknown"
    assert ev.compare({"a": "pass", "b": "fail"}, {"a": "fail", "b": "pass"}) == (["a"], ["b"])
    # only fail → pass is a fix; error / unknown baselines are not comparable and block a recommendation
    assert ev.compare({"a": "error", "b": "unknown"}, {"a": "pass", "b": "pass"}) == ([], [])
    assert ev.incomparable({"a": "error", "b": "fail"}, {"a": "pass", "b": "pass"}, ["a", "b"]) == ["a"]
    assert ev.verdict_state([], ["b"], ["a"]) == "evaluated"
    assert ev.verdict_state([], ["b"], []) == "recommended"
    assert ev.verdict_state(["a"], ["b"], []) == "regressed"
    # JSON type-aware equality
    res2 = {"execution": {"status": "completed"}, "output": {"t": True, "s": "001", "n": 1, "l": [1, 2]}}
    eq = lambda path, exp, op="equals": ev.score_criterion(  # noqa: E731
        ev.criterion({"kind": "output", "path": path, "op": op, "expected": exp}, "c", 1), res2)["verdict"]
    assert eq("t", 1) == "fail" and eq("t", True) == "pass" and eq("n", True) == "fail"
    assert eq("s", "1") == "fail" and eq("s", 1) == "fail" and eq("s", "001") == "pass"
    assert eq("n", 1.0) == "pass" and eq("n", "1") == "fail"
    assert eq("l", True, "contains") == "fail" and eq("l", 1, "contains") == "pass"
    assert eq("s", 1, "gte") == "fail"  # a numeric-looking string is not a number
    # list indexes are whole integers
    assert ev.lookup([1, 2], "--1") is not ev.lookup([1, 2], "-1") and ev.lookup([1, 2], "-1") == 2
    assert eq("l.--1", 2) == "fail" and eq("l.-1", 2) == "pass" and eq("l.1x", 2) == "fail"
    with pytest.raises(ValueError):
        ev.apply_changes({"l": [1]}, [{"op": "set", "path": "l.²", "value": 2}])
    assert ev.apply_changes({"a": {"b": 1}, "l": [1, 2]}, [{"op": "set", "path": "a.b", "value": 2},
                                                            {"op": "remove", "path": "l.0"}]) == {"a": {"b": 2}, "l": [2]}
    with pytest.raises(ValueError):
        ev.apply_changes({"a": 1}, [{"op": "set", "path": "a.b", "value": 2}])
    assert ev.diff({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": 4}) == [
        {"path": "b", "op": "change", "before": 2, "after": 3}, {"path": "c", "op": "add", "after": 4}]
    with pytest.raises(ApiError) as e:
        ev.case_input("workflow", {"mode": "live"})
    assert e.value.code == "effects_not_isolated"
    with pytest.raises(ApiError):
        ev.ref_of({"kind": "workflow", "wfId": "../x"})


def test_prompts_never_hold_holdouts():
    target = {"ref": REF}
    snap = {"title": "T", "current": {"label": "v1"}, "execution": {"kind": "fixture", "available": True},
            "definition": {"factor": 1}}
    cases = [{"id": "c1", "title": "train", "input": {"x": 1}, "criteria": [], "holdout": False},
             {"id": "h1", "title": "hidden " + HOLDOUT_MARK, "input": {"x": HOLDOUT_MARK}, "criteria": [],
              "holdout": True}]
    results = {"h1": {"verdict": "fail", "output": HOLDOUT_MARK, "criteria": []}}
    for p in (improve_agent.discussion_prompt(target, snap, cases, results, [], [], "hi", "find-gaps"),
              improve_agent.improve_prompt(target, snap, snap["definition"], cases, results, [], 1, "", "", [])):
        assert HOLDOUT_MARK not in p and "c1" in p


# ====================================================================== API
async def test_target_cases_and_discussion(api, fake):
    t, a = fake
    tgt = await open_target(api)
    assert tgt["title"] == "Fake workflow" and tgt["current"]["label"] == "v1" and tgt["execution"]["available"]
    assert (await open_target(api))["id"] == tgt["id"]
    tid = tgt["id"]
    c1 = await add(api, tid, case("one", 2, 2))
    await add(api, tid, case("hidden", 7, 7, holdout=True, notes=HOLDOUT_MARK))
    r = await api.post(f"{B}/targets/{tid}/cases", json=case("bad", 1, 1) | {"criteria": []})
    assert r.status_code == 400
    r = await api.post(f"{B}/targets/{tid}/cases", json=case("live", 1, 1) | {"input": {"mode": "live"}})
    assert r.json()["error"]["code"] == "effects_not_isolated"
    # edits need the generation they were made on
    r = await api.put(f"{B}/cases/{c1['id']}", json={"generation": 99, "title": "x"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_case"
    r = await api.put(f"{B}/cases/{c1['id']}", json={"generation": 1, "title": "renamed"})
    assert r.status_code == 200 and r.json()["generation"] == 2 and r.json()["title"] == "renamed"
    # from a run: the observed status becomes the criterion
    r = await api.post(f"{B}/targets/{tid}/cases", json={"fromRun": "run-9"})
    assert r.status_code == 201 and r.json()["criteria"][0] == {"id": "c1", "kind": "status", "expected": "completed"}
    assert r.json()["source"]["runId"] == "run-9"
    # discussion: suggested cases become cases; holdouts never reach the prompt
    a.replies.append({"reply": "Gap found", "gaps": [{"title": "negatives", "caseIds": [c1["id"]]}],
                      "suggestedCases": [case("negative", -1, -1)]})
    r = await api.post(f"{B}/targets/{tid}/messages", json={"text": "find gaps", "mode": "find-gaps"})
    assert r.status_code == 202, r.text
    msgs = await wait_reply(api, tid)
    rep = msgs[-1]
    assert rep["status"] == "done" and rep["text"] == "Gap found" and rep["gaps"][0]["caseIds"] == [c1["id"]]
    assert HOLDOUT_MARK not in a.prompts[-1] and "hidden" not in a.prompts[-1]
    r = await api.post(f"{B}/targets/{tid}/cases", json={"fromMessage": rep["id"], "index": 0})
    assert r.status_code == 201 and r.json()["source"] == {"kind": "agent", "messageId": rep["id"]}
    # a failed reply can be retried
    a.replies.append(RuntimeError("cli crashed"))
    await api.post(f"{B}/targets/{tid}/messages", json={"text": "again"})
    msgs = await wait_reply(api, tid)
    assert msgs[-1]["status"] == "failed" and "cli crashed" in msgs[-1]["error"]
    a.replies.append("plain answer")
    r = await api.post(f"{B}/messages/{msgs[-1]['id']}/retry")
    assert r.status_code == 202
    msgs = await wait_reply(api, tid)
    assert msgs[-1]["status"] == "done" and msgs[-1]["text"] == "plain answer"
    a.available = False
    r = await api.post(f"{B}/targets/{tid}/messages", json={"text": "x"})
    assert r.json()["error"]["code"] == "agent_unavailable"
    # access is the adapter's
    t.denied.add("read")
    r = await api.get(f"{B}/targets/{tid}")
    assert r.status_code == 403
    r = await api.get(f"{B}/targets")
    assert r.json()["targets"] == []


async def test_evaluate_and_idempotent_request(api, fake):
    t, _ = fake
    tid = (await open_target(api))["id"]
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={})
    assert r.json()["error"]["code"] == "no_cases"
    await add(api, tid, case("pass", 2, 2))
    await add(api, tid, case("fail", 3, 6))
    await add(api, tid, case("hold", 4, 4, holdout=True))
    body = {"includeHoldouts": True, "requestId": "req-1"}
    r1 = await api.post(f"{B}/targets/{tid}/evaluate", json=body)
    assert r1.status_code == 202, r1.text
    r2 = await api.post(f"{B}/targets/{tid}/evaluate", json=body)
    assert r2.status_code == 202 and r2.json()["id"] == r1.json()["id"]
    r3 = await api.post(f"{B}/targets/{tid}/evaluate", json={"requestId": "req-1"})
    assert r3.json()["error"]["code"] == "request_conflict"
    s = await wait(api, r1.json()["id"])
    assert s["status"] == "completed" and s["outcome"]["verdict"] == "evaluated"
    assert s["baseline"]["training"] == {"pass": 1, "fail": 1, "error": 0, "unknown": 0, "total": 2}
    assert s["baseline"]["holdout"]["pass"] == 1
    cs = (await api.get(f"{B}/targets/{tid}/cases")).json()["cases"]
    assert [c["last"]["verdict"] for c in cs] == ["pass", "fail", "pass"]
    assert cs[0]["last"]["synthetic"] is True
    res = (await api.get(f"{B}/cases/{cs[1]['id']}/results")).json()["results"]
    assert res[0]["criteria"][1]["verdict"] == "fail"
    # execution not available: evaluation refused, honestly
    t.available = False
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={})
    assert r.json()["error"]["code"] == "execution_unavailable"
    hist = (await api.get(f"{B}/targets/{tid}/history")).json()["entries"]
    assert any(h["kind"] == "session" for h in hist)


async def test_autopilot_improves_checks_holdouts_and_applies(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("double 2", 2, 4))
    await add(api, tid, case("double 3", 3, 6))
    await add(api, tid, case("hidden", 5, 10, holdout=True, notes=HOLDOUT_MARK))
    a.replies.append({"reply": "factor is wrong", "definition": {"factor": "two"}, "summary": "bad"})
    a.replies.append({"reply": "fixed", "changes": [{"op": "set", "path": "factor", "value": 2}],
                      "summary": "double the factor", "rationale": "cases expect 2x"})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot", "maxIterations": 3})
    assert r.status_code == 202, r.text
    s = await wait(api, r.json()["id"])
    assert s["status"] == "completed", s
    assert s["outcome"]["verdict"] == "improved"
    assert s["iteration"] == 1 and s["bestCandidateId"]
    # the repair saw the validation error; no improve prompt holds the holdout
    improve_prompts = [p for p in a.prompts if "MODE: improve" in p]
    assert len(improve_prompts) == 2 and "factor must be an integer" in improve_prompts[1]
    assert all(HOLDOUT_MARK not in p and "hidden" not in p for p in improve_prompts)
    c = (await api.get(f"{B}/candidates/{s['bestCandidateId']}")).json()
    assert c["state"] == "recommended" and c["definition"]["factor"] == 2
    assert c["final"]["holdout"]["pass"] == 1 and c["regressions"] == []
    assert c["diff"] == [{"path": "factor", "op": "change", "before": 1, "after": 2}]
    assert t.definition["factor"] == 1  # nothing applied yet
    # apply: a pending draft is not overwritten without consent
    t.draft = True
    r = await api.post(f"{B}/candidates/{c['id']}/apply", json={})
    assert r.json()["error"]["code"] == "draft_pending"
    assert r.json()["error"]["details"]["current"]["draftToken"] == "dr-1"
    # consent names the draft: without its token, or with another one, nothing is replaced
    r = await api.post(f"{B}/candidates/{c['id']}/apply", json={"overwriteDraft": True})
    assert r.json()["error"]["code"] == "draft_pending" and r.json()["error"]["details"]["current"]["draftPending"]
    r = await api.post(f"{B}/candidates/{c['id']}/apply", json={"overwriteDraft": True, "draftToken": "dr-0"})
    assert r.json()["error"]["code"] == "draft_pending" and "changed" in r.json()["error"]["message"]
    r = await api.post(f"{B}/candidates/{c['id']}/apply", json={"overwriteDraft": False, "draftToken": "dr-1"})
    assert r.json()["error"]["code"] == "draft_pending"
    for bad in (5, "", True):
        r = await api.post(f"{B}/candidates/{c['id']}/apply", json={"overwriteDraft": True, "draftToken": bad})
        assert r.status_code == 400
    assert t.applied == [] and t.overwrites == []
    ok = {"overwriteDraft": True, "draftToken": "dr-1", "requestId": "ap"}
    r = await api.post(f"{B}/candidates/{c['id']}/apply", json=ok)
    assert r.status_code == 200, r.text
    assert t.definition["factor"] == 2 and r.json()["applied"]["label"] == "v2"
    assert t.overwrites == ["dr-1"]  # the adapter gets the exact confirmed token, never a bare True
    r = await api.post(f"{B}/candidates/{c['id']}/apply", json=ok)
    assert r.status_code == 200 and len(t.applied) == 1
    hist = (await api.get(f"{B}/targets/{tid}/history")).json()["entries"]
    assert hist[0]["kind"] == "applied"


async def test_regression_blocks_recommendation_and_unverified_apply(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("one", 2, 2))       # passes now
    await add(api, tid, case("zero", 0, 1))      # never passes
    # discuss mode: proposes, never executes
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "discuss"})
    s = await wait(api, r.json()["id"])
    assert s["outcome"]["verdict"] == "proposed"
    cand = s["iterations"][0]["candidateId"]
    runs = len(t.executed)
    c = (await api.get(f"{B}/candidates/{cand}")).json()
    assert c["state"] == "proposed" and len(t.executed) == runs
    r = await api.post(f"{B}/candidates/{cand}/apply", json={})
    assert r.json()["error"]["code"] == "not_verified"
    # evaluating it shows the regression (factor 2 breaks "one")
    r = await api.post(f"{B}/candidates/{cand}/evaluate", json={})
    assert r.status_code == 202, r.text
    s = await wait(api, r.json()["id"])
    assert s["outcome"]["verdict"] == "regressed"
    c = (await api.get(f"{B}/candidates/{cand}")).json()
    assert c["state"] == "regressed" and c["regressions"]
    r = await api.post(f"{B}/candidates/{cand}/apply", json={})
    assert r.json()["error"]["code"] == "not_verified"
    # the target moves: the candidate is stale and cannot be applied, even with acceptRisk
    t.definition = {"factor": 1, "steps": ["a", "b"]}
    c = (await api.get(f"{B}/candidates/{cand}")).json()
    assert c["state"] == "stale"
    r = await api.post(f"{B}/candidates/{cand}/apply", json={"acceptRisk": True})
    assert r.json()["error"]["code"] == "stale_target" and r.json()["error"]["details"]["current"]["digest"]


async def test_autopilot_stops_without_progress(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("seven", 1, 7))
    for f in (2, 3, 4, 5):
        a.replies.append({"reply": "try", "definition": {"factor": f, "steps": ["a"]}, "summary": f"factor {f}"})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot", "maxIterations": 5})
    s = await wait(api, r.json()["id"])
    assert s["status"] == "completed" and s["iteration"] == improve_sessions.NO_PROGRESS
    assert s["outcome"]["verdict"] == "no-improvement" and s["bestCandidateId"] is None
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot", "maxIterations": 9})
    assert r.status_code == 400


async def test_assisted_waits_continue_and_stop(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    await add(api, tid, case("eight", 2, 8))
    a.replies.append({"reply": "a", "definition": {"factor": 2, "steps": ["a"]}, "summary": "x2"})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "assisted", "maxIterations": 3})
    sid = r.json()["id"]
    s = await wait(api, sid)
    assert s["status"] == "awaiting_user" and s["iteration"] == 1
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "assisted"})
    assert r.json()["error"]["code"] == "session_active"
    a.replies.append({"reply": "b", "definition": {"factor": 4, "steps": ["a"]}, "summary": "x4"})
    r = await api.post(f"{B}/sessions/{sid}/continue", json={"guidance": "try four"})
    assert r.status_code == 200, r.text
    s = await wait(api, sid, until=("completed", "failed", "stopped"))
    assert s["outcome"]["verdict"] == "improved" and s["iteration"] == 2
    assert "try four" in [p for p in a.prompts if "MODE: improve" in p][-1]
    r = await api.post(f"{B}/sessions/{sid}/continue", json={})
    assert r.json()["error"]["code"] == "not_awaiting"
    # stop a running session: its case run is cancelled
    t.delay = 5.0
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={})
    sid = r.json()["id"]
    await wait(api, sid, until=("running",))
    r = await api.post(f"{B}/sessions/{sid}/stop")
    assert r.json()["status"] == "stopped"


async def test_caps_case_timeout_and_budget(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("one", 1, 1))
    await add(api, tid, case("two", 2, 2))
    monkeypatch.setattr(improve_sessions, "CASE_TIMEOUT", 0.05)
    t.delay = 1.0
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={})
    s = await wait(api, r.json()["id"])
    assert s["baseline"]["training"]["error"] == 2
    res = (await api.get(f"{B}/targets/{tid}/cases")).json()["cases"][0]["last"]
    assert res["verdict"] == "error" and "did not finish" in res["execution"]["error"]
    t.delay = 0
    monkeypatch.setattr(improve_sessions, "MAX_TOKENS", 10)  # each run reports 10 tokens
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={})
    s = await wait(api, r.json()["id"])
    assert s["status"] == "stopped" and "token limit" in s["error"] and s["usage"]["caseRuns"] == 1
    monkeypatch.setattr(improve_sessions, "MAX_CASE_RUNS", 1)
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={})
    assert r.json()["error"]["code"] == "too_many_cases"
    monkeypatch.setattr(improve_sessions, "MAX_TRAINING", 1)
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    assert r.json()["error"]["code"] == "too_many_cases"


async def test_stale_target_during_session(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))

    async def moving(ctx, pick, prompt):
        t.definition = {"factor": 9, "steps": []}  # someone edits the workflow meanwhile
        return json.dumps({"reply": "x", "definition": {"factor": 4, "steps": ["a"]}})
    improve_agent.ask = moving
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    s = await wait(api, r.json()["id"])
    assert s["status"] == "stale"


async def test_schedule_owner_only_skip_and_run(api, fake, monkeypatch):
    t, a = fake
    tgt = await open_target(api)
    tid = tgt["id"]
    await add(api, tid, case("one", 1, 1))
    r = await api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 0})
    assert r.status_code == 400
    r = await api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    assert r.status_code == 200 and r.json()["schedule"]["enabled"]
    # a Studio target scheduled with a non-owner token is refused
    from backend.app import improve

    monkeypatch.setattr(improve, "_is_owner", lambda request, ref: False)
    r = await api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6})
    assert r.status_code == 403
    monkeypatch.undo()
    for name in ("snapshot", "validate", "execute", "apply", "import_run"):
        monkeypatch.setattr(improve_targets, name, getattr(t, name))
    monkeypatch.setattr(improve_agent, "ask", a.ask)
    monkeypatch.setattr(improve_agent, "availability", a.availability)
    app = api.c._transport.app
    from backend.app import improve_store as st

    st.update_target(app.state.ctx, tid, schedule={**st.get_target(app.state.ctx, tid)["schedule"], "nextAt": 0})
    started = await improve_sessions.schedule_tick(app)
    assert len(started) == 1
    s = await wait(api, started[0])
    assert s["trigger"] == "schedule" and s["status"] == "completed"
    # nothing changed: the next due run is skipped and recorded
    st.update_target(app.state.ctx, tid, schedule={**st.get_target(app.state.ctx, tid)["schedule"], "nextAt": 0})
    assert await improve_sessions.schedule_tick(app) == []
    hist = (await api.get(f"{B}/targets/{tid}/history")).json()["entries"]
    assert any("skipped" in h["summary"] for h in hist)
    r = await api.delete(f"{B}/targets/{tid}/schedule")
    assert r.json()["schedule"] is None


async def test_restart_interrupts_running_sessions(running_app, fake):
    t, a = fake
    h = await running_app()
    tid = (await open_target(h.api))["id"]
    await add(h.api, tid, case("one", 1, 1))
    await add(h.api, tid, case("two", 1, 2))
    a.replies.append({"reply": "a", "definition": {"factor": 2, "steps": ["a"]}})
    r = await h.api.post(f"{B}/targets/{tid}/sessions", json={"mode": "assisted"})
    waiting = (await wait(h.api, r.json()["id"]))["id"]
    from backend.app import improve_store as st
    from backend.app.models import ViSession

    # a running session and a pending reply left by a process that is gone
    with h.ctx.db.write() as s:
        s.add(ViSession(id="vs_gone", target_id=tid, mode="evaluate", trigger="user", status="running",
                        max_iterations=1, iteration=0, data_json="{}", created=1, updated=1))
    st.add_message(h.ctx, tid, "agent", "discuss", "pending")
    await h.stop()
    h2 = await running_app()
    gone = (await h2.api.get(f"{B}/sessions/vs_gone")).json()
    assert gone["status"] == "failed" and gone["error"] == "interrupted by a server restart"
    assert (await h2.api.get(f"{B}/sessions/{waiting}")).json()["status"] == "awaiting_user"
    msgs = (await h2.api.get(f"{B}/targets/{tid}/messages")).json()
    assert not msgs["pending"] and msgs["messages"][-1]["status"] == "failed"


# ====================================================================== scoring review
def test_budget_reserve_and_token_limit(monkeypatch):
    b = improve_sessions.Budget({}, {"runs": 2, "turns": 1, "tokens": 0, "seconds": 0})
    monkeypatch.setattr(improve_sessions, "MAX_CASE_RUNS", 3)
    b.run()
    with pytest.raises(improve_sessions.IterationBudget):
        b.run()  # the last two runs are the final check's
    b.run(final=True)
    b.run(final=True)
    with pytest.raises(improve_sessions.BudgetExhausted):
        b.run(final=True)
    b2 = improve_sessions.Budget()
    b2.tokens = improve_sessions.MAX_TOKENS  # reaching the limit is the limit
    with pytest.raises(improve_sessions.BudgetExhausted):
        b2.turn(final=True)
    b3 = improve_sessions.Budget({"started": 1.0})
    with pytest.raises(improve_sessions.BudgetExhausted):
        b3.timeout(10, final=True)


def test_history_excludes_session_notes():
    msgs = [{"role": "user", "status": "done", "text": "hello"},
            {"role": "system", "status": "done", "text": "Session ended: holdouts 0→1"},
            {"role": "agent", "status": "done", "text": "answer"}]
    h = improve_agent.history_text(msgs)
    assert "hello" in h and "answer" in h and "holdouts" not in h


async def test_training_only_candidate_is_not_verified(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    await add(api, tid, case("five", 1, 5))
    await add(api, tid, case("hidden", 3, 12, holdout=True))
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["a"]}, "summary": "x4"})
    a.replies.append({"reply": "a", "definition": {"factor": 3, "steps": ["a"]}, "summary": "x3"})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "assisted", "maxIterations": 3})
    s = await wait(api, r.json()["id"])
    assert s["status"] == "awaiting_user"
    cid = s["iterations"][0]["candidateId"]
    c = (await api.get(f"{B}/candidates/{cid}")).json()
    assert c["state"] == "evaluated" and c["score"]["training"]["pass"] == 1 and c["final"] is None
    assert not c["verification"]["verified"]
    r = await api.post(f"{B}/candidates/{cid}/apply", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_verified"
    assert t.applied == []


async def test_case_edits_make_session_and_candidate_stale(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    c1 = await add(api, tid, case("four", 1, 4))
    h1 = await add(api, tid, case("hidden", 2, 8, holdout=True))
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["a"]}, "summary": "x4"})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    s = await wait(api, r.json()["id"])
    cid = s["bestCandidateId"]
    c = (await api.get(f"{B}/candidates/{cid}")).json()
    assert c["state"] == "recommended" and c["verification"]["verified"], c
    # editing a holdout after the final check: no longer verified
    r = await api.put(f"{B}/cases/{h1['id']}", json={"generation": 1, "notes": "changed"})
    assert r.status_code == 200
    c = (await api.get(f"{B}/candidates/{cid}")).json()
    assert not c["verification"]["verified"] and "cases changed" in c["verification"]["reasons"][0]
    r = await api.post(f"{B}/candidates/{cid}/apply", json={})
    assert r.json()["error"]["code"] == "not_verified"
    # a case edited while a session waits: the session goes stale when it continues
    a.replies.append({"reply": "a", "definition": {"factor": 2, "steps": ["a"]}, "summary": "x2"})
    await add(api, tid, case("eight", 2, 8))
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "assisted"})
    sid = r.json()["id"]
    s = await wait(api, sid)
    assert s["status"] == "awaiting_user"
    await api.delete(f"{B}/cases/{c1['id']}")
    r = await api.post(f"{B}/sessions/{sid}/continue", json={})
    s = await wait(api, sid, until=("stale", "completed", "failed"))
    assert s["status"] == "stale" and "cases changed" in s["outcome"]["summary"]


async def test_error_baseline_gives_no_recommendation(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    await add(api, tid, case("boom", 9, 36, holdout=True))
    real = t.execute

    async def execute(app, ref, token, definition, case_input):
        if case_input["inputs"]["x"] == 9 and definition["factor"] == 1:
            raise ApiError(400, "bad_input", "baseline cannot run this")
        return await real(app, ref, token, definition, case_input)
    monkeypatch.setattr(improve_targets, "execute", execute)
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["a"]}})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    s = await wait(api, r.json()["id"])
    c = (await api.get(f"{B}/candidates/{s['bestCandidateId']}")).json()
    assert c["state"] == "evaluated" and c["unsure"] and c["fixed"] == [c["fixed"][0]]
    assert not c["verification"]["verified"]
    assert s["outcome"]["verdict"] == "no-improvement" and "not comparable" in s["outcome"]["summary"]
    assert s["final"]["holdout"]["pass"] == 1  # the session exposes its final check


async def test_reused_baseline_is_resolved_in_session_view(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    await add(api, tid, case("hidden", 2, 8, holdout=True))
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={"includeHoldouts": True})
    await wait(api, r.json()["id"])
    runs = len(t.executed)
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "discuss"})
    s = await wait(api, r.json()["id"])
    cid = s["iterations"][0]["candidateId"]
    r = await api.post(f"{B}/candidates/{cid}/evaluate", json={})
    s = await wait(api, r.json()["id"])
    assert len(t.executed) - runs == 2 + 2  # discuss baseline + candidate only; the evaluate's baseline is reused
    s = await wait(api, r.json()["id"])
    assert s["baseline"]["training"]["total"] == 1 and s["baseline"]["holdout"]["total"] == 1
    assert s["final"]["training"]["total"] == 1 and s["final"]["holdout"]["total"] == 1


async def test_cancel_before_drive_and_single_driver(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    app = api.c._transport.app
    from backend.app import improve_store as st

    ctx = app.state.ctx
    target = st.get_target(ctx, tid)
    s = st.create_session(ctx, tid, "evaluate", "user", 1, {"base": t.current(), "caseIds": [], "holdoutIds": []})
    await improve_sessions.start_session(app, target, None, s["id"])
    assert improve_sessions.request_stop(app, s["id"])  # cancelled before the driver ran at all
    for _ in range(50):
        await asyncio.sleep(0.02)
        if st.get_session(ctx, s["id"])["status"] != "queued":
            break
    assert st.get_session(ctx, s["id"])["status"] == "stopped"
    # two continues at once: one claims the session, the other is refused
    a.replies += [{"reply": "a", "definition": {"factor": 2, "steps": ["a"]}},
                  {"reply": "a", "definition": {"factor": 3, "steps": ["a"]}},
                  {"reply": "a", "definition": {"factor": 4, "steps": ["a"]}}]
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "assisted", "maxIterations": 3})
    sid = r.json()["id"]
    await wait(api, sid)
    r1, r2 = await asyncio.gather(api.post(f"{B}/sessions/{sid}/continue", json={}),
                                  api.post(f"{B}/sessions/{sid}/continue", json={}))
    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [200, 409], (r1.text, r2.text)
    s = await wait(api, sid)
    assert s["iteration"] == 2 and s["status"] == "awaiting_user"


async def test_target_moving_during_runs_is_not_scored(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    real = t.execute

    async def execute(app, ref, token, definition, case_input):
        out = await real(app, ref, token, definition, case_input)
        if definition["factor"] == 4:
            t.definition = {"factor": 1, "steps": ["edited"]}  # the user saves a change while the candidate runs
        return out
    monkeypatch.setattr(improve_targets, "execute", execute)
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["a"]}})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    s = await wait(api, r.json()["id"])
    assert s["status"] == "stale" and s["bestCandidateId"] is None
    it = s["iterations"][0]
    assert it["status"] == "stale" and len(it["score"]["results"]) == 1  # the partial run is kept
    c = (await api.get(f"{B}/candidates/{it['candidateId']}")).json()
    assert c["state"] == "stale" and c["score"] is None
    # closed candidates are never changed again
    from backend.app import improve_store as st

    ctx = api.c._transport.app.state.ctx
    st.update_candidate(ctx, c["id"], "discarded")
    assert st.update_candidate(ctx, c["id"], "recommended", score={"x": 1})["state"] == "discarded"


async def test_final_check_budget_is_reserved(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("two", 1, 2))
    await add(api, tid, case("three", 1, 3))
    await add(api, tid, case("hidden", 2, 4, holdout=True))
    monkeypatch.setattr(improve_sessions, "MAX_CASE_RUNS", 6)
    a.replies += [{"reply": "a", "definition": {"factor": 2, "steps": ["a"]}},
                  {"reply": "a", "definition": {"factor": 3, "steps": ["a"]}}]
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot", "maxIterations": 5})
    s = await wait(api, r.json()["id"])
    assert s["status"] == "completed", s
    assert s["iteration"] == 1 and s["usage"]["caseRuns"] == 6
    assert s["final"]["holdout"] == {"pass": 1, "fail": 0, "error": 0, "unknown": 0, "total": 1}
    monkeypatch.setattr(improve_sessions, "MAX_CASE_RUNS", 5)
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    assert r.json()["error"]["code"] == "too_many_cases"


async def test_schedule_retries_after_a_failed_run(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("one", 1, 1))
    await api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    app = api.c._transport.app
    from backend.app import improve_store as st

    ctx = app.state.ctx

    def due():
        st.update_target(ctx, tid, schedule={**st.get_target(ctx, tid)["schedule"], "nextAt": 0})
    due()
    first = (await improve_sessions.schedule_tick(app))[0]
    await wait(api, first)
    st.update_session(ctx, first, status="failed")  # e.g. it failed: the same version and cases are tried again
    due()
    again = await improve_sessions.schedule_tick(app)
    assert len(again) == 1 and again[0] != first
    await wait(api, again[0])
    due()
    assert await improve_sessions.schedule_tick(app) == []


# ====================================================================== scoring review, second round
async def _recommended(api, t, a):
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    await add(api, tid, case("hidden", 2, 8, holdout=True))
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["a"]}, "summary": "x4"})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    s = await wait(api, r.json()["id"])
    return tid, s["bestCandidateId"]


async def test_apply_is_serialized_against_discard(api, fake, monkeypatch):
    import threading

    t, a = fake
    tid, cid = await _recommended(api, t, a)
    gate, entered = threading.Event(), threading.Event()
    real = t.apply

    def slow_apply(*args):
        entered.set()
        gate.wait(5)
        return real(*args)
    monkeypatch.setattr(improve_targets, "apply", slow_apply)
    task = asyncio.ensure_future(api.post(f"{B}/candidates/{cid}/apply", json={}))
    for _ in range(250):
        if entered.is_set():
            break
        await asyncio.sleep(0.02)
    assert entered.is_set()
    r = await api.post(f"{B}/candidates/{cid}/discard")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_applicable"
    r = await api.post(f"{B}/candidates/{cid}/apply", json={})  # a second apply at the same time
    assert r.status_code == 409
    assert (await api.get(f"{B}/candidates/{cid}")).json()["state"] == "applying"
    gate.set()
    r = await task
    assert r.status_code == 200, r.text
    assert r.json()["candidate"]["state"] == "applied" and len(t.applied) == 1



async def test_apply_failure_restores_state(api, fake, monkeypatch):
    t, a = fake
    tid, cid = await _recommended(api, t, a)

    def broken(*args):
        raise ApiError(500, "write_failed", "disk full")
    monkeypatch.setattr(improve_targets, "apply", broken)
    r = await api.post(f"{B}/candidates/{cid}/apply", json={})
    assert r.status_code == 500
    assert (await api.get(f"{B}/candidates/{cid}")).json()["state"] == "recommended"


async def test_flags_must_be_literal_booleans(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["a"]}})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "discuss"})
    s = await wait(api, r.json()["id"])
    cid = s["iterations"][0]["candidateId"]
    for body in ({"acceptRisk": "false"}, {"acceptRisk": "true"}, {"acceptRisk": 1},
                 {"acceptRisk": True, "overwriteDraft": "false"}):
        r = await api.post(f"{B}/candidates/{cid}/apply", json=body)
        assert r.status_code == 400, (body, r.text)
    assert t.applied == []
    t.draft = True
    r = await api.post(f"{B}/candidates/{cid}/apply", json={"acceptRisk": True, "overwriteDraft": False})
    assert r.json()["error"]["code"] == "draft_pending"
    r = await api.post(f"{B}/targets/{tid}/cases", json=case("h", 1, 1) | {"holdout": "false"})
    assert r.status_code == 400


async def test_concurrent_request_ids_act_once(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    body = case("four", 1, 4) | {"requestId": "same-1"}
    rs = await asyncio.gather(*(api.post(f"{B}/targets/{tid}/cases", json=body) for _ in range(5)))
    assert {r.status_code for r in rs} == {201}
    assert len({r.json()["id"] for r in rs}) == 1
    cases = (await api.get(f"{B}/targets/{tid}/cases")).json()["cases"]
    assert len(cases) == 1
    # an edit repeated with its requestId returns the first answer (not stale_case)
    edit = {"generation": 1, "title": "renamed", "requestId": "edit-1"}
    r1, r2 = await asyncio.gather(api.put(f"{B}/cases/{cases[0]['id']}", json=edit),
                                  api.put(f"{B}/cases/{cases[0]['id']}", json=edit))
    assert r1.status_code == r2.status_code == 200 and r1.json() == r2.json()
    assert r1.json()["generation"] == 2
    # another body under the same id is refused
    r = await api.put(f"{B}/cases/{cases[0]['id']}", json=edit | {"title": "other"})
    assert r.json()["error"]["code"] == "request_conflict"
    # a request that failed can be tried again under the same id
    bad = {"generation": 99, "title": "x", "requestId": "edit-2"}
    assert (await api.put(f"{B}/cases/{cases[0]['id']}", json=bad)).status_code == 409
    ok = await api.put(f"{B}/cases/{cases[0]['id']}", json=bad | {"generation": 2})
    assert ok.status_code == 200 and ok.json()["generation"] == 3
    # settings and schedules are idempotent too
    sch = {"everyHours": 6, "mode": "evaluate", "requestId": "sch-1"}
    r1, r2 = await asyncio.gather(api.put(f"{B}/targets/{tid}/schedule", json=sch),
                                  api.put(f"{B}/targets/{tid}/schedule", json=sch))
    assert r1.json() == r2.json()
    hist = (await api.get(f"{B}/targets/{tid}/history")).json()["entries"]
    assert sum(1 for h in hist if h["kind"] == "schedule") == 1
    ag = {"provider": "claude", "requestId": "ag-1"}
    r1, r2 = await asyncio.gather(api.put(f"{B}/targets/{tid}/agent", json=ag),
                                  api.put(f"{B}/targets/{tid}/agent", json=ag))
    assert r1.status_code == r2.status_code == 200


async def test_one_pending_reply_at_a_time(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    gate = asyncio.Event()
    real = a.ask

    async def slow(ctx, pick, prompt):
        await gate.wait()
        return await real(ctx, pick, prompt)
    monkeypatch.setattr(improve_agent, "ask", slow)
    rs = await asyncio.gather(*(api.post(f"{B}/targets/{tid}/messages", json={"text": f"q{i}"}) for i in range(4)))
    assert sorted(r.status_code for r in rs) == [202, 409, 409, 409]
    msgs = (await api.get(f"{B}/targets/{tid}/messages")).json()["messages"]
    assert sum(1 for m in msgs if m["status"] == "pending") == 1 and len(msgs) == 2
    a.replies.append(RuntimeError("cli crashed"))
    gate.set()
    msgs = await wait_reply(api, tid)
    failed = [m for m in msgs if m["status"] == "failed"][0]
    gate.clear()
    rs = await asyncio.gather(*(api.post(f"{B}/messages/{failed['id']}/retry") for _ in range(3)))
    assert sorted(r.status_code for r in rs) == [202, 409, 409]
    gate.set()
    msgs = await wait_reply(api, tid)
    assert [m["status"] for m in msgs] == ["done", "done"]


async def test_latest_messages_are_shown(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    from backend.app import improve_store as st

    ctx = api.c._transport.app.state.ctx
    for i in range(520):
        st.add_message(ctx, tid, "user", "discuss", "done", f"m{i}")
    r = (await api.get(f"{B}/targets/{tid}/messages")).json()
    assert len(r["messages"]) == 500 and r["messages"][-1]["text"] == "m519" and r["more"]
    older = (await api.get(f"{B}/targets/{tid}/messages", params={"before": r["messages"][0]["seq"]})).json()
    assert [m["text"] for m in older["messages"]] == [f"m{i}" for i in range(20)] and not older["more"]
    newer = (await api.get(f"{B}/targets/{tid}/messages", params={"after": r["messages"][-2]["seq"]})).json()
    assert [m["text"] for m in newer["messages"]] == ["m519"]


async def test_scheduler_sees_every_scheduled_target(api, fake):
    t, a = fake
    from backend.app import improve_store as st

    ctx = api.c._transport.app.state.ctx
    for i in range(205):
        st.open_target(ctx, {"kind": "workflow", "wfId": f"wf-x{i}"}, f"x{i}")
    tid = (await open_target(api))["id"]
    st.update_target(ctx, tid, schedule={"enabled": True, "everyHours": 1, "mode": "evaluate", "nextAt": 0})
    for i in range(205):  # newer than the scheduled one: it falls out of the capped list
        st.touch(ctx, st.open_target(ctx, {"kind": "workflow", "wfId": f"wf-y{i}"}, f"y{i}")["id"])
    assert tid not in {x["id"] for x in st.list_targets(ctx, None, None, None)}
    assert [x["id"] for x in st.scheduled_targets(ctx)] == [tid]


async def test_freshness_compares_version_and_digest(api, fake):
    t, a = fake
    tid, cid = await _recommended(api, t, a)
    assert improve_sessions.same_base({"digest": "d", "version": 1}, {"digest": "d", "version": "1"})
    assert not improve_sessions.same_base({"digest": "d", "version": "1"}, {"digest": "d", "version": "2"})
    assert not improve_sessions.same_base({"digest": "d"}, {"digest": "e"})
    cases = (await api.get(f"{B}/targets/{tid}/cases")).json()["cases"]
    assert cases[0]["last"] is not None
    t.version = 7  # same definition, another version (e.g. saved again)
    cases = (await api.get(f"{B}/targets/{tid}/cases")).json()["cases"]
    assert all(c.get("last") is None for c in cases)
    c = (await api.get(f"{B}/candidates/{cid}")).json()
    assert c["state"] == "stale"
    r = await api.post(f"{B}/candidates/{cid}/apply", json={"acceptRisk": True})
    assert r.json()["error"]["code"] in ("stale_target", "not_applicable")


def test_prompts_keep_instructions_whole():
    big = {"factor": 1, "steps": ["x" * 400] * 600}  # ~250k characters of definition
    cases = [{"id": f"c{i}", "title": f"case {i}", "holdout": False, "enabled": True,
              "input": {"text": "y" * 2500}, "criteria": [{"id": "c1", "kind": "judge", "text": "z" * 2500}]}
             for i in range(200)]
    snap = {"title": "T", "current": {"label": "v1"}, "execution": {"kind": "fixture", "available": True},
            "definition": big}
    target = {"ref": {"kind": "workflow"}}
    p = improve_agent.improve_prompt(target, snap, big, cases, {}, [], 1, "GUIDANCE-MARK " * 280,
                                     "GOAL-MARK " * 380, ["tried " * 2000])
    assert len(p) <= improve_agent.PROMPT_LIMIT - improve_agent.REPAIR_ROOM
    assert improve_agent.SAFETY in p and p.endswith(improve_agent.IMPROVE_FORMAT)
    assert p.count("GOAL-MARK") == 380 and p.count("GUIDANCE-MARK") == 280
    assert "DEFINITION (JSON):" in p and "CASE c0" in p and "EARLIER ITERATIONS" in p
    r = improve_agent.repair_prompt(p, ["problem " * 400] * 30)
    assert len(r) <= improve_agent.PROMPT_LIMIT and r.startswith(p)
    msgs = [{"role": "user", "status": "done", "text": "h" * 5000} for _ in range(50)]
    d = improve_agent.discussion_prompt(target, snap, cases, {}, [], msgs, "USER-ASKS " * 700, "discuss")
    assert len(d) <= improve_agent.PROMPT_LIMIT and improve_agent.SAFETY in d
    assert improve_agent.DISCUSS_FORMAT in d and d.endswith("USER-ASKS " * 700)
    j = improve_agent.judge_prompt(cases[0] | {"input": {"t": "q" * 200_000}}, [{"id": "c1", "text": "JUDGE-ME"}],
                                   {"execution": {}, "output": "o" * 200_000})
    assert len(j) <= improve_agent.PROMPT_LIMIT and "JUDGE-ME" in j and j.endswith('"<one sentence why>"}]}')


# ====================================================================== scoring re-review
async def test_cached_snapshot_never_marks_a_new_candidate_stale(api, fake, monkeypatch):
    t, a = fake
    monkeypatch.setattr(improve_sessions, "SNAP_TTL", 60.0)
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    assert (await api.get(f"{B}/targets/{tid}")).status_code == 200  # caches a read snapshot of version A
    t.definition, t.version = {"factor": 1, "steps": ["b"]}, 2  # version B saved meanwhile
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["b"]}})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "discuss"})
    s = await wait(api, r.json()["id"])
    cid = s["iterations"][0]["candidateId"]
    c = (await api.get(f"{B}/candidates/{cid}")).json()
    assert c["state"] == "proposed", c
    assert (await api.get(f"{B}/targets/{tid}/candidates")).json()["candidates"][0]["state"] == "proposed"
    t.definition, t.version = {"factor": 1, "steps": ["c"]}, 3  # a real change still makes it stale
    improve_sessions._SNAPS.clear()
    assert (await api.get(f"{B}/candidates/{cid}")).json()["state"] == "stale"


async def test_cancelled_apply_still_records_its_outcome(api, fake, monkeypatch):
    import threading

    t, a = fake
    tid, cid = await _recommended(api, t, a)
    gate, entered = threading.Event(), threading.Event()
    real = t.apply

    def slow_apply(*args):
        entered.set()
        gate.wait(5)
        return real(*args)
    monkeypatch.setattr(improve_targets, "apply", slow_apply)
    body = {"requestId": "ap-1"}
    task = asyncio.ensure_future(api.post(f"{B}/candidates/{cid}/apply", json=body))
    for _ in range(250):
        if entered.is_set():
            break
        await asyncio.sleep(0.02)
    task.cancel()  # the client goes away while the adapter writes
    await asyncio.sleep(0.1)
    assert (await api.get(f"{B}/candidates/{cid}")).json()["state"] == "applying"  # still reserved
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await task  # the cancellation is raised once the outcome is recorded
    for _ in range(250):
        c = (await api.get(f"{B}/candidates/{cid}")).json()
        if c["state"] != "applying":
            break
        await asyncio.sleep(0.02)
    assert c["state"] == "applied" and c["applied"]["version"] == "2" and len(t.applied) == 1
    hist = (await api.get(f"{B}/targets/{tid}/history")).json()["entries"]
    assert any(h["kind"] == "applied" for h in hist)
    r = await api.post(f"{B}/candidates/{cid}/apply", json=body)  # the retry gets the recorded answer
    assert r.status_code == 200 and r.json()["candidate"]["state"] == "applied" and len(t.applied) == 1


async def test_uncancellable_reraises_after_finishing():
    done = []

    async def work():
        await asyncio.sleep(0.05)
        done.append(1)
        return 5

    async def caller():
        return await improve_sessions.uncancellable(work())
    task = asyncio.ensure_future(caller())
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.1)
    assert done == [1]
    assert await improve_sessions.uncancellable(work()) == 5

    async def bad():
        raise ValueError("x")
    with pytest.raises(ValueError):
        await improve_sessions.uncancellable(bad())


async def test_schedule_tick_respects_concurrent_edits(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("one", 1, 1))
    await api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    app = api.c._transport.app
    from backend.app import improve_store as st

    ctx = app.state.ctx
    real = t.snapshot
    action = {"do": None}

    def snapshot(app_, ref, token, access):
        if access == "run" and action.get("do"):
            action.pop("do")(ctx)
        return real(app_, ref, token, access)
    monkeypatch.setattr(improve_targets, "snapshot", snapshot)

    def due():
        st.update_target(ctx, tid, schedule={**st.get_target(ctx, tid)["schedule"], "nextAt": 0})
    # removed during the tick: it stays removed
    due()
    action["do"] = lambda c: st.update_target(c, tid, schedule=None)
    started = await improve_sessions.schedule_tick(app)
    assert st.get_target(ctx, tid)["schedule"] is None
    for sid in started:
        await wait(api, sid)
    # edited during the tick: the user's settings stay, the run is still recorded
    await api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    due()
    action["do"] = lambda c: st.update_target(c, tid, schedule={**st.get_target(c, tid)["schedule"],
                                                                "everyHours": 48, "nextAt": 123.0})
    started = await improve_sessions.schedule_tick(app)
    sch = st.get_target(ctx, tid)["schedule"]
    assert sch["everyHours"] == 48 and sch["nextAt"] == 123.0
    assert started and sch["lastSessionId"] == started[0]
    await wait(api, started[0])


async def test_schedule_retries_after_execution_errors(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("one", 1, 1))
    await api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    app = api.c._transport.app
    from backend.app import improve_store as st

    ctx = app.state.ctx

    async def broken(*args):
        raise ApiError(503, "runner_down", "the runner is down")
    monkeypatch.setattr(improve_targets, "execute", broken)

    def due():
        st.update_target(ctx, tid, schedule={**st.get_target(ctx, tid)["schedule"], "nextAt": 0})
    due()
    first = (await improve_sessions.schedule_tick(app))[0]
    s = await wait(api, first)
    assert s["status"] == "completed" and s["baseline"]["training"]["error"] == 1
    due()
    again = await improve_sessions.schedule_tick(app)  # same version and cases, but it errored: run again
    assert len(again) == 1 and again[0] != first
    await wait(api, again[0])


async def test_best_moves_only_on_measurable_fixes(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    await add(api, tid, case("boom", 9, 18))
    real = t.execute

    async def execute(app, ref, token, definition, case_input):
        if case_input["inputs"]["x"] == 9 and definition["factor"] == 1:
            raise ApiError(400, "bad_input", "baseline cannot run this")
        return await real(app, ref, token, definition, case_input)
    monkeypatch.setattr(improve_targets, "execute", execute)
    a.replies.append({"reply": "a", "definition": {"factor": 2, "steps": ["a"]}})  # error → pass only
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot", "maxIterations": 1})
    s = await wait(api, r.json()["id"])
    assert s["bestCandidateId"] is None and s["outcome"]["verdict"] == "no-improvement"


async def test_best_is_not_replaced_by_a_trade(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("two", 1, 2))
    await add(api, tid, case("three", 1, 3))
    await add(api, tid, case("six", 2, 6))
    a.replies += [{"reply": "a", "definition": {"factor": 2, "steps": ["a"]}},   # fixes "two"
                  {"reply": "a", "definition": {"factor": 3, "steps": ["a"]}}]   # fixes two others, breaks "two"
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot", "maxIterations": 2})
    s = await wait(api, r.json()["id"])
    assert len(s["iterations"]) == 2
    assert s["bestCandidateId"] == s["iterations"][0]["candidateId"]
    assert "of the best so far" in s["iterations"][1]["note"]


async def test_judge_turns_count_for_admission(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    judged = {"kind": "judge", "text": "the answer is polite"}
    for i in range(20):
        await add(api, tid, case(f"j{i}", 1, 1) | {"criteria": [judged]})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "too_many_cases"
    assert "41 agent turns" in r.json()["error"]["message"]
    r = await api.post(f"{B}/targets/{tid}/evaluate", json={})
    assert r.status_code == 202  # 20 judge turns fit an evaluation
    await wait(api, r.json()["id"])
    tr = [{"criteria": [judged]}] * 19
    assert improve_sessions.needs(tr, [], "autopilot") == (38, 39)
    assert improve_sessions.needs(tr, [{"criteria": [judged]}], "autopilot") == (40, 41)
    assert improve_sessions.needs(tr, [], "candidate") == (38, 38)


def test_numbers_compare_exactly():
    big = 2 ** 63
    assert not ev.same(big + 1, big) and ev.same(big, big) and ev.same(1, 1.0)
    assert ev.same(10 ** 400, 10 ** 400) and not ev.same(10 ** 400, 10 ** 400 + 1)
    assert not ev.same(True, 1) and not ev.same(0, False) and ev.same(False, False)
    assert ev._num(float("nan")) is None and ev._num(True) is None and ev._num(10 ** 400) == 10 ** 400
    res = {"execution": {"status": "completed"}, "output": {"n": 10 ** 400, "m": big + 1}, "exit": 1}

    def v(path, op, exp):
        return ev.score_criterion(ev.criterion({"kind": "output", "path": path, "op": op, "expected": exp}, "c", 1),
                                  res)["verdict"]
    assert v("n", "gte", 1e308) == "pass" and v("n", "lte", 1e308) == "fail"
    assert v("m", "gte", big + 1) == "pass" and v("m", "lte", big) == "fail" and v("m", "equals", big) == "fail"
    assert ev.score_criterion(ev.criterion({"kind": "exit", "expected": "1"}, "c", 1), res)["verdict"] == "fail"
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ApiError):
            ev.criterion({"kind": "output", "path": "n", "op": "gte", "expected": bad}, "c", 1)
        with pytest.raises(ApiError):
            ev.criterion({"kind": "max-usage", "metric": "tokens", "limit": bad}, "c", 1)


async def test_concurrent_receipts_are_not_flaky(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    await add(api, tid, case("four", 1, 4))
    t.delay = 0.05
    for round_ in range(5):
        body = {"includeHoldouts": True, "requestId": f"ev-{round_}"}
        rs = await asyncio.gather(*(api.post(f"{B}/targets/{tid}/evaluate", json=body) for _ in range(8)))
        assert {r.status_code for r in rs} == {202}, [r.text for r in rs]
        assert len({r.json()["id"] for r in rs}) == 1
        await wait(api, rs[0].json()["id"])
        body = {"text": f"question {round_}", "requestId": f"msg-{round_}"}
        rs = await asyncio.gather(*(api.post(f"{B}/targets/{tid}/messages", json=body) for _ in range(8)))
        assert {r.status_code for r in rs} == {202}, [r.text for r in rs]
        assert len({r.json()["reply"]["id"] for r in rs}) == 1
        await wait_reply(api, tid)
    sessions = (await api.get(f"{B}/targets/{tid}/sessions")).json()["sessions"]
    assert len(sessions) == 5
    msgs = (await api.get(f"{B}/targets/{tid}/messages")).json()["messages"]
    assert len([m for m in msgs if m["role"] != "system"]) == 10
    # a first attempt that fails releases its claim: a concurrent repeat runs it again instead of failing
    calls = {"n": 0}
    real = improve_agent.availability

    def flaky(ctx):
        calls["n"] += 1
        return {"available": False, "reason": "busy", "providers": []} if calls["n"] == 1 else real(ctx)
    monkeypatch.setattr(improve_agent, "availability", flaky)
    body = {"text": "flaky", "requestId": "msg-flaky"}
    rs = await asyncio.gather(*(api.post(f"{B}/targets/{tid}/messages", json=body) for _ in range(3)))
    codes = sorted(r.status_code for r in rs)
    assert 202 in codes and set(codes) <= {202, 409}, [r.text for r in rs]
    assert len({r.json()["reply"]["id"] for r in rs if r.status_code == 202}) == 1


async def test_draft_token_on_apply(api, fake, monkeypatch):
    t, a = fake
    tid, cid = await _recommended(api, t, a)
    # no draft: overwriteDraft is not passed on (a draft saved meanwhile is refused by the adapter's write)
    real = t.apply

    def draft_appears(*args):
        t.draft = True
        return real(*args)
    monkeypatch.setattr(improve_targets, "apply", draft_appears)
    r = await api.post(f"{B}/candidates/{cid}/apply", json={"overwriteDraft": True, "draftToken": "dr-1"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "draft_pending"
    assert r.json()["error"]["details"]["current"]["draftToken"] == "dr-1" and t.overwrites == [False]
    assert (await api.get(f"{B}/candidates/{cid}")).json()["state"] == "recommended"
    monkeypatch.setattr(improve_targets, "apply", real)
    # the draft is saved again after the user confirmed it: another token, refused by the adapter in its write
    t.draft_token = "dr-2"
    snap = improve_targets.snapshot

    def moving(app, ref, token, access):
        out = snap(app, ref, token, access)
        if access == "apply":
            t.draft_token = "dr-3"
        return out
    monkeypatch.setattr(improve_targets, "snapshot", moving)
    r = await api.post(f"{B}/candidates/{cid}/apply", json={"overwriteDraft": True, "draftToken": "dr-2"})
    assert r.json()["error"]["code"] == "draft_pending" and t.overwrites[-1] == "dr-2" and t.applied == []
    monkeypatch.setattr(improve_targets, "snapshot", snap)
    # an adapter that gives no token for its draft: the literal overwriteDraft true is the consent
    t.draft_token = None
    r = await api.post(f"{B}/candidates/{cid}/apply", json={"overwriteDraft": True})
    assert r.status_code == 200, r.text
    assert t.overwrites[-1] is True and len(t.applied) == 1


# ====================================================================== persistence re-review
async def _cancel_inside(api, monkeypatch, name, request):
    """Start `request`, cancel it while improve_store.`name` is committing in its thread, then let it commit."""
    import threading

    from backend.app import improve_store as st

    gate, entered = threading.Event(), threading.Event()
    real = getattr(st, name)

    def slow(*args, **kw):
        entered.set()
        gate.wait(5)
        return real(*args, **kw)
    monkeypatch.setattr(st, name, slow)
    task = asyncio.ensure_future(request())
    for _ in range(250):
        if entered.is_set():
            break
        await asyncio.sleep(0.02)
    assert entered.is_set()
    task.cancel()
    await asyncio.sleep(0.05)
    monkeypatch.setattr(st, name, real)
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_apply_cancelled_while_reserving_is_settled(api, fake, monkeypatch):
    t, a = fake
    tid, cid = await _recommended(api, t, a)
    await _cancel_inside(api, monkeypatch, "reserve_candidate",
                         lambda: api.post(f"{B}/candidates/{cid}/apply", json={}))  # no requestId
    for _ in range(250):
        c = (await api.get(f"{B}/candidates/{cid}")).json()
        if c["state"] != "applying":
            break
        await asyncio.sleep(0.02)
    assert c["state"] == "applied" and len(t.applied) == 1  # never stranded in "applying"


async def test_receipt_claim_cancelled_while_committing_is_not_stranded(api, fake, monkeypatch):
    t, a = fake
    tid = (await open_target(api))["id"]
    body = case("four", 1, 4) | {"requestId": "claim-1"}
    await _cancel_inside(api, monkeypatch, "receipt_claim",
                         lambda: api.post(f"{B}/targets/{tid}/cases", json=body))
    started = asyncio.get_running_loop().time()
    r = await api.post(f"{B}/targets/{tid}/cases", json=body)  # no 30 s wait, no request_in_progress
    assert r.status_code == 201, r.text
    assert asyncio.get_running_loop().time() - started < 5
    cases = (await api.get(f"{B}/targets/{tid}/cases")).json()["cases"]
    assert [c["id"] for c in cases] == [r.json()["id"]]


async def test_candidate_check_counts_only_missing_baseline_judgments(api, fake):
    t, a = fake
    tid = (await open_target(api))["id"]
    judged = {"kind": "judge", "text": "the answer is polite"}
    first = await add(api, tid, case("four", 1, 4) | {"criteria": case("four", 1, 4)["criteria"] + [judged]})
    for i in range(20):
        await add(api, tid, case(f"j{i}", 1, 1) | {"criteria": [judged]})
    a.replies.append({"reply": "a", "definition": {"factor": 4, "steps": ["a"]}})
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "discuss"})  # caches the 21 baseline results
    assert r.status_code == 202, r.text
    s = await wait(api, r.json()["id"])
    cid = s["iterations"][0]["candidateId"]
    r = await api.post(f"{B}/candidates/{cid}/evaluate", json={})  # 21 runs, 21 judge turns: admitted
    assert r.status_code == 202, r.text
    s = await wait(api, r.json()["id"])
    assert s["status"] == "completed", s
    # a case edited since: its baseline is missing again and is counted (22 turns still fit)
    await api.put(f"{B}/cases/{first['id']}", json={"generation": first["generation"], "title": "four again"})
    r = await api.post(f"{B}/candidates/{cid}/evaluate", json={})
    assert r.status_code in (202, 409), r.text
    if r.status_code == 202:
        await wait(api, r.json()["id"])
    tr = [{"id": f"c{i}", "criteria": [judged]} for i in range(21)]
    assert improve_sessions.needs(tr, [], "candidate") == (42, 42)
    assert improve_sessions.needs(tr, [], "candidate", {f"c{i}" for i in range(21)}) == (21, 21)
    assert improve_sessions.needs(tr, [], "candidate", {f"c{i}" for i in range(19)}) == (23, 23)
