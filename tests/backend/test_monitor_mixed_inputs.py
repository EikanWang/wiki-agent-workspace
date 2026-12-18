"""Agents monitor: a message continuing a session carries mixed inputs (`items`), ordered UTF-8 documents and
pictures in any combination, also without text, to local and remote sessions; the older `images` still work."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import shlex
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
    docs = [{"name": f"part{n}.txt", "mediaType": "text/plain", "text": f"{n}" * 70_000} for n in (1, 2)]  # 140 KB together: over one argument
    (fake_env / "opencode_last_files").unlink(missing_ok=True)
    await sent(h.api, "opencode", sid, {"text": "two big ones", "items": [docs[0], {"name": "s.png", "mediaType": "image/png",
                                                                                     "data_url": url_of(png())}, docs[1]]})
    prompt = (fake_env / "opencode_last_prompt").read_text()
    assert "1" * 70_000 not in prompt and len(prompt.encode()) < 10_000
    files = (fake_env / "opencode_last_files").read_text().split()
    assert [Path(f).name for f in files] == ["01-part1.txt", "02-s.png", "03-part2.txt"]  # --file in item order
    by = {Path(f).name: f for f in files}
    assert Path(by["03-part2.txt"]).read_text() == "2" * 70_000
    assert prompt.index(by["01-part1.txt"]) < prompt.index(by["02-s.png"]) < prompt.index(by["03-part2.txt"])
    assert f"Input 3: part2.txt (text/plain): a document, in full in the file {by['03-part2.txt']} (read all of it)." in prompt
    # Claude Code reads them by the paths the message gives
    claude_session(claude_home, "cl-2", str(tmp_path))
    d = await sent(h.api, "claude", "cl-2", {"text": "big", "items": docs})
    text = d["messages"][-2]["text"]
    assert "1" * 70_000 not in text and "01-part1.txt (read all of it)" in text and "02-part2.txt (read all of it)" in text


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


def fake_machine(root: Path, ssh: str = "ssh", **host):
    """A machine whose commands run here (files under `root`, its ~), its ssh command built for real."""
    from backend.app.config import DevHost, DevSettings
    from backend.app.development.targets import SshTarget

    class FakeMachine(SshTarget):
        async def expand(self, p):
            return str(root) + p[1:] if p == "~" or p.startswith("~/") else p

        async def run(self, args, timeout=60, stdin=None, **_):
            r = subprocess.run(args, input=stdin, capture_output=True)
            return r.returncode, r.stdout.decode(), r.stderr.decode()

    h = DevHost(name="box", ssh="me@box", **{"work_dir": str(root / "remote"), **host})
    return FakeMachine(h, ssh, DevSettings(ssh=ssh, hosts=[h]))


def local_ctx(snapshots: Path):
    from types import SimpleNamespace

    return SimpleNamespace(settings=SimpleNamespace(snapshots_dir=snapshots))


async def command(tmp_path, provider, machine, text, raw=(), pictures=(), *, cwd="/w", env=None, exe=None, snapshots=None):
    """`monitor._send_command` for a message: the command that runs the turn and its stdin."""
    from backend.app import monitor, monitor_items

    return await monitor._send_command(local_ctx(snapshots or tmp_path / "snap"), provider, "ses_x", machine, text,
                                       monitor_items.parse(list(raw)), list(pictures), cwd, "1.18.3" if provider == "opencode" else None,
                                       exe or provider, {}, {} if env is None else env)


def written(root: Path) -> list[Path]:
    return sorted(f for f in root.rglob("*") if f.is_file() and "attachments" in f.parts)


def longest(argv: list[str]) -> int:
    return max(len(a.encode()) + 1 for a in argv)


async def test_remote_session_files_go_to_the_machine(monkeypatch, tmp_path):
    from backend.app import monitor

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: fake_machine(tmp_path))
    raw = png()
    # 42 KB of quotes and letters: over 300 KB once quoted twice in the ssh command of a remote turn
    quoted = "'abc'" * (42 * 1024 // 5)
    items = [{"name": "n.md", "mediaType": "text/markdown", "text": quoted},
             {"name": "p.png", "mediaType": "image/png", "data_url": url_of(raw)},
             {"name": "m.md", "mediaType": "text/markdown", "text": "y" * 100}]
    # a local session: inline (one argument, not quoted)
    argv, _ = await command(tmp_path, "opencode", None, "t", items)
    assert quoted in argv[-1] and [Path(a).name for a in argv if a.startswith("--file=")] == ["02-p.png"]
    # a remote one: every document a file on the machine, given in item order
    argv, stdin = await command(tmp_path, "opencode", "box", "t", items)
    files = written(tmp_path / ".cache")
    assert sorted(f.name for f in files) == ["01-n.md", "02-p.png", "03-m.md"]
    by = {f.name: f for f in files}
    assert by["02-p.png"].read_bytes() == raw and by["01-n.md"].read_text() == quoted
    remote_cmd = argv[-1]
    assert [w.split("=", 1)[1].strip("'") for w in shlex.split(shlex.split(remote_cmd)[2]) if w.startswith("--file=")] == \
        [str(by[n]) for n in ("01-n.md", "02-p.png", "03-m.md")]
    assert quoted not in remote_cmd and longest(argv) <= monitor.mitems.MAX_ARG_STRLEN and stdin is None
    # the same documents without quotes stay inline there (their quoted size is what counts)
    argv, _ = await command(tmp_path, "opencode", "box", "t", [{"name": "n.md", "mediaType": "text/markdown", "text": "z" * 60_000}])
    assert "z" * 60_000 in argv[-1] and len(written(tmp_path / ".cache")) == 3
    # Codex there: documents inline (stdin), only the picture copied
    argv, stdin = await command(tmp_path, "codex", "box", "", items)
    assert quoted in stdin.decode() and stdin.decode().startswith("(no text") and len(written(tmp_path / ".cache")) == 4
    assert "--image=" in argv[-1] and "02-p.png" in argv[-1]


async def test_remote_message_too_long_even_with_files_is_refused(monkeypatch, tmp_path):
    from backend.app import monitor
    from backend.app.errors import ApiError

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: fake_machine(tmp_path))
    with pytest.raises(ApiError) as exc:
        await command(tmp_path, "claude", "box", "'" * 30_000, [{"name": "n.md", "mediaType": "text/markdown", "text": "'" * 30_000}])
    assert exc.value.code == "MESSAGE_TOO_LONG"
    assert not (tmp_path / ".cache").exists()  # nothing written


QUOTES = "'abc'" * (42 * 1024 // 5)  # 42 KB, over 300 KB once quoted twice for ssh
CJK = "漢" * 50_000  # 50 000 characters, 150 KB of UTF-8


@pytest.mark.parametrize("provider", ["opencode", "claude"])
@pytest.mark.parametrize("remote,text", [(True, QUOTES), (False, CJK)], ids=["remote-quotes", "local-cjk"])
async def test_too_long_text_is_refused_whatever_the_inputs(monkeypatch, tmp_path, provider, remote, text):
    """No documents to move out (pictures only, or none) does not skip the check, nor do documents as files; the
    older `images` neither. Refused before anything is written; Codex (stdin) takes it all."""
    from backend.app import monitor
    from backend.app.errors import ApiError

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: fake_machine(tmp_path))
    machine = "box" if remote else None
    pic = {"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}
    doc = {"name": "d.txt", "mediaType": "text/plain", "text": "small"}
    cases = {"picture": ([pic], []), "pictures": ([pic, pic], []), "document and picture": ([doc, pic], []),
             "large document and picture": ([{**doc, "text": "y" * 90_000}, pic], []), "text only": ([], []),
             "older images": ([], [(png(), "png")])}
    for name, (raw, pictures) in cases.items():
        with pytest.raises(ApiError) as exc:
            await command(tmp_path, provider, machine, text, raw, pictures)
        assert exc.value.status == 400 and exc.value.code == "MESSAGE_TOO_LONG", name
        assert written(tmp_path) == [], name  # nothing written
    # Codex: the same text with each of them goes, the message on stdin
    for name, (raw, pictures) in cases.items():
        argv, stdin = await command(tmp_path, "codex", machine, text, raw, pictures)
        assert text in stdin.decode() and longest(argv) <= monitor.mitems.MAX_ARG_STRLEN, name


@pytest.mark.parametrize("remote", [True, False])
async def test_long_text_within_the_limit_still_goes(monkeypatch, tmp_path, remote):
    """Under the limits: a long plain text with a picture is sent, as are 100 000 ASCII characters alone."""
    from backend.app import monitor

    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: fake_machine(tmp_path))
    pic = [{"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}]
    for provider in ("opencode", "claude"):
        for text, raw in (("z" * 100_000, []), ("z" * 100_000, pic), ("漢" * 30_000, pic)):
            argv, _ = await command(tmp_path, provider, "box" if remote else None, text, raw)
            assert longest(argv) <= monitor.mitems.MAX_ARG_STRLEN


async def test_local_limit_counts_the_real_paths(monkeypatch, tmp_path):
    """A 237-byte attachment path and 43 565 CJK characters: the real message is 131 087 bytes, over the limit of
    one argument (an estimate with 201-byte paths said 131 051). The message is measured with the files' real paths:
    exactly at the limit it goes (and runs), one byte more is refused before anything is written."""
    from backend.app import monitor
    from backend.app.errors import ApiError

    monkeypatch.setattr(monitor, "new_id", lambda: "0123456789abcdef")
    tail = "/attachments/monitor-0123456789abcdef/01-p.png"
    snapshots = tmp_path / ("s" * (237 - len(str(tmp_path)) - 1 - len(tail)))
    assert len(f"{snapshots}{tail}") == 237
    pic = [{"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}]
    with pytest.raises(ApiError) as exc:
        await command(tmp_path, "claude", None, "漢" * 43_565, pic, snapshots=snapshots)
    assert exc.value.code == "MESSAGE_TOO_LONG" and written(tmp_path) == []
    # the boundary: the message's bytes besides the text, then a text that makes it exactly MAX_ARG_STRLEN - 1
    argv, _ = await command(tmp_path, "claude", None, "x", pic, snapshots=snapshots, exe="/bin/true")
    rest = len(argv[-1].encode()) - 1
    fill = monitor.mitems.MAX_ARG_STRLEN - 1 - rest
    text = "漢" * (fill // 3) + "a" * (fill % 3)
    argv, _ = await command(tmp_path, "claude", None, text, pic, snapshots=snapshots, exe="/bin/true")
    assert longest(argv) == monitor.mitems.MAX_ARG_STRLEN
    assert subprocess.run(argv, env={}).returncode == 0  # the system takes it
    n = len(written(tmp_path))
    with pytest.raises(ApiError):
        await command(tmp_path, "claude", None, text + "a", pic, snapshots=snapshots, exe="/bin/true")
    assert len(written(tmp_path)) == n
    with pytest.raises(OSError) as e2big:  # (and that byte is what the system refuses)
        subprocess.run([*argv[:-1], argv[-1] + "a"], env={})
    assert e2big.value.errno == 7


async def test_remote_limit_counts_the_whole_ssh_command(monkeypatch, tmp_path):
    """For a remote session the measured argument is the ssh command carrying the whole remote command: the folder
    (twice: cd and PWD), the opencode settings, the forwarded environment's file. The same message that goes from a
    short folder is refused from a long one; at the limit the ssh command really runs (the fake ssh)."""
    from backend.app import monitor
    from backend.app.errors import ApiError
    from backend.app.machines import envfwd

    monkeypatch.setenv("WAW_TEST_FWD", "v")
    (tmp_path / "remote" / "opencode").mkdir(parents=True)
    (tmp_path / "remote" / "opencode" / "opencode.json").write_text("{}")
    t = fake_machine(tmp_path, str(FAKES / "fake-ssh"), forward_env=True, env_vars=["WAW_TEST_FWD"])
    monkeypatch.setattr(monitor.remote, "target", lambda ctx, machine: t)
    # the forwarded environment's file is measured at the length it gets
    assert len(await monitor._remote_env_file(t)) == len(await envfwd.push(t))
    pic = [{"name": "p.png", "mediaType": "image/png", "data_url": url_of(png())}]

    async def goes(text: str, cwd: str) -> list[str] | None:
        try:
            return (await command(tmp_path, "opencode", "box", text, pic, cwd=cwd, exe="true"))[0]
        except ApiError as exc:
            assert exc.code == "MESSAGE_TOO_LONG"
            return None

    async def most(cwd: str) -> int:
        """The longest text that goes from `cwd` (a binary search on the real check)."""
        lo, hi = 0, 140_000
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if await goes("q" * mid, cwd) else (lo, mid - 1)
        return lo

    lo = await most("/w")
    argv = await goes("q" * lo, "/w")
    assert argv and longest(argv) > monitor.mitems.MAX_ARG_STRLEN - 8  # measured, not a margin
    assert await goes("q" * (lo + 1), "/w") is None
    assert await goes("q" * lo, "/" + "d" * 200) is None  # a longer folder: no room left
    n = len(written(tmp_path))
    assert await goes("'" * 30_000, "/w") is None and len(written(tmp_path)) == n
    # at the limit, the ssh command runs (the fake ssh runs the remote command here)
    proj = tmp_path / "w"
    proj.mkdir()
    argv = await goes("q" * await most(str(proj)), str(proj))
    assert argv and longest(argv) > monitor.mitems.MAX_ARG_STRLEN - 8
    r = subprocess.run(argv, capture_output=True, env={**os.environ, "FAKE_AGENT_STATE": str(tmp_path / "st")})
    assert r.returncode == 0, r.stderr.decode()[-2000:]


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
