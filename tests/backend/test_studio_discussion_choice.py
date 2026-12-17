"""The Designer's discussion is a standard agent discussion: each message chooses its agent, model and reasoning
level (`model_choice`, as in every discussion of the app), and the choice reaches the CLI that answers (the fake
opencode / codex of tests/fakes record their argv); the session is kept while the choice stays and a new one is made
when it changes; an agent the app does not enable, cannot start, or a malformed model is refused before anything is
stored; it works with live workflow runs off (the designed Agents then use the local test Model); a failed answer is
asked again with another choice, a running one is cancelled. No live call."""
import asyncio
import json

from backend.app.config import ProviderConfig
from test_studio_discussion import ANSWERER, CHECKER, EDITOR, _blank, _queue, _say, _state, _thread, _turns, _wait, _working_copy, design
from test_studio_routes import Http, init

ALPHA = {"provider": "opencode", "model": "fake/alpha", "variant": "high"}


def _codex_queue(*replies) -> None:
    (_state() / "codex_replies.json").write_text(json.dumps(["```json\n" + json.dumps(r) + "\n```" for r in replies]))


async def test_switching_agent_model_and_reasoning_reaches_the_cli_and_keeps_or_makes_the_session(api, settings):
    h, p, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    opts = await h.ok("get", "/discussions")
    names = {o["name"]: o for o in opts["providers"]}
    assert names["opencode"]["available"] and names["codex"]["available"] and opts["default"] == "opencode"
    assert opts["liveRuns"] is False and "local test Model" in opts["liveReason"]

    # 1. OpenCode, model alpha, reasoning high: the CLI is run with exactly that
    _queue({"reply": "What should the answer contain?", "questions": ["Sources?"]})
    _, a1 = await _say(h, t, "Answer questions about the wiki.", workflow=start, choice=ALPHA)
    assert a1["status"] == "done", a1
    turn = _turns()[-1]
    assert (turn["model"] or "").startswith("fake/alpha") and "high" in ((turn["model"] or "") + (turn["variant"] or ""))
    assert a1["choice"] == ALPHA and a1["turn_model"]["model"] == "fake/alpha" and a1["turn_model"]["variant"] == "high"
    s1 = a1["session_id"]

    # 2. the same choice again (or none): the same session continues
    _queue({"reply": "Fine."}, {"reply": "Still fine."})
    _, a2 = await _say(h, t, "With sources.", workflow=start, choice=ALPHA)
    _, a3 = await _say(h, t, "And short.", workflow=start, choice=None)
    assert a2["session_id"] == s1 == a3["session_id"]
    assert _turns()[-1]["session"] == _turns()[-2]["session"] == turn["session"] or turn["session"] is None

    # 3. another model and reasoning level: a new session of the same agent, run with them
    _queue({"reply": "Beta here."})
    _, a4 = await _say(h, t, "Shorter still.", workflow=start, choice={"provider": "opencode", "model": "fake/beta",
                                                                     "variant": "low"})
    assert a4["session_id"] != s1 and a4["choice"]["model"] == "fake/beta"
    last = _turns()[-1]
    assert (last["model"] or "").startswith("fake/beta") and "low" in ((last["model"] or "") + (last["variant"] or ""))

    # 4. another agent: Codex with its model and reasoning effort; the whole conversation is in its prompt
    _codex_queue({"reply": "Codex agrees.", "questions": []})
    _, a5 = await _say(h, t, "What do you think?", workflow=start,
                       choice={"provider": "codex", "model": "gpt-5-codex", "variant": "medium"})
    assert a5["status"] == "done" and a5["content"] == "Codex agrees.", a5
    assert (_state() / "codex_last_model").read_text() == "gpt-5-codex"
    assert (_state() / "codex_last_effort").read_text() == "medium"
    prompt = (_state() / "codex_last_prompt").read_text()
    assert "Answer questions about the wiki." in prompt and "Beta here." in prompt
    # read-only: Codex runs in its read-only sandbox, in the discussion's own scratch folder
    assert (_state() / "codex_last_sandbox").read_text() == "read-only"

    # 5. a design proposed by Codex with live runs off: its new Agents use the local test Model
    _codex_queue(design())
    view = await h.ok("get", f"/discussions/threads/{t}")
    assert view["provider"] == "codex" and view["model"] == "gpt-5-codex" and view["variant"] == "medium"
    _, a6 = await _say(h, t, "", mode="propose", workflow=start, choice=None)
    assert a6["status"] == "done", a6
    assert (_state() / "codex_last_model").read_text() == "gpt-5-codex"
    assert a6["proposal"] is not None and a6["proposal"]["live"] is None
    # the API shape every discussion of the app shows
    for m in view["messages"]:
        assert m["role"] in ("author", "agent") and {"id", "content", "status", "created_at", "session_id"} <= set(m)


