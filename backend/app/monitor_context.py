"""Agents dashboard: what a monitored session is about, worked out locally from its transcript (no model call).

From the snapshot the monitor already reads (monitor.Snapshot, here or on a machine) it derives the goal (the first
request, or the user's own), the progress (the agent's to-do list / plan, requests, tool calls, files changed), what
it is doing now, what comes next (a pending question, the next to-do, a "Next steps" section), what changed since
the user last looked (a cursor they mark seen) and today's activity (UTC).

Per session the work is incremental: message digests and totals are kept, a re-read whose prefix is unchanged only
folds in the new messages, and the result is reused while the snapshot, the seen cursor and the day are the same.

Cursors are `v2.<messages>.<digest of the last one>.<its epoch seconds>.<digest of the answer's text>`: stable across
re-reads (a message's digest leaves out text that grows while a turn streams; OpenCode parts carry their id), and
checked by position, then by digest, then by time. The last digest is the text of the answer the user saw last (the
latest one of the turn): when it has changed since — seen while it was still being written — the catch-up starts
again at that answer, so its final version is never hidden.

User metadata lives in kv: `monitor_notes` ({key: text}), `monitor_meta` ({key: {priority, tags, group, related,
depends_on, parked, goal}}) and `monitor_seen` ({key: cursor}); keys are monitor keys `provider:id[@machine]`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

NOTES_KEY = "monitor_notes"
META_KEY = "monitor_meta"
SEEN_KEY = "monitor_seen"
PRIORITIES = ("high", "normal", "low")
KEY_RE = re.compile(r"^(opencode|codex|claude):[A-Za-z0-9_.:-]{3,200}(@[A-Za-z0-9][A-Za-z0-9._-]{0,62})?$")
CURSOR_RE = re.compile(r"^(v1\.\d{1,9}\.[0-9a-f]{12}\.\d{1,12}|v2\.\d{1,9}\.[0-9a-f]{12}\.\d{1,12}\.[0-9a-f]{8})$")
EDIT_TOOLS = {"edit", "write", "multiedit", "notebookedit", "patch", "apply_patch", "str_replace_editor", "create_file"}
TODO_TOOLS = {"todowrite", "update_plan"}
UNSETTLED = ("pending", "running")
MAX_CHANGES = 12
MAX_TODAY = 20
_PATCH_RE = re.compile(r"\*\*\* (?:Update|Add|Delete) File: ([^\n\r]+)")
_NEXT_RE = re.compile(r"^\W{0,6}(next steps?|next|todo|to do|remaining|follow[- ]?ups?|what'?s left)\b\W*(.*)$", re.I)


# ---------------------------------------------------------------------- parse-time helpers (used by monitor's readers)


def edit_paths(tool: str | None, inp: Any) -> list[str]:
    """The files an edit tool call changes (its input: a dict, or a patch / arguments string)."""
    name = (tool or "").lower()
    if isinstance(inp, str) and inp.lstrip().startswith("{"):
        try:
            inp = json.loads(inp)
        except ValueError:
            pass
    raw = inp if isinstance(inp, str) else ""

    def flat(v: Any) -> str:
        return "\n".join(flat(x) for x in v) if isinstance(v, list) else str(v or "")

    if isinstance(inp, dict):
        for k in ("file_path", "filePath", "notebook_path", "path"):
            v = inp.get(k)
            if isinstance(v, str) and v and name in EDIT_TOOLS:
                return [v]
        raw = "\n".join(flat(inp.get(k)) for k in ("patchText", "patch", "input", "command", "cmd"))
    if isinstance(inp, list):
        raw = flat(inp)
    if "*** " in raw:
        return list(dict.fromkeys(p.strip() for p in _PATCH_RE.findall(raw) if p.strip()))
    return []


def todo_list(tool: str | None, inp: Any) -> list[dict[str, str]] | None:
    """The agent's to-do list / plan set by this tool call (None: not such a call)."""
    if (tool or "").lower() not in TODO_TOOLS:
        return None
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except ValueError:
            return None
    if not isinstance(inp, dict):
        return None
    rows = inp.get("todos") if isinstance(inp.get("todos"), list) else inp.get("plan")
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            text = r.get("content") or r.get("step") or r.get("text") or ""
            if isinstance(text, str) and text.strip():
                out.append({"text": text.strip()[:300], "status": str(r.get("status") or "pending").lower()})
    return out


