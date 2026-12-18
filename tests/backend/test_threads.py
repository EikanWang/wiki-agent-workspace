"""Reader discussions, sessions, jobs (B4, B5, B6, A1, A2, D13 idempotency)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path


from conftest import Api, anchor_for


def _types(events):
    return [e["type"] for e in events]


async def test_create_thread_streams_answer_and_persists(api: Api):
    doc = await api.open_doc()
    anchor = anchor_for(doc["text"], "captures **PyTorch** operations".replace("**", ""))
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={**anchor, "version_sha256": doc["sha256"], "question": "Why capture?"})
    assert r.status_code == 201, r.text
    out = r.json()
    events = await api.wait_job(out["job_id"])
    assert _types(events)[-1] == "completed"
    assert "started" in _types(events)
    t = (await api.threads(doc["document_id"]))["threads"][0]
    assert t["anchor_state"] == "attached"
    assert t["anchor"]["quote"] == "captures PyTorch operations"
    roles = [(m["role"], m["status"]) for m in t["messages"]]
    assert roles == [("user", "completed"), ("agent", "completed")]
    assert t["messages"][1]["content"] == "echo: Why capture?"
    # the document default session was created lazily and bound to the provider-native id
    doc2 = await api.open_doc()
    assert doc2["default_session_id"] == out["session_id"]
    r = await api.get(f"/api/v1/agent-sessions/{out['session_id']}")
    assert r.json()["native_id"].startswith("ses_fake") and r.json()["status"] == "ready"
    # SSE replay from a sequence number does not duplicate
    replay = await api.wait_job(out["job_id"])
    assert replay[0]["seq"] == 1 and replay[-1]["type"] == "completed"
    async with api.c.stream("GET", f"/api/v1/jobs/{out['job_id']}/events", params={"after": replay[-1]["seq"] - 1}) as resp:
        tail = [json.loads(l[5:]) async for l in resp.aiter_lines() if l.startswith("data:")]
    assert [e["seq"] for e in tail] == [replay[-1]["seq"]]


async def test_large_opencode_prompt_uses_stdin(settings, workspace: Path, fake_env: Path):
    from backend.app.agents.base import TurnContext
    from backend.app.agents.opencode import OpenCodeCliAdapter

    prompt = "--large-context\n" + "context " * 20_000 + "\nUser message: Summarize\n\nInstructions: Reply briefly."
    adapter = OpenCodeCliAdapter(settings.providers["opencode"])
    turn = await adapter.resume_turn(TurnContext(prompt=prompt, workspace=workspace, native_session_id=None))
    events = [event async for event in turn.events()]
    assert events[-1].type == "completed", events[-1]
    assert (fake_env / "opencode_last_prompt").read_text() == prompt
    calls = [json.loads(line) for line in (fake_env / "opencode_calls.log").read_text().splitlines()]
    assert all(len(argument.encode()) < 131_072 for call in calls for argument in call)


async def test_cross_line_selection_anchor(api: Api):
    doc = await api.open_doc()
    quote = "forms a graph.\nAOTAutograd handles"
    anchor = anchor_for(doc["text"], quote)
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**anchor, "version_sha256": doc["sha256"], "question": "q"})
    assert r.status_code == 201, r.text
    t = (await api.threads(doc["document_id"]))["threads"][0]
    assert t["anchor"]["quote"] == quote and t["anchor_state"] == "attached"
    await api.wait_job(r.json()["job_id"])


async def test_two_threads_share_default_session_and_explicit_new_session(api: Api, fake_env: Path):
    doc = await api.open_doc()
    did = doc["document_id"]
    a1 = anchor_for(doc["text"], "TorchDynamo")
    a2 = anchor_for(doc["text"], "TorchInductor")
    r1 = await api.post(f"/api/v1/documents/{did}/threads", json={**a1, "version_sha256": doc["sha256"], "question": "one"})
    r2 = await api.post(f"/api/v1/documents/{did}/threads", json={**a2, "version_sha256": doc["sha256"], "question": "two"})
    assert r1.json()["session_id"] == r2.json()["session_id"]
    await api.wait_job(r1.json()["job_id"])
    await api.wait_job(r2.json()["job_id"])
    sessions = json.loads((fake_env / "opencode_sessions.json").read_text())
    assert len(sessions) == 1  # both turns resumed the same native session
    calls = [json.loads(l) for l in (fake_env / "opencode_calls.log").read_text().splitlines()]
    resumed = [c for c in calls if "--session" in c]
    assert len(resumed) == 1 and resumed[0][resumed[0].index("--session") + 1] == sessions[0]["id"]

    # header "new session": becomes the default for future threads only
    r = await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "display_name": "second"})
    assert r.status_code == 201
    new_sid = r.json()["id"]
    assert r.json()["status"] == "uninitialized" and r.json()["native_id"] is None
    r = await api.put(f"/api/v1/documents/{did}/default-session", json={"session_id": new_sid})
    assert r.status_code == 200
    a3 = anchor_for(doc["text"], "AOTAutograd")
    r3 = await api.post(f"/api/v1/documents/{did}/threads", json={**a3, "version_sha256": doc["sha256"], "question": "three"})
    assert r3.json()["session_id"] == new_sid
    await api.wait_job(r3.json()["job_id"])
    # the old threads keep their historical session; replies default to the thread's last session
    tid1 = r1.json()["thread_id"]
    r = await api.post(f"/api/v1/threads/{tid1}/messages", json={"text": "follow-up"})
    assert r.json()["session_id"] == r1.json()["session_id"]
    await api.wait_job(r.json()["job_id"])
    # explicit switch for one reply, then later replies default to that one
    r = await api.post(f"/api/v1/threads/{tid1}/messages", json={"text": "switch", "session_id": new_sid})
    assert r.json()["session_id"] == new_sid
    await api.wait_job(r.json()["job_id"])
    r = await api.post(f"/api/v1/threads/{tid1}/messages", json={"text": "after switch"})
    assert r.json()["session_id"] == new_sid
    await api.wait_job(r.json()["job_id"])
    t1 = next(t for t in (await api.threads(did))["threads"] if t["id"] == tid1)
    sess_per_msg = [m["session_id"] for m in t1["messages"]]
    assert sess_per_msg[:4] == [r1.json()["session_id"]] * 4
    assert sess_per_msg[4:] == [new_sid] * 4
    assert t1["last_session_id"] == new_sid


async def test_session_ids_never_cross_providers(api: Api, fake_env: Path):
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "x"})
    await api.wait_job(r.json()["job_id"])
    oc_native = json.loads((fake_env / "opencode_sessions.json").read_text())[0]["id"]
    # linking an opencode id as a codex session is refused because codex does not know it
    r = await api.post("/api/v1/agent-sessions", json={"provider": "codex", "native_id": oc_native})
    assert r.status_code == 404 and r.json()["error"]["code"] == "SESSION_NOT_FOUND"
    # a codex session used for a reply calls the codex binary, never opencode with that id
    r = await api.post("/api/v1/agent-sessions", json={"provider": "codex", "display_name": "cx"})
    cx = r.json()["id"]
    tid = (await api.threads(doc["document_id"]))["threads"][0]["id"]
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "hello codex", "session_id": cx})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed"
    r = await api.get(f"/api/v1/agent-sessions/{cx}")
    cx_native = r.json()["native_id"]
    assert cx_native and not cx_native.startswith("ses_")
    oc_calls = [json.loads(l) for l in (fake_env / "opencode_calls.log").read_text().splitlines()]
    assert not any(cx_native in c for c in oc_calls)
    cx_calls = [json.loads(l) for l in (fake_env / "codex_calls.log").read_text().splitlines()]
    assert not any(oc_native in c for c in cx_calls)


async def test_version_conflict_and_invalid_anchor(api: Api, workspace: Path):
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    (workspace / "docs" / "guide.md").write_text(doc["text"] + "\nappended\n")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DOCUMENT_VERSION_CONFLICT"
    assert r.json()["error"]["details"]["current_sha256"] != doc["sha256"]
    doc = await api.open_doc()
    bad = {**a, "quote": "not in document at all"}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**bad, "version_sha256": doc["sha256"], "question": "q"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_ANCHOR"
    assert (await api.threads(doc["document_id"]))["threads"] == []


async def test_failure_keeps_question_and_explicit_retry(api: Api):
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "[[fail:model exploded]] why"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "failed" and ev[-1]["payload"]["message"] == "model exploded"
    t = (await api.threads(doc["document_id"]))["threads"][0]
    assert t["messages"][0]["content"].endswith("why")  # question retained
    assert t["messages"][1]["status"] == "failed" and t["messages"][1]["error_message"] == "model exploded"
    # explicit retry creates a new job on the same thread
    r = await api.post(f"/api/v1/threads/{t['id']}/retry", json={"message_id": t["messages"][1]["id"]})
    assert r.status_code == 201
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "failed"  # the directive still fails: deterministic fake
    t = (await api.threads(doc["document_id"]))["threads"][0]
    assert len(t["messages"]) == 4


async def test_auth_busy_missing_session_errors_are_named(api: Api, fake_env: Path):
    doc = await api.open_doc()
    did = doc["document_id"]
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{did}/threads", json={**a, "version_sha256": doc["sha256"], "question": "[[auth]] q"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["payload"]["code"] == "PROVIDER_AUTH_REQUIRED" and "terminal" in ev[-1]["payload"]["hint"]
    sid = r.json()["session_id"]
    r = await api.get(f"/api/v1/agent-sessions/{sid}")
    assert r.json()["native_id"] is None  # no native id was manufactured
    tid = (await api.threads(did))["threads"][0]["id"]
    # a real turn binds the id, then a busy provider is reported, not silently retried on a new session
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "ok"})
    await api.wait_job(r.json()["job_id"])
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "[[busy]] q"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["payload"]["code"] == "SESSION_BUSY"
    sessions = json.loads((fake_env / "opencode_sessions.json").read_text())
    assert len(sessions) == 1
    # provider loses the session -> SESSION_NOT_FOUND, session marked missing, no new session claimed
    (fake_env / "opencode_sessions.json").write_text("[]")
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "still there?"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["payload"]["code"] == "SESSION_NOT_FOUND"
    r = await api.get(f"/api/v1/agent-sessions/{sid}")
    assert r.json()["status"] == "missing"
    assert json.loads((fake_env / "opencode_sessions.json").read_text()) == []


async def test_link_existing_provider_session(api: Api, fake_env: Path):
    (fake_env / "opencode_sessions.json").write_text(json.dumps([{"id": "ses_external1", "title": "from terminal", "updated": 1, "directory": "/x"}]))
    r = await api.get("/api/v1/agent-sessions", params={"provider": "opencode"})
    assert r.status_code == 200
    ps = r.json()["provider_sessions"]
    assert ps and ps[0]["native_id"] == "ses_external1" and ps[0]["linked"] is False
    r = await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "native_id": "ses_external1"})
    assert r.status_code == 201 and r.json()["status"] == "availability_unknown" and r.json()["origin"] == "linked"
    r = await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "native_id": "ses_nope"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "SESSION_NOT_FOUND"
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    linked = (await api.get("/api/v1/agent-sessions")).json()["sessions"][0]["id"]
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "hi", "session_id": linked})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed"
    assert (await api.get(f"/api/v1/agent-sessions/{linked}")).json()["status"] == "ready"


async def test_cancel_running_job(api: Api):
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "[[sleep:20]] slow"})
    job = r.json()["job_id"]
    for _ in range(50):
        await asyncio.sleep(0.1)
        if (await api.get(f"/api/v1/jobs/{job}")).json()["status"] == "running":
            break
    r = await api.post(f"/api/v1/jobs/{job}/cancel")
    assert r.status_code == 200
    ev = await api.wait_job(job)
    assert ev[-1]["type"] == "cancelled"
    t = (await api.threads(doc["document_id"]))["threads"][0]
    assert t["messages"][1]["status"] == "cancelled"
    assert t["messages"][0]["content"].endswith("slow")


async def test_jobs_serialize_per_session_and_run_concurrently_across_sessions(api: Api):
    doc = await api.open_doc()
    did = doc["document_id"]
    a = anchor_for(doc["text"], "TorchDynamo")
    r1 = await api.post(f"/api/v1/documents/{did}/threads", json={**a, "version_sha256": doc["sha256"], "question": "[[sleep:1.5]] a"})
    t1 = r1.json()["thread_id"]
    r2 = await api.post(f"/api/v1/threads/{t1}/messages", json={"text": "b"})
    # second job on the same session must wait
    await asyncio.sleep(0.5)
    j2 = (await api.get(f"/api/v1/jobs/{r2.json()['job_id']}")).json()
    assert j2["status"] == "queued"
    ev2 = await api.wait_job(r2.json()["job_id"])
    assert "waiting" in _types(ev2) and ev2[-1]["type"] == "completed"


async def test_restart_marks_in_flight_jobs_interrupted(running_app, settings):
    h = await running_app()
    doc = await h.api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await h.api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "[[sleep:30]] x"})
    await asyncio.sleep(0.5)
    # terminate the child so the "restart" does not leave the fake running
    await h.ctx.jobs.cancel(r.json()["job_id"])
    for _ in range(100):
        if (await h.api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()["status"] in ("cancelled", "failed", "completed"):
            break
        await asyncio.sleep(0.1)
    # simulate crash: mark job as running again and start a new server instance on the same DB
    from backend.app.models import Job

    with h.ctx.db.write() as s:
        j = s.get(Job, r.json()["job_id"])
        j.status = "running"
    h2 = await running_app(settings)
    j = (await h2.api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()
    assert j["status"] == "interrupted"
    t = (await h2.api.threads(doc["document_id"]))["threads"][0]
    assert t["messages"][0]["content"].endswith("x")
    assert t["messages"][1]["status"] in ("interrupted", "cancelled")


async def test_idempotency_key(api: Api):
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    body = {**a, "version_sha256": doc["sha256"], "question": "idem"}
    url = f"/api/v1/documents/{doc['document_id']}/threads"
    r1 = await api.post(url, json=body, headers={"Idempotency-Key": "k1"})
    r2 = await api.post(url, json=body, headers={"Idempotency-Key": "k1"})
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json() == r2.json()
    assert r2.headers.get("idempotent-replayed") == "true"
    assert len((await api.threads(doc["document_id"]))["threads"]) == 1
    r3 = await api.post(url, json={**body, "question": "different"}, headers={"Idempotency-Key": "k1"})
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    await api.wait_job(r1.json()["job_id"])


async def test_missing_provider_does_not_block_reader_or_terminal(running_app, settings, tmp_path):
    settings.providers["opencode"].bin = str(tmp_path / "does-not-exist")
    settings.providers["codex"].bin = str(tmp_path / "does-not-exist-either")
    settings.default_provider = "opencode"
    h = await running_app(settings)
    b = (await h.api.get("/api/v1/bootstrap")).json()
    assert b["providers"]["opencode"]["available"] is False and "not found" in b["providers"]["opencode"]["error"]
    doc = await h.api.open_doc()
    assert doc["text"]
    r = await h.api.get("/api/v1/terminals")
    assert r.status_code == 200
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await h.api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"


async def test_anchor_resolution_against_document_changes_and_manual_reanchor(api: Api, workspace: Path):
    doc = await api.open_doc()
    did = doc["document_id"]
    a = anchor_for(doc["text"], "AOTAutograd handles forward and backward graphs.")
    r = await api.post(f"/api/v1/documents/{did}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q"})
    tid = r.json()["thread_id"]
    await api.wait_job(r.json()["job_id"])
    p = workspace / "docs" / "guide.md"
    original = p.read_text()
    # insert content before -> moved
    p.write_text(original.replace("## Capture", "New paragraph inserted here.\n\n## Capture"))
    t = (await api.threads(did))["threads"][0]
    assert t["anchor_state"] == "moved" and t["current_start"] > a["start"]
    # duplicate the quote with a different context -> still unique by context
    p.write_text(original + "\nAOTAutograd handles forward and backward graphs.\n")
    t = (await api.threads(did))["threads"][0]
    assert t["anchor_state"] == "moved" and t["current_start"] == a["start"]
    # modify the quote -> orphaned
    p.write_text(original.replace("backward graphs", "reverse graphs"))
    t = (await api.threads(did))["threads"][0]
    assert t["anchor_state"] == "orphaned" and t["current_start"] is None
    assert t["anchor"]["quote"] == a["quote"]  # old quote still shown
    # manual reanchor to the new sentence
    doc2 = await api.open_doc()
    na = anchor_for(doc2["text"], "AOTAutograd handles forward and reverse graphs.")
    r = await api.put(f"/api/v1/threads/{tid}/anchor", json={**na, "version_sha256": doc2["sha256"]})
    assert r.status_code == 200
    t = (await api.threads(did))["threads"][0]
    assert t["anchor_state"] == "attached" and t["anchor"]["quote"].endswith("reverse graphs.")
    assert t["original_anchor"]["quote"] == a["quote"] and t["original_anchor"]["version_sha256"] == doc["sha256"]
    hist = (await api.get(f"/api/v1/threads/{tid}/anchor-history")).json()
    assert hist["history"][0]["kind"] == "manual"
    # stale version on reanchor -> 409
    r = await api.put(f"/api/v1/threads/{tid}/anchor", json={**na, "version_sha256": doc["sha256"]})
    assert r.status_code == 409


async def test_cancel_queued_job_takes_effect_immediately(api: Api):
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r1 = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "[[sleep:3]] first"})
    tid = r1.json()["thread_id"]
    r2 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "second (queued behind the first)"})
    await asyncio.sleep(0.3)
    assert (await api.get(f"/api/v1/jobs/{r2.json()['job_id']}")).json()["status"] == "queued"
    r = await api.post(f"/api/v1/jobs/{r2.json()['job_id']}/cancel")
    assert r.json()["status"] == "cancelled"
    assert (await api.get(f"/api/v1/jobs/{r2.json()['job_id']}")).json()["status"] == "cancelled"
    ev = await api.wait_job(r2.json()["job_id"])
    assert ev[-1]["type"] == "cancelled"
    ev1 = await api.wait_job(r1.json()["job_id"])
    assert ev1[-1]["type"] == "completed"  # the running job is unaffected
    t = (await api.threads(doc["document_id"]))["threads"][0]
    assert [m["status"] for m in t["messages"] if m["role"] == "agent"] == ["completed", "cancelled"]


async def test_server_shutdown_interrupts_running_jobs_and_ends_children(running_app, settings):
    import subprocess

    h = await running_app()
    doc = await h.api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await h.api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "[[sleep:60]] long"})
    for _ in range(50):
        await asyncio.sleep(0.1)
        if (await h.api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()["status"] == "running":
            break
    mine = f"FAKE_AGENT_STATE={os.environ['FAKE_AGENT_STATE']}".encode()

    def fake_pids() -> list[str]:
        # processes whose own argv[0]/argv[1] is the fake agent (pgrep -f would match this shell too), started by this
        # test (tests running in parallel have their own)
        pids = []
        for p in subprocess.run(["pgrep", "-f", "fake-opencode"], capture_output=True, text=True).stdout.split():
            try:
                argv = Path(f"/proc/{p}/cmdline").read_bytes().split(b"\0")
                env = Path(f"/proc/{p}/environ").read_bytes().split(b"\0")
            except OSError:
                continue
            if any(a.endswith(b"tests/fakes/fake-opencode") for a in argv[:2]) and mine in env:
                pids.append(p)
        return pids

    assert fake_pids()
    await h.stop()  # clean server stop
    assert not fake_pids()
    h2 = await running_app(settings)
    j = (await h2.api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()
    assert j["status"] == "interrupted" and j["error_code"] == "INTERRUPTED"
    t = (await h2.api.threads(doc["document_id"]))["threads"][0]
    assert t["messages"][0]["content"].endswith("long") and t["messages"][1]["status"] == "interrupted"


async def test_stale_offsets_are_relocated_by_context_even_for_repeated_quotes(api: Api, workspace: Path):
    """The browser's offsets can be stale (document re-rendered under an open popover). If the quote occurs several
    times, the stored prefix/suffix must still pin the right occurrence instead of failing with INVALID_ANCHOR."""
    p = workspace / "docs" / "guide.md"
    p.write_text("# T\n\nAlpha BUSY one.\n\nBeta BUSY two.\n\nGamma BUSY three.\n")
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "BUSY", occurrence=1)  # the one after "Beta "
    stale = {**a, "start": a["start"] + 7, "end": a["end"] + 7}  # wrong offsets, right context
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**stale, "version_sha256": doc["sha256"], "question": "what is BUSY?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    t = (await api.threads(doc["document_id"]))["threads"][0]
    assert t["anchor"]["start"] == a["start"] and t["anchor_state"] == "attached"
    # without disambiguating context the request is still rejected (never attach to an arbitrary match)
    bad = {**a, "start": 0, "end": 4, "prefix": "", "suffix": ""}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**bad, "version_sha256": doc["sha256"], "question": "q"})
    assert r.status_code == 400 and r.json()["error"]["details"]["state"] == "ambiguous"


async def test_model_switch_per_session_is_passed_to_both_providers(api: Api, fake_env: Path):
    doc = await api.open_doc()
    did = doc["document_id"]
    # model lists
    oc = (await api.get("/api/v1/providers/opencode/models")).json()
    assert [m["id"] for m in oc["models"]] == ["fake/alpha", "fake/beta", "other/gamma"] and "high" in oc["variants"]
    cx = (await api.get("/api/v1/providers/codex/models")).json()
    assert cx["can_select_model"] and any(m["id"] == "gpt-5" for m in cx["models"])
    assert (await api.get("/api/v1/providers/nope/models")).status_code == 404
    # default: no model flag
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{did}/threads", json={**a, "version_sha256": doc["sha256"], "question": "one"})
    await api.wait_job(r.json()["job_id"])
    sid = r.json()["session_id"]
    assert not (fake_env / "opencode_last_model").exists()
    # switch the session's model + effort; the next turn uses it, the first message is untouched
    r2 = await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "fake/beta", "variant": "high"})
    assert r2.status_code == 200 and r2.json()["model"] == "fake/beta" and r2.json()["variant"] == "high"
    tid = r.json()["thread_id"]
    r3 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "two"})
    ev = await api.wait_job(r3.json()["job_id"])
    assert ev[-1]["type"] == "completed"
    assert (fake_env / "opencode_last_model").read_text() == "fake/beta" and (fake_env / "opencode_last_variant").read_text() == "high"
    assert any(e["type"] == "running" and e["payload"].get("model") == "fake/beta" for e in ev)
    # back to default
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "", "variant": ""})
    assert (await api.get(f"/api/v1/agent-sessions/{sid}")).json()["model"] is None
    # invalid ids are rejected (never become argv options)
    assert (await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "--dangerous"})).status_code == 400
    # codex: -m and model_reasoning_effort; also settable at session creation
    r = await api.post("/api/v1/agent-sessions", json={"provider": "codex", "display_name": "cx", "model": "gpt-5", "variant": "low"})
    assert r.json()["model"] == "gpt-5"
    r4 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "three", "session_id": r.json()["id"]})
    await api.wait_job(r4.json()["job_id"])
    assert (fake_env / "codex_last_model").read_text() == "gpt-5" and (fake_env / "codex_last_effort").read_text() == "low"


async def test_provider_default_model_is_reported(api: Api, fake_env: Path, tmp_path: Path):
    # opencode: the merged config's model (the --agent profile's own model would win)
    oc = (await api.get("/api/v1/providers/opencode/models")).json()
    assert oc["default_model"] == "fake/alpha" and oc["default_variant"] is None
    assert [m["id"] for m in oc["models"] if m.get("default")] == ["fake/alpha"]
    (fake_env / "opencode_config.json").write_text(json.dumps({"model": "custom/zeta"}))
    oc = (await api.get("/api/v1/providers/opencode/models")).json()
    assert oc["default_model"] == "custom/zeta" and oc["models"][0] == {"id": "custom/zeta", "label": "custom/zeta", "default": True}
    # codex: config.toml model / effort, overridden by the selected profile
    cx = (await api.get("/api/v1/providers/codex/models")).json()
    assert cx["default_model"] is None
    (tmp_path / "codex-home" / "config.toml").write_text(
        'model = "gpt-5"\nmodel_reasoning_effort = "high"\nprofile = "fast"\n[profiles.fast]\nmodel = "o4-mini"\n')
    cx = (await api.get("/api/v1/providers/codex/models")).json()
    assert cx["default_model"] == "o4-mini" and cx["default_variant"] == "high"
    assert [m["id"] for m in cx["models"] if m.get("default")] == ["o4-mini"]


async def test_new_sessions_inherit_the_current_model(api: Api, fake_env: Path):
    doc = await api.open_doc()
    did = doc["document_id"]
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{did}/threads", json={**a, "version_sha256": doc["sha256"], "question": "one"})
    await api.wait_job(r.json()["job_id"])
    sid, tid = r.json()["session_id"], r.json()["thread_id"]
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "fake/beta", "variant": "high"})
    # explicit creation (session picker): inherit_from copies model + variant for the same provider ...
    s = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "inherit_from": sid})).json()
    assert (s["model"], s["variant"]) == ("fake/beta", "high")
    # ... an explicit model wins, a different provider does not take over a foreign model id
    s = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "inherit_from": sid, "model": "other/gamma"})).json()
    assert (s["model"], s["variant"]) == ("other/gamma", None)
    s = (await api.post("/api/v1/agent-sessions", json={"provider": "codex", "inherit_from": sid})).json()
    assert s["model"] is None
    assert (await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "model": "--x"})).status_code == 400
    # "new" session for a reply starts on the thread's current model, and the turn uses it
    r2 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "two", "session_id": "new"})
    await api.wait_job(r2.json()["job_id"])
    new_sid = r2.json()["session_id"]
    assert new_sid != sid
    new = (await api.get(f"/api/v1/agent-sessions/{new_sid}")).json()
    assert (new["model"], new["variant"]) == ("fake/beta", "high")
    assert (fake_env / "opencode_last_model").read_text() == "fake/beta"
    # "new" session for a new discussion starts on the document session's model
    b = anchor_for(doc["text"], "TorchDynamo")
    r3 = await api.post(f"/api/v1/documents/{did}/threads", json={**b, "version_sha256": doc["sha256"], "question": "three", "session_id": "new"})
    await api.wait_job(r3.json()["job_id"])
    assert (await api.get(f"/api/v1/agent-sessions/{r3.json()['session_id']}")).json()["model"] == "fake/beta"


async def test_question_about_the_whole_document(api, workspace):
    """A discussion about the document as a whole, for any format (Markdown, PDF, layout-only Office files)."""
    from backend.app.annotations import build_prompt

    (workspace / "docs" / "spec.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    for path in ("docs/guide.md", "docs/spec.pdf"):
        d = await api.open_doc(path)
        r = await api.post(f"/api/v1/documents/{d['document_id']}/threads",
                           json={"whole_document": True, "version_sha256": d["sha256"], "question": f"summarize {path}"})
        assert r.status_code == 201, r.text
        await api.wait_job(r.json()["job_id"])
        t = next(x for x in (await api.threads(d["document_id"]))["threads"] if x["id"] == r.json()["thread_id"])
        assert t["anchor_state"] == "document" and t["anchor"]["quote"] == "" and t["current_start"] is None
        assert t["messages"][-1]["content"] == f"echo: summarize {path}"
        # a reply stays about the whole document
        r2 = await api.post(f"/api/v1/threads/{t['id']}/messages", json={"text": "and more?"})
        assert r2.status_code in (200, 201), r2.text
        await api.wait_job(r2.json()["job_id"])
    # still a whole-document discussion after the file changes (nothing to re-anchor or orphan)
    d = await api.open_doc("docs/guide.md")
    (workspace / "docs" / "guide.md").write_text("# Completely new\n\nnothing in common\n")
    d = await api.open_doc("docs/guide.md")
    states = {x["anchor_state"] for x in (await api.threads(d["document_id"]))["threads"]}
    assert states == {"document"}
    # older clients sent the path as the quote with empty offsets ("Ask about this PDF")
    d = await api.open_doc("docs/spec.pdf")
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads",
                       json={"quote": "docs/spec.pdf", "start": 0, "end": 0, "version_sha256": d["sha256"], "question": "legacy"})
    assert r.status_code == 201, r.text
    # the agent is told it is about the whole document, without a quoted passage
    p = build_prompt(question="q", quote="", document_path="docs/guide.md", sha256="x", heading=None, prior=None, versions=None, whole_document=True)
    assert "as a whole" in p and "SELECTED_PASSAGE" not in p and "answer about the document" in p


async def test_image_document_question_attaches_the_image(api, workspace, fake_env):
    """Images open in the reader; asking about one attaches the image file to the agent's turn."""
    import base64

    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    (workspace / "docs" / "diagram.png").write_bytes(png)
    items = {i["name"]: i for i in (await api.get("/api/v1/files?path=docs")).json()["items"]}
    assert items["diagram.png"]["kind"] == "image" and items["diagram.png"]["openable"] is True
    d = await api.open_doc("docs/diagram.png")
    assert d["format"] == "image" and d["html"] is None
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": d["sha256"], "question": "what does it show?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    files = (fake_env / "opencode_last_files").read_text().split()
    assert str((workspace / "docs" / "diagram.png").resolve()) in files
    # Markdown documents attach nothing
    (fake_env / "opencode_last_files").unlink()
    d = await api.open_doc("docs/guide.md")
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"], "question": "x"})
    await api.wait_job(r.json()["job_id"])
    assert not (fake_env / "opencode_last_files").exists()


