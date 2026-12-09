"""OpenCode v1 and v2 command lines: chosen by `opencode --version` here, by the machine's last probe for a turn
there (v2 dropped `run --dir` and `--variant`; its model is "provider/model#variant"; `debug config` lists the
config documents, the model possibly an object)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import FAKES, anchor_for

from backend.app.agents.base import TurnContext
from backend.app.agents.opencode import OpenCodeCliAdapter, _default_from_config, is_v2, opencode_major
from backend.app.config import ProviderConfig
from backend.app.development.targets import RemoteExec


def test_version_parsing():
    assert opencode_major("opencode v2.3.2") == 2 and opencode_major("1.18.3") == 1 and opencode_major("0.0.0-fake") == 0
    assert opencode_major(None) is None and opencode_major("garbage") is None
    assert is_v2("opencode v2.3.2") and is_v2("10.0.1") and not is_v2("1.18.3") and not is_v2("0.9.1")
    assert is_v2(None) and is_v2("")  # unknown: what Set up installs


def test_default_model_of_both_config_formats():
    v1 = {"model": "a/b", "variant": "low", "agent": {"rev": {"model": "c/d"}}}
    assert _default_from_config(v1, None) == {"model": "a/b", "variant": "low"}
    assert _default_from_config(v1, "rev") == {"model": "c/d", "variant": None}
    v2 = [{"type": "document", "path": "/g/opencode.json", "info": {"model": {"providerID": "p", "model": "m.1"}}},
          {"type": "document", "path": "/g/opencode.jsonc", "info": {}},
          {"type": "document", "path": "/proj/opencode.json", "info": {"model": "q/n#high",
                                                                       "agents": {"rev": {"model": {"providerID": "r", "model": "s", "variant": "max"}}}}},
          {"type": "directory", "path": "/g"}]
    assert _default_from_config(v2, None) == {"model": "q/n", "variant": "high"}  # the later document wins
    assert _default_from_config(v2[:2], None) == {"model": "p/m.1", "variant": None}
    assert _default_from_config(v2, "rev") == {"model": "r/s", "variant": "max"}
    assert _default_from_config([], None) == {"model": None, "variant": None}
    assert _default_from_config("x", None) == {"model": None, "variant": None}


@pytest.mark.parametrize("version,expect", [
    ("1.18.3", ["--dir", "/w", "--model", "a/b", "--variant", "high"]),
    ("opencode v2.3.2", ["--model", "a/b#high"]),
    (None, ["--model", "a/b#high"]),  # never probed
])
async def test_a_turn_on_a_machine_follows_its_probed_version(version, expect):
    ad = OpenCodeCliAdapter(ProviderConfig(bin=str(FAKES / "fake-opencode")))
    rex = RemoteExec(["ssh", "box"], {"opencode": "opencode"}, "/w", versions={"opencode": version} if version else {})
    h = await ad.resume_turn(TurnContext(prompt="hi", workspace=Path("/w"), native_session_id=None, cwd=Path("/w"),
                                         model="a/b", variant="high", remote=rex))
    script = h.args[-1]
    for flag in expect:
        assert flag in script, script
    assert ("--dir" in script) == (expect[0] == "--dir") and ("--variant" in script) == ("--variant" in expect)


@pytest.mark.parametrize("version", ["1.18.3", "opencode v2.3.2"])
async def test_turns_here_follow_the_installed_version(running_app, settings, fake_env: Path, version):
    (fake_env / "opencode_version").write_text(version)
    api = (await running_app(settings)).api
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "one"})
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    # only an effort chosen: v2 needs the default model to carry it ("provider/model#variant"), v1 has --variant
    sid, tid = r.json()["session_id"], r.json()["thread_id"]
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "", "variant": "high"})
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "two"})
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    run = [c for c in map(json.loads, (fake_env / "opencode_calls.log").read_text().splitlines()) if c[:1] == ["run"]][-1]
    if version.startswith("1."):
        assert "--dir" in run and run[run.index("--variant") + 1] == "high" and "--model" not in run, run
    else:
        assert "--dir" not in run and "--variant" not in run and run[run.index("--model") + 1] == "fake/alpha#high", run
    assert (fake_env / "opencode_last_variant").read_text() == "high"
    # the default model is reported from either config format
    assert (await api.get("/api/v1/providers/opencode/models")).json()["default_model"] == "fake/alpha"


async def test_a_level_the_model_lacks_falls_back_to_its_default(running_app, settings, fake_env: Path):
    (fake_env / "opencode_version").write_text("opencode v2.4.6")
    api = (await running_app(settings)).api
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "one"})
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    sid, tid = r.json()["session_id"], r.json()["thread_id"]
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "fake/gpt", "variant": "max"})
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "two"})
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed", events
    runs = [c for c in map(json.loads, (fake_env / "opencode_calls.log").read_text().splitlines()) if c[:1] == ["run"]][-2:]
    assert runs[0][runs[0].index("--model") + 1] == "fake/gpt#max" and runs[1][runs[1].index("--model") + 1] == "fake/gpt", runs
    assert any("no 'max' reasoning level" in str(e) for e in events), events
    threads_url = f"/api/v1/documents/{doc['document_id']}/threads"
    messages = (await api.get(threads_url)).json()["threads"][0]["messages"]
    assert messages[-1]["turn_model"] == {"model": "fake/gpt", "variant": None, "reported": False}
    (fake_env / "assistant_message.json").write_text(json.dumps({"type": "assistant", "id": "msg_reported",
        "model": {"providerID": "fake", "id": "gpt", "variant": "medium"}}))
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "three"})
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    messages = (await api.get(threads_url)).json()["threads"][0]["messages"]
    assert messages[-1]["turn_model"] == {"model": "fake/gpt", "variant": "medium", "reported": True}
    assert messages[-3]["turn_model"]["variant"] is None
    variants = (await api.get("/api/v1/providers/opencode/models")).json()["variants"]
    assert "xhigh" in variants and "none" in variants


def test_monitor_send_follows_the_version(monkeypatch):
    from backend.app import monitor

    monkeypatch.setattr(monitor, "_bin", lambda ctx, provider: "opencode")
    v1, _ = monitor._send_argv(None, "opencode", "s1", "hi", "/p", "1.18.3")
    v2, _ = monitor._send_argv(None, "opencode", "s1", "hi", "/p", "opencode v2.3.2")
    assert v1[v1.index("--dir") + 1] == "/p" and "--dir" not in v2 and v2[-2:] == ["--", "hi"]


@pytest.mark.parametrize("version", ["opencode v2.3.2", "1.18.3"])
async def test_only_an_effort_on_a_machine_uses_its_own_default_model(fake_env: Path, tmp_path: Path, version):
    (fake_env / "opencode_config.json").write_text(json.dumps({"model": "remote/own-default"}))
    envf = tmp_path / "env-fwd.sh"
    envf.write_text("export X=1\n")
    ad = OpenCodeCliAdapter(ProviderConfig(bin=str(FAKES / "fake-opencode")))
    rex = RemoteExec([str(FAKES / "fake-ssh"), "box"], {"opencode": str(FAKES / "fake-opencode")}, str(tmp_path),
                     env_file=str(envf), versions={"opencode": version})
    h = await ad.resume_turn(TurnContext(prompt="hi", workspace=tmp_path, native_session_id=None, cwd=tmp_path,
                                         variant="high", remote=rex))
    script = h.args[-1]
    if version.startswith("1."):
        assert "--variant high" in script and "--model" not in script, script
    else:
        assert "--model" in script and "remote/own-default#high" in script and "--variant" not in script, script
        calls = [json.loads(x) for x in (fake_env / "opencode_calls.log").read_text().splitlines()]
        assert ["debug", "config"] in calls  # asked on the machine (through ssh)
    assert envf.exists()  # left for the turn, which sources and deletes it
    # unreachable machine: no model, so the effort cannot be carried; the turn still starts
    down = RemoteExec([str(FAKES / "fake-ssh"), "unreachable-box"], {"opencode": "opencode"}, "/w", versions={"opencode": "2.3.2"})
    assert await ad.remote_default_model(down) == {"model": None, "variant": None}


@pytest.mark.parametrize("version", ["1.18.3", "opencode v2.3.2"])
async def test_a_turn_runs_in_the_documents_folder_whatever_the_servers_pwd(running_app, settings, workspace, fake_env: Path,
                                                                          monkeypatch, version):
    """v2 takes its folder from PWD: the server's own (inherited) must not win over the document's folder."""
    (fake_env / "opencode_version").write_text(version)
    monkeypatch.setenv("PWD", "/srv/the-servers-own-folder")
    api = (await running_app(settings)).api
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "one"})
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    sessions = json.loads((fake_env / "opencode_sessions.json").read_text())
    assert sessions[-1]["directory"] == str(workspace), sessions[-1]


async def test_a_long_prompt_goes_on_stdin(tmp_path: Path):
    ad = OpenCodeCliAdapter(ProviderConfig(bin=str(FAKES / "fake-opencode")))
    short = await ad.resume_turn(TurnContext(prompt="-hi", workspace=tmp_path, native_session_id=None, cwd=tmp_path))
    assert short.args[-2:] == ["--", "-hi"] and short.stdin_data is None
    text = "é" * 60_000  # 120 kB: more than one argument may be (128 KiB) with the rest of the command line
    long = await ad.resume_turn(TurnContext(prompt=text, workspace=tmp_path, native_session_id=None, cwd=tmp_path,
                                            attachments=[str(tmp_path / "a.png")]))
    assert long.stdin_data == text.encode() and text not in long.args and "--" not in long.args
    assert long.args[-1] == f"--file={tmp_path / 'a.png'}"
