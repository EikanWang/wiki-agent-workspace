"""The Designer's agent discussion (`studio/discussion.py`): a blank project, a plain-words request discussed with
the app's agent, a design generated from the conversation (an invalid one sent back with its diagnostics), previewed with
nothing stored, applied into the working copy (its Agents frozen), frozen and run; then a selected step refined, a
stale working copy and a stale Agent refused, the callers of a changed interface reported, a failed or interrupted
answer reported. The CLI is the fake opencode of tests/fakes (replies queued, prompts recorded): no live call."""
import asyncio
import copy
import json
import os
from pathlib import Path

from backend.app.studio import discussion
from test_studio_routes import Http, init

LIVE = {"provider": "opencode", "model": "fake/alpha"}
WIKI = ("I want to ask questions about our wiki. Show me where the answer came from. If the documents disagree, tell "
        "me. Have somebody double-check the facts and the wording before I see it.")


def _state() -> Path:
    return Path(os.environ["FAKE_AGENT_STATE"])


def _queue(*replies) -> None:
    (_state() / "opencode_replies.json").write_text(json.dumps([r if isinstance(r, str) else
                                                                "```json\n" + json.dumps(r) + "\n```" for r in replies]))


def _turns() -> list[dict]:
    f = _state() / "opencode_turns.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


ANSWERER = {"name": "Answerer", "instructions": "Answer the question from the pasted documents only. Name the document "
            "behind each claim. Say where documents disagree.",
            "interface": {"inputs": {"question": "Text", "documents": "Text"},
                          "outputs": {"answer": "Text", "sources": "Text", "disagreements": "Text"},
                          "outcomes": {"done": ["answer", "sources", "disagreements"]}}}
CHECKER = {"name": "Fact checker", "instructions": "Check every claim of the answer against the documents.",
           "interface": {"inputs": {"answer": "Text", "documents": "Text"}, "outputs": {"verdict": "Text", "ok": "Boolean"},
                         "outcomes": {"done": ["verdict", "ok"]}}}
EDITOR = {"name": "Editor", "instructions": "Improve the wording of the answer without changing its facts.",
          "interface": {"inputs": {"answer": "Text", "verdict": "Text"}, "outputs": {"final": "Text"},
                        "outcomes": {"done": ["final"]}}}


def wiki_graph():
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Answer", "returns": ["completed"],
            "data": {"question": {"type": "Text", "input": "question"}, "documents": {"type": "Text", "input": "documents"},
                     "answer": {"type": "Text"}, "sources": {"type": "Text"}, "disagreements": {"type": "Text"},
                     "verdict": {"type": "Text"}, "ok": {"type": "Boolean"}, "final": {"type": "Text"},
                     "r_answer": {"type": "Text"}, "r_sources": {"type": "Text"}, "r_disagreements": {"type": "Text"},
                     "r_verdict": {"type": "Text"}},
            "nodes": {
                "Answer": {"kind": "agent", "handler": "agent:Answerer", "in": {"question": "question", "documents": "documents"},
                           "out": {"answer": "answer", "sources": "sources", "disagreements": "disagreements"},
                           "next": {"done": {"node": "Check"}}},
                "Check": {"kind": "agent", "handler": "agent:Fact checker", "in": {"answer": "answer", "documents": "documents"},
                          "out": {"verdict": "verdict", "ok": "ok"}, "next": {"done": {"node": "Edit"}}},
                "Edit": {"kind": "agent", "handler": "agent:Editor", "in": {"answer": "answer", "verdict": "verdict"},
                         "out": {"final": "final"}, "next": {"done": {"node": "End"}}},
                "End": {"kind": "end", "handler": "core.project@1",
                        "in": {"answer": "final", "sources": "sources", "disagreements": "disagreements", "verdict": "verdict"},
                        "out": {"answer": "r_answer", "sources": "r_sources", "disagreements": "r_disagreements",
                                "verdict": "r_verdict"}}}}


def design(graph=None, agents=(ANSWERER, CHECKER, EDITOR)):
    return {"reply": "Three steps: an Answerer, a Fact checker and an Editor. You paste the documents when you run it.",
            "assumptions": ["the documents are pasted as text"],
            "design": {"agents": list(agents), "workflow": graph or wiki_graph()}}


