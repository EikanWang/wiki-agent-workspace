"""AI Radar: settings, fetching the sources (what is new once, the first fetch keeping recent things only, a page's
links as a baseline, a failing source), the daily and weekly digests with their topics, the trend of the topics, the
user's marks, discussions and radar chats."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re

from backend.app.radar import digest as dg
from backend.app.radar import reports as rp
from backend.app.radar import scheduler
from backend.app.radar import settings as st
from backend.app.radar import sources as srcs
from backend.app.radar import store

NOW = dt.datetime.now(dt.timezone.utc)


def ago(days: float) -> dt.datetime:
    return NOW - dt.timedelta(days=days)


def rss(items) -> str:
    body = "".join(f"<item><title>{t}</title><link>{u}</link><guid>{u}</guid><pubDate>{d.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
                   f"<description>&lt;p&gt;{s}&lt;/p&gt;</description></item>" for t, u, d, s in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>Lab</title>{body}</channel></rss>'


def arxiv(entries) -> str:
    body = "".join(f"<entry><id>http://arxiv.org/abs/{i}v1</id><title>{t}</title><summary>{s}</summary>"
                   f"<published>{d.strftime('%Y-%m-%dT%H:%M:%SZ')}</published><author><name>Ada</name></author>"
                   f'<link href="https://arxiv.org/abs/{i}v1" rel="alternate" type="text/html"/></entry>' for i, t, s, d in entries)
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'


class Web:
    def __init__(self):
        self.pages: dict[str, object] = {}
        self.calls: list[str] = []

    def __call__(self, url):
        self.calls.append(url)
        for k, v in self.pages.items():
            if url.startswith(k):
                return v
        return RuntimeError(f"{url}: HTTP 404")


class GitHub:
    def __init__(self):
        self.releases = {"acme/proj": [{"name": "Proj 2.0", "tagName": "v2.0", "url": "https://github.com/acme/proj/releases/v2.0",
                                        "publishedAt": ago(1).isoformat(), "isPrerelease": False, "isDraft": False, "description": "Big **release**"}]}
        self.repos = [{"nameWithOwner": "new/agent", "url": "https://github.com/new/agent", "description": "An agent framework",
                       "stargazerCount": 900, "createdAt": ago(5).isoformat(), "primaryLanguage": {"name": "Python"}}]

    def __call__(self, q, v):
        if "search(" in q:
            return {"search": {"nodes": self.repos}}
        out = {}
        for i, r in enumerate(["acme/proj"]):
            if f"r{i}:" in q:
                out[f"r{i}"] = {"nameWithOwner": r, "releases": {"nodes": self.releases.get(r, [])}}
        return out


class Model:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.topics = [{"name": "Speculative decoding", "new": True, "items": ["arxiv:2611.00001", "nope"]},
                       {"name": "Agents", "new": False, "items": ["gh-repo:new/agent"]}]

    def __call__(self, task, prompt, as_json):
        self.calls.append((task, prompt))
        if task == "AI Radar terms":  # what a digest is about
            return json.dumps({"terms": [{"name": "Draft trees", "aliases": ["draft-tree decoding"], "kind": "technique", "area": "LLM inference",
                                          "what": "drafting a tree of tokens"}] if "Draft trees" in prompt else []})
        if task == "AI Radar check":  # "… v2" extends its closest entry; the rest is new
            out = [{"id": int(m[1]), "verdict": "extension" if m[2].endswith("v2") and m[3] else "new", "match": int(m[3]) if m[3] else None,
                    "confidence": 90, "why": "test"}
                   for m in re.finditer(r"Candidate (\d+): (.+)\n  Sentence: .*\n  Closest entries:\n(?:  \[(\d+)\])?", prompt)]
            return json.dumps({"results": out})
        if task == "AI Radar report":
            if prompt.startswith("Below are the AI Radar daily digests of"):
                return "Notes: 🆕 **Speculative decoding** rose."
            return ("# AI Radar — the period: decoding\n\nIn short: trends.\n\n## 📈 Technical trends\n- 📈 rising **Faster decoding**: why.\n\n"
                    "## 🆕 What's new\n- 🆕 **Speculative decoding**: again.\n- 🆕 **Brand-new idea**: [x](https://x.org/llm)")
        return ("# AI Radar — today\n\nIn short: things.\n\n## 🆕 What's new\n- 🆕 **Speculative decoding** (new technique): "
                "fast [arXiv](https://arxiv.org/abs/2611.00001)\n- 🆕 **Draft trees v2** (new technique): deeper trees\n\n"
                "```json\n" + json.dumps({"topics": self.topics, "top": ["arxiv:2611.00001", "made-up"]}) + "\n```")


def web_for(w: Web, lab_items, page_links=("/news/a-first-post",)):
    w.pages["https://export.arxiv.org/api/query"] = arxiv([
        ("2611.00001", "Fast speculative decoding", "We decode fast.", ago(0.5)),
        ("2611.00002", "An old paper", "Old.", ago(20))])
    w.pages["https://huggingface.co/api/daily_papers"] = [
        {"paper": {"id": "2611.00001", "authors": [{"name": "Ada"}], "upvotes": 42, "publishedAt": ago(0.5).isoformat()},
         "title": "Fast speculative decoding", "summary": "We decode fast.", "numComments": 3}]
    w.pages["https://huggingface.co/api/models"] = [{"id": "lab/model-x", "likes": 500, "pipeline_tag": "text-generation", "createdAt": ago(3).isoformat(),
                                                      "tags": ["transformers", "license:mit"], "trendingScore": 99}]
    w.pages["https://hn.algolia.com/"] = {"hits": [
        {"objectID": "1", "title": "A new open LLM beats GPT", "url": "https://x.org/llm", "points": 300, "author": "pg", "created_at": ago(0.2).isoformat()},
        {"objectID": "2", "title": "How I bake bread", "url": "https://x.org/bread", "points": 500, "created_at": ago(0.2).isoformat()}]}
    w.pages["https://lab.example/feed.xml"] = rss(lab_items)
    w.pages["https://lab.example/news"] = "".join(f'<a href="{p}"><h3>Post {p}</h3><p>About it</p></a><a href="{p}">Learn more</a>' for p in page_links)


async def make(running_app, tmp_path):
    h = await running_app()
    web, gh, model = Web(), GitHub(), Model()
    h.ctx.extra.update(radar_http=web, gh_graphql=gh, insights_llm=model)
    keep = {"arxiv", "hf-papers", "hf-models", "gh-releases", "gh-new", "hn"}
    cur = st.load(h.ctx)["sources"]
    srcs = [{**s, "enabled": s["id"] in keep, **({"repos": ["acme/proj"]} if s["id"] == "gh-releases" else {}),
             **({"topics": ["llm"]} if s["id"] == "gh-new" else {})} for s in cur]
    srcs += [{"id": "lab", "name": "The Lab", "type": "rss", "kind": "blog", "url": "https://lab.example/feed.xml"},
             {"id": "lab-news", "name": "Lab news", "type": "page", "kind": "blog", "url": "https://lab.example/news", "pattern": "/news/"}]
    st.save(h.ctx, {"data_dir": str(tmp_path / "radar"), "sources": srcs})
    return h, web, gh, model


async def wait(api, jid):
    for _ in range(400):
        j = (await api.get(f"/api/v1/radar/jobs/{jid}")).json()
        if j["status"] != "running":
            return j
        await asyncio.sleep(0.05)
    raise AssertionError("the job did not end")


async def test_settings_defaults_and_validation(running_app, tmp_path):
    h = await running_app()
    api = h.api
    s = (await api.get("/api/v1/radar/settings")).json()
    ids = [x["id"] for x in s["sources"]]
    assert {"arxiv", "hf-papers", "gh-releases", "hn", "openai", "anthropic"} <= set(ids) and all(x["builtin"] for x in s["sources"])
    reports = {"week": True, "month": True, "quarter": False, "year": False}
    assert s["schedule"] == {"enabled": False, "time": "07:30", "reports": reports} and "endpoint" in s
    # a feed of one's own; a built-in one turned off; a built-in source lost from the list comes back
    mine = {"id": "my-feed", "name": "Mine", "type": "rss", "kind": "blog", "url": "https://me.example/rss"}
    r = (await api.put("/api/v1/radar/settings", json={"sources": [{**s["sources"][0], "enabled": False, "categories": ["cs.LG"]}, mine],
                                                       "interests": "  kernels  ", "schedule": {"enabled": True, "time": "06:00"}})).json()
    by = {x["id"]: x for x in r["sources"]}
    assert by["arxiv"]["enabled"] is False and by["arxiv"]["categories"] == ["cs.LG"] and by["arxiv"]["builtin"]
    assert by["my-feed"]["builtin"] is False and by["my-feed"]["url"] == "https://me.example/rss"
    assert set(ids) <= set(by) and r["interests"] == "kernels" and r["schedule"] == {"enabled": True, "time": "06:00", "reports": reports}
    r = (await api.put("/api/v1/radar/settings", json={"schedule": {"reports": {"year": True, "week": False}}})).json()
    assert r["schedule"] == {"enabled": True, "time": "06:00", "reports": {**reports, "year": True, "week": False}}
    for bad in ({"sources": [{"id": "x", "type": "arxiv"}]}, {"sources": [{"id": "x", "type": "rss", "url": "ftp://x"}]},
                {"sources": [{"id": "Bad Id", "url": "https://x"}]}, {"sources": [mine, mine]}, {"schedule": {"time": "25:00"}},
                {"sources": [{"id": "gh-releases", "repos": ["not a repo"]}]}, {"llm": {"mode": "magic"}}):
        assert (await api.put("/api/v1/radar/settings", json=bad)).status_code == 400, bad


async def test_fetch_keeps_what_is_new_once(running_app, tmp_path):
    h, web, gh, _ = await make(running_app, tmp_path)
    web_for(web, [("Recent post", "https://lab.example/p/1", ago(1), "Recent."), ("Old post", "https://lab.example/p/0", ago(30), "Old.")])
    out = await dg.fetch_all(h.ctx)
    day = out["day"]
    its = {x["id"]: x for x in store.items(h.ctx, day)}
    assert "arxiv:2611.00001" in its and "arxiv:2611.00002" not in its  # the first fetch: the last days only
    assert its["hf-paper:2611.00001"]["score"] == 42 and its["hf-paper:2611.00001"]["url"] == "https://huggingface.co/papers/2611.00001"
    assert its["hf-model:lab/model-x"]["summary"].startswith("text-generation") and "license:mit" not in its["hf-model:lab/model-x"]["tags"]
    assert its["gh-release:acme/proj@v2.0"]["title"] == "acme/proj v2.0 — Proj 2.0" and its["gh-release:acme/proj@v2.0"]["summary"] == "Big **release**"
    assert its["gh-repo:new/agent"]["score"] == 900
    assert its["hn:1"]["extra"]["discussion"] == "https://news.ycombinator.com/item?id=1" and "hn:2" not in its  # (not about AI)
    lab = [x for x in its.values() if x["source"] == "lab"]
    assert [x["title"] for x in lab] == ["Recent post"] and lab[0]["summary"] == "Recent."
    assert not [x for x in its.values() if x["source"] == "lab-news"]  # a page's links at its first fetch: what was there before
    assert out["sources"]["lab-news"] == {"new": 0, "total": 1}
    # again: only what is new; a new post on the page; a source failing is recorded, the others go on
    web.pages["https://lab.example/news"] = '<a href="/news/a-first-post"><h3>First</h3></a><a href="/news/big-launch"><h3>Big launch</h3></a>'
    web.pages["https://hn.algolia.com/"] = RuntimeError("HTTP 503")
    gh.repos.append({"nameWithOwner": "new/kernel", "url": "https://github.com/new/kernel", "stargazerCount": 400, "createdAt": ago(2).isoformat()})
    out2 = await dg.fetch_all(h.ctx)
    new = [x for x in store.items(h.ctx, day) if x["id"] not in its]
    assert sorted(x["title"] for x in new) == ["Big launch", "new/kernel"]
    assert "HTTP 503" in out2["sources"]["hn"]["error"] and "HTTP 503" in store.source_state(h.ctx)["hn"]["error"]
    assert store.source_state(h.ctx)["lab"]["error"] is None


async def test_arxiv_first_fetch_after_a_quiet_stretch():
    # no announcement for days (a weekend, a holiday): the first fetch still takes the newest papers' day, not nothing
    feed = arxiv([("2611.00010", "Newest", "N.", ago(4.2)), ("2611.00011", "Same day", "S.", ago(4.6)), ("2611.00009", "Older", "O.", ago(6))])
    ctx = type("Ctx", (), {"extra": {"radar_http": lambda url: feed}})()
    src = {"id": "arxiv", "categories": ["cs.LG"]}
    now = dt.datetime.now(dt.timezone.utc)
    assert [x["id"] for x in await srcs.fetch_arxiv(ctx, src, True, now)] == ["arxiv:2611.00010", "arxiv:2611.00011"]
    assert len(await srcs.fetch_arxiv(ctx, src, False, now)) == 3  # later fetches: the last week (what was seen is dropped later)


def _rss_item(aid: str, title: str, kind: str, cat: str) -> str:
    return (f"<item><title>{title}</title><link>https://arxiv.org/abs/{aid}</link><description>arXiv:{aid}v1 Announce Type: {kind} \n"
            f"Abstract: About {title}.</description><guid isPermaLink=\"false\">oai:arXiv.org:{aid}v1</guid><category>{cat}</category>"
            f"<pubDate>Wed, 02 Dec 2026 00:00:00 -0500</pubDate><arxiv:announce_type>{kind}</arxiv:announce_type></item>")


async def test_arxiv_falls_back_to_the_rss_feeds():
    # the API refuses some networks (HTTP 403): the categories' RSS feeds give the day's new papers and cross-lists
    feeds = {
        "cs.LG": [("2612.00001", "Fresh", "new"), ("2612.00002", "Shared", "cross"), ("2611.00099", "Revised", "replace")],
        "cs.CL": [("2612.00002", "Shared", "new"), ("2612.00003", "Words", "new")],
    }
    asked = []

    def web(url):
        asked.append(url)
        if "export.arxiv.org" in url:
            return RuntimeError(f"{url}: HTTP 403")
        cat = url.rsplit("/", 1)[-1]
        return ('<rss xmlns:arxiv="http://arxiv.org/schemas/atom" version="2.0"><channel>'
                + "".join(_rss_item(a, t, k, cat) for a, t, k in feeds[cat]) + "</channel></rss>")

    ctx = type("Ctx", (), {"extra": {"radar_http": web}})()
    got = await srcs.fetch_arxiv(ctx, {"id": "arxiv", "categories": ["cs.LG", "cs.CL"]}, True, dt.datetime.now(dt.timezone.utc))
    assert [x["id"] for x in got] == ["arxiv:2612.00001", "arxiv:2612.00002", "arxiv:2612.00003"]
    assert got[0]["summary"] == "About Fresh." and got[0]["url"] == "https://arxiv.org/abs/2612.00001"
    assert asked[1:] == ["https://rss.arxiv.org/rss/cs.LG", "https://rss.arxiv.org/rss/cs.CL"]
    feeds.clear()  # (the feeds fail too: one error that says both)
    try:
        await srcs.fetch_arxiv(ctx, {"id": "arxiv", "categories": ["cs.LG"]}, True, dt.datetime.now(dt.timezone.utc))
        raise AssertionError("no error")
    except RuntimeError as e:
        assert "the API failed" in str(e) and "RSS feeds" in str(e)


async def test_digests_topics_marks_and_trends(running_app, tmp_path):
    from backend.app.models import Job

    h, web, _, model = await make(running_app, tmp_path)
    api = h.api
    web_for(web, [("Recent post", "https://lab.example/p/1", ago(1), "Recent.")])
    r = await api.post("/api/v1/radar/run", json={"fetch": True, "daily": None})
    j = await wait(api, r.json()["id"])
    assert j["status"] == "done", j
    day = j["result"]["fetch"]["day"]
    assert "daily" not in j["result"]  # fetching only
    assert (await api.post("/api/v1/radar/run", json={"fetch": False, "daily": "2000-01-01"})).status_code == 409  # nothing that day
    j = await wait(api, (await api.post("/api/v1/radar/run", json={"fetch": False, "daily": day})).json()["id"])
    assert j["status"] == "done", j
    task, prompt = model.calls[-1]
    assert task == "AI Radar daily digest" and st.DEFAULT_INTERESTS in prompt
    assert "[gh-release:acme/proj@v2.0] acme/proj v2.0" in prompt and "(Hugging Face Daily Papers; upvotes 42)" in prompt
    assert "New arXiv papers, by title only" not in prompt  # (its only paper is on Daily Papers)
    d = (await api.get(f"/api/v1/radar/digests/daily/{day}")).json()
    assert "🆕 **Draft trees v2**" in d["text"] and "```json" not in d["text"] and d["new"] == 2  # (nothing before it: all new)
    assert "What is new is judged against" not in prompt and "Only first appearances count as new" in prompt
    assert d["topics"] == [{"name": "Speculative decoding", "new": True, "items": ["arxiv:2611.00001"]},
                           {"name": "Agents", "new": True, "items": ["gh-repo:new/agent"]}]  # (new: no earlier digest had it)
    assert d["top"] == ["arxiv:2611.00001"]
    ov = (await api.get("/api/v1/radar/overview")).json()
    assert ov["days"][0]["day"] == day and ov["days"][0]["unread"] == ov["days"][0]["items"] and [x["day"] for x in ov["daily"]] == [day]

    # marks: star, read, not interested — the next digest is told
    its = (await api.get("/api/v1/radar/items", params={"day": day})).json()["items"]
    rel = next(x for x in its if x["kind"] == "release")
    hn = next(x for x in its if x["kind"] == "community")
    assert (await api.put("/api/v1/radar/marks", json={"ids": [rel["id"]], "star": True, "read": True})).json() == {"changed": 1}
    assert (await api.put("/api/v1/radar/marks", json={"ids": [hn["id"]], "hidden": True})).status_code == 200
    assert (await api.put("/api/v1/radar/marks", json={"ids": ["nope"], "star": True})).status_code == 404
    its = {x["id"]: x for x in (await api.get("/api/v1/radar/items", params={"day": day})).json()["items"]}
    assert its[rel["id"]]["star"] and its[rel["id"]]["read"] and its[hn["id"]]["hidden"]
    assert [x["title"] for x in (await api.get("/api/v1/radar/starred")).json()["items"]] == [rel["title"]]
    assert (await api.get("/api/v1/radar/overview")).json()["days"][0]["unread"] == len(its) - 1
    j = await wait(api, (await api.post("/api/v1/radar/run", json={"fetch": False, "daily": day})).json()["id"])
    prompt = model.calls[-1][1]
    assert f"starred these earlier (more like them is welcome):\n- {rel['title']}" in prompt and "not interesting" in prompt
    assert f"[{hn['id']}]" not in prompt  # (left out)

    # an earlier day's digest: its topics are known, so today's are not new; the trend
    earlier = (dt.date.fromisoformat(day) - dt.timedelta(days=9)).isoformat()
    store.save_digest(h.ctx, "daily", earlier, "# old\n\n- 🆕 **Speculative decoding**: first. Draft trees too.", {"items": 3, "topics": [{"name": "agents", "new": True, "items": []},
                                                                                 {"name": "Diffusion", "new": True, "items": []}]})
    store.save_digest(h.ctx, "daily", (dt.date.fromisoformat(day) - dt.timedelta(days=8)).isoformat(), "# old 2",
                      {"items": 3, "topics": [{"name": "Diffusion", "new": False, "items": []}]})
    j = await wait(api, (await api.post("/api/v1/radar/run", json={"fetch": False, "daily": day})).json()["id"])
    prompt = next(p for t, p in reversed(model.calls) if t == "AI Radar daily digest")
    assert "Known topics (from the digests of the last weeks, with on how many days they came up): Diffusion (2); agents (1)" in prompt
    assert f"judged against everything before {day} (2 day(s) with a digest)" in prompt and "Speculative decoding" in prompt.split("already came up")[1]
    d = (await api.get(f"/api/v1/radar/digests/daily/{day}")).json()
    # known by name: its bullet is dropped from "What's new"; an extension of something known: ➕, not new
    assert "Speculative decoding" not in d["text"]
    assert "➕ **Draft trees v2** *(extends Draft trees)*" in d["text"] and d["new"] == 0 and d["check"]["counts"] == {"extension": 1}
    assert d["known"]["unmarked"] == ["Speculative decoding"]
    topics = {t["name"]: t["new"] for t in (await api.get(f"/api/v1/radar/digests/daily/{day}")).json()["topics"]}
    assert topics == {"Speculative decoding": True, "Agents": False}
    tr = {t["name"].lower(): t for t in (await api.get("/api/v1/radar/trends", params={"weeks": 4})).json()["topics"]}
    assert tr["speculative decoding"]["status"] == "new" and tr["speculative decoding"]["counts"] == [0, 0, 0, 1]
    assert tr["diffusion"]["status"] == "fading" and tr["diffusion"]["counts"] == [0, 0, 2, 0]
    assert tr["agents"]["first"] == earlier and tr["agents"]["status"] == "steady"

    # a report of the week: the trends and ideas from its daily digests, its new things judged against what came before
    r = await api.post("/api/v1/radar/reports", json={"period": "week", "value": day, "focus": "decoding"})
    assert r.status_code == 202, r.text
    j = await wait(api, r.json()["job_id"])
    assert j["status"] == "done", j
    task, prompt = next(c for c in reversed(model.calls) if c[0] == "AI Radar report")
    assert f"<<<DAILY {day}" in prompt and "focus on: decoding" in prompt and "## 📈 Technical trends" in prompt
    assert "first seen in the period: Speculative decoding (1)" in prompt and "already came up there" in prompt
    rep = (await api.get(f"/api/v1/radar/reports/{r.json()['id']}")).json()
    assert rep["status"] == "done" and rep["since"] == dg.monday(day) and rep["kind"] == "week" and rep["focus"] == "decoding"
    assert "🆕 **Speculative decoding**" not in rep["text"] and "🆕 **Brand-new idea**" in rep["text"] and rep["new_names"] == ["brand-new idea"]
    assert [x["id"] for x in (await api.get("/api/v1/radar/reports")).json()["reports"]] == [rep["id"]]
    assert (await api.put("/api/v1/radar/read-new", json={"key": f"r:{rep['id']}", "names": ["Brand-new idea"]})).json()["read"] == ["brand-new idea"]
    assert (await api.get("/api/v1/radar/overview")).json()["read"] == {f"r:{rep['id']}": ["brand-new idea"]}
    assert (await api.put("/api/v1/radar/read-new", json={"key": "r:nope", "names": ["x"]})).status_code == 404
    for bad in ({"period": "decade"}, {"period": "month", "value": "2026-13"}, {"period": "custom", "since": "2026-01-02"},
                {"period": "year", "value": "2999"}):
        assert (await api.post("/api/v1/radar/reports", json=bad)).status_code == 400, bad
    # a long period: condensed month by month first
    old = rp.ROOM
    rp.ROOM = 10
    try:
        r = await api.post("/api/v1/radar/reports", json={"period": "custom", "since": earlier, "until": day})
        assert (await wait(api, r.json()["job_id"]))["status"] == "done"
    finally:
        rp.ROOM = old
    assert "<<<NOTES" in next(p for t, p in reversed(model.calls) if t == "AI Radar report" and "The material:" in p)
    d3 = await api.post("/api/v1/radar/discuss", json={"discussion": f"report:{rep['id']}"})
    assert d3.status_code == 201, d3.text
    await api.wait_job(d3.json()["job_id"])
    assert (await api.delete(f"/api/v1/radar/reports/{r.json()['id']}")).status_code == 200
    assert (await api.get(f"/api/v1/radar/reports/{r.json()['id']}")).status_code == 404

    # a discussion next to the digest / an item (kept out of Chats); a radar chat works in the data folder
    key = f"digest:daily:{day}"
    assert (await api.get("/api/v1/radar/discussion", params={"key": key})).json()["discussion"] is None
    d1 = await api.post("/api/v1/radar/discuss", json={"discussion": key, "quote": "Fast decoding", "question": "Why fast?"})
    assert d1.status_code == 201, d1.text
    await api.wait_job(d1.json()["job_id"])
    d2 = await api.post("/api/v1/radar/discuss", json={"discussion": "item:arxiv:2611.00001"})
    assert d2.status_code == 201, d2.text
    await api.wait_job(d2.json()["job_id"])
    assert (await api.get("/api/v1/radar/discussion", params={"key": key})).json()["discussion"]["document_id"] == d1.json()["document_id"]
    with h.ctx.db.read() as s:
        p1, p2 = s.get(Job, d1.json()["job_id"]).prompt, s.get(Job, d2.json()["job_id"]).prompt
    assert "> Fast decoding" in p1 and "Why fast?" in p1 and "<<<DIGEST" in p1
    assert "Title: Fast speculative decoding" in p2 and "https://arxiv.org/html/2611.00001" in p2
    assert (await api.post("/api/v1/radar/discuss", json={"discussion": "item:nope"})).status_code == 404
    c = (await api.post("/api/v1/radar/chats", json={"title": "This month"})).json()
    od = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{od['document_id']}/threads", json={"whole_document": True, "version_sha256": od["sha256"], "question": "What is hot?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    r2 = await api.post(f"/api/v1/threads/{r.json()['thread_id']}/messages", json={"text": "And agents?"})
    await api.wait_job(r2.json()["job_id"])
    with h.ctx.db.read() as s:
        jobs = [s.get(Job, x) for x in (r.json()["job_id"], r2.json()["job_id"])]
    assert all(json.loads(x.context_json)["_cwd"] == str(tmp_path / "radar") for x in jobs)
    assert "AI Radar data folder" in jobs[0].prompt and "Topics now" in jobs[0].prompt and "[user] What is hot?" in jobs[1].prompt
    assert [x["title"] for x in (await api.get("/api/v1/radar/chats")).json()["chats"]] == ["This month"]
    listed = {x["path"] for x in (await api.get("/api/v1/chats")).json()["chats"]}
    assert c["path"] not in listed and d1.json()["path"] not in listed


async def test_schedule(running_app, tmp_path):
    h, web, _, _model = await make(running_app, tmp_path)
    web_for(web, [("Recent post", "https://lab.example/p/1", ago(1), "Recent.")])
    at = dt.datetime(2026, 11, 30, 0, 0, tzinfo=dt.timezone.utc)  # 08:00 in UTC+8
    assert scheduler.due(h.ctx, at)[1] == "the schedule is off"
    st.save(h.ctx, {"schedule": {"enabled": True, "time": "09:00", "reports": {"quarter": True}}})
    assert scheduler.due(h.ctx, at) == (None, "next run today at 09:00")
    later = at + dt.timedelta(hours=2)
    assert scheduler.due(h.ctx, later)[0] == "2026-11-30"
    store.save_digest(h.ctx, "daily", "2026-11-25", "# old\n\n- 🆕 **Old trick**: x", {"items": 1, "topics": []})
    assert scheduler.reports_due(h.ctx, later) == []  # (the day's run first)
    jid = scheduler.tick(h.ctx, later)
    j = await wait(h.api, jid)
    assert j["status"] == "done", j
    assert scheduler.due(h.ctx, later)[1].startswith("done today")
    # then the reports of the periods that have ended and have digests: the week before (the month and quarter before have none)
    assert [x[:3] for x in scheduler.reports_due(h.ctx, later)] == [("week", "2026-11-23", "2026-11-29")]
    jid = scheduler.tick(h.ctx, later)
    assert (await wait(h.api, jid))["status"] == "done"
    assert scheduler.reports_due(h.ctx, later) == [] and scheduler.tick(h.ctx, later) is None
    m = rp.reports(h.ctx)[0]
    assert m["scheduled"] and m["label"].startswith("Week 48, 2026") and m["status"] == "done"
    assert rp.previous("quarter", "2026-01-01") == "2025-Q4" and rp.previous("month", "2026-03-01") == "2026-02" and rp.previous("year", "2026-01-01") == "2025"


def a_pdf() -> bytes:
    import io

    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


ARTICLE = ("<html><head><title>Recent post | Lab</title><meta property='og:title' content='Recent post'></head><body>"
           "<nav><a href='/'>Home</a></nav><article><h1>Recent post</h1><p>" + "We trained a much better model with a new recipe. " * 12 +
           "</p><h2>How</h2><ul><li>More <b>data</b></li><li>Less <a href='/x'>noise</a></li></ul><img src='/fig.png' alt='Figure 1'>"
           "<pre><code class='language-python'>print(1)</code></pre><table><tr><th>Model</th><th>Score</th></tr><tr><td>A</td><td>1</td></tr></table>"
           "</article><footer>© Lab</footer><script>evil()</script></body></html>")


async def test_items_open_in_the_reader(running_app, tmp_path):
    h, web, _, _ = await make(running_app, tmp_path)
    api = h.api
    web_for(web, [("Recent post", "https://lab.example/p/1", ago(1), "Recent.")])
    day = (await dg.fetch_all(h.ctx))["day"]
    web.pages["https://arxiv.org/pdf/2611.00001"] = a_pdf()
    web.pages["https://lab.example/p/1"] = ARTICLE
    web.pages["https://lab.example/thin"] = "<html><body><div id='app'></div></body></html>"
    web.pages["https://lab.example/not.pdf"] = "<html>no</html>"
    from backend.app.models import Job


    # a paper: its PDF, the same copy from arXiv's item, Daily Papers' one or a digest's link; the item is marked read
    r = await api.post("/api/v1/radar/read", json={"id": "arxiv:2611.00001"})
    assert r.status_code == 200, r.text
    assert r.json() == {"path": ".waw-radar/arxiv-2611.00001.pdf", "title": "Fast speculative decoding", "format": "pdf",
                        "url": "https://arxiv.org/abs/2611.00001"}
    assert (await api.post("/api/v1/radar/read", json={"id": "hf-paper:2611.00001"})).json()["path"] == ".waw-radar/arxiv-2611.00001.pdf"
    assert (await api.post("/api/v1/radar/read", json={"url": "https://arxiv.org/abs/2611.00001v2"})).json()["path"] == ".waw-radar/arxiv-2611.00001.pdf"
    assert web.calls.count("https://arxiv.org/pdf/2611.00001") == 1  # (fetched once)
    assert store.marks(h.ctx)["arxiv:2611.00001"]["read"] and store.marks(h.ctx)["hf-paper:2611.00001"]["read"]
    od = (await api.get("/api/v1/documents/open", params={"path": ".waw-radar/arxiv-2611.00001.pdf"})).json()
    assert od["format"] == "pdf" and od["editable"] is False
    raw = await api.get("/api/v1/raw", params={"path": ".waw-radar/arxiv-2611.00001.pdf"})
    assert raw.status_code == 200 and raw.content.startswith(b"%PDF-")

    # a post: its article as Markdown (no menus / scripts; links and pictures absolute), with where it is from
    lab = next(x for x in store.items(h.ctx, day) if x["source"] == "lab")
    r = await api.post("/api/v1/radar/read", json={"id": lab["id"]})
    assert r.status_code == 200, r.text
    post = r.json()
    assert post["format"] == "markdown" and post["path"].startswith(".waw-radar/recent-post-") and post["title"] == "Recent post"
    od = (await api.get("/api/v1/documents/open", params={"path": post["path"]})).json()
    assert od["editable"] is False
    text = (await api.get("/api/v1/raw", params={"path": post["path"]})).text
    assert text.startswith("# Recent post\n\n> The Lab") and "[original](https://lab.example/p/1)" in text
    assert "We trained a much better model" in text and "## How" in text and "- More **data**" in text and "[noise](https://lab.example/x)" in text
    assert "![Figure 1](https://lab.example/fig.png)" in text and "```python\nprint(1)\n```" in text and "| Model | Score |" in text
    assert "Home" not in text and "evil" not in text and "© Lab" not in text and text.count("Recent post") == 1
    assert (await api.put(f"/api/v1/documents/{od['document_id']}/content", json={"text": "x", "base_sha256": od["sha256"]})).status_code == 400

    # a discussion in the reader: the agent reads the copy, told what it is a copy of
    t = await api.post(f"/api/v1/documents/{od['document_id']}/threads", json={"whole_document": True, "version_sha256": od["sha256"], "question": "Summarize"})
    assert t.status_code == 201, t.text
    await api.wait_job(t.json()["job_id"])
    m = await api.post(f"/api/v1/threads/{t.json()['thread_id']}/messages", json={"text": "And the limits?"})
    await api.wait_job(m.json()["job_id"])
    with h.ctx.db.read() as s:
        prompts = [s.get(Job, x).prompt for x in (t.json()["job_id"], m.json()["job_id"])]
    copy = str(h.ctx.settings.snapshots_dir / "radar" / post["path"].split("/")[1])
    assert f"Document path: {copy}" in prompts[0] and "The original: https://lab.example/p/1" in prompts[0] and "Never modify this file" in prompts[0]
    assert "And the limits?" in prompts[1]
    # the radar chat knows what was read
    c = (await api.post("/api/v1/radar/chats", json={"title": "Reads"})).json()
    oc = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{oc['document_id']}/threads", json={"whole_document": True, "version_sha256": oc["sha256"], "question": "What did I read?"})
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        assert "opened in the app's reader" in s.get(Job, r.json()["job_id"]).prompt and copy in s.get(Job, r.json()["job_id"]).prompt

    # a model card: its README, front matter off and its HTML (a benchmark table, badges) as Markdown
    web.pages["https://huggingface.co/lab/model-x/raw/main/README.md"] = (
        "---\r\nlicense: mit\r\n---\r\n\r\n# Model X\r\n\r\nSee <a href='https://x.org'><img src='badge.svg' alt='Badge'></a> here.\r\n\r\n"
        "### Text Performance\r\n<style>.t td{font-size:15px}</style>\r\n<div style='margin:0'>\r\n<table class='t'><thead><tr><th></th><th>X</th><th>Y</th></tr></thead>\r\n\r\n"
        "<tbody><tr><td colspan='3'>Coding</td></tr>\r\n<tr><td><div>Agentic coding</div><div>SWE-bench Pro</div></td><td><b>61.7</b></td>"
        "<td><div><div>Pass@1</div><div>10.6</div></div><div><div>Score</div><div>27.3</div></div></td></tr></tbody></table></div>\r\n\r\n"
        "1. Notes **stay** Markdown.\r\n")
    card = (await api.post("/api/v1/radar/read", json={"id": "hf-model:lab/model-x"})).json()
    text = (await api.get("/api/v1/raw", params={"path": card["path"]})).text
    assert "license: mit" not in text and "<" not in text and "font-size" not in text
    assert "See [![Badge](https://huggingface.co/lab/model-x/resolve/main/badge.svg)](https://x.org) here." in text
    assert "| | X | Y |" in text.replace("|  |", "| |") and "| **Coding** |" in text
    assert "| Agentic coding · SWE-bench Pro | **61.7** | Pass@1 10.6 · Score 27.3 |" in text and "1. Notes **stay** Markdown." in text
    side = h.ctx.settings.snapshots_dir / "radar" / (card["path"].split("/")[1] + ".json")  # a copy by an older conversion: made again
    side.write_text(json.dumps({k: v for k, v in json.loads(side.read_text()).items() if k != "v"}))
    web.pages["https://huggingface.co/lab/model-x/raw/main/README.md"] = "# Model X\n\n" + "The new card. " * 20
    await api.post("/api/v1/radar/read", json={"id": "hf-model:lab/model-x"})
    assert "The new card." in (await api.get("/api/v1/raw", params={"path": card["path"]})).text

    # a pull request: the app's PR view; a page with no text: the copy says so; errors
    assert (await api.post("/api/v1/radar/read", json={"url": "https://github.com/acme/proj/pull/7"})).json() == {"pr": {"repo": "acme/proj", "number": 7}}
    thin = (await api.post("/api/v1/radar/read", json={"url": "https://lab.example/thin"})).json()
    assert "little text" in (await api.get("/api/v1/raw", params={"path": thin["path"]})).text
    for u, code in (("https://lab.example/not.pdf", "NOT_A_PDF"), ("https://lab.example/gone.pdf", "READ_FAILED")):
        bad = await api.post("/api/v1/radar/read", json={"url": u})
        assert bad.status_code == 502 and code in bad.text, bad.text
    assert (await api.post("/api/v1/radar/read", json={"id": "nope"})).status_code == 404
    assert (await api.post("/api/v1/radar/read", json={"url": "file:///etc/passwd"})).status_code == 400
    assert (await api.post("/api/v1/radar/read", json={})).status_code == 400
    for p in (".waw-radar/../secret.md", ".waw-radar/x/y.md", ".waw-radar/nothing.md"):
        assert (await api.get("/api/v1/documents/open", params={"path": p})).status_code in (400, 404), p


def test_a_report_period_ends_on_the_radars_day(monkeypatch):
    # the radar's day can be ahead of UTC's (UTC+8 in the evening, UTC): a period going on ends on the radar's day
    monkeypatch.setattr(store, "today", lambda ctx: "2026-12-03")
    monkeypatch.setattr(rp.pl, "today", lambda: dt.date(2026, 12, 2))
    assert rp.period(None, "week", "2026-12-03") == ("2026-11-30", "2026-12-03", "Week 49, 2026 (Nov 30 – Dec 6) (so far)")
    assert rp.period(None, "month")[:2] == ("2026-12-01", "2026-12-03")
    assert rp.period(None, "custom", since="2026-12-01", until="2026-12-03")[1] == "2026-12-03"
