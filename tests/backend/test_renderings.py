"""The per-answer MD | HTML toggle: an answer rewritten in the other form, kept, and served (renderings.py)."""

from __future__ import annotations

from pathlib import Path

from backend.app import html_answers as h
from backend.app.models import AgentSession, Job
from conftest import Api

PAGE = "<!doctype html>\n<html><head><title>Two options</title></head><body><h1>Pick one</h1><p>A &amp; B</p></body></html>"
ANSWER = "Option A is cheaper.\n\n```waw-html\n" + PAGE + "\n```"


def _rewrites(fake_env: Path) -> list[str]:
    log = fake_env / "rewrite_prompts.log"
    return [p for p in log.read_text().split("\n\0\n") if p] if log.exists() else []


async def _ask(api: Api, question: str, **kw) -> dict:
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": doc["sha256"], "question": question, **kw})
    assert r.status_code == 201, r.text
    out = r.json()
    assert (await api.wait_job(out["job_id"]))[-1]["type"] == "completed"
    return out


async def _thread(api: Api, tid: str) -> dict:
    return next(t for t in (await api.threads((await api.open_doc())["document_id"]))["threads"] if t["id"] == tid)


async def test_a_markdown_answer_as_a_page_and_back(running_app, fake_env: Path):
    app = await running_app()
    api = app.api
    out = await _ask(api, "Why capture graphs?")
    tid, mid = out["thread_id"], out["agent_message_id"]
    url = f"/api/v1/threads/{tid}/messages/{mid}/form"
    assert (await api.get(url)).json() == {"message_id": mid, "form": "markdown", "shown": "markdown", "renderings": []}
    before = await _thread(api, tid)
    assert before["messages"][1]["form"] == "markdown" and before["answer_format"] == "markdown"

    # the first switch rewrites the answer, in a session of its own
    r = await api.post(url, json={"format": "html"})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["shown"] == "html" and st["renderings"][0]["format"] == "html" and st["renderings"][0]["status"] in ("queued", "running", "completed")
    job_id = st["renderings"][0]["job_id"]
    assert (await api.wait_job(job_id))[-1]["type"] == "completed"
    st = (await api.get(url)).json()
    page = st["renderings"][0]
    assert page["status"] == "completed" and page["shown"] and "```waw-html" in page["content"] and "echo: Why capture graphs?" in page["content"]
    [prompt] = _rewrites(fake_env)
    assert prompt.startswith("Rewrite an earlier answer in another form.") and "<<<QUESTION\nWhy capture graphs?\nQUESTION>>>" in prompt
    assert "<<<ANSWER\necho: Why capture graphs?\nANSWER>>>" in prompt and prompt.endswith(h.instructions())
    with app.ctx.db.read() as s:
        job = s.get(Job, job_id)
        sess = s.get(AgentSession, job.session_id)
        assert job.kind == "render" and job.thread_id == tid and job.agent_message_id is None
        assert sess.origin == "render" and sess.id != before["last_session_id"]

    # nothing added to the discussion; the message, its session and the conversation's form are unchanged
    after = await _thread(api, tid)
    assert len(after["messages"]) == 2 and after["messages"][1]["content"] == before["messages"][1]["content"]
    assert after["last_session_id"] == before["last_session_id"] and after["answer_format"] == "markdown"
    assert after["messages"][1]["shown"] == "html" and after["messages"][1]["renderings"][0]["status"] == "completed"

    # the rewrite's page is served like a page of an answer
    r = await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", params={"format": "html"})
    assert r.status_code == 200 and "<h1>Rewritten</h1>" in r.text and r.headers["content-security-policy"] == h.CSP
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0")).status_code == 404  # (the message has none)
    r = await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", params={"format": "html"}, headers={"sec-fetch-dest": "document"})
    assert r.status_code == 403

    # back and forth: no new run
    st = (await api.post(url, json={"format": "markdown"})).json()
    assert st["shown"] == "markdown" and not st["renderings"][0]["shown"]
    st = (await api.post(url, json={"format": "html"})).json()
    assert st["shown"] == "html" and st["renderings"][0]["status"] == "completed"
    assert len(_rewrites(fake_env)) == 1
    assert (await _thread(api, tid))["messages"][1]["shown"] == "html"  # (kept: a reload shows the same)

    # later turns get the answer as written, and the agent's conversation goes on as before
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "And then?"})
    await api.wait_job(r.json()["job_id"])
    assert (fake_env / "opencode_last_prompt").read_text().startswith("Follow-up in this same discussion")
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "Once more", "session_id": "new"})
    await api.wait_job(r.json()["job_id"])
    p = (fake_env / "opencode_last_prompt").read_text()
    assert "echo: Why capture graphs?" in p and "Rewritten" not in p and "waw-html" not in p


