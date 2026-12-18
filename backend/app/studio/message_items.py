"""The mixed items of a MixedMessage (the intake pack's `MixedMessage.items`, in order): UTF-8 documents and pictures.

Only the catalog type `MixedMessage` carries mixed items. UserMessage keeps the interface stores installed it with,
and any other record with an `items` field (EvidenceBatch, ReviewContextRef, a project type) is plain data: never
parsed, stored, given the larger size limit, served item by item or attached to an Agent call.

- Freezing (`normalize` then `store`, from `service.freeze_input`, so a standard launch's input and an Interaction
  Panel message take the same path): the items are given as `{name, mediaType, text}` / `{name, mediaType,
  data_url}` (checked by `mixed_inputs.parse_items`). A document stays in the value (cleaned name, normalized media
  type); a picture goes to the store's content-addressed `blob` table in the transaction that freezes the version (a
  refused or rolled-back freeze leaves nothing behind) and the value names it `{name, mediaType, sha256, bytes}`. The
  version's digest covers the order, the names, the documents' text and the pictures' digests.
- Delivery (`run_pictures`, `resolve`): a live Agent call of a run receives the pictures its request data names, in
  item order, as the CLI's image attachments: only those frozen into that run's own MixedMessage versions of its own
  project (a digest an Agent wrote, another type's value, another run's or project's picture is never attached).
  Each one's bytes are checked against its digest and size before it is sent.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from . import mixed_inputs
from .service import ApiError, missing, put_blob

MIXED_TYPE = "MixedMessage"
FIELD = "items"
SHA = re.compile(r"[0-9a-f]{64}")
# a frozen MixedMessage may hold every document inline (their text, JSON-escaped)
VALUE_LIMIT = 256 * 1024 + 2 * mixed_inputs.ITEMS * mixed_inputs.DOC_BYTES


def is_mixed(db, t: Any) -> bool:
    """Whether the type named `t` is the installed catalog MixedMessage (never a project type of that name)."""
    return t == MIXED_TYPE and db.execute(
        "SELECT 1 FROM capability WHERE ref=? AND kind='type'", (MIXED_TYPE,)).fetchone() is not None


def mixed_version(row: Any) -> bool:
    """Whether a frozen input version is a catalog MixedMessage (`freeze_input` records a project type's revision)."""
    return row["type"] == MIXED_TYPE and "typeRevision" not in json.loads(row["provenance"] or "{}")


def normalize(value: Any, mixed: bool, where: str = "value") -> tuple[Any, list[bytes]]:
    """The value to freeze with its items checked and its pictures replaced by their digests, and the pictures to
    store. A value of another type (`mixed` false), or without an items list, is returned unchanged (the type check
    then reports it)."""
    if not (mixed and isinstance(value, dict) and FIELD in value):
        return value, []
    try:
        got = mixed_inputs.parse_items(value[FIELD])
    except ApiError as exc:
        if exc.location:
            exc.location = f"{where}.{exc.location}"
        raise
    items: list[dict[str, Any]] = []
    blobs: list[bytes] = []
    for it in got:
        if "data" in it:
            raw = bytes(it["data"])
            blobs.append(raw)
            items.append({"name": it["name"], "mediaType": it["mediaType"],
                          "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
        else:
            items.append({"name": it["name"], "mediaType": it["mediaType"], "text": it["text"]})
    return {**value, FIELD: items}, blobs


def store(db, blobs: list[bytes]) -> None:
    """Keep the pictures of a value being frozen, in the freezing transaction (once per content)."""
    for raw in blobs:
        put_blob(db, raw)


def _picture(v: Any) -> bool:
    return (isinstance(v, dict) and isinstance(v.get("sha256"), str) and bool(SHA.fullmatch(v["sha256"])) and
            v.get("mediaType") in mixed_inputs.IMAGE_TYPES and isinstance(v.get("name"), str) and
            type(v.get("bytes")) is int and "text" not in v)


def pictures(value: Any) -> list[dict[str, Any]]:
    """Every picture item a value holds, in document order (depth first, so a message's items keep theirs)."""
    out: list[dict[str, Any]] = []

    def walk(v: Any) -> None:
        if _picture(v):
            out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(value)
    return out


def blob_of(db, item: dict[str, Any]) -> bytes | None:
    """The stored bytes of a frozen picture item, when they are there and still match its digest and size."""
    if not _picture(item):
        return None
    row = db.execute("SELECT bytes FROM blob WHERE digest=? AND size=?", (item["sha256"], item["bytes"])).fetchone()
    raw = bytes(row[0]) if row is not None else None
    return raw if raw is not None and hashlib.sha256(raw).hexdigest() == item["sha256"] else None


def run_pictures(db, run: str) -> tuple[str | None, dict[str, int]]:
    """The project of the root run `run` and the pictures (digest → size) frozen into its own MixedMessage input and
    message versions of that project: the only pictures its live calls may be given."""
    meta = db.execute("SELECT project_id, inputs FROM run_meta WHERE run_id=?", (run,)).fetchone()
    if meta is None:
        return None, {}
    vers = [v for k, v in json.loads(meta["inputs"] or "{}").items() if not k.startswith("$") and isinstance(v, str)]
    vers += [r[0] for r in db.execute("SELECT ver_id FROM turn WHERE run_id=? AND ver_id IS NOT NULL", (run,))]
    allowed: dict[str, int] = {}
    for v in dict.fromkeys(vers):
        row = db.execute("SELECT project_id, type, value, provenance FROM input_version WHERE ver_id=?",
                         (v,)).fetchone()
        if row is None or row["project_id"] != meta["project_id"] or not mixed_version(row):
            continue
        value = json.loads(row["value"])
        for p in pictures(value.get(FIELD) if isinstance(value, dict) else None):
            allowed[p["sha256"]] = p["bytes"]
    return meta["project_id"], allowed


class PictureLost(LookupError):
    """A picture frozen into the run whose stored bytes are gone or no longer match it."""


def resolve(db, run: str, data: Any) -> list[tuple[str, str, bytes]]:
    """The pictures a live call of `run` is given for its request `data`: (name, media type, bytes), in item order
    (a picture given twice is attached twice); only this run's own frozen pictures. One of them whose bytes are not
    stored as frozen raises `PictureLost` (the call is not made without it)."""
    wanted = pictures(data)
    if not wanted:
        return []
    _, allowed = run_pictures(db, run)
    out: list[tuple[str, str, bytes]] = []
    for p in wanted:
        if allowed.get(p["sha256"]) != p["bytes"]:
            continue
        raw = blob_of(db, p)
        if raw is None:
            raise PictureLost(f"the picture {p['name']!r} (sha256 {p['sha256'][:12]}…) of this run's input is no "
                              "longer stored")
        ext = mixed_inputs.IMAGE_TYPES[p["mediaType"]][1]
        out.append((mixed_inputs.clean_name(p["name"], f"image.{ext}"), p["mediaType"], raw))
    return out


def item_of(db, ver_id: str, index: int) -> tuple[dict[str, Any], bytes | None]:
    """Item `index` of the frozen MixedMessage version `ver_id` (the caller checked read access to its project) and,
    for a picture, its stored bytes. Another type's version has no items here."""
    row = db.execute("SELECT project_id, type, value, provenance FROM input_version WHERE ver_id=?",
                     (ver_id,)).fetchone()
    if row is None:
        raise missing("input version not found")
    value = json.loads(row["value"])
    items = value.get(FIELD) if isinstance(value, dict) and mixed_version(row) else None
    if not isinstance(items, list) or not 0 <= index < len(items) or not isinstance(items[index], dict):
        raise missing("no such item")
    it = items[index]
    return it, (blob_of(db, it) if "sha256" in it else None)
