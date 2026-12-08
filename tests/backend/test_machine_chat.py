"""Machine chats (Machines view): the agent drives a machine — from this server through the app's ssh (helpers), or
on the machine itself; this server's own chat runs commands here."""

import json
from pathlib import Path


async def _start(running_app, tmp_path: Path, workspace):
    from conftest import FAKES, make_settings

    from backend.app.config import DevHost, DevSettings
    from backend.app.development import targets

    targets._HOMES.clear()
    remote = tmp_path / "remote"
    s = make_settings(tmp_path, workspace)
    s.development = DevSettings(ssh=str(FAKES / "fake-ssh"), hosts=[
        DevHost(name="jump", ssh="me@jump", kind="bastion"),
        DevHost(name="box", ssh="me@box", work_dir=str(remote), opencode=str(FAKES / "fake-opencode"), via=["jump"])])
    return await running_app(s)


async def _turn(api, chat: dict, text: str, tid: str | None = None) -> dict:
    if tid:
        r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": text})
    else:
        doc = (await api.get(f"/api/v1/documents/open?path={chat['path']}")).json()
        r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True, "version_sha256": doc["sha256"],
                           "question": text})
    assert r.status_code == 201, r.text
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed", ev[-1]
    return {**r.json(), "text": ev[-1]["payload"].get("text") or ""}


def _job(h, job_id: str) -> tuple[str, dict]:
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        j = s.get(Job, job_id)
        return j.prompt, json.loads(j.context_json)


async def test_machine_chat_drives_the_machine_from_this_server(running_app, tmp_path: Path, workspace, fake_env):
    """Server mode (the default): the agent runs here, in its folder, and acts on the machine through the helpers —
    the app's ssh command line (bastion chain included), stdin passed through, the exit code returned."""
    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    c = await api.post("/api/v1/machines/box/chats", json={"title": "Drive box"})
    assert c.status_code == 201, c.text
    c = c.json()
    assert c["about"]["mode"] == "server" and c["about"]["drive"] == "box" and "machine" not in c["about"]
    out = tmp_path / "there"
    out.mkdir()
    t1 = await _turn(api, c, f"[[run:on-box 'echo made > {out}/a.txt; echo \"$PATH\"' && echo data | on-box 'cat > {out}/b.txt'; "
                             f"on-box 'exit 3'; echo rc=$?]]")
    assert (out / "a.txt").read_text() == "made\n" and (out / "b.txt").read_text() == "data\n"
    assert "rc=3" in t1["text"] and f"{tmp_path / 'remote'}/bin:" in t1["text"]  # the machine's Set up PATH
    prompt, ctx = _job(h, t1["job_id"])
    folder = h.ctx.settings.state_dir / "machines" / "chat" / "box"
    assert "_remote" not in ctx and ctx["_cwd"] == str(folder) and ctx["_network"] is True
    assert (folder.stat().st_mode & 0o777) == 0o700 and ((folder / "bin" / "on-box").stat().st_mode & 0o777) == 0o700
    assert "driving the machine 'box'" in prompt and f"`{folder}/bin/on-box '<shell command>'`" in prompt and "through the bastion jump" in prompt
    calls = [json.loads(x) for x in (fake_env / "ssh_calls.log").read_text().splitlines()]
    hops = [a for a in calls if "me@box" in a]
    assert hops and all(any(o.startswith("ProxyCommand=") and "me@jump" in o for o in a) for a in hops)  # through the bastion
    assert all("BatchMode=yes" in a for a in hops)
    # copies
    (out / "local.txt").write_text("to box")
    t2 = await _turn(api, c, f"[[run:put-box {out}/local.txt {out}/copied.txt && get-box {out}/copied.txt {out}/back.txt && cat {out}/back.txt]]",
                     tid=t1["thread_id"])
    assert (out / "copied.txt").read_text() == "to box" and "to box" in t2["text"]
    # listed per machine, apart from Local files chats and Chats
    lst = (await api.get("/api/v1/machines/box/chats")).json()["chats"]
    assert [(x["title"], x["about"]["mode"]) for x in lst] == [("Drive box", "server")]
    assert (await api.get("/api/v1/local/chats")).json()["chats"] == []
    assert c["path"] not in [x["path"] for x in (await api.get("/api/v1/chats")).json()["chats"]]


