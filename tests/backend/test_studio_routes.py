"""Agent Studio HTTP API (/api/v1/studio): stores, authoring and runs through the routes, the WAW sign-in and CSRF
guard, the error envelope, principals, the event stream and restart recovery (MS1 A01, A03, F02, N05)."""
import asyncio
import json
import time

from backend.app.studio import service, store
from studio_support import TAKE_IFACE, TAKE_SKILL, approval_graph, leaf, loop_graph, s1_graph

S = "/api/v1/studio"


class Http:
    def __init__(self, api, store_name="author-a", token=None):
        self.api, self.base, self.n = api, f"{S}/stores/{store_name}", 0
        self.h = {"x-studio-token": token} if token else {}

    def key(self, tag):
        self.n += 1
        return f"{tag}-{self.n}"

    async def ok(self, method, path, body=None, status=(200, 201), **params):
        fn = getattr(self.api, method)
        kw = {"headers": self.h, "params": params} if method in ("get",) else {"headers": self.h, "params": params}
        r = await (fn(self.base + path, **kw) if method in ("get", "delete") else fn(self.base + path, json=body or {}, **kw))
        assert r.status_code in status, (r.status_code, r.text)
        return r.json()

    async def component(self, project, kind, name, body):
        d = await self.ok("post", "/drafts", {"project": project, "kind": kind, "name": name, "body": body,
                                             "requestId": self.key("d")})
        return await self.ok("post", f"/drafts/{d['draft']}/freeze", {"generation": d["generation"],
                                                                       "requestId": self.key("f")})

    async def take_agent(self, project, name="Take"):
        sk = await self.component(project, "skill", name + " skill",
                                  {"root": "take-width", "files": {"SKILL.md": {"text": TAKE_SKILL}}})
        mo = await self.component(project, "model", name + " model", {"provider": "provider.expr@1", "settings": {}})
        return await self.component(project, "agent", name, {"interface": TAKE_IFACE, "instructions": "Take.",
                                                             "model": mo["revision"], "skill": sk["revision"],
                                                             "tools": [], "policy": None})

    async def input(self, project, port, t, v):
        return (await self.ok("post", "/inputs", {"project": project, "port": port, "type": t, "value": v,
                                                 "requestId": self.key("i")}))["inputVersion"]


async def init(api, name="author-a"):
    r = await api.post(f"{S}/stores/{name}/init")
    assert r.status_code == 200, r.text
    return r.json()


async def test_health_and_stores_create_nothing_until_init(api, settings):
    r = await api.get(f"{S}/health")
    assert r.status_code == 200 and r.json()["ok"] is False
    assert r.json()["designTime"]["enabled"] is False
    assert not (settings.state_dir / "agent-studio").exists()
    st = await init(api)
    assert st["ready"] and st["schema"] == 18 and len(st["catalogSha256"]) == 64
    assert (await init(api))["store"] == st["store"]  # idempotent
    await init(api, "author-b")
    names = [s["name"] for s in (await api.get(f"{S}/stores")).json()["stores"]]
    assert {"author-a", "author-b", "default"} <= set(names)
    a, b = settings.state_dir / "agent-studio" / "author-a.sqlite3", settings.state_dir / "agent-studio" / "author-b.sqlite3"
    assert a.exists() and b.exists()
    r = await api.get(f"{S}/stores/Bad..name")
    assert r.status_code == 400 and r.json()["error"]["location"] == "store"
    r = await api.get(f"{S}/stores/nothing/projects")
    assert r.status_code == 404 and r.json()["error"]["code"] == "store_missing"


