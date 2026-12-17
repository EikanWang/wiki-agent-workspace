"""The to-do list: new things of Repo Insights and AI Radar added once, followed up (status, notes, due date, a GitHub
assignee), discussed with the agent with their source as material, and made into GitHub issues."""

from __future__ import annotations

import datetime as dt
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
    assert (await api.post("/api/v1/todos", json={"items": [{"title": "  "}]})).status_code == 400
    assert (await api.patch(f"/api/v1/todos/{tid}", json={"title": "  "})).status_code == 400
    r = await api.patch(f"/api/v1/todos/{tid}", json={"status": "done", "notes": "Asked Bob", "assignee": ""})
    t = r.json()
    assert (t["status"], t["notes"], t["assignee"]) == ("done", "Asked Bob", None) and t["done_at"] and t["source_path"].endswith(name)
    for empty in ("", None):
        assert (await api.patch(f"/api/v1/todos/{tid}", json={"due": empty})).status_code == 400
    t = (await api.patch(f"/api/v1/todos/{tid}", json={"status": "doing"})).json()
    assert t["done_at"] is None and t["due"] == "2026-12-20"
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


def _report(h, repo, rid, label, text):
    from backend.app.insights import pipeline as ipl

    ipl._meta_write(h.ctx, {"id": rid, "repo": repo, "since": "2026-12-01", "until": "2026-12-07", "label": label, "kind": "week",
                            "sources": {}, "focus": "", "preset": None, "status": "done", "created_at": "2026-12-08T00:00:00+00:00"})
    (ipl._reports_dir(h.ctx, repo) / f"{rid}.md").write_text(text, encoding="utf-8")


async def test_reports_together_and_weekly_digests(running_app, tmp_path):
    """New things of reports shown together (each to-do keeps its own report) and of the earlier weekly AI Radar
    digests (`w:<Monday>`): added in one go, their source found, read marks kept, discussed with their text."""
    h = await make(running_app, tmp_path)
    api = h.api
    _report(h, "acme/proj", "rep-a", "Week 49", "# A\n\n- 🆕 **Ring buffer API**: in A\n")
    _report(h, "acme/proj", "rep-b", "Week 50", "# B\n\n- 🆕 **Tensor maps**: in B\n")
    rstore.save_digest(h.ctx, "weekly", "2026-11-30", "# Week\n\n- 🆕 **Sparse attention**: a weekly thing\n", {"items": 3, "topics": []})
    r = await api.post("/api/v1/todos", json={"items": [
        {"title": "Ring buffer API", "source": "insights", "repo": "acme/proj", "source_key": "r:rep-a", "source_label": "Report Week 49"},
        {"title": "Tensor maps", "source": "insights", "repo": "acme/proj", "source_key": "r:rep-b", "source_label": "Report Week 50"},
        {"title": "Sparse attention", "source": "radar", "source_key": "w:2026-11-30", "source_label": "Weekly digest · week of 2026-11-30"}],
        "priority": "high"})
    assert r.status_code == 201, r.text
    added = {t["title"]: t for t in r.json()["added"]}
    assert added["Ring buffer API"]["source_key"] == "r:rep-a" and added["Tensor maps"]["source_key"] == "r:rep-b"
    assert all(t["source_exists"] is True and t["priority"] == "high" for t in added.values())
    weekly = added["Sparse attention"]
    assert (weekly["repo"], weekly["source_key"]) == ("AI Radar", "w:2026-11-30")
    assert (await api.post("/api/v1/todos", json={"items": [{"title": "x", "source": "radar", "source_key": "w:2026-1-1"}]})).status_code == 400
    # the weekly digest's read marks
    rm = await api.put("/api/v1/radar/read-new", json={"key": "w:2026-11-30", "names": ["Sparse attention"]})
    assert rm.status_code == 200 and rm.json()["read"] == ["sparse attention"]
    assert (await api.put("/api/v1/radar/read-new", json={"key": "w:2026-11-23", "names": ["x"]})).status_code == 404
    # each one is discussed with its own source as material
    for title, want in (("Tensor maps", "in B"), ("Sparse attention", "a weekly thing")):
        d = await api.post("/api/v1/todos/discuss", json={"discussion": f"todo:{added[title]['id']}"})
        assert d.status_code == 201, d.text
        await api.wait_job(d.json()["job_id"])
        with h.ctx.db.read() as s:
            p = s.get(Job, d.json()["job_id"]).prompt
        assert want in p and "Priority: high" in p
    # a source that is gone: the to-do says so, and its discussion goes on without it
    (rst.data_dir(h.ctx) / "digests" / "weekly" / "2026-11-30.md").unlink()
    from backend.app.insights import pipeline as ipl

    ipl.delete_report(h.ctx, "acme/proj", "rep-b")
    ls = {t["title"]: t for t in (await api.get("/api/v1/todos")).json()["todos"]}
    assert ls["Sparse attention"]["source_exists"] is False and ls["Tensor maps"]["source_exists"] is False and ls["Ring buffer API"]["source_exists"] is True
    d = await api.post("/api/v1/todos/discuss", json={"discussion": f"todo:{weekly['id']}", "question": "Still relevant?"})
    await api.wait_job(d.json()["job_id"])
    with h.ctx.db.read() as s:
        p = s.get(Job, d.json()["job_id"]).prompt
    assert "no longer there" in p and "<<<SOURCE" not in p


