"""Agents monitor: a message continuing a session carries mixed inputs (`items`), ordered UTF-8 documents and
pictures in any combination, also without text, to local and remote sessions; the older `images` still work."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import FAKES


def png(color=(255, 0, 0)) -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (2, 2), color).save(b, "PNG")
    return b.getvalue()


def url_of(raw: bytes, mt: str = "image/png") -> str:
    return f"data:{mt};base64," + base64.b64encode(raw).decode()


@pytest.fixture
def claude_home(tmp_path, monkeypatch, settings):
    home = tmp_path / "claude-home"
    (home / "projects").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    from backend.app.config import ProviderConfig

    settings.providers["claude"] = ProviderConfig(bin=str(FAKES / "fake-claude"))
    return home


def claude_session(home: Path, sid: str, cwd: str) -> None:
    d = home / "projects" / cwd.replace("/", "-")
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sid}.jsonl").write_text(json.dumps({"cwd": cwd, "timestamp": "2026-11-11T00:00:00Z", "type": "user",
                                                "message": {"role": "user", "content": "hi"}}) + "\n")


def opencode_session(workspace: Path, fake_env: Path) -> str:
    subprocess.run([str(FAKES / "fake-opencode"), "run", "--", "hello"], cwd=workspace,
                   env={**os.environ, "PWD": str(workspace)}, check=True, capture_output=True)
    return json.loads((fake_env / "opencode_sessions.json").read_text())[-1]["id"]


async def sent(api, provider: str, sid: str, body: dict) -> dict:
    r = await api.post(f"/api/v1/monitor/session/{provider}/{sid}/send", json=body)
    assert r.status_code == 202, r.text
    for _ in range(200):
        d = (await api.get(f"/api/v1/monitor/session/{provider}/{sid}")).json()
        if d["send"] and d["send"]["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert d["send"]["state"] == "done", d
    return d


def attachments(settings) -> list[Path]:
    d = settings.snapshots_dir / "attachments"
    return sorted(d.glob("monitor-*")) if d.exists() else []


async def test_opencode_gets_every_input_in_order(running_app, settings, fake_env, workspace):
    h = await running_app(settings)
    sid = opencode_session(workspace, fake_env)
    red, blue = png((255, 0, 0)), png((0, 0, 255))
    items = [
        {"name": "notes.md", "mediaType": "text/markdown", "text": "# Plan\nnaïve – ünïcödé ✓"},
        {"name": "shot.png", "mediaType": "image/png", "data_url": url_of(red)},
        {"name": "data.json", "mediaType": "application/json", "text": '{"a": [1, 2]}'},
        {"name": "shot.png", "mediaType": "image/png", "data_url": url_of(red)},  # the same picture again
        {"name": "other.png", "mediaType": "image/png", "data_url": url_of(blue)},
        {"name": "conf.xml", "mediaType": "application/xml", "text": "<r><x>1</x></r>"},
        {"name": "notes.md", "mediaType": "text/markdown", "text": "second notes"},  # a repeated name
    ]
    (fake_env / "opencode_last_files").unlink(missing_ok=True)
    await sent(h.api, "opencode", sid, {"text": "look at these", "items": items})
    prompt = (fake_env / "opencode_last_prompt").read_text()
    assert prompt.startswith("look at these\n\nThis message comes with 7 inputs, in this order")
    heads = [line for line in prompt.splitlines() if line.startswith("Input ")]
    assert [x.split(":", 1)[0] for x in heads] == [f"Input {n}" for n in range(1, 8)]
    assert heads[0].startswith("Input 1: notes.md (text/markdown): a document, in full between <<<INPUT 1 ")
    assert "naïve – ünïcödé ✓" in prompt and '{"a": [1, 2]}' in prompt and "<r><x>1</x></r>" in prompt
    assert prompt.index("# Plan") < prompt.index('{"a"') < prompt.index("<r>") < prompt.index("second notes")
    files = (fake_env / "opencode_last_files").read_text().split()
    assert [Path(f).name for f in files] == ["02-shot.png", "04-shot.png", "05-other.png"]
    assert [Path(f).read_bytes() for f in files] == [red, red, blue]
    assert all(f in prompt for f in files)
    assert prompt.index(files[0]) < prompt.index('{"a"') < prompt.index(files[1]) < prompt.index(files[2]) < prompt.index("<r>")


async def test_item_only_messages(running_app, settings, fake_env, workspace, claude_home, tmp_path):
    h = await running_app(settings)
    sid = opencode_session(workspace, fake_env)
    # one document, no text
    await sent(h.api, "opencode", sid, {"text": "  ", "items": [{"name": "a.txt", "mediaType": "text/plain", "text": "only this"}]})
    prompt = (fake_env / "opencode_last_prompt").read_text()
    assert prompt.startswith("(no text: see the inputs below)\n\nThis message comes with 1 input, in this order; it is")
    assert "only this" in prompt
    # one picture, no text, to Claude Code: the message names its file (once)
    claude_session(claude_home, "cl-1", str(tmp_path))
    d = await sent(h.api, "claude", "cl-1", {"items": [{"name": "", "mediaType": "image/webp", "data_url": url_of(
        _webp(), "image/webp")}]})
    text = d["messages"][-2]["text"]
    assert text.startswith("(no text: see the inputs below)") and "[Attached image:" not in text
    path = text.split("as the file ", 1)[1].split(".webp", 1)[0] + ".webp"
    assert Path(path).name == "01-image-1.webp" and Path(path).read_bytes() == _webp()


def _webp() -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (3, 3), (0, 200, 0)).save(b, "WEBP")
    return b.getvalue()


async def test_codex_reads_documents_inline_and_gets_pictures(running_app, settings, fake_env, tmp_path):
    h = await running_app(settings)
    subprocess.run([str(FAKES / "fake-codex"), "exec", "--json", "start"], cwd=tmp_path, check=True, capture_output=True)
    sid = json.loads((Path(os.environ["CODEX_HOME"]) / "session_index.jsonl").read_text().splitlines()[-1])["id"]
    big = "x" * 120_000  # beyond the argv budget: Codex reads the message on stdin, so it stays inline
    raw = png()
    await sent(h.api, "codex", sid, {"text": "", "items": [
        {"name": "big.txt", "mediaType": "text/plain", "text": big},
        {"name": "p.jpg", "mediaType": "image/png", "data_url": url_of(raw)}]})
    prompt = (fake_env / "codex_last_prompt").read_text()
    assert big in prompt and "Input 2: p.jpg (image/png): the picture attached" in prompt
    argv = json.loads((fake_env / "codex_calls.log").read_text().splitlines()[-1])
    images = [a.split("=", 1)[1] for a in argv if a.startswith("--image=")]
    assert [Path(p).name for p in images] == ["02-p.png"] and Path(images[0]).read_bytes() == raw


async def test_large_documents_go_as_files(running_app, settings, fake_env, workspace, claude_home, tmp_path):
    h = await running_app(settings)
    sid = opencode_session(workspace, fake_env)
    docs = [{"name": f"part{n}.txt", "mediaType": "text/plain", "text": f"{n}" * 60_000} for n in (1, 2)]
    (fake_env / "opencode_last_files").unlink(missing_ok=True)
    await sent(h.api, "opencode", sid, {"text": "two big ones", "items": [docs[0], {"name": "s.png", "mediaType": "image/png",
                                                                                     "data_url": url_of(png())}, docs[1]]})
    prompt = (fake_env / "opencode_last_prompt").read_text()
    assert "1" * 60_000 not in prompt and len(prompt.encode()) < 10_000
    files = (fake_env / "opencode_last_files").read_text().split()
    assert [Path(f).name for f in files] == ["01-part1.txt", "02-s.png", "03-part2.txt"]  # --file in item order
    by = {Path(f).name: f for f in files}
    assert Path(by["03-part2.txt"]).read_text() == "2" * 60_000
    assert prompt.index(by["01-part1.txt"]) < prompt.index(by["02-s.png"]) < prompt.index(by["03-part2.txt"])
    assert f"Input 3: part2.txt (text/plain): a document, in full in the file {by['03-part2.txt']} (read all of it)." in prompt
    # Claude Code reads them by the paths the message gives
    claude_session(claude_home, "cl-2", str(tmp_path))
    d = await sent(h.api, "claude", "cl-2", {"text": "big", "items": docs})
    text = d["messages"][-2]["text"]
    assert "1" * 60_000 not in text and "01-part1.txt (read all of it)" in text and "02-part2.txt (read all of it)" in text


async def test_refused_items_write_nothing(running_app, settings, fake_env, workspace):
    h = await running_app(settings)
    sid = opencode_session(workspace, fake_env)
    ok = {"name": "a.txt", "mediaType": "text/plain", "text": "fine"}
    pic = {"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}
    before = attachments(settings)
    cases = [
        ({"text": "x", "items": [ok, {"name": "b.json", "mediaType": "application/json", "text": "{nope"}]}, "invalid_document", "items[1].text"),
        ({"text": "x", "items": [pic, {"name": "c.bin", "mediaType": "application/octet-stream", "text": "x"}]}, "unsupported_media_type", "items[1].mediaType"),
        ({"text": "x", "items": [{"name": "g.gif", "mediaType": "image/gif", "data_url": "data:image/gif;base64,R0lGOA=="}]}, "unsupported_media_type", "items[0].mediaType"),
        ({"text": "x", "items": [{"name": "fake.png", "mediaType": "image/png", "data_url": "data:image/png;base64,AAAA"}]}, "invalid_image", "items[0].data_url"),
        ({"text": "x", "items": [ok] * 33}, "too_many_inputs", "items"),
        ({"text": "x", "items": [pic], "images": [url_of(png())]}, "INVALID_INPUT", None),
        ({"text": " ", "items": []}, "EMPTY_MESSAGE", None),
        ({}, "EMPTY_MESSAGE", None),
    ]
    for body, code, where in cases:
        r = await h.api.post(f"/api/v1/monitor/session/opencode/{sid}/send", json=body)
        assert r.status_code == 400, (body.keys(), r.text)
        err = r.json()["error"]
        assert err["code"] == code, err
        if where:
            assert err.get("location") == where, err
    assert attachments(settings) == before


async def test_older_images_and_text_only_still_work(running_app, settings, fake_env, workspace):
    h = await running_app(settings)
    sid = opencode_session(workspace, fake_env)
    await sent(h.api, "opencode", sid, {"text": "plain"})
    assert (fake_env / "opencode_last_prompt").read_text() == "plain"
    (fake_env / "opencode_last_files").unlink(missing_ok=True)
    await sent(h.api, "opencode", sid, {"text": "", "images": [url_of(png())]})  # pictures only: a default text
    assert (fake_env / "opencode_last_prompt").read_text() == "Please look at the attached picture."
    assert [Path(f).name for f in (fake_env / "opencode_last_files").read_text().split()] == ["image-1.png"]
    await sent(h.api, "opencode", sid, {"text": "empty list", "items": []})
    assert (fake_env / "opencode_last_prompt").read_text() == "empty list"


async def test_remote_session_gets_inputs_over_ssh(running_app, settings, fake_env, tmp_path, monkeypatch):
    """A session on a machine (the fake ssh runs its commands here): the pictures are copied there, in order."""
    from backend.app import monitor_remote
    from backend.app.config import DevHost, DevSettings
    from backend.app.development import targets

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    targets._HOMES.clear()
    monitor_remote.forget()
    settings.development = DevSettings(ssh=str(FAKES / "fake-ssh"), worktrees_dir=tmp_path / "worktrees", hosts=[
        DevHost(name="box", ssh="me@box", work_dir=str(tmp_path / "remote"), opencode=str(FAKES / "fake-opencode"))])
    h = await running_app(settings)
    proj = tmp_path / "rproj"
    proj.mkdir()
    sid = opencode_session(proj, fake_env)
    red, blue = png((255, 0, 0)), png((0, 0, 255))
    (fake_env / "opencode_last_files").unlink(missing_ok=True)
    r = await h.api.post(f"/api/v1/monitor/session/opencode/{sid}/send", params={"machine": "box"}, json={"text": "", "items": [
        {"name": "b.png", "mediaType": "image/png", "data_url": url_of(blue)},
        {"name": "t.txt", "mediaType": "text/plain", "text": "between"},
        {"name": "r.png", "mediaType": "image/png", "data_url": url_of(red)}]})
    assert r.status_code == 202, r.text
    for _ in range(200):
        d = (await h.api.get(f"/api/v1/monitor/session/opencode/{sid}", params={"machine": "box"})).json()
        if d["send"] and d["send"]["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert d["send"]["state"] == "done", d
    files = (fake_env / "opencode_last_files").read_text().split()
    assert [Path(f).name for f in files] == ["01-b.png", "03-r.png"] and [Path(f).read_bytes() for f in files] == [blue, red]
    assert all(f.startswith(str(home / ".cache/wiki-agent-workspace/attachments")) for f in files)
    prompt = (fake_env / "opencode_last_prompt").read_text()
    assert prompt.startswith("(no text: see the inputs below)") and prompt.index(files[0]) < prompt.index("between") < prompt.index(files[1])
    assert "me@box" in (fake_env / "ssh_calls.log").read_text()


class FakeMachine:
    def __init__(self, root: Path):
        self.root = root

    async def expand(self, p):
        return str(self.root) + p[1:]

    async def run(self, args, timeout=60, stdin=None, **_):
        r = subprocess.run(args, input=stdin, capture_output=True)
        return r.returncode, r.stdout.decode(), r.stderr.decode()


async def test_remote_session_files_go_to_the_machine(monkeypatch, tmp_path):
    from backend.app import monitor, monitor_items

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: FakeMachine(tmp_path))
    raw = png()
    # 42 KB of quotes and letters: twice its size after the two layers of shell quoting of a remote command
    quoted = "'abc'" * (42 * 1024 // 5)
    assert monitor_items.remote_size(quoted) > 128 * 1024
    items = monitor_items.parse([
        {"name": "n.md", "mediaType": "text/markdown", "text": quoted},
        {"name": "p.png", "mediaType": "image/png", "data_url": url_of(raw)},
        {"name": "m.md", "mediaType": "text/markdown", "text": "y" * 100}])
    # inline for a local session (one argv entry, not quoted), as files on the machine for a remote one
    assert monitor_items.fits_inline("t", items, "opencode", remote=False)
    assert not monitor_items.fits_inline("t", items, "opencode", remote=True)
    msg, files = await monitor._message_files(None, "opencode", "box", "t", items, [])
    assert files["listed"] and [Path(p).name for p in files["images"]] == ["02-p.png"]
    assert [Path(p).name for p in files["files"]] == ["01-n.md", "02-p.png", "03-m.md"]  # in item order
    assert all(str(tmp_path / ".cache/wiki-agent-workspace/attachments") in p for p in files["files"])
    assert Path(files["files"][1]).read_bytes() == raw and Path(files["files"][0]).read_text() == quoted
    assert quoted not in msg and msg.index("01-n.md") < msg.index("02-p.png") < msg.index("03-m.md")
    assert monitor_items.remote_size(msg) < monitor_items.INLINE_BYTES_REMOTE
    argv, stdin = monitor._send_argv(None, "opencode", "ses_x", msg, "/w", "1.18.3", "opencode", **files)
    assert [a for a in argv if a.startswith("--file=")] == [f"--file={p}" for p in files["files"]]
    assert argv[-2:] == ["--", msg] and stdin is None
    # the same documents without quotes stay inline there (their quoted size is what counts)
    plain = monitor_items.parse([{"name": "n.md", "mediaType": "text/markdown", "text": "z" * 60_000}])
    assert monitor_items.fits_inline("t", plain, "opencode", remote=True)
    # Codex there: documents inline (stdin), only the picture copied
    msg, files = await monitor._message_files(None, "codex", "box", "", items, [])
    assert [Path(p).name for p in files["files"]] == ["02-p.png"] and quoted in msg and msg.startswith("(no text")
    argv, stdin = monitor._send_argv(None, "codex", "cx", msg, "/w", None, "codex", **files)
    assert stdin == msg.encode() and [a for a in argv if a.startswith("--image=")] == [f"--image={files['images'][0]}"]


async def test_remote_message_too_long_even_with_files_is_refused(monkeypatch, tmp_path):
    from backend.app import monitor, monitor_items
    from backend.app.errors import ApiError

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: FakeMachine(tmp_path))
    items = monitor_items.parse([{"name": "n.md", "mediaType": "text/markdown", "text": "'" * 30_000}])
    with pytest.raises(ApiError) as exc:
        await monitor._message_files(None, "claude", "box", "'" * 30_000, items, [])
    assert exc.value.code == "MESSAGE_TOO_LONG"
    assert not (tmp_path / ".cache").exists()  # nothing written


QUOTES = "'abc'" * (42 * 1024 // 5)  # 42 KB, over 300 KB once quoted twice for ssh
CJK = "漢" * 50_000  # 50 000 characters, 150 KB of UTF-8


@pytest.mark.parametrize("provider", ["opencode", "claude"])
@pytest.mark.parametrize("remote,text", [(True, QUOTES), (False, CJK)], ids=["remote-quotes", "local-cjk"])
async def test_too_long_text_is_refused_whatever_the_inputs(monkeypatch, tmp_path, provider, remote, text):
    """No documents to move out (pictures only, or none) does not skip the check, nor do documents as files; the
    older `images` neither. Refused before anything is written; Codex (stdin) takes it all."""
    from backend.app import monitor, monitor_items
    from backend.app.errors import ApiError

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: FakeMachine(tmp_path))
    machine = "box" if remote else None
    pic = {"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}
    doc = {"name": "d.txt", "mediaType": "text/plain", "text": "small"}
    cases = {"picture": ([pic], []), "pictures": ([pic, pic], []), "document and picture": ([doc, pic], []),
             "large document and picture": ([{**doc, "text": "y" * 90_000}, pic], []), "text only": ([], []),
             "older images": ([], [(png(), "png")])}
    for name, (raw, pictures) in cases.items():
        items = monitor_items.parse(raw)
        assert not monitor_items.fits(text, items, provider, remote, monitor_items.fits_inline(text, items, provider, remote),
                                      len(pictures)), name
        with pytest.raises(ApiError) as exc:
            await monitor._message_files(None, provider, machine, text, items, pictures)
        assert exc.value.status == 400 and exc.value.code == "MESSAGE_TOO_LONG", name
        assert not (tmp_path / ".cache").exists(), name  # nothing written (remote; locally ctx=None would fail to write)
        assert monitor_items.fits(text, items, "codex", remote, True, len(pictures)), name
    # Codex: the same text with a picture goes, the message on stdin, the picture attached
    msg, files = await monitor._message_files(None, "codex", "box", text, monitor_items.parse([pic]), [])
    argv, stdin = monitor._send_argv(None, "codex", "cx", msg, "/w", None, "codex", **files)
    assert stdin == msg.encode() and text in msg and [Path(a.split("=", 1)[1]).name for a in argv if a.startswith("--image=")] == ["01-p.png"]


@pytest.mark.parametrize("remote", [True, False])
async def test_long_text_within_the_limit_still_goes(monkeypatch, tmp_path, remote):
    """Just under the limits: a long plain text with a picture is sent, as are 100 000 ASCII characters alone."""
    from backend.app import monitor, monitor_items

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: FakeMachine(tmp_path))
    pic = monitor_items.parse([{"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}])
    for provider in ("opencode", "claude"):
        assert monitor_items.fits("z" * 100_000, [], provider, remote)
        assert monitor_items.fits("z" * 100_000, pic, provider, remote, True)
        assert monitor_items.fits("漢" * 30_000, pic, provider, remote, True)
    if remote:
        msg, files = await monitor._message_files(None, "claude", "box", "z" * 100_000, pic, [])
        assert monitor_items.remote_size(msg) <= monitor_items.SEND_BYTES_REMOTE and len(files["files"]) == 1


async def test_local_send_too_long_with_a_picture_is_refused(running_app, settings, fake_env, workspace):
    """Over HTTP, a local OpenCode session: 50 000 CJK characters and a picture are a 400, nothing is written; the
    session is not run."""
    h = await running_app(settings)
    sid = opencode_session(workspace, fake_env)
    (fake_env / "opencode_last_prompt").unlink(missing_ok=True)
    before = (await h.api.get(f"/api/v1/monitor/session/opencode/{sid}")).json()["send"]
    for body in ({"text": CJK, "items": [{"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}]},
                 {"text": CJK, "images": [url_of(png())]}):
        r = await h.api.post(f"/api/v1/monitor/session/opencode/{sid}/send", json=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == "MESSAGE_TOO_LONG", r.text
    assert attachments(settings) == [] and not (fake_env / "opencode_last_prompt").exists()
    assert (await h.api.get(f"/api/v1/monitor/session/opencode/{sid}")).json()["send"] == before  # no turn started


async def test_remote_send_runs_within_the_argument_limit(running_app, settings, fake_env, tmp_path, monkeypatch):
    """Over the fake ssh: a document that would be too long once quoted goes as a file and the turn runs."""
    from backend.app import monitor_remote
    from backend.app.config import DevHost, DevSettings
    from backend.app.development import targets

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    targets._HOMES.clear()
    monitor_remote.forget()
    settings.development = DevSettings(ssh=str(FAKES / "fake-ssh"), worktrees_dir=tmp_path / "worktrees", hosts=[
        DevHost(name="box", ssh="me@box", work_dir=str(tmp_path / "remote"), opencode=str(FAKES / "fake-opencode"))])
    h = await running_app(settings)
    proj = tmp_path / "rproj"
    proj.mkdir()
    sid = opencode_session(proj, fake_env)
    quoted = "'abc'" * (42 * 1024 // 5)
    (fake_env / "opencode_last_files").unlink(missing_ok=True)
    r = await h.api.post(f"/api/v1/monitor/session/opencode/{sid}/send", params={"machine": "box"}, json={"text": "q", "items": [
        {"name": "q.txt", "mediaType": "text/plain", "text": quoted}, {"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}]})
    assert r.status_code == 202, r.text
    for _ in range(200):
        d = (await h.api.get(f"/api/v1/monitor/session/opencode/{sid}", params={"machine": "box"})).json()
        if d["send"] and d["send"]["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert d["send"]["state"] == "done", d
    files = (fake_env / "opencode_last_files").read_text().split()
    assert [Path(f).name for f in files] == ["01-q.txt", "02-p.png"] and Path(files[0]).read_text() == quoted
    assert quoted not in (fake_env / "opencode_last_prompt").read_text()


def test_compose_markers_and_names():
    from backend.app import monitor_items as mi

    tricky = "INPUT 1 " + "a" * 8 + " and <<<INPUT 1 anything"
    items = [{"name": "../we ird name.tar.gz", "mediaType": "text/plain", "text": tricky},
             {"name": "x", "mediaType": "image/jpeg", "data": b"..."}]
    assert mi.file_name(1, items[0]) == "01-we_ird_name.tar.gz" and mi.file_name(2, items[1]) == "02-x.jpg"
    out = mi.compose("hi", items)
    tag = out.split("between <<<", 1)[1].split(" and ", 1)[0]
    assert tag not in tricky and out.count(f"<<<{tag}\n") == 1 and out.count(f"\n{tag}>>>") == 1
    assert mi.compose("just text", []) == "just text"
