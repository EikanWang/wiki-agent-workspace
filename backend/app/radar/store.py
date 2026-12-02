"""AI Radar's files: the items of each day, which ids were seen when, the digests; and the user's marks (kv)."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from ..kv import kv_get, kv_put
from . import settings as st

MARKS_KEY = "radar_marks"  # {item id: {star, read, hidden, at, day, title, url, kind, source}}
SOURCE_STATE_KEY = "radar_source_state"  # {source id: {at, ok, error, new, total}}
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_lock = threading.Lock()


def today(ctx: Any) -> str:
    off = int(st.load(ctx).get("timezone_offset", 8))
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=off)).date().isoformat()


def _write(p: Path, data: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _read(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def seen(ctx: Any) -> dict[str, str]:
    return _read(st.data_dir(ctx) / "seen.json", {})


def add_items(ctx: Any, day: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keeps the items not seen before as the day's (returns them); the ones seen are left as they were."""
    root = st.data_dir(ctx)
    with _lock:
        known = seen(ctx)
        new, ids = [], set()
        for it in items:
            if it["id"] in known or it["id"] in ids:
                continue
            ids.add(it["id"])
            new.append({**it, "day": day})
        if new:
            p = root / "items" / f"{day}.json"
            _write(p, _read(p, []) + new)
            known.update({it["id"]: day for it in new})
            _write(root / "seen.json", known)
    return new


def mark_seen(ctx: Any, ids: list[str], day: str) -> None:
    """Remembers ids without keeping them as items (a page's links at its first fetch: what was there before)."""
    with _lock:
        known = seen(ctx)
        known.update({i: f"{day}:baseline" for i in ids if i not in known})
        _write(st.data_dir(ctx) / "seen.json", known)


def items(ctx: Any, day: str) -> list[dict[str, Any]]:
    return _read(st.data_dir(ctx) / "items" / f"{day}.json", [])


def days(ctx: Any) -> list[str]:
    d = st.data_dir(ctx) / "items"
    return sorted((p.stem for p in d.glob("*.json") if DAY.match(p.stem)), reverse=True) if d.is_dir() else []


def item(ctx: Any, iid: str) -> dict[str, Any] | None:
    day = seen(ctx).get(iid)
    if not day or not DAY.match(day):
        return None
    return next((x for x in items(ctx, day) if x["id"] == iid), None)


# ---------------------------------------------------------------------- marks

def marks(ctx: Any) -> dict[str, dict[str, Any]]:
    m = kv_get(ctx, MARKS_KEY, {}) or {}
    return m if isinstance(m, dict) else {}


def set_marks(ctx: Any, its: list[dict[str, Any]], change: dict[str, bool]) -> dict[str, dict[str, Any]]:
    """Stars / reads / hides items (`change`: star, read, hidden → on or off); what an item is stays with its mark."""
    with _lock:
        m = marks(ctx)
        for it in its:
            cur = {**(m.get(it["id"]) or {}), **{k: bool(v) for k, v in change.items() if k in ("star", "read", "hidden")}}
            if change.get("star") or change.get("hidden"):
                cur["at"] = time.time()
            cur.update({k: it.get(k) for k in ("day", "title", "url", "kind", "source", "summary")})
            if cur.get("star") or cur.get("read") or cur.get("hidden"):
                m[it["id"]] = cur
            else:
                m.pop(it["id"], None)
        kv_put(ctx, MARKS_KEY, m)
    return m


# ---------------------------------------------------------------------- digests

def _digest_dir(ctx: Any, kind: str) -> Path:
    assert kind in ("daily", "weekly")
    return st.data_dir(ctx) / "digests" / kind


def save_digest(ctx: Any, kind: str, day: str, text: str, meta: dict[str, Any]) -> None:
    d = _digest_dir(ctx, kind)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{day}.md").write_text(text, encoding="utf-8")
    _write(d / f"{day}.json", {**meta, "day": day, "kind": kind, "made_at": time.time()})


def digest(ctx: Any, kind: str, day: str) -> dict[str, Any] | None:
    d = _digest_dir(ctx, kind)
    try:
        text = (d / f"{day}.md").read_text(encoding="utf-8")
    except OSError:
        return None
    return {**_read(d / f"{day}.json", {}), "day": day, "kind": kind, "text": text}


def digests(ctx: Any, kind: str) -> list[dict[str, Any]]:
    """Every digest of the kind, newest first (without its text)."""
    d = _digest_dir(ctx, kind)
    if not d.is_dir():
        return []
    out = []
    for p in d.glob("*.md"):
        if DAY.match(p.stem):
            meta = _read(p.with_suffix(".json"), {})
            out.append({"day": p.stem, "kind": kind, "made_at": meta.get("made_at"), "items": meta.get("items"),
                        "topics": meta.get("topics") or [], "new": meta.get("new"), "new_names": meta.get("new_names") or []})
    return sorted(out, key=lambda x: x["day"], reverse=True)


def source_state(ctx: Any) -> dict[str, dict[str, Any]]:
    return kv_get(ctx, SOURCE_STATE_KEY, {}) or {}


def put_source_state(ctx: Any, sid: str, rec: dict[str, Any]) -> None:
    with _lock:
        cur = source_state(ctx)
        cur[sid] = {**(cur.get(sid) or {}), **rec}
        kv_put(ctx, SOURCE_STATE_KEY, cur)
