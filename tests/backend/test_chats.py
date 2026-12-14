"""Folder chats: an open conversation about a wiki folder, distilled into a page or folded back into its sources."""

from __future__ import annotations

import json

from backend.app.models import AgentSession, Job, Message, Thread


async def start_chat(api, title="Capture questions"):
    r = await api.post("/api/v1/chats", json={"title": title})
    assert r.status_code == 201, r.text
    c = r.json()
    d = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    return c, d


async def test_chat_scopes_are_explicit_and_wiki_by_default(running_app):
    h = await running_app()
    wiki, _ = await start_chat(h.api)
    assert wiki["scope"] == "wiki"
    response = await h.api.post("/api/v1/chats", json={"title": "Control Center", "scope": "control_center"})
    assert response.status_code == 201
    control = response.json()
    assert control["scope"] == "control_center"
    chats = (await h.api.get("/api/v1/chats")).json()["chats"]
    assert {chat["path"]: chat["scope"] for chat in chats} == {wiki["path"]: "wiki", control["path"]: "control_center"}
    assert (await h.api.post("/api/v1/chats", json={"scope": "all"})).status_code == 400
    assert (await h.api.post("/api/v1/chats", json={"scope": "control_center", "about": "docs"})).status_code == 400
    next_wiki, _ = await start_chat(h.api, "Another wiki chat")
    assert next_wiki["scope"] == "wiki"


async def test_control_context_is_opt_in_read_only_and_refreshed_per_turn(running_app, monkeypatch):
    from backend.app import control_center

    observations = []

    def observe(ctx):
        observations.append(ctx.identity)
        return {"status": "observed", "marker": f"APP_ONLY_{len(observations)}"}

    monkeypatch.setattr(control_center, "agents", observe)
    h = await running_app()
    created = (await h.api.post("/api/v1/chats", json={"title": "Control", "scope": "control_center", "sources": ["agents"]})).json()
    doc = (await h.api.get("/api/v1/documents/open", params={"path": created["path"]})).json()
    first = await h.api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True,
                            "version_sha256": doc["sha256"], "question": "What needs attention?"})
    assert first.status_code == 201, first.text
    await h.api.wait_job(first.json()["job_id"])
    thread = first.json()["thread_id"]
    reply = await h.api.post(f"/api/v1/threads/{thread}/messages", json={"text": "What next?"})
    await h.api.wait_job(reply.json()["job_id"])
    with h.ctx.db.read() as session:
        prompts = [job.prompt for job in session.query(Job).order_by(Job.created_at).all()]
    assert "APP_ONLY_1" in prompts[0] and "APP_ONLY_2" in prompts[1]
    assert all("opt-in Control Center" in prompt and "Do not use tools" in prompt for prompt in prompts)
    assert len(observations) == 2
    rejected = await h.api.post(f"/api/v1/threads/{thread}/messages", json={"text": "-", "chat_action": "update"})
    assert rejected.status_code == 400 and rejected.json()["error"]["code"] == "INVALID_ACTION"
    wiki, wiki_doc = await start_chat(h.api, "Wiki unchanged")
    response = await h.api.post(f"/api/v1/documents/{wiki_doc['document_id']}/threads", json={"whole_document": True,
                               "version_sha256": wiki_doc["sha256"], "question": "Only wiki"})
    await h.api.wait_job(response.json()["job_id"])
    with h.ctx.db.read() as session:
        prompt = session.get(Job, response.json()["job_id"]).prompt
    assert "APP_ONLY_" not in prompt and "APPLICATION_EVIDENCE" not in prompt
    assert len(observations) == 2
    mixed = await h.api.post(f"/api/v1/documents/{wiki_doc['document_id']}/threads", json={"whole_document": True,
                            "version_sha256": wiki_doc["sha256"], "question": "Do not reuse Control history",
                            "session_id": first.json()["session_id"]})
    assert mixed.status_code == 400 and mixed.json()["error"]["code"] == "INVALID_CHAT_SESSION"
    mixed = await h.api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Do not reuse Wiki history",
                            "session_id": response.json()["session_id"]})
    assert mixed.status_code == 400 and mixed.json()["error"]["code"] == "INVALID_CHAT_SESSION"
    assert (await h.api.get("/api/v1/chats/context", params={"path": wiki["path"]})).status_code == 400
    assert (await h.api.post("/api/v1/chats", json={"sources": ["agents"]})).status_code == 400
    side = await h.api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"version_sha256": doc["sha256"],
                           "question": "Explain that status", "quote": "attention", "side_of": thread})
    assert side.status_code == 201, side.text
    await h.api.wait_job(side.json()["job_id"])
    with h.ctx.db.read() as session:
        prompt = session.get(Job, side.json()["job_id"]).prompt
    assert "APP_ONLY_3" in prompt and "opt-in Control Center" in prompt and "read-only" in prompt


