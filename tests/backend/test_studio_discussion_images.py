"""Mixed inputs in the Designer's agent discussion (`items`): documents and PNG / JPEG / WebP images that come with a
message, in the author's order. They are kept in the store's `blob` table in the transaction that adds the message,
shown with it by name and media type only, and sent with that turn of the agent: documents in full in the prompt,
images as the CLI's attachments, written for the turn and removed after it. Retries and automatic repairs send them
again. An input that is no longer stored refuses the turn. Other turns and other discussions never get them, and an
agent that cannot receive images (OpenCode's server mode) is refused before anything is asked. The CLIs are the fakes
of tests/fakes (replies queued, prompts and attached files recorded): no live call."""
import base64
import io
import json
import os
from pathlib import Path

from PIL import Image

from backend.app.studio import discussion, service
from test_studio_discussion import LIVE, _blank, _queue, _say, _thread, _wait, _working_copy, design, wiki_graph

REPLY = {"reply": "I see it.", "questions": [], "ready": False}
CODEX = {"provider": "codex", "model": "gpt-5-codex"}
AGY = {"provider": "antigravity", "model": "gemini-fake-high"}


def picture(fmt: str, colour=(200, 30, 90), size=(5, 4)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, format=fmt)
    return buf.getvalue()


PNG, JPEG, WEBP = picture("PNG"), picture("JPEG", (10, 120, 40)), picture("WEBP", (0, 0, 255))


def image(name: str, raw: bytes, mt: str) -> dict:
    return {"name": name, "mediaType": mt, "data_url": f"data:{mt};base64," + base64.b64encode(raw).decode()}


def doc(name: str, text: str, mt: str = "text/markdown") -> dict:
    return {"name": name, "mediaType": mt, "text": text}


def _state() -> Path:
    return Path(os.environ["FAKE_AGENT_STATE"])


def _files() -> list[str]:
    """The files attached to OpenCode turns since the last call (and forget them)."""
    f = _state() / "opencode_last_files"
    got = f.read_text().split() if f.exists() else []
    f.unlink(missing_ok=True)
    return got


def _ctx(api):
    return api.c._transport.app.state.ctx


def _host(api):
    from backend.app.studio import routes

    return routes._host(_ctx(api), "author-a")


def _blobs(api) -> int:
    return _host(api).session.read(lambda db: db.execute("SELECT count(*) FROM blob").fetchone()[0])


def _jobs(api) -> int:
    from backend.app.models import Job

    with _ctx(api).db.read() as s:
        return s.query(Job).count()


def _inputs_left(settings) -> list[Path]:
    d = Path(settings.state_dir) / "workflow-sandbox" / "discussion-inputs"
    return list(d.iterdir()) if d.exists() else []


async def _send(h, thread, text, workflow, items, choice=LIVE, mode="discuss", key=None):
    r = await h.ok("post", f"/discussions/threads/{thread}/messages",
                   {"text": text, "mode": mode, "workflow": workflow, "model_choice": choice, "items": items,
                    "requestId": key or h.key("m")}, status=(202,))
    t = await h.ok("get", f"/discussions/threads/{thread}")
    n = next(i for i, m in enumerate(t["messages"]) if m["message"] == r["answer"]) + 1
    view, answer = await _wait(h, thread, n)
    return view, answer, r


def _written(monkeypatch) -> dict[str, bytes]:
    """The image files written for the turns (path: bytes), read as the CLI gets them (the fake CLI refuses a
    --file that does not exist, and the files are removed after the turn)."""
    out: dict[str, bytes] = {}
    real = discussion._materialise

    def spy(ctx, msg_id, images):
        paths = real(ctx, msg_id, images)
        out.update({p: Path(p).read_bytes() for p in paths})
        return paths
    monkeypatch.setattr(discussion, "_materialise", spy)
    return out