async def test_machine_chat_mode_switch(running_app, tmp_path: Path, workspace, fake_env):
    """The mode is the chat's; switched to "machine", the next turn runs the machine's own CLI there (a new agent
    session: the earlier one lives on this server) with a prompt inviting commands."""
    from backend.app.models import Message

    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    c = (await api.post("/api/v1/machines/box/chats", json={})).json()
    t1 = await _turn(api, c, "hello")
    p = await api.patch("/api/v1/machines/box/chats", json={"workspace_id": c["workspace_id"], "path": c["path"], "mode": "machine"})
    assert p.status_code == 200, p.text
    assert p.json()["about"]["mode"] == "machine" and p.json()["about"]["machine"] == "box"
    assert (await api.get("/api/v1/machines/box/chats")).json()["chats"][0]["about"]["mode"] == "machine"  # remembered
    t2 = await _turn(api, c, "[[run:pwd]]", tid=t1["thread_id"])
    prompt, ctx = _job(h, t2["job_id"])
    assert ctx["_remote"]["machine"] == "box" and ctx["_remote"]["cwd"].startswith("/") and "_path" not in ctx
    assert "You run ON box itself" in prompt and "[user] hello" in prompt  # the conversation so far, in a new session
    assert ctx["_remote"]["cwd"] in t2["text"]
    with h.ctx.db.read() as s:
        sessions = [m.session_id for m in s.query(Message).filter(Message.id.in_([t1["agent_message_id"], t2["agent_message_id"]]))]
    assert len(set(sessions)) == 2
    # back to the server; the wiki can be chosen without touching the mode
    wid = h.ctx.workspaces.primary.id
    p = await api.patch("/api/v1/machines/box/chats", json={"workspace_id": c["workspace_id"], "path": c["path"], "mode": "server", "wiki": wid})
    assert p.json()["about"]["mode"] == "server" and "machine" not in p.json()["about"] and p.json()["about"]["wiki"] == wid
    p = await api.patch("/api/v1/machines/box/chats", json={"workspace_id": c["workspace_id"], "path": c["path"]})
    assert p.json()["about"]["wiki"] == wid
    t3 = await _turn(api, c, "again", tid=t1["thread_id"])
    prompt, ctx = _job(h, t3["job_id"])
    assert "_remote" not in ctx and "REFERENCE WIKI" in prompt
    assert (await api.patch("/api/v1/machines/other/chats", json={"workspace_id": c["workspace_id"], "path": c["path"], "mode": "server"})).status_code == 404


async def test_machine_chat_refusals_and_this_server(running_app, tmp_path: Path, workspace, fake_env):
    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    r = await api.post("/api/v1/machines/jump/chats", json={})
    assert r.status_code == 400 and r.json()["error"]["code"] == "MACHINE_IS_BASTION"
    assert (await api.post("/api/v1/machines/nope/chats", json={})).status_code == 404
    assert (await api.post("/api/v1/machines/local/chats", json={"mode": "machine"})).status_code == 400
    # this server: the agent runs here, in the home folder, without ssh
    c = (await api.post("/api/v1/machines/local/chats", json={})).json()
    assert c["about"]["mode"] == "server" and c["about"]["cwd"] == str(Path.home())
    before = (fake_env / "ssh_calls.log").read_text() if (fake_env / "ssh_calls.log").exists() else ""
    t = await _turn(api, c, "[[run:pwd]]")
    prompt, ctx = _job(h, t["job_id"])
    assert ctx["_cwd"] == str(Path.home()) and "_remote" not in ctx and "_path" not in ctx
    assert "driving this server" in prompt and str(Path.home()) in t["text"]
    assert ((fake_env / "ssh_calls.log").read_text() if (fake_env / "ssh_calls.log").exists() else "") == before
    assert (await api.patch("/api/v1/machines/local/chats", json={"workspace_id": c["workspace_id"], "path": c["path"], "mode": "machine"})).status_code == 400


async def test_machine_chat_unreachable_and_missing_cli(running_app, tmp_path: Path, workspace, fake_env):
    """Server mode on an unreachable machine: the helper's ssh error reaches the agent. Machine mode without the CLI
    there (as probed): the turn fails with the Set up hint."""
    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    (fake_env / "ssh_down").write_text("me@box\n")
    c = (await api.post("/api/v1/machines/box/chats", json={})).json()
    t = await _turn(api, c, "[[run:on-box uptime; echo rc=$?]]")
    assert "rc=255" in t["text"] and "Connection refused" in t["text"]
    (fake_env / "ssh_down").unlink()
    h.ctx.extra["machines"].save_probe("box", {"home": str(tmp_path), "tools": {"opencode": {"ok": False}}})
    c2 = (await api.post("/api/v1/machines/box/chats", json={"mode": "machine"})).json()
    assert c2["about"]["cwd"] == str(tmp_path)  # the probed home
    doc = (await api.get(f"/api/v1/documents/open?path={c2['path']}")).json()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True, "version_sha256": doc["sha256"], "question": "hi"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "failed" and "Machines → box → Set up" in ev[-1]["payload"]["message"]


def test_codex_gets_the_network_for_a_machine_chat(tmp_path: Path):
    """Codex's workspace-write sandbox has no network: a machine chat's turn (its ssh) gets it, and the ssh
    connection folder writable."""
    import asyncio

    from backend.app.agents.base import TurnContext
    from backend.app.agents.codex import CodexAdapter
    from backend.app.config import ProviderConfig

    a = CodexAdapter(ProviderConfig(bin="/bin/true"))
    t = asyncio.run(a.resume_turn(TurnContext(prompt="x", workspace=tmp_path, native_session_id=None, network=True, writable=[tmp_path / "cm"])))
    assert "sandbox_workspace_write.network_access=true" in t.args
    assert f'sandbox_workspace_write.writable_roots=["{tmp_path / "cm"}"]' in t.args
    t = asyncio.run(a.resume_turn(TurnContext(prompt="x", workspace=tmp_path, native_session_id=None, sandbox="read-only", network=True)))
    assert not any("network_access" in x for x in t.args)
