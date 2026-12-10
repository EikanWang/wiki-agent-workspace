"""Agent systems: designing a team of agents (roles, skills, machines, links) and running it on a task.

The fake agent CLI answers "echo: <message>", so a route block written in the task comes back as the entry agent's
own route: that is how these tests steer the runs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path


def route(obj: dict) -> str:
    return "```waw-route\n" + json.dumps(obj) + "\n```"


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
    assert "wiki-style" in {x["name"] for x in opts["skills"]}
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
    s = await design(api, {"name": "Far", "entry": "ops", "agents": [agent("ops", machine="box")]})
    out = tmp_path / "there"
    out.mkdir()
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": f"[[run:on-box 'echo made > {out}/a.txt' && echo ok]]"})
    assert r.status_code == 201, r.text
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", run["error"]
    assert (out / "a.txt").read_text() == "made\n"
    p = prompts(h, run)["ops"][0]
    assert "driving the machine 'box'" in p and "You are Ops (id ops)" in p and "works on the machine box" in p
    from backend.app.models import Job

    with h.ctx.db.read() as db:
        c = json.loads(db.get(Job, run["steps"][0]["job_id"]).context_json)
    assert c["_cwd"] == run["folder"] and c["_network"] is True and "_remote" not in c
    assert any("me@box" in json.loads(x) for x in (fake_env / "ssh_calls.log").read_text().splitlines())