async def test_documents_and_images_reach_the_agent_in_order_and_are_shown_by_name_and_type(api, settings, monkeypatch):
    written = _written(monkeypatch)
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    _files()
    _queue(REPLY)
    big = "".join(f"line {n}: the reviewer checks every claim.\n" for n in range(2800))  # ~120 KiB: on stdin
    items = [doc("brief.md", "# Brief\nAnswer from the wiki."), image("sketch.png", PNG, "image/png"),
             doc("rules.json", '{"steps": ["answer", "check"]}', "application/json"),
             image("photo.jpg", JPEG, "image/jpeg"), doc("long notes.txt", big, "text/plain"),
             image("../../etc/flow.webp", WEBP, "image/webp")]
    view, a, _ = await _send(h, t, "Build what these show", start, items)
    assert a["status"] == "done", a
    files = _files()
    assert [Path(f).name for f in files] == ["02-sketch.png", "04-photo.jpg", "06-etc_flow.webp"]
    assert [written[f] for f in files] == [PNG, JPEG, WEBP] and not any(Path(f).exists() for f in files)
    prompt = (_state() / "opencode_last_prompt").read_text()
    assert len(prompt.encode()) > 100_000 and big in prompt  # the whole document, nothing cut
    at = [prompt.index(s) for s in ("Input 1: brief.md (text/markdown)", "# Brief\nAnswer from the wiki.",
                                    "Input 2: sketch.png (image/png): the image attached to this turn as the file 02-sketch.png",
                                    "Input 3: rules.json (application/json)", '{"steps": ["answer", "check"]}',
                                    "Input 4: photo.jpg", "Input 5: long notes.txt", "Input 6: _.._etc_flow.webp")]
    assert at == sorted(at) and prompt.index("Build what these show") < at[0]
    author = view["messages"][-2]
    assert author["items"] == [{"name": "brief.md", "mediaType": "text/markdown"},
                               {"name": "sketch.png", "mediaType": "image/png"},
                               {"name": "rules.json", "mediaType": "application/json"},
                               {"name": "photo.jpg", "mediaType": "image/jpeg"},
                               {"name": "long notes.txt", "mediaType": "text/plain"},
                               {"name": "_.._etc_flow.webp", "mediaType": "image/webp"}]
    shown = json.dumps(view)
    assert "items" not in author["meta"] and "data_url" not in shown and "Answer from the wiki" not in shown
    assert "items" not in a and _inputs_left(settings) == []  # (the turn's files are removed after it)
    # kept in the store itself (its blob table), no file beside it
    store = _host(api).path
    assert not Path(str(store) + ".attachments").exists() and _blobs(api) >= 6
    # inputs only; then a message without inputs attaches none (the history names the earlier ones)
    _queue(REPLY)
    view, a, _ = await _send(h, t, "", start, [image("only.png", PNG, "image/png")])
    assert a["status"] == "done", a
    assert view["messages"][-2]["text"] == "" and view["messages"][-2]["items"] == [{"name": "only.png", "mediaType": "image/png"}]
    assert len(_files()) == 1 and "(no text: see the inputs below)" in (_state() / "opencode_last_prompt").read_text()
    _queue(REPLY)
    _, a = await _say(h, t, "And now?", workflow=start)
    assert a["status"] == "done" and _files() == []
    prompt = (_state() / "opencode_last_prompt").read_text()
    assert "sent with that message: brief.md (text/markdown), sketch.png (image/png)" in prompt
    assert "Answer from the wiki" not in prompt and "Input 1:" not in prompt
    # another discussion of the same workflow never gets them
    t2 = await _thread(h, root)
    _queue(REPLY)
    _, a = await _say(h, t2, "Hello", workflow=start)
    assert a["status"] == "done" and _files() == [] and "sketch.png" not in (_state() / "opencode_last_prompt").read_text()