async def test_an_answer_with_a_page_as_markdown(api: Api, fake_env: Path):
    out = await _ask(api, ANSWER, answer_format="html")
    tid, mid = out["thread_id"], out["agent_message_id"]
    url = f"/api/v1/threads/{tid}/messages/{mid}/form"
    st = (await api.get(url)).json()
    assert st["form"] == "html" and st["shown"] == "html"
    st = (await api.post(url, json={"format": "markdown"})).json()
    assert st["shown"] == "markdown"
    await api.wait_job(st["renderings"][0]["job_id"])
    prompt = _rewrites(fake_env)[-1]
    # the page as the text it shows, not its markup (the question was the page: the fake agent echoes); asked for Markdown
    given = prompt.split("<<<ANSWER\n", 1)[1].split("\nANSWER>>>", 1)[0]
    assert given.startswith("echo: Option A is cheaper.") and "Pick one" in given and "A & B" in given
    assert "<h1>" not in given and "```waw-html" not in given
    assert "with no ```waw-html page" in prompt and h.instructions() not in prompt
    st = (await api.get(url)).json()
    assert st["renderings"][0]["content"].startswith("Rewritten as Markdown: echo: Option A is cheaper.")
    # its own pages are still served; a markdown rendering has none
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0")).status_code == 200
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", params={"format": "html"})).status_code == 200
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", params={"format": "markdown"})).status_code == 404
    # back to the page: no run
    assert (await api.post(url, json={"format": "html"})).json()["shown"] == "html"
    assert len(_rewrites(fake_env)) == 1


async def test_a_failed_rewrite_is_retried(api: Api, fake_env: Path):
    out = await _ask(api, "[[rewrite-fail]] then")
    tid, mid = out["thread_id"], out["agent_message_id"]
    url = f"/api/v1/threads/{tid}/messages/{mid}/form"
    st = (await api.post(url, json={"format": "html"})).json()
    first = st["renderings"][0]["job_id"]
    assert (await api.wait_job(first))[-1]["type"] == "failed"
    st = (await api.get(url)).json()
    assert st["shown"] == "html" and st["renderings"][0]["status"] == "failed" and st["renderings"][0]["error_message"]
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", params={"format": "html"})).status_code == 404
    st = (await api.post(url, json={"format": "html"})).json()  # again: a new run
    assert st["renderings"][0]["job_id"] != first and st["renderings"][0]["status"] in ("queued", "running", "completed", "failed")
    await api.wait_job(st["renderings"][0]["job_id"])
    assert len(_rewrites(fake_env)) == 2


async def test_rewrites_need_an_answer_and_a_login(api: Api):
    out = await _ask(api, "Plain")
    other = await _ask(api, "Other")
    tid, mid = out["thread_id"], out["agent_message_id"]
    for t, m in ((tid, out["message_id"]), (tid, "nope"), (other["thread_id"], mid)):
        r = await api.post(f"/api/v1/threads/{t}/messages/{m}/form", json={"format": "html"})
        assert r.status_code == 404, r.text
        assert (await api.get(f"/api/v1/threads/{t}/messages/{m}/form")).status_code == 404
    assert (await api.post(f"/api/v1/threads/nope/messages/{mid}/form", json={"format": "html"})).status_code == 404
    assert (await api.post(f"/api/v1/threads/{tid}/messages/{mid}/form", json={"format": "pdf"})).status_code == 400
    assert (await api.c.post(f"/api/v1/threads/{tid}/messages/{mid}/form", json={"format": "html"})).status_code in (401, 403)  # no CSRF
    api.c.cookies.clear()
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/form")).status_code == 401