async def test_create_only_init_makes_a_new_store_once_and_leaves_an_existing_one_untouched(api, monkeypatch):
    """New workspace in the UI: {"create": true} refuses a store that exists, decided under the creation lock, so
    of two concurrent creates one makes the store and the other is refused; plain init stays idempotent."""
    made = (await api.post(f"{S}/stores/fresh-a/init", json={"create": True})).json()
    assert made["ready"]
    p = await api.post(f"{S}/stores/fresh-a/projects", json={"name": "Kept", "requestId": "kept-1"})
    assert p.status_code == 201, p.text
    again = await api.post(f"{S}/stores/fresh-a/init", json={"create": True})
    assert again.status_code == 409 and again.json()["error"]["code"] == "store_exists"
    assert (await init(api, "fresh-a"))["store"] == made["store"]  # plain init: still idempotent
    assert [x["name"] for x in (await api.get(f"{S}/stores/fresh-a/projects")).json()["projects"]] == ["Kept"]
    assert (await api.post(f"{S}/stores/fresh-a/init", json={"create": False})).status_code == 200

    # hold the first create inside the lock until the second has asked
    real, started = store.initialize, asyncio.Event()
    loop = asyncio.get_running_loop()

    def slow(path):
        loop.call_soon_threadsafe(started.set)
        time.sleep(0.3)
        return real(path)
    monkeypatch.setattr(store, "initialize", slow)
    first = asyncio.create_task(api.post(f"{S}/stores/fresh-b/init", json={"create": True}))
    await started.wait()
    second = await api.post(f"{S}/stores/fresh-b/init", json={"create": True})
    first = await first
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert (second if second.status_code == 409 else first).json()["error"]["code"] == "store_exists"
    monkeypatch.setattr(store, "initialize", real)
    assert (await api.get(f"{S}/stores/fresh-b")).json()["ready"]


async def test_remove_projects_then_empty_workspace(api, settings):
    st = await init(api)
    default = await init(api, "default")
    owner = Http(api)
    path = store.store_path("author-a", settings.state_dir)
    tokens = path.with_suffix(".sqlite3.principals.json")
    reviewer = Http(api, token=json.loads(tokens.read_text())["local-reviewer"])
    confirm = {"confirm": "author-a", "store": st["store"]}
    await Http(api, "default").ok("post", "/remove", {"confirm": "default", "store": default["store"]}, status=(409,))
    await owner.ok("post", "/projects/local/remove", {"confirm": "local"}, status=(404,))
    first, second = [(await owner.ok("post", "/projects", {"name": n, "withRoot": True}))["project"] for n in ("One", "Two")]
    remove = f"/projects/{first}/remove"
    await owner.ok("post", remove, {"confirm": second}, status=(400,))
    await reviewer.ok("post", remove, {"confirm": first}, status=(403,))
    await owner.ok("post", remove, {"confirm": first})
    for actor in (owner, reviewer):
        assert [p["project"] for p in (await actor.ok("get", "/projects"))["projects"]] == [second]
        await actor.ok("get", f"/projects/{first}/catalog", status=(404,))
    await owner.ok("post", "/remove", confirm, status=(409,))
    assert (await owner.ok("get", f"/projects/{second}/catalog"))["definitions"]
    await owner.ok("post", f"/projects/{second}/remove", {"confirm": second})
    await reviewer.ok("post", "/remove", confirm, status=(403,))
    await owner.ok("post", "/remove", confirm)
    assert not path.exists() and not tokens.exists()
    assert not any(s["name"] == "author-a" for s in (await api.get(f"{S}/stores")).json()["stores"])
    fresh = await init(api)
    await owner.ok("post", "/remove", confirm, status=(409,))
    assert (await init(api))["store"] == fresh["store"] != st["store"]


