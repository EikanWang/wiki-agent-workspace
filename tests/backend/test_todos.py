"""The to-do list: new things of Repo Insights and AI Radar added once, followed up (status, notes, due date, a GitHub
assignee), discussed with the agent with their source as material, and made into GitHub issues."""

from __future__ import annotations

import json

from backend.app.insights import settings as ist
from backend.app.insights import store
from backend.app.models import Job
from backend.app.radar import settings as rst
from backend.app.radar import store as rstore
from test_gh_monitors import as_github


async def make(running_app, tmp_path):
    h = await running_app()
    ist.save(h.ctx, {"data_dir": str(tmp_path / "insights")})
    rst.save(h.ctx, {"data_dir": str(tmp_path / "radar")})
    store.write_summary(h.ctx, "acme/proj", "2026-12-01", "2026-12-01",
                        "# Day\n\n## 🆕 What's new\n- 🆕 **Ring buffer API**: a lock-free queue ([#12](https://github.com/acme/proj/pull/12))\n- 🆕 **XPU graphs**: z\n")
    rstore.save_digest(h.ctx, "daily", "2026-12-02", "# New on 2026-12-02\n\n- 🆕 **Fast decoding**: a paper\n", {"items": 1, "topics": []})
    return h


async def test_add_follow_up_and_discuss(running_app, tmp_path):
    h = await make(running_app, tmp_path)
    api = h.api
    name = store.index(h.ctx, "acme/proj")[0]["name"]
    src = {"source": "insights", "repo": "acme/proj", "source_key": f"f:{name}", "source_label": "Daily 2026-12-01"}
    r = await api.post("/api/v1/todos", json={"items": [{"title": "Ring buffer API", **src, "context": "Ring buffer API: a lock-free queue"},
                                                         {"title": "XPU  graphs", **src}], "assignee": "@alice", "due": "2026-12-20"})
    assert r.status_code == 201, r.text
    added = r.json()["added"]
    assert [t["title"] for t in added] == ["Ring buffer API", "XPU graphs"] and {t["assignee"] for t in added} == {"alice"}
    # the same new thing again (another day, other spelling) is not added twice
    r = await api.post("/api/v1/todos", json={"items": [{"title": "ring buffer  API", **src, "source_key": "r:abc"}]})
    assert r.json()["added"] == [] and r.json()["existing"][0]["id"] == added[0]["id"]
    radar = await api.post("/api/v1/todos", json={"items": [{"title": "Fast decoding", "source": "radar", "source_key": "d:2026-12-02"}]})
    assert radar.json()["added"][0]["repo"] == "AI Radar"
    own = (await api.post("/api/v1/todos", json={"items": [{"title": "Write the plan", "repo": "x/y", "source_key": "f:z"}]})).json()["added"][0]
    assert (own["source"], own["repo"], own["source_key"]) == ("manual", None, None)
    names = (await api.get("/api/v1/todos/names", params={"repo": "acme/proj"})).json()["names"]
    assert set(names) == {"ring buffer api", "xpu graphs"}
    # bad input
    for bad in ({"items": [{"title": "x", "source": "insights", "repo": "nope", "source_key": "f:a"}]},
                {"items": [{"title": "x", "source": "radar", "source_key": "q:1"}]},
                {"items": [{"title": "x"}], "assignee": "not a login"},
                {"items": [{"title": "x"}], "due": "2026-13-40"}):
        assert (await api.post("/api/v1/todos", json=bad)).status_code == 400, bad

    tid = added[0]["id"]
    r = await api.patch(f"/api/v1/todos/{tid}", json={"status": "done", "notes": "Asked Bob", "assignee": ""})
    t = r.json()
    assert (t["status"], t["notes"], t["assignee"]) == ("done", "Asked Bob", None) and t["done_at"] and t["source_path"].endswith(name)
    t = (await api.patch(f"/api/v1/todos/{tid}", json={"status": "doing", "due": ""})).json()
    assert t["done_at"] is None and t["due"] is None
    assert (await api.patch(f"/api/v1/todos/{tid}", json={"issue_url": "https://evil.example/x"})).status_code == 400
    ls = (await api.get("/api/v1/todos")).json()
    assert ls["counts"] == {"open": 3, "doing": 1, "done": 0} and ls["assignees"] == ["alice"]

    # a discussion about it has the to-do and its summary as material, and is listed as a to-do conversation
    assert (await api.get("/api/v1/todos/discussion", params={"key": f"todo:{tid}"})).json()["discussion"] is None
    d = await api.post("/api/v1/todos/discuss", json={"discussion": f"todo:{tid}"})
    assert d.status_code == 201, d.text
    await api.wait_job(d.json()["job_id"])
    with h.ctx.db.read() as s:
        p = s.get(Job, d.json()["job_id"]).prompt
    assert "To-do: Ring buffer API" in p and "Asked Bob" in p and "<<<SOURCE" in p and "lock-free queue" in p and "follow up" in p
    assert (await api.get("/api/v1/todos/discussion", params={"key": f"todo:{tid}"})).json()["discussion"]["document_id"] == d.json()["document_id"]
    d2 = await api.post("/api/v1/todos/discuss", json={"discussion": f"todo:{radar.json()['added'][0]['id']}", "question": "Worth it?"})
    await api.wait_job(d2.json()["job_id"])
    with h.ctx.db.read() as s:
        assert "a paper" in s.get(Job, d2.json()["job_id"]).prompt
    convs = (await api.get("/api/v1/conversations")).json()
    rows = convs.get("conversations") or convs.get("items") or []
    assert any(c["area"] == "todos" and c["context"]["todo"] == tid for c in rows)
    assert (await api.post("/api/v1/todos/discuss", json={"discussion": "todo:nope"})).status_code == 404

    assert (await api.delete(f"/api/v1/todos/{own['id']}")).status_code == 200
    assert (await api.delete(f"/api/v1/todos/{own['id']}")).status_code == 404


