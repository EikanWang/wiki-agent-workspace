"""Recent agent conversations: every discussion and chat of the window, newest first, with what each one is about."""

from __future__ import annotations

from pathlib import Path

from conftest import anchor_for


async def test_recent_conversations_across_the_app_with_side_questions_labels_and_pins(running_app, tmp_path: Path):
    h = await running_app()
    api = h.api
    # a discussion of a wiki page
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "What is it?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    page_thread = r.json()["thread_id"]
    # a folder chat and a side question about its answer
    chat = (await api.post("/api/v1/chats", json={"title": "CRI cache"})).json()
    cd = (await api.get(f"/api/v1/documents/open?path={chat['path']}")).json()
    r = await api.post(f"/api/v1/documents/{cd['document_id']}/threads", json={"whole_document": True, "version_sha256": cd["sha256"],
                       "question": "How does the CRI cache work?"})
    await api.wait_job(r.json()["job_id"])
    main = r.json()["thread_id"]
    r = await api.post(f"/api/v1/documents/{cd['document_id']}/threads", json={"version_sha256": cd["sha256"], "question": "Why that size?",
                       "quote": "cache", "side_of": main})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    side = r.json()["thread_id"]
    # a chat about a local folder
    d = tmp_path / "proj"
    d.mkdir()
    lc = (await api.post("/api/v1/local/chats", json={"path": str(d), "title": "Build scripts"})).json()
    ld = (await api.get(f"/api/v1/documents/open?path={lc['path']}")).json()
    r = await api.post(f"/api/v1/documents/{ld['document_id']}/threads", json={"whole_document": True, "version_sha256": ld["sha256"],
                       "question": "What builds here?"})
    await api.wait_job(r.json()["job_id"])
    local_thread = r.json()["thread_id"]

    items = (await api.get("/api/v1/conversations")).json()["items"]
    by = {x["thread_id"]: x for x in items}
    assert [x["thread_id"] for x in items] == [local_thread, side, main, page_thread]  # newest activity first
    assert by[page_thread]["area"] == "wiki" and by[page_thread]["context"] == {"page": doc["path"]}
    assert by[page_thread]["quote"] == "TorchDynamo" and by[page_thread]["question"] == "What is it?"
    assert by[page_thread]["workspace_name"] and by[page_thread]["messages"] == 2 and by[page_thread]["state"] == "idle"
    assert by[page_thread]["agent"]["provider"] == "opencode" and by[page_thread]["last_answer"]
    assert by[main]["area"] == "chat" and by[main]["chat_title"] == "CRI cache" and not by[main]["side"]
    assert by[side]["side"] and by[side]["side_of"] == main and by[side]["side_of_question"] == "How does the CRI cache work?"
    assert by[side]["side_quote"] == "cache" and by[side]["quote"] is None
    assert by[local_thread]["area"] == "local" and by[local_thread]["chat_title"] == "Build scripts"
    assert by[local_thread]["context"]["path"] == str(d) and by[local_thread]["context"]["kind"] == "folder"

    # named and pinned: listed first; an empty name and no pin clear it
    r = await api.patch(f"/api/v1/conversations/{page_thread}", json={"label": "  Dynamo basics ", "pinned": True})
    assert r.status_code == 200 and r.json() == {"thread_id": page_thread, "label": "Dynamo basics", "pinned": True, "archived": False,
                                                "chat_title": None}
    items = (await api.get("/api/v1/conversations")).json()["items"]
    assert items[0]["thread_id"] == page_thread and items[0]["label"] == "Dynamo basics" and items[0]["pinned"]
    await api.patch(f"/api/v1/conversations/{page_thread}", json={"label": "", "pinned": False})
    items = (await api.get("/api/v1/conversations")).json()["items"]
    assert items[-1]["thread_id"] == page_thread and items[-1]["label"] is None and not items[-1]["pinned"]
    assert (await api.patch("/api/v1/conversations/nope", json={"pinned": True})).status_code == 404
    assert [x["thread_id"] for x in (await api.get("/api/v1/conversations?limit=2")).json()["items"]] == [local_thread, side]
    # parts of the app left out: the limit counts only what is shown
    r = (await api.get("/api/v1/conversations?limit=2&exclude=local,wiki")).json()["items"]
    assert [x["thread_id"] for x in r] == [side, main] and {x["area"] for x in r} == {"chat"}

    # rename: a chat's conversation renames the chat itself; another conversation gets the name as its label
    r = await api.patch(f"/api/v1/conversations/{main}", json={"name": "  CRI cache   sizing "})
    assert r.status_code == 200 and r.json()["chat_title"] == "CRI cache sizing" and r.json()["label"] is None
    chats = (await api.get("/api/v1/chats")).json()
    assert any(c["path"] == chat["path"] and c["title"] == "CRI cache sizing" for c in chats.get("chats", chats.get("items", [])))
    by = {x["thread_id"]: x for x in (await api.get("/api/v1/conversations")).json()["items"]}
    assert by[main]["chat_title"] == "CRI cache sizing" and by[side]["chat_title"] == "CRI cache sizing"
    assert (await api.patch(f"/api/v1/conversations/{main}", json={"name": "  "})).status_code == 400
    r = await api.patch(f"/api/v1/conversations/{side}", json={"name": "Size question"})
    assert r.json()["label"] == "Size question" and r.json()["chat_title"] is None
    await api.patch(f"/api/v1/conversations/{side}", json={"name": ""})

    # archive: out of the list (and unpinned), listed with archived=true; unarchive brings it back
    await api.patch(f"/api/v1/conversations/{page_thread}", json={"pinned": True})
    r = await api.patch(f"/api/v1/conversations/{page_thread}", json={"archived": True})
    assert r.json()["archived"] and not r.json()["pinned"]
    assert page_thread not in {x["thread_id"] for x in (await api.get("/api/v1/conversations")).json()["items"]}
    arch = (await api.get("/api/v1/conversations?archived=true")).json()["items"]
    assert [x["thread_id"] for x in arch] == [page_thread] and arch[0]["archived"]
    assert (await api.get(f"/api/v1/documents/{doc['document_id']}/threads")).status_code == 200  # still where it lives
    await api.patch(f"/api/v1/conversations/{page_thread}", json={"archived": False})
    assert page_thread in {x["thread_id"] for x in (await api.get("/api/v1/conversations")).json()["items"]}

    # delete a wiki discussion: gone from its page too; its marks go with it
    await api.patch(f"/api/v1/conversations/{page_thread}", json={"label": "x"})
    r = await api.delete(f"/api/v1/conversations/{page_thread}")
    assert r.status_code == 200 and r.json() == {"deleted": [page_thread], "chat_archived": False}
    ts = (await api.get(f"/api/v1/documents/{doc['document_id']}/threads")).json()
    assert page_thread not in {t["id"] for t in (ts["threads"] if isinstance(ts, dict) else ts)}
    assert (await api.delete(f"/api/v1/conversations/{page_thread}")).status_code == 404
    assert page_thread not in (await api.get("/api/v1/conversations?archived=true")).text

    # deleting a chat's conversation takes its side questions along, and the empty chat leaves Chats
    r = await api.delete(f"/api/v1/conversations/{main}")
    assert r.status_code == 200 and set(r.json()["deleted"]) == {main, side} and r.json()["chat_archived"]
    assert {x["thread_id"] for x in (await api.get("/api/v1/conversations")).json()["items"]} == {local_thread}
    chats = (await api.get("/api/v1/chats")).json()
    assert chat["path"] not in str(chats)


async def test_archived_chat_leaves_the_list(running_app):
    h = await running_app()
    api = h.api
    chat = (await api.post("/api/v1/chats", json={"title": "Gone"})).json()
    cd = (await api.get(f"/api/v1/documents/open?path={chat['path']}")).json()
    r = await api.post(f"/api/v1/documents/{cd['document_id']}/threads", json={"whole_document": True, "version_sha256": cd["sha256"],
                       "question": "Hello?"})
    await api.wait_job(r.json()["job_id"])
    assert r.json()["thread_id"] in {x["thread_id"] for x in (await api.get("/api/v1/conversations")).json()["items"]}
    # an archived chat leaves the list
    assert (await api.delete(f"/api/v1/chats?path={chat['path']}")).status_code == 200
    assert (await api.get("/api/v1/conversations")).json()["items"] == []
