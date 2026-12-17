"""New Project / Agent (`studio/planner.py`): requirements discussed with the host's agent CLI, clarifying questions
answered by choosing or typing, a plan of a whole project (two workflows sharing Agents) generated from the
conversation (an invalid one sent back with its diagnostics), previewed with nothing stored, then created as a
project with frozen Agents and saved workflow drafts that freeze and run. The CLI is the fake opencode of
tests/fakes (replies queued, prompts recorded): no live call."""
import asyncio
import json

from backend.app.studio import store
from test_studio_discussion import ANSWERER, CHECKER, EDITOR, LIVE, _queue, _state, _turns, wiki_graph
from test_studio_routes import Http, init

NEEDS = ("A project for our support team: answer customer questions from our documents with the sources, and a "
         "separate check of a draft reply before it is sent.")

SUMMARY = {"name": "Reply checker", "instructions": "Check the reply against the documents: ok when every claim is in them.",
           "interface": {"inputs": {"reply": "Text", "documents": "Text"}, "outputs": {"problems": "Text", "ok": "Boolean"},
                         "outcomes": {"done": ["problems", "ok"]}}}


def check_graph():
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Check", "returns": ["completed"],
            "data": {"reply": {"type": "Text", "input": "reply"}, "documents": {"type": "Text", "input": "documents"},
                     "problems": {"type": "Text"}, "ok": {"type": "Boolean"}, "r_problems": {"type": "Text"},
                     "r_ok": {"type": "Boolean"}},
            "nodes": {"Check": {"kind": "agent", "handler": "agent:Reply checker",
                                "in": {"reply": "reply", "documents": "documents"},
                                "out": {"problems": "problems", "ok": "ok"}, "next": {"done": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.project@1", "in": {"problems": "problems", "ok": "ok"},
                              "out": {"problems": "r_problems", "ok": "r_ok"}}}}


def plan(first=None):
    return {"reply": "Two workflows: Answer questions (an Answerer, a Fact checker, an Editor) and Check a reply.",
            "assumptions": ["documents are pasted as text"],
            "project": {"name": "Support desk", "summary": "Answers and checks customer replies."},
            "agents": [ANSWERER, CHECKER, EDITOR, SUMMARY],
            "workflows": [{"name": "Answer questions", "purpose": "Answer from the documents.", "workflow": first or wiki_graph()},
                          {"name": "Check a reply", "purpose": "Check a draft reply.", "workflow": check_graph()}]}


async def _wait_p(h, thread, n):
    for _ in range(400):
        t = await h.ok("get", f"/planner/threads/{thread}")
        if len(t["messages"]) >= n and t["messages"][n - 1]["status"] != "pending":
            return t, t["messages"][n - 1]
        await asyncio.sleep(0.05)
    raise AssertionError(t)


async def _say(h, thread, text, mode="discuss", answers=None):
    r = await h.ok("post", f"/planner/threads/{thread}/messages",
                   {"text": text, "mode": mode, **({"answers": answers} if answers else {}), "requestId": h.key("m")},
                   status=(202,))
    t = await h.ok("get", f"/planner/threads/{thread}")
    return await _wait_p(h, thread, next(i for i, m in enumerate(t["messages"]) if m["message"] == r["answer"]) + 1)


async def _projects(h):
    return [p["name"] for p in (await h.ok("get", "/projects"))["projects"]]