# ---------------------------------------------------------------------- text helpers


def _ts(v: Any) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def brief(text: str | None, n: int = 160) -> str:
    """The first meaningful line of a text, without markdown decoration, at most n characters."""
    for line in (text or "").splitlines():
        line = re.sub(r"[*_`#>]+", "", line).strip(" -•\t")
        line = re.sub(r"\s+", " ", line)
        if line:
            return line if len(line) <= n else line[: n - 1].rstrip() + "…"
    return ""


_FILLER_RE = re.compile(r"^(let me know|hope this helps|feel free|happy to help|if you (want|need|like)|anything else)\b", re.I)


def _clean(line: str) -> str:
    line = re.sub(r"[*_`>]+", "", line).strip(" -•\t")
    return re.sub(r"\s+", " ", re.sub(r"^\d+[.)]\s+", "", line))


def outcome(text: str | None, n: int = 160) -> str:
    """What an answer comes to: its last meaningful paragraph (before a "Next steps" section, which `next` shows),
    not its first line, so an answer that grew while it was written shows its result. Code blocks, headings and
    closing pleasantries are skipped; a long paragraph gives its last sentences, a list its items."""
    text = re.sub(r"```.*?(```|$)", "\n\n", text or "", flags=re.S)
    paras: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [x.strip() for x in block.splitlines() if x.strip()]
        if lines and _NEXT_RE.match(lines[0]) and paras:
            break  # the rest is what comes next
        lines = [x for x in lines if not re.match(r"^#{1,6}\s", x) and not re.match(r"^[-*_=]{3,}$", x)]
        para = "; ".join(c for c in (_clean(x) for x in lines) if c) if all(re.match(r"^([-*•]|\d+[.)])\s", x) for x in lines) \
            else " ".join(c for c in (_clean(x) for x in lines) if c)
        if re.search(r"\w{2,}", para):
            paras.append(para)
    if not paras:
        return brief(text, n)
    meaningful = [p for p in paras if not _FILLER_RE.match(p)] or paras
    para = meaningful[-1]
    if len(para) <= n:
        return para
    out = ""
    for sent in reversed(re.split(r"(?<=[.!?])\s+", para)):
        cand = f"{sent} {out}".strip()
        if len(cand) > n:
            break
        out = cand
    return out or para[: n - 1].rstrip() + "…"


def _digest(m: dict[str, Any]) -> str:
    # left out: assistant / tool text and tool status, which change while a turn streams
    stable = (m.get("text") or "")[:200] if m.get("role") == "user" else ""
    raw = f"{m.get('role')}|{m.get('tool') or ''}|{m.get('time') or ''}|{m.get('key') or ''}|{stable}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:12]


def _rel(path: str, directory: str | None) -> str:
    if directory and path.startswith(directory.rstrip("/") + "/"):
        return path[len(directory.rstrip("/")) + 1:]
    return path


def parse_cursor(c: str | None) -> tuple[int, str, float, str | None] | None:
    """(messages, last digest, epoch, answer digest: None in a v1 cursor)"""
    if not c or not CURSOR_RE.match(c):
        return None
    _, n, h, t, *a = c.split(".")
    return int(n), h, float(t), (a[0] if a else None)


def _text_digest(text: str | None) -> str:
    return hashlib.sha1((text or "").encode("utf-8", "replace")).hexdigest()[:8] if text else "0" * 8


# ---------------------------------------------------------------------- per-session state