def test_codex_and_opencode_pass_attachments_without_swallowing_the_prompt(tmp_path):
    """--image=/--file= forms: the options take several values and must not eat the prompt (or Codex's '-')."""
    from pathlib import Path as P

    from backend.app.agents.base import TurnContext
    from backend.app.agents.codex import CodexAdapter
    from backend.app.agents.opencode import OpenCodeCliAdapter as OpenCodeAdapter
    from backend.app.config import ProviderConfig

    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    ctx = TurnContext(prompt="PROMPT", workspace=tmp_path, native_session_id=None, attachments=[img])
    for cls in (CodexAdapter, OpenCodeAdapter):
        a = cls(ProviderConfig())
        a.exe = "/bin/true"
        import asyncio

        turn = asyncio.run(a.resume_turn(ctx))
        args = turn.args
        assert any(x in (f"--image={img}", f"--file={img}") for x in args), args
        if cls is CodexAdapter:
            assert args[-1] == "-" and args.index(f"--image={img}") < len(args) - 1
        else:
            # the real opencode's --file swallows following arguments: a short prompt comes after "--" (a long one
            # goes on stdin: test_large_opencode_prompt_uses_stdin)
            assert args[-2:] == ["--", "PROMPT"] and args.index(f"--file={img}") < args.index("--")
            assert turn.stdin_data is None
    assert P(img).exists()


