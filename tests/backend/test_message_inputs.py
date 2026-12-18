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