async def test_delete_workspace_with_its_projects_waits_for_active_runs(api, settings):
    st = await init(api)
    other = await init(api, "author-b")
    owner = Http(api)
    path = store.store_path("author-a", settings.state_dir)
    tokens = path.with_suffix(".sqlite3.principals.json")
    reviewer = Http(api, token=json.loads(tokens.read_text())["local-reviewer"])
    confirm = {"confirm": "author-a", "store": st["store"], "withProjects": True}
    await owner.ok("post", "/projects", {"name": "Idle", "withRoot": True})
    p = (await owner.ok("post", "/projects", {"name": "Busy", "requestId": "p1"}))["project"]
    a = await owner.take_agent(p)
    w = await owner.component(p, "workflow", "Review", approval_graph(a["revision"]))
    ins = {"count": await owner.input(p, "count", "Integer", 11), "small": await owner.input(p, "small", "Integer", 2),
           "subject": await owner.input(p, "subject", "Text", "ship")}
    run = await owner.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"},
                         wait="true")
    assert run["status"] == "waiting"
    # without withProjects the old rule stands; a waiting run blocks the deletion; only the owner may delete
    r = await api.post(f"{owner.base}/remove", json={k: v for k, v in confirm.items() if k != "withProjects"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "store_not_empty"
    r = await api.post(f"{owner.base}/remove", json=confirm)
    assert r.status_code == 409 and r.json()["error"]["code"] == "store_busy"
    assert path.exists() and len((await owner.ok("get", "/projects"))["projects"]) == 2
    await reviewer.ok("post", "/remove", confirm, status=(403,))
    await owner.ok("post", "/remove", {**confirm, "confirm": "author-b"}, status=(400,))
    waits = (await owner.ok("get", f"/runs/{run['run']}/waits"))["waits"]
    done = await owner.ok("post", f"/runs/{run['run']}/replies", {"wait": waits[0]["wait"], "value": True,
                                                                  "requestId": "ok"})
    assert done["status"] == "completed"
    assert await owner.ok("post", "/remove", confirm) == {"removed": "author-a"}
    assert not path.exists() and not tokens.exists()
    names = [s["name"] for s in (await api.get(f"{S}/stores")).json()["stores"]]
    assert "author-a" not in names and "author-b" in names
    assert (await api.get(f"{S}/stores/author-b")).json()["store"] == other["store"]


async def test_reset_needs_the_store_name_and_keeps_other_stores(api):
    a = await init(api)
    b = await init(api, "author-b")
    h = Http(api)
    await h.ok("post", "/projects", {"name": "Gone", "requestId": "p1"})
    r = await api.post(f"{S}/stores/author-a/reset", json={"confirm": "author-b"})
    assert r.status_code == 400 and r.json()["error"]["location"] == "confirm"
    r = await api.post(f"{S}/stores/author-a/reset", json={"confirm": "author-a"})
    assert r.status_code == 200 and r.json()["store"] != a["store"]
    assert "Gone" not in [p["name"] for p in (await h.ok("get", "/projects"))["projects"]]
    assert (await api.get(f"{S}/stores/author-b")).json()["store"] == b["store"]


async def test_sign_in_and_csrf_guard_every_route(api, running_app):
    await init(api)
    anon = (await running_app(login=False)).api
    assert (await anon.get(f"{S}/stores/author-a/projects")).status_code == 401
    r = await api.c.post(f"{S}/stores/author-a/projects", json={"name": "x"}, headers={"origin": "http://127.0.0.1:8765"})
    assert r.status_code == 403


async def test_project_root_is_atomic_and_retries_return_the_same_draft(api, monkeypatch):
    await init(api)
    h = Http(api)
    body = {"name": "First", "withRoot": True, "requestId": "first"}

    def reject(*args):
        raise service.bad("draft creation failed")

    with monkeypatch.context() as m:
        m.setattr(service, "create_draft", reject)
        await h.ok("post", "/projects", body, status=(400,))
    assert (await h.ok("get", "/projects"))["projects"] == []
    p = await h.ok("post", "/projects", body)
    assert await h.ok("post", "/projects", body) == {**p, "replayed": True}
    await h.ok("post", "/projects", {**body, "withRoot": False}, status=(409,))
    assert len((await h.ok("get", "/projects"))["projects"]) == 1
    root = await h.ok("get", f"/definitions/{p['root']}")
    assert root["project"] == p["project"] and root["draft"]["generation"] == 1
    legacy = await h.ok("post", "/projects", {"name": "Legacy"})
    assert "root" not in legacy
    assert (await h.ok("get", f"/projects/{legacy['project']}/catalog"))["definitions"] == []


async def test_author_and_run_through_the_api(api):
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Blank", "requestId": "p1"}))["project"]
    a = await h.take_agent(p)
    w = await h.component(p, "workflow", "Counter", s1_graph(a["revision"]))
    ins = {"count": await h.input(p, "count", "Integer", 11), "small": await h.input(p, "small", "Integer", 2),
           "large": await h.input(p, "large", "Integer", 4)}
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"},
                     wait="true")
    assert run["status"] == "completed"
    got = await h.ok("get", f"/runs/{run['run']}")
    assert got["outputs"]["outputs"] == {"left": 7, "taken": 2}
    again = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    assert again["run"] == run["run"]
    r = await api.post(f"{S}/stores/author-a/runs", json={"project": p, "revision": w["revision"], "inputs": ins,
                                                          "requestId": "r1", "mode": "debug"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "request_conflict"
    # events page by one and match the full log
    full = (await h.ok("get", f"/runs/{run['run']}/events"))["events"]
    cur, paged = 0, []
    while True:
        page = await h.ok("get", f"/runs/{run['run']}/events", after=cur, limit=1)
        if not page["events"]:
            break
        paged += page["events"]
        cur = page["cursor"]
    assert paged == full and len(full) >= 4
    # the stream replays the log and ends
    async with api.c.stream("GET", f"{h.base}/runs/{run['run']}/stream", params={"after": 0}) as resp:
        lines = [x async for x in resp.aiter_lines()]
    kinds = [x[7:] for x in lines if x.startswith("event: ")]
    assert kinds.count("transition") == len(full) and kinds[-1] == "end"
    # the error envelope names the offending field
    r = await api.post(f"{S}/stores/author-a/runs", json={"project": p, "revision": w["revision"],
                                                          "inputs": {**ins, "count": 11}, "requestId": "r2"})
    assert r.status_code == 422 and r.json()["error"]["location"] == "inputs.count"


async def test_a_background_launch_runs_to_completion(api):
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Loop", "requestId": "p1"}))["project"]
    a = await h.take_agent(p)
    w = await h.component(p, "workflow", "Loop", loop_graph(leaf(a["revision"])))
    ins = {"count": await h.input(p, "count", "Integer", 11), "small": await h.input(p, "small", "Integer", 2)}
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    for _ in range(100):
        got = await h.ok("get", f"/runs/{run['run']}")
        if got["status"] == "completed":
            break
        await asyncio.sleep(0.05)
    assert got["outputs"]["outputs"] == {"left": 0, "taken": 1}
    assert [b["round"] for b in (await h.ok("get", f"/runs/{run['run']}/boundaries"))["boundaries"]] == [1, 2, 3]
    rv = await h.ok("get", f"/runs/{run['run']}/rounds", round=2)
    assert rv["nodes"]["Loop/A"]["inputs"]["remaining"]["value"] == 7


async def test_principals_the_reviewer_approves_but_cannot_author(api, settings):
    await init(api)
    tokens = json.loads(store.store_path("author-a", settings.state_dir).with_suffix(".sqlite3.principals.json")
                        .read_text())
    owner, reviewer = Http(api), Http(api, token=tokens["local-reviewer"])
    assert (await reviewer.ok("get", "/whoami"))["principal"] == "local-reviewer"
    await reviewer.ok("post", "/projects", {"name": "Refused", "withRoot": True}, status=(403,))
    p = (await owner.ok("post", "/projects", {"name": "Review", "requestId": "p1"}))["project"]
    await owner.ok("post", f"/projects/{p}/grants", {"principal": "local-reviewer", "capability": "read"})
    await owner.ok("post", f"/projects/{p}/grants", {"principal": "local-reviewer", "capability": "approve"})
    a = await owner.take_agent(p)
    w = await owner.component(p, "workflow", "Review", approval_graph(a["revision"]))
    ins = {"count": await owner.input(p, "count", "Integer", 11), "small": await owner.input(p, "small", "Integer", 2),
           "subject": await owner.input(p, "subject", "Text", "ship")}
    run = await owner.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"},
                         wait="true")
    assert run["status"] == "waiting"
    await owner.ok("post", f"/projects/{p}/remove", {"confirm": p}, status=(409,))
    r = await api.post(f"{reviewer.base}/drafts", json={"project": p, "kind": "workflow", "name": "No"},
                       headers=reviewer.h)
    assert r.status_code == 403
    waits = (await reviewer.ok("get", f"/runs/{run['run']}/waits"))["waits"]
    res = await reviewer.ok("post", f"/runs/{run['run']}/replies", {"wait": waits[0]["wait"], "value": True,
                                                                   "requestId": "ok"})
    assert res["status"] == "completed"
    r = await api.get(f"{S}/stores/author-a/projects", headers={"x-studio-token": "not-a-token"})
    assert r.status_code == 401


async def test_restart_resumes_a_waiting_run(running_app, settings):
    first = await running_app()
    await init(first.api)
    h = Http(first.api)
    p = (await h.ok("post", "/projects", {"name": "Restart", "requestId": "p1"}))["project"]
    a = await h.take_agent(p)
    w = await h.component(p, "workflow", "Review", approval_graph(a["revision"]))
    ins = {"count": await h.input(p, "count", "Integer", 11), "small": await h.input(p, "small", "Integer", 2),
           "subject": await h.input(p, "subject", "Text", "later")}
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"},
                     wait="true")
    await first.stop()
    from backend.app.studio import host as hostmod
    hostmod.forget(store.store_path("author-a", settings.state_dir))
    second = await running_app()
    h2 = Http(second.api)
    waits = (await h2.ok("get", f"/runs/{run['run']}/waits"))["waits"]
    res = await h2.ok("post", f"/runs/{run['run']}/replies", {"wait": waits[0]["wait"], "value": False,
                                                             "requestId": "no"})
    assert res["status"] == "completed"
    assert (await h2.ok("get", f"/runs/{run['run']}"))["outputs"]["outputs"] == {"left": 9, "taken": 2}


async def test_the_canvas_source_palette_check_definition_and_invocations(api):
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Canvas", "requestId": "p1"}))["project"]
    a = await h.take_agent(p)
    pal = await h.ok("get", f"/projects/{p}/palette")
    names = {x["name"]: x for x in pal["handlers"]}
    assert pal["release"] == "studio@1" and pal["source"] == "studio:author-a"
    assert f"agent.{a['revision']}" in names and names[f"agent.{a['revision']}"]["kind"] == "agent"
    assert {x["name"] for x in names[f"agent.{a['revision']}"]["inputs"]} == {"remaining", "width"}
    assert any(x["kind"] == "end" for x in pal["handlers"]) and "Integer" in pal["types"]
    bad = await h.ok("post", f"/projects/{p}/check", {"kind": "workflow", "body": {"schemaVersion": 4, "nodes": {}}})
    assert bad["valid"] is False and bad["diagnostics"]
    body = s1_graph(a["revision"])
    good = await h.ok("post", f"/projects/{p}/check", {"kind": "workflow", "body": body})
    assert good["valid"] is True, good
    w = await h.component(p, "workflow", "Flat", body)
    view = await h.ok("get", f"/definitions/{w['definition']}")
    assert view["number"] == 1 and view["body"] == body
    assert view["draft"]["baseRevision"] == w["revision"] and view["draft"]["body"] == body
    assert (await h.ok("get", f"/definitions/{w['definition']}", revision=1))["revision"] == w["revision"]
    r = await api.get(f"{h.base}/definitions/{w['definition']}", params={"revision": 2})
    assert r.status_code == 404
    ins = {"count": await h.input(p, "count", "Integer", 11), "small": await h.input(p, "small", "Integer", 2),
           "large": await h.input(p, "large", "Integer", 4)}
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"},
                     wait="true")
    tree = await h.ok("get", f"/runs/{run['run']}/invocations")
    assert tree["tree"]["workflow"] == {"id": w["definition"], "revision": 1}
    # a frozen workflow with an interface is offered to the project's other graphs as a call stencil
    calls = (await h.ok("get", f"/projects/{p}/palette"))["calls"]
    flat = next(c for c in calls if c["id"] == w["definition"])
    assert flat["revision"] == 1 and flat["title"] == "Flat" and flat["returns"] == ["completed"]
    assert {x["name"] for x in flat["inputs"]} == {"count", "small", "large"}
    assert {x["name"] for x in flat["outputs"]} == {"left", "taken"}


