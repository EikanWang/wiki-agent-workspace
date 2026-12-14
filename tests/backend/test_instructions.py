"""AGENTS.md files chosen for agents and chats, skill folders, and turns isolated from what the agent CLIs load
by themselves (app.instructions)."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import Api
from test_agent_systems import agent, design, route, wait_run


def _skill(folder: Path, name: str) -> Path:
    d = folder / ".claude" / "skills" / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: the {name} skill\n---\nx\n")
    return d / "SKILL.md"


def _turns(state: Path) -> list[dict]:
    f = state / "opencode_turns.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


async def test_an_agent_gets_only_its_skill_folders_ticked_skills_and_agents_md(running_app, workspace: Path, tmp_path: Path, fake_env: Path):
    (tmp_path / "opencode-config" / "AGENTS.md").write_text("GLOBAL-RULE: be brief.\n")
    (tmp_path / "opencode-config" / "opencode.json").write_text("{}")
    _skill(workspace, "window-skill")
    sf = tmp_path / "team-skills"
    a1, a2 = _skill(sf, "alpha"), _skill(sf, "beta")
    (sf / "CLAUDE.md").write_text("SKILLFOLDER-RULE: cite sources.\n")
    rf = tmp_path / "kb"
    ref_skill = _skill(rf, "ref-only")
    h = await running_app()
    api = h.api
    opts = (await api.get("/api/v1/agent-systems-options")).json()
    assert "window-skill" not in {x["name"] for x in opts["skills"]}  # an open folder's skills are not offered by themselves
    assert str(workspace) in opts["open_folders"] and opts["isolation"]["opencode"] is None
    listed = (await api.get("/api/v1/agent-systems-reference-skills", params={"folder": [str(sf)]})).json()["folders"][0]
    assert {s["name"] for s in listed["skills"]} == {"alpha", "beta"}
    cands = (await api.get("/api/v1/agents-md-candidates", params={"folder": [str(sf), str(rf)]})).json()["files"]
    assert [(c["path"], c["native"]) for c in cands] == [(str(tmp_path / "opencode-config" / "AGENTS.md"), True),
                                                         (str(sf / "CLAUDE.md"), False)]
    # checked when saved
    s = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    for bad, code in (({"skill_folders": [str(tmp_path / "nope")]}, "INVALID_SKILL_FOLDER"), ({"skill_folders": ["rel"]}, "INVALID_SKILL_FOLDER"),
                      ({"agents_md": ["rel/AGENTS.md"]}, "INVALID_AGENTS_MD"), ({"agents_md": [str(tmp_path / "x.md")]}, "INVALID_AGENTS_MD"),
                      ({"agents_md": [str(sf / "alpha")]}, "INVALID_AGENTS_MD")):
        r = await api.put(f"/api/v1/agent-systems/{s['id']}", json={"name": "T", "agents": [agent("a", **bad)], "edges": [], "entry": "a"})
        assert r.status_code == 400 and r.json()["error"]["code"] == code, (bad, r.text)
    # lead: its skill folder (one skill unticked), a reference folder, the default AGENTS.md (the global one)
    # writer: the skill folder's CLAUDE.md only, no skills
    s = await design(api, {"name": "Team", "entry": "lead", "agents": [
        agent("lead", skill_folders=[str(sf)], skills=[str(a1)], references=[str(rf)]),
        agent("writer", agents_md=[str(sf / "CLAUDE.md")])], "edges": [{"source": "lead", "target": "writer", "kind": "handoff"}]})
    assert s["agents"][0]["skill_folders"] == [str(sf)] and s["agents"][0]["agents_md"] is None
    assert s["agents"][1]["agents_md"] == [str(sf / "CLAUDE.md")]
    opts = (await api.get("/api/v1/agent-systems-options")).json()
    assert [x["name"] for x in opts["ticked"]] == ["alpha"]
    r = await api.post(f"/api/v1/agent-systems/{s['id']}/runs", json={"task": route({"handoff": {"to": "writer", "message": "write"}})})
    run = await wait_run(api, r.json()["id"])
    assert run["status"] == "completed", run["error"]
    lead, writer = _turns(fake_env)
    assert "GLOBAL-RULE: be brief." in lead["prompt"] and "SKILLFOLDER-RULE" not in lead["prompt"]
    assert "SKILLFOLDER-RULE: cite sources." in writer["prompt"] and "GLOBAL-RULE" not in writer["prompt"]
    assert lead["prompt"].startswith("PROJECT INSTRUCTIONS: the AGENTS.md files chosen for you")
    assert f"alpha: the alpha skill — {a1}" in lead["prompt"] and str(a2) not in lead["prompt"] and str(ref_skill) not in lead["prompt"]
    assert "window-skill" not in lead["prompt"] + writer["prompt"] and "SKILLS given" not in writer["prompt"]
    for t in (lead, writer):  # the CLI's own discovery is off: a private server with a config folder without AGENTS.md / skills
        env = t["env"]
        assert t["standalone"] and env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1" and env["OPENCODE_DISABLE_CLAUDE_CODE"] == "1"
        iso = Path(env["OPENCODE_CONFIG_DIR"])
        assert sorted(p.name for p in iso.iterdir()) == ["opencode.json"] and (iso / "opencode.json").is_symlink()
        assert "OPENCODE_CONFIG_CONTENT" not in env
    # the skills of its folders and those ticked can be edited in the designer
    r = await api.get("/api/v1/agent-system-skills/file", params={"path": str(a2)})
    assert r.status_code == 200, r.text


async def test_a_system_answering_a_wiki_discussion_gets_the_wiki_s_agents_md_by_default(running_app, workspace: Path, tmp_path: Path, fake_env: Path):
    (tmp_path / "opencode-config" / "AGENTS.md").write_text("GLOBAL-RULE\n")
    (workspace / "AGENTS.md").write_text("WIKI-RULE\n")
    own = tmp_path / "notes" / "AGENTS.md"
    own.parent.mkdir()
    own.write_text("OWN-RULE\n")
    h = await running_app()
    api = h.api
    team = await design(api, {"name": "Wiki team", "entry": "lead", "agents": [agent("lead"), agent("helper", agents_md=[str(own)])],
                              "edges": [{"source": "lead", "target": "helper", "kind": "delegate"}]})
    doc = await api.open_doc()
    q = "Why?\n" + route({"delegate": [{"to": "helper", "task": "look it up"}]})
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": q, "model_choice": {"agent_system": team["id"]}})
    assert r.status_code == 201, r.text
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    lead, helper = _turns(fake_env)[:2]
    # default: what its CLI would load by itself in the wiki, where the team works — the global file, then the wiki's
    p = lead["prompt"]
    assert p.startswith("PROJECT INSTRUCTIONS") and p.index("GLOBAL-RULE") < p.index("WIKI-RULE") < p.index("The user's task:")
    assert lead["standalone"] and lead["env"]["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"  # given by the app, not found by the CLI
    # an agent with a choice of its own gets exactly that
    assert "OWN-RULE" in helper["prompt"] and "WIKI-RULE" not in helper["prompt"] and "GLOBAL-RULE" not in helper["prompt"]
    # a run started in Agent systems works in its own folder: the global file only
    r = await api.post(f"/api/v1/agent-systems/{team['id']}/runs", json={"task": "on your own"})
    assert (await wait_run(api, r.json()["id"]))["status"] == "completed"
    p = _turns(fake_env)[-1]["prompt"]
    assert "GLOBAL-RULE" in p and "WIKI-RULE" not in p


async def test_a_chat_s_agents_md_choice(api: Api, workspace: Path, tmp_path: Path, fake_env: Path):
    g = tmp_path / "opencode-config" / "AGENTS.md"
    g.write_text("GLOBAL-RULE\n")
    (workspace / "AGENTS.md").write_text("WIKI-RULE\n")
    extra = tmp_path / "notes" / "AGENTS.md"
    extra.parent.mkdir()
    extra.write_text("EXTRA-RULE\n")
    doc = await api.open_doc()
    did = doc["document_id"]
    got = (await api.get("/api/v1/agents-md", params={"doc_id": did})).json()
    assert got["supported"] and got["chosen"] is None and got["working_folder"] == str(workspace)
    assert [(f["path"], f["native"]) for f in got["files"]][:2] == [(str(g), True), (str(workspace / "AGENTS.md"), True)]

    async def ask(text: str, tid: str | None = None) -> tuple[dict, str]:
        if tid is None:
            r = await api.post(f"/api/v1/documents/{did}/threads", json={"whole_document": True, "version_sha256": doc["sha256"], "question": text})
        else:
            r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": text})
        assert r.status_code == 201, r.text
        assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
        return _turns(fake_env)[-1], r.json().get("thread_id") or tid

    t, _ = await ask("before")  # nothing chosen: what the CLI finds by itself, as before
    assert not t["standalone"] and "PROJECT INSTRUCTIONS" not in t["prompt"] and "OPENCODE_DISABLE_PROJECT_CONFIG" not in t["env"]
    for bad in (["AGENTS.md"], [str(tmp_path / "missing.md")]):
        r = await api.put("/api/v1/agents-md", json={"doc_id": did, "files": bad})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_AGENTS_MD"
    assert (await api.put("/api/v1/agents-md", json={"doc_id": did, "files": [str(extra), str(g)]})).json()["chosen"] == [str(extra), str(g)]
    got = (await api.get("/api/v1/agents-md", params={"doc_id": did})).json()
    assert got["chosen"] == [str(extra), str(g)] and str(extra) in [f["path"] for f in got["files"]]
    t, tid = await ask("with a choice")
    p = t["prompt"]
    assert p.startswith("PROJECT INSTRUCTIONS") and p.index("EXTRA-RULE") < p.index("GLOBAL-RULE") and "WIKI-RULE" not in p
    env = t["env"]
    assert t["standalone"] and env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1" and env["OPENCODE_DISABLE_CLAUDE_CODE_PROMPT"] == "1"
    assert "OPENCODE_DISABLE_CLAUDE_CODE" not in env and not (Path(env["OPENCODE_CONFIG_DIR"]) / "AGENTS.md").exists()
    t, _ = await ask("again", tid)  # the same session: only their paths, until a file changes
    assert "keep following the AGENTS.md files given to you earlier" in t["prompt"] and "EXTRA-RULE" not in t["prompt"]
    extra.write_text("EXTRA-RULE v2\n")
    t, _ = await ask("changed", tid)
    assert "EXTRA-RULE v2" in t["prompt"]
    assert (await api.put("/api/v1/agents-md", json={"doc_id": did, "files": []})).json()["chosen"] == []
    t, _ = await ask("none", tid)
    assert "no AGENTS.md file was chosen for you" in t["prompt"] and t["standalone"]
    assert (await api.put("/api/v1/agents-md", json={"doc_id": did, "files": None})).json()["chosen"] is None
    t, _ = await ask("back", tid)
    assert not t["standalone"] and "PROJECT INSTRUCTIONS" not in t["prompt"]


async def test_a_chat_s_skill_choice(running_app, settings, workspace: Path, tmp_path: Path, fake_env: Path):
    own_a, own_b = _skill(workspace, "own-a"), _skill(workspace, "own-b")
    other = tmp_path / "other-folder"
    other.mkdir()
    other_c = _skill(other, "other-c")
    settings.workspaces = [{"root": str(other), "name": "other"}]
    h = await running_app(settings)
    api = h.api
    doc = await api.open_doc()
    did = doc["document_id"]
    got = (await api.get("/api/v1/agent-skills", params={"doc_id": did})).json()
    assert got["supported"] and got["chosen"] is None
    assert [(s["path"], s["own"], s["ticked"]) for s in got["skills"]] == [
        (str(own_a), True, True), (str(own_b), True, True), (str(other_c), False, False)]
    window = (await api.get("/api/v1/agent-skills")).json()  # without a chat: read-only
    assert not window["supported"] and window["chosen"] is None

    async def ask(text: str) -> dict:
        r = await api.post(f"/api/v1/documents/{did}/threads", json={"whole_document": True, "version_sha256": doc["sha256"], "question": text})
        assert r.status_code == 201, r.text
        assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
        return _turns(fake_env)[-1]

    t = await ask("default")  # its own folder's skills, as the CLI finds them by itself
    assert "SKILLS chosen for this chat" in t["prompt"] and str(own_b) in t["prompt"] and "other-c" not in t["prompt"]
    assert not t["standalone"] and "SKILLS NOT CHOSEN" not in t["prompt"]
    for bad in (["rel/SKILL.md"], [str(tmp_path / "nope" / "SKILL.md")]):
        r = await api.put("/api/v1/agent-skills", json={"doc_id": did, "paths": bad})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_SKILL"
    got = (await api.put("/api/v1/agent-skills", json={"doc_id": did, "paths": [str(own_a), str(other_c)]})).json()
    assert got["chosen"] == [str(own_a), str(other_c)] and [s["ticked"] for s in got["skills"]] == [True, False, True]
    t = await ask("chosen")  # exactly the ticked ones; the unticked one of its own folder is denied to the CLI
    p = t["prompt"]
    assert f"other-c: the other-c skill — {other_c}" in p and f"own-a: the own-a skill — {own_a}" in p
    assert f"SKILLS NOT CHOSEN for this chat: do not load or follow them, even if your tools list them: own-b ({own_b})" in p
    assert t["standalone"]
    cfg = json.loads(t["env"]["OPENCODE_CONFIG_CONTENT"])
    assert {"action": "skill", "resource": "own-b", "effect": "deny"} in cfg["permissions"]
    assert not any(r.get("resource") in ("own-a", "other-c") for r in cfg["permissions"])
    assert str(other_c.parent) in cfg["skills"]["paths"] and str(own_a.parent) in cfg["skills"]["paths"]
    assert (await api.put("/api/v1/agent-skills", json={"doc_id": did, "paths": None})).json()["chosen"] is None
    t = await ask("back")
    assert not t["standalone"] and "other-c" not in t["prompt"] and str(own_b) in t["prompt"]


def test_codex_isolation_args(tmp_path: Path, monkeypatch):
    from backend.app import instructions

    proj = tmp_path / "p"
    s = proj / ".agents" / "skills" / "zeta"
    s.mkdir(parents=True)
    (s / "SKILL.md").write_text("---\nname: zeta\n---\n")
    sysd = proj / ".agents" / "skills" / ".system" / "builtin"
    sysd.mkdir(parents=True)
    (sysd / "SKILL.md").write_text("x")
    assert instructions.codex_args(proj, "instructions") == ["-c", "project_doc_max_bytes=0"]
    args = instructions.codex_args(proj, "full")
    assert args[:2] == ["-c", "project_doc_max_bytes=0"] and args[3] == f'skills.config=[{{path="{s / "SKILL.md"}", enabled=false}}]'
    home = tmp_path / "codex-home"
    assert instructions.limits("codex") is None
    (home / "AGENTS.md").write_text("x")
    assert "always loads" in (instructions.limits("codex") or "")
    assert instructions.limits("antigravity") and instructions.limits("opencode", "server") and instructions.limits("opencode", "cli") is None