async def test_a_retry_and_an_automatic_repair_send_the_inputs_again_and_a_replay_stores_nothing_more(api, settings):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    _files()
    (_state() / "opencode_replies.json").write_text(json.dumps([{"fail": "the provider is down"},
                                                                "```json\n" + json.dumps(REPLY) + "\n```"]))
    items = [doc("a.md", "Use two steps."), image("a.png", PNG, "image/png")]
    body = {"text": "Like this", "workflow": start, "model_choice": LIVE, "requestId": "in-1", "items": items}
    r = await h.ok("post", f"/discussions/threads/{t}/messages", body, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "failed" and "the provider is down" in a["error"]
    first = [Path(f).name for f in _files()]
    assert first == ["02-a.png"]
    await h.ok("post", f"/discussions/messages/{r['answer']}/retry", {}, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a
    files = _files()
    assert [Path(f).name for f in files] == first and "Use two steps." in (_state() / "opencode_last_prompt").read_text()
    blobs = _blobs(api)
    again = await h.ok("post", f"/discussions/threads/{t}/messages", body, status=(202,))
    assert again["replayed"] is True and again["answer"] == r["answer"]
    assert _blobs(api) == blobs and len((await h.ok("get", f"/discussions/threads/{t}"))["messages"]) == 2
    # a design that does not validate is sent back with its problems: every attempt has the inputs
    broken = {"reply": "Here.", "design": {"agents": [], "workflow": wiki_graph()}}  # its Agents are never declared
    _queue(broken, design())
    turns = (_state() / "opencode_turns.jsonl").read_text().count("\n")
    _, a, _ = await _send(h, t, "Design it", start, [doc("plan.md", "Answer, then check."),
                                                     image("flow.png", PNG, "image/png")], mode="propose")
    assert a["status"] == "done" and a["proposal"]["valid"] is True, a
    assert len(a["meta"]["attempts"]) == 2
    prompts = [json.loads(x)["prompt"] for x in (_state() / "opencode_turns.jsonl").read_text().splitlines()[turns:]]
    assert len(prompts) == 2 and all("Answer, then check." in x and "02-flow.png" in x for x in prompts)
    assert "Its design has these problems" in prompts[1]
    assert [Path(f).name for f in _files()] == ["02-flow.png", "02-flow.png"] and _inputs_left(settings) == []


async def test_an_input_no_longer_stored_refuses_the_turn_instead_of_being_left_out(api, settings):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    (_state() / "opencode_replies.json").write_text(json.dumps([{"fail": "the provider is down"}]))
    r = await h.ok("post", f"/discussions/threads/{t}/messages",
                   {"text": "Like this", "workflow": start, "model_choice": LIVE,
                    "items": [doc("a.md", "notes"), image("a.png", PNG, "image/png")]}, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "failed"

    def lose(db):  # (the blob table refuses a DELETE: the message's record names content the store does not hold)
        meta = service.loads(db.execute("SELECT meta FROM copilot_message WHERE msg_id=?", (r["author"],)).fetchone()[0])
        meta["items"][1]["digest"] = "0" * 64
        db.execute("UPDATE copilot_message SET meta=? WHERE msg_id=?", (service.canonical(meta), r["author"]))
    _host(api).session.write(lose)
    jobs = _jobs(api)
    got = await api.post(f"{h.base}/discussions/messages/{r['answer']}/retry", json={})
    assert got.status_code == 409, got.text
    err = got.json()["error"]
    assert err["code"] == "input_missing" and "input 2 of this message (a.png)" in err["message"]
    assert _jobs(api) == jobs and (await h.ok("get", f"/discussions/threads/{t}"))["messages"][1]["status"] == "failed"
    # the turn itself (an answer whose input went missing after it was sent) fails with the same reason
    actor = _host(api).session.read(service.principal_for_token, None)
    try:
        _host(api).session.read(discussion.build_prompt, actor, r["answer"])
        raise AssertionError("the prompt was built without the input")
    except service.ApiError as exc:
        assert exc.code == "input_missing"


async def test_a_message_that_is_not_stored_leaves_no_input_behind(api, settings, monkeypatch):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    blobs = _blobs(api)

    def boom(choice):
        raise RuntimeError("the store write failed")
    with monkeypatch.context() as m:
        m.setattr(discussion, "_agent_meta", boom)  # (after the author's inputs are written, same transaction)
        try:
            r = await api.post(f"{h.base}/discussions/threads/{t}/messages",
                               json={"text": "x", "workflow": start, "model_choice": LIVE,
                                     "items": [image("lost.png", picture("PNG", (1, 2, 3)), "image/png"),
                                               doc("lost.md", "lost")]})
            assert r.status_code == 500, r.text
        except RuntimeError as exc:  # (the test client raises what the app did not handle)
            assert "the store write failed" in str(exc)
    assert _blobs(api) == blobs and (await h.ok("get", f"/discussions/threads/{t}"))["messages"] == []
    assert _inputs_left(settings) == []


async def test_inputs_that_are_not_valid_are_refused_before_anything_is_stored(api, settings):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    blobs = _blobs(api)
    header_only = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    cases = [
        [image("fake.png", header_only, "image/png")],
        [image("a.png", JPEG, "image/png")],
        [image("a.gif", b"GIF89a" + b"\x00" * 10, "image/gif")],
        [doc("bad.json", "{not json", "application/json")],
        [doc("big.txt", "x" * (128 * 1024 + 1), "text/plain")],
        [doc("a.md", "ok")] * 33,
        {"name": "a.md"},
        [{"name": "a.png", "mediaType": "image/png", "text": "x", "data_url": "data:image/png;base64,AA=="}],
    ]
    for items in cases:
        r = await api.post(f"{h.base}/discussions/threads/{t}/messages",
                           json={"text": "look", "workflow": start, "model_choice": LIVE, "items": items})
        assert r.status_code == 400 and r.json()["error"]["location"].startswith("items"), r.text[:300]
    r = await api.post(f"{h.base}/discussions/threads/{t}/messages",
                       json={"text": "", "workflow": start, "model_choice": LIVE, "items": []})
    assert r.status_code == 400 and r.json()["error"]["location"] == "text"
    assert (await h.ok("get", f"/discussions/threads/{t}"))["messages"] == [] and _blobs(api) == blobs


async def test_codex_and_antigravity_receive_the_inputs_in_order_too(api, settings):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    items = [image("first.png", PNG, "image/png"), doc("middle.md", "The middle document."),
             image("last.webp", WEBP, "image/webp")]
    (_state() / "codex_replies.json").write_text(json.dumps(["```json\n" + json.dumps(REPLY) + "\n```"]))
    _, a, _ = await _send(h, await _thread(h, root), "Codex, look", start, items, choice=CODEX)
    assert a["status"] == "done", a
    call = json.loads((_state() / "codex_calls.log").read_text().splitlines()[-1])
    assert [Path(x.split("=", 1)[1]).name for x in call if x.startswith("--image=")] == ["01-first.png", "03-last.webp"]
    prompt = (_state() / "codex_last_prompt").read_text()
    assert prompt.index("01-first.png") < prompt.index("The middle document.") < prompt.index("03-last.webp")
    # Antigravity has no image option: the prompt names the files, in order (its echo is no JSON: the turn fails)
    _, a, _ = await _send(h, await _thread(h, root), "Antigravity, look", start, items, choice=AGY)
    prompt = (_state() / "agy_last_prompt").read_text()
    named = prompt.split("Attached images (open them with your file tools): ", 1)[1].split(", ")
    assert [Path(x.strip()).name for x in named] == ["01-first.png", "03-last.webp"] and "The middle document." in prompt
    assert _inputs_left(settings) == []


def _server_mode(api, monkeypatch) -> None:
    """The app's OpenCode reports server mode (agents.opencode.server_url), whose turns send the prompt text only."""
    from dataclasses import replace

    reg = _ctx(api).providers
    real = reg.capabilities

    async def caps(name):
        c = await real(name)
        return replace(c, mode="server") if name == "opencode" else c
    monkeypatch.setattr(reg, "capabilities", caps)


async def test_an_agent_that_cannot_receive_images_is_refused_before_anything_is_asked(api, settings, monkeypatch):
    """OpenCode in server mode: a message with images, and the retry of one, are refused before a job is enqueued
    (nothing stored, the failed answer stays failed); another agent receives them; documents alone still go."""
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    (_state() / "opencode_replies.json").write_text(json.dumps([{"fail": "the provider is down"}]))
    await h.ok("post", f"/discussions/threads/{t}/messages",
               {"text": "Like this", "workflow": start, "model_choice": LIVE,
                "items": [image("a.png", PNG, "image/png")]}, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "failed"
    _server_mode(api, monkeypatch)
    opts = {x["name"]: x for x in (await h.ok("get", "/discussions"))["providers"]}
    assert opts["opencode"]["images"] is False and opts["codex"]["images"] is True
    jobs, blobs = await _jobs_and_blobs(api)
    made = _sessions_made(monkeypatch)
    sessions = _sessions(api)
    t2 = await _thread(h, root)
    pics = [doc("a.md", "notes"), image("b.png", picture("PNG", (9, 9, 9)), "image/png")]
    # every way of choosing the agent of a new discussion: the preferences, model_choice, agent_config
    for how in ({}, {"model_choice": LIVE}, {"model_choice": {**LIVE, "model": "fake/other"}},
                {"agent_config": {"provider": "opencode", "model": "fake/other"}}):
        refused = await api.post(f"{h.base}/discussions/threads/{t2}/messages",
                                 json={"text": "", "workflow": start, "items": pics, **how})
        assert refused.status_code == 409, (how, refused.text)
        err = refused.json()["error"]
        assert err["code"] == "images_unsupported" and "server mode" in err["message"] and err["location"] == "items"
    assert (await h.ok("get", f"/discussions/threads/{t2}"))["messages"] == []
    for how in ({}, {"model_choice": {**LIVE, "model": "fake/other"}}):  # its own session, or a new one
        again = await api.post(f"{h.base}/discussions/messages/{a['message']}/retry", json=how)
        assert again.status_code == 409 and again.json()["error"]["location"] == "items", again.text
    m = (await h.ok("get", f"/discussions/threads/{t}"))["messages"][1]
    assert m["status"] == "failed" and "the provider is down" in m["error"] and m["job_id"] is None
    assert await _jobs_and_blobs(api) == (jobs, blobs)
    assert made == [] and _sessions(api) == sessions  # no session in the app, none asked of the agent's server
    # the retry with an agent that takes them: the image goes with it
    (_state() / "codex_replies.json").write_text(json.dumps(["```json\n" + json.dumps(REPLY) + "\n```"]))
    await h.ok("post", f"/discussions/messages/{a['message']}/retry", {"model_choice": CODEX}, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a
    call = json.loads((_state() / "codex_calls.log").read_text().splitlines()[-1])
    assert [Path(x.split("=", 1)[1]).name for x in call if x.startswith("--image=")] == ["01-a.png"]
    # documents alone still go to OpenCode (in the prompt)
    _queue(REPLY)
    _, b, _ = await _send(h, t2, "", start, [doc("only.md", "Only words here.")])
    assert b["status"] == "done", b
    assert "Only words here." in (_state() / "opencode_last_prompt").read_text()


def _sessions(api) -> int:
    from backend.app.models import AgentSession

    with _ctx(api).db.read() as s:
        return s.query(AgentSession).count()


def _sessions_made(monkeypatch) -> list[str]:
    """The providers sessions are created for from now on (in the app, and on the agent's server when it makes them
    at once)."""
    from backend.app.sessions import SessionService

    out: list[str] = []
    real = SessionService._create_for_provider

    async def spy(self, provider, display_name):
        out.append(provider)
        return await real(self, provider, display_name)
    monkeypatch.setattr(SessionService, "_create_for_provider", spy)
    return out


async def _jobs_and_blobs(api) -> tuple[int, int]:
    return _jobs(api), _blobs(api)


async def test_the_turns_image_files_are_gone_before_its_result_is_recorded(api, settings, monkeypatch):
    """Whoever sees the answer done or failed never sees its image files still there."""
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    seen: list[tuple[str, bool]] = []
    real = discussion._finish

    def spy(db, msg_id, status, *rest):
        seen.append((status, discussion._inputs_dir(_ctx(api), msg_id).exists()))
        return real(db, msg_id, status, *rest)
    monkeypatch.setattr(discussion, "_finish", spy)
    (_state() / "opencode_replies.json").write_text(json.dumps([{"fail": "the provider is down"},
                                                                "```json\n" + json.dumps(REPLY) + "\n```"]))
    _, a, r = await _send(h, t, "Look", start, [image("a.png", PNG, "image/png")])
    assert a["status"] == "failed" and _inputs_left(settings) == []
    await h.ok("post", f"/discussions/messages/{r['answer']}/retry", {}, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done" and _inputs_left(settings) == []
    assert seen == [("failed", False), ("done", False)]


async def test_image_files_left_by_an_interrupted_turn_are_removed_at_startup(running_app, settings):
    left = Path(settings.state_dir) / "workflow-sandbox" / "discussion-inputs"
    (left / "cm_interrupted").mkdir(parents=True)
    (left / "cm_interrupted" / "01-a.png").write_bytes(PNG)
    (left / "stray").write_bytes(b"x")
    keep = Path(settings.state_dir) / "workflow-sandbox" / "discussions" / "th_kept"
    keep.mkdir(parents=True)
    h = await running_app()
    assert list(left.iterdir()) == [] and keep.is_dir()  # (the discussions' own folders stay)
    await h.stop()


async def test_skips_running_turns_when_cleaning(settings):
    from types import SimpleNamespace

    d = Path(settings.state_dir) / "workflow-sandbox" / "discussion-inputs"
    for m in ("cm_running", "cm_old"):
        (d / m).mkdir(parents=True)
    discussion.RUNNING.add("cm_running")
    try:
        assert discussion.clean_inputs(SimpleNamespace(settings=settings)) == 1
    finally:
        discussion.RUNNING.discard("cm_running")
    assert [x.name for x in d.iterdir()] == ["cm_running"]


async def test_a_discussion_of_inputs_only_is_listed_by_their_names(api, settings):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    _queue(REPLY)
    _, a, _ = await _send(h, t, "", start, [image("sketch.png", PNG, "image/png"), doc("brief.md", "notes")])
    assert a["status"] == "done", a
    t2 = await _thread(h, root)
    _queue(REPLY)
    _, a = await _say(h, t2, "With words", workflow=start)
    t3 = await _thread(h, root)
    listed = {x["thread"]: x["first"] for x in (await h.ok("get", f"/workflows/{root}/discussions"))["threads"]}
    assert listed[t] == "sketch.png, brief.md" and listed[t2] == "With words" and listed[t3] == ""


class _Counting:
    """A store connection that counts the statements run through it."""

    def __init__(self, db):
        self.db, self.n = db, 0

    def execute(self, *a):
        self.n += 1
        return self.db.execute(*a)

    def __getattr__(self, k):
        return getattr(self.db, k)


async def test_the_discussion_list_takes_the_same_queries_however_many_discussions(api, settings):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    host = _host(api)
    actor = host.session.read(service.principal_for_token, None)

    def statements():
        def run(db):
            c = _Counting(db)
            discussion.list_threads(c, actor, root)
            return c.n
        return host.session.read(run)
    t = await _thread(h, root)
    _queue(REPLY)
    await _send(h, t, "", start, [image("a.png", PNG, "image/png")])
    one = statements()
    for text in ("Second", "Third"):
        _queue(REPLY)
        await _say(h, await _thread(h, root), text, workflow=start)
    await _thread(h, root)
    assert statements() == one
    listed = [x["first"] for x in (await h.ok("get", f"/workflows/{root}/discussions"))["threads"]]
    assert sorted(listed) == ["", "Second", "Third", "a.png"]


def test_cleaning_logs_what_it_cannot_remove_and_counts_only_what_it_removed(settings, monkeypatch, caplog):
    import shutil
    from types import SimpleNamespace

    d = Path(settings.state_dir) / "workflow-sandbox" / "discussion-inputs"
    for m in ("cm_stuck", "cm_old"):
        (d / m).mkdir(parents=True)
        (d / m / "01-a.png").write_bytes(PNG)
    (d / "stray").write_bytes(b"x")
    real = shutil.rmtree

    def rmtree(path, *a, **k):
        if Path(path).name == "cm_stuck":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *a, **k)
    monkeypatch.setattr(shutil, "rmtree", rmtree)
    with caplog.at_level("WARNING", logger=discussion.log.name):
        assert discussion.clean_inputs(SimpleNamespace(settings=settings)) == 2
    assert [x.name for x in d.iterdir()] == ["cm_stuck"]
    assert any("cm_stuck" in r.getMessage() and "Permission denied" in r.getMessage() for r in caplog.records)


def test_a_turns_cleanup_logs_what_it_cannot_remove_and_says_nothing_when_already_removed(settings, caplog):
    from types import SimpleNamespace

    ctx = SimpleNamespace(settings=settings)
    d = discussion._inputs_dir(ctx, "cm_locked")
    with caplog.at_level("WARNING", logger=discussion.log.name):
        discussion._drop_inputs(ctx, "cm_absent")  # (never written, or already removed)
        assert caplog.records == []
        discussion._materialise(ctx, "cm_locked", [("01-a.png", PNG)])
        d.chmod(0o500)  # (its file can no longer be removed)
        try:
            discussion._drop_inputs(ctx, "cm_locked")
            warned = [r.getMessage() for r in caplog.records]
            assert len(warned) == 1 and "01-a.png" in warned[0] and "Permission denied" in warned[0], warned
            assert (d / "01-a.png").read_bytes() == PNG
            # the next attempt of that answer refuses to mix its files with the earlier ones
            try:
                discussion._materialise(ctx, "cm_locked", [("01-b.png", JPEG)])
                raise AssertionError("an earlier attempt's files were kept")
            except RuntimeError as exc:
                assert "could not be removed" in str(exc)
            assert sorted(x.name for x in d.iterdir()) == ["01-a.png"]
        finally:
            d.chmod(0o700)
        caplog.clear()
        discussion._drop_inputs(ctx, "cm_locked")
        assert not d.exists() and caplog.records == []
        discussion._drop_inputs(ctx, "cm_locked")  # (the turn's last step removes it again: nothing to say)
        assert caplog.records == []


async def test_a_replay_while_the_original_is_still_pending_returns_the_original(api, settings, monkeypatch):
    """The receipt is checked before the discussion is found busy or an agent chosen: the same request again gets
    the original 202 (replayed), the same requestId with other data is a conflict, a new message waits its turn."""
    import asyncio

    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    asked, release = asyncio.Event(), asyncio.Event()
    real = discussion._ask

    async def held(*a, **k):  # (the agent has answered; the answer is not recorded until the checks are done)
        out = await real(*a, **k)
        asked.set()
        await release.wait()
        return out
    monkeypatch.setattr(discussion, "_ask", held)
    _queue(REPLY)
    body = {"text": "Like this", "workflow": start, "model_choice": LIVE, "requestId": "pending-1",
            "items": [doc("a.md", "notes"), image("a.png", PNG, "image/png")]}
    try:
        first = await api.post(f"{h.base}/discussions/threads/{t}/messages", json=body)
        assert first.status_code == 202, first.text
        r = first.json()
        await asyncio.wait_for(asked.wait(), 60)
        assert (await h.ok("get", f"/discussions/threads/{t}"))["messages"][1]["status"] == "pending"
        blobs, jobs, sessions = _blobs(api), _jobs(api), _sessions(api)
        with monkeypatch.context() as m:
            async def no_choice(*a, **k):
                raise AssertionError("a replay chose an agent")
            m.setattr(discussion, "choose", no_choice)
            again = await api.post(f"{h.base}/discussions/threads/{t}/messages", json=body)
            assert again.status_code == 202, again.text
            assert again.json() == {**r, "replayed": True}
            changed = await api.post(f"{h.base}/discussions/threads/{t}/messages",
                                     json={**body, "items": [doc("a.md", "other notes"), body["items"][1]]})
            assert changed.status_code == 409 and changed.json()["error"]["code"] == "request_conflict", changed.text
        new = await api.post(f"{h.base}/discussions/threads/{t}/messages", json={**body, "requestId": "pending-2"})
        assert new.status_code == 409 and new.json()["error"]["code"] == "discussion_busy", new.text
        view = await h.ok("get", f"/discussions/threads/{t}")
        assert len(view["messages"]) == 2 and view["messages"][1]["status"] == "pending"
        assert (_blobs(api), _jobs(api), _sessions(api)) == (blobs, jobs, sessions)
    finally:
        release.set()
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done" and a["message"] == r["answer"], a
    # once answered, the replay still gives the original response, and stores nothing
    again = await api.post(f"{h.base}/discussions/threads/{t}/messages", json=body)
    assert again.status_code == 202 and again.json() == {**r, "replayed": True}
    assert len((await h.ok("get", f"/discussions/threads/{t}"))["messages"]) == 2 and _blobs(api) == blobs


async def test_a_text_only_message_keeps_the_receipt_of_earlier_versions(api, settings):
    """A message without inputs is compared as before inputs existed: a receipt kept by an earlier version (its
    digest without `items`) still matches a replay, with or without an empty `items`."""
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    host = _host(api)
    actor = host.session.read(service.principal_for_token, None)
    body = {"text": "Plain words", "mode": "discuss", "workflow": start, "model_choice": LIVE, "requestId": "legacy-1"}
    base = discussion._body_of(start)
    legacy = service.digest_of({**service.strip_key(body), "workflow": service.digest_of(base)})  # (before inputs)
    _queue(REPLY)
    r = await h.ok("post", f"/discussions/threads/{t}/messages", body, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a
    kept = host.session.read(lambda db: db.execute(
        "SELECT digest FROM request_receipt WHERE actor=? AND scope=? AND request_key=?",
        (actor, "discussion.turn:" + t, "legacy-1")).fetchone()[0])
    assert kept == legacy
    for replay in (body, {**body, "items": []}):
        again = await h.ok("post", f"/discussions/threads/{t}/messages", replay, status=(202,))
        assert again == {**r, "replayed": True}
    # a receipt written by an earlier version (the same digest) is replayed, not refused
    def legacy_receipt(db):
        db.execute("INSERT INTO request_receipt(actor,scope,request_key,digest,response,seq) VALUES(?,?,?,?,?,?)",
                   (actor, "discussion.turn:" + t, "legacy-2", service.digest_of(
                       {**service.strip_key({**body, "requestId": "legacy-2"}), "workflow": service.digest_of(base)}),
                    service.canonical(r), service.tick(db)))
    host.session.write(legacy_receipt)
    again = await h.ok("post", f"/discussions/threads/{t}/messages", {**body, "requestId": "legacy-2"}, status=(202,))
    assert again == {**r, "replayed": True}
    assert len((await h.ok("get", f"/discussions/threads/{t}"))["messages"]) == 2


def _read_after_write(api, monkeypatch, fn_name: str) -> list[list[dict]]:
    """The thread as a concurrent reader sees it the moment the store write `fn_name` commits, before the route
    goes on (what a GET between the two would get)."""
    host = _host(api)
    real = host.session.write
    seen: list[list[dict]] = []

    def write(fn, *a, **k):
        out = real(fn, *a, **k)
        if getattr(fn, "__name__", "") == fn_name and isinstance(out, dict) and "thread" in out:
            actor = host.session.read(service.principal_for_token, None)
            seen.append(host.session.read(discussion.thread_view, actor, out["thread"])["messages"])
        return out
    monkeypatch.setattr(host.session, "write", write)
    return seen


async def test_a_new_or_retried_answer_is_never_read_as_interrupted_before_the_route_returns(api, settings, monkeypatch):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    seen = _read_after_write(api, monkeypatch, "add_turn")
    (_state() / "opencode_replies.json").write_text(json.dumps([{"fail": "the provider is down"},
                                                                "```json\n" + json.dumps(REPLY) + "\n```"]))
    r = await h.ok("post", f"/discussions/threads/{t}/messages",
                   {"text": "Look", "workflow": start, "model_choice": LIVE, "items": [image("a.png", PNG, "image/png")]},
                   status=(202,))
    assert len(seen) == 1 and seen[0][1]["message"] == r["answer"]
    assert seen[0][1]["status"] == "pending" and seen[0][1]["error"] is None, seen[0][1]
    _, a = await _wait(h, t, 2)
    assert a["status"] == "failed" and "the provider is down" in a["error"]
    seen = _read_after_write(api, monkeypatch, "retry_turn")
    await h.ok("post", f"/discussions/messages/{r['answer']}/retry", {}, status=(202,))
    assert len(seen) == 1 and seen[0][1]["status"] == "pending" and seen[0][1]["error"] is None, seen[0][1]
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a


def _answer_row(api, msg_id: str) -> dict:
    return _host(api).session.read(lambda db: dict(db.execute("SELECT * FROM copilot_message WHERE msg_id=?",
                                                              (msg_id,)).fetchone()))


async def test_a_snapshot_taken_before_the_answer_ends_still_reads_it_as_pending(api, settings, monkeypatch):
    """The answering process is recorded with the pending answer: a read whose snapshot was taken while it was
    pending, and that is shown after its turn has ended (its in-process marks gone), still shows it pending, never
    interrupted. A pending answer of another process, or of an earlier version (no process recorded), was."""
    import asyncio

    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    asked, release = asyncio.Event(), asyncio.Event()
    real = discussion._ask

    async def held(*a, **k):
        out = await real(*a, **k)
        asked.set()
        await release.wait()
        return out
    monkeypatch.setattr(discussion, "_ask", held)
    _queue(REPLY)
    try:
        r = await h.ok("post", f"/discussions/threads/{t}/messages",
                       {"text": "Look", "workflow": start, "model_choice": LIVE,
                        "items": [image("a.png", PNG, "image/png")]}, status=(202,))
        await asyncio.wait_for(asked.wait(), 60)
        snap = _answer_row(api, r["answer"])
        assert snap["status"] == "pending"
    finally:
        release.set()
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a
    for _ in range(400):  # (the turn's last step comes after its result is recorded)
        if r["answer"] not in discussion.RUNNING:
            break
        await asyncio.sleep(0.01)
    assert r["answer"] not in discussion.RUNNING
    late = discussion._message_view(snap)
    assert late["status"] == "pending" and late["error"] is None, late
    assert "process" not in _answer_row(api, r["answer"])["meta"]  # (an ended answer keeps no process)
    meta = service.loads(snap["meta"])
    for other in ({**meta, "process": "another-server"}, {k: v for k, v in meta.items() if k != "process"}):
        old = discussion._message_view({**snap, "meta": service.canonical(other)})
        assert old["status"] == "failed" and "interrupted" in old["error"], old


def _blocked_write(api, monkeypatch, fn_name: str):
    """Hold the store write `fn_name` (in its worker thread, before it runs) until `go` is set; `entered` is set once
    it is held, `committed` once it has returned."""
    import threading

    host = _host(api)
    real = host.session.write
    entered, go, committed = threading.Event(), threading.Event(), threading.Event()

    def write(fn, *a, **k):
        if getattr(fn, "__name__", "") != fn_name:
            return real(fn, *a, **k)
        entered.set()
        assert go.wait(60), "never released"
        out = real(fn, *a, **k)
        committed.set()
        return out
    monkeypatch.setattr(host.session, "write", write)
    return entered, go, committed


async def test_a_request_cancelled_while_its_write_is_held_still_has_its_answer_answered(api, settings, monkeypatch):
    """The client goes away (the request is cancelled) while the message's or retry's write waits: the write still
    commits and its answer is still asked, never left pending."""
    import asyncio

    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    (_state() / "opencode_replies.json").write_text(json.dumps([{"fail": "the provider is down"},
                                                                "```json\n" + json.dumps(REPLY) + "\n```"]))

    async def cancelled(fn_name, path, body):
        with monkeypatch.context() as m:
            entered, go, committed = _blocked_write(api, m, fn_name)
            req = asyncio.ensure_future(api.post(f"{h.base}{path}", json=body))
            try:
                assert await asyncio.to_thread(entered.wait, 60)
                req.cancel()
                got = await asyncio.gather(req, return_exceptions=True)
                assert isinstance(got[0], asyncio.CancelledError), got
            finally:
                go.set()
            # (the write has committed: what is read next is this request's pending answer or its result, never the
            # status from before it)
            assert await asyncio.to_thread(committed.wait, 60)
    await cancelled("add_turn", f"/discussions/threads/{t}/messages",
                    {"text": "Look", "workflow": start, "model_choice": LIVE, "items": [image("a.png", PNG, "image/png")]})
    _, a = await _wait(h, t, 2)
    assert a["status"] == "failed" and "the provider is down" in a["error"], a
    await cancelled("retry_turn", f"/discussions/messages/{a['message']}/retry", {})
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a
    assert len((await h.ok("get", f"/discussions/threads/{t}"))["messages"]) == 2


async def test_a_write_that_fails_stores_no_answer_and_keeps_a_failed_one_failed(api, settings, monkeypatch):
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)

    def boom(choice):
        raise RuntimeError("the store write failed")

    async def post(path, body):
        try:
            return (await api.post(f"{h.base}{path}", json=body)).status_code
        except RuntimeError as exc:  # (the test client raises what the app did not handle)
            assert "the store write failed" in str(exc)
            return 500
    with monkeypatch.context() as m:
        m.setattr(discussion, "_agent_meta", boom)  # (in the transaction that adds the pending answer)
        assert await post(f"/discussions/threads/{t}/messages",
                          {"text": "x", "workflow": start, "model_choice": LIVE, "items": [doc("a.md", "a")]}) == 500
    assert (await h.ok("get", f"/discussions/threads/{t}"))["messages"] == []
    (_state() / "opencode_replies.json").write_text(json.dumps([{"fail": "the provider is down"}]))
    r = await h.ok("post", f"/discussions/threads/{t}/messages", {"text": "x", "workflow": start, "model_choice": LIVE},
                   status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "failed"
    with monkeypatch.context() as m:
        m.setattr(discussion, "_agent_meta", boom)
        assert await post(f"/discussions/messages/{r['answer']}/retry", {}) == 500
    m2 = (await h.ok("get", f"/discussions/threads/{t}"))["messages"][1]
    assert m2["status"] == "failed" and "the provider is down" in m2["error"]
    # and the answer can be asked again
    _queue(REPLY)
    await h.ok("post", f"/discussions/messages/{r['answer']}/retry", {}, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a


async def test_an_answer_whose_result_cannot_be_recorded_reads_as_interrupted_and_is_retried_without_a_restart(
        api, settings, monkeypatch, caplog):
    """The reply, and then the failure, both fail to be written: the attempt is lost, the answer reads as interrupted
    (not pending for ever, the discussion not busy) in the same process, and a retry (a new attempt) answers it."""
    import asyncio

    monkeypatch.setattr(discussion, "LOST", set())  # (this test's lost attempts only)
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    real = discussion._finish
    tries: list[str] = []

    def broken(db, msg_id, status, *rest):
        tries.append(status)
        raise RuntimeError("the store is read-only")
    _queue(REPLY)
    with monkeypatch.context() as m, caplog.at_level("WARNING", logger=discussion.log.name):
        m.setattr(discussion, "_finish", broken)
        r = await h.ok("post", f"/discussions/threads/{t}/messages",
                       {"text": "Look", "workflow": start, "model_choice": LIVE,
                        "items": [image("a.png", PNG, "image/png")]}, status=(202,))
        _, a = await _wait(h, t, 2)
        assert tries == ["done", "failed"]
    assert any("could not be recorded" in x.getMessage() and r["answer"] in x.getMessage() for x in caplog.records)
    assert a["status"] == "failed" and a["error"] == "the answer could not be recorded: send it again", a
    raw = service.loads(_answer_row(api, r["answer"])["meta"])
    assert _answer_row(api, r["answer"])["status"] == "pending" and raw["attempt"] in discussion.LOST
    assert raw["process"] == discussion.PROCESS  # (of this process: no restart)
    for _ in range(400):  # (its turn's last step, after the result it could not record)
        if r["answer"] not in discussion.RUNNING:
            break
        await asyncio.sleep(0.01)
    assert r["answer"] not in discussion.RUNNING and not _inputs_left(settings)
    # not busy: the retry is a new attempt of this process, with the message's image again, and its result is recorded
    _files()
    _queue(REPLY)
    await h.ok("post", f"/discussions/messages/{r['answer']}/retry", {}, status=(202,))
    _, a = await _wait(h, t, 2)
    assert a["status"] == "done" and a["text"] == REPLY["reply"], a
    assert "attempt" not in a["meta"] and [Path(f).name for f in _files()] == ["01-a.png"]
    # another message of the discussion is not refused as busy either
    _queue(REPLY)
    _, b = await _say(h, t, "And now?", workflow=start)
    assert b["status"] == "done", b
    assert real is discussion._finish


async def test_a_project_is_removed_once_its_discussions_answers_are_interrupted_or_lost_but_not_while_live(
        api, settings, monkeypatch):
    import asyncio

    monkeypatch.setattr(discussion, "LOST", set())
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    host = _host(api)
    asked, release = asyncio.Event(), asyncio.Event()
    real = discussion._ask

    async def held(*a, **k):
        out = await real(*a, **k)
        asked.set()
        await release.wait()
        return out
    _queue(REPLY)
    with monkeypatch.context() as m:
        m.setattr(discussion, "_ask", held)
        try:
            r = await h.ok("post", f"/discussions/threads/{t}/messages",
                           {"text": "Look", "workflow": start, "model_choice": LIVE}, status=(202,))
            await asyncio.wait_for(asked.wait(), 60)
            busy = await api.post(f"{h.base}/projects/{p}/remove", json={"confirm": p})
            assert busy.status_code == 409 and busy.json()["error"]["code"] == "project_busy", busy.text
        finally:
            release.set()
        _, a = await _wait(h, t, 2)
    assert a["status"] == "done", a
    row = _answer_row(api, r["answer"])
    live = {**service.loads(row["meta"]), "process": discussion.PROCESS, "attempt": "att-1"}

    def pending(meta):
        def put(db):
            db.execute("UPDATE copilot_message SET status='pending', meta=? WHERE msg_id=?",
                       (service.canonical(meta), r["answer"]))
        host.session.write(put)
        return host.session.read(discussion.answering, p)
    assert pending(live) is True
    assert pending({**live, "process": "another-server"}) is False  # (interrupted: the server restarted)
    assert pending({k: v for k, v in live.items() if k not in ("process", "attempt")}) is False  # (an earlier version)
    assert pending(live) is True
    discussion.LOST.add("att-1")  # (its result could not be recorded)
    assert host.session.read(discussion.answering, p) is False
    await h.ok("post", f"/projects/{p}/remove", {"confirm": p})


async def test_repeated_inputs_of_every_kind_reach_the_agent_each_in_its_own_place(api, settings, monkeypatch):
    written = _written(monkeypatch)
    h, p, root = await _blank(api, settings)
    start = await _working_copy(h, root)
    t = await _thread(h, root)
    _files()
    _queue(REPLY)
    same = doc("same.md", "# Same\n")
    items = [image("a.png", PNG, "image/png"), same, image("a.png", PNG, "image/png"),
             doc("cfg.yaml", "steps: [a, b]\n", "application/x-yaml"), same,
             doc("tree.xml", "<tree><leaf/></tree>", "application/xml"), image("b.webp", WEBP, "image/webp"),
             doc("data.json", '[{"k": 1}]', "application/json"), image("a.png", PNG, "image/png")]
    view, a, _ = await _send(h, t, "", start, items)
    assert a["status"] == "done", a
    files = _files()
    assert [Path(f).name for f in files] == ["01-a.png", "03-a.png", "07-b.webp", "09-a.png"]
    assert [written[f] for f in files] == [PNG, PNG, WEBP, PNG]
    prompt = (_state() / "opencode_last_prompt").read_text()
    assert "The message comes with 9 inputs, in this order" in prompt
    heads = [f"Input {n}: {i['name']} ({i['mediaType']})" for n, i in enumerate(items, 1)]
    at = [prompt.index(s) for s in heads]
    assert at == sorted(at)
    assert prompt.count("# Same\n") == 2 and "steps: [a, b]" in prompt
    assert view["messages"][-2]["items"] == [{"name": i["name"], "mediaType": i["mediaType"]} for i in items]


def test_a_documents_marker_is_one_its_text_does_not_hold():
    digest = "ab" * 32
    assert discussion._marker(3, "plain", digest) == f"INPUT 3 {digest[:8]}"
    tricky = f"text with INPUT 3 {digest[:8]}>>> inside"
    tag = discussion._marker(3, tricky, digest)
    assert tag.startswith("INPUT 3 ") and tag not in tricky
    assert discussion._marker(3, tricky, digest) == tag  # (the same for every retry of the turn)
