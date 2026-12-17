"""Task force ideas (`studio/force_ideas.py`): saved discussions with an agent CLI about one task force, explicit
turns recorded only at the version read, mission drafts replaced by a new plan (launched ones kept), saved and launched
by the user exactly once, refused once the library changed, owner-only and bounded. The agent is replaced by a stub
(no CLI call); the launched mission is the real scheduler's."""
import asyncio
import threading

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_catalog as fc, force_ideas as fi, force_runtime, force_starter as fs, service
from studio_support import Studio
from test_force_runtime import BASE, post, setup, until


def spec(tid="fix", pool="engineers", **kw):
    return {"id": tid, "title": f"Do {tid}", "pool": pool, "dependsOn": [], "criteria": "Evidence", **kw}


PLAN = {"text": "Two missions.", "drafts": [
    {"objective": "Fix the login bug", "tasks": [spec("fix"), spec("qa", "qa", dependsOn=["fix"])]},
    {"objective": "Document the login flow", "tasks": [spec("doc")]}]}


class Agent:
    def __init__(self, monkeypatch):
        self.calls, self.replies, self.gate = [], [], None
        monkeypatch.setattr(fi.planner, "_refusal", lambda provider: [])
        monkeypatch.setattr(fi._agent(), "answer", self.answer)

    async def answer(self, ctx, thread, catalog, action, text):
        self.calls.append((thread, catalog, action, text))
        if self.gate is not None:
            await self.gate.wait()
        got = self.replies.pop(0) if self.replies else {"text": "Sounds good.", "drafts": []}
        if isinstance(got, Exception):
            raise got
        return got


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Team")
    s.w(fs.create, s.actor, s.project, {"requestId": "starter", "generation": 0})
    yield s
    s.close()


@pytest.fixture
def agent(monkeypatch):
    return Agent(monkeypatch)


def cat(st):
    return st.r(fc.catalog, st.actor, st.project)


def new(st, key="t1", **kw):
    c = cat(st)
    return st.w(fi.create, st.actor, st.project, {"requestId": key, "forceId": c["forces"][0]["id"],
                                                  "generation": c["generation"], "provider": "opencode",
                                                  "model": "fake/alpha", **kw})


def say(st, t, action="discuss", text="Our login is broken", key=None, version=None, generation=None, **kw):
    body = {"requestId": key or st.key("m"), "action": action, "text": text,
            "version": t["version"] if version is None else version,
            "generation": cat(st)["generation"] if generation is None else generation, **kw}
    return asyncio.run(fi.turn(None, st.s, st.actor, st.project, t["id"], body))


def act(st, t, action, key=None, **kw):
    return st.w(fi.change, st.actor, st.project, t["id"],
                {"requestId": key or st.key("a"), "action": action, "version": t["version"], **kw})


def code(fn, *args, **kw):
    with pytest.raises(ApiError) as e:
        fn(*args, **kw)
    return e.value


def test_discussion_turns_and_plans_are_saved_with_server_draft_ids(st, agent):
    t = new(st)
    assert (t["title"], t["version"], t["messages"], t["drafts"], t["stale"]) == ("New discussion", 1, [], [], False)
    assert new(st)["id"] == t["id"]  # replayed
    assert st.r(fi.overview, st.actor, st.project)["threads"] == [
        {k: t[k] for k in ("id", "title", "forceId", "provider", "model", "variant", "updated")}]
    t = say(st, t)
    assert t["version"] == 2 and t["title"] == "Our login is broken"
    assert t["messages"] == [{"role": "user", "text": "Our login is broken"}, {"role": "assistant", "text": "Sounds good.",
                                                                               "agent": {"provider": "opencode", "model": "fake/alpha"}}]
    thread, catalog, action, text = agent.calls[-1]
    assert thread["messages"] == [] and catalog["forces"] and (action, text) == ("discuss", "Our login is broken")
    agent.replies.append(PLAN)
    t = say(st, t, "plan", text="")
    assert agent.calls[-1][0]["version"] == 2 and agent.calls[-1][2:] == ("plan", "")
    assert t["messages"][-2] == {"role": "user", "text": fi.PLAN_WORDS} and t["title"] == "Our login is broken"
    assert [d["objective"] for d in t["drafts"]] == ["Fix the login bug", "Document the login flow"]
    assert all(d["id"].startswith("d_") and "mission" not in d for d in t["drafts"])
    assert t["drafts"][0]["tasks"][1]["dependsOn"] == ["fix"]
    # stored: a fresh read is the same thread
    assert st.r(fi.thread, st.actor, st.project, t["id"]) == t