async def test_control_center_history_and_jobs_are_private_to_the_creating_login(running_app):
    from backend.app.models import LoginSession

    h = await running_app()
    created = (await h.api.post("/api/v1/chats", json={"scope": "control_center", "sources": []})).json()
    doc = (await h.api.get("/api/v1/documents/open", params={"path": created["path"]})).json()
    response = await h.api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True,
                               "version_sha256": doc["sha256"], "question": "Private context"})
    assert response.status_code == 201, response.text
    await h.api.wait_job(response.json()["job_id"])
    with h.ctx.db.write() as session:
        for login in session.query(LoginSession).all():
            login.identity = "github:another-user"
    assert (await h.api.get("/api/v1/chats")).json()["chats"] == []
    for endpoint in (f"/api/v1/documents/{doc['document_id']}/threads", f"/api/v1/jobs/{response.json()['job_id']}",
                     f"/api/v1/jobs/{response.json()['job_id']}/events"):
        assert (await h.api.get(endpoint)).status_code == 403
    assert (await h.api.get("/api/v1/documents/open", params={"path": created["path"]})).status_code == 403
    assert (await h.api.get("/api/v1/documents/open", params={"path": "./" + created["path"]})).status_code == 403
    for query in ("", "?all=true"):
        recent = (await h.api.get("/api/v1/recent" + query)).json()["items"]
        assert all(item["path"] != created["path"] for item in recent)