async def test_a_live_proposal_binds_the_chosen_agent_only_when_live_runs_allow_it(api, settings):
    h, p, root = await _blank(api, settings, live=True)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue(design(agents=(ANSWERER, CHECKER, EDITOR)))
    _, a = await _say(h, t, "Build it.", mode="propose", workflow=start, choice=ALPHA)
    assert a["proposal"]["live"] == {"provider": "opencode", "model": "fake/alpha"}, a["proposal"]
    assert (await h.ok("get", "/discussions"))["liveRuns"] is True


async def test_unavailable_or_malformed_choices_are_refused_before_anything_is_stored(running_app, settings):
    settings.providers["codex"] = ProviderConfig(bin=str(_state() / "no-such-codex"))
    api = (await running_app(settings)).api
    h, p, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    opts = {o["name"]: o for o in (await h.ok("get", "/discussions"))["providers"]}
    assert opts["codex"]["available"] is False and opts["codex"]["reason"]

    async def refused(choice):
        r = await api.post(f"{h.base}/discussions/threads/{t}/messages",
                           json={"text": "hi", "workflow": start, "model_choice": choice, "requestId": h.key("x")})
        assert r.status_code >= 400, r.text
        return r.status_code, r.json()

    status, body = await refused({"provider": "codex", "model": "gpt-5-codex"})
    assert status == 503 and "PROVIDER_UNAVAILABLE" in json.dumps(body)
    status, _ = await refused({"provider": "claude"})  # not an agent this app enables
    assert status == 409  # provider_unavailable, as in every discussion
    status, body = await refused({"provider": "opencode", "model": "fake alpha; rm -rf"})
    assert status == 400
    status, _ = await refused("opencode")
    assert status == 400
    assert (await h.ok("get", f"/discussions/threads/{t}"))["messages"] == []
    assert not _turns()


async def test_a_failed_answer_is_asked_again_with_another_reasoning_level_and_a_running_one_is_cancelled(api, settings):
    h, p, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    # an answer that is not what was asked for, twice: the answer fails with that reason
    _queue("{ not json", "{ still not json")
    _, bad = await _say(h, t, "Hello.", workflow=start, choice=ALPHA)
    assert bad["status"] == "failed" and "JSON" in (bad["error_message"] or "") and bad["error_code"] == "FAILED", bad
    # asked again with another reasoning level: the same answer, run with that level
    _queue({"reply": "Hello back."})
    r = await h.ok("post", f"/discussions/messages/{bad['id']}/retry",
                   {"model_choice": {**ALPHA, "variant": "low"}}, status=(202,))
    assert r["answer"] == bad["id"]
    view, again = await _wait(h, t, 2)
    assert again["status"] == "done" and again["content"] == "Hello back." and again["choice"]["variant"] == "low"
    assert "low" in ((_turns()[-1]["model"] or "") + (_turns()[-1]["variant"] or ""))
    assert len(view["messages"]) == 2  # the same answer, not a new question
    r = await api.post(f"{h.base}/discussions/messages/{bad['id']}/retry", json={})
    assert r.status_code == 409  # only a failed answer is asked again

    # cancelled while it runs: the job of the app's runner, cancelled as in any discussion
    r = await h.ok("post", f"/discussions/threads/{t}/messages", {"text": "Think long [[sleep:5]]", "workflow": start,
                                                                 "model_choice": ALPHA, "requestId": h.key("m")},
                   status=(202,))
    job = None
    for _ in range(200):
        m = next(m for m in (await h.ok("get", f"/discussions/threads/{t}"))["messages"] if m["id"] == r["answer"])
        if m["job_id"]:
            job = m["job_id"]
            break
        await asyncio.sleep(0.05)
    assert job
    c = await api.post(f"/api/v1/jobs/{job}/cancel", json={})
    assert c.status_code in (200, 202), c.text
    _, gone = await _wait(h, t, 4)
    assert gone["status"] == "failed" and gone["error_code"] == "CANCELLED" and gone["job_id"] is None


async def test_a_discussion_needs_no_setup_step_and_its_first_message_uses_the_app_default(api, settings):
    settings.workflows = {"live_models": False}
    await init(api)
    h = Http(api)
    pr = await h.ok("post", "/projects", {"name": "P", "withRoot": True, "requestId": "p1"})
    t = await _thread(h, pr["root"])
    view = await h.ok("get", f"/discussions/threads/{t}")
    assert view["provider"] is None and view["messages"] == []
    _queue({"reply": "Default agent here."})
    _, a = await _say(h, t, "Hi", workflow=await _working_copy(h, pr["root"]), choice=None)
    assert a["status"] == "done" and a["choice"]["provider"] == "opencode", a


