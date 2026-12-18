"""Task force team workflows at run time: the gate of a structured mission's stage task (see `force_flow`).

A completed attempt of a stage task passes its gate when its result fits the stage: a stage with an `output` needs a
nonempty result, a stage with `evidence` needs a nonempty line `Evidence: ...` (a person checks its substance). A
standalone line `REWORK: <reason>` asks for a rework instead: for a stage with `rework`, the work returns to that
ancestor stage and every stage on the way runs again (`rework_chain`). `force_schedule` applies the transitions.
"""

from __future__ import annotations

import re
from typing import Any

EVIDENCE = re.compile(r"(?:[-*+]\s+)?\**Evidence\**\s*:(.*)", re.I)
REWORK = re.compile(r"REWORK:(.*)")
FENCE = re.compile(r"(`{3,})[^`]*|(~{3,}).*")  # a CommonMark fence opening: no backtick after backticks
CLOSE = re.compile(r"(`{3,}|~{3,})\s*")
INVISIBLE = re.compile("[\u00ad\u180e\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\ufeff]")
SHOWN = 1000


def _flow():
    from . import force_flow
    return force_flow


def structured(force: Any) -> bool:
    return _flow().structured(force)


def stages(force: dict) -> dict[str, dict]:
    return {s["id"]: s for s in force.get("stages") or []} if structured(force) else {}


def stage_of(force: dict, task: dict) -> dict:
    """The stage of `task` ({} when the mission has no stages or the task names none)."""
    return stages(force).get(task.get("stage") or "") or {}


def _clip(text: str, limit: int = SHOWN) -> str:
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _visible(text: str) -> str:
    """`text` without surrounding whitespace (CR and Unicode spaces too), invisible characters or Markdown emphasis;
    '' when nothing visible is left."""
    text = INVISIBLE.sub("", text)
    while True:
        cut = text.strip().strip("*_").strip()
        if cut == text:
            return text
        text = cut


def _own_lines(text: str):
    """The lines the worker states itself: every line break counts (CR, LF, Unicode separators), and lines quoted
    with `>` or inside a fenced code block are skipped."""
    fence = ""  # the open fence's marker run; it closes on a run of the same character at least as long
    for raw in text.splitlines():
        line = INVISIBLE.sub("", raw)
        indent = len(line) - len(line.lstrip(" "))
        line = line.strip()
        if fence:
            close = CLOSE.fullmatch(line) if indent <= 3 else None
            if close and close[1][0] == fence[0] and len(close[1]) >= len(fence):
                fence = ""
            continue
        opened = FENCE.fullmatch(line) if indent <= 3 else None
        if opened:
            fence = opened[1] or opened[2]
            continue
        if not line.startswith(">"):
            yield line


def report_line(line: str) -> str:
    """Normalize Markdown around Engineering directives, preserving shell argument spelling."""
    line = re.sub(r'^(?:(?:#{1,6}|[-+*]|\d+[.)])\s+)+', '', line)
    line = re.sub(r'^([*_`]*)(verdict|evidence)[*_`]*\s*:[*_`]*\s*', r'\2: ', line, flags=re.I)
    return line.rstrip('*_`').strip()


def check(stage: dict, output: str, *, engineering_qa=False) -> dict[str, Any]:
    """The gate verdict of a completed result, read in full (before any clipping for storage):
    {status: passed, evidence?}, {status: failed, message} or {status: rework, reason}."""
    text = output or ""
    evidence: list[str] = []
    for line in _own_lines(text):
        rework = REWORK.fullmatch(line)
        if rework and _visible(rework[1]):
            return {"status": "rework", "reason": _clip(_visible(rework[1]))}
        found = EVIDENCE.fullmatch(report_line(line) if engineering_qa else line)
        if found and _visible(found[1]) and len(evidence) < 10:
            evidence.append(_visible(found[1]))
    if stage.get("output") and not _visible(text):
        return {"status": "failed", "message": "The stage expects a result (" + _clip(stage["output"], 300)
                                               + ") but the attempt returned none."}
    verdict: dict[str, Any] = {"status": "passed"}
    if stage.get("evidence"):
        if not evidence:
            return {"status": "failed",
                    "message": "The stage requires evidence (" + _clip(stage["evidence"], 300) + "), but the result "
                               "has no nonempty line 'Evidence: ...' of its own (quoted lines and code blocks do "
                               "not count). Add one that states the evidence."}
        verdict["evidence"] = _clip("\n".join(evidence))
    return verdict


def rework_chain(force: dict, tasks: list[dict], gate: dict) -> tuple[list[dict], str]:
    """The tasks a rework requested by the task `gate` runs again, in run order (the rework stage's task first, the
    gate's last), or ([], why not). Each stage on the way has exactly one task, every one of them but the gate is
    accepted, and no task outside the chain has started on their results."""
    stage = stage_of(force, gate)
    if not stage.get("rework"):
        return [], f"stage {stage.get('id') or gate.get('stage')} has no rework stage to return the work to"
    chain_ids = _flow().segment(force["stages"], stage["id"])
    by_stage: dict[str, list[dict]] = {}
    for t in tasks:
        by_stage.setdefault(t.get("stage") or "", []).append(t)
    chain: list[dict] = []
    for sid in chain_ids:
        members = by_stage.get(sid) or []
        if len(members) != 1:
            return [], f"stage {sid} has {len(members)} tasks; a rework needs exactly one per stage"
        chain.append(members[0])
    if not chain or chain[-1] is not gate:
        return [], "the rework stages do not end at this task"
    for t in chain[:-1]:
        if t.get("status") != "accepted":
            return [], f"task {t['id']} on the way is {t.get('status')}, not accepted"
    ids = {t["id"] for t in chain}
    for t in tasks:
        if t["id"] not in ids and ids & set(t.get("dependsOn") or []) and t.get("status") not in ("blocked", "ready"):
            return [], f"task {t['id']} already uses results of the stages to rework"
    return chain, ""