async def test_control_reviews_refresh_full_queue_and_respect_owner_and_hidden_repositories(running_app, monkeypatch):
    import time

    from backend.app import github_hub
    from backend.app.kv import kv_put
    from backend.app.models import LoginSession

    h = await running_app()
    h.ctx.extra["gh_owner"] = lambda: "control-owner"
    row = github_hub.normalize({"number": 17, "title": "PRIVATE_REVIEW_EVIDENCE", "state": "OPEN",
                               "reviewDecision": "APPROVED", "author": {"login": "alice"},
                               "url": "https://github.com/private/repo/pull/17",
                               "repository": {"nameWithOwner": "private/repo", "isPrivate": True}}, "control-owner")
    hidden = {**row, "repo": "hidden/repo", "title": "HIDDEN_REVIEW_EVIDENCE"}
    monkeypatch.setitem(github_hub._cache, "control-owner", (time.time() - 900, {"items": [row, hidden], "truncated": False}))
    refreshed = []
    truncated = False
    kernel_repo = "example-org/kernel-xpu"

    def fetch_queue(graphql, owner):
        refreshed.append(owner)
        return {"items": [{**row, "number": number, "url": f"https://github.com/private/repo/pull/{number}",
                   "title": "CURRENT_REVIEW_EVIDENCE"} for number in range(1, 153)] +
                 [{**row, "repo": kernel_repo, "number": 358, "url": f"https://github.com/{kernel_repo}/pull/358"}, hidden],
            "total": 154, "truncated": truncated}

    watched = [{**row, "repo": "example-org/inference", "number": number,
                "url": f"https://github.com/example-org/inference/pull/{number}",
                "author": "bob", "title": f"CURRENT_INFERENCE_{number}"} for number in (324, 323, 314)]
    monkeypatch.setattr(github_hub, "fetch_queue", fetch_queue)
    monkeypatch.setattr(github_hub, "_owned_found", lambda *args: {})
    monkeypatch.setattr(github_hub, "fetch_watched", lambda *args: (watched, []))
    kv_put(h.ctx, "github_hub_prefs", {"hidden_repos": ["hidden/repo"], "watched_repos": [watched[0]["repo"]]})
    token_chat = (await h.api.post("/api/v1/chats", json={"scope": "control_center", "sources": ["reviews"]})).json()
    token_context = (await h.api.get("/api/v1/chats/context", params={"path": token_chat["path"]})).json()
    assert token_context["sources"][0]["status"] == "forbidden"
    assert "PRIVATE_REVIEW_EVIDENCE" not in str(token_context)
    assert refreshed == []
    with h.ctx.db.write() as session:
        for login in session.query(LoginSession).all():
            login.identity = "github:control-owner"
    owner_chat = (await h.api.post("/api/v1/chats", json={"scope": "control_center", "sources": ["reviews"]})).json()
    owner_context = (await h.api.get("/api/v1/chats/context", params={"path": owner_chat["path"]})).json()
    evidence = owner_context["sources"][0]
    assert refreshed == ["control-owner"]
    assert evidence["status"] == "live" and evidence["age_seconds"] < 10
    assert evidence["total"] == len(evidence["items"]) == 156 and not evidence["truncated"]
    assert evidence["items"][0]["author"] == "alice"
    assert evidence["items"][0]["review_decision"] == "APPROVED"
    assert evidence["items"][-4]["repo"] == kernel_repo and evidence["items"][-4]["number"] == 358
    assert {(item["number"], item["author"], item["queue_group"]) for item in evidence["items"][-3:]} == {
        (number, "bob", "watched") for number in (324, 323, 314)}
    assert evidence["source_url"] == "/api/v1/github/reviews"
    assert evidence["filters"]["hidden_repos"] == ["hidden/repo"]
    assert "HIDDEN_REVIEW_EVIDENCE" not in str(owner_context)

    github_hub._cache.pop("control-owner")
    truncated = True
    context = (await h.api.get("/api/v1/chats/context", params={"path": owner_chat["path"]})).json()
    assert refreshed == ["control-owner", "control-owner"]
    assert context["sources"][0]["status"] == "live" and context["sources"][0]["truncated"]
    assert len(context["sources"][0]["items"]) == 156

    def fail_refresh(graphql, owner):
        raise RuntimeError("PRIVATE_REFRESH_FAILURE")

    monkeypatch.setattr(github_hub, "fetch_queue", fail_refresh)
    context = (await h.api.get("/api/v1/chats/context", params={"path": owner_chat["path"]})).json()
    assert context["sources"][0]["status"] == "unavailable"
    assert "CURRENT_REVIEW_EVIDENCE" not in str(context) and "PRIVATE_REFRESH_FAILURE" not in str(context)


async def test_control_insights_are_bounded_and_source_failures_are_isolated(running_app, monkeypatch, tmp_path):
    from backend.app import control_center
    from backend.app.insights import pipeline, settings, store

    h = await running_app()
    settings.save(h.ctx, {"data_dir": str(tmp_path / "insights"), "repos": [{"repo": "example/project"}]})
    store.write_summary(h.ctx, "example/project", "2026-11-18", "2026-11-18", "SUMMARY_EVIDENCE " + "x" * 4000)
    monkeypatch.setattr(pipeline, "reports", lambda ctx: [{"id": "report-one", "repo": "example/project", "status": "done",
                                                         "api_key": "SHOULD_NOT_APPEAR", "text": "z" * 10000}])
    created = (await h.api.post("/api/v1/chats", json={"scope": "control_center", "sources": ["insights", "agents"]})).json()
    context = (await h.api.get("/api/v1/chats/context", params={"path": created["path"]})).json()
    summaries = context["sources"][0]["summaries"]
    assert len(summaries) == 1 and "SUMMARY_EVIDENCE" in summaries[0]["excerpt"]
    assert len(summaries[0]["excerpt"]) == 1800 and summaries[0]["excerpt_truncated"]
    assert "SHOULD_NOT_APPEAR" not in str(context) and "api_key" not in str(context)
    assert context["sources"][1]["status"] == "observed"

    def broken(ctx):
        raise RuntimeError("PRIVATE_EXCEPTION_DETAIL")

    monkeypatch.setattr(control_center, "insights", broken)
    context = (await h.api.get("/api/v1/chats/context", params={"path": created["path"]})).json()
    assert [source["status"] for source in context["sources"]] == ["unavailable", "observed"]
    assert "PRIVATE_EXCEPTION_DETAIL" not in str(context)