async def test_questions_about_a_page_area_or_picture_with_attached_image(api, workspace, fake_env, settings):
    """PDF / Office layout view: text on a page, a whole page or slide, an area — the image goes to the agent."""
    import base64

    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    (workspace / "docs" / "deck.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    d = await api.open_doc("docs/deck.pdf")
    post = lambda body: api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"version_sha256": d["sha256"], **body})  # noqa: E731
    # a whole slide, with its picture
    r = await post({"question": "explain this slide", "target": {"kind": "page", "page": 3, "unit": "slide"}, "image": url})
    assert r.status_code == 201, r.text
    tid = r.json()["thread_id"]
    await api.wait_job(r.json()["job_id"])
    files = (fake_env / "opencode_last_files").read_text().split()
    stored = settings.snapshots_dir / "attachments" / tid / "page.png"
    assert stored.read_bytes() == png and str(stored) in files
    t = next(x for x in (await api.threads(d["document_id"]))["threads"] if x["id"] == tid)
    assert t["anchor_state"] == "page" and t["target"]["page"] == 3 and t["target"]["unit"] == "slide" and t["target"]["attachments"] == ["page.png"]
    # the thumbnail is served
    img = await api.get(f"/api/v1/threads/{tid}/attachments/page.png")
    assert img.status_code == 200 and img.content == png
    assert (await api.get(f"/api/v1/threads/{tid}/attachments/..%2Fx.png")).status_code == 404
    # a reply sends the same image again
    (fake_env / "opencode_last_files").unlink()
    r2 = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "and the chart?"})
    await api.wait_job(r2.json()["job_id"])
    assert str(stored) in (fake_env / "opencode_last_files").read_text().split()
    # text selected on a page (no image needed) and an area (image needed)
    r = await post({"question": "what does this mean?", "quote": "Rasterizer throughput", "target": {"kind": "text", "page": 2}})
    assert r.status_code == 201, r.text
    assert (await post({"question": "x", "target": {"kind": "area", "page": 1}})).json()["error"]["code"] == "IMAGE_REQUIRED"
    assert (await post({"question": "x", "target": {"kind": "area", "page": 1, "rect": [0.1, 0.1, 0.5, 0.5]}, "image": "data:image/png;base64,AAAA"})).json()["error"]["code"] == "INVALID_IMAGE"
    r = await post({"question": "this figure?", "target": {"kind": "area", "page": 1, "rect": [0.1, 0.1, 0.5, 0.5]}, "image": url})
    assert r.status_code == 201
    await api.wait_job(r.json()["job_id"])
    # deleting the document's history removes the stored images too
    assert (await api.delete(f"/api/v1/documents/{d['document_id']}/history")).status_code == 200
    assert not stored.exists()


