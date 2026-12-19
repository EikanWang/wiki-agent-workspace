"""AI Radar · People: the owner's private monitoring of people — validation, the owner-only routes, fetching a GitHub
profile (the app's gh), a feed and a page (its first fetch a baseline), items kept apart from the radar's, never in
the radar's lists or digests unless the person is included, private discussions, and left out of the backup."""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import sqlite3
import tarfile

from backend.app.models import LoginSession
from backend.app.radar import people as pp
from backend.app.radar import settings as st

NOW = dt.datetime.now(dt.timezone.utc)


def ago(days: float) -> str:
    return (NOW - dt.timedelta(days=days)).isoformat()


def rss(items) -> str:
    body = "".join(f"<item><title>{t}</title><link>{u}</link><guid>{u}</guid><pubDate>{(NOW - dt.timedelta(days=d)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
                   f"<description>{s}</description></item>" for t, u, d, s in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>{body}</channel></rss>'


class Web:
    def __init__(self):
        self.pages: dict[str, object] = {}

    def __call__(self, url):
        for k, v in self.pages.items():
            if url.startswith(k):
                return v
        return RuntimeError(f"{url}: HTTP 404")


def gh_user():
    return {"login": "ada", "url": "https://github.com/ada",
            "repositories": {"nodes": [
                {"nameWithOwner": "ada/engine", "url": "https://github.com/ada/engine", "description": "An analytical engine", "createdAt": ago(2),
                 "stargazerCount": 12, "isFork": False, "primaryLanguage": {"name": "Rust"}},
                {"nameWithOwner": "ada/fork", "url": "https://github.com/ada/fork", "createdAt": ago(1), "isFork": True},
                {"nameWithOwner": "ada/old", "url": "https://github.com/ada/old", "createdAt": ago(90), "isFork": False}]},
            "pushed": {"nodes": [{"nameWithOwner": "ada/tool", "releases": {"nodes": [
                {"name": "Tool 1.0", "tagName": "v1.0", "url": "https://github.com/ada/tool/releases/v1.0", "publishedAt": ago(1), "isDraft": False,
                 "isPrerelease": False, "description": "First release"},
                {"tagName": "v0.9", "url": "https://github.com/ada/tool/releases/v0.9", "publishedAt": ago(1), "isDraft": True}]}}]},
            "pullRequests": {"nodes": [
                {"title": "Faster loops", "url": "https://github.com/big/proj/pull/7", "createdAt": ago(3), "state": "OPEN", "body": "Loops",
                 "repository": {"nameWithOwner": "big/proj", "isPrivate": False}},
                {"title": "Secret work", "url": "https://github.com/corp/secret/pull/1", "createdAt": ago(1), "state": "OPEN",
                 "repository": {"nameWithOwner": "corp/secret", "isPrivate": True}}]},
            "issues": {"nodes": [{"title": "A crash", "url": "https://github.com/big/proj/issues/8", "createdAt": ago(4), "state": "CLOSED",
                                  "repository": {"nameWithOwner": "big/proj", "isPrivate": False}}]},
            "starredRepositories": {"edges": [{"starredAt": ago(1), "node": {"nameWithOwner": "neat/lib", "url": "https://github.com/neat/lib",
                                                                              "stargazerCount": 900, "isPrivate": False}}]}}


class GitHub:
    def __init__(self):
        self.calls: list[dict] = []

    def __call__(self, q, v):
        if "socialAccounts" in q and v["login"].lower() == "ez":  # a profile with only a website, which links the rest
            return {"user": {"login": "ez", "name": "Edward Z", "bio": None, "company": None, "location": "New York", "websiteUrl": "http://ez.example",
                             "twitterUsername": None, "url": "https://github.com/ez", "socialAccounts": {"nodes": []}}}
        if "socialAccounts" in q:  # finding the person's other profiles
            if v["login"] != "ada":
                return {"user": None}
            return {"user": {"login": "ada", "name": "Ada Lovelace", "bio": "Engines.", "company": "@engines", "location": "London",
                             "websiteUrl": "ada.example", "twitterUsername": "ada_l", "url": "https://github.com/ada",
                             "socialAccounts": {"nodes": [
                                 {"provider": "TWITTER", "url": "https://twitter.com/ada_l"},
                                 {"provider": "BLUESKY", "url": "https://bsky.app/profile/ada.bsky.social"},
                                 {"provider": "LINKEDIN", "url": "https://www.linkedin.com/in/ada-l/"},
                                 {"provider": "GENERIC", "url": "https://github.com/ada"}]}}}
        if "user(login:" in q:
            self.calls.append(v)
            return {"user": gh_user() if v["login"] == "ada" else None}
        return {}


class Model:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def __call__(self, task, prompt, as_json):
        self.calls.append((task, prompt))
        if task in ("AI Radar terms", "AI Radar check"):
            return json.dumps({"terms": [], "results": []})
        return "# AI Radar — today\n\nIn short: little.\n\n```json\n{\"topics\": [], \"top\": []}\n```"


def as_login(h, identity):
    with h.ctx.db.write() as s:
        for row in s.query(LoginSession).all():
            row.identity = identity


async def make(running_app, tmp_path):
    h = await running_app()
    web, gh, model = Web(), GitHub(), Model()
    h.ctx.extra.update(radar_http=web, gh_graphql=gh, insights_llm=model, gh_owner=lambda: "Ada-Owner")
    srcs = [{**s, "enabled": False} for s in st.load(h.ctx)["sources"]]
    srcs.append({"id": "lab", "name": "The Lab", "type": "rss", "kind": "blog", "url": "https://lab.example/feed.xml"})
    st.save(h.ctx, {"data_dir": str(tmp_path / "radar"), "sources": srcs})
    web.pages["https://lab.example/feed.xml"] = rss([("Lab news", "https://lab.example/p/1", 0.5, "News.")])
    web.pages["https://rsshub.example/twitter/user/ada"] = rss([("Ada on engines", "https://x.com/ada/status/1", 0.2, "Engines are neat."),
                                                               ("An old tweet", "https://x.com/ada/status/0", 60, "Old.")])
    web.pages["https://ada.example/posts"] = '<a href="/posts/first"><h3>First post</h3></a>'
    return h, web, gh, model


async def settle(api):
    for _ in range(400):
        r = (await api.get("/api/v1/radar/people")).json()
        if not r["running"]:
            return r
        await asyncio.sleep(0.05)
    raise AssertionError("the fetch did not end")


async def wait(api, jid):
    for _ in range(400):
        j = (await api.get(f"/api/v1/radar/jobs/{jid}")).json()
        if j["status"] != "running":
            return j
        await asyncio.sleep(0.05)
    raise AssertionError("the job did not end")


ADA = {"name": "Ada Lovelace", "note": "engines", "profiles": [
    {"kind": "github", "handle": "@ada"},
    {"kind": "x", "handle": "ada", "feed": "https://rsshub.example/twitter/user/ada"},
    {"kind": "blog", "page": "https://ada.example/posts", "pattern": "/posts/"},
    {"kind": "linkedin", "url": "https://www.linkedin.com/in/ada"}]}


async def test_people_are_the_owners_only_and_validated(running_app, tmp_path):
    h, *_ = await make(running_app, tmp_path)
    api = h.api
    # the token login, another GitHub account: refused, and told nothing
    for who in ("token", "github:someone-else"):
        as_login(h, who)
        r = await api.get("/api/v1/radar/people")
        assert r.status_code == 403 and r.json()["error"]["code"] == "NOT_GITHUB_OWNER", who
        assert (await api.post("/api/v1/radar/people", json=ADA)).status_code == 403
        assert (await api.post("/api/v1/radar/people/fetch", json={})).status_code == 403
    as_login(h, "github:ada-owner")  # (the login compared case-insensitively)
    assert (await api.get("/api/v1/radar/people")).json() == {"people": [], "running": False, "fetching": None, "unread": 0}
    for bad in ({"name": "  "}, {"name": "X", "profiles": [{"kind": "github", "handle": "not a login!"}]},
                {"name": "X", "profiles": [{"kind": "x", "feed": "ftp://feeds.example/x"}]},
                {"name": "X", "profiles": [{"kind": "myspace", "handle": "x"}]},
                {"name": "X", "profiles": [{"kind": "facebook"}]}):
        r = await api.post("/api/v1/radar/people", json=bad)
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_PERSON", bad
    r = await api.post("/api/v1/radar/people", json={"name": "X", "profiles": [{"kind": "blog", "url": f"https://b.example/{i}"} for i in range(21)]})
    assert r.status_code in (400, 422)
    r = await api.post("/api/v1/radar/people", json=ADA)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["id"].startswith("ada-lovelace-") and p["include_in_digest"] is False and p["enabled"] is True
    gh = p["profiles"][0]
    assert gh["handle"] == "ada" and gh["url"] == "https://github.com/ada"
    # the profile's address pasted instead of the login: the login is taken from it
    for typed in ("https://github.com/ezyang", "github.com/ezyang/", "https://www.github.com/ezyang?tab=repositories", "@ezyang"):
        r = await api.post("/api/v1/radar/people", json={"name": "Edward", "profiles": [{"kind": "github", "handle": typed}]})
        assert r.status_code == 201, (typed, r.text)
        g = r.json()["profiles"][0]
        assert g["handle"] == "ezyang" and g["url"] == "https://github.com/ezyang", typed
        assert (await api.delete(f"/api/v1/radar/people/{r.json()['id']}")).status_code in (200, 204)
    r = await api.post("/api/v1/radar/people", json={"name": "X", "profiles": [{"kind": "github", "handle": "https://github.com/ezyang/pytorch"}]})
    assert r.status_code == 400 and "not a GitHub login" in r.json()["error"]["message"]
    assert [x["kind"] for x in p["profiles"]] == ["github", "x", "blog", "linkedin"] and p["profiles"][2]["pattern"] == "/posts/"
    # the people are not in the radar's settings (every login reads those)
    assert "Ada" not in json.dumps((await api.get("/api/v1/radar/settings")).json())
    r = await api.put(f"/api/v1/radar/people/{p['id']}", json={**ADA, "name": "Ada King", "include_in_digest": True, "profiles": ADA["profiles"][:1]})
    assert r.status_code == 200 and r.json()["name"] == "Ada King" and r.json()["include_in_digest"] and len(r.json()["profiles"]) == 1
    assert (await api.put("/api/v1/radar/people/nope", json=ADA)).status_code == 404
    assert (await api.delete(f"/api/v1/radar/people/{p['id']}")).status_code == 200
    assert (await api.get("/api/v1/radar/people")).json()["people"] == []
    # without gh: unavailable to anyone
    h.ctx.extra["gh_owner"] = lambda: ""
    assert (await api.get("/api/v1/radar/people")).status_code == 503


async def test_fetching_people_privacy_digests_discussions_and_the_backup(running_app, tmp_path):
    from backend.app.models import Document, Job

    h, web, gh, model = await make(running_app, tmp_path)
    api = h.api
    as_login(h, "github:Ada-Owner")
    p = (await api.post("/api/v1/radar/people", json=ADA)).json()
    pid = p["id"]
    assert (await api.post("/api/v1/radar/people/fetch", json={"id": pid})).status_code == 202
    ov = await settle(api)
    assert gh.calls == [{"login": "ada"}]
    its = (await api.get(f"/api/v1/radar/people/{pid}/items")).json()["items"]
    titles = [x["title"] for x in its]
    # GitHub: a new repository (not a fork, not an old one), a release (not a draft), a public PR (not a private one),
    # an issue, a star; the feed's recent post (not the old one); the page's first fetch: its links are the baseline
    assert sorted(titles) == sorted(["New repository ada/engine", "ada/tool v1.0 — Tool 1.0", "Faster loops (big/proj)", "A crash (big/proj)",
                                     "Starred neat/lib", "Ada on engines"]), titles
    assert all(x["kind"] == "person" and x["authors"] == ["Ada Lovelace"] and x["extra"]["person"] == pid for x in its)
    assert its == sorted(its, key=lambda x: x["published"], reverse=True)  # newest first
    tweet = next(x for x in its if x["title"] == "Ada on engines")
    assert tweet["tags"] == ["X"] and tweet["extra"]["network"] == "x" and tweet["url"] == "https://x.com/ada/status/1"
    person = ov["people"][0]
    assert person["items"] == 6 and person["unread"] == 6 and ov["unread"] == 6
    state = {x["kind"]: x["state"] for x in person["profiles"]}
    assert state["github"]["new"] == 5 and state["x"]["new"] == 1 and state["blog"]["new"] == 0 and state["blog"]["total"] == 1
    assert all(state[k]["error"] is None for k in ("github", "x", "blog"))
    assert "HTTP 404" in state["linkedin"]["error"]  # (no feed: its public page is read, and the fake web has none)
    # kept apart, outside the radar's data folder (where the radar chat's agent works) and the snapshots
    f = h.ctx.settings.state_dir / "radar-people" / f"{pid}.json"
    assert f.is_file() and oct(f.stat().st_mode & 0o777) == "0o600"
    assert "Ada" not in "".join(x.read_text() for x in (tmp_path / "radar").rglob("*.json"))

    # the next fetch: what is new on the page and in the feed; an error is kept with its profile
    web.pages["https://ada.example/posts"] = '<a href="/posts/first"><h3>First post</h3></a><a href="/posts/second"><h3>Second post</h3></a>'
    web.pages["https://rsshub.example/twitter/user/ada"] = RuntimeError("https://rsshub.example/twitter/user/ada: HTTP 503")
    await api.post("/api/v1/radar/people/fetch", json={})
    ov = await settle(api)
    state = {x["kind"]: x["state"] for x in ov["people"][0]["profiles"]}
    assert state["blog"]["new"] == 1 and "HTTP 503" in state["x"]["error"] and state["github"]["new"] == 0
    its = (await api.get(f"/api/v1/radar/people/{pid}/items")).json()["items"]
    assert len(its) == 7 and any(x["title"] == "Second post" for x in its)

    # marks: star / read
    assert (await api.put(f"/api/v1/radar/people/{pid}/marks", json={"ids": [tweet["id"]], "star": True, "read": True})).json() == {"changed": 1}
    assert (await api.put(f"/api/v1/radar/people/{pid}/marks", json={"ids": ["nope"], "read": True})).status_code == 404
    its = {x["id"]: x for x in (await api.get(f"/api/v1/radar/people/{pid}/items")).json()["items"]}
    assert its[tweet["id"]]["star"] and its[tweet["id"]]["read"]
    assert (await api.get("/api/v1/radar/people")).json()["people"][0]["unread"] == 6

    # Fetch & digest: the people are fetched with the sources, but are in no list, count or digest of the radar
    web.pages["https://rsshub.example/twitter/user/ada"] = rss([("Ada on engines", "https://x.com/ada/status/1", 0.2, "Engines are neat."),
                                                               ("Ada again", "https://x.com/ada/status/2", 0.1, "More.")])
    day = (await api.get("/api/v1/radar/overview")).json()["today"]
    j = await wait(api, (await api.post("/api/v1/radar/run", json={"fetch": True, "daily": day})).json()["id"])
    assert j["status"] == "done", j
    assert "Ada again" in [x["title"] for x in (await api.get(f"/api/v1/radar/people/{pid}/items")).json()["items"]]
    assert "Ada" not in json.dumps(j)
    prompt = next(pr for t, pr in reversed(model.calls) if t == "AI Radar daily digest")
    assert "Lab news" in prompt and "Ada" not in prompt and "engine" not in prompt
    for who in ("github:Ada-Owner", "token"):
        as_login(h, who)
        assert [x["title"] for x in (await api.get("/api/v1/radar/items", params={"day": day})).json()["items"]] == ["Lab news"]
        ov = (await api.get("/api/v1/radar/overview")).json()
        assert ov["days"][0]["items"] == 1 and "Ada" not in json.dumps(ov) and pid not in json.dumps(ov)
        assert (await api.get("/api/v1/radar/item", params={"id": tweet["id"]})).status_code == 404
        assert (await api.put("/api/v1/radar/marks", json={"ids": [tweet["id"]], "star": True})).status_code == 404
    # included in the digests (an explicit choice): the day's new items go to the model
    as_login(h, "github:Ada-Owner")
    assert (await api.put(f"/api/v1/radar/people/{pid}", json={**ADA, "include_in_digest": True})).status_code == 200
    j = await wait(api, (await api.post("/api/v1/radar/run", json={"fetch": False, "daily": day})).json()["id"])
    assert j["status"] == "done", j
    prompt = next(pr for t, pr in reversed(model.calls) if t == "AI Radar daily digest")
    assert "### People the reader follows" in prompt and "Ada again" in prompt and "(Ada Lovelace; X)" in prompt
    assert (await api.put(f"/api/v1/radar/people/{pid}", json={**ADA, "include_in_digest": False})).status_code == 200

    # a discussion of a person's item: the owner's only
    key = f"person-item:{tweet['id']}"
    d = await api.post("/api/v1/radar/discuss", json={"discussion": key})
    assert d.status_code == 201, d.text
    await api.wait_job(d.json()["job_id"])
    chat = d.json()["path"]
    assert "lovelace" not in chat.lower() and "ai-radar-private-" in chat
    with h.ctx.db.read() as s:
        prompt = s.get(Job, d.json()["job_id"]).prompt
    assert "Person: Ada Lovelace" in prompt and "https://x.com/ada/status/1" in prompt
    assert (await api.get("/api/v1/radar/discussion", params={"key": key})).json()["discussion"]["path"] == chat
    assert (await api.get(f"/api/v1/documents/open?path={chat}")).status_code == 200
    as_login(h, "token")
    assert (await api.get("/api/v1/radar/discussion", params={"key": key})).status_code == 403
    assert (await api.post("/api/v1/radar/discuss", json={"discussion": key})).status_code == 403
    assert (await api.get(f"/api/v1/documents/open?path={chat}")).status_code == 403
    assert (await api.get(f"/api/v1/documents/{d.json()['document_id']}/threads")).status_code == 403
    assert chat not in json.dumps((await api.get("/api/v1/recent")).json())
    assert (await api.get(f"/api/v1/radar/people/{pid}/items")).status_code == 403

    # what else names the person: the answer's other form, the message's inputs, a team run that answered (before teams
    # were kept out of private discussions) with its step's job, a preview, an attachment
    from backend.app.kv import kv_put
    from backend.app.models import Message, MessageRendering, Preview, Thread

    doc_id, job_id = d.json()["document_id"], d.json()["job_id"]
    with h.ctx.db.read() as s:
        thread = s.query(Thread).filter_by(document_id=doc_id).one().id
        message = s.query(Message).filter_by(thread_id=thread, role="agent").first().id
        session = s.get(Job, job_id).session_id
    with h.ctx.db.write() as s:
        s.add(MessageRendering(message_id=message, format="html", content="<p>Ada Lovelace</p>", status="completed"))
        s.add(Job(id="team-step-job", session_id=session, prompt="a team step about Ada Lovelace", status="completed"))
        s.add(Preview(id="private-preview", document_id=doc_id, job_id=job_id, base_sha256="0" * 64,
                      proposed_snapshot_ref="previews/private-preview.md", status="ready"))
    kv_put(h.ctx, f"message_inputs:{thread}:{message}", {"text": "Ada Lovelace asked"})
    kv_put(h.ctx, f"agent_system_thread:{thread}", {"system_id": "sys", "run_id": "private-run"})
    kv_put(h.ctx, "agent_system_run:private-run", {"id": "private-run", "steps": [{"job_id": "team-step-job", "output": "Ada Lovelace"}]})
    kv_put(h.ctx, "agent_system_runs", [{"id": "private-run", "title": "Ada Lovelace"}, {"id": "other-run", "title": "kept"}])
    snaps = h.ctx.settings.snapshots_dir
    (snaps / "previews").mkdir(exist_ok=True)
    (snaps / "previews" / "private-preview.md").write_text("Ada Lovelace preview")
    (snaps / "attachments" / thread).mkdir(parents=True, exist_ok=True)
    (snaps / "attachments" / thread / "note.txt").write_text("Ada Lovelace attachment")

    # the backup: no people, no state or marks, no private discussion (database rows and snapshot files)
    r = await api.get("/api/v1/export")
    assert r.status_code == 200
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tar:
        names = tar.getnames()
        files = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
    db = tmp_path / "exported.sqlite3"
    db.write_bytes(files["workspace.sqlite3"])
    assert not any(n.endswith(chat.split("/")[-1]) for n in names)
    assert any(n.startswith("snapshots/") for n in names)
    assert not [n for n, data in files.items() if b"Ada Lovelace" in data or b"x.com/ada" in data or b"rsshub.example" in data]
    assert not [n for n in names if doc_id in n or thread in n or "private-preview" in n]
    con = sqlite3.connect(db)
    keys = [k for (k,) in con.execute("SELECT key FROM kv_settings")]
    assert "radar_settings" in keys and not [k for k in keys if k.startswith(("radar_people", "chat_private:")) or chat in k or "person-item:" in k]
    assert not [k for k in keys if thread in k or k == "agent_system_run:private-run"]
    assert [x["id"] for x in json.loads(con.execute("SELECT value FROM kv_settings WHERE key = 'agent_system_runs'").fetchone()[0])] == ["other-run"]
    assert con.execute("SELECT count(*) FROM documents WHERE path = ?", (chat,)).fetchone() == (0,)
    assert con.execute("SELECT count(*) FROM messages WHERE content LIKE '%x.com/ada%'").fetchone() == (0,)
    assert con.execute("SELECT count(*) FROM jobs WHERE prompt LIKE '%Ada Lovelace%'").fetchone() == (0,)
    assert con.execute("SELECT count(*) FROM message_renderings").fetchone() == (0,)
    assert con.execute("SELECT count(*) FROM previews").fetchone() == (0,)
    con.close()
    with h.ctx.db.read() as s:  # (the app's own database keeps them)
        assert s.query(Document).filter_by(path=chat).one_or_none() is not None
    assert pp.load(h.ctx)[0]["id"] == pid

    # removing a person: their items, state and marks go
    as_login(h, "github:Ada-Owner")
    assert (await api.delete(f"/api/v1/radar/people/{pid}")).status_code == 200
    assert not f.exists() and pp.marks(h.ctx) == {} and pp.fetch_state(h.ctx) == {}
    assert (await api.get(f"/api/v1/radar/people/{pid}/items")).status_code == 404


async def test_a_private_discussion_is_answered_by_a_single_agent(running_app, tmp_path):
    # (a team's or a workflow's runs are kept apart from the chat, where nothing marks them private)
    from test_agent_systems import agent, design
    from test_chats import start_chat

    from backend.app.kv import kv_get, kv_put

    h, *_ = await make(running_app, tmp_path)
    api = h.api
    as_login(h, "github:Ada-Owner")
    pid = (await api.post("/api/v1/radar/people", json={"name": "Ada Lovelace", "profiles": [{"kind": "github", "handle": "ada"}]})).json()["id"]
    key = f"person-summary:{pid}"
    team = await design(api, {"name": "Chat team", "entry": "lead", "agents": [agent("lead")]})

    def refused(r):
        return r.status_code == 400 and (r.json()["error"]["code"], r.json()["error"]["message"]) == ("AGENT_SYSTEM_NOT_HERE", pp.SINGLE_AGENT)

    # a team chosen for it: refused before its chat is made
    assert refused(await api.post("/api/v1/radar/discuss", json={"discussion": key, "agent_config": {"system_id": team["id"]}}))
    assert (await api.get("/api/v1/radar/discussion", params={"key": key})).json()["discussion"] is None
    # the Wiki chats' team (the preferences) answers a chat, not the private discussion
    r = await api.put("/api/v1/agent-preferences", json={"feature": "chat", "scope": "feature", "config": {"system_id": team["id"]}})
    assert r.status_code == 200, r.text
    _, plain = await start_chat(api, "Team chat")
    r = await api.post(f"/api/v1/documents/{plain['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": plain["sha256"], "question": "Hello"})
    assert any(e["type"] == "agent_system" for e in await api.wait_job(r.json()["job_id"]))
    d = await api.post("/api/v1/radar/discuss", json={"discussion": key})
    assert d.status_code == 201, d.text
    events = await api.wait_job(d.json()["job_id"])
    assert events[-1]["type"] == "completed" and not [e for e in events if e["type"] == "agent_system"]
    thread = d.json()["thread_id"]
    assert kv_get(h.ctx, f"agent_system_thread:{thread}", None) is None
    # in it: a new discussion or a message with a team or a Studio workflow is refused; a message goes on with an agent
    doc = (await api.get("/api/v1/documents/open", params={"path": d.json()["path"]})).json()
    for choice in (team["id"], "studio:main:wf1"):
        assert refused(await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
            "whole_document": True, "version_sha256": doc["sha256"], "question": "Hello", "model_choice": {"agent_system": choice}})), choice
        assert refused(await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Go on", "model_choice": {"agent_system": choice}})), choice
    assert refused(await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Go on", "agent_config": {"system_id": team["id"]}}))
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Go on"})
    assert r.status_code == 201, r.text
    assert not [e for e in await api.wait_job(r.json()["job_id"]) if e["type"] == "agent_system"]
    # (the same choices in the other chat: not refused as private)
    r = await api.post(f"/api/v1/documents/{plain['document_id']}/threads", json={
        "whole_document": True, "version_sha256": plain["sha256"], "question": "Hi", "model_choice": {"agent_system": "studio:main:wf1"}})
    assert r.status_code != 201 and r.json()["error"]["message"] != pp.SINGLE_AGENT
    # a private discussion a team answered before teams were kept out: its team is not taken on, a cleared one is
    kv_put(h.ctx, f"agent_system_thread:{thread}", {"system_id": team["id"], "run_id": "old-run"})
    assert refused(await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Go on"}))
    r = await api.post(f"/api/v1/threads/{thread}/messages", json={"text": "Go on", "agent_config": {"system_id": ""}})
    assert r.status_code == 201, r.text
    assert not [e for e in await api.wait_job(r.json()["job_id"]) if e["type"] == "agent_system"]


async def test_a_private_discussion_started_while_the_backup_is_made_fails_it(running_app, tmp_path, monkeypatch, caplog):
    """The database is copied first: a private discussion started after that is not in the copy, which so cannot leave
    its files out of the archive. They are found once the archive is made, and the download fails; the next one has
    none of them."""
    import threading

    from backend.app import backup

    h, *_ = await make(running_app, tmp_path)
    api = h.api
    as_login(h, "github:Ada-Owner")
    pid = (await api.post("/api/v1/radar/people", json={"name": "Ada Lovelace", "profiles": [{"kind": "github", "handle": "ada"}]})).json()["id"]
    copied, go_on, real = threading.Event(), threading.Event(), backup._workspace_copy

    def copy(*args):
        out = real(*args)
        copied.set()
        go_on.wait(30)
        return out

    monkeypatch.setattr(backup, "_workspace_copy", copy)
    with caplog.at_level("WARNING", logger="waw"):
        export = asyncio.create_task(api.get("/api/v1/export"))
        try:
            assert await asyncio.to_thread(copied.wait, 30)
            d = await api.post("/api/v1/radar/discuss", json={"discussion": f"person-summary:{pid}"})
            assert d.status_code == 201, d.text
            await api.wait_job(d.json()["job_id"])
        finally:
            go_on.set()
        r = await export
    assert r.status_code == 409, (r.status_code, r.headers.get("content-type"))
    err = r.json()["error"]
    assert (err["code"], err["retryable"]) == ("BACKUP_CHANGED", True) and "download it again" in err["message"]
    assert [x.getMessage() for x in caplog.records if "BACKUP_CHANGED" in x.getMessage()] == [f"Download backup failed: {err['message']} (BACKUP_CHANGED)"]
    assert not list(h.ctx.settings.state_dir.glob("export-*"))
    doc_id = d.json()["document_id"]
    assert (h.ctx.settings.snapshots_dir / doc_id).is_dir()  # (what the failed archive had)

    monkeypatch.setattr(backup, "_workspace_copy", real)
    r = await api.get("/api/v1/export")
    assert r.status_code == 200, r.text
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tar:
        names = tar.getnames()
    assert "snapshots" in names and not [n for n in names if doc_id in n or "ai-radar-private-" in n]


async def test_a_missing_github_user_is_a_profile_error(running_app, tmp_path):
    h, *_ = await make(running_app, tmp_path)
    as_login(h, "github:ada-owner")
    p = (await h.api.post("/api/v1/radar/people", json={"name": "Nobody", "profiles": [{"kind": "github", "handle": "nobody"}]})).json()
    out = await pp.fetch_all(h.ctx, p["id"])
    assert out == {"people": 1, "new": 0, "errors": 1}
    st_ = pp.fetch_state(h.ctx)[f"{p['id']}/{p['profiles'][0]['id']}"]
    assert "no user nobody" in st_["error"] and "ok_at" not in st_


async def test_finding_a_github_users_profiles_and_a_summary_of_their_activity(running_app, tmp_path):
    h, web, *_ = await make(running_app, tmp_path)
    api = h.api
    web.pages["https://ada.example"] = ('<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml">'
                                        '<link rel="me" href="https://sigmoid.social/@ada"></head>'
                                        '<body><a rel="me noopener" href="https://www.youtube.com/channel/UCabcdefghijklmn">YouTube</a>'
                                        '<a href="https://x.com/someone-else">a friend</a></body></html>')
    as_login(h, "token")
    assert (await api.post("/api/v1/radar/people/discover", json={"login": "ada"})).status_code == 403
    as_login(h, "github:ada-owner")
    r = await api.post("/api/v1/radar/people/discover", json={"login": "https://github.com/ada"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["name"] == "Ada Lovelace" and d["bio"] == "Engines."
    by = {p["kind"]: p for p in d["profiles"]}
    assert [p["kind"] for p in d["profiles"]].count("x") == 1  # the profile's X account and the social account are one
    assert by["x"]["handle"] == "ada_l" and set(by["x"]["found"]) == {"GitHub profile", "GitHub social accounts"} and by["x"]["monitor"] == "crawl"
    assert by["bluesky"]["feed"] == "https://bsky.app/profile/ada.bsky.social/rss" and by["bluesky"]["monitor"] == "feed"
    assert by["linkedin"]["handle"] == "ada-l" and by["linkedin"]["feed"] is None
    assert by["blog"]["url"] == "https://ada.example" and by["blog"]["feed"] == "https://ada.example/feed.xml"
    assert by["mastodon"]["handle"] == "ada@sigmoid.social" and by["mastodon"]["feed"] == "https://sigmoid.social/@ada.rss"
    assert by["youtube"]["feed"] == "https://www.youtube.com/feeds/videos.xml?channel_id=UCabcdefghijklmn"
    assert 'rel="me" on ada.example' in by["youtube"]["found"]
    assert "someone-else" not in r.text  # only the links the site marks as its owner's
    assert [p["kind"] for p in d["profiles"]].count("github") == 1
    assert (await api.post("/api/v1/radar/people/discover", json={"login": "nobody"})).status_code == 404
    assert (await api.post("/api/v1/radar/people/discover", json={"login": "not a login!"})).status_code == 400
    # what was found can be saved as it is
    r = await api.post("/api/v1/radar/people", json={"name": d["name"], "profiles": d["profiles"]})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert len(r.json()["profiles"]) == len(d["profiles"])

    # a summary of their activity: a private discussion with the items of the days asked
    web.pages["https://bsky.app/profile/ada.bsky.social/rss"] = rss([("Ada on looms", "https://bsky.app/profile/ada.bsky.social/post/1", 2, "Looms."),
                                                                     ("Ada long ago", "https://bsky.app/profile/ada.bsky.social/post/0", 20, "Old.")])
    await pp.fetch_all(h.ctx, pid)
    d = await api.post("/api/v1/radar/discuss", json={"discussion": f"person-summary:{pid}", "days": 7})
    assert d.status_code == 201, d.text
    await api.wait_job(d.json()["job_id"])
    assert "ai-radar-private-" in d.json()["path"]
    from backend.app.models import Job
    with h.ctx.db.read() as s:
        prompt = s.get(Job, d.json()["job_id"]).prompt
    assert "Summarize what Ada Lovelace did and posted in the last 7 days" in prompt
    assert "Ada on looms" in prompt and "Ada long ago" not in prompt and "New repository ada/engine" in prompt
    assert "LinkedIn: ada-l https://www.linkedin.com/in/ada-l/ — monitored by reading its public page" in prompt
    # their X account (no Facebook): the agent also searches the web for its posts, marked as found by search
    assert "Also search the web for their recent posts (the last 7 days" in prompt and "X @ada_l (https://x.com/ada_l)" in prompt
    assert "Facebook" not in prompt.split("Also search the web")[1].split(":", 1)[1].split(".")[0] and "**found by search**" in prompt
    with h.ctx.db.read() as s:
        assert json.loads(s.get(Job, d.json()["job_id"]).context_json)["_web_search"] is True
    other = (await api.post("/api/v1/radar/people", json={"name": "Grace", "profiles": [{"kind": "github", "handle": "grace"},
                                                                                        {"kind": "facebook", "handle": "grace.h"}]})).json()
    assert pp.search_targets(other) == ["Facebook @grace.h (https://www.facebook.com/grace.h)"]
    _, _, q = pp.summary_material(h.ctx, other["id"], 30)
    assert "Facebook @grace.h" in q
    plain = (await api.post("/api/v1/radar/people", json={"name": "Plain", "profiles": [{"kind": "github", "handle": "plain"}]})).json()
    assert "search the web" not in pp.summary_material(h.ctx, plain["id"], 30)[2]
    # a post's discussion (not a summary) does not search
    item = (await api.get(f"/api/v1/radar/people/{pid}/items")).json()["items"][0]
    e = await api.post("/api/v1/radar/discuss", json={"discussion": f"person-item:{item['id']}"})
    await api.wait_job(e.json()["job_id"])
    with h.ctx.db.read() as s:
        assert "_web_search" not in json.loads(s.get(Job, e.json()["job_id"]).context_json)
    as_login(h, "token")
    assert (await api.post("/api/v1/radar/discuss", json={"discussion": f"person-summary:{pid}"})).status_code == 403
    assert (await api.get("/api/v1/radar/discussion", params={"key": f"person-summary:{pid}"})).status_code == 403


async def test_finding_profiles_from_the_plain_links_of_their_site_and_from_the_site_itself(running_app, tmp_path):
    h, web, *_ = await make(running_app, tmp_path)
    api = h.api
    web.pages["http://ez.example"] = ('<html><body><a href="http://blog.ez.example">Blog</a> · <a href="https://twitter.com/ez">Twitter</a> · '
                                      '<a href="https://www.facebook.com/ez">FB</a> · <a href="https://ez.tumblr.com">Tumblr</a> · '
                                      '<a href="https://github.com/ez">GitHub</a> <a href="https://github.com/ez/thesis">thesis</a> · '
                                      '<a href="http://www.linkedin.com/in/ez">LinkedIn</a> · <a href="https://plus.google.com/u/0/1/posts">G+</a> · '
                                      '<a href="http://stenowiki.ez.example/">a wiki</a> · joint work with <a href="https://twitter.com/coauthor">a friend</a> '
                                      '<a href="https://github.com/coauthor">their code</a></body></html>')
    web.pages["http://blog.ez.example"] = ('<html><head><link rel=alternate type=application/rss+xml href=https://blog.ez.example/feed.xml></head>'
                                           '<body><a href="https://twitter.com/ez">me</a></body></html>')
    as_login(h, "github:ada-owner")
    want = {("x", "ez", None), ("facebook", "ez", None), ("linkedin", "ez", None),
            ("blog", "ez", "https://ez.tumblr.com/rss"), ("blog", None, "https://blog.ez.example/feed.xml"), ("blog", None, None)}
    for start in ("ez", "http://ez.example"):  # their GitHub login, or their site (which links their GitHub)
        r = await api.post("/api/v1/radar/people/discover", json={"login": start})
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["login"] == "ez" and d["name"] == "Edward Z" and d["location"] == "New York"
        ps = d["profiles"]
        assert ps[0]["kind"] == "github" and ps[0]["handle"] == "ez"
        assert {(p["kind"], p.get("handle"), p.get("feed")) for p in ps[1:]} == want, ps
        assert "coauthor" not in r.text and "stenowiki" not in r.text and "plus.google" not in r.text  # others' profiles, other pages
        assert next(p for p in ps if p["kind"] == "x")["found"][0] == "linked from ez.example"
    r = await api.post("/api/v1/radar/people/discover", json={"login": "https://x.com/someone"})
    assert r.status_code == 200 and r.json()["login"] == "" and [p["kind"] for p in r.json()["profiles"]] == ["x"] and r.json()["notes"]
    assert (await api.post("/api/v1/radar/people/discover", json={"login": "not a site"})).status_code == 400


def ld(*posts) -> str:
    graph = [{"@type": t, "author": {"@type": "Person", "url": f"https://www.linkedin.com/in/{who}"}, "datePublished": ago(d),
              "url": f"https://www.linkedin.com/{'pulse' if t == 'Article' else 'posts'}/{who}_{n}?trk=x", **({"headline": text} if t == "Article" else {"text": text})}
             for t, who, n, d, text in posts]
    return f'<html><script type="application/ld+json">{json.dumps({"@graph": graph})}</script></html>'


def timeline(*tweets) -> str:
    entries = [{"type": "tweet", "content": {"tweet": {"id_str": i, "full_text": text, "user": {"screen_name": who},
                                                       "created_at": (NOW - dt.timedelta(days=d)).strftime("%a %b %d %H:%M:%S +0000 %Y"),
                                                       **({"retweeted_status": {}} if rt else {})}}} for i, who, d, text, rt in tweets]
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps({"props": {"pageProps": {"timeline": {"entries": entries}}}})}</script>'


async def test_profiles_without_a_feed_are_read_from_their_public_pages(running_app, tmp_path):
    h, web, *_ = await make(running_app, tmp_path)
    api = h.api
    as_login(h, "github:ada-owner")
    web.pages["https://www.linkedin.com/in/ada"] = ld(("DiscussionForumPosting", "ada", 1, 2, "On engines\nA long post."),
                                                      ("Article", "ada", 2, 5, "Notes on the engine"),
                                                      ("DiscussionForumPosting", "ada", 3, 60, "Too old"),
                                                      ("DiscussionForumPosting", "someone", 4, 1, "Someone else's post"))
    web.pages["https://syndication.twitter.com/srv/timeline-profile/screen-name/ada_l"] = timeline(
        ("11", "ada_l", 1, "A tweet", False), ("12", "ada_l", 1, "A repost", True), ("13", "other", 1, "Theirs", False))
    web.pages["https://ada.example"] = '<a href="/notes/one">Notes one</a><a href="https://elsewhere.example/x/y">elsewhere</a>'
    web.pages["https://www.facebook.com/ada"] = "<html>log in</html>"
    p = (await api.post("/api/v1/radar/people", json={"name": "Ada", "profiles": [
        {"kind": "linkedin", "url": "https://www.linkedin.com/in/ada/"}, {"kind": "x", "handle": "ada_l"},
        {"kind": "blog", "url": "https://ada.example"}, {"kind": "facebook", "handle": "ada"}]})).json()
    assert [pp.crawl_mode(x) for x in p["profiles"]] == ["linkedin", "x", "site", None]
    await pp.fetch_all(h.ctx, p["id"])
    its = (await api.get(f"/api/v1/radar/people/{p['id']}/items")).json()["items"]
    assert sorted(x["title"] for x in its) == ["A tweet", "Notes on the engine", "On engines"], its
    post = next(x for x in its if x["title"] == "On engines")
    assert post["url"] == "https://www.linkedin.com/posts/ada_1" and post["extra"]["network"] == "linkedin" and "A long post" in post["summary"]
    assert next(x for x in its if x["title"] == "A tweet")["url"] == "https://x.com/ada_l/status/11"
    state = {x["kind"]: x["state"] for x in (await api.get("/api/v1/radar/people")).json()["people"][0]["profiles"]}
    assert state["blog"]["total"] == 1 and state["blog"]["new"] == 0 and state["facebook"] == {}  # the site's first read is its baseline
    # the site's new link; X refusing for now is a profile error that says so
    web.pages["https://ada.example"] = '<a href="/notes/one">Notes one</a><a href="/notes/two">Notes two</a>'
    web.pages["https://syndication.twitter.com/srv/timeline-profile/screen-name/ada_l"] = RuntimeError("…: HTTP 429")
    await pp.fetch_all(h.ctx, p["id"])
    state = {x["kind"]: x["state"] for x in (await api.get("/api/v1/radar/people")).json()["people"][0]["profiles"]}
    assert state["blog"]["new"] == 1 and "too many requests" in state["x"]["error"]
    assert "Notes two" in [x["title"] for x in (await api.get(f"/api/v1/radar/people/{p['id']}/items")).json()["items"]]


def test_codex_searches_the_web_when_the_turn_asks_for_it(tmp_path):
    from backend.app.agents.base import TurnContext
    from backend.app.agents.codex import CodexAdapter
    from backend.app.config import ProviderConfig

    a = CodexAdapter(ProviderConfig(bin="/bin/true"))
    t = asyncio.run(a.resume_turn(TurnContext(prompt="x", workspace=tmp_path, native_session_id=None, web_search=True)))
    assert 'web_search="live"' in t.args and t.args.index('web_search="live"') < t.args.index("-")
    t = asyncio.run(a.resume_turn(TurnContext(prompt="x", workspace=tmp_path, native_session_id="s1", web_search=True)))
    assert 'web_search="live"' in t.args
    t = asyncio.run(a.resume_turn(TurnContext(prompt="x", workspace=tmp_path, native_session_id=None)))
    assert not any("web_search" in x for x in t.args)