class _State:
    def __init__(self) -> None:
        self.snap: Any = None
        self.digests: list[str] = []
        self.times: list[float | None] = []
        self.requests = 0
        self.tools = 0
        self.files: dict[str, None] = {}
        self.first_user = ""
        self.unsettled: set[int] = set()   # tool calls still pending / running: their files may come later
        self.used = 0.0
        self.result_key: tuple | None = None
        self.result: dict[str, Any] | None = None

    def _paths(self, m: dict[str, Any], directory: str | None) -> None:
        for p in m.get("paths") or []:
            self.files.pop(_rel(p, directory), None)
            self.files[_rel(p, directory)] = None

    def settle(self, msgs: list[dict[str, Any]], directory: str | None) -> None:
        """Tool calls that were still running when folded in: their input (the edited file) may be known now."""
        for i in sorted(self.unsettled):
            if i >= len(msgs):
                continue
            self._paths(msgs[i], directory)
            if msgs[i].get("status") not in UNSETTLED:
                self.unsettled.discard(i)

    def fold(self, msgs: list[dict[str, Any]], directory: str | None) -> None:
        for m in msgs:
            self.digests.append(_digest(m))
            self.times.append(_ts(m.get("time")))
            if m.get("role") == "user" and m.get("text"):
                self.requests += 1
                self.first_user = self.first_user or brief(m["text"], 240)
            elif m.get("role") == "tool":
                self.tools += 1
                self._paths(m, directory)
                if m.get("status") in UNSETTLED:
                    self.unsettled.add(len(self.digests) - 1)

    def update(self, snap: Any) -> bool:
        """Bring the state up to this snapshot; True when something was (re)computed."""
        if snap is self.snap:
            return False
        msgs = snap.messages
        n = len(self.digests)
        if self.snap is not None and 0 < n <= len(msgs) and _digest(msgs[n - 1]) == self.digests[-1] and _digest(msgs[0]) == self.digests[0]:
            self.settle(msgs, snap.directory)
            self.fold(msgs[n:], snap.directory)  # the same transcript, grown: only the new messages
        else:
            used = self.used
            self.__init__()
            self.used = used
            self.fold(msgs, snap.directory)
        self.snap = snap
        return True


_states: OrderedDict[str, _State] = OrderedDict()  # least recently used first
MAX_STATES = 400       # sessions whose work is kept (each holds a digest per message)
STATE_IDLE = 6 * 3600  # a session not asked about for this long is dropped (worked out again when it comes back)


def _state(key: str, now: float) -> _State:
    st = _states.pop(key, None) or _State()
    st.used = now
    _states[key] = st
    while _states:
        oldest_key, oldest = next(iter(_states.items()))
        if oldest_key == key or (len(_states) <= MAX_STATES and now - oldest.used < STATE_IDLE):
            break
        _states.pop(oldest_key)
    return st


def forget(keys: set[str] | None = None) -> None:
    if keys is None:
        _states.clear()
    for k in keys or ():
        _states.pop(k, None)


def cursor_of(st: _State) -> str:
    if not st.digests:
        return ""
    n = len(st.digests)
    j = _answer_at(st, n)
    return f"v2.{n}.{st.digests[-1]}.{int(st.times[-1] or 0)}.{_text_digest(st.snap.messages[j]['text'] if j is not None else None)}"


def _answer_at(st: _State, n: int) -> int | None:
    """The index of the latest answer text among the first n messages, within the last turn (after its request)."""
    msgs = st.snap.messages if st.snap is not None else []
    for i in range(min(n, len(msgs)) - 1, -1, -1):
        role = msgs[i].get("role")
        if role == "user":
            return None
        if role not in ("tool", None) and msgs[i].get("text"):
            return i
    return None


def _since(st: _State, seen: str | None) -> int | None:
    """The index of the first message after the seen cursor (None: never seen)."""
    c = parse_cursor(seen)
    if c is None:
        return None
    n, h, t, answer = c

    def checked(i: int) -> int:
        # the answer seen then has been written further since: catch up from it again
        if answer is None:
            return i
        j = _answer_at(st, i)
        return j if _text_digest(st.snap.messages[j]["text"] if j is not None else None) != answer and j is not None else i

    if 0 < n <= len(st.digests) and st.digests[n - 1] == h:
        return checked(n)
    if n == 0:
        return 0
    for i in range(len(st.digests) - 1, -1, -1):  # the transcript was rewritten (compacted…): find the message
        if st.digests[i] == h:
            return checked(i + 1)
    if t > 0:
        return next((i for i, x in enumerate(st.times) if x is not None and x > t), len(st.digests))
    return min(n, len(st.digests))


# ---------------------------------------------------------------------- summaries


