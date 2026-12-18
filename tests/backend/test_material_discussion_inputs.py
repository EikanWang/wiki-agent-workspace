"""Inputs sent alone to start a to-do, Repo Insights or AI Radar discussion: the message is its inputs, with no
default question made up for it (a default question only when nothing at all is asked); a quote with inputs is
the quote alone."""

from __future__ import annotations

import pytest

from test_todos import make

ITEMS = [{"name": "notes.txt", "mediaType": "text/plain", "text": "my notes"}]


async def _first_user(api, r) -> dict:
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    threads = (await api.get(f"/api/v1/documents/{r.json()['document_id']}/threads",
                             headers={"X-Workspace": r.json()["workspace_id"]})).json()["threads"]
    return next(m for t in threads if t["id"] == r.json()["thread_id"] for m in t["messages"] if m["role"] == "user")


@pytest.mark.parametrize("where", ["todo", "insights", "radar"])
async def test_inputs_alone_get_no_default_question(running_app, tmp_path, where):
    from backend.app.insights import store

    h = await make(running_app, tmp_path)
    api = h.api
    if where == "todo":
        todo = (await api.post("/api/v1/todos", json={"items": [{"title": "Look at it"}]})).json()["added"][0]
        url, body = "/api/v1/todos/discuss", {"discussion": f"todo:{todo['id']}"}
    elif where == "insights":
        url, body = "/api/v1/insights/file/chat", {"path": store.index(h.ctx, "acme/proj")[0]["path"]}
    else:
        url, body = "/api/v1/radar/discuss", {"discussion": "digest:daily:2026-12-02"}
    # (each start is a discussion of its own: a new key for each)
    alone = await _first_user(api, await api.post(url, json={**body, "items": ITEMS}))
    assert alone["content"] == ""
    assert [i["name"] for i in alone["items"]] == ["notes.txt"]
    quoted = await _first_user(api, await api.post(url, json={**body, "quote": "this part", "items": ITEMS}))
    assert quoted["content"].endswith("> this part")
    asked = await _first_user(api, await api.post(url, json={**body, "quote": "this part", "question": "Why?", "items": ITEMS}))
    assert asked["content"].endswith("> this part\n\nWhy?")
    # nothing asked and no inputs: the default question still goes
    plain = await _first_user(api, await api.post(url, json={**body, "quote": "this part"}))
    assert plain["content"].endswith("Explain it and say what I should do about it." if where == "todo" else "with the links.")