async def test_a_thread_of_the_earlier_build_continues_with_its_agent_and_then_any_other(api, settings):
    """A v9 thread as the earlier build left it (its provider and model on the thread, its answers' role `copilot`,
    no choice in their meta, its title "Copilot · …") is shown and continued with no migration."""
    from backend.app.studio import routes, service

    h, p, root = await _blank(api, settings, live=False)
    start = await _working_copy(h, root)
    hst = routes._host(api_ctx(api), "author-a")
    actor = hst.session.read(service.principal_for_token, None)

    def old(db):
        seq = service.tick(db)
        db.execute("INSERT INTO copilot_thread(thread_id,project_id,def_id,title,provider,model,created_by,created_seq,"
                   "updated_seq) VALUES('ct_old',?,?,'Copilot · Wiki answers','opencode','fake/beta',?,?,?)",
                   (p, root, actor, seq, seq))
        for i, (role, text) in enumerate((("author", "Earlier question"), ("copilot", "Earlier answer"))):
            db.execute("INSERT INTO copilot_message(msg_id,thread_id,seq,role,mode,text,status,meta,created_seq) "
                       "VALUES(?,?,?,?,'discuss',?,'done','{}',?)", (f"cm_old{i}", "ct_old", i + 1, role, text, seq))
    hst.session.write(old)
    view = await h.ok("get", "/discussions/threads/ct_old")
    assert view["title"] == "Discussion · Wiki answers" and view["provider"] == "opencode" and view["model"] == "fake/beta"
    assert [m["role"] for m in view["messages"]] == ["author", "agent"]
    assert view["messages"][1]["content"] == "Earlier answer" and view["messages"][1]["status"] == "done"
    _queue({"reply": "Continuing."})
    _, a = await _say(h, "ct_old", "And now?", workflow=start, choice=None)
    assert a["status"] == "done" and a["choice"]["model"] == "fake/beta"
    assert (_turns()[-1]["model"] or "").startswith("fake/beta") and "Earlier answer" in _turns()[-1]["prompt"]
    _codex_queue({"reply": "Codex continues."})
    _, b = await _say(h, "ct_old", "Codex?", workflow=start, choice={"provider": "codex"})
    assert b["status"] == "done" and b["choice"]["provider"] == "codex" and "Earlier answer" in \
        (_state() / "codex_last_prompt").read_text()


def api_ctx(api):
    return api.c._transport.app.state.ctx


async def test_each_proposal_is_live_or_not_for_its_own_agent_as_the_host_setting_is_now(api, settings):
    """Two proposals of one discussion from two agents; the host's live setting is switched without a restart: each
    proposal says, every time it is read, whether its own agent can answer its new Agents live now, and Apply binds
    that agent and model (never another proposal's), or refuses `live` once the setting is off."""
    h, p, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue(design(agents=(ANSWERER, CHECKER, EDITOR)))
    _, a1 = await _say(h, t, "Build it.", mode="propose", workflow=start, choice=ALPHA)
    other = dict(ANSWERER, name="Reader")
    graph = json.loads(json.dumps(design()["design"]["workflow"]).replace("agent:Answerer", "agent:Reader"))
    _codex_queue(design(graph=graph, agents=(other, CHECKER, EDITOR)))
    _, a2 = await _say(h, t, "Or this.", mode="propose", workflow=start,
                       choice={"provider": "codex", "model": "gpt-5-codex", "variant": "low"})
    for a, who in ((a1, "opencode"), (a2, "codex")):
        assert a["proposal"]["agent"]["provider"] == who and a["proposal"]["live"] is None, a["proposal"]
        assert "live model calls are off" in a["proposal"]["liveReason"]
    assert not [x for x in a2["proposal"]["agents"] if x["change"] == "new" and x["live"]]

    # the owner switches live calls on (no restart): read again, each proposal is live with its own agent
    assert (await h.api.post("/api/v1/studio/live", json={"live": True})).status_code == 200
    view = {m["message"]: m for m in (await h.ok("get", f"/discussions/threads/{t}"))["messages"]}
    assert view[a1["message"]]["proposal"]["live"] == {"provider": "opencode", "model": "fake/alpha"}
    assert view[a2["message"]]["proposal"]["live"] == {"provider": "codex", "model": "gpt-5-codex"}
    assert view[a2["message"]]["proposal"]["liveReason"] is None
    assert (await h.ok("get", "/discussions"))["liveRuns"] is True

    # off again: `live` is refused for the proposal, nothing is frozen; it then applies on the local test Model
    assert (await h.api.post("/api/v1/studio/live", json={"live": False})).status_code == 200
    r = await h.api.post(f"{h.base}/discussions/messages/{a2['message']}/apply",
                         json={"workflow": start, "agents": "live", "requestId": "x1"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "live_off", r.text
    assert "live model calls are off" in r.json()["error"]["message"]
    # on again: the Codex proposal's Agents bind Codex's model (the proposal's own agent, not the first one's)
    assert (await h.api.post("/api/v1/studio/live", json={"live": True})).status_code == 200
    ap = await h.ok("post", f"/discussions/messages/{a2['message']}/apply", {"workflow": start, "agents": "live",
                                                                            "requestId": "x2"})
    reader = next(a for a in ap["agents"] if a["name"] == "Reader")
    got = await h.ok("get", f"/agents/{reader['definition']}")
    assert got["liveModel"] == {"provider": "codex", "model": "gpt-5-codex"}, got["liveModel"]