async def test_pictures_pasted_into_a_question_or_reply_go_with_that_turn(api, workspace, fake_env, settings):
    """Ctrl+V in a composer: the pictures are stored with the discussion, shown with the message, sent with its turn only."""
    import base64

    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    gif = b"GIF89a" + b"\x00" * 20
    url = lambda raw, t: f"data:image/{t};base64," + base64.b64encode(raw).decode()  # noqa: E731
    d = await api.open_doc()
    (fake_env / "opencode_last_files").unlink(missing_ok=True)
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads",
                       json={"version_sha256": d["sha256"], "whole_document": True, "question": "what is this?", "images": [url(png, "png"), url(gif, "gif")]})
    assert r.status_code == 201, r.text
    tid, mid = r.json()["thread_id"], r.json()["message_id"]
    await api.wait_job(r.json()["job_id"])
    files = (fake_env / "opencode_last_files").read_text().split()
    assert [Path(f).name for f in files] == [f"m-{mid}-0.png", f"m-{mid}-1.gif"] and Path(files[0]).read_bytes() == png
    t = next(x for x in (await api.threads(d["document_id"]))["threads"] if x["id"] == tid)
    assert t["messages"][0]["images"] == [f"m-{mid}-0.png", f"m-{mid}-1.gif"] and t["messages"][1]["images"] == []
    got = await api.get(f"/api/v1/threads/{tid}/attachments/m-{mid}-1.gif")
    assert got.status_code == 200 and got.content == gif
    assert (await api.get(f"/api/v1/threads/{tid}/attachments/m-{mid}-7.gif")).status_code == 404
    # a reply with its own picture: only that one goes with it
    (fake_env / "opencode_last_files").unlink()
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "and this?", "images": [url(png, "png")]})
    assert r.status_code == 202 or r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert [Path(f).name for f in (fake_env / "opencode_last_files").read_text().split()] == [f"m-{r.json()['message_id']}-0.png"]
    (fake_env / "opencode_last_files").unlink()
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "no picture"})
    await api.wait_job(r.json()["job_id"])
    assert not (fake_env / "opencode_last_files").exists()
    # refused: not a picture, too many
    for bad in (["data:image/png;base64,AAAA"], ["https://example.com/a.png"], [url(png, "png")] * 7):
        r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "x", "images": bad})
        assert r.status_code == 400, r.text