async def test_priority_and_overdue_summary(running_app, tmp_path):
    h = await make(running_app, tmp_path)
    api = h.api
    r = await api.post("/api/v1/todos", json={"items": [{"title": "Late"}, {"title": "Later"}], "due": "2026-12-10"})
    late, later = r.json()["added"]
    assert late["priority"] == "normal" and late["source_exists"] is None
    await api.patch(f"/api/v1/todos/{later['id']}", json={"due": "2026-12-30", "priority": "low"})
    assert (await api.patch(f"/api/v1/todos/{late['id']}", json={"priority": "urgent"})).status_code == 400
    s = (await api.get("/api/v1/todos/summary", params={"today": "2026-12-16"})).json()
    assert s == {"active": 2, "overdue": 1}
    await api.patch(f"/api/v1/todos/{late['id']}", json={"status": "done"})
    assert (await api.get("/api/v1/todos/summary", params={"today": "2026-12-31"})).json() == {"active": 1, "overdue": 1}
    assert (await api.get("/api/v1/todos/summary", params={"today": "16/12"})).status_code == 400
    assert {t["id"]: t["priority"] for t in (await api.get("/api/v1/todos")).json()["todos"]}[later["id"]] == "low"
    await api.patch(f"/api/v1/todos/{late['id']}", json={"status": "open"})
    for day, count in [("2026-12-10", 0), ("2026-12-30", 1), ("2026-12-31", 2)]:
        assert (await api.get("/api/v1/todos/summary", params={"today": day})).json()["overdue"] == count
    batch = await api.post("/api/v1/todos", json={"items": [{"title": "A"}, {"title": "B"}]})
    assert {t["due"] for t in batch.json()["added"]} == {(dt.date.today() + dt.timedelta(days=7)).isoformat()}