def test_a_retried_turn_is_answered_once_and_a_failed_turn_stores_nothing(st, agent):
    t = new(st)
    agent.replies.append(ApiError(502, "agent_failed", "no answer"))
    assert code(say, st, t, "discuss", "Hello", "k1").code == "agent_failed"
    assert st.r(fi.thread, st.actor, st.project, t["id"])["version"] == 1
    agent.replies.append(RuntimeError("boom"))
    assert code(say, st, t, "discuss", "Hello", "k1").code == "idea_agent_failed"
    t2 = say(st, t, "discuss", "Hello", "k2")
    assert not t2["busy"] and t2["version"] == 2
    n = len(agent.calls)
    assert say(st, t, "discuss", "Hello", "k2") == t2  # the replay asks nobody and returns the thread
    assert len(agent.calls) == n
    assert code(say, st, t, "discuss", "Other words", "k2").code == "request_conflict"
    # a plan without drafts is refused, nothing stored
    agent.replies.append({"text": "none", "drafts": []})
    assert code(say, st, t2, "plan", "").code == "idea_invalid_answer"
    agent.replies.append({"text": "bad", "drafts": [{"objective": "x", "tasks": [spec(pool="nope")]}]})
    assert code(say, st, t2, "plan", "").code == "idea_invalid_answer"
    assert st.r(fi.thread, st.actor, st.project, t["id"])["version"] == 2


def test_one_turn_at_a_time_and_a_concurrent_change_wins(st, agent):
    t = new(st)
    agent.replies.append(PLAN)
    t = say(st, t, "plan", "Plan it")

    async def both():
        agent.gate = asyncio.Event()
        body = {"requestId": "slow", "action": "discuss", "text": "Hi", "version": t["version"],
                "generation": cat(st)["generation"]}
        first = asyncio.create_task(fi.turn(None, st.s, st.actor, st.project, t["id"], body))
        while not agent.calls or agent.calls[-1][3] != "Hi":
            await asyncio.sleep(0.01)
        with pytest.raises(ApiError) as busy:
            await fi.turn(None, st.s, st.actor, st.project, t["id"], {**body, "requestId": "other"})
        assert busy.value.code == "idea_busy"
        assert code(act, st, t, "save", None, draft=t["drafts"][0]["id"], objective="x",
                    tasks=[spec()]).code == "idea_busy"
        assert st.r(fi.thread, st.actor, st.project, t["id"])["busy"]
        agent.gate.set()
        return await first
    done = asyncio.run(both())
    assert done["version"] == t["version"] + 1 and not done["busy"]
    # an answer recorded against a version that moved meanwhile is refused (the user reloads)
    agent.gate = None
    assert code(say, st, t).code == "stale_version"