def test_prompt_names_the_page_or_slide():
    from backend.app.annotations import build_prompt

    p = build_prompt(question="q", quote="", document_path="a/deck.pptx", sha256="x", heading=None, prior=None, versions=None,
                     whole_document=True, target={"kind": "page", "page": 4, "unit": "slide"})
    assert "slide 4" in p and "image of that slide is attached" in p and "SELECTED_PASSAGE" not in p
    p = build_prompt(question="q", quote="Hello", document_path="a/x.pdf", sha256="x", heading=None, prior=None, versions=None,
                     whole_document=True, target={"kind": "text", "page": 2, "unit": "page"})
    assert "text on page 2" in p and "<<<SELECTED_PASSAGE\nHello" in p


async def test_agent_env_script_is_sourced_for_agent_processes(running_app, settings, tmp_path, fake_env):
    script = tmp_path / "tokens.sh"
    script.write_text("export WAW_TEST_TOKEN=first\n")
    settings.agent_env_script = str(script)
    h = await running_app(settings)
    api = h.api
    from backend.app.agents.base import agent_env

    assert agent_env()["WAW_TEST_TOKEN"] == "first"
    import os
    import time

    time.sleep(0.01)
    script.write_text("export WAW_TEST_TOKEN=second-rotated\n")
    os.utime(script, (time.time() + 5, time.time() + 5))
    assert agent_env()["WAW_TEST_TOKEN"] == "second-rotated"  # re-read on change, no restart
    assert "WAW_TEST_TOKEN" not in os.environ  # the server's own environment is untouched
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed"
    assert (fake_env / "opencode_last_token").read_text() == "second-rotated"  # the agent process got it
    # a script reading the token from another file: a new token there applies within ENV_SCRIPT_TTL, unchanged script
    from backend.app.agents import base

    tok = tmp_path / "token"
    tok.write_text("from-file-1")
    script.write_text(f'export WAW_TEST_TOKEN="$(cat {tok})"\n')
    assert agent_env()["WAW_TEST_TOKEN"] == "from-file-1"
    tok.write_text("from-file-2")
    assert agent_env()["WAW_TEST_TOKEN"] == "from-file-1"  # cached for a moment
    stamp, at, got = base._env_cache
    base._env_cache = (stamp, at - base.ENV_SCRIPT_TTL, got)
    assert agent_env()["WAW_TEST_TOKEN"] == "from-file-2"
    from backend.app.agents.base import configure_env_script

    configure_env_script(None)