def _condense(msgs: list[dict[str, Any]], directory: str | None, stamp: bool = False, limit: int | None = None,
              what: str = "updates") -> list[str]:
    """Messages as short lines: each request and answer, runs of tool calls folded into one line. With `limit`, at
    most that many lines: the latest ones, after "… N earlier <what>". Only those are worked out (an answer's
    outcome is the costly part); the earlier ones are just counted."""
    # entries: ("tools", first, end) for a run of tool calls, ("msg", i) for a request / answer
    entries: list[tuple[Any, ...]] = []
    run_start: int | None = None
    for i, m in enumerate(msgs):
        if m.get("role") == "tool":
            run_start = i if run_start is None else run_start
            continue
        if run_start is not None:
            entries.append(("tools", run_start, i))
            run_start = None
        entries.append(("msg", i))
    if run_start is not None:
        entries.append(("tools", run_start, len(msgs)))

    def hhmm(m: dict[str, Any]) -> str:
        t = _ts(m.get("time"))
        return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%H:%M ") if stamp and t else ""

    def tools_line(run: list[dict[str, Any]]) -> str:
        counts: dict[str, int] = {}
        files: dict[str, None] = {}
        for m in run:
            counts[m.get("tool") or "tool"] = counts.get(m.get("tool") or "tool", 0) + 1
            for p in m.get("paths") or []:
                files[_rel(p, directory)] = None
        kinds = ", ".join(f"{k} ×{v}" if v > 1 else k for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:4])
        line = f"{hhmm(run[0])}{len(run)} tool call{'s' if len(run) > 1 else ''} ({kinds})"
        if files:
            fl = list(files)
            line += "; edited " + ", ".join(fl[:4]) + (f" +{len(fl) - 4} more" if len(fl) > 4 else "")
        return line

    def render(e: tuple[Any, ...]) -> str:
        if e[0] == "tools":
            return tools_line(msgs[e[1]:e[2]])
        m = msgs[e[1]]
        user = m.get("role") == "user"
        raw = m.get("text") or ""
        text = brief(raw, 140) if user else outcome(raw, 140)
        if not user and not text and re.search(r"\w", raw):
            text = "See conversation for the full response."
        return f"{hhmm(m)}{'You' if user else 'Agent'}: {text}" if text else ""

    def shown(e: tuple[Any, ...]) -> bool:
        # whether an earlier entry would give a line, without working it out (for the count of earlier ones)
        if e[0] == "tools":
            return True
        m = msgs[e[1]]
        return bool(brief(m.get("text"), 140)) if m.get("role") == "user" else bool(re.search(r"\w", m.get("text") or ""))

    if limit is None:
        return [x for x in (render(e) for e in entries) if x]
    out: list[str] = []
    idx = len(entries) - 1
    while idx >= 0 and len(out) < limit:
        line = render(entries[idx])
        if line:
            out.append(line)
        idx -= 1
    out.reverse()
    earlier = sum(1 for e in entries[:idx + 1] if shown(e))
    if not earlier:
        return out
    return [f"… {earlier + 1} earlier {what}"] + out[1:]


def _next_from(text: str) -> str:
    """A "Next steps" section of the agent's last answer, or a sentence saying what it will do next."""
    lines = [x.strip() for x in (text or "").splitlines()]
    for i, line in enumerate(lines):
        m = _NEXT_RE.match(line)
        if not m:
            continue
        rest = brief(m.group(2), 200)
        if rest:
            return rest
        for x in lines[i + 1:i + 6]:
            if brief(x):
                return brief(x, 200)
    m = re.search(r"(?:^|[.!\n]\s*)((?:Next,?|Then,?|I(?:'ll| will)(?: now| next)?)\s[^.\n?!]{6,200})", text or "")
    return brief(m.group(1), 200) if m else ""