async def test_chat_is_a_hidden_read_only_document_with_its_own_prompt(running_app, workspace):
    h = await running_app()
    api = h.api
    c, d = await start_chat(api)
    assert c["path"].startswith(".waw-chat/capture-questions-") and c["path"].endswith(".md")
    assert d["editable"] is False and "# Capture questions" in d["text"] and "open conversation" in d["text"]
    assert not (workspace / ".waw-chat").exists()  # never a file in the wiki
    assert (await api.put(f"/api/v1/documents/{d['document_id']}/content", json={"text": "x", "base_sha256": d["sha256"]})).json()["error"]["code"] == "NOT_EDITABLE"
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "How does TorchDynamo capture graphs?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    thread = r.json()["thread_id"]
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "And AOTAutograd?"})
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        prompts = [j.prompt for j in s.query(Job).order_by(Job.created_at).all()]
    assert "chatting with the user about their wiki" in prompts[0] and str(workspace.resolve()) in prompts[0]
    assert "Document path" not in prompts[0] and "SELECTED_PASSAGE" not in prompts[0]
    # a follow-up in the same agent conversation: only the new message (the conversation has the rest)
    assert prompts[1].startswith("Follow-up in this same discussion") and "User message:\n\nAnd AOTAutograd?" in prompts[1]
    assert "[user] How does TorchDynamo capture graphs?" not in prompts[1]
    # listed with its title and message count, newest first; archived ones leave the list
    c2, _ = await start_chat(api, "Second")
    chats = (await api.get("/api/v1/chats")).json()["chats"]
    assert {x["title"] for x in chats} == {"Capture questions", "Second"}
    assert next(x for x in chats if x["path"] == c["path"])["messages"] == 4
    assert (await api.delete("/api/v1/chats", params={"path": c2["path"]})).status_code == 200
    assert [x["path"] for x in (await api.get("/api/v1/chats")).json()["chats"]] == [c["path"]]


async def test_chat_distill_into_a_page_and_update_source_pages(running_app, workspace):
    h = await running_app()
    api = h.api
    _, d = await start_chat(api)
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "What does AOTAutograd do?"})
    await api.wait_job(r.json()["job_id"])
    thread = r.json()["thread_id"]
    # distill: a new page in the folder (path checked; locks respected)
    assert (await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "-", "chat_action": "distill", "target_path": "../x.md"})).status_code == 400
    assert (await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "-", "chat_action": "distill", "target_path": "notes/a.txt"})).json()["error"]["code"] == "INVALID_PATH"
    assert (await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "-", "chat_action": "nope"})).json()["error"]["code"] == "INVALID_ACTION"
    (workspace / "locked").mkdir()
    assert (await api.post("/api/v1/locks", json={"path": "locked"})).status_code == 201
    assert (await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "-", "chat_action": "distill", "target_path": "locked/p.md"})).status_code == 423
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "-", "chat_action": "distill", "target_path": "notes/aot.md"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert (workspace / "notes" / "aot.md").read_text().startswith("# Distilled\n\n- What does AOTAutograd do?")
    with h.ctx.db.read() as s:
        job = s.query(Job).order_by(Job.created_at.desc()).first()
        shown = s.query(Message).filter_by(id=r.json()["message_id"]).one().content
    assert shown == "Distill this conversation into the wiki page `notes/aot.md`."
    assert "LOCKED by the user and must NOT be modified: locked" in job.prompt and "Do not modify any other file" in job.prompt
    # update the source pages (with a note for the agent)
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Keep it short. [[edit:docs/guide.md:::forms a graph:::forms an FX graph]]",
                       "chat_action": "update"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert "forms an FX graph" in (workspace / "docs" / "guide.md").read_text()
    with h.ctx.db.read() as s:
        job = s.query(Job).order_by(Job.created_at.desc()).first()
    assert "Update those source pages in place" in job.prompt and "Keep it short." in job.prompt
    # actions are only for chats
    doc = (await api.get("/api/v1/documents/open?path=docs/guide.md")).json()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={"whole_document": True, "version_sha256": doc["sha256"], "question": "q"})
    await api.wait_job(r.json()["job_id"])
    assert (await api.post(f"/api/v1/threads/{r.json()['thread_id']}/messages", json={"text": "-", "chat_action": "update"})).json()["error"]["code"] == "INVALID_ACTION"