async def _blank(api, settings, live=True):
    settings.workflows = {"live_models": live}
    await init(api)
    h = Http(api)
    p = await h.ok("post", "/projects", {"name": "Wiki answers", "withRoot": True, "requestId": "p1"})
    return h, p["project"], p["root"]


async def _wait(h, thread, n):
    for _ in range(400):
        t = await h.ok("get", f"/discussions/threads/{thread}")
        if len(t["messages"]) >= n and t["messages"][n - 1]["status"] != "pending":
            return t, t["messages"][n - 1]
        await asyncio.sleep(0.05)
    raise AssertionError(t)


async def _say(h, thread, text, mode="discuss", workflow=None, target=None, choice=LIVE, targets=None):
    sel = {"targets": targets} if targets is not None else {"target": target}
    r = await h.ok("post", f"/discussions/threads/{thread}/messages",
                   {"text": text, "mode": mode, "workflow": workflow, **sel, "model_choice": choice,
                    "requestId": h.key("m")}, status=(202,))
    t = await h.ok("get", f"/discussions/threads/{thread}")
    return await _wait(h, thread, next(i for i, m in enumerate(t["messages"]) if m["message"] == r["answer"]) + 1)


async def _working_copy(h, root):
    v = await h.ok("get", f"/definitions/{root}")
    return (v["draft"] or {}).get("body") or v["body"]


async def _agents(h, p):
    return {i["name"]: i for i in (await h.ok("get", f"/projects/{p}/catalog"))["definitions"] if i["kind"] == "agent"}


async def _thread(h, root):
    return (await h.ok("post", "/discussions/threads", {"workflow": root, "requestId": h.key("t")}))["thread"]


async def test_the_reasoning_level_is_saved_with_the_discussion_and_an_earlier_threads_level_is_kept(api, settings):
    """A v11 thread (the reasoning level saved on the thread, its messages without a choice) continues with that level
    on every turn; a level chosen in a discussion is saved with it and listed."""
    from backend.app.studio import routes, service

    h, p, root = await _blank(api, settings)
    hst = routes._host(api.c._transport.app.state.ctx, "author-a")
    actor = hst.session.read(service.principal_for_token, None)

    def old(db):
        seq = service.tick(db)
        db.execute("INSERT INTO copilot_thread(thread_id,project_id,def_id,title,provider,model,created_by,created_seq,"
                   "updated_seq,variant) VALUES('ct_v11',?,?,'Copilot · Wiki answers','opencode','fake/alpha',?,?,?,"
                   "'high')", (p, root, actor, seq, seq))
    hst.session.write(old)
    assert (await h.ok("get", "/discussions/threads/ct_v11"))["variant"] == "high"
    for prompt in ("How should we start?", "What next?"):
        flag = _state() / "opencode_last_variant"
        flag.unlink(missing_ok=True)
        _queue({"reply": "Start with an input.", "questions": [], "ready": True})
        _, answer = await _say(h, "ct_v11", prompt, choice=None)
        assert answer["status"] == "done", answer
        assert flag.read_text() == "high"
    t = await _thread(h, root)
    _queue({"reply": "Low effort.", "questions": [], "ready": True})
    _, answer = await _say(h, t, "Quick one", choice={"provider": "opencode", "model": "fake/alpha", "variant": "low"})
    assert answer["status"] == "done", answer
    saved = {x["thread"]: x for x in (await h.ok("get", f"/workflows/{root}/discussions"))["threads"]}
    assert saved["ct_v11"]["variant"] == "high" and saved[t]["variant"] == "low"

