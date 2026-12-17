"""The shapes the discussion's agent is taught (`discussion.PROPOSE`, `discussion.PATTERNS`) are what the platform runs: every pattern
realises with no error, a task (action) node and the control flow of the patterns run with the deterministic local
Model, and the discussion's own checks catch what the validator lets pass (a step reading what a later step writes, an
older pin moved by an unrelated change). No CLI is called."""
import copy

import pytest

from backend.app.studio import discussion, service
from studio_support import Studio


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Patterns")
    yield s
    s.close()


def _wf(st, name=None):
    return st.draft("workflow", name or st.key("W"))["definition"]


def _preview(st, design, base=None, target=None, def_id=None):
    return st.w(discussion.preview, st.actor, st.project, def_id or _wf(st), copy.deepcopy(design),
                base or service.empty_body("workflow"), None, target)


@pytest.mark.parametrize("name", list(discussion.PATTERNS))
def test_every_pattern_the_agent_is_shown_is_a_valid_design(st, name):
    res = _preview(st, discussion.PATTERNS[name])
    assert service.errors_of(res["diagnostics"]) == [], res["diagnostics"]
    assert [a["change"] for a in res["agents"]] == ["new"] * len(discussion.PATTERNS[name]["agents"])


def test_the_prompt_explains_actions_slots_routing_and_keeping_the_graph(st):
    caps = st.r(discussion._capabilities, st.actor, st.project, "none")
    tasks = {h["handler"]: h for h in caps["handlers"] if h["kind"] == "task"}
    # an action is listed with its ports, outcomes and effect; a granted input says so
    assert tasks["core.add@1"]["effect"] == "none" and tasks["core.add@1"]["outcomes"] == {"done": ["value"]}
    assert tasks["core.add@1"]["inputs"] == {"left": "Integer", "right": "Integer"}
    w = tasks["core.authorized-write@1"]
    assert w["effect"] == "write" and w["inputs"]["approval"] == {"type": "Boolean", "grant": "approve"}
    text = discussion.PROPOSE % {"pick": discussion.PICK}
    for phrase in ('"feedback": {"<repeat target>"', "budget_exhausted", "Never add an Agent to compute",
                   "revise and check again only when they ask", "agent:<Name>@r<N>", "keep everything else as it is",
                   '"effect"', "never receives a value a later step produces"):
        assert phrase in text, phrase


def test_a_task_action_and_the_patterns_control_flow_run(st):
    """The two-check pattern with a deterministic action between: Add counts the words of nothing (left + right),
    the Branches route on the checkers' Booleans, the joins give the End one value; the local Model answers."""
    d = copy.deepcopy(discussion.PATTERNS["two checks must both pass; on a failure the problems are returned (no retry)"])
    wf = d["workflow"]
    wf["data"] |= {"one": {"type": "Integer", "literal": 1}, "two": {"type": "Integer"}}
    wf["nodes"]["Write"]["next"] = {"done": {"node": "Count"}}
    wf["nodes"]["Count"] = {"kind": "task", "handler": "core.add@1", "in": {"left": "one", "right": "one"},
                            "out": {"value": "two"}, "next": {"done": {"node": "Accuracy"}}}
    wf["nodes"]["End"]["in"]["count"] = "two"
    wf["nodes"]["End"]["out"]["count"] = "out_count"
    wf["data"]["out_count"] = {"type": "Integer"}
    draft = st.draft("workflow", "Checked")
    def_id = draft["definition"]
    res = _preview(st, d, def_id=def_id)
    assert service.errors_of(res["diagnostics"]) == []
    assert "Add Count: Action core.add@1 (done → Accuracy)" in [x["text"] for x in res["diff"]]
    # realised for real, saved and frozen, then run
    out = st.w(discussion.realise, st.actor, st.project, def_id, d, service.empty_body("workflow"), None)
    st.save(draft, out["body"])
    rev = st.freeze(draft)["revision"]
    rid = st.launch(rev, {"question": st.input("question", "Text", "Q?"), "notes": st.input("notes", "Text", "N.")})
    run = st.run(rid)
    assert run["status"] == "completed", run
    got = st.outputs(rid)
    assert got["count"] == 2 and got["status"] in ("passed", "failed") and isinstance(got["result"], str)


