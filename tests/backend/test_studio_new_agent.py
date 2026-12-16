"""＋ New Agent in a project's Designer (`studio/quickagent.py`): a project Agent made, frozen and placeable in one
request, the inspector's Apply (next revision, generated Skill following the ports, stale base refused), a failure that
leaves nothing behind, and two such Agents wired Reader -> Checker -> Text End (flat and inside a Loop) that freeze and
run on the local expression provider, before and after a restart. Isolated store, fake provider only."""
import pytest

from backend.app.errors import ApiError
from backend.app.studio import quickagent as qa, service
from studio_support import Studio

READER = {"inputs": {"question": "Text", "evidence": "Text"}, "outputs": {"answer": "Text"},
          "outcomes": {"done": ["answer"]}}
CHECKER = {"inputs": {"question": "Text", "answer": "Text"}, "outputs": {"verdict": "Text", "ok": "Boolean"},
           "outcomes": {"done": ["verdict", "ok"]}}


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


def new(st, **body):
    return st.w(qa.create_agent, st.actor, st.project, dict(body, requestId=st.key("na")))


def apply(st, a, **body):
    return st.w(qa.apply_agent, st.actor, a["definition"], dict(body, requestId=st.key("ap"), baseRevision=a["revision"]))


def items(st, kind):
    return [i for i in st.r(service.catalog, st.actor, st.project) if i["kind"] == kind]


def palette_handlers(st):
    return {h["name"] for h in st.r(service.palette, st.actor, st.project)["handlers"]}


def skill_meta(st, rev):
    return st.r(service.get_revision, st.actor, rev)["skill"]["meta"]


def reader_checker(st):
    r, c = new(st, name="Reader"), new(st, name="Checker")
    r = apply(st, r, interface=READER, instructions="Answer the question from the evidence.")
    c = apply(st, c, interface=CHECKER, instructions="Check the answer against the question.")
    return r, c