async def test_a_blank_project_is_designed_from_plain_words_applied_frozen_and_run(api, settings):
    h, p, root = await _blank(api, settings)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    # 1. plain words, no workflow: the agent discusses, says what is impossible and asks
    _queue({"reply": "I can design that. The Agents cannot search your wiki themselves: you paste the relevant pages "
                     "when you run it.", "questions": ["Who should double-check: another Agent, or you?"], "ready": False})
    _, a1 = await _say(h, t, WIKI, workflow=start)
    assert a1["status"] == "done" and "cannot search" in a1["text"] and a1["meta"]["questions"]
    p1 = _turns()[-1]["prompt"]
    assert WIKI in p1 and "empty — nothing is designed yet" in p1 and "NO tools" in p1 and "MODE: discuss" in p1
    assert "core.approval@1" in p1  # what the release offers, in the prompt
    # 2. a plain follow-up (no selection): the earlier conversation is part of the context
    _queue({"reply": "Then a Fact checker and an Editor review it before you see it.", "questions": [], "ready": True})
    _, a2 = await _say(h, t, "Another agent is fine, one for facts and one for wording.", workflow=start)
    p2 = _turns()[-1]["prompt"]
    assert "The conversation so far" in p2 and WIKI in p2 and "Who should double-check" in p2
    assert a2["meta"]["ready"] is True
    # 3. Generate from the conversation: an invalid design is sent back with its diagnostics, the fix is previewed
    broken = wiki_graph()
    del broken["nodes"]["Edit"]["next"]
    _queue(design(broken), design())
    _, a3 = await _say(h, t, "", mode="propose", workflow=start)
    assert a3["status"] == "done", a3
    assert len(a3["meta"]["attempts"]) == 2
    again = _turns()[-1]["prompt"]
    assert "Its design has these problems" in again and "Edit" in again and "Generate the design from our conversation" in again
    prop = a3["proposal"]
    assert prop["valid"] and a3["proposalStatus"] == "open"
    assert [a["change"] for a in prop["agents"]] == ["new", "new", "new"]
    texts = [d["text"] for d in prop["diff"]]
    assert "Add Answer: Agent Answerer r1 (done → Check)" in texts and any(x.startswith("Add data documents (Text, run input") for x in texts)
    assert await _agents(h, p) == {}  # a preview stores nothing
    # 4. Apply: refused on another working copy, then the Agents are frozen and the body comes back resolved
    other = copy.deepcopy(start)
    other["nodes"]["End"]["handler"] = "core.text-end@1"
    r = await api.post(f"{h.base}/discussions/messages/{a3['message']}/apply", json={"workflow": other})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_proposal"
    assert await _agents(h, p) == {}
    ap = await h.ok("post", f"/discussions/messages/{a3['message']}/apply", {"workflow": start, "requestId": "ap1"})
    made = await _agents(h, p)
    assert set(made) == {"Answerer", "Fact checker", "Editor"}
    assert all(len(a["revisions"]) == 1 for a in made.values())  # revision 1 is the designed one
    handlers = {n: x["handler"] for n, x in ap["body"]["nodes"].items()}
    assert handlers["Answer"] == f"agent.{made['Answerer']['revisions'][0]['revision']}"
    assert not [d for d in ap["diagnostics"] if d.get("severity", "error") == "error"]
    view = await h.ok("get", f"/agents/{made['Answerer']['definition']}")
    assert view["liveModel"] == LIVE and "Name the document" in view["body"]["instructions"]
    # applying it again on the same base (a lost reply, a failed refresh, an Undo before the graph was placed)
    # returns the same body and freezes nothing more; on another base it is stale
    again = await h.ok("post", f"/discussions/messages/{a3['message']}/apply", {"workflow": start, "requestId": "ap2"})
    assert again["replayed"] is True and again["body"] == ap["body"] and again["agents"] == ap["agents"]
    assert {k: len(v["revisions"]) for k, v in (await _agents(h, p)).items()} == {k: 1 for k in made}
    r = await api.post(f"{h.base}/discussions/messages/{a3['message']}/apply", json={"workflow": ap["body"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_proposal"
    t1 = await h.ok("get", f"/discussions/threads/{t}")
    assert t1["messages"][-1]["proposalStatus"] == "applied"
    # 5. the applied design is the working copy the Designer freezes: it runs, answering through the CLI
    v = await h.ok("get", f"/definitions/{root}")
    d = v["draft"]
    d = await h.ok("put", f"/drafts/{d['draft']}", {"generation": d["generation"], "body": ap["body"]})
    fr = await h.ok("post", f"/drafts/{d['draft']}/freeze", {"generation": d["generation"], "requestId": "f1"})
    ins = {"question": await h.input(p, "question", "Text", "Who maintains the wiki?"),
           "documents": await h.input(p, "documents", "Text", "ops/README.md: the ops team maintains it.")}
    reply = lambda data: "```json\n" + json.dumps({"outcome": "done", "data": data}) + "\n```"  # noqa: E731
    _queue(reply({"answer": "The ops team.", "sources": "ops/README.md", "disagreements": "none"}),
           reply({"verdict": "Supported.", "ok": True}), reply({"final": "The ops team maintains the wiki."}))
    run = await h.ok("post", "/runs", {"project": p, "revision": fr["revision"], "inputs": ins, "requestId": "r1"})
    for _ in range(200):
        got = await h.ok("get", f"/runs/{run['run']}")
        if got["status"] in ("completed", "failed", "cancelled"):
            break
        await asyncio.sleep(0.05)
    assert got["status"] == "completed", got
    assert got["outputs"]["outputs"]["answer"] == "The ops team maintains the wiki."
    assert got["outputs"]["outputs"]["sources"] == "ops/README.md"
    # each designed Agent answered as itself: its role (instructions), its own generated Skill, its typed inputs
    asked = [x["prompt"] for x in _turns()[-3:]]
    for prompt, spec in zip(asked, (ANSWERER, CHECKER, EDITOR)):
        a = made[spec["name"]]
        skill = (await h.ok("get", f"/agents/{a['definition']}"))["body"]["skill"]
        assert prompt.startswith(f"# Role: {spec['name']}\n\n{spec['instructions']}"), prompt[:300]
        assert f"# Skill skill.{skill}" in prompt and f"generated-for: {a['definition']}" in prompt
        assert all(f"- `{port}`: Text" in prompt for port in spec["interface"]["inputs"])
    assert "Who maintains the wiki?" in asked[0] and "Supported." in asked[2]


async def _applied(api, settings):
    h, p, root = await _blank(api, settings)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue(design())
    _, a = await _say(h, t, WIKI, mode="propose", workflow=start)
    ap = await h.ok("post", f"/discussions/messages/{a['message']}/apply", {"workflow": start})
    return h, p, root, t, ap["body"]


async def test_a_selected_step_is_refined_and_the_agent_changes_at_its_next_revision(api, settings):
    h, p, root, t, body = await _applied(api, settings)
    before = await _agents(h, p)
    stricter = dict(CHECKER, instructions="Check every claim; quote the sentence of the document that supports it.")
    g = wiki_graph()
    g["nodes"]["Hold"] = {"kind": "wait", "handler": "core.approval@1", "in": {"subject": "verdict"},
                          "out": {"reviewer": "reviewer"}, "next": {"approved": {"node": "Edit"}, "refused": {"node": "Edit"},
                                                                    "timeout": {"node": "Edit"}}}
    g["data"]["reviewer"] = {"type": "Text"}
    g["nodes"]["Check"]["next"] = {"done": {"node": "Hold"}}
    _queue({"reply": "The Fact checker now quotes its evidence, and you approve its verdict first.",
            "design": {"agents": [stricter], "workflow": g}})
    _, a = await _say(h, t, "make this stricter and let me approve its verdict", mode="propose", workflow=body, target="Check")
    pr = _turns()[-1]["prompt"]
    assert "The author has selected the step Check" in pr and '"handler": "agent:Fact checker"' in pr
    prop = a["proposal"]
    assert prop["valid"], prop["diagnostics"]
    assert [(x["name"], x["change"], x["fields"]) for x in prop["agents"]] == [("Fact checker", "changed", ["instructions"])]
    texts = [d["text"] for d in prop["diff"]]
    assert any(x.startswith("Add Hold: Wait core.approval@1") for x in texts)
    assert any(x == "Change Check: Agent Fact checker r1 → Agent Fact checker r2; routes: done → Hold" for x in texts)
    ap = await h.ok("post", f"/discussions/messages/{a['message']}/apply", {"workflow": body})
    after = await _agents(h, p)
    fc = after["Fact checker"]["revisions"]
    assert len(fc) == 2 and ap["body"]["nodes"]["Check"]["handler"] == f"agent.{fc[1]['revision']}"
    assert ap["body"]["nodes"]["Answer"]["handler"] == body["nodes"]["Answer"]["handler"]  # unchanged Agents keep theirs
    assert after["Answerer"]["revisions"] == before["Answerer"]["revisions"]


async def test_several_selected_steps_are_discussed_and_refined_together(api, settings):
    h, p, root, t, body = await _applied(api, settings)
    # discussed together: every selected part is in the prompt, the message keeps the selection
    _queue({"reply": "The Fact checker and the Editor both read the answer; the Editor ignores the verdict's reasons.",
            "questions": [], "ready": True})
    _, a = await _say(h, t, "review how these two work together", workflow=body, targets=["Check", "Edit", "data:verdict"])
    pr = _turns()[-1]["prompt"]
    assert "selected these 3 parts of the workflow together" in pr
    assert "- the step Check:" in pr and "- the step Edit:" in pr and '- the data verdict: {"type": "Text"}' in pr
    assert "The author has selected the step" not in pr
    view = await h.ok("get", f"/discussions/threads/{t}")
    asked = view["messages"][-2]
    assert asked["targets"] == ["Check", "Edit", "data:verdict"] and asked["target"] is None
    # refined together: both Agents change at their next revision in one proposal
    stricter = dict(CHECKER, instructions="Check every claim; quote the supporting sentence.")
    plainer = dict(EDITOR, instructions="Use plain words; keep every fact and the verdict's caveats.")
    _queue({"reply": "Both refined.", "design": {"agents": [stricter, plainer], "workflow": wiki_graph()}})
    _, b = await _say(h, t, "refine them", mode="propose", workflow=body, targets=["Check", "Edit"])
    assert "AUTHOR (discuss, about Check, Edit, data:verdict)" in _turns()[-1]["prompt"]
    prop = b["proposal"]
    assert prop["valid"] and prop["targets"] == ["Check", "Edit"] and prop["target"] is None
    assert sorted((x["name"], x["change"]) for x in prop["agents"]) == [("Editor", "changed"), ("Fact checker", "changed")]
    ap = await h.ok("post", f"/discussions/messages/{b['message']}/apply", {"workflow": body, "requestId": "sel1"})
    after = await _agents(h, p)
    assert len(after["Fact checker"]["revisions"]) == 2 and len(after["Editor"]["revisions"]) == 2
    assert ap["body"]["nodes"]["Answer"]["handler"] == body["nodes"]["Answer"]["handler"]
    # one selection or the other, never both; a bounded list
    for bad in ({"target": "Check", "targets": ["Edit"]}, {"targets": "Check"}, {"targets": ["a\nb"]},
                {"targets": [f"n{i}" for i in range(discussion.TARGETS + 1)]}):
        r = await api.post(f"{h.base}/discussions/threads/{t}/messages", json={"text": "x", "workflow": body, **bad})
        assert r.status_code == 400 and r.json()["error"]["location"] in ("target", "targets"), bad


async def test_a_stale_agent_and_the_callers_of_a_changed_interface(api, settings):
    h, p, root, t, body = await _applied(api, settings)
    # freeze it, and a parent workflow that calls it
    v = await h.ok("get", f"/definitions/{root}")
    d = await h.ok("put", f"/drafts/{v['draft']['draft']}", {"generation": v["draft"]["generation"], "body": body})
    fr = await h.ok("post", f"/drafts/{d['draft']}/freeze", {"generation": d["generation"], "requestId": "f1"})
    call = {"schemaVersion": 4, "registry": "studio@1", "entry": "Ask", "returns": ["completed"],
            "data": {"q": {"type": "Text", "input": "question"}, "docs": {"type": "Text", "input": "documents"},
                     "a": {"type": "Text"}, "s": {"type": "Text"}, "x": {"type": "Text"}, "v": {"type": "Text"},
                     "out": {"type": "Text"}},
            "nodes": {"Ask": {"kind": "workflowAgent", "workflow": {"id": root, "revision": fr["number"]},
                              "in": {"question": "q", "documents": "docs"},
                              "out": {"answer": "a", "sources": "s", "disagreements": "x", "verdict": "v"},
                              "next": {"completed": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "a"}, "out": {"text": "out"}}}}
    parent = await h.component(p, "workflow", "Help desk", call)
    assert parent["revision"]
    # a proposal that drops an output (the interface callers see) and changes the Editor
    g = wiki_graph()
    del g["nodes"]["End"]["in"]["disagreements"], g["nodes"]["End"]["out"]["disagreements"], g["data"]["r_disagreements"]
    _queue({"reply": "Disagreements are folded into the answer.",
            "design": {"agents": [dict(EDITOR, instructions="Fold any disagreement into the answer.")], "workflow": g}})
    _, a = await _say(h, t, "don't return disagreements separately", mode="propose", workflow=body)
    c = a["proposal"]["callers"]
    assert c["affected"] and "output disagreements removed" in c["interfaceChanges"]
    assert [(x["name"], x["site"], x["pins"]) for x in c["callers"]] == [("Help desk", "Ask", 1)]
    # the Editor changes elsewhere (the inspector's Apply) before this proposal is applied: refused, nothing made
    ed = (await _agents(h, p))["Editor"]
    rev = ed["revisions"][-1]["revision"]
    await h.ok("post", f"/agents/{ed['definition']}/apply", {"baseRevision": rev, "instructions": "Other.", "requestId": "x1"})
    r = await api.post(f"{h.base}/discussions/messages/{a['message']}/apply", json={"workflow": body})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_revision", r.text
    assert len((await _agents(h, p))["Editor"]["revisions"]) == 2
    assert (await h.ok("get", f"/discussions/threads/{t}"))["messages"][-1]["proposalStatus"] == "open"
    dis = await h.ok("post", f"/discussions/messages/{a['message']}/discard")
    assert dis["proposalStatus"] == "discarded"


async def test_a_failed_an_unparsable_and_an_interrupted_answer(api, settings, monkeypatch):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    _, a = await _say(h, t, "please [[fail:the provider is down]]", workflow=start)
    assert a["status"] == "failed" and "the provider is down" in a["error"]
    t2 = await _thread(h, root)
    _queue("I would build three agents.", "Still prose, sorry.")
    _, b = await _say(h, t2, "design it", mode="propose", workflow=start)
    assert b["status"] == "failed" and "JSON object" in b["error"] and b["proposal"] is None
    # a design that never validates: the reply is kept, with its problems, and nothing can be applied
    t3 = await _thread(h, root)
    bad = {"reply": "Here.", "design": {"agents": [], "workflow": wiki_graph()}}  # its Agents are never declared
    _queue(bad, bad, bad)
    _, c = await _say(h, t3, "design it", mode="propose", workflow=start)
    assert c["status"] == "done" and c["proposal"]["valid"] is False
    assert {d["code"] for d in c["proposal"]["diagnostics"]} >= {"unknown_agent"}
    assert len(c["meta"]["attempts"]) == discussion.REPAIRS + 1
    r = await api.post(f"{h.base}/discussions/messages/{c['message']}/apply", json={"workflow": start})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid"
    # an answer pending when the server stopped is reported as interrupted (no task answers it any more)
    r = await h.ok("post", f"/discussions/threads/{t3}/messages", {"text": "hello [[sleep:2]]", "workflow": start,
                                                                   "model_choice": LIVE}, status=(202,))
    busy = await api.post(f"{h.base}/discussions/threads/{t3}/messages", json={"text": "again", "workflow": start})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "discussion_busy"
    monkeypatch.setattr(discussion, "PROCESS", "a-restarted-server")  # (the answer is another process's now)
    m = next(x for x in (await h.ok("get", f"/discussions/threads/{t3}"))["messages"] if x["message"] == r["answer"])
    assert m["status"] == "failed" and "interrupted" in m["error"]


async def test_apply_refuses_any_drift_of_the_agents_the_preview_saw(api, settings):
    """The identities the preview resolved (a name with no Agent yet, an Agent used unchanged, one changed) are kept
    with the proposal; at Apply any drift is stale_revision and nothing is made, changed or overwritten."""
    h, p, root, t, body = await _applied(api, settings)
    summ = {"name": "Summariser", "instructions": "Summarise the final answer in one line.",
            "interface": {"inputs": {"final": "Text"}, "outputs": {"line": "Text"}, "outcomes": {"done": ["line"]}}}
    g = wiki_graph()
    g["nodes"]["Edit"]["next"] = {"done": {"node": "Sum"}}
    g["nodes"]["Sum"] = {"kind": "agent", "handler": "agent:Summariser", "in": {"final": "final"}, "out": {"line": "line"},
                         "next": {"done": {"node": "End"}}}
    g["data"] |= {"line": {"type": "Text"}, "r_line": {"type": "Text"}}
    g["nodes"]["End"]["in"]["line"], g["nodes"]["End"]["out"]["line"] = "line", "r_line"
    _queue({"reply": "A one-line summary is added.", "design": {"agents": [summ], "workflow": g}})
    _, a = await _say(h, t, "add a one-line summary", mode="propose", workflow=body)
    ids = a["proposal"]["identities"]
    assert ids["summariser"] is None and ids["answerer"]["number"] == 1
    # 1. an Agent of that name is made in the meantime: Apply would have turned it into the design's Summariser
    other = await h.ok("post", f"/projects/{p}/agents", {"name": "Summariser", "requestId": "na1"})
    r = await api.post(f"{h.base}/discussions/messages/{a['message']}/apply", json={"workflow": body})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_revision"
    assert "Summariser" in r.json()["error"]["message"] or "summariser" in r.json()["error"]["message"]
    s = (await _agents(h, p))["Summariser"]
    assert len(s["revisions"]) == 1 and s["definition"] == other["definition"]  # left as it was
    assert (await h.ok("get", f"/agents/{other['definition']}"))["body"]["instructions"] == other["body"]["instructions"]
    # 2. an Agent the design uses as it is gets a newer revision: the design would pin it unseen
    _queue({"reply": "Same, with the checker reused.", "design": {"agents": [], "workflow": wiki_graph()}})
    _, b = await _say(h, t, "keep it as it is", mode="propose", workflow=body)
    assert b["proposal"]["valid"] and b["proposal"]["identities"]["fact checker"]["number"] == 1
    fc = (await _agents(h, p))["Fact checker"]
    await h.ok("post", f"/agents/{fc['definition']}/apply", {"baseRevision": fc["revisions"][-1]["revision"],
                                                             "instructions": "Other.", "requestId": "x1"})
    r = await api.post(f"{h.base}/discussions/messages/{b['message']}/apply", json={"workflow": body})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_revision"
    assert "at r2 now" in r.json()["error"]["message"]
    assert len((await _agents(h, p))["Fact checker"]["revisions"]) == 2


async def test_a_design_that_cannot_be_previewed_keeps_its_problems_and_can_be_repaired(api, settings):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    no_iface = {k: v for k, v in ANSWERER.items() if k != "interface"}
    bad = design(agents=(no_iface, CHECKER, EDITOR))
    _queue(bad, bad, bad)
    _, a = await _say(h, t, WIKI, mode="propose", workflow=start)
    assert a["status"] == "done" and a["proposal"] is None
    m = a["meta"]
    assert m["unrealised"] is True and m["design"]["agents"][0]["name"] == "Answerer"
    assert m["diagnostics"] and m["diagnostics"][0]["code"] == "missing_interface"
    assert await _agents(h, p) == {}
    # Ask the agent to fix: the next request carries that design and its problems
    _queue(design())
    _, b = await _say(h, t, "Fix these problems of your last design: " + m["diagnostics"][0]["message"], mode="propose",
                      workflow=start)
    pr = _turns()[-1]["prompt"]
    assert "that design could not be applied; it was:" in pr and '"name": "Answerer"' in pr and "its problems:" in pr
    assert b["proposal"]["valid"]