def test_save_and_launch_a_draft_exactly_once_and_replan_keeps_it(st, agent):
    t = new(st)
    agent.replies.append(PLAN)
    t = say(st, t, "plan", "Plan it")
    d0, d1 = t["drafts"]
    t = act(st, t, "save", draft=d0["id"], objective="  Fix login and logout  ",
            tasks=[spec("fix"), spec("qa", "qa", dependsOn=["fix"]), spec("logout")])
    assert t["drafts"][0]["objective"] == "Fix login and logout" and len(t["drafts"][0]["tasks"]) == 3
    e = code(act, st, t, "save", None, draft=d0["id"], objective="x", tasks=[spec(pool="nope")])
    assert e.status == 422
    assert code(act, st, {**t, "version": 1}, "save", None, draft=d0["id"], objective="x",
                tasks=[spec()]).code == "stale_version"
    assert code(act, st, t, "save", None, draft="d_nope", objective="x", tasks=[spec()]).code == "draft_missing"
    before = t
    t = act(st, before, "launch", "L1", draft=d0["id"])
    mid = t["mission"]
    assert t["drafts"][0]["mission"] == mid and "mission" not in t["drafts"][1]
    m = st.r(force_runtime.read, st.actor, st.project, mid)
    assert m["objective"] == "Fix login and logout" and [x["id"] for x in m["tasks"]] == ["fix", "qa", "logout"]
    assert act(st, before, "launch", "L1", draft=d0["id"])["mission"] == mid  # the retry is the same launch
    assert code(act, st, t, "launch", None, draft=d0["id"]).code == "draft_launched"
    assert code(act, st, t, "save", None, draft=d0["id"], objective="x", tasks=[spec()]).code == "draft_launched"
    assert len(st.r(force_runtime.history, st.actor, st.project)["missions"]) == 1
    # a new plan replaces only the unlaunched draft
    agent.replies.append({"text": "One more.", "drafts": [{"objective": "Speed up login", "tasks": [spec("perf")]}]})
    t = say(st, t, "plan", "Again")
    assert [d["objective"] for d in t["drafts"]] == ["Fix login and logout", "Speed up login"]
    assert t["drafts"][0]["mission"] == mid and t["drafts"][1]["id"] != d1["id"]


def test_a_library_change_blocks_saving_and_launching_until_replanned(st, agent):
    t = new(st)
    agent.replies.append(PLAN)
    t = say(st, t, "plan", "Plan it")
    c = cat(st)
    # any later save of the library (even of nothing in this force) makes the drafts stale
    st.w(fc.save, st.actor, st.project, {"requestId": "lib", "generation": c["generation"],
                                         "templates": c["templates"], "forces": c["forces"]})
    t = st.r(fi.thread, st.actor, st.project, t["id"])
    assert t["stale"] and t["generation"] == c["generation"]
    d = t["drafts"][0]
    assert code(act, st, t, "launch", None, draft=d["id"]).code == "stale_generation"
    assert code(act, st, t, "save", None, draft=d["id"], objective="x", tasks=[spec()]).code == "stale_generation"
    # a turn sent with the old generation is refused (the UI reloads the library) before the agent is asked
    n = len(agent.calls)
    assert code(say, st, t, "discuss", "Hi", None, None, c["generation"]).code == "stale_generation"
    assert len(agent.calls) == n
    agent.replies.append(PLAN)
    t = say(st, t, "plan", "")
    assert not t["stale"] and t["generation"] == c["generation"] + 1
    assert act(st, t, "launch", draft=t["drafts"][0]["id"])["mission"]
    # the force removed: the thread stays readable, its drafts stale
    c = cat(st)
    st.w(fc.save, st.actor, st.project, {"requestId": "lib2", "generation": c["generation"],
                                         "templates": c["templates"], "forces": []})
    t = st.r(fi.thread, st.actor, st.project, t["id"])
    assert t["stale"] and len(t["messages"]) == 4
    assert code(say, st, t).code == "force_missing"


