"""Agents dashboard: each monitored session's goal, progress, current work, next step, changes since seen and today's
activity, worked out locally from its transcript; the user's notes / metadata / seen cursor kept in kv."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import FAKES

from backend.app import monitor, monitor_context as mctx


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


NOW = datetime.now(timezone.utc)
TODAY = NOW.replace(hour=0, minute=0, second=5, microsecond=0)
YESTERDAY = TODAY - timedelta(days=1)


def claude_lines(entries: list[dict], cwd: str = "/proj") -> str:
    return "".join(json.dumps({"cwd": cwd, **e}) + "\n" for e in entries)


def user(text: str, ts: datetime) -> dict:
    return {"type": "user", "timestamp": iso(ts), "message": {"role": "user", "content": text}}


def asst(ts: datetime, *content: dict, stop: str = "end_turn") -> dict:
    return {"type": "assistant", "timestamp": iso(ts), "message": {"role": "assistant", "stop_reason": stop, "content": list(content)}}


def tool(name: str, inp: dict, tid: str) -> dict:
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def result(tid: str, ts: datetime) -> dict:
    return {"type": "user", "timestamp": iso(ts), "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid}]}}


TODOS = {"todos": [{"content": "Write the parser", "status": "completed"}, {"content": "Add the tests", "status": "in_progress"},
                   {"content": "Update the docs", "status": "pending"}]}


def base_entries() -> list[dict]:
    return [user("Implement the CSV importer\nwith a preview", YESTERDAY),
            asst(YESTERDAY + timedelta(minutes=1), tool("TodoWrite", TODOS, "t1"), stop="tool_use"), result("t1", YESTERDAY + timedelta(minutes=1)),
            asst(TODAY + timedelta(minutes=1), tool("Edit", {"file_path": "/proj/app/importer.py"}, "t2"), stop="tool_use"),
            result("t2", TODAY + timedelta(minutes=2)),
            asst(TODAY + timedelta(minutes=3), {"type": "text", "text": "Parser done.\n\n## Next steps\n- wire the preview page\n- docs"})]


def test_derive_goal_progress_current_next_and_files():
    mctx.forget()
    snap = monitor.parse_claude("cl-1", claude_lines(base_entries()), time.time())
    assert snap.todos[1] == {"text": "Add the tests", "status": "in_progress"}
    assert [m.get("paths") for m in snap.messages if m["role"] == "tool"] == [None, ["/proj/app/importer.py"]]
    st = snap.status(time.time(), False)
    d = mctx.derive("claude:cl-1", snap, st, None, None, time.time())
    assert d["goal"] == "Implement the CSV importer"
    assert d["progress"] == "1/3 steps done · 1 request · 2 tool calls · 1 file changed"
    assert st["state"] == "idle" and d["current"] == "Implement the CSV importer" and d["next"] == "Update the docs"
    assert mctx.derive("claude:cl-1", snap, {**st, "state": "working"}, None, None, time.time())["current"] == "Add the tests"
    assert mctx.parse_cursor(d["cursor"]) and d["updated_at"].endswith("Z")
    # never seen: the last request and what followed
    assert d["changes"][0] == "You: Implement the CSV importer" and d["changes"][-1] == "Agent: Parser done."
    assert "tool calls (TodoWrite, Edit); edited app/importer.py" in d["changes"][1]
    # today (UTC) only: not yesterday's request; timestamps
    assert all(line[:2].isdigit() and line[2] == ":" for line in d["today"])
    assert not any("CSV importer" in x for x in d["today"]) and any("edited app/importer.py" in x for x in d["today"])
    # the user's own goal wins
    assert mctx.derive("claude:cl-1", snap, st, None, "Ship v2 importer", time.time())["goal"] == "Ship v2 importer"


def test_next_question_and_error():
    mctx.forget()
    text = claude_lines([user("plan it", TODAY), asst(TODAY, {"type": "text", "text": "Plan ready. Should I also update the tests?"})])
    snap = monitor.parse_claude("cl-q", text, time.time())
    st = snap.status(time.time(), False)
    assert st["state"] == "needs_input"
    assert mctx.derive("claude:cl-q", snap, st, None, None, time.time())["next"] == "Answer: Should I also update the tests?"
    snap2 = monitor.parse_claude("cl-q", text, time.time())
    err = {**st, "state": "error", "reason": "401 Unauthorized"}
    assert mctx.derive("claude:cl-q", snap2, err, None, None, time.time())["next"] == "Fix: 401 Unauthorized"
    assert mctx._next_from("Done with the API. Next, I'll add the migration.") == "Next, I'll add the migration"


def test_cursor_is_stable_changes_since_seen_and_incremental():
    mctx.forget()
    entries = base_entries()
    key = "claude:cl-2"
    s1 = monitor.parse_claude("cl-2", claude_lines(entries), time.time())
    d1 = mctx.derive(key, s1, s1.status(time.time(), False), None, None, time.time())
    s1b = monitor.parse_claude("cl-2", claude_lines(entries), time.time())  # read again, unchanged
    d1b = mctx.derive(key, s1b, s1b.status(time.time(), False), d1["cursor"], None, time.time())
    assert d1b["cursor"] == d1["cursor"] and d1b["changes"] == []
    # more happens: only the new messages are folded in, and only they are "changes"
    folded = []
    orig = mctx._State.fold
    mctx._State.fold = lambda self, msgs, directory: (folded.append(len(msgs)), orig(self, msgs, directory))[1]
    try:
        entries += [user("now the preview page", TODAY + timedelta(minutes=10)),
                    asst(TODAY + timedelta(minutes=11), tool("Write", {"file_path": "/proj/web/preview.tsx"}, "t3"), stop="tool_use"),
                    result("t3", TODAY + timedelta(minutes=11)), asst(TODAY + timedelta(minutes=12), {"type": "text", "text": "Preview added."})]
        s2 = monitor.parse_claude("cl-2", claude_lines(entries), time.time())
        d2 = mctx.derive(key, s2, s2.status(time.time(), False), d1["cursor"], None, time.time())
    finally:
        mctx._State.fold = orig
    assert folded == [3]
    assert d2["cursor"] != d1["cursor"]
    assert d2["changes"] == ["You: now the preview page", "1 tool call (Write); edited web/preview.tsx", "Agent: Preview added."]
    assert "2 requests" in d2["progress"] and "2 files changed" in d2["progress"]
    # the transcript rewritten (compacted): the seen message is found by its digest, else by time
    s3 = monitor.parse_claude("cl-2", claude_lines(entries[3:]), time.time())
    d3 = mctx.derive(key, s3, s3.status(time.time(), False), d1["cursor"], None, time.time())
    assert d3["changes"][0] == "You: now the preview page"
    n, h, t, _ = mctx.parse_cursor(d1["cursor"])
    d4 = mctx.derive(key, s3, s3.status(time.time(), False), f"v1.{n}.{'0' * 12}.{int(t)}", None, time.time())
    assert d4["changes"][0] == "You: now the preview page"


def oc_export(parts: list[dict], completed: bool, now: int) -> str:
    return json.dumps({"info": {"id": "ses_s", "directory": "/d", "time": {"updated": now}}, "messages": [
        {"info": {"id": "m1", "role": "user", "time": {"created": now}}, "parts": [{"id": "p0", "type": "text", "text": "fix the build"}]},
        {"info": {"id": "m2", "role": "assistant", "time": {"created": now, **({"completed": now} if completed else {})}}, "parts": parts}]})


OC_NOW = int(time.time() * 1000)


def oc_tool(pid: str, name: str, status: str) -> dict:
    return {"id": pid, "type": "tool", "tool": name, "state": {"status": status, "title": f"{name} {pid}", "input": {}}}


def oc_snap(parts: list[dict], completed: bool = False):
    return monitor.parse_opencode(monitor.Snapshot("opencode", "ses_s"), 0, oc_export(parts, completed, OC_NOW), None)


def test_opencode_parts_in_order_so_later_tool_calls_are_not_missed():
    """A tool call OpenCode adds to the answer after its text comes after that text (it used to be put before the
    answer's text, behind the seen cursor): it shows in the catch-up, and only the new messages are folded in."""
    mctx.forget()
    key = "opencode:ses_s"
    text1 = {"id": "p1", "type": "text", "text": "Let me look at the build."}
    s1 = oc_snap([text1, oc_tool("p2", "bash", "running")])
    assert [(m["role"], m.get("key")) for m in s1.messages] == [("user", None), ("assistant", "p1"), ("tool", "p2")]
    d1 = mctx.derive(key, s1, s1.status(time.time(), False), None, None, time.time())
    folded = []
    orig = mctx._State.fold
    mctx._State.fold = lambda self, msgs, directory: (folded.append(len(msgs)), orig(self, msgs, directory))[1]
    try:
        s2 = oc_snap([text1, oc_tool("p2", "bash", "completed"), oc_tool("p3", "edit", "completed"),
                      {"id": "p4", "type": "text", "text": "Fixed: the import was wrong."}], completed=True)
        d2 = mctx.derive(key, s2, s2.status(time.time(), False), d1["cursor"], None, time.time())
    finally:
        mctx._State.fold = orig
    assert folded == [2]
    assert d2["changes"] == ["1 tool call (edit)", "Agent: Fixed: the import was wrong."]
    # the old order (text after every tool call) would have put p3 behind the cursor
    assert [m.get("key") for m in s2.messages[1:]] == ["p1", "p2", "p3", "p4"]


def test_seeing_an_answer_being_written_never_hides_its_final_version():
    mctx.forget()
    key = "opencode:ses_s"
    tool_ = oc_tool("p1", "bash", "completed")
    s1 = oc_snap([tool_, {"id": "p2", "type": "text", "text": "Running the tests"}])
    d1 = mctx.derive(key, s1, s1.status(time.time(), False), None, None, time.time())
    # seen while being written: the same messages, only the answer's text grew
    s2 = oc_snap([tool_, {"id": "p2", "type": "text", "text": "Running the tests\n\nAll 42 tests pass; the build is fixed."}], completed=True)
    d2 = mctx.derive(key, s2, s2.status(time.time(), False), d1["cursor"], None, time.time())
    assert d2["cursor"] != d1["cursor"]
    assert d2["changes"] == ["Agent: All 42 tests pass; the build is fixed."] and len(s2.messages) == len(s1.messages)
    # the final version marked seen: nothing left; unchanged re-reads keep it that way
    s3 = oc_snap([tool_, {"id": "p2", "type": "text", "text": "Running the tests\n\nAll 42 tests pass; the build is fixed."}], completed=True)
    assert mctx.derive(key, s3, s3.status(time.time(), False), d2["cursor"], None, time.time())["changes"] == []
    # a text part added to the same answer (no tool call between) extends that message: caught up as well
    s4 = oc_snap([tool_, {"id": "p2", "type": "text", "text": "Running the tests\n\nAll 42 tests pass; the build is fixed."},
                  {"id": "p3", "type": "text", "text": "Want me to open a PR?"}], completed=True)
    d4 = mctx.derive(key, s4, s4.status(time.time(), False), d2["cursor"], None, time.time())
    assert d4["changes"] == ["Agent: All 42 tests pass; the build is fixed. Want me to open a PR?"]
    assert d4["next"] == "Answer: Want me to open a PR?"
    # Today shows the outcome too (with its time)
    assert d4["today"][-1].endswith("Agent: All 42 tests pass; the build is fixed. Want me to open a PR?")
    # a later message after the seen answer: only it, not the answer again
    entries = [user("go", TODAY), asst(TODAY + timedelta(seconds=1), {"type": "text", "text": "Working."})]
    c1 = monitor.parse_claude("cl-w", claude_lines(entries), time.time())
    dc = mctx.derive("claude:cl-w", c1, c1.status(time.time(), False), None, None, time.time())
    entries.append(asst(TODAY + timedelta(seconds=2), {"type": "text", "text": "Done."}))
    c2 = monitor.parse_claude("cl-w", claude_lines(entries), time.time())
    assert mctx.derive("claude:cl-w", c2, c2.status(time.time(), False), dc["cursor"], None, time.time())["changes"] == ["Agent: Done."]


def test_codex_plan_and_patch_and_opencode_todos():
    mctx.forget()
    patch = "*** Begin Patch\n*** Update File: src/a.py\n@@\n-x\n+y\n*** Add File: src/b.py\n+z\n*** End Patch"
    rows = [{"timestamp": iso(TODAY), "type": "session_meta", "payload": {"id": "cx", "cwd": "/w"}},
            {"timestamp": iso(TODAY), "type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "UserMessage", "text": "refactor a"}}},
            {"timestamp": iso(TODAY), "type": "response_item", "payload": {"type": "function_call", "name": "update_plan", "arguments": json.dumps(
                {"plan": [{"step": "split a", "status": "completed"}, {"step": "move b", "status": "pending"}]})}},
            {"timestamp": iso(TODAY), "type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": patch}},
            {"timestamp": iso(TODAY), "type": "response_item", "payload": {"type": "function_call", "name": "shell", "arguments": json.dumps(
                {"command": ["bash", "-lc", "apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: src/c.py\n*** End Patch\nEOF"]})}}]
    snap = monitor.parse_codex("cx", "".join(json.dumps(r) + "\n" for r in rows), time.time())
    assert snap.todos == [{"text": "split a", "status": "completed"}, {"text": "move b", "status": "pending"}]
    d = mctx.derive("codex:cx", snap, snap.status(time.time(), False), None, None, time.time())
    assert d["progress"].startswith("1/2 steps done") and "3 files changed" in d["progress"] and d["next"] == "move b"
    now = int(time.time() * 1000)
    out = json.dumps({"info": {"id": "ses_x", "directory": "/d", "time": {"updated": now}}, "messages": [
        {"info": {"role": "user", "time": {"created": now}}, "parts": [{"type": "text", "text": "go"}]},
        {"info": {"role": "assistant", "time": {"created": now, "completed": now}}, "parts": [
            {"type": "tool", "tool": "todowrite", "state": {"status": "completed", "input": {"todos": [{"content": "one", "status": "in_progress"}]}}},
            {"type": "tool", "tool": "edit", "state": {"status": "completed", "title": "x.py", "input": {"filePath": "/d/x.py"}}}]}]})
    oc = monitor.parse_opencode(monitor.Snapshot("opencode", "ses_x"), 0, out, None)
    assert oc.todos == [{"text": "one", "status": "in_progress"}]
    d = mctx.derive("opencode:ses_x", oc, {**oc.status(time.time(), False), "state": "working"}, None, None, time.time())
    assert d["current"] == "one" and "1 file changed" in d["progress"]


def test_unreachable_machine_keeps_what_was_known():
    mctx.forget()
    snap = monitor.parse_claude("cl-r", claude_lines(base_entries()), time.time())
    key = "claude:cl-r@box"
    d = mctx.derive(key, snap, snap.status(time.time(), False), None, None, time.time())
    gone = monitor.Snapshot("claude", "cl-r")
    gone.missing, gone.unreachable = "box cannot be reached", True
    assert mctx.derive(key, gone, gone.status(time.time(), False), None, None, time.time())["progress"] == d["progress"]


@pytest.fixture
def homes(tmp_path, monkeypatch, settings):
    claude = tmp_path / "claude-home"
    (claude / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    from backend.app.config import ProviderConfig

    settings.providers["claude"] = ProviderConfig(bin=str(FAKES / "fake-claude"))
    return {"claude": claude}


def write_claude(home: Path, sid: str, cwd: str, entries: list[dict]) -> Path:
    d = home / "projects" / cwd.replace("/", "-")
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{sid}.jsonl"
    f.write_text(claude_lines(entries, cwd))
    return f


async def test_dashboard_api_metadata_seen_refresh_and_delete(running_app, settings, homes, tmp_path, fake_env):
    mctx.forget()
    h = await running_app(settings)
    api = h.api
    proj = str(tmp_path / "p")
    write_claude(homes["claude"], "cl-a", proj, base_entries())
    f_b = write_claude(homes["claude"], "cl-b", proj, [user("second task", TODAY)])
    await api.put("/api/v1/monitor/watched", json={"sessions": [{"provider": "claude", "id": "cl-a"}, {"provider": "claude", "id": "cl-b"}]})

    async def dash(sid):
        st = (await api.get("/api/v1/monitor/status")).json()
        return next(i for i in st["items"] if i["id"] == sid)["dashboard"]

    d = await dash("cl-a")
    assert {k: d[k] for k in ("notes", "priority", "tags", "group", "related", "depends_on", "parked")} == mctx.default_meta()
    assert d["goal"] == "Implement the CSV importer" and d["changes"] and d["cursor"]
    assert set(d) == {"notes", "priority", "tags", "group", "related", "depends_on", "parked", "goal", "goal_own", "progress", "current",
                      "next", "changes", "cursor", "updated_at", "today"}
    assert d["goal_own"] == ""
    # partial updates: each field alone, the others kept
    url = "/api/v1/monitor/session/claude/cl-a/dashboard"
    assert (await api.put(url, json={"notes": "check the encoding", "priority": "high"})).json() == {"ok": True}
    assert (await api.put(url, json={"tags": ["csv", " CSV ", "#import"], "group": " data ",
                                     "related": ["claude:cl-b", "claude:cl-a", "bogus"], "depends_on": ["claude:cl-b@box"]})).json() == {"ok": True}
    await api.put(url, json={"parked": True, "seen": d["cursor"]})
    d = await dash("cl-a")
    assert (d["notes"], d["priority"], d["tags"], d["group"], d["related"], d["depends_on"], d["parked"]) == (
        "check the encoding", "high", ["csv", "import"], "data", ["claude:cl-b"], ["claude:cl-b@box"], True)
    assert d["changes"] == []
    # kept apart in kv: notes, metadata, seen
    from backend.app.kv import kv_get

    assert kv_get(h.ctx, "monitor_notes", {}) == {"claude:cl-a": "check the encoding"}
    assert kv_get(h.ctx, "monitor_seen", {})["claude:cl-a"] == d["cursor"]
    assert "notes" not in kv_get(h.ctx, "monitor_meta", {})["claude:cl-a"]
    # validation
    assert (await api.put(url, json={"priority": "urgent"})).status_code == 400
    assert (await api.put(url, json={"seen": "garbage"})).status_code == 400
    assert (await api.put("/api/v1/monitor/session/nope/x1/dashboard", json={"notes": "x"})).status_code == 404
    # back to defaults: the entry goes away
    await api.put(url, json={"priority": "normal", "tags": [], "group": "", "parked": False})
    assert set(kv_get(h.ctx, "monitor_meta", {})["claude:cl-a"]) == {"related", "depends_on"}
    # a new message shows as a change on a plain re-read (the file changed) and with ?refresh=1
    await api.put("/api/v1/monitor/session/claude/cl-b/dashboard", json={"seen": (await dash("cl-b"))["cursor"], "related": ["claude:cl-a"]})
    f_b.write_text(claude_lines([user("second task", TODAY), asst(TODAY + timedelta(seconds=30), {"type": "text", "text": "Done with it."})], proj))
    st = (await api.get("/api/v1/monitor/status", params={"refresh": "1"})).json()
    assert next(i for i in st["items"] if i["id"] == "cl-b")["dashboard"]["changes"] == ["Agent: Done with it."]
    # deleting a session removes its data and the links to it
    r = (await api.post("/api/v1/monitor/delete", json={"sessions": [{"provider": "claude", "id": "cl-b"}]})).json()
    assert r["deleted"] == ["claude:cl-b"]
    meta = kv_get(h.ctx, "monitor_meta", {})
    assert "claude:cl-b" not in meta and meta["claude:cl-a"] == {"depends_on": ["claude:cl-b@box"]}
    assert "claude:cl-b" not in kv_get(h.ctx, "monitor_seen", {})


# ---------------------------------------------------------------------- review fixes


def test_opencode_edit_known_only_when_completed_counts_its_file():
    mctx.forget()
    key = "opencode:ses_s"
    edit_pending = {"id": "p1", "type": "tool", "tool": "edit", "state": {"status": "pending", "input": {}}}
    s1 = oc_snap([edit_pending, oc_tool("p2", "bash", "running")])
    assert "file" not in mctx.derive(key, s1, s1.status(time.time(), False), None, None, time.time())["progress"]
    edit_done = {"id": "p1", "type": "tool", "tool": "edit", "state": {"status": "completed", "title": "x.py", "input": {"filePath": "/d/x.py"}}}
    s2 = oc_snap([edit_done, oc_tool("p2", "bash", "completed"), {"id": "p3", "type": "text", "text": "Done."}], completed=True)
    d2 = mctx.derive(key, s2, s2.status(time.time(), False), None, None, time.time())
    assert "1 file changed" in d2["progress"] and list(mctx._states[key].files) == ["x.py"]
    assert mctx._states[key].unsettled == set()


def test_finished_session_does_not_show_a_stale_step_and_cancelled_steps_do_not_count():
    mctx.forget()
    todos = {"todos": [{"content": "a", "status": "completed"}, {"content": "b", "status": "in_progress"},
                       {"content": "c", "status": "cancelled"}, {"content": "d", "status": "pending"}]}
    text = claude_lines([user("ship it", TODAY), asst(TODAY, tool("TodoWrite", todos, "t1"), stop="tool_use"), result("t1", TODAY),
                         asst(TODAY, {"type": "text", "text": "Stopping here."})])
    snap = monitor.parse_claude("cl-t", text, time.time())
    st = snap.status(time.time(), False)
    d = mctx.derive("claude:cl-t", snap, st, None, None, time.time())
    assert st["state"] == "idle" and d["current"] == "ship it" and d["progress"].startswith("1/3 steps done")
    assert mctx.derive("claude:cl-t", snap, {**st, "state": "working"}, None, None, time.time())["current"] == "b"


def test_unreachable_or_failed_read_still_honours_seen_goal_and_day():
    mctx.forget()
    key = "claude:cl-u@box"
    snap = monitor.parse_claude("cl-u", claude_lines(base_entries()), time.time())
    d = mctx.derive(key, snap, snap.status(time.time(), False), None, None, time.time())
    assert d["changes"]
    gone = monitor.Snapshot("claude", "cl-u")
    gone.missing, gone.unreachable = "box cannot be reached", True
    st = gone.status(time.time(), False)
    d2 = mctx.derive(key, gone, st, d["cursor"], "My own goal", time.time())
    assert d2["changes"] == [] and d2["goal"] == "My own goal" and d2["cursor"] == d["cursor"]
    tomorrow = time.time() + 86400 * 2
    assert mctx.derive(key, gone, st, d["cursor"], None, tomorrow)["today"] == []
    failed = monitor.parse_opencode(monitor.Snapshot("opencode", "ses_f"), 1, "", {"title": "t", "updated": 1})
    assert failed.found and failed.read_failed and not failed.messages


async def test_failed_local_export_keeps_the_last_good_snapshot_and_retries(monkeypatch):
    key = "opencode:ses_s"
    monitor._cache.pop(key, None)
    good = oc_snap([{"id": "p1", "type": "text", "text": "hello"}], completed=True)
    calls = []

    async def fake_read(ctx, sid, listing):
        calls.append(sid)
        return next(results)

    meta = {"title": "t", "directory": "/d"}
    failed = lambda: monitor.parse_opencode(monitor.Snapshot("opencode", "ses_s"), 1, "", {**meta, "updated": 2000})  # noqa: E731
    results = iter([good, failed(), failed()])
    monkeypatch.setattr(monitor, "read_opencode", fake_read)
    assert await monitor.snapshot(None, "opencode", "ses_s", {"ses_s": {**meta, "updated": 1000}}) is good
    got = await monitor.snapshot(None, "opencode", "ses_s", {"ses_s": {**meta, "updated": 2000}})
    assert got is good and len(calls) == 2  # the export failed: the last good one, not a blank one
    marker, at, _ = monitor._cache[key]
    assert time.time() - at >= monitor.OC_SNAP_FRESH - monitor.READ_RETRY - 1  # retried within READ_RETRY
    monitor._cache[key] = (marker, at - monitor.READ_RETRY, good)
    assert await monitor.snapshot(None, "opencode", "ses_s", {"ses_s": {**meta, "updated": 2000}}) is good and len(calls) == 3
    monitor._cache.pop(key, None)


async def test_refresh_expires_instead_of_evicting_and_never_blocks_on_listings(monkeypatch):
    from backend.app import monitor_remote

    snap = monitor.parse_claude("cl-x", claude_lines(base_entries()), time.time())
    rk, bk = "claude:cl-x@box", "claude:cl-busy"
    monitor._cache[rk] = (123.0, time.time(), snap)
    monitor._cache[bk] = (1.0, time.time(), snap)
    monitor._sending[bk] = {"state": "running"}
    monitor._oc_dir["/tmp/oc-dir"] = (time.time(), {"ses_a": {"id": "ses_a"}})
    monitor_remote._lists["box\n/w"] = (time.time(), {"opencode": {}, "codex": [], "claude": [], "errors": []})
    try:
        monitor.expire_caches()
        assert monitor._cache[rk][2] is snap and monitor._cache[rk][1] == 0.0
        assert monitor._cache[bk][1] > 0  # being answered: left alone
        at, rows = monitor._oc_dir["/tmp/oc-dir"]
        assert rows and monitor.OC_FRESH <= time.time() - at < monitor.OC_MAX_AGE
        assert monitor_remote.FRESH <= time.time() - monitor_remote._lists["box\n/w"][0] < monitor_remote.MAX_AGE
        # a slow listing: the last one is returned at once, refreshed in the background
        never = asyncio.Event()

        async def slow(exe, cwd):
            await never.wait()

        monkeypatch.setattr(monitor, "_opencode_list_in", slow)
        assert await asyncio.wait_for(monitor._oc_folder("oc", "/tmp/oc-dir"), 1) == {"ses_a": {"id": "ses_a"}}
        monitor._oc_running.pop("/tmp/oc-dir").cancel()

        # the machine is out of reach on the re-read: what was read is kept
        async def down(*a, **k):
            raise monitor_remote.RemoteError("box cannot be reached")

        monkeypatch.setattr(monitor_remote, "helper", down)
        assert await monitor._remote_snapshot(None, "claude", "cl-x", "box") is snap
    finally:
        for k in (rk, bk):
            monitor._cache.pop(k, None)
        monitor._sending.pop(bk, None)
        monitor._oc_dir.pop("/tmp/oc-dir", None)
        monitor_remote._lists.pop("box\n/w", None)


async def test_finished_send_keeps_the_opencode_snapshot_cache(monkeypatch):
    key = "opencode:ses_c"
    snap = monitor.Snapshot("opencode", "ses_c")
    monitor._cache[key] = (1000 / 1000.0, time.time(), snap)
    monitor._sending[key] = {"state": "done"}
    reads = []

    async def fake_read(ctx, sid, listing):
        reads.append(sid)
        return snap

    monkeypatch.setattr(monitor, "read_opencode", fake_read)
    try:
        assert await monitor.snapshot(None, "opencode", "ses_c", {"ses_c": {"updated": 1000}}) is snap and reads == []
        monitor._sending[key] = {"state": "running"}
        await monitor.snapshot(None, "opencode", "ses_c", {"ses_c": {"updated": 1000}})
        assert reads == ["ses_c"]
    finally:
        monitor._cache.pop(key, None)
        monitor._sending.pop(key, None)


def test_session_states_are_bounded(monkeypatch):
    mctx.forget()
    monkeypatch.setattr(mctx, "MAX_STATES", 5)
    snap = monitor.parse_claude("cl-m", claude_lines(base_entries()), time.time())
    st = snap.status(time.time(), False)
    now = time.time()
    for i in range(12):
        mctx.derive(f"claude:cl-m{i}", snap, st, None, None, now)
    assert list(mctx._states) == [f"claude:cl-m{i}" for i in range(7, 12)]
    # sessions nobody asked about for STATE_IDLE are dropped
    mctx.derive("claude:cl-m11", snap, st, None, None, now + mctx.STATE_IDLE + 1)
    assert list(mctx._states) == ["claude:cl-m11"]
    mctx.forget()


async def test_own_goal_is_returned_as_written(running_app, settings, homes, tmp_path, fake_env):
    mctx.forget()
    h = await running_app(settings)
    api = h.api
    write_claude(homes["claude"], "cl-g", str(tmp_path / "g"), base_entries())
    await api.put("/api/v1/monitor/watched", json={"sessions": [{"provider": "claude", "id": "cl-g"}]})
    own = "  Ship the importer\n\n- with a preview\n- " + "x" * 600
    assert (await api.put("/api/v1/monitor/session/claude/cl-g/dashboard", json={"goal": own})).json() == {"ok": True}
    d = next(i for i in (await api.get("/api/v1/monitor/status")).json()["items"] if i["id"] == "cl-g")["dashboard"]
    assert d["goal_own"] == own and d["goal"] == "Ship the importer"
    await api.put("/api/v1/monitor/session/claude/cl-g/dashboard", json={"goal": "  "})
    d = next(i for i in (await api.get("/api/v1/monitor/status")).json()["items"] if i["id"] == "cl-g")["dashboard"]
    assert d["goal_own"] == "" and d["goal"] == "Implement the CSV importer"


def test_answer_excerpts_give_the_outcome_not_the_first_line():
    o = mctx.outcome
    assert o("Looking into it.\n\nFound it: the cache key ignored the locale. Fixed in `cache.py`.") == \
        "Found it: the cache key ignored the locale. Fixed in cache.py."
    # before a Next steps section (shown as next), skipping code, headings and closing pleasantries
    assert o("Parser done.\n\n## Next steps\n- wire the preview page") == "Parser done."
    assert o("## Summary\n\nMigrated 3 tables.\n\n```sql\nALTER TABLE x;\n```\n\nLet me know if you need more.") == "Migrated 3 tables."
    assert o("Changes:\n\n- added the parser\n- added 5 tests") == "added the parser; added 5 tests"
    # a long paragraph: its last sentences that fit
    long = "First " + "word " * 60 + "ends here. The fix is in. All green."
    assert o(long, 40) == "The fix is in. All green."
    assert o("x" * 300, 20) == "x" * 19 + "…" and o("") == ""
    # catch-up lines use it for answers, the first line for requests
    msgs = [{"role": "user", "text": "Please fix it\nthanks"}, {"role": "assistant", "text": "Checking.\n\nFixed the bug."}]
    assert mctx._condense(msgs, None) == ["You: Please fix it", "Agent: Fixed the bug."]


def test_long_history_works_out_only_the_visible_lines(monkeypatch):
    """A busy session with thousands of long answers: only the shown lines' outcomes are worked out per changed
    read, with the tool runs folded and the earlier lines counted exactly as before."""
    mctx.forget()
    base = TODAY.timestamp()
    msgs: list[dict] = [{"role": "user", "text": "start", "time": iso(TODAY)}]
    para = "Working through the step. " * 40
    for i in range(3000):
        t = iso(datetime.fromtimestamp(base + i, tz=timezone.utc))
        msgs.append({"role": "assistant", "text": f"{para}\n\nStep {i} done.", "time": t})
        msgs += [{"role": "tool", "tool": "bash", "status": "completed", "text": "ls", "time": t},
                 {"role": "tool", "tool": "edit", "status": "completed", "text": "f", "time": t, "paths": [f"/proj/f{i}.py"]}]
    snap0 = monitor.Snapshot("claude", "cl-big")
    snap0.found, snap0.directory, snap0.messages = True, "/proj", msgs[:1]
    cursor = mctx.derive("claude:cl-big", snap0, {"state": "idle"}, None, None, time.time())["cursor"]
    snap = monitor.Snapshot("claude", "cl-big")
    snap.found, snap.directory, snap.messages = True, "/proj", msgs
    calls = []
    real = mctx.outcome
    monkeypatch.setattr(mctx, "outcome", lambda text, n=160: (calls.append(1), real(text, n))[1])
    d = mctx.derive("claude:cl-big", snap, {"state": "idle"}, cursor, None, time.time())
    assert len(calls) <= mctx.MAX_CHANGES + mctx.MAX_TODAY
    # the same lines as working everything out, then capping
    full = mctx._condense(msgs[1:], "/proj")
    assert len(full) == 6000 and full[-1] == "2 tool calls (bash, edit); edited f2999.py" and full[-2] == "Agent: Step 2999 done."
    assert d["changes"] == [f"… {6000 - (mctx.MAX_CHANGES - 1)} earlier updates"] + full[-(mctx.MAX_CHANGES - 1):]
    today = mctx._condense(msgs, "/proj", stamp=True)
    assert d["today"] == [f"… {len(today) - (mctx.MAX_TODAY - 1)} earlier today"] + today[-(mctx.MAX_TODAY - 1):]
    # nothing to cap: unchanged
    assert mctx._condense(msgs[-3:], "/proj", limit=5) == mctx._condense(msgs[-3:], "/proj")
    code = {"role": "assistant", "text": "```py\nprint(42)\n```"}
    assert mctx._condense([code], None) == ["Agent: See conversation for the full response."]
    assert mctx._condense([code, *msgs[-3:]], None, limit=2)[0].startswith("… 2 earlier")