async def test_issue_preview_edit_and_one_at_a_time(running_app, tmp_path):
    """The issue's text is shown (and can be edited) before it is published; its GitHub assignee can differ from the
    to-do's; two "Create issue" at once make one issue; a failure lets you try again. (No real GitHub: a fake REST.)"""
    import asyncio
    import datetime as dt
    import time

    from backend.app.errors import ApiError
    from backend.app.models import Todo

    h = await make(running_app, tmp_path)
    api = h.api
    t = (await api.post("/api/v1/todos", json={"items": [{"title": "Ring buffer API", "notes": "Port it", "context": "a queue"}],
                                               "assignee": "alice", "due": "2026-12-20", "priority": "high"})).json()["added"][0]
    pv = (await api.get(f"/api/v1/todos/{t['id']}/issue-preview")).json()
    assert pv["title"] == "Ring buffer API" and pv["assignee"] == "alice"
    assert "> a queue" in pv["body"] and "Port it" in pv["body"] and "_Priority: high._" in pv["body"] and "_Due 2026-12-20._" in pv["body"]
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    as_github(h, "EikanWang")
    sent = []
    fail = {"on": True}

    def rest(method, path, body=None):
        sent.append((method, path, body))
        time.sleep(0.4)
        if fail["on"]:
            raise ApiError(502, "GH_ERROR", "GitHub refused: Validation Failed")  # a clear no: nothing made
        return {"html_url": "https://github.com/acme/proj/issues/9", "number": 9, "assignees": [{"login": "bob"}]}

    h.ctx.extra["gh_rest"] = rest
    url = f"/api/v1/todos/{t['id']}/issue"
    body = {"repo": "acme/proj", "title": "Port the ring buffer", "body": "Edited text", "assignee": "bob"}
    r = await api.post(url, json=body)
    assert r.status_code == 502 and len(sent) == 1
    t2 = next(x for x in (await api.get("/api/v1/todos")).json()["todos"] if x["id"] == t["id"])
    assert t2["issue_url"] is None and t2["issue_pending"] is False  # the claim is let go: you can try again
    fail["on"] = False
    a, b = await asyncio.gather(api.post(url, json=body), api.post(url, json=body))
    codes = sorted([a.status_code, b.status_code])
    assert codes == [201, 409], (a.text, b.text)
    other = a if a.status_code == 409 else b
    assert other.json()["error"]["code"] == "ISSUE_PENDING"
    assert len(sent) == 2
    ok = a if a.status_code == 201 else b
    assert sent[-1][2] == {"title": "Port the ring buffer", "body": "Edited text", "assignees": ["bob"]}
    assert ok.json()["warning"] is None and ok.json()["todo"]["issue_url"].endswith("/issues/9")
    assert ok.json()["todo"]["assignee"] == "alice" and ok.json()["todo"]["issue_pending"] is False  # the to-do's own assignee stays
    assert (await api.post(url, json=body)).json()["error"]["code"] == "ISSUE_EXISTS"
    # nobody assigned on GitHub ("" = nobody, whoever the to-do's assignee is); a stale claim (a server stopped
    # half-way): not "being made" any more, but uncertain — made again only when confirmed
    t3 = (await api.post("/api/v1/todos", json={"items": [{"title": "Other"}], "assignee": "alice"})).json()["added"][0]
    with h.ctx.db.write() as s:
        row = s.get(Todo, t3["id"])
        row.issue_claim, row.issue_claim_at = "stale", dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    got = next(x for x in (await api.get("/api/v1/todos")).json()["todos"] if x["id"] == t3["id"])
    assert (got["issue_pending"], got["issue_state"]) == (False, "uncertain")
    r = await api.post(f"/api/v1/todos/{t3['id']}/issue", json={"repo": "acme/proj", "assignee": ""})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ISSUE_UNCERTAIN"
    assert (await api.get(f"/api/v1/todos/{t3['id']}/issue-preview")).json()["retry"] is True
    r = await api.post(f"/api/v1/todos/{t3['id']}/issue", json={"repo": "acme/proj", "assignee": "", "retry": True})
    assert r.status_code == 201, r.text
    assert "assignees" not in sent[-1][2] and sent[-1][2]["body"] == f"Other\n\n_Due {t3['due']}._"
    assert r.json()["todo"]["issue_state"] is None and r.json()["todo"]["issue_attempt"] is None
    # while it is being made (a live claim): not deleted, not linked or unlinked by hand
    with h.ctx.db.write() as s:
        s.get(Todo, t3["id"]).issue_url = None
        row = s.get(Todo, t3["id"])
        row.issue_claim, row.issue_claim_at = "fresh", dt.datetime.now(dt.timezone.utc)
    assert (await api.post(f"/api/v1/todos/{t3['id']}/issue", json={"repo": "acme/proj", "retry": True})).json()["error"]["code"] == "ISSUE_PENDING"
    got = next(x for x in (await api.get("/api/v1/todos")).json()["todos"] if x["id"] == t3["id"])
    assert (got["issue_pending"], got["issue_state"]) == (True, "pending")
    assert (await api.delete(f"/api/v1/todos/{t3['id']}")).json()["error"]["code"] == "ISSUE_PENDING"
    assert (await api.patch(f"/api/v1/todos/{t3['id']}", json={"issue_url": "https://github.com/acme/proj/issues/1"})).json()["error"]["code"] == "ISSUE_PENDING"
    assert (await api.delete(f"/api/v1/todos/{t3['id']}/issue-attempt")).status_code == 409
    assert (await api.patch(f"/api/v1/todos/{t3['id']}", json={"notes": "still editable"})).status_code == 200
    # once it goes stale, it can be forgotten (then made as usual) or the to-do deleted
    with h.ctx.db.write() as s:
        s.get(Todo, t3["id"]).issue_claim_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    f = await api.delete(f"/api/v1/todos/{t3['id']}/issue-attempt")
    assert f.status_code == 200 and f.json()["issue_state"] is None
    assert (await api.delete(f"/api/v1/todos/{t3['id']}")).status_code == 200