def test_access_bounds_and_project_removal(st, agent):
    t = new(st)
    c = cat(st)
    base = {"requestId": "x", "forceId": c["forces"][0]["id"], "generation": c["generation"], "provider": "opencode"}
    assert code(st.w, fi.create, st.actor, st.project, {**base, "requestId": None}).location == "requestId"
    assert code(st.w, fi.create, st.actor, st.project, {**base, "generation": 0}).code == "stale_generation"
    assert code(st.w, fi.create, st.actor, st.project, {**base, "forceId": "nope"}).code == "force_missing"
    assert code(st.w, fi.create, st.actor, st.project, {**base, "model": "a b"}).location == "model"
    assert code(say, st, t, "discuss", "x" * (fi.TEXT_LIMIT + 1)).location == "text"
    assert code(say, st, t, "discuss", "  ").location == "text"
    assert code(say, st, t, "plan", "").location == "text"  # the first message says what it is about
    assert code(asyncio.run, fi.act(None, st.host, st.actor, st.project, t["id"],
                                    {"requestId": "z", "action": "go"})).location == "action"
    # another principal sees nothing
    reviewer = service.REVIEWER
    assert code(st.r, fi.overview, reviewer, st.project).status == 403
    assert code(st.r, fi.thread, reviewer, st.project, t["id"]).status == 403
    assert code(st.r, fi.thread, st.actor, "other-project", t["id"]).status in (403, 404)
    # the list shows every thread a project may keep
    for i in range(3):
        new(st, f"many-{i}")
    assert len(st.r(fi.overview, st.actor, st.project)["threads"]) == 4
    slot = (str(st.path.resolve()), "fi_running")
    fi.RUNNING[(str(st.path.resolve()) + "-other-store", "fi_running")] = (st.project, "c")
    fi.RUNNING[slot] = (st.project, "c")
    try:
        assert st.r(lambda db: str(service.store_file(db))) == slot[0]
        assert code(st.w, service.remove_project, st.actor, st.project).code == "project_busy"
        fi.RUNNING.pop(slot)
        act(st, t, "delete")  # the other store's registration does not block this one
    finally:
        fi.RUNNING.clear()
    new(st, "after-delete")
    st.w(service.remove_project, st.actor, st.project)
    assert st.r(lambda db: db.execute("SELECT count(*) FROM force_idea").fetchone()[0]) == 0


def test_delete_removes_only_the_conversation_and_frees_its_place(st, agent, monkeypatch):
    t = new(st)
    agent.replies.append(PLAN)
    t = say(st, t, "plan", "Plan it")
    t = act(st, t, "launch", draft=t["drafts"][0]["id"])
    mid = t["mission"]
    assert code(act, st, {**t, "version": 1}, "delete").code == "stale_version"
    assert act(st, t, "delete", "del") == {"deleted": t["id"]}
    assert act(st, t, "delete", "del") == {"deleted": t["id"]}  # replayed
    assert code(act, st, t, "delete").status == 404
    assert st.r(fi.overview, st.actor, st.project)["threads"] == []
    assert st.r(force_runtime.read, st.actor, st.project, mid)["id"] == mid  # the mission stays
    # the per-project limit: a full project refuses a new discussion until one is deleted
    monkeypatch.setattr(fi, "MAX_THREADS", 2)
    a, b = new(st, "a"), new(st, "b")
    assert code(new, st, "c").code == "too_many_threads"
    act(st, a, "delete")
    assert new(st, "c")["id"] not in (a["id"], b["id"])
    # a busy thread cannot be deleted
    fi.RUNNING[(str(st.path.resolve()), b["id"])] = (st.project, "c")
    try:
        assert code(act, st, b, "delete").code == "idea_busy"
    finally:
        fi.RUNNING.clear()


class Gate:
    """Hold one worker step (`fi._prepare` or `fi._record`) in its thread until released, and say when it ended."""

    def __init__(self, monkeypatch, name, after=False):
        self.entered, self.go, self.left = threading.Event(), threading.Event(), threading.Event()
        real = getattr(fi, name)

        def held(*args):
            try:
                out = real(*args) if after else None
                self.entered.set()
                assert self.go.wait(10)
                return out if after else real(*args)
            finally:
                self.left.set()
        monkeypatch.setattr(fi, name, held)