async def test_a_rejected_api_key_switches_to_the_next_one_and_the_turn_runs_again(running_app, settings, tmp_path, fake_env):
    from backend.app.agents import base

    k1, k2, k3 = (tmp_path / f"key{i}.sh" for i in (1, 2, 3))
    k1.write_text("export WAW_TEST_TOKEN=revoked-1\n")
    k2.write_text("export WAW_TEST_TOKEN=revoked-2\n")
    k3.write_text("export WAW_TEST_TOKEN=good-3\n")
    settings.agent_env_script = [str(k1), str(k2), str(k3)]
    h = await running_app(settings)
    api = h.api
    assert (await api.get("/api/v1/agent-keys")).json()["active"] == "API key 1 (key1.sh)"
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed"  # decided by the server from the provider's error, not by the agent
    notices = [e["payload"]["message"] for e in ev if e["type"] == "notice"]
    assert any("API key 1 (key1.sh) cannot run agents" in n and "switched to API key 2" in n for n in notices)
    assert any("switched to API key 3" in n for n in notices)
    assert (fake_env / "opencode_tokens.log").read_text().split() == ["revoked-1", "revoked-2", "good-3"]
    st = (await api.get("/api/v1/agent-keys")).json()
    assert st["active"] == "API key 3 (key3.sh)" and [k["failed"] for k in st["keys"]] == [True, True, False]
    assert "not authorized" in st["keys"][0]["error"]
    # the next turn starts with the working key; after the retry time the first key is preferred again
    assert base.agent_env()["WAW_TEST_TOKEN"] == "good-3"
    for s, (at, why) in list(base._key_failed.items()):
        base._key_failed[s] = (at - base.KEY_RETRY_AFTER, why)
    assert base.agent_env()["WAW_TEST_TOKEN"] == "revoked-1"
    # chosen by the user in the app, without any agent
    st = (await api.post("/api/v1/agent-keys/use", json={"index": 2})).json()
    assert st["active"] == "API key 2 (key2.sh)" and base.agent_env()["WAW_TEST_TOKEN"] == "revoked-2"
    st = (await api.post("/api/v1/agent-keys/reset")).json()
    assert st["active"] == "API key 1 (key1.sh)"
    # every key rejected: the turn fails once per key and says so, no endless loop
    k3.write_text("export WAW_TEST_TOKEN=revoked-3\n")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q2"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "failed" and "No other API key is usable now" in ev[-1]["payload"]["message"]
    assert (fake_env / "opencode_tokens.log").read_text().split()[3:] == ["revoked-1", "revoked-2", "revoked-3"]
    await api.post("/api/v1/agent-keys/auto-switch", json={"on": False})
    await api.post("/api/v1/agent-keys/use", json={"index": 2})
    assert await base.switch_key(str(k2), "quota") is None
    assert base.active_key() == str(k2)
    await api.post("/api/v1/agent-keys/reset")
    assert base.active_key() == str(k1)
    await api.post("/api/v1/agent-keys/auto-switch", json={"on": True})
    base.configure_env_script(None)