async def test_a_status_read_during_init_waits_for_the_whole_store(api, monkeypatch):
    """Regression: the store list read while a store was being initialized reported it unusable ("missing migration
    ledger"), and the UI kept that answer. A status now waits for init / reset to finish."""
    from backend.app.studio import routes

    seen = {}
    real = store.seed

    def seed(path):
        seen["locked"] = routes._CREATING.locked()  # the half-made file exists here
        return real(path)

    monkeypatch.setattr(store, "seed", seed)
    st = await init(api, "fresh")
    assert seen["locked"] is True and st["ready"] is True
    listed = {s["name"]: s for s in (await api.get(f"{S}/stores")).json()["stores"]}
    assert listed["fresh"]["ready"] is True and "problem" not in listed["fresh"]


async def test_requests_check_a_large_store_once_until_its_file_changes(api, settings, monkeypatch):
    """Regression: every request re-ran the whole store check (quick_check, foreign_key_check, the probe join) under
    the process-wide creation lock, so each status read of a large store scanned it, and later every commit of a run
    did. The scan runs once per open (and for another or a shrunk file); a commit since the last request reruns only
    the fixed-cost part, so status reads during a run never scan, and a tampered or replaced store is still refused
    on the next request."""
    import shutil
    import sqlite3

    await init(api)
    other = await init(api, "author-b")
    folder = settings.state_dir / "agent-studio"
    path = folder / "author-a.sqlite3"
    with sqlite3.connect(path) as db:  # about 16 MB of rows a full check reads
        db.executemany("INSERT INTO blob(digest,size,bytes) VALUES(?,?,?)",
                       [(f"{i:064x}", 4096, bytes([i % 251]) * 4096) for i in range(4000)])
    fixed, scans = [], []
    real_fixed, real_scan = store.check_fixed, store.check_scan
    monkeypatch.setattr(store, "check_fixed", lambda db, *a, **k: fixed.append(1) or real_fixed(db, *a, **k))
    monkeypatch.setattr(store, "check_scan", lambda db, *a, **k: scans.append(1) or real_scan(db, *a, **k))
    h = Http(api)
    first = await h.ok("get", "")
    # init scanned the store it made; rows written since then are a commit, so the fixed-cost part alone runs
    assert first["ready"] and scans == [] and fixed == [1] and "path" not in first
    for _ in range(20):
        assert (await h.ok("get", ""))["ready"]
        await h.ok("get", "/projects")
    listed = {s["name"]: s for s in (await api.get(f"{S}/stores")).json()["stores"]}
    assert fixed == [1] and listed["author-a"]["ready"] and not any("path" in s for s in listed.values())
    store.forget_validated(path)  # as after a restart: the first open reads the whole file, once
    for _ in range(3):
        assert (await h.ok("get", ""))["ready"]
    assert scans == [1] and fixed == [1, 1]
    scans.clear()
    # during a run (commits between requests, the run's own and another process's) no request scans the store
    p = (await h.ok("post", "/projects", {"name": "Loop", "requestId": "p1"}))["project"]
    a = await h.take_agent(p)
    w = await h.component(p, "workflow", "Loop", loop_graph(leaf(a["revision"])))
    ins = {"count": await h.input(p, "count", "Integer", 11), "small": await h.input(p, "small", "Integer", 2)}
    before = len(fixed)
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    for i in range(200):
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO blob(digest,size,bytes) VALUES(?,0,x'')", (f"{10**6 + i:064x}",))
        assert (await h.ok("get", ""))["ready"]
        if (await h.ok("get", f"/runs/{run['run']}"))["status"] == "completed":
            break
        await asyncio.sleep(0.02)
    assert (await h.ok("get", f"/runs/{run['run']}"))["status"] == "completed"
    assert scans == [] and len(fixed) > before + 1  # every commit was seen, by the fixed-cost check only
    # another store's file put in its place is refused on the next request (another inode: a full check)
    for name in ("author-a", "author-b"):
        with sqlite3.connect(folder / f"{name}.sqlite3") as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copyfile(folder / "author-b.sqlite3", folder / "copy.tmp")
    (folder / "copy.tmp").replace(path)
    r = await api.get(f"{S}/stores/author-a/projects")
    assert r.status_code == 409 and "store changed" in r.json()["error"]["message"]
    # and so is a change made behind the server's back, by the fixed-cost check alone
    b = Http(api, "author-b")
    assert (await b.ok("get", ""))["store"] == other["store"]
    n, s = len(fixed), len(scans)
    with sqlite3.connect(folder / "author-b.sqlite3") as db:
        db.execute("UPDATE component_pin SET digest='tampered'")
    r = await api.get(f"{S}/stores/author-b/projects")
    assert r.status_code == 409 and r.json()["error"]["code"] == "store_unusable"
    assert len(fixed) == n + 1 and len(scans) == s
    assert (await b.ok("get", ""))["ready"] is False and len(fixed) == n + 1  # a failed file is not checked again


