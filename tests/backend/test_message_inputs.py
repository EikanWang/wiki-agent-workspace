"""Mixed ordered inputs (`items`: UTF-8 documents and pictures) of the shared discussions: wiki discussions, folder
chats, Diff questions and PR Development, with their transcripts, retries and the legacy `images`."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import pytest

from conftest import FAKES, Api, make_settings

from backend.app.models import Job

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def webp() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (2, 3), (200, 10, 10)).save(out, format="WEBP")
    return out.getvalue()


def pic(raw: bytes, mt: str, name: str = "") -> dict:
    return {"name": name, "mediaType": mt, "data_url": f"data:{mt};base64," + base64.b64encode(raw).decode()}


def doc(text: str, mt: str = "text/plain", name: str = "") -> dict:
    return {"name": name, "mediaType": mt, "text": text}


def mixed() -> list[dict]:
    """Documents and pictures interleaved, each type more than once."""
    return [doc("first note: café", "text/markdown", "notes.md"), pic(PNG, "image/png", "shot.png"),
            doc('{"a": [1, 2]}', "application/json", "data.json"), pic(webp(), "image/webp"),
            doc("second note"), pic(PNG, "image/png", "shot.png")]


async def ask(api: Api, d: dict, **body) -> dict:
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads",
                       json={"version_sha256": d["sha256"], "whole_document": True, **body})
    assert r.status_code == 201, r.text
    return r.json()


def message(threads: dict, tid: str, mid: str) -> dict:
    return next(m for t in threads["threads"] if t["id"] == tid for m in t["messages"] if m["id"] == mid)


async def test_a_question_sends_its_inputs_in_order_and_the_transcript_lists_them(running_app, fake_env: Path):
    h = await running_app()
    api = h.api
    d = await api.open_doc()
    out = await ask(api, d, question="compare these", items=mixed())
    tid, mid = out["thread_id"], out["message_id"]
    await api.wait_job(out["job_id"])
    with h.ctx.db.read() as s:
        j = s.get(Job, out["job_id"])
        prompt, context = j.prompt, json.loads(j.context_json)
    # the documents in full in the prompt, every input named at its position
    names = ["notes.md", "shot.png", "data.json", "image-4.webp", "document-5.txt", "shot.png"]
    at = [prompt.index(f"Input {n}: {name} (") for n, name in enumerate(names, 1)]
    assert at == sorted(at) and "compare these" in prompt[:at[0]]
    assert "first note: café" in prompt and '{"a": [1, 2]}' in prompt and "second note" in prompt
    assert prompt.index("first note: café") < prompt.index('{"a": [1, 2]}') < prompt.index("second note")
    # the pictures attached to the turn as files, in order
    files = [f"i-{mid}-01.png", f"i-{mid}-03.webp", f"i-{mid}-05.png"]
    assert [Path(p).name for p in context["attachments"]] == files
    assert [Path(f).name for f in (fake_env / "opencode_last_files").read_text().split()] == files
    assert f"the image attached to this turn as the file {files[1]}" in prompt
    # the transcript: Designer's {name, mediaType}, with kind, size and the attachment to show or open
    m = message(await api.threads(d["document_id"]), tid, mid)
    assert [(i["name"], i["mediaType"], i["kind"]) for i in m["items"]] == [
        ("notes.md", "text/markdown", "text"), ("shot.png", "image/png", "image"), ("data.json", "application/json", "text"),
        ("image-4.webp", "image/webp", "image"), ("document-5.txt", "text/plain", "text"), ("shot.png", "image/png", "image")]
    assert m["items"][0]["size"] == len("first note: café".encode()) and m["images"] == []
    got = await api.get(f"/api/v1/threads/{tid}/attachments/{m['items'][1]['attachment']}")
    assert got.status_code == 200 and got.content == PNG
    got = await api.get(f"/api/v1/threads/{tid}/attachments/{m['items'][0]['attachment']}")
    assert got.status_code == 200 and got.text == "first note: café" and got.headers["content-type"].startswith("text/plain")
    assert got.headers["x-content-type-options"] == "nosniff"
    assert (await api.get(f"/api/v1/threads/{tid}/attachments/i-{mid}-09.png")).status_code == 404
    # a reply with its own inputs: only those go with its turn; the conversation names the earlier ones
    (fake_env / "opencode_last_files").unlink()
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "and these?", "session_id": "new",
                                                                "items": [pic(PNG, "image/png", "b.png"), doc("third")]})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        j = s.get(Job, r.json()["job_id"])
        prompt = j.prompt
    assert [Path(f).name for f in (fake_env / "opencode_last_files").read_text().split()] == [f"i-{r.json()['message_id']}-00.png"]
    assert "Input 1: b.png (image/png)" in prompt and "third" in prompt and "first note: café" not in prompt
    assert "[with inputs, sent with that message: notes.md (text/markdown), shot.png (image/png)" in prompt


async def test_a_message_of_inputs_only_and_one_of_neither(api: Api):
    d = await api.open_doc()
    out = await ask(api, d, question="", items=[doc("only a note", name="n.txt")])
    await api.wait_job(out["job_id"])
    t = next(t for t in (await api.threads(d["document_id"]))["threads"] if t["id"] == out["thread_id"])
    assert t["messages"][0]["content"] == "" and [i["name"] for i in t["messages"][0]["items"]] == ["n.txt"]
    assert "(no text: see the inputs below)" in t["messages"][1]["content"]  # (the fake echoes the user message)
    r = await api.post(f"/api/v1/threads/{out['thread_id']}/messages", json={"items": [pic(PNG, "image/png")]})
    assert r.status_code == 201, r.text
    for body in ({"text": ""}, {"text": "", "items": []}, {}):
        r = await api.post(f"/api/v1/threads/{out['thread_id']}/messages", json=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR", r.text
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"version_sha256": d["sha256"], "whole_document": True})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_inputs_are_checked_as_studio_checks_them_before_anything_is_kept(api: Api):
    d = await api.open_doc()
    before = len((await api.threads(d["document_id"]))["threads"])
    cases = [
        ([doc("ok"), {"name": "x", "mediaType": "application/pdf", "text": "x"}], "unsupported_media_type", "items[1].mediaType"),
        ([doc("{nope", "application/json")], "invalid_document", "items[0].text"),
        ([pic(b"not a png", "image/png")], "invalid_image", "items[0].data_url"),
        ([doc("a")] * 33, "too_many_inputs", "items"),
        ("not a list", "invalid_input", "items"),
    ]
    for items, code, where in cases:
        r = await api.post(f"/api/v1/documents/{d['document_id']}/threads",
                           json={"version_sha256": d["sha256"], "whole_document": True, "question": "q", "items": items})
        assert r.status_code == 400, r.text
        assert (r.json()["error"]["code"], r.json()["error"]["location"]) == (code, where)
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads",
                       json={"version_sha256": d["sha256"], "whole_document": True, "question": "q", "items": [doc("a")],
                             "images": ["data:image/png;base64," + base64.b64encode(PNG).decode()]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "ITEMS_AND_IMAGES"
    assert len((await api.threads(d["document_id"]))["threads"]) == before


async def test_a_retry_sends_the_same_inputs_and_pictures_again(running_app, fake_env: Path):
    h = await running_app()
    api = h.api
    d = await api.open_doc()
    out = await ask(api, d, question="look [[fail:boom]]", items=[doc("keep me", name="k.txt"), pic(PNG, "image/png", "p.png")])
    await api.wait_job(out["job_id"])
    t = next(t for t in (await api.threads(d["document_id"]))["threads"] if t["id"] == out["thread_id"])
    r = await api.post(f"/api/v1/threads/{out['thread_id']}/retry", json={"message_id": t["messages"][1]["id"]})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        j = s.get(Job, r.json()["job_id"])
        prompt, context = j.prompt, json.loads(j.context_json)
    again = r.json()["message_id"]
    assert "Input 1: k.txt (text/plain)" in prompt and "keep me" in prompt
    assert [Path(p).name for p in context["attachments"]] == [f"i-{again}-01.png"]
    assert Path(context["attachments"][0]).read_bytes() == PNG
    m = message(await api.threads(d["document_id"]), out["thread_id"], again)
    assert [i["name"] for i in m["items"]] == ["k.txt", "p.png"]
    # legacy pasted pictures go with a retry too
    legacy = await ask(api, d, question="old [[fail:boom]]", images=["data:image/png;base64," + base64.b64encode(PNG).decode()])
    await api.wait_job(legacy["job_id"])
    t = next(t for t in (await api.threads(d["document_id"]))["threads"] if t["id"] == legacy["thread_id"])
    r = await api.post(f"/api/v1/threads/{legacy['thread_id']}/retry", json={"message_id": t["messages"][1]["id"]})
    await api.wait_job(r.json()["job_id"])
    m = message(await api.threads(d["document_id"]), legacy["thread_id"], r.json()["message_id"])
    assert m["images"] == [f"m-{r.json()['message_id']}-0.png"] and m["items"] == []
    # an input no longer stored refuses the retry instead of leaving it out
    stored = Path(h.ctx.documents.snapshots_dir) / "attachments" / out["thread_id"] / f"i-{again}-00.txt"
    stored.write_text("changed")
    t = next(t for t in (await api.threads(d["document_id"]))["threads"] if t["id"] == out["thread_id"])
    r = await api.post(f"/api/v1/threads/{out['thread_id']}/retry", json={"message_id": t["messages"][-1]["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", r.text


async def test_a_folder_chat_takes_inputs(running_app):
    h = await running_app()
    api = h.api
    r = await api.post("/api/v1/chats", json={"title": "Inputs"})
    assert r.status_code == 201, r.text
    c = (await api.get(f"/api/v1/documents/open?path={r.json()['path']}")).json()
    out = await ask(api, c, question="", items=[doc("chat note", name="c.md", mt="text/markdown"), pic(PNG, "image/png")])
    await api.wait_job(out["job_id"])
    with h.ctx.db.read() as s:
        prompt = s.get(Job, out["job_id"]).prompt
    assert "Input 1: c.md (text/markdown)" in prompt and "chat note" in prompt and "Input 2: image-2.png (image/png)" in prompt


async def test_a_diff_question_takes_inputs(running_app, workspace: Path):
    import subprocess

    h = await running_app()
    api = h.api
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "base", "--allow-empty"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text() + "\nA new line.\n")
    r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "file", "question": "",
                                                      "items": [pic(PNG, "image/png", "d.png"), doc("diff note")]})
    assert r.status_code == 201, r.text
    out = r.json()
    await api.wait_job(out["job_id"])
    with h.ctx.db.read() as s:
        j = s.get(Job, out["job_id"])
        prompt, context = j.prompt, json.loads(j.context_json)
    assert "Input 1: d.png (image/png)" in prompt and "diff note" in prompt
    assert len(context["attachments"]) == 1 and context["attachments"][0].endswith("-00.png")
    comments = (await api.get("/api/v1/diff", params={"path": "docs/guide.md"})).json()["comments"]["docs/guide.md"]
    first = next(c for c in comments if c["thread_id"] == out["thread_id"])["messages"][0]
    assert first["content"] == "" and [i["kind"] for i in first["items"]] == ["image", "text"]


@pytest.fixture
def dev_conf(tmp_path, workspace):
    from backend.app.config import DevSettings

    s = make_settings(tmp_path, workspace)
    s.development = DevSettings(code_server=str(FAKES / "fake-code-server"), ssh=str(FAKES / "fake-ssh"),
                                worktrees_dir=tmp_path / "worktrees")
    return s


async def test_pr_development_takes_inputs(running_app, dev_conf, tmp_path):
    from test_development import make_source, new_branch_ws

    h = await running_app(dev_conf)
    api = h.api
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, h.ctx.workspace_id)
    r = await api.post(f"/api/v1/dev/workspaces/{d['id']}/ask", json={"text": "", "kind": "ask",
                                                                    "items": [doc("dev note", name="dev.txt"), pic(PNG, "image/png", "ui.png")]})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    tid = r.json()["thread_id"]
    r2 = await api.post(f"/api/v1/dev/workspaces/{d['id']}/ask", json={"text": "more", "kind": "explain", "thread_id": tid,
                                                                     "items": [pic(PNG, "image/png"), doc("<a/>", "application/xml")]})
    assert r2.status_code == 201, r2.text
    await api.wait_job(r2.json()["job_id"])
    with h.ctx.db.read() as s:
        first, second = s.get(Job, r.json()["job_id"]), s.get(Job, r2.json()["job_id"])
        prompts = first.prompt, second.prompt
        attached = json.loads(second.context_json)["attachments"]
    assert "Input 1: dev.txt (text/plain)" in prompts[0] and "dev note" in prompts[0] and "Input 2: ui.png" in prompts[0]
    assert "Input 2: document-2.xml (application/xml)" in prompts[1] and "<a/>" in prompts[1]
    assert [Path(p).name for p in attached][-1] == f"i-{r2.json()['message_id']}-00.png"
    conv = (await api.get(f"/api/v1/dev/workspaces/{d['id']}/conversation")).json()
    msgs = conv["threads"][0]["messages"]
    assert [[i["name"] for i in m["items"]] for m in msgs] == [["dev.txt", "ui.png"], [], ["image-1.png", "document-2.xml"], []]


async def failed_with_items(api: Api, d: dict, items: list[dict]) -> tuple[str, str, str]:
    """(thread, failed agent message, user message) of a question with `items` whose answer failed."""
    out = await ask(api, d, question="look [[fail:boom]]", items=items)
    await api.wait_job(out["job_id"])
    t = next(t for t in (await api.threads(d["document_id"]))["threads"] if t["id"] == out["thread_id"])
    return out["thread_id"], t["messages"][1]["id"], out["message_id"]


async def test_a_retry_refuses_inputs_that_are_not_stored_as_they_were_sent(running_app):
    h = await running_app()
    api = h.api
    d = await api.open_doc()
    folder = lambda tid: Path(h.ctx.documents.snapshots_dir) / "attachments" / tid  # noqa: E731
    two = [doc("one", name="a.txt"), pic(PNG, "image/png", "p.png")]

    async def retry(tid: str, mid: str):
        return await api.post(f"/api/v1/threads/{tid}/retry", json={"message_id": mid})

    # the order list removed: its files are orphans
    tid, failed, user = await failed_with_items(api, d, two)
    (folder(tid) / f"i-{user}.json").unlink()
    r = await retry(tid, failed)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", r.text
    # an order list that does not parse, or not a list of records
    for bad in ("{not json", json.dumps({"a": 1}), json.dumps([{"file": f"i-{user}-00.txt"}]), "[]"):
        tid, failed, user = await failed_with_items(api, d, two)
        (folder(tid) / f"i-{user}.json").write_text(bad)
        r = await retry(tid, failed)
        assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", (bad, r.text)
        m = message(await api.threads(d["document_id"]), tid, user)
        assert m["items"] == []  # (the transcript shows no damaged inputs)
    # an incomplete one: a record left out, its file still there
    tid, failed, user = await failed_with_items(api, d, two)
    p = folder(tid) / f"i-{user}.json"
    p.write_text(json.dumps(json.loads(p.read_text())[:1]))
    r = await retry(tid, failed)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", r.text
    # an item file gone
    tid, failed, user = await failed_with_items(api, d, two)
    (folder(tid) / f"i-{user}-01.png").unlink()
    r = await retry(tid, failed)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", r.text
    # untouched: the retry sends them again
    tid, failed, user = await failed_with_items(api, d, two)
    assert (await retry(tid, failed)).status_code == 201


async def test_a_distill_retry_sends_its_inputs_again(running_app):
    h = await running_app()
    api = h.api
    c = (await api.post("/api/v1/chats", json={"title": "Distill inputs"})).json()
    cd = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    first = await ask(api, cd, question="what is it?")
    await api.wait_job(first["job_id"])
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={
        "text": "[[fail:boom]]", "chat_action": "distill", "target_path": "notes/inputs.md", "items": [doc("keep this list", name="l.md", mt="text/markdown")]})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    t = next(t for t in (await api.threads(cd["document_id"]))["threads"] if t["id"] == first["thread_id"])
    failed = next(m for m in t["messages"] if m["role"] == "agent" and m["status"] == "failed")
    again = await api.post(f"/api/v1/threads/{first['thread_id']}/retry", json={"message_id": failed["id"]})
    assert again.status_code == 201, again.text
    await api.wait_job(again.json()["job_id"])
    with h.ctx.db.read() as s:
        prompt = s.get(Job, again.json()["job_id"]).prompt
    assert "Input 1: l.md (text/markdown)" in prompt and "keep this list" in prompt and "notes/inputs.md" in prompt
    m = message(await api.threads(cd["document_id"]), first["thread_id"], again.json()["message_id"])
    assert [i["name"] for i in m["items"]] == ["l.md"]


async def test_a_message_whose_inputs_cannot_be_stored_is_not_kept(running_app, monkeypatch):
    import contextlib

    from backend.app.annotations import MessageIn, ThreadService

    h = await running_app()
    api = h.api
    d = await api.open_doc()
    first = await ask(api, d, question="hello")
    await api.wait_job(first["job_id"])
    real = Path.write_bytes

    def full(self, data):
        if self.name.startswith("i-"):
            raise OSError(28, "No space left on device")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", full)
    before = await api.threads(d["document_id"])
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "with a file", "items": [doc("x"), pic(PNG, "image/png")]})
    assert r.status_code == 507 and r.json()["error"]["code"] == "INPUT_NOT_STORED", r.text
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={
        "version_sha256": d["sha256"], "whole_document": True, "question": "q", "items": [doc("x")]})
    assert r.status_code == 507, r.text
    assert await api.threads(d["document_id"]) == before  # no message, no queued answer without a job
    with h.ctx.db.read() as s:
        assert s.query(Job).filter(Job.status == "queued").count() == 0
    left = [n for n in (Path(h.ctx.documents.snapshots_dir) / "attachments").rglob("i-*")]
    assert left == []
    # the message failing to be kept removes the files written for it
    monkeypatch.setattr(Path, "write_bytes", real)

    @contextlib.contextmanager
    def no_db():
        raise RuntimeError("database gone")
        yield

    monkeypatch.setattr(h.ctx.db, "write", no_db)
    with pytest.raises(RuntimeError):
        await ThreadService(h.ctx).add_message(first["thread_id"], MessageIn(text="t", items=[doc("y")], images=[]))
    assert [n for n in (Path(h.ctx.documents.snapshots_dir) / "attachments").rglob("i-*")] == []


async def test_inputs_are_not_kept_for_a_pending_review_comment(running_app, workspace: Path):
    import subprocess

    h = await running_app()
    api = h.api
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "base", "--allow-empty"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text() + "\nA new line.\n")
    png = "data:image/png;base64," + base64.b64encode(PNG).decode()
    for extra, where in (({"items": [doc("n")]}, "items"), ({"images": [png]}, "images")):
        r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "file", "question": "later",
                                                          "defer_agent": True, **extra})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INPUTS_NOT_DEFERRED", r.text
        assert r.json()["error"]["location"] == where
    assert (await api.get("/api/v1/diff", params={"path": "docs/guide.md"})).json()["comments"].get("docs/guide.md", []) == []
    assert not (Path(h.ctx.documents.snapshots_dir) / "attachments").exists() or not any((Path(h.ctx.documents.snapshots_dir) / "attachments").rglob("*-*"))
    # the same comment without inputs is kept for the review
    r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "file", "question": "later", "defer_agent": True})
    assert r.status_code == 201 and r.json()["job_id"] is None, r.text


async def test_opencode_server_mode_refuses_pictures_instead_of_leaving_them_out(running_app, fake_env: Path):
    from dataclasses import replace

    h = await running_app()
    api = h.api
    d = await api.open_doc()
    first = await ask(api, d, question="text first")
    await api.wait_job(first["job_id"])
    reg = h.ctx.providers
    caps = await reg.capabilities("opencode")
    reg._caps["opencode"] = replace(caps, mode="server")  # (the turns still run the fake CLI: only the mode is checked)
    png = "data:image/png;base64," + base64.b64encode(PNG).decode()
    for url, body in ((f"/api/v1/threads/{first['thread_id']}/messages", {"text": "see", "items": [doc("ok"), pic(PNG, "image/png")]}),
                      (f"/api/v1/threads/{first['thread_id']}/messages", {"text": "see", "images": [png]}),
                      (f"/api/v1/documents/{d['document_id']}/threads", {"version_sha256": d["sha256"], "whole_document": True,
                                                                          "question": "q", "items": [pic(PNG, "image/png")]})):
        before = await api.threads(d["document_id"])
        r = await api.post(url, json=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == "IMAGES_UNSUPPORTED", r.text
        assert await api.threads(d["document_id"]) == before
    # documents only: they are text in the prompt, which server mode takes
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "read", "items": [doc("only text")]})
    assert r.status_code == 201, r.text
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    # a turn that still carries pictures (queued before, a team's task …) fails by name, it does not run without them
    pics = Path(h.ctx.documents.snapshots_dir) / "attachments" / first["thread_id"]
    pics.mkdir(parents=True, exist_ok=True)
    (pics / "i-00000000-0000-0000-0000-000000000000-00.png").write_bytes(PNG)
    with h.ctx.db.read() as s:
        sess = s.get(Job, first["job_id"]).session_id
    job = h.ctx.jobs.enqueue_turn(session_id=sess, thread_id=first["thread_id"], prompt="look",
                                  context={"attachments": [str(pics / "i-00000000-0000-0000-0000-000000000000-00.png")]}, agent_message_id=None)
    ev = await api.wait_job(job)
    assert ev[-1]["type"] == "failed" and "IMAGES_UNSUPPORTED" in json.dumps(ev[-1]), ev[-1]


async def test_a_turn_on_an_ssh_host_sends_a_long_quoted_prompt_on_stdin(tmp_path: Path, fake_env: Path):
    from backend.app.agents.base import TurnContext
    from backend.app.agents.opencode import OpenCodeCliAdapter
    from backend.app.config import ProviderConfig
    from backend.app.development.targets import RemoteExec

    prompt = "It's 'quoted': " + "'" * 60_000  # 60K of quotes: about 300K once quoted for the remote shell
    ad = OpenCodeCliAdapter(ProviderConfig(bin=str(FAKES / "fake-opencode")))
    for version in ("1.18.3", "opencode v2.3.2"):
        (fake_env / "opencode_version").write_text(version)
        rex = RemoteExec([str(FAKES / "fake-ssh"), "box"], {"opencode": str(FAKES / "fake-opencode")}, str(tmp_path),
                         versions={"opencode": version})
        h = await ad.resume_turn(TurnContext(prompt=prompt, workspace=tmp_path, native_session_id=None, cwd=tmp_path, remote=rex))
        assert h.stdin_data == prompt.encode("utf-8")
        assert max(len(a.encode()) for a in h.args) < 4096, max(len(a) for a in h.args)  # (far below one argument's 128 KiB)
        await h.start()
        seen = [e async for e in h.events()]
        rc = await h.wait()
        assert rc == 0, (rc, seen, h.stderr_tail)
        assert (fake_env / "opencode_last_prompt").read_text() == prompt
    # a short one on an SSH host goes on stdin too; here it stays an argument
    h = await ad.resume_turn(TurnContext(prompt="hi 'there'", workspace=tmp_path, native_session_id=None, cwd=tmp_path, remote=rex))
    assert h.stdin_data == b"hi 'there'"
    h = await ad.resume_turn(TurnContext(prompt="hi", workspace=tmp_path, native_session_id=None, cwd=tmp_path))
    assert h.stdin_data is None and h.args[-1] == "hi"


async def test_pictures_copied_to_an_ssh_host_keep_the_names_the_prompt_gives_them(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from backend.app.agents.jobs import JobManager

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    mid = "11111111-2222-3333-4444-555555555555"
    files = [tmp_path / f"i-{mid}-01.png", tmp_path / f"i-{mid}-03.webp", tmp_path / "x" / f"i-{mid}-01.png"]
    for n, f in enumerate(files):
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(b"pic %d" % n)
    remote = SimpleNamespace(ssh_prefix=["sh", "-c", 'eval "$1"', "ssh"])
    out = await JobManager._remote_attachments(None, remote, files, "job2")
    assert [p.name for p in out] == [f.name for f in files]  # what the prompt names ("attached … as the file i-…")
    assert len(set(out)) == 3 and [p.read_bytes() for p in out] == [b"pic 0", b"pic 1", b"pic 2"]  # (same names apart)


async def test_insights_radar_and_todo_discussions_take_inputs(running_app, tmp_path, fake_env: Path):
    from backend.app.insights import store
    from test_todos import make

    h = await make(running_app, tmp_path)
    api = h.api
    todo = (await api.post("/api/v1/todos", json={"items": [{"title": "Look at it"}]})).json()["added"][0]
    summary = store.index(h.ctx, "acme/proj")[0]["path"]
    starts = [
        ("/api/v1/todos/discuss", {"discussion": f"todo:{todo['id']}"}),
        ("/api/v1/insights/file/chat", {"path": summary}),
        ("/api/v1/radar/discuss", {"discussion": "digest:daily:2026-12-02"}),
    ]
    for url, body in starts:
        bad = await api.post(url, json={**body, "items": [doc("{x", "application/json")]})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_document", (url, bad.text)
        if "discussion" in body:  # refused before its discussion was made
            got = await api.get(url.replace("/discuss", "/discussion"), params={"key": body["discussion"]})
            assert got.status_code == 200 and got.json()["discussion"] is None, (url, got.text)
        r = await api.post(url, json={**body, "items": [doc("start note", name="s.txt"), pic(PNG, "image/png", "s.png")]})
        assert r.status_code == 201, (url, r.text)
        await api.wait_job(r.json()["job_id"])
        with h.ctx.db.read() as s:
            j = s.get(Job, r.json()["job_id"])
            prompt, context = j.prompt, json.loads(j.context_json)
        assert "Input 1: s.txt (text/plain)" in prompt and "start note" in prompt and "Input 2: s.png" in prompt, url
        assert [Path(p).name for p in context["attachments"]][-1].endswith("-01.png"), url


async def test_a_pending_review_refuses_inputs_when_commented_edited_or_submitted(running_app, workspace: Path):
    import subprocess

    h = await running_app()
    api = h.api
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "base", "--allow-empty"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text() + "\nA new line.\n")
    png = "data:image/png;base64," + base64.b64encode(PNG).decode()
    base = {"path": "docs/guide.md", "side": "added", "line_no": 1, "line_text": "x", "body": "fix"}
    for extra, where in (({"items": [doc("n")]}, "items"), ({"images": [png]}, "images")):
        r = await api.post("/api/v1/reviews/comments", json={**base, **extra})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INPUTS_NOT_DEFERRED", r.text
        assert r.json()["error"]["location"] == where
    assert (await api.get("/api/v1/reviews/current")).json()["pending"]["comments"] == []
    c = (await api.post("/api/v1/reviews/comments", json=base)).json()
    r = await api.put(f"/api/v1/reviews/comments/{c['id']}", json={"body": "changed", "items": [doc("n")]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INPUTS_NOT_DEFERRED", r.text
    pending = (await api.get("/api/v1/reviews/current")).json()["pending"]
    assert [x["body"] for x in pending["comments"]] == ["fix"]
    r = await api.post(f"/api/v1/reviews/{pending['id']}/submit", json={"summary": "s", "images": [png]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INPUTS_NOT_DEFERRED", r.text
    with h.ctx.db.read() as s:
        assert s.query(Job).count() == 0  # (nothing submitted)
    assert (await api.put(f"/api/v1/reviews/comments/{c['id']}", json={"body": "changed"})).status_code == 200


async def test_a_retry_refuses_when_all_the_stored_inputs_are_gone(running_app):
    import shutil

    h = await running_app()
    api = h.api
    d = await api.open_doc()
    folder = lambda tid: Path(h.ctx.documents.snapshots_dir) / "attachments" / tid  # noqa: E731
    png = "data:image/png;base64," + base64.b64encode(PNG).decode()

    async def failed(**body):
        out = await ask(api, d, question="look [[fail:boom]]", **body)
        await api.wait_job(out["job_id"])
        t = next(t for t in (await api.threads(d["document_id"]))["threads"] if t["id"] == out["thread_id"])
        return out["thread_id"], t["messages"][1]["id"], out["message_id"]

    async def retry(tid: str, mid: str):
        return await api.post(f"/api/v1/threads/{tid}/retry", json={"message_id": mid})

    # items: the discussion's whole folder gone, or only its item files and their order list
    for lose in ("folder", "files"):
        tid, agent, user = await failed(items=[doc("one", name="a.txt"), pic(PNG, "image/png", "p.png")])
        if lose == "folder":
            shutil.rmtree(folder(tid))
        else:
            for f in folder(tid).glob(f"i-{user}*"):
                f.unlink()
        r = await retry(tid, agent)
        assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", (lose, r.text)
    # legacy pasted pictures: gone with the folder, one removed, one changed
    for lose in ("folder", "one", "changed"):
        tid, agent, user = await failed(images=[png, png])
        pics = sorted(folder(tid).glob(f"m-{user}-*"))
        assert len(pics) == 2
        if lose == "folder":
            shutil.rmtree(folder(tid))
        elif lose == "one":
            pics[1].unlink()
        else:
            pics[0].write_bytes(PNG + b"x")
        r = await retry(tid, agent)
        assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", (lose, r.text)
    # untouched pasted pictures are sent again
    tid, agent, user = await failed(images=[png])
    r = await retry(tid, agent)
    assert r.status_code == 201, r.text
    with h.ctx.db.read() as s:
        context = json.loads(s.get(Job, r.json()["job_id"]).context_json)
    assert any(Path(p).name.startswith("m-") for p in context["attachments"])
    # a message without inputs still retries with none
    tid, agent, user = await failed()
    assert (await retry(tid, agent)).status_code == 201
    # the records go with the discussion
    from backend.app.message_inputs import expected

    assert expected(h.ctx, tid, user) is None
    tid2, _, user2 = await failed(items=[doc("x")])
    assert expected(h.ctx, tid2, user2)["items"][0]["name"]
    assert (await api.delete(f"/api/v1/documents/{d['document_id']}/history")).status_code in (200, 204)
    assert expected(h.ctx, tid2, user2) is None


async def test_a_retry_refuses_an_order_list_whose_picture_type_is_not_its_file(running_app):
    h = await running_app()
    api = h.api
    d = await api.open_doc()
    for bad in ("image/gif", "image/jpeg", 7, "text/plain"):
        out = await ask(api, d, question="look [[fail:boom]]", items=[pic(PNG, "image/png", "p.png")])
        await api.wait_job(out["job_id"])
        tid, user = out["thread_id"], out["message_id"]
        agent = next(t for t in (await api.threads(d["document_id"]))["threads"] if t["id"] == tid)["messages"][1]["id"]
        p = Path(h.ctx.documents.snapshots_dir) / "attachments" / tid / f"i-{user}.json"
        recs = json.loads(p.read_text())
        recs[0]["mediaType"] = bad
        p.write_text(json.dumps(recs))
        assert message(await api.threads(d["document_id"]), tid, user)["items"] == []
        # (a message from before the records were kept goes by the order list alone: it is checked as strictly)
        from backend.app.message_inputs import forget

        with h.ctx.db.write() as s:
            forget(s, [tid])
        r = await api.post(f"/api/v1/threads/{tid}/retry", json={"message_id": agent})
        assert r.status_code == 409 and r.json()["error"]["code"] == "INPUT_MISSING", (bad, r.text)


async def test_a_queued_turn_whose_attachments_are_gone_fails_instead_of_running_without_them(running_app, tmp_path):
    h = await running_app()
    api = h.api
    d = await api.open_doc()
    first = await ask(api, d, question="hello")
    await api.wait_job(first["job_id"])
    here = tmp_path / "here.png"
    here.write_bytes(PNG)
    with h.ctx.db.read() as s:
        sess = s.get(Job, first["job_id"]).session_id
    job = h.ctx.jobs.enqueue_turn(session_id=sess, thread_id=first["thread_id"], prompt="look",
                                  context={"attachments": [str(here), str(tmp_path / "gone.png")]}, agent_message_id=None)
    ev = await api.wait_job(job)
    assert ev[-1]["type"] == "failed" and "ATTACHMENT_MISSING" in json.dumps(ev[-1]) and "gone.png" in json.dumps(ev[-1]), ev[-1]


async def test_deleting_a_conversation_removes_its_and_its_side_questions_stored_inputs(running_app):
    h = await running_app()
    api = h.api
    chat = (await api.post("/api/v1/chats", json={"title": "Inputs go"})).json()
    cd = (await api.get(f"/api/v1/documents/open?path={chat['path']}")).json()
    main = await ask(api, cd, question="main", items=[doc("m"), pic(PNG, "image/png")])
    await api.wait_job(main["job_id"])
    side = await ask(api, cd, question="side", quote="main", side_of=main["thread_id"], items=[doc("s")])
    await api.wait_job(side["job_id"])
    other = await ask(api, cd, question="other", items=[doc("o")])
    await api.wait_job(other["job_id"])
    folder = lambda tid: Path(h.ctx.documents.snapshots_dir) / "attachments" / tid  # noqa: E731
    assert all(any(folder(x["thread_id"]).iterdir()) for x in (main, side, other))
    # refused while the agent works in it: nothing removed
    with h.ctx.db.write() as s:
        s.get(Job, main["job_id"]).status = "running"
    assert (await api.delete(f"/api/v1/conversations/{main['thread_id']}")).status_code == 409
    assert folder(main["thread_id"]).is_dir() and folder(side["thread_id"]).is_dir()
    with h.ctx.db.write() as s:
        s.get(Job, main["job_id"]).status = "completed"
    r = await api.delete(f"/api/v1/conversations/{main['thread_id']}")
    assert r.status_code == 200 and set(r.json()["deleted"]) == {main["thread_id"], side["thread_id"]}, r.text
    assert not folder(main["thread_id"]).exists() and not folder(side["thread_id"]).exists()
    assert folder(other["thread_id"]).is_dir()  # (another conversation of the same chat keeps its own)


async def test_purging_a_development_workspace_removes_its_discussions_stored_inputs(running_app, tmp_path, workspace, fake_env):
    from test_development import dev_settings, make_source, new_branch_ws

    from backend.app.models import DevWorkspace, Thread

    h = await running_app(dev_settings.__wrapped__(tmp_path, workspace))
    api = h.api
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, None)
    r = await api.post(f"/api/v1/dev/workspaces/{d['id']}/ask", json={"text": "look", "kind": "ask", "items": [doc("note"), pic(PNG, "image/png")]})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    with h.ctx.db.read() as s:
        doc_id = s.get(DevWorkspace, d["id"]).document_id
        tids = [t.id for t in s.query(Thread).filter_by(document_id=doc_id)]
    folders = [p for p in h.ctx.settings.state_dir.rglob("attachments/*") if p.name in tids]
    assert folders and all(any(p.iterdir()) for p in folders)
    assert (await api.delete(f"/api/v1/dev/workspaces/{d['id']}", params={"purge": "true"})).status_code == 200
    assert [p for p in folders if p.exists()] == []
