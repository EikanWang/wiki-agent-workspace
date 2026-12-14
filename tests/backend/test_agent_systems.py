"""Agent systems: designing a team of agents (roles, skills, machines, links) and running it on a task.

The fake agent CLI answers "echo: <message>", so a route block written in the task comes back as the entry agent's
own route: that is how these tests steer the runs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path


def route(obj: dict) -> str:
    # backticks as \u0060 in the JSON: a route can carry, in a task, the route of the agent it is given to
    return "```waw-route\n" + json.dumps(obj).replace("`", "\\u0060") + "\n```"


async def wait_run(api, rid: str, until=("completed", "failed", "cancelled", "interrupted"), timeout: float = 60) -> dict:
    for _ in range(int(timeout * 10)):
        r = (await api.get(f"/api/v1/agent-runs/{rid}")).json()
        if r["status"] in until:
            return r
        await asyncio.sleep(0.1)
    raise AssertionError(f"run {rid} still {r['status']}")


def agent(i: str, **kw) -> dict:
    return {"id": i, "name": i.title(), "role": f"the {i}", **kw}


async def design(api, body: dict) -> dict:
    s = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    r = await api.put(f"/api/v1/agent-systems/{s['id']}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def prompts(h, run: dict) -> dict[str, list[str]]:
    from backend.app.models import Job

    out: dict[str, list[str]] = {}
    with h.ctx.db.read() as s:
        for st in run["steps"]:
            if st.get("job_id"):
                out.setdefault(st["agent"], []).append(s.get(Job, st["job_id"]).prompt)
    return out


async def test_designing_a_system_templates_and_validation(running_app, tmp_path: Path):
    h = await running_app()
    api = h.api
    lst = (await api.get("/api/v1/agent-systems")).json()
    assert {t["id"] for t in lst["templates"]} == {"blank", "supervisor", "pipeline", "critic"} and lst["systems"] == []
    s = (await api.post("/api/v1/agent-systems", json={"template": "supervisor", "name": "My team"})).json()
    assert s["name"] == "My team" and s["entry"] == "lead" and {e["kind"] for e in s["edges"]} == {"delegate", "review"}
    assert (await api.get("/api/v1/agent-systems")).json()["systems"][0]["agents"] == 4
    opts = (await api.get("/api/v1/agent-systems-options")).json()
    assert "opencode" in opts["providers"] and isinstance(opts["skills"], list)
    base = {"name": "T", "agents": [agent("a"), agent("b")], "edges": [], "entry": "a"}
    for bad, code in ((base | {"agents": [agent("A b")]}, "INVALID_AGENT"), (base | {"agents": [agent("a"), agent("a")]}, "INVALID_AGENT"),
                      (base | {"edges": [{"source": "a", "target": "zz"}]}, "INVALID_LINK"),
                      (base | {"edges": [{"source": "a", "target": "a"}]}, "INVALID_LINK"), (base | {"entry": "zz"}, "INVALID_ENTRY")):
        r = await api.put(f"/api/v1/agent-systems/{s['id']}", json=bad)
        assert r.status_code == 400 and r.json()["error"]["code"] == code, r.text
    ok = (await api.put(f"/api/v1/agent-systems/{s['id']}", json=base | {"edges": [{"source": "a", "target": "b", "kind": "handoff"}] * 2})).json()
    assert ok["edges"] == [{"id": "a-handoff-b", "source": "a", "target": "b", "kind": "handoff", "note": ""}]
    assert (await api.post("/api/v1/agent-systems", json={"template": "nope"})).status_code == 400
    assert (await api.delete(f"/api/v1/agent-systems/{s['id']}")).status_code == 200
    assert (await api.get(f"/api/v1/agent-systems/{s['id']}")).status_code == 404


async def test_a_supervisor_delegates_in_parallel_its_answer_is_reviewed_and_skills_are_per_agent(running_app, workspace: Path, tmp_path: Path):
    ws_skill = workspace / ".opencode" / "skills" / "wiki-style"
    ws_skill.mkdir(parents=True)
    (ws_skill / "SKILL.md").write_text("---\nname: wiki-style\ndescription: How wiki pages are written\n---\nx\n")
    h = await running_app()
    api = h.api
    opts = (await api.get("/api/v1/agent-systems-options")).json()
    assert "wiki-style" not in {x["name"] for x in opts["skills"]} and str(workspace) in opts["open_folders"]
    sk = tmp_path / "skills" / ".opencode" / "skills" / "kernel-bench"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: kernel-bench\ndescription: Benchmark a GPU kernel\n---\nRun it.\n")
    s = await design(api, {"name": "Team", "description": "test team", "entry": "lead",
                           "agents": [agent("lead", instructions="Split the work."), agent("coder", skills=[str(sk / "SKILL.md")]),
                                      agent("researcher", read_only=True, web_search=True), agent("reviewer")],
                           "edges": [{"source": "lead", "target": "coder", "kind": "delegate", "note": "code"},
                                     {"source": "lead", "target": "researcher", "kind": "delegate"},
                                     {"source": "lead", "target": "reviewer", "kind": "review"}]})
    task = "Build it.\n" + route({"delegate": [{"to": "coder", "task": "write the kernel"}, {"to": "researcher", "task": "find papers"}]})
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": task})
    assert r.status_code == 201, r.text
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", (run["error"], [(x["agent"], x["kind"], x["status"], x["error"]) for x in run["steps"]])
    kinds = [(st["agent"], st["kind"]) for st in run["steps"]]
    assert kinds[0] == ("lead", "task") and set(kinds[1:3]) == {("coder", "delegated"), ("researcher", "delegated")}
    assert kinds[3:] == [("lead", "results"), ("reviewer", "review")]
    assert run["steps"][0]["route"]["delegate"][0]["to"] == "coder" and "waw-route" not in run["steps"][0]["text"]
    assert "echo: A task delegated to you by Lead (lead):\nwrite the kernel" in run["steps"][1]["text"] + run["steps"][2]["text"]
    assert "## From Coder (coder)" in run["steps"][3]["message"] and "## From Researcher (researcher)" in run["steps"][3]["message"]
    assert run["result"] == run["steps"][3]["text"] and run["turns"] == 5
    p = prompts(h, run)
    assert "You may delegate tasks to: Coder (coder) — code; Researcher (researcher)." in p["lead"][0]
    assert "reviewed by Reviewer (reviewer)" in p["lead"][0] and "You review the final answers of Lead (lead)" in p["reviewer"][0]
    assert "kernel-bench: Benchmark a GPU kernel — " + str(sk / "SKILL.md") in p["coder"][0]
    assert "kernel-bench" not in p["lead"][0] and "READ ONLY" in p["researcher"][0]
    assert not any("wiki-style" in x or "SKILLS of the current folder" in x for v in p.values() for x in v)  # only the skills given
    assert f"SHARED FOLDER: {run['folder']}" in p["coder"][0] and Path(run["folder"]).is_dir()
    from backend.app.models import AgentSession, Job

    with h.ctx.db.read() as db:
        jobs = {st["agent"]: json.loads(db.get(Job, st["job_id"]).context_json) for st in run["steps"]}
        assert jobs["researcher"]["_web_search"] is True and jobs["researcher"]["_read_only"] is True and "_web_search" not in jobs["coder"]
        assert jobs["coder"]["_cwd"] == run["folder"]
        # one session per agent for the whole run (the lead's two turns share it)
        lead_jobs = [db.get(Job, st["job_id"]).session_id for st in run["steps"] if st["agent"] == "lead"]
        assert len(set(lead_jobs)) == 1 and db.get(AgentSession, lead_jobs[0]).origin == "agentsys"
    runs = (await api.get(f"/api/v1/agent-systems/{s['id']}/runs")).json()["runs"]
    assert runs[0]["id"] == run["id"] and runs[0]["status"] == "completed"
    assert (await api.delete(f"/api/v1/agent-runs/{run['id']}")).status_code == 200
    assert (await api.get(f"/api/v1/agent-runs/{run['id']}")).status_code == 404


async def test_handoffs_approval_routes_that_cannot_be_followed_limits_and_stopping(running_app, tmp_path: Path):
    h = await running_app()
    api = h.api
    s = await design(api, {"name": "Pipe", "entry": "spec", "agents": [agent("spec"), agent("impl", approval=True)],
                           "edges": [{"source": "spec", "target": "impl", "kind": "handoff"}]})
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": "Do it.\n" + route({"handoff": {"to": "impl", "message": "build"}})})
    run = await wait_run(api, r.json()["id"], until=("waiting", "completed", "failed"))
    assert run["status"] == "waiting" and run["waiting"]["agent"] == "impl" and run["steps"][-1]["status"] == "waiting"
    assert (await api.post(f"/api/v1/agent-runs/{run['id']}/approve", json={"note": "use C++"})).status_code == 200
    run = await wait_run(api, run["id"])
    assert run["status"] == "completed" and [(x["agent"], x["kind"]) for x in run["steps"]] == [("spec", "task"), ("impl", "handoff")]
    assert run["result"].startswith("echo: Work handed off to you by Spec (spec):\nbuild")
    assert "Note from the user, who approved this turn: use C++" in prompts(h, run)["impl"][0]
    assert (await api.post(f"/api/v1/agent-runs/{run['id']}/approve", json={})).status_code == 409
    # refused at the gate: the run stops
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": route({"handoff": {"to": "impl"}})})
    await wait_run(api, r.json()["id"], until=("waiting",))
    await api.post(f"/api/v1/agent-runs/{r.json()['id']}/approve", json={"approve": False, "note": "not now"})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "cancelled" and "not now" in run["error"]
    # a route to an agent it is not linked to: the agent is asked again, once it answers without a block it is final
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": route({"delegate": [{"to": "impl", "task": "x"}]})})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed" and [x["kind"] for x in run["steps"]] == ["task", "fix"]
    assert "cannot delegate" in run["steps"][1]["message"]
    # the turn limit
    s2 = await design(api, {"name": "Tiny", "entry": "spec", "agents": [agent("spec"), agent("impl")], "limits": {"max_turns": 1},
                            "edges": [{"source": "spec", "target": "impl", "kind": "handoff"}]})
    r = await api.post(f"/api/v1/agent-systems/{s2['id']}/runs", json={"task": route({"handoff": {"to": "impl"}})})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "failed" and "limit of 1 turns" in run["error"]
    # stopping a run in progress
    r = await api.post(f"/api/v1/agent-systems/{s2['id']}/runs", json={"task": "[[sleep:20]]"})
    await asyncio.sleep(0.5)
    assert (await api.delete(f"/api/v1/agent-systems/{s2['id']}")).status_code == 409
    run = (await api.post(f"/api/v1/agent-runs/{r.json()['id']}/cancel")).json()
    assert run["status"] == "cancelled" and run["steps"][0]["status"] in ("cancelled", "failed")
    # an unknown machine is refused before the run starts
    s3 = await design(api, {"name": "Far", "entry": "a", "agents": [agent("a", machine="nowhere")]})
    r = await api.post(f"/api/v1/agent-systems/{s3['id']}/runs", json={"task": "hi"})
    assert r.status_code == 404, r.text


async def test_a_critic_sends_the_answer_back_until_it_approves(running_app):
    h = await running_app()
    api = h.api
    s = (await api.post("/api/v1/agent-systems", json={"template": "critic"})).json()
    # the writer's answer keeps the first block (only the last one is its route): the critic's echo asks for a revision
    task = route({"verdict": "revise", "feedback": "add an example"}) + "\n" + route({"final": True})
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": task})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", run["error"]
    assert [(x["agent"], x["kind"]) for x in run["steps"]] == [("writer", "task"), ("critic", "review"), ("writer", "revise"), ("critic", "review")]
    assert run["steps"][1]["route"]["verdict"] == "revise" and run["steps"][2]["message"] == "add an example"
    assert run["result"] == run["steps"][2]["text"] and "Review feedback from Critic (critic)" in run["result"]


async def test_an_agent_on_a_machine_acts_there_through_the_helpers(running_app, tmp_path: Path, workspace, fake_env):
    from test_machine_chat import _start

    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    s = await design(api, {"name": "Far", "entry": "ops", "agents": [agent("ops", machine="box", references=["/srv/kb-on-box"])]})
    out = tmp_path / "there"
    out.mkdir()
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": f"[[run:on-box 'echo made > {out}/a.txt' && echo ok]]"})
    assert r.status_code == 201, r.text
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", run["error"]
    assert (out / "a.txt").read_text() == "made\n"
    p = prompts(h, run)["ops"][0]
    assert "driving the machine 'box'" in p and "You are Ops (id ops)" in p and "works on the machine box" in p
    assert "REFERENCE FOLDERS (on the machine box), read-only background for your work: /srv/kb-on-box." in p
    from backend.app.models import Job

    with h.ctx.db.read() as db:
        c = json.loads(db.get(Job, run["steps"][0]["job_id"]).context_json)
    assert c["_cwd"] == run["folder"] and c["_network"] is True and "_remote" not in c
    assert any("me@box" in json.loads(x) for x in (fake_env / "ssh_calls.log").read_text().splitlines())


def module(i: str, system_id: str, **kw) -> dict:
    return {"id": i, "name": i.title(), "role": f"the {i} team", "type": "module", "system_id": system_id, **kw}


async def test_modules_are_checked_when_a_system_is_saved_and_deleted(running_app):
    h = await running_app()
    api = h.api
    inner = await design(api, {"name": "Inner", "entry": "w", "agents": [agent("w")]})
    outer = await design(api, {"name": "Outer", "entry": "m", "agents": [module("m", inner["id"], instructions="x", skills=["/a/SKILL.md"])]})
    m = outer["agents"][0]
    assert m["type"] == "module" and m["system_id"] == inner["id"] and m["skills"] == [] and m["instructions"] == ""
    assert outer["agents"][0]["max_turns"] is None and (await api.get(f"/api/v1/agent-systems/{inner['id']}")).json()["used_by"] == [
        {"id": outer["id"], "name": "Outer"}]
    rows = {r["name"]: r for r in (await api.get("/api/v1/agent-systems")).json()["systems"]}
    assert rows["Outer"]["modules"] == 1 and rows["Inner"]["modules"] == 0
    bad = [({"name": "Outer", "agents": [{"id": "m", "name": "M", "type": "module"}]}, "does not say"),
           ({"name": "Outer", "agents": [module("m", "nope")]}, "does not exist"),
           ({"name": "Outer", "agents": [module("m", outer["id"])]}, "cannot contain itself")]
    for body, msg in bad:
        r = await api.put(f"/api/v1/agent-systems/{outer['id']}", json=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_MODULE" and msg in r.text, r.text
    # Inner cannot contain Outer, which contains Inner
    r = await api.put(f"/api/v1/agent-systems/{inner['id']}", json={"name": "Inner", "agents": [agent("w"), module("back", outer["id"])]})
    assert r.status_code == 400 and "contain each other: Inner → Outer → Inner" in r.text, r.text
    # nesting depth: a chain of systems, each with a module running the previous one
    prev = inner["id"]
    for k in range(6):
        prev = (await design(api, {"name": f"L{k + 1}", "entry": "m", "agents": [module("m", prev)]}))["id"]
    r = await api.post("/api/v1/agent-systems", json={"template": "blank"})
    r = await api.put(f"/api/v1/agent-systems/{r.json()['id']}", json={"name": "L7", "entry": "m", "agents": [module("m", prev)]})
    assert r.status_code == 400 and "7 levels deep; at most 6" in r.text, r.text
    # a level added at the bottom deepens every system above it
    leaf = await design(api, {"name": "Leaf", "agents": [agent("x")]})
    r = await api.put(f"/api/v1/agent-systems/{inner['id']}", json={"name": "Inner", "entry": "w", "agents": [agent("w"), module("leaf", leaf["id"])]})
    assert r.status_code == 400 and '"L6" would nest modules 7 levels deep' in r.json()["error"]["message"], r.text
    # a system used as a module cannot be deleted
    r = await api.delete(f"/api/v1/agent-systems/{inner['id']}")
    assert r.status_code == 409 and r.json()["error"]["code"] == "MODULE_IN_USE" and "Outer" in r.text
    # a run snapshots the whole tree; an empty module system is refused before the run starts
    await api.put(f"/api/v1/agent-systems/{leaf['id']}", json={"name": "Leaf", "agents": []})
    lone = await design(api, {"name": "Lone", "entry": "m", "agents": [module("m", leaf["id"])]})
    r = await api.post(f"/api/v1/agent-systems/{lone['id']}/runs", json={"task": "x"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "EMPTY_SYSTEM" and "Leaf" in r.text


async def test_nested_modules_work_as_one_agent_each_with_their_own_team(running_app):
    h = await running_app()
    api = h.api
    test = await design(api, {"name": "Testing", "entry": "tester", "agents": [agent("tester")]})
    research = await design(api, {"name": "Research team", "entry": "planner", "agents": [agent("planner"), agent("searcher")],
                                  "edges": [{"source": "planner", "target": "searcher", "kind": "delegate"}]})
    build = await design(api, {"name": "Build team", "entry": "coder", "agents": [agent("coder"), agent("reviewer"), module("test", test["id"])],
                               "edges": [{"source": "coder", "target": "test", "kind": "delegate"},
                                         {"source": "coder", "target": "reviewer", "kind": "review"}]})
    top = await design(api, {"name": "Release", "entry": "lead", "agents": [agent("lead"), module("research", research["id"]), module("build", build["id"])],
                             "edges": [{"source": "lead", "target": "research", "kind": "delegate"},
                                       {"source": "lead", "target": "build", "kind": "delegate"}]})
    task = "Ship it.\n" + route({"delegate": [
        {"to": "research", "task": "Look.\n" + route({"delegate": [{"to": "searcher", "task": "find papers"}]})},
        {"to": "build", "task": "Make.\n" + route({"delegate": [{"to": "test", "task": "run the tests"}]})}]})
    r = await api.post(f"/api/v1/agent-systems/{top['id']}/runs", json={"task": task})
    assert r.status_code == 201, r.text
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", (run["error"], [(x["key"], x["kind"], x["status"], x["error"]) for x in run["steps"]])
    got = {(x["key"], x["path"], x["kind"]) for x in run["steps"]}
    assert got == {("lead", "", "task"), ("research/planner", "research", "delegated"), ("research/searcher", "research", "delegated"),
                   ("research/planner", "research", "results"), ("build/coder", "build", "delegated"),
                   ("build/test/tester", "build/test", "delegated"), ("build/coder", "build", "results"),
                   ("build/reviewer", "build", "review"), ("lead", "", "results"),
                   # the lead's echo of the results quotes the tasks it gave, with their inner routes: it is asked to fix it
                   ("lead", "", "fix")}
    assert run["turns"] == 10 and [x["key"] for x in run["steps"]][-1] == "lead"
    by = {(x["key"], x["kind"]): x for x in run["steps"]}
    assert by[("build/test/tester", "delegated")]["source"] == "build/coder"
    assert "A task delegated to you by Coder (build/coder):\nrun the tests" in by[("build/test/tester", "delegated")]["text"]
    assert "A task delegated to you by Lead (lead):\nLook." in by[("research/planner", "delegated")]["text"]
    lead_results = by[("lead", "results")]["message"]
    assert "## From Research (research)" in lead_results and "## From Build (build)" in lead_results and "From Searcher" in lead_results
    assert set(run["sessions"]) == {"lead", "research/planner", "research/searcher", "build/coder", "build/reviewer", "build/test/tester"}
    assert len(set(run["sessions"].values())) == 6
    snap = {a["id"]: a for a in run["system"]["agents"]}
    assert snap["build"]["system"]["name"] == "Build team" and snap["build"]["system"]["agents"][2]["system"]["name"] == "Testing"
    p = prompts(h, run)
    assert "- Research (id research) — the research team; a module: a team of 2 (Planner, Searcher) that works as one teammate" in p["lead"][0]
    assert "You may delegate tasks to: Research (research); Build (build)." in p["lead"][0]
    assert "the module Test (build/test) of the agent system \"Build team\"" in p["tester"][0] and "You are its entry agent" in p["tester"][0]
    assert "Your answers go to whoever in this team gave you the work." in p["searcher"][0] and "Lead" not in p["searcher"][0]
    assert "You may delegate tasks to: Test (test)." in p["coder"][0] and "reviewed by Reviewer (reviewer)" in p["coder"][0]


async def test_links_of_a_module_box_are_its_entry_agents_and_each_module_has_its_own_sessions_and_cap(running_app):
    h = await running_app()
    api = h.api
    inner = await design(api, {"name": "Inner", "entry": "worker", "agents": [agent("worker"), agent("helper")],
                               "edges": [{"source": "worker", "target": "helper", "kind": "delegate"}]})
    top = await design(api, {"name": "Top", "entry": "m", "agents": [module("m", inner["id"]), agent("fin")],
                             "edges": [{"source": "m", "target": "fin", "kind": "handoff", "note": "when done"}]})
    r = await api.post(f"/api/v1/agent-systems/{top['id']}/runs", json={"task": "Go.\n" + route({"handoff": {"to": "../fin", "message": "finish"}})})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", run["error"]
    assert [(x["key"], x["kind"]) for x in run["steps"]] == [("m/worker", "task"), ("fin", "handoff")]
    assert run["result"].startswith("echo: Work handed off to you by Worker (m/worker):\nfinish")
    w = prompts(h, run)["worker"][0]
    assert "You may hand the work off to: Fin (../fin) — when done." in w and "You may delegate tasks to: Helper (helper)." in w
    assert "Names starting with ../ are outside your team" in w
    # the same system used by two module nodes: two instances, each with its own sessions
    two = await design(api, {"name": "Two", "entry": "lead", "agents": [agent("lead"), module("m1", inner["id"]), module("m2", inner["id"])],
                             "edges": [{"source": "lead", "target": "m1", "kind": "delegate"}, {"source": "lead", "target": "m2", "kind": "delegate"}]})
    r = await api.post(f"/api/v1/agent-systems/{two['id']}/runs", json={"task": route({"delegate": [{"to": "m1", "task": "a"}, {"to": "m2", "task": "b"}]})})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", run["error"]
    assert {"m1/worker", "m2/worker"} <= set(run["sessions"]) and run["sessions"]["m1/worker"] != run["sessions"]["m2/worker"]
    # a module's cap on its turns ends the run when the work inside it needs more
    capped = await design(api, {"name": "Capped", "entry": "m", "agents": [module("m", inner["id"], max_turns=1)]})
    r = await api.post(f"/api/v1/agent-systems/{capped['id']}/runs", json={"task": route({"delegate": [{"to": "helper", "task": "help"}]})})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "failed" and "the module M (m) reached its limit of 1 turns" in run["error"]
    assert [x["key"] for x in run["steps"]] == ["m/worker"]


async def test_a_module_reviews_and_parallel_approvals_wait_each_at_its_own_gate(running_app):
    h = await running_app()
    api = h.api
    crit = await design(api, {"name": "Critics", "entry": "chief", "agents": [agent("chief")]})
    s = await design(api, {"name": "Doc", "entry": "writer", "agents": [agent("writer"), module("crit", crit["id"])],
                           "edges": [{"source": "writer", "target": "crit", "kind": "review"}]})
    task = route({"verdict": "revise", "feedback": "add an example"}) + "\n" + route({"final": True})
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": task})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", run["error"]
    assert [(x["key"], x["kind"]) for x in run["steps"]] == [("writer", "task"), ("crit/chief", "review"), ("writer", "revise"), ("crit/chief", "review")]
    assert run["steps"][2]["message"] == "add an example" and "Review feedback from Crit (crit)" in run["result"]
    c = prompts(h, run)["chief"][0]
    assert "You review the final answers of Writer (../writer)." in c and '{"verdict": "approve"}' in c
    # two agents with approval delegated in parallel: both wait, each is approved on its own
    par = await design(api, {"name": "Par", "entry": "lead", "agents": [agent("lead"), agent("a", approval=True), agent("b", approval=True)],
                             "edges": [{"source": "lead", "target": "a", "kind": "delegate"}, {"source": "lead", "target": "b", "kind": "delegate"}]})
    r = await api.post(f"/api/v1/agent-systems/{par['id']}/runs", json={"task": route({"delegate": [{"to": "a", "task": "x"}, {"to": "b", "task": "y"}]})})
    rid = r.json()["id"]
    for _ in range(300):
        run = (await api.get(f"/api/v1/agent-runs/{rid}")).json()
        if len(run.get("waitings") or []) == 2:
            break
        await asyncio.sleep(0.1)
    assert run["status"] == "waiting" and {w["agent"] for w in run["waitings"]} == {"a", "b"} and run["waiting"] == run["waitings"][0]
    step_b = next(w["step"] for w in run["waitings"] if w["agent"] == "b")
    assert (await api.post(f"/api/v1/agent-runs/{rid}/approve", json={"step": 999})).status_code == 409
    r = await api.post(f"/api/v1/agent-runs/{rid}/approve", json={"step": step_b, "note": "for b"})
    assert r.status_code == 200 and r.json()["step"] == step_b
    for _ in range(300):
        run = (await api.get(f"/api/v1/agent-runs/{rid}")).json()
        if [w["agent"] for w in run["waitings"]] == ["a"] and any(x["agent"] == "b" and x["status"] == "completed" for x in run["steps"]):
            break
        await asyncio.sleep(0.1)
    assert run["status"] == "waiting" and [w["agent"] for w in run["waitings"]] == ["a"]
    assert (await api.post(f"/api/v1/agent-runs/{rid}/approve", json={"note": "for a"})).status_code == 200
    run = await wait_run(api, rid)
    assert run["status"] == "completed" and run["waitings"] == [] and run["waiting"] is None
    p = prompts(h, run)
    assert "Note from the user, who approved this turn: for a" in p["a"][0] and "for b" in p["b"][0]


async def test_a_wiki_discussion_answered_by_an_agent_system_continues_with_the_same_team(running_app, workspace: Path):
    from conftest import anchor_for
    from backend.app.kv import kv_get, kv_put
    from backend.app.models import Job

    h = await running_app()
    api = h.api
    team = await design(api, {"name": "Docs team", "entry": "lead", "agents": [agent("lead"), agent("helper")],
                              "edges": [{"source": "lead", "target": "helper", "kind": "delegate"}]})
    doc = await api.open_doc()
    anchor = anchor_for(doc["text"], "captures PyTorch operations")
    question = "Why capture?\n" + route({"delegate": [{"to": "helper", "task": "look it up"}]})
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={**anchor, "version_sha256": doc["sha256"], "question": question, "model_choice": {"agent_system": team["id"]}})
    assert r.status_code == 201, r.text
    out = r.json()
    events = await api.wait_job(out["job_id"])
    types = [e["type"] for e in events]
    assert types[-1] == "completed", events[-3:]
    sysev = next(e["payload"] for e in events if e["type"] == "agent_system")
    assert sysev["system_id"] == team["id"] and sysev["name"] == "Docs team"
    progress = [e["payload"]["text"] for e in events if e["type"] == "delta"]
    assert progress and progress[0].startswith("**▣ Docs team** is working on it")
    assert any("Lead — the question → delegates to helper" in p for p in progress)
    assert any("Helper — delegated by Lead" in p for p in progress)
    run = (await api.get(f"/api/v1/agent-runs/{sysev['run_id']}")).json()
    assert run["status"] == "completed" and run["title"] == question and run["discussion"]["thread_id"] == out["thread_id"]
    assert [(x["agent"], x["kind"]) for x in run["steps"]] == [("lead", "task"), ("helper", "delegated"), ("lead", "results")]
    assert "docs/guide.md" in run["task"] and "Why capture?" in run["task"]  # the prompt the discussion builds
    assert events[-1]["payload"]["text"] == run["result"]
    t = (await api.threads(doc["document_id"]))["threads"][0]
    ans = t["messages"][1]
    assert ans["content"] == run["result"] and ans["agent_system"] == sysev and ans["status"] == "completed"
    p = prompts(h, run)
    assert "this run answers the user's question in one of their discussions" in p["lead"][0]
    # the team works in the wiki, like the discussion's single agent (its notes go to the run's shared folder)
    assert run["workdir"] == {"path": str(workspace), "machine": "local", "remote": False, "wiki": True}
    assert f"WORKING FOLDER: {workspace} is the user's wiki" in p["helper"][0] and f"shared folder {run['folder']}, not in the wiki" in p["helper"][0]
    with h.ctx.db.read() as db:
        relay = db.get(Job, out["job_id"])
        assert relay.kind == "agentsys-answer" and relay.session_id == out["session_id"]
        ctxs = [json.loads(db.get(Job, st["job_id"]).context_json) for st in run["steps"]]
    assert all(c["_cwd"] == str(workspace) and c["_writable"] == [run["folder"]] for c in ctxs)
    # the next question goes to the same team: a new run with the earlier run's sessions and folder
    r = await api.post(f"/api/v1/threads/{out['thread_id']}/messages", json={"text": "And then?"})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    run2_id = next(e["payload"]["run_id"] for e in events if e["type"] == "agent_system")
    run2 = (await api.get(f"/api/v1/agent-runs/{run2_id}")).json()
    assert run2["status"] == "completed" and run2["resumed_from"] == run["id"] and run2["folder"] == run["folder"]
    assert run2["sessions"]["lead"] == run["sessions"]["lead"] and "And then?" in run2["task"]
    with h.ctx.db.read() as db:
        assert db.get(Job, run2["steps"][0]["job_id"]).session_id == run["sessions"]["lead"]
    runs = (await api.get(f"/api/v1/agent-systems/{team['id']}/runs")).json()["runs"]
    assert [x["title"] for x in runs] == ["And then?", question]
    # an earlier run that worked in its own folder (as runs did before): the next one keeps the shared folder, with
    # new agent sessions, since an agent CLI's session belongs to the folder it was started in
    kv_put(h.ctx, f"agent_system_run:{run2_id}", {**kv_get(h.ctx, f"agent_system_run:{run2_id}", None), "workdir": None})
    r = await api.post(f"/api/v1/threads/{out['thread_id']}/messages", json={"text": "And now?"})
    events = await api.wait_job(r.json()["job_id"])
    run3 = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert run3["status"] == "completed" and run3["resumed_from"] == run2_id and run3["folder"] == run["folder"]
    assert run3["sessions"]["lead"] != run["sessions"]["lead"] and run3["workdir"]["path"] == str(workspace)
    # choosing a session (another agent) answers with it, and the discussion leaves the team
    r = await api.post(f"/api/v1/threads/{out['thread_id']}/messages", json={"text": "Plain agent?", "session_id": out["session_id"]})
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["payload"]["text"].endswith("Plain agent?") and not any(e["type"] == "agent_system" for e in events)
    r = await api.post(f"/api/v1/threads/{out['thread_id']}/messages", json={"text": "Still plain?"})
    events = await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as db:
        assert db.get(Job, r.json()["job_id"]).kind == "turn"
    # where systems do not answer, and systems that do not exist
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={**anchor, "version_sha256": doc["sha256"], "question": "x", "pr_review": True, "model_choice": {"agent_system": team["id"]}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "AGENT_SYSTEM_NOT_HERE"
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={**anchor, "version_sha256": doc["sha256"], "question": "x", "model_choice": {"agent_system": "nope"}})
    assert r.status_code == 404


async def test_a_folder_chat_with_a_system_its_side_questions_and_stopping_the_answer(running_app):
    from test_chats import start_chat

    h = await running_app()
    api = h.api
    team = await design(api, {"name": "Chat team", "entry": "lead", "agents": [agent("lead")]})
    _, d = await start_chat(api, "Team chat")
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "Hello team", "model_choice": {"agent_system": team["id"]}})
    assert r.status_code == 201, r.text
    chat = r.json()
    events = await api.wait_job(chat["job_id"])
    assert events[-1]["type"] == "completed" and "Hello team" in events[-1]["payload"]["text"]
    first_run = next(e["payload"]["run_id"] for e in events if e["type"] == "agent_system")
    assert (await api.get(f"/api/v1/agent-runs/{first_run}")).json()["workdir"]["wiki"] is True  # the team works in the wiki
    # (not in a Control Center chat, answered from the data in its prompt: its team keeps the run's own folder)
    cc = (await api.post("/api/v1/chats", json={"title": "Control", "scope": "control_center", "sources": []})).json()
    cd = (await api.get("/api/v1/documents/open", params={"path": cc["path"]})).json()
    r = await api.post(f"/api/v1/documents/{cd['document_id']}/threads", json={"whole_document": True, "version_sha256": cd["sha256"],
                       "question": "What needs attention?", "model_choice": {"agent_system": team["id"]}})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    cc_run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert cc_run["status"] == "completed" and cc_run["workdir"] is None
    assert f"SHARED FOLDER: {cc_run['folder']}" in prompts(h, cc_run)["lead"][0]
    # a side question of that chat is answered by the same system, in a run of its own
    t = (await api.threads(d["document_id"]))["threads"][0]
    side = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"version_sha256": d["sha256"], "question": "Why?",
                          "quote": "Hello", "side_of": chat["thread_id"], "side_message_id": t["messages"][1]["id"]})
    assert side.status_code == 201, side.text
    events = await api.wait_job(side.json()["job_id"])
    side_run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert side_run["id"] != first_run and side_run["resumed_from"] is None and side_run["status"] == "completed"
    # Stop on the answer stops the run
    r = await api.post(f"/api/v1/threads/{chat['thread_id']}/messages", json={"text": "Take your time [[sleep:20]]"})
    job = r.json()["job_id"]
    from backend.app.kv import kv_get

    run_id = None
    for _ in range(100):
        m = kv_get(h.ctx, f"agent_system_thread:{chat['thread_id']}", None)
        if m and m["run_id"] != first_run:
            run_id = m["run_id"]
            run = (await api.get(f"/api/v1/agent-runs/{run_id}")).json()
            if run["steps"] and run["steps"][0]["status"] == "running":
                break
        await asyncio.sleep(0.1)
    assert (await api.post(f"/api/v1/jobs/{job}/cancel")).status_code == 200
    events = await api.wait_job(job)
    assert events[-1]["type"] == "cancelled"
    run = (await api.get(f"/api/v1/agent-runs/{run_id}")).json()
    assert run["status"] == "cancelled" and run["steps"][0]["status"] in ("cancelled", "failed")
    t = next(x for x in (await api.threads(d["document_id"]))["threads"] if x["id"] == chat["thread_id"])
    assert t["messages"][-1]["status"] == "cancelled"


async def test_a_side_question_answered_by_a_system_is_given_to_the_team(running_app):
    from test_chats import start_chat

    h = await running_app()
    api = h.api
    team = await design(api, {"name": "Side team", "entry": "lead", "agents": [agent("lead"), agent("helper")],
                              "edges": [{"source": "lead", "target": "helper", "kind": "delegate"}]})
    _, d = await start_chat(api, "Side chat")
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "Hello team", "model_choice": {"agent_system": team["id"]}})
    chat = r.json()
    events = await api.wait_job(chat["job_id"])
    main_run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert [x["kind"] for x in main_run["steps"]] == ["task"]  # (the chat itself: the lead's own choice, as designed)
    assert "YOU DELEGATE BEFORE YOU ANSWER" not in prompts(h, main_run)["lead"][0]
    # its side question: the lead that answers alone is sent back once to delegate
    t = (await api.threads(d["document_id"]))["threads"][0]
    side = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"version_sha256": d["sha256"], "question": "Why?",
                          "quote": "Hello", "side_of": chat["thread_id"], "side_message_id": t["messages"][1]["id"]})
    assert side.status_code == 201, side.text
    events = await api.wait_job(side.json()["job_id"])
    run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert run["discussion"]["side"] is True
    assert [(x["agent"], x["kind"]) for x in run["steps"]] == [("lead", "task"), ("lead", "nudge")]
    p = prompts(h, run)["lead"]
    assert "YOU DELEGATE BEFORE YOU ANSWER" in p[0] and "side question above was written for one agent" in p[0]
    assert "written for one agent answering alone (\"search and read" not in p[0]
    # it delegates: its answer after the helper's is final, and the helper is not asked to delegate
    q = "And how?\n" + route({"delegate": [{"to": "helper", "task": "look it up"}]})
    r = await api.post(f"/api/v1/threads/{side.json()['thread_id']}/messages", json={"text": q})
    assert r.status_code in (200, 201), r.text
    events = await api.wait_job(r.json()["job_id"])
    run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert run["discussion"]["side"] is True
    assert [(x["agent"], x["kind"]) for x in run["steps"]] == [("lead", "task"), ("helper", "delegated"), ("lead", "results")]
    assert "YOU DELEGATE BEFORE YOU ANSWER" not in prompts(h, run)["helper"][0]
    # a system whose entry is a module: the module's entry gets the side question, and is the one sent back
    outer = await design(api, {"name": "Outer side team", "entry": "m", "agents": [module("m", team["id"])]})
    _, d2 = await start_chat(api, "Module chat")
    r = await api.post(f"/api/v1/documents/{d2['document_id']}/threads", json={"whole_document": True, "version_sha256": d2["sha256"],
                       "question": "Hello module", "model_choice": {"agent_system": outer["id"]}})
    chat2 = r.json()
    await api.wait_job(chat2["job_id"])
    t = next(x for x in (await api.threads(d2["document_id"]))["threads"] if x["id"] == chat2["thread_id"])
    side = await api.post(f"/api/v1/documents/{d2['document_id']}/threads", json={"version_sha256": d2["sha256"], "question": "Why?",
                          "quote": "Hello", "side_of": chat2["thread_id"], "side_message_id": t["messages"][1]["id"]})
    assert side.status_code == 201, side.text
    events = await api.wait_job(side.json()["job_id"])
    run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert [(x["key"], x["kind"]) for x in run["steps"]] == [("m/lead", "task"), ("m/lead", "nudge")]
    from backend.app.agent_systems import progress

    assert "asked to delegate" in progress(run)


async def test_a_local_chat_answered_by_a_system_works_in_the_chats_folder(running_app, tmp_path: Path):
    from backend.app.models import Job

    h = await running_app()
    api = h.api
    team = await design(api, {"name": "Local team", "entry": "lead", "agents": [agent("lead"), agent("helper")],
                              "edges": [{"source": "lead", "target": "helper", "kind": "delegate"}]})
    proj = tmp_path / "proj"
    proj.mkdir()
    lc = (await api.post("/api/v1/local/chats", json={"path": str(proj), "title": "Build scripts"})).json()
    d = (await api.get(f"/api/v1/documents/open?path={lc['path']}")).json()
    q = "Write the notes.\n" + route({"delegate": [{"to": "helper", "task": "[[write:notes.txt:::from the team]]"}]})
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": q, "model_choice": {"agent_system": team["id"]}})
    assert r.status_code == 201, r.text
    chat = r.json()
    events = await api.wait_job(chat["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert run["workdir"] == {"path": str(proj), "machine": "local", "remote": False}
    assert (proj / "notes.txt").read_text() == "from the team"  # the helper wrote into the chat's folder, not the run's
    assert not (Path(run["folder"]) / "notes.txt").exists()
    with h.ctx.db.read() as db:
        assert all(json.loads(db.get(Job, st["job_id"]).context_json)["_cwd"] == str(proj) for st in run["steps"])
    p = prompts(h, run)
    assert f"WORKING FOLDER: {proj} is the folder of the user's chat" in p["lead"][0] and f"shared folder {run['folder']}" in p["lead"][0]
    assert f"the folder that is your working directory ({proj})" in run["task"]  # the prompt the Local chat builds
    # the follow-up goes on with the same team, in the same folder
    r = await api.post(f"/api/v1/threads/{chat['thread_id']}/messages", json={"text": "And now?"})
    events = await api.wait_job(r.json()["job_id"])
    run2 = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert run2["status"] == "completed" and run2["resumed_from"] == run["id"] and run2["workdir"]["path"] == str(proj)


async def test_a_machine_chat_takes_a_system_whose_agents_all_work_on_that_machine(running_app, tmp_path: Path, workspace, fake_env):
    from test_machine_chat import _start

    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    on_box = await design(api, {"name": "Box team", "entry": "ops", "agents": [agent("ops", machine="box")]})
    mixed = await design(api, {"name": "Mixed team", "entry": "ops", "agents": [agent("ops", machine="box"), agent("here")]})
    c = (await api.post("/api/v1/machines/box/chats", json={"title": "Drive box"})).json()
    d = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "x", "model_choice": {"agent_system": mixed["id"]}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "AGENT_SYSTEM_NOT_HERE"
    assert "on the machine box: every agent of \"Mixed team\" must work there" in r.json()["error"]["message"] and "Here works on this server" in r.text
    out = tmp_path / "there"
    out.mkdir()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": f"[[run:on-box 'echo made > {out}/a.txt' && pwd]]", "model_choice": {"agent_system": on_box["id"]}})
    assert r.status_code == 201, r.text
    chat = r.json()
    events = await api.wait_job(chat["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    assert (out / "a.txt").read_text() == "made\n"
    run = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    scratch = h.ctx.settings.state_dir / "machines" / "chat" / "box"
    assert run["workdir"] == {"path": str(scratch), "machine": "box", "remote": False}  # server mode: the chat agent's folder
    assert str(scratch) in run["result"]  # pwd: the team's agent worked in the chat's folder
    # machine mode (the chat's agent runs on box): the folder is there, the team reaches it through the helpers
    await api.patch("/api/v1/machines/box/chats", json={"workspace_id": c["workspace_id"], "path": c["path"], "mode": "machine"})
    r = await api.post(f"/api/v1/threads/{chat['thread_id']}/messages", json={"text": "and there?"})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    run2 = (await api.get(f"/api/v1/agent-runs/{next(e['payload']['run_id'] for e in events if e['type'] == 'agent_system')}")).json()
    assert run2["workdir"]["remote"] is True and run2["workdir"]["machine"] == "box"
    p = prompts(h, run2)["ops"][0]
    assert f"THE CHAT'S FOLDER is {run2['workdir']['path']} on the machine box" in p and "you run on this server" in p
    # a Local chat about a folder of this server: a team working on box cannot answer it
    proj = tmp_path / "proj"
    proj.mkdir()
    lc = (await api.post("/api/v1/local/chats", json={"path": str(proj)})).json()
    ld = (await api.get(f"/api/v1/documents/open?path={lc['path']}")).json()
    r = await api.post(f"/api/v1/documents/{ld['document_id']}/threads", json={"whole_document": True, "version_sha256": ld["sha256"],
                       "question": "x", "model_choice": {"agent_system": on_box["id"]}})
    assert r.status_code == 400 and "this chat's folder is on this server" in r.json()["error"]["message"] and "Ops works on box" in r.text


async def test_renaming_a_system_and_skills_made_in_the_designer(running_app, workspace: Path):
    ws_skill = workspace / ".opencode" / "skills" / "wiki-style"
    ws_skill.mkdir(parents=True)
    (ws_skill / "SKILL.md").write_text("---\nname: wiki-style\ndescription: How wiki pages are written\n---\nx\n")
    h = await running_app()
    api = h.api
    s = (await api.post("/api/v1/agent-systems", json={"template": "critic"})).json()
    # the side list's rename changes only the name
    r = await api.put(f"/api/v1/agent-systems/{s['id']}/name", json={"name": "  Docs team "})
    assert r.status_code == 200 and r.json()["name"] == "Docs team" and r.json()["agents"] == s["agents"]
    assert (await api.put(f"/api/v1/agent-systems/{s['id']}/name", json={"name": "   "})).status_code == 400
    assert (await api.put("/api/v1/agent-systems/nope/name", json={"name": "x"})).status_code == 404
    assert {x["id"]: x["name"] for x in (await api.get("/api/v1/agent-systems")).json()["systems"]}[s["id"]] == "Docs team"
    # a skill of the app's own, next to the folder's skills
    body = {"name": "kernel-bench", "description": "Benchmark a GPU kernel: \"warm\" runs\nfirst", "instructions": "Run it 5 times."}
    r = await api.post("/api/v1/agent-system-skills", json=body)
    assert r.status_code == 201, r.text
    made = r.json()["skill"]
    p = Path(made["path"])
    assert p == Path(h.ctx.settings.state_dir) / "agent-systems" / "skills" / "kernel-bench" / "SKILL.md"
    assert made["own"] is True and made["name"] == "kernel-bench" and "Benchmark a GPU kernel" in made["description"]
    assert (p.stat().st_mode & 0o777) == 0o600 and p.read_text().endswith("Run it 5 times.\n")
    opts = (await api.get("/api/v1/agent-systems-options")).json()
    assert [(x["name"], x["own"]) for x in opts["skills"]] == [("kernel-bench", True)]  # (an open folder's are not offered by themselves)
    assert opts["skills_dir"] == str(p.parent.parent)
    for bad, code in (({**body, "name": "Kernel Bench"}, 400), ({**body, "description": "  "}, 400),
                      (body, 409), ({**body, "name": "../x"}, 400)):
        assert (await api.post("/api/v1/agent-system-skills", json=bad)).status_code == code, bad
    # editing: only a skill the designer offers, only over the version read
    f = (await api.get("/api/v1/agent-system-skills/file", params={"path": str(p)})).json()
    assert f["own"] is True and f["writable"] is True and "Run it 5 times." in f["text"]
    new = f["text"].replace("Run it 5 times.", "Run it 10 times.")
    r = await api.put("/api/v1/agent-system-skills/file", json={"path": str(p), "text": new, "base_sha256": f["sha256"]})
    assert r.status_code == 200 and p.read_text() == new and (p.stat().st_mode & 0o777) == 0o600
    r = await api.put("/api/v1/agent-system-skills/file", json={"path": str(p), "text": new + "more", "base_sha256": f["sha256"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "FILE_CHANGED" and p.read_text() == new
    sha = (await api.get("/api/v1/agent-system-skills/file", params={"path": str(p)})).json()["sha256"]
    r = await api.put("/api/v1/agent-system-skills/file", json={"path": str(p), "text": "no header", "base_sha256": sha})
    assert r.status_code == 400 and r.json()["error"]["code"] == "NO_FRONTMATTER"
    folder_skill = str(ws_skill / "SKILL.md")
    assert (await api.get("/api/v1/agent-system-skills/file", params={"path": folder_skill})).status_code == 404
    await design(api, {"name": "Wiki", "entry": "w", "agents": [agent("w", skill_folders=[str(workspace)])]})  # one of its skill folders
    assert (await api.get("/api/v1/agent-system-skills/file", params={"path": folder_skill})).json()["own"] is False
    other = workspace / "deep" / "elsewhere" / "SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text("---\nname: elsewhere\ndescription: x\n---\n")
    assert (await api.get("/api/v1/agent-system-skills/file", params={"path": str(other)})).status_code == 404
    assert (await api.get("/api/v1/agent-system-skills/file", params={"path": "/etc/passwd"})).status_code == 400
    # an agent given the skill gets it, with its edited text on disk; the others don't
    t = await design(api, {"name": "Bench", "entry": "lead", "agents": [agent("lead", skills=[str(p)]), agent("helper")],
                           "edges": [{"source": "lead", "target": "helper", "kind": "delegate"}]})
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{t['id']}/runs", json={"task": "bench it\n" + route({"delegate": [{"to": "helper", "task": "help"}]})})).json()["id"])
    assert run["status"] == "completed", run["error"]
    lead = prompts(h, run)["lead"][0]
    assert f'- kernel-bench: Benchmark a GPU kernel: "warm" runs first — {p}' in lead
    assert "kernel-bench" not in prompts(h, run)["helper"][0]


async def test_reference_folders_offer_their_skills_to_that_agent_only_and_never_give_them_by_themselves(running_app, tmp_path: Path, fake_env):
    ref = tmp_path / "ref"
    for d, name in ((ref / ".claude" / "skills" / "deep" / "bench", "ref-bench"), (ref / "loose", "ref-loose")):
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: the {name} skill\n---\nsecret-{name}\n")
    (ref / "notes.md").write_text("background")
    h = await running_app()
    api = h.api
    bench = str(ref / ".claude" / "skills" / "deep" / "bench" / "SKILL.md")
    # checked when saved: absolute, and on this server an existing folder; a machine agent's path is on that machine
    for bad in (["relative/dir"], [str(tmp_path / "missing")]):
        s = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
        r = await api.put(f"/api/v1/agent-systems/{s['id']}", json={"name": "X", "agents": [agent("lead", references=bad)]})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_REFERENCE", bad
    s = await design(api, {"name": "Refs", "entry": "lead", "agents": [
        agent("lead", references=[str(ref) + "/", str(ref)]), agent("far", machine="box", references=["/srv/on-box"]), agent("helper")],
        "edges": [{"source": "lead", "target": "helper", "kind": "delegate"}]})
    lead, far, helper = s["agents"]
    assert lead["references"] == [str(ref)] and lead["skills"] == [] and far["references"] == ["/srv/on-box"] and helper["references"] == []
    # the folder's skills are listed for that agent (SKILL_DIRS at any depth, and the folder's own sub-folders), unticked
    r = (await api.get("/api/v1/agent-systems-reference-skills", params={"folder": [str(ref), str(tmp_path / "missing")]})).json()
    got, gone = r["folders"]
    assert sorted(x["name"] for x in got["skills"]) == ["ref-bench", "ref-loose"] and got["exists"] is True
    assert all(x["reference"] == str(ref) and x["own"] is False for x in got["skills"])
    assert gone == {"folder": str(tmp_path / "missing"), "exists": False, "skills": []}
    assert (await api.get("/api/v1/agent-systems-reference-skills", params={"folder": "rel"})).status_code == 400
    # …and not in the skills every agent is offered
    assert not any(x["name"].startswith("ref-") for x in (await api.get("/api/v1/agent-systems-options")).json()["skills"])
    # a saved agent's reference skill can be edited in the designer
    f = await api.get("/api/v1/agent-system-skills/file", params={"path": bench})
    assert f.status_code == 200 and "secret-ref-bench" in f.json()["text"]
    # a run (without the agent on the unknown machine): unticked, a reference skill never reaches the agent; the brief
    # names the folders as read-only background
    s = await design(api, {**{k: s[k] for k in ("name", "entry", "edges")}, "agents": [lead, helper]})
    task = "go\n" + route({"delegate": [{"to": "helper", "task": "help"}]})
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": task})).json()["id"])
    assert run["status"] == "completed", run["error"]
    p = prompts(h, run)
    assert f"REFERENCE FOLDERS (on this server), read-only background for your work: {ref}." in p["lead"][0]
    assert "do not create, modify or delete anything in them" in p["lead"][0]
    assert "REFERENCE FOLDERS" not in p["helper"][0]
    sent = (fake_env / "opencode_last_prompt").read_text()
    for text in [*p["lead"], *p["helper"], sent]:
        assert "ref-bench" not in text and "ref-loose" not in text and "secret-" not in text
    from backend.app.models import Job

    with h.ctx.db.read() as db:
        ctxs = {st["agent"]: json.loads(db.get(Job, st["job_id"]).context_json) for st in run["steps"]}
    assert ctxs["lead"]["_ref_folders"] == [str(ref)] and ctxs["lead"]["_skill_list"] == [] and "_ref_folders" not in ctxs["helper"]
    # the job layer adds no skills of its own to an agent system's turn, reference folders or not
    prompt, roots, deny = h.ctx.jobs._with_skills("P", None, Path(run["folder"]), ctxs["lead"])
    assert prompt == "P" and roots == [] and deny == []
    # ticked, it is given, to that agent only
    lead["skills"] = [bench]
    s = await design(api, {**{k: s[k] for k in ("name", "entry", "edges")}, "agents": [lead, helper]})
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": task})).json()["id"])
    assert run["status"] == "completed", run["error"]
    p = prompts(h, run)
    assert f"- ref-bench: the ref-bench skill — {bench}" in p["lead"][0]
    assert "ref-loose" not in p["lead"][0] and "ref-bench" not in p["helper"][0]


async def test_skills_and_agents_md_on_a_machine_are_browsed_there_and_copied_into_each_run(running_app, tmp_path: Path, workspace, fake_env):
    from test_machine_chat import _start

    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    far = tmp_path / "on-box"  # (the fake ssh's machines are this machine)
    kit = far / "kit"
    sk = kit / ".claude" / "skills" / "probe"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: probe\ndescription: Probe the box\n---\nRun probe.sh\n")
    (sk / "probe.sh").write_text("echo probe\n")
    one = far / "one"
    one.mkdir()
    (one / "SKILL.md").write_text("---\nname: solo\ndescription: A single skill\n---\nsolo\n")
    (kit / "AGENTS.md").write_text("RULE-FROM-BOX v1\n")
    (kit / "notes.txt").write_text("x")
    # the browser lists a folder's files when asked, on a machine and on this server
    j = (await api.get("/api/v1/machines/box/fs/dirs", params={"path": str(kit), "files": "true", "hidden": "true"})).json()
    assert [f["name"] for f in j["files"]] == ["AGENTS.md", "notes.txt"] and [e["name"] for e in j["entries"]] == [".claude"]
    assert j["files"][0]["path"] == f"{kit.resolve()}/AGENTS.md"
    assert "files" not in (await api.get("/api/v1/machines/box/fs/dirs", params={"path": str(kit)})).json()
    here = (await api.get("/api/v1/fs/dirs", params={"path": str(kit), "files": "true"})).json()
    assert [f["name"] for f in here["files"]] == ["AGENTS.md", "notes.txt"] and here["entries"] == []
    # a skill folder on a machine lists its skills there; a machine that cannot be read says so
    box_kit, box_skill, box_one = f"box:{kit}", f"box:{sk / 'SKILL.md'}", f"box:{one / 'SKILL.md'}"
    r = (await api.get("/api/v1/agent-systems-reference-skills", params={"folder": [box_kit, f"box:{far / 'missing'}", "nowhere:/x"]})).json()
    got, gone, unknown = r["folders"]
    assert got["exists"] is True and [(x["name"], x["description"], x["path"], x["reference"]) for x in got["skills"]] == [
        ("probe", "Probe the box", box_skill, box_kit)]
    assert gone == {"folder": f"box:{far / 'missing'}", "exists": False, "skills": []}
    assert unknown["exists"] is False and "nowhere" in unknown["error"]
    files = (await api.get("/api/v1/agent-systems-skill-files", params={"path": [box_one, f"box:{far / 'gone' / 'SKILL.md'}"]})).json()["skills"]
    assert (files[0]["name"], files[0]["description"], files[0]["exists"]) == ("solo", "A single skill", True)
    assert files[1] == {"path": f"box:{far / 'gone' / 'SKILL.md'}", "exists": False}
    assert (await api.get("/api/v1/agent-systems-skill-files", params={"path": "box:/x/README.md"})).status_code == 400
    md = (await api.get("/api/v1/agents-md-candidates", params={"folder": [box_kit]})).json()["files"]
    assert {"path": f"box:{kit / 'AGENTS.md'}", "source": box_kit, "native": False} in md
    # saved as given, checked for their form only (a machine's files are read when a run starts)
    for bad, code in (({"agents_md": ["box:relative.md"]}, "INVALID_AGENTS_MD"), ({"agents_md": ["box:/x/notes.txt"]}, "INVALID_AGENTS_MD"),
                      ({"skill_folders": ["box:rel"]}, "INVALID_SKILL_FOLDER")):
        s = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
        r = await api.put(f"/api/v1/agent-systems/{s['id']}", json={"name": "X", "agents": [agent("lead", **bad)]})
        assert r.status_code == 400 and r.json()["error"]["code"] == code, bad
    box_md = f"box:{kit / 'AGENTS.md'}"
    s = await design(api, {"name": "Kit", "entry": "lead", "agents": [agent("lead", skill_folders=[box_kit + "/"], skills=[box_skill, box_one],
                                                                            agents_md=[box_md, f"box:{far / 'gone.md'}"])]})
    assert s["agents"][0]["skill_folders"] == [box_kit] and s["agents"][0]["agents_md"] == [box_md, f"box:{far / 'gone.md'}"]
    # a run copies them into its folder, each skill with its folder; what is gone is noted and the run goes on
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": "probe"})).json()["id"])
    assert run["status"] == "completed", run["error"]
    copy = Path(run["folder"]) / ".remote" / "box"
    assert (copy / str(sk / "probe.sh").lstrip("/")).read_text() == "echo probe\n"
    assert not (copy / str(kit / "notes.txt").lstrip("/")).exists()  # (only what was given)
    p = prompts(h, run)["lead"][0]
    assert f"- probe: Probe the box — {copy}{sk}/SKILL.md (this run's copy of {box_skill})" in p
    assert f"- solo: A single skill — {copy}{one}/SKILL.md (this run's copy of {box_one})" in p
    sent = (fake_env / "opencode_last_prompt").read_text()
    assert sent.startswith("PROJECT INSTRUCTIONS") and "RULE-FROM-BOX v1" in sent and f"----- {copy}{kit}/AGENTS.md -----" in sent
    assert run["notices"] == [f"not found on box, the agents go on without them: box:{far / 'gone.md'}"]
    # edits on the machine reach the next run
    (kit / "AGENTS.md").write_text("RULE-FROM-BOX v2\n")
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": "again"})).json()["id"])
    assert run["status"] == "completed" and "RULE-FROM-BOX v2" in (fake_env / "opencode_last_prompt").read_text()
    # a machine that cannot be reached: noted, and the agents go on without its files
    (fake_env / "ssh_down").write_text("me@box\n")
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": "offline"})).json()["id"])
    assert run["status"] == "completed", run["error"]
    assert len(run["notices"]) == 1 and run["notices"][0].startswith("copying the files on box failed (ssh to") and box_md in run["notices"][0]
    sent = (fake_env / "opencode_last_prompt").read_text()
    assert "RULE-FROM-BOX" not in sent and "SKILLS given to you" not in prompts(h, run)["lead"][0]


async def test_an_agent_that_must_delegate_is_sent_back_once_when_it_answers_alone(running_app, workspace: Path, fake_env):
    h = await running_app()
    api = h.api
    sup = (await api.post("/api/v1/agent-systems", json={"template": "supervisor"})).json()
    assert [a["must_delegate"] for a in sup["agents"] if a["id"] == "lead"] == [True]
    team = {"entry": "lead", "edges": [{"source": "lead", "target": "helper", "kind": "delegate"}]}
    s = await design(api, {"name": "Must", **team, "agents": [agent("lead", must_delegate=True), agent("helper")]})
    # it answers alone: asked once to delegate; answering alone again is final
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": "just answer"})).json()["id"])
    assert run["status"] == "completed", run["error"]
    assert [(x["agent"], x["kind"]) for x in run["steps"]] == [("lead", "task"), ("lead", "nudge")]
    p = prompts(h, run)["lead"]
    assert "YOU DELEGATE BEFORE YOU ANSWER" in p[0] and "you delegate before you answer" in p[1]
    assert run["result"].startswith("echo: Before your final answer:\nYou gave your final answer without delegating")
    # it delegates: not asked again, its answer after the delegates' is final
    q = "split it\n" + route({"delegate": [{"to": "helper", "task": "the part"}]})
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": q})).json()["id"])
    assert [(x["agent"], x["kind"]) for x in run["steps"]] == [("lead", "task"), ("helper", "delegated"), ("lead", "results")]
    # without the option an answer given alone is final at once
    s = await design(api, {"name": "Free", **team, "agents": [agent("lead"), agent("helper")]})
    run = await wait_run(api, (await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": "just answer"})).json()["id"])
    assert [x["kind"] for x in run["steps"]] == ["task"] and "YOU DELEGATE BEFORE YOU ANSWER" not in prompts(h, run)["lead"][0]
    # a discussion's question, written for one agent: an agent that may delegate is told to work as the team
    doc = await api.open_doc()
    q = "Why?\n" + route({"delegate": [{"to": "helper", "task": "look it up"}]})
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": q, "model_choice": {"agent_system": s["id"]}})
    assert r.status_code == 201, r.text
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    runs = (await api.get(f"/api/v1/agent-systems/{s['id']}/runs")).json()["runs"]
    run = await wait_run(api, runs[0]["id"])
    p = prompts(h, run)
    assert "was written for one agent answering alone" in p["lead"][0]
    assert "was written for one agent" not in p["lead"][1] and "was written for one agent" not in p["helper"][0]