async def test_async_paths_do_no_store_work_on_the_event_loop(running_app, settings, tmp_path, monkeypatch):
    """Regression: async Studio code (the answer resolution and tick of the Interaction Panel, debugger commands, the
    wait tick, the provider call, the isolated sink, startup recovery) read and wrote the store on the event loop, so
    one slow store stalled every request. Every store read or write made directly by a Studio coroutine now runs in
    a worker thread; this drives the routes that reach them and records any that does not."""
    import inspect
    import sys
    from pathlib import Path

    import test_studio_debugger
    import test_studio_first_run
    import test_studio_intake
    from backend.app.db import Database
    from backend.app.studio import host as hostmod
    from backend.app.studio import runs, service

    on_loop, STUDIO = [], Path(service.__file__).parent

    def watch(cls, name):
        real = getattr(cls, name)

        def wrapped(*a, **k):
            f = sys._getframe(1)
            while f is not None and not f.f_code.co_flags & inspect.CO_COROUTINE:
                f = f.f_back
            if f is not None and Path(f.f_code.co_filename).parent == STUDIO:  # not the engine's, nor a task impl's
                on_loop.append(f"{cls.__name__}.{name} in {f.f_code.co_name} ({sys._getframe(1).f_code.co_name})")
            return real(*a, **k)
        monkeypatch.setattr(cls, name, wrapped)
    for cls, names in ((service.Session, ("read", "write", "reading")), (Database, ("read", "write", "session"))):
        for name in names:
            if hasattr(cls, name):
                watch(cls, name)
    api = (await running_app()).api

    async def fresh():  # each scenario starts from a new author-a store
        r = await api.post(f"{S}/stores/author-a/reset", json={"confirm": "author-a"})
        assert r.status_code in (200, 404), r.text
    for scenario in (test_author_and_run_through_the_api, test_a_background_launch_runs_to_completion,
                     test_studio_intake.test_the_interaction_routes_send_ask_answer_and_read_the_transcript):
        await fresh()
        await scenario(api)
    await fresh()
    await test_principals_the_reviewer_approves_but_cannot_author(api, settings)
    await test_studio_debugger.test_debugger_routes_step_inspect_compare_and_return_to_draft(running_app)
    await test_studio_first_run.test_the_first_run_record_passes_against_an_in_process_server(api, settings, tmp_path)
    for h in hostmod.open_hosts():
        await runs.tick(h)
    assert sorted(set(on_loop)) == [], "\n".join(sorted(set(on_loop)))