async def _cancel_inside(gate, start):
    """Start a turn, cancel it while `gate` holds its worker, check the turn is still registered when it should be,
    let the worker finish and wait for every task of the loop (the release callback runs before they report)."""
    task = asyncio.create_task(start())
    assert await asyncio.to_thread(gate.entered.wait, 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    busy = dict(fi.RUNNING)
    gate.go.set()
    assert await asyncio.to_thread(gate.left.wait, 10)
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    await asyncio.gather(*others, return_exceptions=True)
    await asyncio.sleep(0)
    return busy


def body_of(st, t, key, text="Hi"):
    return {"requestId": key, "action": "discuss", "text": text, "version": t["version"],
            "generation": cat(st)["generation"]}


def test_a_turn_cancelled_while_answering_releases_its_registration(st, agent):
    t = new(st)

    async def go():
        agent.gate = asyncio.Event()
        task = asyncio.create_task(fi.turn(None, st.s, st.actor, st.project, t["id"], body_of(st, t, "c1")))
        while not agent.calls:
            await asyncio.sleep(0.01)
        assert st.r(fi.thread, st.actor, st.project, t["id"])["busy"]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(go())
    assert fi.RUNNING == {}
    t = st.r(fi.thread, st.actor, st.project, t["id"])
    assert not t["busy"] and t["version"] == 1 and t["messages"] == []


def test_a_turn_cancelled_while_registering_is_released_after_its_worker(st, agent, monkeypatch):
    t = new(st)
    gate = Gate(monkeypatch, "_prepare", after=True)  # registered, not yet committed
    busy = asyncio.run(_cancel_inside(gate, lambda: fi.turn(None, st.s, st.actor, st.project, t["id"],
                                                             body_of(st, t, "c1"))))
    assert list(busy) == [(str(st.path.resolve()), t["id"])]
    assert fi.RUNNING == {} and agent.calls == []


def test_a_turn_cancelled_while_recording_stays_busy_until_recorded(st, agent, monkeypatch):
    t = new(st)
    gate = Gate(monkeypatch, "_record")
    busy = asyncio.run(_cancel_inside(gate, lambda: fi.turn(None, st.s, st.actor, st.project, t["id"],
                                                             body_of(st, t, "c1"))))
    assert list(busy) == [(str(st.path.resolve()), t["id"])]  # a new turn could not start meanwhile
    assert fi.RUNNING == {}
    t = st.r(fi.thread, st.actor, st.project, t["id"])
    assert t["version"] == 2 and len(t["messages"]) == 2 and not t["busy"]  # the answer was recorded


def test_a_replay_cancelled_while_reading_registers_nothing(st, agent, monkeypatch):
    t = new(st)
    done = say(st, t, "discuss", "Hi", "c1")
    gate = Gate(monkeypatch, "_prepare", after=True)  # found the receipt: no registration
    busy = asyncio.run(_cancel_inside(gate, lambda: fi.turn(None, st.s, st.actor, st.project, t["id"],
                                                             body_of(st, t, "c1"))))
    assert busy == {} and fi.RUNNING == {} and len(agent.calls) == 1
    assert st.r(fi.thread, st.actor, st.project, t["id"]) == done


async def test_http_discuss_plan_save_and_launch_starts_the_mission(api, monkeypatch):
    agent = Agent(monkeypatch)
    base, catalog = await setup(api)
    ideas = base + "/ideas"
    st = (await api.get(ideas)).json()
    assert set(st) >= {"available", "reason", "providers", "behaviour", "threads"} and st["threads"] == []
    r = await api.post(ideas, json={"forceId": catalog["forces"][0]["id"], "generation": catalog["generation"],
                                    "provider": "opencode", "model": "", "variant": ""})
    assert r.status_code == 400  # requestId required
    t = await post(api, ideas, forceId=catalog["forces"][0]["id"], generation=catalog["generation"],
                   provider="opencode", model="", variant="")
    path = f"{ideas}/{t['id']}"
    agent.replies += [{"text": "Hello.", "drafts": []},
                      {"text": "Plan.", "drafts": [{"objective": "Fix it", "tasks": [spec("fix")]}]}]
    t = await post(api, path, action="discuss", text="Fix our bug", version=t["version"],
                   generation=catalog["generation"])
    t = await post(api, path, action="plan", version=t["version"], generation=catalog["generation"])
    d = t["drafts"][0]
    t = await post(api, path, action="save", version=t["version"], draft=d["id"], objective="Fix it now",
                   tasks=[spec("fix")])
    body = {"requestId": "launch-draft", "action": "launch", "version": t["version"], "draft": d["id"]}
    a, b = await asyncio.gather(api.post(path, json=body), api.post(path, json=body))
    assert a.status_code == b.status_code == 200, (a.text, b.text)
    mid = a.json()["mission"]
    assert b.json()["mission"] == mid and a.json()["drafts"][0]["mission"] == mid
    r = await api.post(path, json={**body, "requestId": "again", "version": a.json()["version"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "draft_launched"
    m = await until(api, f"{base}/missions/{mid}", lambda m: m["status"] == "completed")
    assert m["objective"] == "Fix it now" and [x["id"] for x in m["tasks"]] == ["fix"]
    assert (await api.get(path)).json()["drafts"][0]["mission"] == mid
    assert [x["id"] for x in (await api.get(ideas)).json()["threads"]] == [t["id"]]
    r = await post(api, path, action="delete", version=(await api.get(path)).json()["version"])
    assert r == {"deleted": t["id"]} and (await api.get(path)).status_code == 404
    assert (await api.get(f"{base}/missions/{mid}")).status_code == 200
    assert BASE in base


async def test_http_new_discussions_follow_the_studio_agent_preferences_and_keep_them(api, monkeypatch):
    agent = Agent(monkeypatch)
    base, catalog = await setup(api)
    ideas = base + "/ideas"
    r = await api.put("/api/v1/agent-preferences", json={"feature": "studio", "scope": "feature", "config": {
        "provider": "opencode", "model": "fake/beta", "variant": "high", "instructions": "Prefer small missions."}})
    assert r.status_code == 200, r.text
    force = {"forceId": catalog["forces"][0]["id"], "generation": catalog["generation"]}
    # no choice at all is no opt-in: nothing is started
    r = await api.post(ideas, json={**force, "requestId": "none"})
    assert r.status_code == 400 and r.json()["error"]["location"] == "provider"
    # the preferences answer a new discussion, the choice of the action wins over them
    t = await post(api, ideas, **force, agent={})
    assert (t["provider"], t["model"], t["variant"], t["instructions"]) == ("opencode", "fake/beta", "high",
                                                                            "Prefer small missions.")
    own = await post(api, ideas, **force, agent={"model": "fake/alpha", "instructions": "Only one mission."})
    assert (own["model"], own["variant"], own["instructions"]) == ("fake/alpha", "", "Only one mission.")
    # an explicit CLI is kept as asked; only the instructions come from the preferences
    pinned = await post(api, ideas, **force, provider="opencode", model="", variant="")
    assert (pinned["model"], pinned["variant"], pinned["instructions"]) == ("", "", "Prefer small missions.")
    # later preference changes leave existing discussions as they were started
    await api.put("/api/v1/agent-preferences", json={"feature": "studio", "scope": "feature", "config": {}})
    t = await post(api, f"{ideas}/{t['id']}", action="discuss", text="Fix our bug", version=t["version"],
                   generation=catalog["generation"])
    assert agent.calls[-1][0]["instructions"] == "Prefer small missions."
    assert t["messages"][-1]["agent"] == {"provider": "opencode", "model": "fake/beta", "variant": "high",
                                          "instructions": "Prefer small missions."}
    r = await api.post(ideas, json={**force, "requestId": "bad", "agent": {"provider": "opencode", "temperature": 1}})
    assert r.status_code == 400 and r.json()["error"]["location"] == "agent"


def test_the_prompt_carries_the_discussion_instructions_after_the_rules(st):
    c = cat(st)
    force = c["forces"][0]
    thread = {"forceId": force["id"], "messages": [], "drafts": [], "instructions": "Answer in French."}
    p = fi._agent().build_prompt(thread, c, force, "discuss", "Hello")
    assert "THE USER'S INSTRUCTIONS FOR YOU" in p and "Answer in French." in p
    assert p.index("RULES") < p.index("Answer in French.") < p.index("THE USER'S MESSAGE")
    assert "INSTRUCTIONS FOR YOU" not in fi._agent().build_prompt({**thread, "instructions": ""}, c, force,
                                                                  "discuss", "Hello")