def _question(text: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+|\n", (text or "").strip())
    q = next((p for p in reversed(parts) if p.strip().rstrip("*_`)\"'").endswith("?")), "")
    return brief(q, 200)


def _day_start(now: float) -> float:
    d = datetime.fromtimestamp(now, tz=timezone.utc)
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()


def derive(key: str, snap: Any, status: dict[str, Any], seen: str | None, goal: str | None, now: float) -> dict[str, Any]:
    """The automatic part of the dashboard: goal, progress, current, next, changes, cursor, updated_at, today."""
    st = _state(key, now)
    if (getattr(snap, "unreachable", False) or getattr(snap, "read_failed", False)) and not snap.messages and st.snap is not None:
        snap = st.snap  # cannot be read now (a machine out of reach, a failed export): from what was read last
    st.update(snap)
    day = _day_start(now)
    rk = (id(st.snap), len(st.digests), seen or "", goal or "", day, status.get("state"), status.get("reason"))
    if st.result_key == rk and st.result is not None:
        return st.result
    msgs = snap.messages
    todos = list(getattr(snap, "todos", None) or [])
    state = status.get("state")
    steps = [t for t in todos if t["status"] not in ("cancelled", "canceled")]
    done = sum(1 for t in steps if t["status"] in ("completed", "done"))
    # an in-progress step is only current while the session is busy with it: a finished session left it stale
    active = state in ("working", "stalled", "needs_input")
    doing = next((t["text"] for t in steps if t["status"] in ("in_progress", "in-progress", "active")), "") if active else ""
    pending = next((t["text"] for t in steps if t["status"] == "pending"), "")

    bits = []
    if steps:
        bits.append(f"{done}/{len(steps)} steps done")
    if st.requests:
        bits.append(f"{st.requests} request{'s' if st.requests != 1 else ''}")
    if st.tools:
        bits.append(f"{st.tools} tool call{'s' if st.tools != 1 else ''}")
    if st.files:
        bits.append(f"{len(st.files)} file{'s' if len(st.files) != 1 else ''} changed")
    last_user = next((m for m in reversed(msgs) if m.get("role") == "user" and m.get("text")), None)
    last_asst = next((m["text"] for m in reversed(msgs) if m.get("role") == "assistant" and m.get("text")), "")
    last_tool = msgs[-1] if msgs and msgs[-1].get("role") == "tool" else None

    if doing:
        current = doing
    elif state == "working" and last_tool:
        current = f"{last_tool.get('tool') or 'tool'}: {brief(last_tool.get('text'), 140)}".rstrip(": ")
    elif last_user:
        current = brief(last_user["text"], 200)
    else:
        current = ""

    if state == "needs_input":
        nxt = _question(last_asst) if not snap.pending else ""
        nxt = f"Answer: {nxt}" if nxt else f"You: {status.get('reason') or 'the agent needs you'}"
    elif state == "error":
        nxt = f"Fix: {brief(status.get('reason'), 180)}"
    else:
        nxt = pending or ("" if state == "working" else _next_from(last_asst))

    since = _since(st, seen)
    if since is None:  # never marked seen: the last request and what followed it
        start = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=max(0, len(msgs) - 8))
        changes = _condense(msgs[start:], snap.directory, limit=MAX_CHANGES)
    else:
        changes = _condense(msgs[since:], snap.directory, limit=MAX_CHANGES)

    t0 = day
    first_today = len(st.times)
    while first_today > 0 and (st.times[first_today - 1] or 0) >= t0:
        first_today -= 1
    today = _condense(msgs[first_today:], snap.directory, stamp=True, limit=MAX_TODAY, what="today")
    last_t = next((t for t in reversed(st.times) if t), None)
    updated = max(x for x in (last_t, getattr(snap, "updated", None), 0.0) if x is not None) or None

    st.result = {"goal": brief(goal, 300) if goal else (st.first_user or brief(getattr(snap, "title", None), 240)),
                 "progress": " · ".join(bits), "current": current, "next": nxt, "changes": changes,
                 "cursor": cursor_of(st),
                 "updated_at": datetime.fromtimestamp(updated, tz=timezone.utc).isoformat().replace("+00:00", "Z") if updated else None,
                 "today": today}
    st.result_key = rk
    return st.result


# ---------------------------------------------------------------------- user metadata


def default_meta() -> dict[str, Any]:
    return {"notes": "", "priority": "normal", "tags": [], "group": "", "related": [], "depends_on": [], "parked": False}


def clean_keys(keys: list[str], own: str) -> list[str]:
    return list(dict.fromkeys(k for k in (x.strip() for x in keys) if k != own and KEY_RE.match(k)))[:200]


def clean_tags(tags: list[str]) -> list[str]:
    out: dict[str, None] = {}
    for t in tags:
        t = re.sub(r"\s+", " ", t).strip().lstrip("#")[:40]
        if t and t.lower() not in {x.lower() for x in out}:
            out[t] = None
    return list(out)[:30]