async def test_chat_distill_into_an_html_page_and_into_another_open_wiki(running_app, workspace, tmp_path):
    from conftest import make_workspace

    h = await running_app()
    api = h.api
    _, d = await start_chat(api)
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "What does AOTAutograd do?"})
    await api.wait_job(r.json()["job_id"])
    thread, chat_session = r.json()["thread_id"], r.json()["session_id"]
    # an HTML page: one self-contained file, written by the agent (not a ```waw-html block of its answer)
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "-", "chat_action": "distill", "target_path": "notes/aot.html"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    page = (workspace / "notes" / "aot.html").read_text()
    assert page.startswith("<!doctype html>") and "<li>What does AOTAutograd do?</li>" in page
    with h.ctx.db.read() as s:
        job = s.query(Job).order_by(Job.created_at.desc()).first()
    assert "self-contained HTML file" in job.prompt and "do not put it in your answer as a ```waw-html block" in job.prompt
    assert "Inline <style> and <script> only" in job.prompt and "Do not save it as a file" not in job.prompt
    # it is shown in the reader in the sandbox of HTML answers, framed only
    v = await api.get("/api/v1/html-view?path=notes/aot.html", headers={"sec-fetch-dest": "iframe"})
    assert v.status_code == 200 and v.headers["content-type"].startswith("text/html")
    assert "sandbox allow-scripts allow-forms" in v.headers["content-security-policy"] and "default-src 'none'" in v.headers["content-security-policy"]
    assert "<li>What does AOTAutograd do?</li>" in v.text and "window.waw" in v.text  # (with the base stylesheet and helpers)
    assert (await api.get("/api/v1/html-view?path=notes/aot.html", headers={"sec-fetch-dest": "document"})).json()["error"]["code"] == "PAGE_NOT_FRAMED"
    assert (await api.get("/api/v1/html-view?path=docs/guide.md", headers={"sec-fetch-dest": "iframe"})).status_code == 404
    assert (await api.get("/api/v1/html-view?path=../x.html", headers={"sec-fetch-dest": "iframe"})).status_code in (400, 403, 404)

    # another wiki folder open in the window: the agent writes there, in a session of that folder (same agent); its
    # locks apply; the chat goes on in its own session
    other = tmp_path / "team-wiki"
    make_workspace(other)
    w = await api.post("/api/v1/workspaces", json={"root": str(other), "name": "Team"})
    assert w.status_code == 201, w.text
    ws2 = w.json()["id"]
    (other / "locked").mkdir()
    assert (await api.post("/api/v1/locks", json={"path": "locked"}, headers={"x-workspace": ws2})).status_code == 201
    body = {"text": "-", "chat_action": "distill", "target_workspace": ws2}
    assert (await api.post(f"/api/v1/threads/{thread}/messages", json={**body, "target_path": "locked/p.md"})).status_code == 423
    assert (await api.post(f"/api/v1/threads/{thread}/messages", json={**body, "target_path": "x.txt"})).json()["error"]["code"] == "INVALID_PATH"
    assert (await api.post(f"/api/v1/threads/{thread}/messages", json={**body, "target_workspace": "nope"})).status_code == 404
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={**body, "target_path": "chats/aot.md"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert (other / "chats" / "aot.md").read_text().startswith("# Distilled\n\n- What does AOTAutograd do?")
    assert not (workspace / "chats" / "aot.md").exists()
    with h.ctx.db.read() as s:
        job = s.query(Job).order_by(Job.created_at.desc()).first()
        shown = s.query(Message).filter_by(id=r.json()["message_id"]).one().content
        sess = s.get(AgentSession, r.json()["session_id"])
        chat = s.get(Thread, thread)
        provider = s.get(AgentSession, chat_session).provider
    assert shown == "Distill this conversation into the wiki page `chats/aot.md` of the folder \"Team\"."
    assert sess.workspace_id == ws2 and sess.id != chat_session and sess.provider == provider
    assert chat.last_session_id == chat_session
    assert f"relative to the working directory, {other.resolve()}" in job.prompt and f"by their path in {workspace.resolve()}" in job.prompt
    assert f"These paths of {other.resolve()} are LOCKED by the user and must NOT be modified: locked" in job.prompt
    # the chat goes on in its own folder and session
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Thanks"})
    assert r.json()["session_id"] == chat_session
    await api.wait_job(r.json()["job_id"])
    # a distill that failed is retried as that distill: the same page of the same folder, checked again
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={**body, "target_path": "chats/again.html", "text": "[[fail:model exploded]]"})
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "failed"
    r = await api.post(f"/api/v1/threads/{thread}/retry", json={"message_id": r.json()["agent_message_id"]})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        job = s.query(Job).order_by(Job.created_at.desc()).first()
        shown = s.query(Message).filter_by(id=r.json()["message_id"]).one().content
        sess = s.get(AgentSession, r.json()["session_id"])
        chat = s.get(Thread, thread)
    assert shown == "Distill this conversation into the wiki page `chats/again.html` of the folder \"Team\".\n\n[[fail:model exploded]]"
    assert "distill this whole conversation into a wiki page at `chats/again.html`" in job.prompt and "self-contained HTML file" in job.prompt
    assert sess.workspace_id == ws2 and chat.last_session_id == chat_session
    await api.delete(f"/api/v1/workspaces/{ws2}")  # (the folder is closed since: the retry says so)
    r = await api.post(f"/api/v1/threads/{thread}/retry", json={"message_id": r.json()["agent_message_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "WORKSPACE_NOT_OPEN"


async def test_side_questions_about_a_part_of_an_answer_have_their_own_session_and_go_into_a_distill(running_app, workspace):
    h = await running_app()
    api = h.api
    _, d = await start_chat(api)
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "What does AOTAutograd do?"})
    await api.wait_job(r.json()["job_id"])
    main, main_session = r.json()["thread_id"], r.json()["session_id"]
    side_body = {"version_sha256": d["sha256"], "question": "What is a joint graph?", "quote": "traces forward and backward", "side_of": main}
    # a part of an answer is needed, and the thread must be this chat's
    assert (await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={**side_body, "quote": " "})).json()["error"]["code"] == "QUOTE_REQUIRED"
    assert (await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={**side_body, "side_of": "nope"})).status_code == 404
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json=side_body)
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    side = r.json()["thread_id"]
    assert r.json()["session_id"] != main_session  # the chat's session stays free and its context clean
    r = await api.post(f"/api/v1/threads/{side}/messages", json={"text": "And why both at once?"})
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        prompts = [j.prompt for j in s.query(Job).order_by(Job.created_at).all()]
    assert "side question" in prompts[1] and "[user] What does AOTAutograd do?" in prompts[1] and "> traces forward and backward" in prompts[1]
    assert "User's side question:\n\nWhat is a joint graph?" in prompts[1]
    assert prompts[2].startswith("Follow-up in this same discussion") and "And why both at once?" in prompts[2]
    threads = (await api.get(f"/api/v1/documents/{d['document_id']}/threads")).json()["threads"]
    assert [t["id"] for t in threads] == [main, side]
    assert threads[1]["target"]["kind"] == "side" and threads[1]["target"]["of"] == main and threads[1]["anchor"]["quote"] == "traces forward and backward"
    assert threads[1]["anchor_state"] == "document"
    # no actions on a side question; a distill of the chat includes them
    assert (await api.post(f"/api/v1/threads/{side}/messages", json={"text": "-", "chat_action": "update"})).json()["error"]["code"] == "INVALID_ACTION"
    r = await api.post(f"/api/v1/threads/{main}/messages", json={"text": "-", "chat_action": "distill", "target_path": "notes/aot.md"})
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        prompt = s.query(Job).order_by(Job.created_at.desc()).first().prompt
    assert "Side questions the user asked" in prompt and "> traces forward and backward" in prompt
    assert "[user] What is a joint graph?" in prompt and "[user] And why both at once?" in prompt
    # side questions are only for chats
    doc = (await api.get("/api/v1/documents/open?path=docs/guide.md")).json()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**side_body, "version_sha256": doc["sha256"]})
    assert r.json()["error"]["code"] == "INVALID_SIDE_QUESTION"


