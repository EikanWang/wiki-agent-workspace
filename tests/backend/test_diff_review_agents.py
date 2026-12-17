"""The agent of diff reviews and inline diff questions: a submitted review without a chosen session runs what the review
tray's agent picker shows (the diff review preferences, over no session), its comments' discussions go on in that
session, and inline questions and replies run their own agent choice."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from backend.app import agent_prefs
from backend.app.models import AgentSession, Job

PREFS = "/api/v1/agent-preferences"


def _turns(fake_env: Path) -> list[dict]:
    p = fake_env / "opencode_turns.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _model(t: dict) -> str | None:
    return (t.get("model") or "").split("#")[0] or None


async def _setup(api, workspace: Path) -> dict:
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text().replace("- item two\n", "- item twoo\n"))
    r = await api.put(PREFS, json={"feature": "diff", "scope": "feature", "config": {"provider": "opencode", "model": "prov/diff"}})
    assert r.status_code == 200, r.text
    # the document's own session runs another model
    doc = await api.open_doc("docs/guide.md")
    sid = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "model": "prov/doc"})).json()["id"]
    assert (await api.put(f"/api/v1/documents/{doc['document_id']}/default-session", json={"session_id": sid})).status_code == 200
    return {"doc": doc, "doc_session": sid}


async def _comment(api, body: str = "Why this?") -> dict:
    r = await api.post("/api/v1/reviews/comments", json={"path": "docs/guide.md", "line_no": 15, "line_text": "- item twoo", "body": body})
    assert r.status_code == 201 or r.status_code == 200, r.text
    return r.json()


async def test_review_runs_what_the_tray_shows_and_its_threads_continue_there(api, workspace: Path, fake_env: Path):
    s = await _setup(api, workspace)
    ctx = api.c._transport.app.state.ctx
    shown = agent_prefs.resolve(ctx, "diff")  # the tray's picker: feature "diff", no session
    assert shown["model"] == "prov/diff"
    c = await _comment(api)
    out = (await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={})).json()
    assert out["agent_config"]["model"] == shown["model"]
    assert (await api.wait_job(out["job_id"]))[-1]["type"] == "completed"
    assert _model(_turns(fake_env)[-1]) == "prov/diff"
    assert out["session_id"] != s["doc_session"]
    with ctx.db.read() as db:
        assert db.get(AgentSession, out["session_id"]).model == "prov/diff"
        assert db.get(Job, out["job_id"]).session_id == out["session_id"]
    # the comment's discussion is bound to the review's session (a reply continues what answered it)
    threads = (await api.threads(s["doc"]["document_id"]))["threads"]
    assert [t["last_session_id"] for t in threads] == [out["session_id"]]
    # the document's own session is left as it was
    doc = await api.open_doc("docs/guide.md")
    assert doc["default_session_id"] == s["doc_session"]


async def test_review_in_a_chosen_session_runs_that_session_as_shown(api, workspace: Path, fake_env: Path):
    s = await _setup(api, workspace)
    ctx = api.c._transport.app.state.ctx
    shown = agent_prefs.resolve(ctx, "diff", session_id=s["doc_session"])  # the picker with that session chosen
    c = await _comment(api)
    out = (await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={"session_id": s["doc_session"]})).json()
    assert out["session_id"] == s["doc_session"]
    await api.wait_job(out["job_id"])
    assert _model(_turns(fake_env)[-1]) == shown["model"] == "prov/doc"


async def test_refused_review_agent_makes_no_threads(api, workspace: Path):
    s = await _setup(api, workspace)
    c = await _comment(api)
    r = await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={"agent_config": {"provider": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    assert (await api.threads(s["doc"]["document_id"]))["threads"] == []
    assert (await api.get(f"/api/v1/reviews/{c['review_id']}")).json()["status"] == "pending"
    # in a chosen session too: an unavailable agent, or a session that does not exist
    r = await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={"session_id": s["doc_session"], "agent_config": {"provider": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    r = await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={"session_id": "no-such-session"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "SESSION_NOT_FOUND"
    assert (await api.threads(s["doc"]["document_id"]))["threads"] == []
    assert (await api.get(f"/api/v1/reviews/{c['review_id']}")).json()["status"] == "pending"
    # once accepted, one thread per comment (none left over from the refused try)
    out = (await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={})).json()
    await api.wait_job(out["job_id"])
    assert len((await api.threads(s["doc"]["document_id"]))["threads"]) == 1


async def test_inline_questions_and_replies_run_their_own_agent(api, workspace: Path, fake_env: Path):
    s = await _setup(api, workspace)
    once = {"provider": "opencode", "model": "prov/once", "variant": "high"}
    r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "added", "line_no": 15, "line_text": "- item twoo",
                                                      "question": "Why?", "agent_config": once})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert _model(_turns(fake_env)[-1]) == "prov/once"
    tid = r.json()["thread_id"]
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "And?", "agent_config": {"provider": "opencode", "model": "prov/reply"}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert _model(_turns(fake_env)[-1]) == "prov/reply"
    # the diff shows each inline answer's receipt (what ran)
    d = (await api.get("/api/v1/diff", params={"path": "docs/guide.md", "markdown_only": "false"})).json()
    msgs = next(c for c in d["comments"]["docs/guide.md"] if c["thread_id"] == tid)["messages"]
    assert [m["agent_config"]["model"] for m in msgs if m["role"] == "agent"] == ["prov/once", "prov/reply"]
    # a question about the whole file, too
    r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "file", "line_text": "", "question": "Lost anything?",
                                                      "agent_config": {"provider": "opencode", "model": "prov/file"}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert _model(_turns(fake_env)[-1]) == "prov/file"
    # without a choice: the document's session goes on with its model, as the picker (over that session) shows
    shown = agent_prefs.resolve(api.c._transport.app.state.ctx, "diff", session_id=s["doc_session"])
    r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "added", "line_no": 15, "line_text": "- item twoo", "question": "Plain?"})
    await api.wait_job(r.json()["job_id"])
    assert _model(_turns(fake_env)[-1]) == shown["model"] == "prov/doc"