async def test_issue_unclear_answer_is_not_made_again_blindly(running_app, tmp_path):
    """GitHub's answer lost (a timeout, an unclear 5xx, a garbled answer, a crash):
    the to-do says it is uncertain and is only made again when asked to,
    after checking GitHub (its issues made since are listed) — or the issue found there is linked. (A fake REST.)"""
    from backend.app.errors import ApiError

    h = await make(running_app, tmp_path)
    api = h.api
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    as_github(h, "EikanWang")
    issues: list[dict] = []  # what "GitHub" has
    calls: list[tuple] = []
    mode = {"post": "lost", "get": "ok"}

    def rest(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            if mode["get"] == "down":
                raise ApiError(502, "GH_ERROR", "GitHub refused: connection reset")
            assert "repos/acme/proj/issues?" in path and "creator=EikanWang" in path and "since=" in path
            return list(reversed(issues))
        n = 100 + len(issues)
        made = {"html_url": f"https://github.com/acme/proj/issues/{n}", "number": n, "title": body["title"], "user": {"login": "EikanWang"},
                "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "assignees": []}
        if mode["post"] in ("lost", "lost-made"):
            if mode["post"] == "lost-made":
                issues.append(made)
            raise ApiError(502, "GH_UNCERTAIN", "GitHub did not answer clearly whether 'POST' was done")
        if mode["post"] == "crash":
            issues.append(made)
            raise RuntimeError("the connection broke")
        if mode["post"] == "garbled":
            issues.append(made)
            return {"message": "?"}
        issues.append(made)
        return made

    import datetime as dt

    h.ctx.extra["gh_rest"] = rest
    new = lambda title: api.post("/api/v1/todos", json={"items": [{"title": title}]})  # noqa: E731
    # 1. not made, GitHub's answer lost: uncertain (nothing found), not made again without `retry`
    a = (await new("Alpha")).json()["added"][0]
    url = f"/api/v1/todos/{a['id']}/issue"
    r = await api.post(url, json={"repo": "acme/proj", "body": "Edited"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "ISSUE_UNCERTAIN", r.text
    assert [c[0] for c in calls] == ["POST"]
    t = (await api.get("/api/v1/todos")).json()["todos"][0]
    assert t["issue_state"] == "uncertain" and t["issue_pending"] is False and t["issue_attempt"]["repo"] == "acme/proj"
    assert t["issue_attempt"]["title"] == "Alpha" and t["issue_attempt"]["at"]
    assert (await api.post(url, json={"repo": "acme/proj"})).json()["error"]["code"] == "ISSUE_UNCERTAIN"
    assert sum(1 for c in calls if c[0] == "POST") == 1
    chk = (await api.get(f"/api/v1/todos/{a['id']}/issue-check")).json()
    assert chk["repo"] == "acme/proj" and chk["title"] == "Alpha" and chk["candidates"] == []
    pv = (await api.get(f"/api/v1/todos/{a['id']}/issue-preview")).json()
    assert (pv["retry"], pv["repo"], pv["body"]) == (True, "acme/proj", "Edited")  # what was sent, to send again
    mode["post"] = "ok"
    r = await api.post(url, json={"repo": "acme/proj", "body": "Edited", "retry": True})
    assert r.status_code == 201 and r.json()["todo"]["issue_url"].endswith("/issues/100") and r.json()["todo"]["issue_state"] is None
    assert (await api.get(f"/api/v1/todos/{a['id']}/issue-check")).status_code == 409  # nothing in doubt any more

    # 2. The previous issue is the only same-title candidate but belongs to a different to-do.
    mode["post"] = "lost"
    b = (await new("Alpha")).json()["added"][0]
    r = await api.post(f"/api/v1/todos/{b['id']}/issue", json={"repo": "acme/proj"})
    assert r.json()["error"]["code"] == "ISSUE_UNCERTAIN"
    candidates = (await api.get(f"/api/v1/todos/{b['id']}/issue-check")).json()["candidates"]
    assert len(candidates) == 1 and candidates[0]["match"]
    assert not next(t for t in (await api.get("/api/v1/todos")).json()["todos"] if t["id"] == b["id"])["issue_url"]

    # 3. made, answer lost, and GitHub cannot be looked at then: uncertain; checked later, the issue is listed and linked
    mode.update(post="lost-made", get="down")
    c = (await new("Gamma")).json()["added"][0]
    r = await api.post(f"/api/v1/todos/{c['id']}/issue", json={"repo": "acme/proj"})
    assert r.json()["error"]["code"] == "ISSUE_UNCERTAIN"
    assert (await api.get(f"/api/v1/todos/{c['id']}/issue-check")).status_code == 502  # still down: says so
    mode["get"] = "ok"
    chk = (await api.get(f"/api/v1/todos/{c['id']}/issue-check")).json()
    hit = [x for x in chk["candidates"] if x["match"]]
    assert len(hit) == 1 and hit[0]["url"] == issues[-1]["html_url"] and hit[0]["creator"] == "EikanWang"
    assert any(not x["match"] for x in chk["candidates"])  # Alpha: listed, not matched
    r = await api.patch(f"/api/v1/todos/{c['id']}", json={"issue_url": hit[0]["url"]})
    assert r.json()["issue_url"] == hit[0]["url"] and r.json()["issue_state"] is None and r.json()["issue_attempt"] is None

    # 4. a crash after sending, and an answer without the issue: both uncertain
    for m in ("crash", "garbled"):
        mode["post"] = m
        d = (await new(f"Delta {m}")).json()["added"][0]
        r = await api.post(f"/api/v1/todos/{d['id']}/issue", json={"repo": "acme/proj"})
        assert r.status_code == 502 and r.json()["error"]["code"] == "ISSUE_UNCERTAIN", (m, r.text)

    # 5. a clear no from GitHub: forgotten, tried again as usual
    def refuse(method, path, body=None):
        raise ApiError(502, "GH_ERROR", "GitHub refused: Not Found (HTTP 404)")

    h.ctx.extra["gh_rest"] = refuse
    e = (await new("Epsilon")).json()["added"][0]
    r = await api.post(f"/api/v1/todos/{e['id']}/issue", json={"repo": "acme/proj"})
    assert r.json()["error"]["code"] == "GH_ERROR"
    got = next(x for x in (await api.get("/api/v1/todos")).json()["todos"] if x["id"] == e["id"])
    assert got["issue_state"] is None and got["issue_attempt"] is None