async def test_a_project_is_planned_from_requirements_and_answers_then_created_and_run(api, settings):
    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    st = await h.ok("get", "/planner")
    assert st["available"] and "opencode" in st["providers"] and st["threads"] == []
    t = (await h.ok("post", "/planner/threads", {**LIVE, "requestId": "t1"}))["thread"]
    # 1. requirements: the agent asks clarifying questions with choices
    _queue({"reply": "I can build that. The Agents cannot search your documents: you paste them when you run it.",
            "questions": [{"question": "Who double-checks the answer?", "choices": ["Another agent", "Me"], "multiple": False},
                          {"question": "What should the answer include?", "choices": ["Sources", "Disagreements", "A short summary"],
                           "multiple": True},
                          "Anything else?"],
            "ready": False})
    _, a1 = await _say(h, t, NEEDS)
    assert a1["status"] == "done" and "cannot search" in a1["text"]
    qs = a1["meta"]["questions"]
    assert [q["id"] for q in qs] == ["q1", "q2", "q3"] and qs[1]["multiple"] and qs[2]["choices"] == []
    p1 = _turns()[-1]["prompt"]
    assert NEEDS in p1 and "MODE: discuss" in p1 and "NO tools" in p1 and "core.approval@1" in p1
    view = await h.ok("get", f"/planner/threads/{t}")
    assert view["title"].startswith("A project for our support team") and view["project"] is None
    # 2. answers: choices picked and a custom answer typed; a choice that was not offered is refused
    r = await api.post(f"{h.base}/planner/threads/{t}/messages", json={"mode": "discuss", "answers": {
        "to": a1["message"], "items": [{"question": "q1", "choices": ["Somebody"]}]}})
    assert r.status_code == 400 and r.json()["error"]["location"] == "answers.items.0"
    r = await api.post(f"{h.base}/planner/threads/{t}/messages", json={"mode": "discuss", "answers": {
        "to": a1["message"], "items": [{"question": "q1", "choices": ["Another agent", "Me"]}]}})
    assert r.status_code == 400  # one choice only
    _queue({"reply": "Then the project has two workflows.", "questions": [], "ready": True})
    answers = {"to": a1["message"], "items": [{"question": "q1", "choices": ["Another agent"]},
                                              {"question": "q2", "choices": ["Sources", "Disagreements"], "custom": "the date"},
                                              {"question": "q3", "custom": "Keep it short"}]}
    body = {"answers": answers, "requestId": "answers1"}
    sent = await h.ok("post", f"/planner/threads/{t}/messages", body, status=(202,))
    view, a2 = await _wait_p(h, t, 4)
    # A lost POST response may be retried after the next answer has already arrived.
    replay = await h.ok("post", f"/planner/threads/{t}/messages", body, status=(202,))
    assert replay == {**sent, "replayed": True}
    author = view["messages"][2]
    assert author["meta"]["answers"]["to"] == a1["message"] and "Another agent" in author["text"]
    assert "Sources; Disagreements; the date" in author["text"]
    assert view["messages"][1]["answered"] is True and a2["meta"]["ready"] is True
    p2 = _turns()[-1]["prompt"]
    assert "The conversation so far" in p2 and "Who double-checks the answer? — choices: Another agent | Me" in p2
    assert "Keep it short" in p2
    # answering an older question set is refused
    r = await api.post(f"{h.base}/planner/threads/{t}/messages", json={"answers": answers})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_questions"
    # 3. plan: an invalid one is sent back with its diagnostics, the fix is previewed and nothing is stored
    broken = wiki_graph()
    del broken["nodes"]["Edit"]["next"]
    _queue(plan(broken), plan())
    _, a3 = await _say(h, t, "", mode="propose")
    assert a3["status"] == "done", a3
    assert len(a3["meta"]["attempts"]) == 2
    again = _turns()[-1]["prompt"]
    assert "Its plan has these problems" in again and "workflows.0.workflow" in again and "MODE: propose" in again
    p = a3["plan"]
    assert p["valid"] and a3["planStatus"] == "open" and p["project"]["name"] == "Support desk"
    assert [w["name"] for w in p["workflows"]] == ["Answer questions", "Check a reply"]
    assert p["workflows"][0]["inputs"] == ["documents", "question"] and "verdict" in p["workflows"][0]["outputs"]
    assert any(s["text"].startswith("Add Answer: Agent Answerer r1") for s in p["workflows"][0]["steps"])
    assert sorted(a["name"] for a in p["agents"]) == ["Answerer", "Editor", "Fact checker", "Reply checker"]
    assert await _projects(h) == []  # a preview stores nothing
    # 4. create (with a name of the author's): one project, its Agents frozen, both workflows saved as drafts
    made = await h.ok("post", f"/planner/messages/{a3['message']}/create",
                      {"name": "Support", "agents": "local", "requestId": "c1"})
    assert made["name"] == "Support" and [w["name"] for w in made["workflows"]] == ["Answer questions", "Check a reply"]
    assert await _projects(h) == ["Support"]
    cat = (await h.ok("get", f"/projects/{made['project']}/catalog"))["definitions"]
    agents = {i["name"]: i for i in cat if i["kind"] == "agent"}
    assert set(agents) == {"Answerer", "Fact checker", "Editor", "Reply checker"}
    assert all(len(a["revisions"]) == 1 for a in agents.values())
    replay = await h.ok("post", f"/planner/messages/{a3['message']}/create", {"agents": "live", "requestId": "c2"})
    assert replay["replayed"] and replay["project"] == made["project"]
    assert await _projects(h) == ["Support"]
    view = await h.ok("get", f"/planner/threads/{t}")
    assert view["project"] == {"project": made["project"], "name": "Support"} and view["messages"][-1]["planStatus"] == "created"
    r = await api.post(f"{h.base}/planner/threads/{t}/messages", json={"text": "more", "mode": "discuss"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "project_created"
    assert (await h.ok("get", "/planner"))["threads"][0]["project"] == made["project"]
    # 5. the saved draft is the designed graph: it validates, freezes and runs (local test model)
    v = await h.ok("get", f"/definitions/{made['workflows'][1]['definition']}")
    d = v["draft"]
    assert d["body"]["nodes"]["Check"]["handler"].startswith("agent.")
    fr = await h.ok("post", f"/drafts/{d['draft']}/freeze", {"generation": d["generation"], "requestId": "f1"})
    ins = {"reply": await h.input(made["project"], "reply", "Text", "Hi"),
           "documents": await h.input(made["project"], "documents", "Text", "Docs")}
    run = await h.ok("post", "/runs", {"project": made["project"], "revision": fr["revision"], "inputs": ins, "requestId": "r1"})
    for _ in range(200):
        got = await h.ok("get", f"/runs/{run['run']}")
        if got["status"] in ("completed", "failed", "cancelled"):
            break
        await asyncio.sleep(0.05)
    assert got["status"] == "completed", got


async def test_the_project_agent_is_opt_in_kept_per_author_and_refuses_unfit_plans(api, settings):
    settings.workflows = {"live_models": False}
    await init(api)
    h = Http(api)
    off = await h.ok("get", "/planner")
    assert off["available"] is False and "live_models" in off["reason"]
    r = await api.post(f"{h.base}/planner/threads", json=LIVE)
    assert r.status_code == 409 and r.json()["error"]["code"] == "live_off"
    settings.workflows = {"live_models": True}
    r = await api.post(f"{h.base}/planner/threads", json={})
    assert r.status_code == 400 and r.json()["error"]["location"] == "provider"
    assert _turns() == []
    t = (await h.ok("post", "/planner/threads", {**LIVE, "requestId": "t1"}))["thread"]
    r = await api.post(f"{h.base}/planner/threads/{t}/messages", json={"text": " ", "mode": "propose"})
    assert r.status_code == 400 and r.json()["error"]["location"] == "text"
    # a reviewer (no admin) sees no conversation of the owner's and cannot start one
    tokens = store.store_path("author-a", settings.state_dir).with_suffix(".sqlite3.principals.json")
    reviewer = Http(api, token=json.loads(tokens.read_text())["local-reviewer"])
    await reviewer.ok("get", f"/planner/threads/{t}", status=(404,))
    await reviewer.ok("post", "/planner/threads", LIVE, status=(403,))
    # a plan the agent keeps getting wrong is kept with its problems, unrealised, and cannot be created
    bad = plan()
    bad["workflows"][1]["name"] = "Answer questions"
    bad["agents"] = [dict(ANSWERER, interface=None)]
    _queue(*[json.dumps(bad)] * 3)
    _, a = await _say(h, t, NEEDS, mode="propose")
    assert a["status"] == "done" and a["plan"] is None and a["meta"]["unrealised"]
    codes = {d["code"] for d in a["meta"]["diagnostics"]}
    assert "duplicate_workflow" in codes
    r = await api.post(f"{h.base}/planner/messages/{a['message']}/create", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_plan"
    # a valid plan discarded is closed
    _queue(plan())
    _, b = await _say(h, t, "Try again", mode="propose")
    assert b["plan"]["valid"]
    assert "that plan could not be created" in _turns()[-1]["prompt"]
    assert (await h.ok("post", f"/planner/messages/{b['message']}/discard", {}))["planStatus"] == "discarded"
    r = await api.post(f"{h.base}/planner/messages/{b['message']}/create", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "plan_closed"
    assert await _projects(h) == []


async def test_the_project_agent_sends_the_chosen_reasoning_level_on_every_turn(api, settings):
    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    r = await api.post(f"{h.base}/planner/threads", json={**LIVE, "variant": "-x"})
    assert r.status_code == 400
    t = await h.ok("post", "/planner/threads", {**LIVE, "variant": "high", "requestId": "t1"})
    assert t["variant"] == "high"
    flag = _state() / "opencode_last_variant"
    flag.unlink(missing_ok=True)
    _queue({"reply": "Tell me more.", "questions": [], "ready": False})
    _, a = await _say(h, t["thread"], NEEDS)
    assert a["status"] == "done" and flag.read_text() == "high"
    assert a["meta"]["attempts"][0]["observed"]["variant"] == "high"
    assert (await h.ok("get", "/planner"))["threads"][0]["variant"] == "high"


async def test_the_brief_and_the_recent_answers_reach_the_plan_whole(api, settings):
    """A long brief keeps its last instruction after many turns; a long recent answer is sent whole."""
    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    t = (await h.ok("post", "/planner/threads", {**LIVE, "requestId": "t1"}))["thread"]
    brief = NEEDS + " " + "Context. " * 800 + "LAST RULE: every reply must be signed by the support lead."
    assert 7000 < len(brief) <= 8000
    for i in range(14):  # 28 messages: the brief is far out of the last 24
        _queue({"reply": f"Noted {i}.", "questions": [], "ready": False})
        await _say(h, t, brief if i == 0 else f"Detail {i}.")
    long_answer = "Tone: " + "friendly and precise. " * 250 + "END OF TONE."
    assert len(long_answer) > 4000
    _queue({"reply": "Noted.", "questions": [], "ready": True})
    await _say(h, t, long_answer)
    _queue(plan())
    _, a = await _say(h, t, "", mode="propose")
    assert a["plan"]["valid"]
    prompt = _turns()[-1]["prompt"]
    assert "the first message, the brief" in prompt and "LAST RULE: every reply must be signed by the support lead." in prompt
    assert prompt.count("LAST RULE") == 1 and "later messages left out" in prompt
    assert "END OF TONE." in prompt


async def test_creating_one_plan_closes_the_other_open_plans_of_the_conversation(api, settings):
    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    t = (await h.ok("post", "/planner/threads", {**LIVE, "requestId": "t1"}))["thread"]
    _queue(plan())
    _, first = await _say(h, t, NEEDS, mode="propose")
    second_plan = plan()
    second_plan["project"]["name"] = "Support desk two"
    _queue(second_plan)
    _, second = await _say(h, t, "Another take", mode="propose")
    assert first["planStatus"] == second["planStatus"] == "open"
    made = await h.ok("post", f"/planner/messages/{second['message']}/create", {"agents": "local", "requestId": "c1"})
    assert made["name"] == "Support desk two"
    view = await h.ok("get", f"/planner/threads/{t}")
    status = {m["message"]: m["planStatus"] for m in view["messages"]}
    assert status[first["message"]] == "superseded" and status[second["message"]] == "created"
    r = await api.post(f"{h.base}/planner/messages/{first['message']}/create", json={"agents": "local"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "plan_closed"
    assert await _projects(h) == ["Support desk two"]
    pid = made["project"]
    await h.ok("post", f"/projects/{pid}/remove", {"confirm": pid})
    history = await h.ok("get", f"/planner/threads/{t}")
    assert history["project"] == {"project": pid, "name": None}
    assert history["messages"][-1]["planStatus"] == "created"


async def test_refinement_keeps_the_complete_latest_open_design_and_repairs_bad_shapes(api, settings):
    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    t = (await h.ok("post", "/planner/threads", LIVE))["thread"]
    old = plan()
    old["project"]["name"] = "Discarded version"
    original = plan()
    original["agents"][-1] = dict(SUMMARY, instructions="Compare each source twice and report missing dates.")
    _queue(original, old)
    _, first = await _say(h, t, NEEDS, mode="propose")
    _, second = await _say(h, t, "Another option", mode="propose")
    await h.ok("post", f"/planner/messages/{second['message']}/discard", {})
    malformed = plan()
    malformed["workflows"][1]["workflow"]["returns"] = [1]
    bad_loop = plan()
    bad_loop["workflows"][0]["workflow"]["nodes"]["Repeat"] = {"kind": "loop", "data": [1]}
    _queue(malformed, bad_loop, original)
    _, refined = await _say(h, t, "Change only the first workflow", mode="propose")
    assert refined["status"] == "done" and refined["plan"]["valid"]
    prompt, retry, last = [turn["prompt"] for turn in _turns()[-3:]]
    design = prompt.split("Latest open valid design.", 1)[1].splitlines()[1]
    assert json.loads(design) == first["plan"]["design"]
    assert "workflows.1.workflow.returns: returns must be a list" in retry
    assert "workflows.0.workflow.nodes.Repeat.data: data must be an object" in last
    for ref in ({"id": [], "revision": 1}, {"id": "child", "revision": 2**65}):
        broken = plan()
        broken["workflows"][0]["workflow"]["nodes"]["Child"] = {"kind": "workflowAgent", "workflow": ref}
        _queue(broken, original)
        _, fixed = await _say(h, t, "Revise the first workflow", mode="propose")
        assert fixed["status"] == "done" and fixed["plan"]["valid"]
        assert "workflow requires a string id" in _turns()[-1]["prompt"]
    assert await _projects(h) == []


async def test_a_new_conversation_follows_the_studio_agent_preferences_and_shows_them_on_answers(api, settings):
    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    r = await api.put("/api/v1/agent-preferences", json={"feature": "studio", "scope": "feature", "config": {
        "provider": "opencode", "model": "fake/beta", "variant": "high", "instructions": "Name every workflow in French."}})
    assert r.status_code == 200, r.text
    r = await api.post(f"{h.base}/planner/threads", json={})
    assert r.status_code == 400 and r.json()["error"]["location"] == "provider"  # no choice: no opt-in
    t = await h.ok("post", "/planner/threads", {"agent": {}, "requestId": "t1"})
    assert (t["provider"], t["model"], t["variant"]) == ("opencode", "fake/beta", "high")
    # the action's own choice wins; an explicit CLI is kept as asked
    own = await h.ok("post", "/planner/threads", {"agent": {"model": "fake/alpha", "instructions": ""}, "requestId": "t2"})
    assert (own["model"], own["variant"]) == ("fake/alpha", "")
    pinned = await h.ok("post", "/planner/threads", {**LIVE, "requestId": "t3"})
    assert (pinned["model"], pinned["variant"]) == ("fake/alpha", "")
    # preferences changed later leave the conversation as it was started
    await api.put("/api/v1/agent-preferences", json={"feature": "studio", "scope": "feature", "config": {}})
    _queue({"reply": "Tell me more.", "questions": [], "ready": False})
    _, a = await _say(h, t["thread"], NEEDS)
    p = _turns()[-1]["prompt"]
    assert "THE AUTHOR'S INSTRUCTIONS FOR YOU" in p and "Name every workflow in French." in p
    assert a["meta"]["agent"] == {"provider": "opencode", "model": "fake/beta", "variant": "high",
                                  "instructions": "Name every workflow in French."}
    _queue({"reply": "Tell me more.", "questions": [], "ready": False})
    _, b = await _say(h, own["thread"], NEEDS)  # cleared for this conversation
    assert "INSTRUCTIONS FOR YOU" not in _turns()[-1]["prompt"]
    assert b["meta"]["agent"] == {"provider": "opencode", "model": "fake/alpha"}
    _queue({"reply": "Tell me more.", "questions": [], "ready": False})
    _, c = await _say(h, pinned["thread"], NEEDS)  # the preferences' instructions when it was started
    assert c["meta"]["agent"]["instructions"] == "Name every workflow in French."


async def test_a_conversation_keeps_the_provider_default_model_when_the_global_default_changes_later(api, settings):
    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    t = await h.ok("post", "/planner/threads", {"provider": "opencode", "model": "", "requestId": "t1"})
    assert t["model"] == ""
    r = await api.put("/api/v1/agent-preferences", json={"feature": "*", "scope": "global", "config": {
        "provider": "opencode", "model": "fake/beta", "variant": "high"}})
    assert r.status_code == 200, r.text
    flag = _state() / "opencode_last_variant"
    flag.unlink(missing_ok=True)
    _queue({"reply": "Tell me more.", "questions": [], "ready": False})
    _, a = await _say(h, t["thread"], NEEDS)
    seen = a["meta"]["attempts"][0]["observed"]
    assert a["status"] == "done" and not seen["model"] and not seen["variant"], seen
    assert not flag.exists() or flag.read_text() != "high"
    assert a["meta"]["agent"] == {"provider": "opencode"}