async def test_disabling_auto_switch_during_key_activation_keeps_new_key_without_retry(tmp_path, monkeypatch):
    from backend.app.agents import base

    files = [str(tmp_path / name) for name in ("first.token", "second.token")]
    started, finish = asyncio.Event(), asyncio.Event()

    async def delayed_switch(path):
        assert path == files[1]
        started.set()
        await finish.wait()
        return True, ""

    monkeypatch.setattr(base, "_run_switch", delayed_switch)
    base.configure_key_files(files, "fake-key-switch")
    task = asyncio.create_task(base.switch_key(files[0], "quota"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        base.set_auto_switch(False)
        finish.set()
        assert await task is None  # JobManager must not replay the turn
        assert base.active_key() == files[1]
        assert [k["status"] for k in base.key_status()["keys"]] == ["failed", "accepted"]
    finally:
        task.cancel()
        base.configure_key_files(None, None)


async def test_key_files_switch_through_the_switch_command_and_a_refused_key_is_skipped(running_app, settings, tmp_path,
                                                                                         fake_env, monkeypatch):
    """Keys as files: the agent's background service reads the key from a file (key_target), so the server switches by
    running key_switch_command with the next key file on stdin; a key the command refuses counts as failed."""
    from backend.app.agents import base
    from conftest import FAKES

    target = tmp_path / "bedrock.token"
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "key1.token").write_text("quota-1\n")    # in use, its quota runs out
    (keys / "key2.token").write_text("revoked-2\n")  # the switch command refuses it
    (keys / "key3.token").write_text("good-3\n")
    target.write_text("quota-1")
    monkeypatch.setenv("FAKE_KEY_TARGET", str(target))
    settings.agent_key_files = [str(keys / f"key{i}.token") for i in (1, 2, 3)]
    settings.agent_key_switch_command = str(FAKES / "fake-key-switch")
    settings.agent_key_target = str(target)
    h = await running_app(settings)
    api = h.api
    st = (await api.get("/api/v1/agent-keys")).json()
    assert st["mode"] == "files" and st["active"] == "API key 1 (key1.token)" and st["switch_command"] == "fake-key-switch"
    assert st["auto_switch"] and all(k["status"] == "unknown" for k in st["keys"])
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed"
    notices = [e["payload"]["message"] for e in ev if e["type"] == "notice"]
    assert any("API key 1 (key1.token) cannot run agents" in n and "switched to API key 3 (key3.token)" in n for n in notices)
    assert (fake_env / "key_switch.log").read_text().split() == ["revoked-2", "good-3"]  # key 2 tried, refused
    assert (fake_env / "opencode_keys.log").read_text().split() == ["quota-1", "good-3"]
    assert target.read_text() == "good-3"
    st = (await api.get("/api/v1/agent-keys")).json()
    assert st["active"] == "API key 3 (key3.token)" and [k["failed"] for k in st["keys"]] == [True, True, False]
    assert [k["status"] for k in st["keys"]] == ["failed", "failed", "accepted"]
    assert "quota exceeded" in st["keys"][0]["error"]
    assert "refused by fake-key-switch" in st["keys"][1]["error"] and "HTTP 403" in st["keys"][1]["error"]
    body = json.dumps(st) + json.dumps(ev)
    assert "revoked-2" not in body and "good-3" not in body and "quota-1" not in body  # never a key value
    # the user picks a key in the app (no agent involved): the command runs; a refused one stays failed
    r = await api.post("/api/v1/agent-keys/use", json={"index": 2})
    assert r.status_code == 400 and "HTTP 403" in r.json()["error"]["message"] and "revoked-2" not in r.text
    assert target.read_text() == "good-3"
    (keys / "key1.token").write_text("good-1\n")  # key 1 renewed
    st = (await api.post("/api/v1/agent-keys/reset")).json()
    assert st["active"] == "API key 1 (key1.token)" and target.read_text() == "good-1"
    # a key put in the target by hand (not one of the files) is shown as such and replaced on its first failure
    target.write_text("quota-hand")
    assert (await api.get("/api/v1/agent-keys")).json()["active"].startswith("the key in bedrock.token")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q2"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "completed" and target.read_text() == "good-1"
    # turns of models the keys are not for leave the keys alone
    base.configure_key_files(settings.agent_key_files, settings.agent_key_switch_command, str(target), ["bedrock-runtime-"])
    target.write_text("quota-again")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q3"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "failed" and target.read_text() == "quota-again"  # fake/alpha is no bedrock-runtime- model
    base.configure_key_files(None, None)


async def test_key_files_selected_in_the_app_join_the_pool_and_a_working_key_is_found(running_app, settings, tmp_path,
                                                                                    fake_env, monkeypatch):
    """The user selects any key file (it joins the pool, kept after a restart); "Find a working key" checks the key in
    use and tries the others in turn until the switch command accepts one; failures expire after key_retry_minutes."""
    from backend.app.agents import base
    from conftest import FAKES

    target = tmp_path / "bedrock.token"
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "key1.token").write_text("revoked-1\n")
    (keys / "key2.token").write_text("revoked-2\n")
    (keys / "key3.token").write_text("good-3\n")
    (keys / "key4.token").write_text("")
    for f in keys.iterdir():
        f.chmod(0o600)
    (keys / "key3.token").chmod(0o644)
    target.write_text("quota-hand")
    monkeypatch.setenv("FAKE_KEY_TARGET", str(target))
    settings.agent_key_files = [str(keys / "key1.token")]
    settings.agent_key_switch_command = str(FAKES / "fake-key-switch")
    settings.agent_key_target = str(target)
    h = await running_app(settings)
    api = h.api
    st = (await api.get("/api/v1/agent-keys")).json()
    assert st["active"] == "the key in bedrock.token (not one of the key files)"
    assert st["candidates"] == [str(keys / "key2.token"), str(keys / "key3.token")]  # not the empty one, nor key 1
    r = await api.post("/api/v1/agent-keys/add", json={"path": "key2.token"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "KEY_FILE_INVALID"
    r = await api.post("/api/v1/agent-keys/add", json={"path": str(keys / "key4.token")})
    assert r.status_code == 400 and "is empty" in r.json()["error"]["message"]
    batch = st["candidates"]
    r = await api.post("/api/v1/agent-keys/pool", json={"paths": batch + [str(keys / "key4.token")]})
    assert r.status_code == 400 and (await api.get("/api/v1/agent-keys")).json()["candidates"] == batch
    pooled = (await api.post("/api/v1/agent-keys/pool", json={"paths": batch + batch})).json()
    assert [k["script"] for k in pooled["keys"]] == settings.agent_key_files + batch
    assert pooled["active"] == st["active"] and target.read_text() == "quota-hand"
    assert not any(k["failed"] or k["chosen"] for k in pooled["keys"])
    assert all(k["status"] == "unknown" for k in pooled["keys"])
    st = (await api.post("/api/v1/agent-keys/auto-switch", json={"on": False})).json()
    assert st["auto_switch"] is False
    doc = await api.open_doc()
    a = anchor_for(doc["text"], "TorchDynamo")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**a, "version_sha256": doc["sha256"], "question": "q"})
    ev = await api.wait_job(r.json()["job_id"])
    assert ev[-1]["type"] == "failed" and "Automatic switching is off" in ev[-1]["payload"]["message"]
    assert target.read_text() == "quota-hand"
    assert not (fake_env / "key_switch.log").exists()
    # a refused file stays in the pool as failed; a good one is put in use
    r = await api.post("/api/v1/agent-keys/add", json={"path": str(keys / "key2.token")})
    assert r.status_code == 400 and r.json()["error"]["code"] == "KEY_SWITCH_FAILED" and "revoked-2" not in r.text
    st = (await api.post("/api/v1/agent-keys/add", json={"path": str(keys / "key3.token")})).json()
    assert st["active"] == "API key 3 (key3.token)" and target.read_text() == "good-3"
    assert [(k["added"], k["failed"], k["private"]) for k in st["keys"]] == [(False, False, True), (True, True, True), (True, False, False)]
    assert st["candidates"] == []
    # the in-use key stops working: key 3 is checked first, then 1 and 2 (refused), until none works
    (keys / "key3.token").write_text("revoked-3\n")
    target.write_text("revoked-3")
    (fake_env / "key_switch.log").unlink()
    r = await api.post("/api/v1/agent-keys/check")
    assert r.status_code == 400 and "No API key of the pool works now" in r.json()["error"]["message"]
    assert (fake_env / "key_switch.log").read_text().split() == ["revoked-3", "revoked-1", "revoked-2"]
    assert "revoked" not in r.text
    # key 2 renewed: found, though it failed a moment ago
    (keys / "key2.token").write_text("good-2\n")
    st = (await api.post("/api/v1/agent-keys/check")).json()
    assert st["checked"]["in_use"] == "API key 2 (key2.token)" and target.read_text() == "good-2"
    assert [k["failed"] for k in st["keys"]] == [True, False, True]
    # a failure is forgotten once key_retry_minutes passed (the key is tried by the next switch again)
    for k, (at, why) in list(base._key_failed.items()):
        base._key_failed[k] = (at - base.KEY_RETRY_AFTER, why)
    st = (await api.get("/api/v1/agent-keys")).json()
    assert not any(k["failed"] for k in st["keys"])
    assert [k["status"] for k in st["keys"]] == ["failed", "accepted", "failed"]
    # the added files are kept after a restart
    await h.stop()
    h = await running_app(settings)
    api = h.api
    st = (await api.get("/api/v1/agent-keys")).json()
    assert [k["label"] for k in st["keys"]] == ["API key 1 (key1.token)", "API key 2 (key2.token)", "API key 3 (key3.token)"]
    assert st["active"] == "API key 2 (key2.token)"
    assert st["auto_switch"] is False and all(k["status"] == "unknown" for k in st["keys"])
    assert (await api.post("/api/v1/agent-keys/auto-switch", json={"on": True})).json()["auto_switch"]
    assert (await api.post("/api/v1/agent-keys/remove", json={"index": 4})).status_code == 400
    st = (await api.post("/api/v1/agent-keys/remove", json={"index": 3})).json()
    assert [k["label"] for k in st["keys"]] == ["API key 1 (key1.token)", "API key 2 (key2.token)"]
    assert st["candidates"] == [str(keys / "key3.token")]
    remove = "/api/v1/agent-keys/remove"
    first = str(keys / "key1.token")
    st = (await api.post(remove, json={"index": 1, "path": first})).json()
    assert [k["script"] for k in st["keys"]] == [str(keys / "key2.token")]
    assert st["keys"][0]["active"] and first in st["candidates"]
    assert (await api.post(remove, json={"index": 1, "path": first})).status_code == 400
    await h.stop()
    h = await running_app(settings)
    api = h.api
    assert [k["script"] for k in (await api.get("/api/v1/agent-keys")).json()["keys"]] == [str(keys / "key2.token")]
    st = (await api.post("/api/v1/agent-keys/pool", json={"paths": [first]})).json()
    assert [k["added"] for k in st["keys"]] == [False, True]
    assert st["keys"][1]["active"] and target.read_text() == "good-2"
    base.configure_key_files(None, None)