async def test_the_token_file_is_created_0600_once_its_principals_commit(settings, monkeypatch):
    """Regression: the principals' token file was written inside the store transaction that created them, with the
    process umask and a later chmod: readable by others for a moment, and kept by an init that then rolled back."""
    import os
    import sqlite3

    from backend.app.studio import service

    modes, real_open, real_write = [], os.open, service.write_tokens

    def spy(p, flags, mode=0o777, *a, **k):
        if ".principals.json" in str(p):
            modes.append(mode)
        return real_open(p, flags, mode, *a, **k)

    def write(p, tokens):
        with sqlite3.connect(p) as db:  # another connection already sees the committed digests
            got = dict(db.execute("SELECT principal_id, token_digest FROM principal").fetchall())
        assert got == {pid: service.token_digest(tok) for pid, tok in tokens.items()}
        return real_write(p, tokens)

    monkeypatch.setattr(os, "open", spy)
    monkeypatch.setattr(service, "write_tokens", write)
    folder = settings.state_dir / "agent-studio"
    old = os.umask(0)
    try:
        path = folder / "tokens.sqlite3"
        store.initialize(path)
        f = service.tokens_file(path)
        assert modes == [0o600] and f.stat().st_mode & 0o777 == 0o600
        kept = json.loads(f.read_text())
        store.initialize(path)  # an initialized store keeps its tokens
        assert json.loads(f.read_text()) == kept
        f.unlink()  # a lost token file: init issues new tokens (only their digests are stored)
        store.initialize(path)
        fresh = json.loads(f.read_text())
        assert set(fresh) == set(kept) and fresh != kept and f.stat().st_mode & 0o777 == 0o600
        with service.Session(path).reading() as db:
            assert service.principal_for_token(db, fresh[service.REVIEWER]) == service.REVIEWER
        # an init that fails after creating the principals leaves no token file
        monkeypatch.setattr(service, "install_catalog", lambda *a: (_ for _ in ()).throw(RuntimeError("stop")))
        broken = folder / "broken.sqlite3"
        try:
            store.initialize(broken)
        except RuntimeError:
            pass
        assert not service.tokens_file(broken).exists()
    finally:
        os.umask(old)