def test_a_step_reading_what_a_later_step_writes_is_an_error_of_the_design(st):
    """What a live design did: the Writer got an optional notes port bound to the Reviewer's output, no Loop, no slot.
    The validator accepts an optional port with nothing on its path; the discussion does not."""
    d = copy.deepcopy(discussion.PATTERNS["steps one after another"])
    d["agents"][0]["interface"]["inputs"]["earlier_problems"] = {"type": "Text", "required": False}
    d["workflow"]["nodes"]["Write"]["in"]["earlier_problems"] = "acc_problems"
    res = _preview(st, d)
    bad = [x for x in res["diagnostics"] if x["code"] == "reads_later_output"]
    assert len(bad) == 1 and bad[0]["path"] == "nodes.Write.in.earlier_problems" and "slot" in bad[0]["repair"]
    # inside a Loop as well: a step of the round never reads what a later step of the same round writes
    d = copy.deepcopy(discussion.PATTERNS["revise until both checks pass, at most 3 rounds (the notes reach the next round through slots)"])
    d["agents"][0]["interface"]["inputs"]["style_now"] = {"type": "Text", "required": False}
    d["workflow"]["nodes"]["Revise"]["nodes"]["Write"]["in"]["style_now"] = "sty_problems"
    bad = [x for x in _preview(st, d)["diagnostics"] if x["code"] == "reads_later_output"]
    assert [x["path"] for x in bad] == ["nodes.Revise.nodes.Write.in.style_now"]


def test_pins_are_shown_by_name_and_revision_and_an_older_pin_is_kept_or_flagged(st):
    d = copy.deepcopy(discussion.PATTERNS["steps one after another"])
    def_id = _wf(st, "Pinned")
    r1 = st.w(discussion.realise, st.actor, st.project, def_id, d, service.empty_body("workflow"), None)
    base1 = r1["body"]
    # the Writer gets r2 elsewhere (an unrelated change): this workflow still pins r1
    writer = next(a for a in r1["agents"] if a["name"] == "Writer")
    from backend.app.studio import quickagent
    st.w(quickagent.apply_agent, st.actor, writer["definition"], {"baseRevision": writer["revision"],
                                                                  "instructions": "Write it shorter."})
    agents = st.r(discussion._agents, st.actor, st.project)
    shown = st.r(discussion._named, st.project, base1, agents)
    assert shown["nodes"]["Write"]["handler"] == "agent:Writer@r1"
    assert shown["nodes"]["Accuracy"]["handler"] == "agent:Accuracy check"
    # an unrelated edit that keeps the pin as shown keeps r1 exactly
    edit = {"agents": [], "workflow": copy.deepcopy(shown)}
    edit["workflow"]["nodes"]["End"]["in"]["question"] = "question"
    edit["workflow"]["nodes"]["End"]["out"]["question"] = "out_question"
    edit["workflow"]["data"]["out_question"] = {"type": "Text"}
    res = _preview(st, edit, base=base1, def_id=def_id)
    assert service.errors_of(res["diagnostics"]) == []
    assert res["body"]["nodes"]["Write"]["handler"] == base1["nodes"]["Write"]["handler"]
    assert res["identities"]["writer@r1"]["number"] == 1
    # one that drops the pin moves the step to r2: a warning names it, unless that step is the one asked about
    edit["workflow"]["nodes"]["Write"]["handler"] = "agent:Writer"
    res = _preview(st, edit, base=base1, def_id=def_id)
    moved = [x for x in res["diagnostics"] if x["code"] == "pin_moved"]
    assert len(moved) == 1 and moved[0]["severity"] == "warning" and "r1 and now pins r2" in moved[0]["message"]
    assert "Change Write: Agent Writer r1 → Agent Writer r2" in [x["text"] for x in res["diff"]]
    assert not [x for x in _preview(st, edit, base=base1, def_id=def_id, target="Write")["diagnostics"]
                if x["code"] == "pin_moved"]
    # a pin of a revision the Agent does not have is an error at its handler
    edit["workflow"]["nodes"]["Write"]["handler"] = "agent:Writer@r7"
    bad = [x for x in _preview(st, edit, base=base1, def_id=def_id)["diagnostics"] if x["code"] == "unknown_agent"]
    assert bad and bad[0]["path"] == "nodes.Write.handler"


def test_the_revision_loop_pattern_runs_and_carries_the_notes_in_its_slots(st):
    d = copy.deepcopy(discussion.PATTERNS["revise until both checks pass, at most 3 rounds (the notes reach the next round through slots)"])
    draft = st.draft("workflow", "Revised")
    out = st.w(discussion.realise, st.actor, st.project, draft["definition"], d, service.empty_body("workflow"), None)
    assert service.errors_of(out["diagnostics"]) == []
    st.save(draft, out["body"])
    rid = st.launch(st.freeze(draft)["revision"], {"question": st.input("question", "Text", "Q?"),
                                                   "notes": st.input("notes", "Text", "N.")})
    run = st.run(rid)
    assert run["status"] == "completed", run
    got = st.outputs(rid)
    assert got["reason"] in ("accepted", "budget_exhausted") and isinstance(got["answer"], str)