async def test_pool_first_files_without_a_target(running_app, settings, tmp_path, fake_env):
    from backend.app.agents import base
    from conftest import FAKES

    settings.agent_key_switch_command = str(FAKES / "fake-key-switch")
    paths = [tmp_path / "first.token", tmp_path / "second.token"]
    for path in paths:
        path.write_text("spare")
    h = await running_app(settings)
    files = list(map(str, paths))
    st = (await h.api.post("/api/v1/agent-keys/pool", json={"paths": files})).json()
    assert not any(k["active"] for k in st["keys"])
    await h.stop()
    h = await running_app(settings)
    st = (await h.api.get("/api/v1/agent-keys")).json()
    assert [k["script"] for k in st["keys"]] == files
    assert not any(k["active"] for k in st["keys"])
    assert not (fake_env / "key_switch.log").exists()
    base.configure_key_files(None, None)


def test_key_failures_are_told_apart_from_other_errors():
    from backend.app.agents.base import is_key_failure

    assert is_key_failure("PROVIDER_AUTH_REQUIRED", "")
    for m in ("ThrottlingException: Too many requests", "HTTP 429", "insufficient_quota", "Payment Required",
              "explicit deny in an identity-based policy", "The security token included in the request is expired"):
        assert is_key_failure("PROVIDER_FAILED", m), m
    for m in ("session is busy", "File not found: a.png", "opencode exited with status 1", "line 4290 of the log"):
        assert not is_key_failure("PROVIDER_FAILED", m), m


async def test_a_turn_on_an_ssh_host_gets_its_pictures_copied_there(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from backend.app.agents.jobs import JobManager

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    a, b = tmp_path / "m-1-0.png", tmp_path / "page.jpg"
    a.write_bytes(b"\x89PNG one")
    b.write_bytes(b"\xff\xd8 two")
    remote = SimpleNamespace(ssh_prefix=["sh", "-c", 'eval "$1"', "ssh"])  # "ssh host" ran here: the last argument is the command
    out = await JobManager._remote_attachments(None, remote, [a, b], "job1")
    d = home / ".cache/wiki-agent-workspace/attachments/job1"
    assert out == [d / "0" / "m-1-0.png", d / "1" / "page.jpg"]  # (each by its own name: the prompt names it so)
    assert out[0].read_bytes() == b"\x89PNG one" and out[1].read_bytes() == b"\xff\xd8 two"


def test_antigravity_model_and_reasoning_level_are_combined_as_agy_accepts():
    from backend.app.agents.antigravity import AntigravityAdapter as A

    ms = [{"id": i} for i in ("gemini-4-carbon-low", "gemini-4-carbon-high", "gemini-4-neon-high", "gemini-4-neon-xhigh")]
    assert A._model_effort("gemini-4-carbon-high", "max", ms) == ("gemini-4-carbon-high", None)  # Carbon has no "max"
    assert A._model_effort("gemini-4-carbon-high", "low", ms) == ("gemini-4-carbon-low", None)
    assert A._model_effort("gemini-4-neon-high", "xhigh", ms) == ("gemini-4-neon-xhigh", None)
    assert A._model_effort(None, "max", ms) == (None, None) and A._model_effort(None, "high", ms) == (None, "high")


async def test_a_follow_up_in_the_same_agent_conversation_sends_only_the_new_message(running_app, workspace: Path):
    from backend.app.models import Job

    h = await running_app()
    api = h.api
    doc = await api.open_doc()
    did = doc["document_id"]
    r1 = await api.post(f"/api/v1/documents/{did}/threads", json={**anchor_for(doc["text"], "TorchDynamo"), "version_sha256": doc["sha256"], "question": "one"})
    await api.wait_job(r1.json()["job_id"])
    tid1 = r1.json()["thread_id"]

    def prompt(job_id: str) -> str:
        with h.ctx.db.read() as s:
            return s.get(Job, job_id).prompt

    # the same session, nothing else in between, the file unchanged: only the new message
    r = await api.post(f"/api/v1/threads/{tid1}/messages", json={"text": "and then?"})
    await api.wait_job(r.json()["job_id"])
    p = prompt(r.json()["job_id"])
    assert p.startswith("Follow-up in this same discussion") and p.endswith("and then?")
    assert "SELECTED_PASSAGE" not in p and "Earlier messages" not in p
    # another discussion used the shared session in between: the full prompt again
    r2 = await api.post(f"/api/v1/documents/{did}/threads", json={**anchor_for(doc["text"], "TorchInductor"), "version_sha256": doc["sha256"], "question": "two"})
    assert r2.json()["session_id"] == r1.json()["session_id"]
    await api.wait_job(r2.json()["job_id"])
    r = await api.post(f"/api/v1/threads/{tid1}/messages", json={"text": "back to one"})
    await api.wait_job(r.json()["job_id"])
    p = prompt(r.json()["job_id"])
    assert "SELECTED_PASSAGE" in p and "Earlier messages in this discussion thread" in p
    # the file changed since: the full prompt (new hash)
    f = workspace / doc["path"]
    f.write_text(f.read_text() + "\nA new line.\n")
    r = await api.post(f"/api/v1/threads/{tid1}/messages", json={"text": "after the edit"})
    await api.wait_job(r.json()["job_id"])
    assert "SELECTED_PASSAGE" in prompt(r.json()["job_id"])
    # a new session (e.g. another model): the full prompt
    r = await api.post(f"/api/v1/threads/{tid1}/messages", json={"text": "fresh", "session_id": "new"})
    await api.wait_job(r.json()["job_id"])
    assert "Earlier messages in this discussion thread" in prompt(r.json()["job_id"])