async def test_github_issue_and_assignees(running_app, tmp_path):
    h = await make(running_app, tmp_path)
    api = h.api
    t = (await api.post("/api/v1/todos", json={"items": [{"title": "Ring buffer API", "notes": "Port it", "context": "a queue"}],
                                               "assignee": "alice"})).json()["added"][0]
    # only the server's owner signed in with GitHub makes issues and searches users
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    assert (await api.post(f"/api/v1/todos/{t['id']}/issue", json={"repo": "acme/proj"})).status_code == 403
    as_github(h, "EikanWang")
    sent = []

    def rest(method, path, body=None):
        sent.append((method, path, body))
        return {"html_url": "https://github.com/acme/proj/issues/7", "number": 7, "assignees": []}

    h.ctx.extra["gh_rest"] = rest
    r = await api.post(f"/api/v1/todos/{t['id']}/issue", json={"repo": "acme/proj"})
    assert r.status_code == 201, r.text
    assert sent[0][:2] == ("POST", "repos/acme/proj/issues")
    assert sent[0][2]["assignees"] == ["alice"] and sent[0][2]["title"] == "Ring buffer API" and "> a queue" in sent[0][2]["body"] and "Port it" in sent[0][2]["body"]
    assert r.json()["todo"]["issue_url"] == "https://github.com/acme/proj/issues/7" and "did not assign alice" in r.json()["warning"]
    assert (await api.post(f"/api/v1/todos/{t['id']}/issue", json={"repo": "acme/proj"})).json()["error"]["code"] == "ISSUE_EXISTS"
    assert (await api.post(f"/api/v1/todos/{t['id']}/issue", json={"repo": "bad repo/x"})).status_code == 400

    calls = []

    def graphql(q, v):
        calls.append(v)
        if "assignableUsers" in q:
            return {"repository": {"assignableUsers": {"nodes": [{"login": "bob", "name": "Bob"}]}}}
        return {"search": {"nodes": [{"login": "alice", "name": "Alice"}, {}]}}

    h.ctx.extra["gh_graphql"] = graphql
    c = (await api.get("/api/v1/todos/assignee-candidates", params={"q": "ali"})).json()["candidates"]
    assert [x["login"] for x in c] == ["alice"] and calls[-1] == {"q": "ali in:login"}
    c = (await api.get("/api/v1/todos/assignee-candidates", params={"q": "", "repo": "acme/proj"})).json()["candidates"]
    assert [x["login"] for x in c] == ["EikanWang", "bob"]
    assert json.dumps(calls[-1]) == json.dumps({"owner": "acme", "name": "proj", "q": ""})