def flat_graph(r, c):
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Reader", "returns": ["completed"],
            "data": {"question": {"type": "Text", "input": "question"}, "evidence": {"type": "Text", "input": "evidence"},
                     "answer": {"type": "Text"}, "verdict": {"type": "Text"}, "ok": {"type": "Boolean"},
                     "text": {"type": "Text"}},
            "nodes": {
                "Reader": {"kind": "agent", "handler": r["handler"], "in": {"question": "question", "evidence": "evidence"},
                           "out": {"answer": "answer"}, "next": {"done": {"node": "Checker"}}},
                "Checker": {"kind": "agent", "handler": c["handler"], "in": {"question": "question", "answer": "answer"},
                            "out": {"verdict": "verdict", "ok": "ok"}, "next": {"done": {"node": "End"}}},
                "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "verdict"}, "out": {"text": "text"}}}}


def loop_graph(r, c):
    """Reader then Checker inside a Loop: Checker's ok exits `checked` (true) or repeats at Reader (false)."""
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Review", "returns": ["completed"],
            "data": {"question": {"type": "Text", "input": "question"}, "evidence": {"type": "Text", "input": "evidence"},
                     "r_verdict": {"type": "Text"}, "why": {"type": "ExitReason"}, "text": {"type": "Text"}},
            "nodes": {
                "Review": {"kind": "loop", "entry": "Reader", "maxIterations": 2, "iteration": "round", "slots": {},
                           "data": {"round": {"type": "Iteration"}, "answer": {"type": "Text"}, "verdict": {"type": "Text"},
                                    "ok": {"type": "Boolean"}, "case": {"type": "Text"}},
                           "nodes": {
                               "Reader": {"kind": "agent", "handler": r["handler"], "in": {"question": "question", "evidence": "evidence"},
                                          "out": {"answer": "answer"}, "next": {"done": {"node": "Checker"}}},
                               "Checker": {"kind": "agent", "handler": c["handler"], "in": {"question": "question", "answer": "answer"},
                                           "out": {"verdict": "verdict", "ok": "ok"}, "next": {"done": {"node": "Gate"}}},
                               "Gate": {"kind": "branch", "in": {"selector": "ok"}, "out": {"selected": "case"},
                                        "next": {"true": {"exit": "checked"}, "false": {"repeat": "Reader"}}}},
                           "publish": {"checked": {"text": "verdict"}, "budget_exhausted": {"text": "verdict"}},
                           "out": {"text": "r_verdict", "reason": "why"},
                           "next": {"checked": "End", "budget_exhausted": "End"}},
                "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "r_verdict"}, "out": {"text": "text"}}}}


def run_text(st, rev):
    ins = {"question": st.input("question", "Text", "Who maintains the wiki?"),
           "evidence": st.input("evidence", "Text", "Ops maintains it.")}
    rid = st.launch(rev, ins)
    run = st.run(rid)
    assert run["status"] == "completed", run
    return st.outputs(rid)["text"]


def test_new_agent_is_frozen_placeable_and_reuses_the_shared_model(st):
    a = new(st)
    assert (a["name"], a["number"], a["handler"]) == ("Agent", 1, f"agent.{a['revision']}")
    assert a["generatedSkill"] is True and a["body"]["interface"] == qa.DEFAULT_IFACE
    assert [m["kind"] for m in a["made"]] == ["model", "skill"]
    b = new(st)
    named = new(st, name="Checker")
    assert (b["name"], named["name"]) == ("Agent 2", "Checker")
    assert [m["kind"] for m in b["made"]] == ["skill"]  # the Model is shared, not made again
    assert a["body"]["model"] == b["body"]["model"] == named["body"]["model"]
    assert len({a["body"]["skill"], b["body"]["skill"], named["body"]["skill"]}) == 3
    assert [m["name"] for m in items(st, "model")] == [qa.MODEL_NAME]
    assert {a["handler"], b["handler"], named["handler"]} <= palette_handlers(st)
    with pytest.raises(ApiError) as e:
        new(st, name="Checker")
    assert e.value.code == "name_taken"
    assert sorted(i["name"] for i in items(st, "agent")) == ["Agent", "Agent 2", "Checker"]


def test_new_agent_request_id_is_answered_once(st):
    body = {"requestId": "same"}
    one = st.w(qa.create_agent, st.actor, st.project, body)
    again = st.w(qa.create_agent, st.actor, st.project, body)
    assert again["replayed"] and again["definition"] == one["definition"]
    assert len(items(st, "agent")) == 1
    with pytest.raises(ApiError) as e:
        st.w(qa.create_agent, st.actor, st.project, {"requestId": "same", "name": "Other"})
    assert e.value.code == "request_conflict"


def test_apply_freezes_the_next_revision_and_regenerates_the_skill(st):
    a = new(st)
    r = apply(st, a, name="Reader", interface=READER, instructions="Read.")
    assert (r["name"], r["number"], r["definition"]) == ("Reader", 2, a["definition"])
    assert r["body"]["interface"] == READER and r["body"]["instructions"] == "Read."
    assert r["body"]["skill"] != a["body"]["skill"] and r["generatedSkill"]
    meta = skill_meta(st, r["body"]["skill"])
    assert meta["parameters"] == ["question", "evidence"] and set(meta["outputs"]) == {"answer"}
    skills = items(st, "skill")
    assert len(skills) == 1 and skills[0]["name"] == "Reader skill" and len(skills[0]["revisions"]) == 2
    assert r["handler"] in palette_handlers(st) and a["handler"] not in palette_handlers(st)
    # the edited revision stays as it was: a workflow that pins r1 keeps r1
    assert st.r(service.get_revision, st.actor, a["revision"])["body"]["interface"] == qa.DEFAULT_IFACE
    with pytest.raises(ApiError) as e:
        apply(st, a, instructions="lost update")
    assert e.value.code == "stale_revision" and e.value.details["number"] == 2
    view = st.r(qa.agent_view, st.actor, a["definition"], a["revision"])
    assert view["number"] == 1 and view["latest"]["number"] == 2


def test_apply_with_a_project_skill_keeps_that_skill(st):
    a = new(st)
    own = st.skill("Own skill", "---\nname: own-skill\ndescription: Own.\nparameters: []\noutputs:\n  result: '\"fixed\"'\n---\n# Own\n")
    b = apply(st, a, skill=own["revision"])
    assert b["body"]["skill"] == own["revision"] and b["generatedSkill"] is False
    c = apply(st, b, instructions="Still own.")
    assert c["body"]["skill"] == own["revision"]
    d = apply(st, c, skill=qa.GENERATED)
    assert d["generatedSkill"] is True


def test_a_failure_leaves_nothing_behind(st):
    a = new(st)
    before = (len(items(st, "skill")[0]["revisions"]), len(items(st, "agent")[0]["revisions"]))
    with pytest.raises(ApiError) as e:
        apply(st, a, interface={"inputs": {}, "outputs": {"x": "NoSuchType"}, "outcomes": {"done": ["x"]}})
    assert e.value.status == 422
    with pytest.raises(ApiError):
        apply(st, a, interface={"inputs": {}, "outputs": {"x": "Text"}, "outcomes": {}})
    with pytest.raises(ApiError):
        apply(st, a, name="bad/name")
    assert (len(items(st, "skill")[0]["revisions"]), len(items(st, "agent")[0]["revisions"])) == before
    assert items(st, "agent")[0]["name"] == "Agent"
    with pytest.raises(ApiError):
        new(st, name="")
    assert len(items(st, "agent")) == 1 and len(items(st, "skill")) == 1


def test_reader_and_checker_wired_to_text_end_run_and_survive_a_restart(st):
    r, c = reader_checker(st)
    d = st.draft("workflow", "Wiki reader", flat_graph(r, c))
    assert not [x for x in st.validate(d)["diagnostics"] if x.get("severity", "error") == "error"]
    w = st.freeze(d)
    text = run_text(st, w["revision"])
    assert text == "Checker verdict: Who maintains the wiki? | Reader answer: Who maintains the wiki? | Ops maintains it."
    st.restart()
    assert run_text(st, w["revision"]) == text
    assert {r["handler"], c["handler"]} <= palette_handlers(st)
    assert st.r(qa.agent_view, st.actor, r["definition"])["body"]["interface"] == READER


def test_reader_and_checker_inside_a_loop(st):
    r, c = reader_checker(st)
    d = st.draft("workflow", "Wiki reader loop", loop_graph(r, c))
    errs = [x for x in st.validate(d)["diagnostics"] if x.get("severity", "error") == "error"]
    assert not errs, errs
    w = st.freeze(d)
    assert run_text(st, w["revision"]).startswith("Checker verdict: Who maintains the wiki?")


async def test_routes(api):
    from test_studio_routes import Http, init
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Blank", "requestId": "p1"}))["project"]
    a = await h.ok("post", f"/projects/{p}/agents", {"requestId": "n1"})
    assert a["name"] == "Agent" and a["handler"].startswith("agent.")
    pal = await h.ok("get", f"/projects/{p}/palette")
    assert a["handler"] in {x["name"] for x in pal["handlers"]}
    v = await h.ok("get", f"/agents/{a['definition']}")
    assert v["revision"] == a["revision"] and v["generatedSkill"]
    b = await h.ok("post", f"/agents/{a['definition']}/apply", {"requestId": "a1", "baseRevision": a["revision"],
                                                                 "name": "Reader", "interface": READER})
    assert b["number"] == 2 and b["name"] == "Reader"
    stale = await h.api.post(f"{h.base}/agents/{a['definition']}/apply", json={"requestId": "a2", "baseRevision": a["revision"]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_revision"