async def test_rename_and_star_chats(running_app, workspace):
    h = await running_app()
    api = h.api
    c, d = await start_chat(api, "Capture questions")
    other, _ = await start_chat(api, "Second")
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"], "question": "q1"})
    await api.wait_job(r.json()["job_id"])
    thread = r.json()["thread_id"]
    # rename: its title (the stub's first line); star: listed as starred; one at a time, or both
    r = (await api.patch("/api/v1/chats", json={"path": c["path"], "title": "  Dynamo   graphs ", "starred": True})).json()
    assert r == {"path": c["path"], "title": "Dynamo graphs", "starred": True}
    chats = {x["path"]: x for x in (await api.get("/api/v1/chats")).json()["chats"]}
    assert chats[c["path"]]["title"] == "Dynamo graphs" and chats[c["path"]]["starred"] is True and chats[other["path"]]["starred"] is False
    d2 = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    assert d2["text"].startswith("# Dynamo graphs\n") and "open conversation" in d2["text"]
    assert (await api.patch("/api/v1/chats", json={"path": c["path"], "starred": False})).json()["title"] == "Dynamo graphs"
    assert (await api.get("/api/v1/chats")).json()["chats"][0]["starred"] is False
    # the conversation goes on after a rename: the same thread, and a new one on the renamed text
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "q2"})
    assert r.status_code == 201, r.text
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    r = await api.post(f"/api/v1/documents/{d2['document_id']}/threads", json={"whole_document": True, "version_sha256": d2["sha256"], "question": "q3"})
    assert r.status_code == 201, r.text
    # an empty title, a non-chat path, an unknown chat
    assert (await api.patch("/api/v1/chats", json={"path": c["path"], "title": "  "})).json()["error"]["code"] == "INVALID_TITLE"
    assert (await api.patch("/api/v1/chats", json={"path": "docs/guide.md", "starred": True})).json()["error"]["code"] == "INVALID_PATH"
    assert (await api.patch("/api/v1/chats", json={"path": ".waw-chat/nope-000000.md", "starred": True})).status_code == 404


async def test_a_side_question_keeps_its_chats_answer_form_unless_it_names_one(running_app, workspace):
    h = await running_app()
    api = h.api
    _, d = await start_chat(api)
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "What does AOTAutograd do?", "answer_format": "html"})
    await api.wait_job(r.json()["job_id"])
    main = r.json()["thread_id"]
    side_body = {"version_sha256": d["sha256"], "question": "What is a joint graph?", "quote": "traces forward and backward", "side_of": main}

    async def side_form(**extra) -> str:
        r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={**side_body, **extra})
        assert r.status_code == 201, r.text
        await api.wait_job(r.json()["job_id"])
        with h.ctx.db.read() as s:
            job = s.get(Job, r.json()["job_id"])
            t = s.get(Thread, r.json()["thread_id"])
            assert json.loads(job.context_json)["answer_format"] == t.answer_format
            return t.answer_format

    assert await side_form() == "html"  # the chat's form, not the account's default (Markdown)
    assert await side_form(answer_format="markdown") == "markdown"  # named in the box: that one
    assert (await api.put(f"/api/v1/threads/{main}/answer-format", json={"format": "markdown"})).status_code == 200
    assert await side_form() == "markdown"