def test_importing_the_store_module_loads_no_settings(tmp_path):
    """Regression: importing `studio.store` resolved its default store, loading WAW's settings at import time."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    bad = tmp_path / "bad.toml"
    bad.write_text("this is [not toml")
    env = dict(os.environ, WAW_CONFIG=str(bad), STUDIO_DB="", WAW_STUDIO_STORE="")
    code = ("import backend.app.studio.store as s\n"
            "try:\n    s.default_db()\nexcept Exception as e:\n    print('lazy', type(e).__name__)\n")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                         cwd=Path(store.__file__).parents[3])
    assert out.returncode == 0 and out.stdout.startswith("lazy"), out.stderr


async def test_check_diagnoses_a_skill_file_set_without_storing_it(api, settings):
    """Regression: the editor's Validate refused a Skill written as a file set ({root, files}), the form a draft
    accepts; it is now diagnosed as the tree it makes, and nothing is stored."""
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Skills", "requestId": "p1"}))["project"]
    db = settings.state_dir / "agent-studio" / "author-a.sqlite3"
    blobs = lambda: store_blobs(db)  # noqa: E731
    before = blobs()
    ok = await h.ok("post", f"/projects/{p}/check", {"kind": "skill", "body": {
        "root": "take-width", "files": {"SKILL.md": {"text": TAKE_SKILL}}}})
    assert ok["valid"] is True, ok
    bad = await h.ok("post", f"/projects/{p}/check", {"kind": "skill", "body": {
        "root": "take-width", "files": {"../x": {"text": "no"}}}})
    assert bad["valid"] is False and bad["diagnostics"]
    assert blobs() == before


def store_blobs(path):
    import sqlite3
    with sqlite3.connect(path) as db:
        return db.execute("SELECT count(*) FROM blob").fetchone()[0]


async def test_packs_and_a_project_source_collection_through_the_routes(api):
    await init(api)
    h = Http(api)
    got = await h.ok("get", "/packs")
    assert [p["pack"] for p in got["packs"]] == ["core"] and "wiki" in got["available"]
    before = (await h.ok("get", ""))["catalogSha256"]
    await h.ok("post", "/packs", {"packs": ["wiki"]})
    assert [p["pack"] for p in (await h.ok("get", "/packs"))["packs"]] == ["core", "wiki"]
    assert (await h.ok("get", ""))["catalogSha256"] != before
    assert (await h.ok("post", "/packs", {"packs": ["nope"]}, status=(404,)))["error"]["code"]
    p = (await h.ok("post", "/projects", {"name": "Blank", "requestId": "p1"}))["project"]
    row = {"path": "docs/a", "revision": 1, "scope": "R1", "text": "alpha", "label": "E1"}
    await h.ok("post", f"/projects/{p}/sources", {"rows": [row], "requestId": "s1"})
    await h.ok("post", f"/projects/{p}/sources", {"rows": [dict(row, revision=2, text="beta")], "requestId": "s2"})
    docs = (await h.ok("get", f"/projects/{p}/sources"))["sources"]
    assert [(d["revision"], d["current"], d["label"]) for d in docs] == [(1, False, "E1"), (2, True, "E1")]
    # a revision is immutable: the same (path, revision) with other text conflicts
    await h.ok("post", f"/projects/{p}/sources", {"rows": [dict(row, text="other")], "requestId": "s3"}, status=(409,))
    assert (await h.ok("get", f"/projects/{p}/sources"))["sources"] == docs
