"""The mixed inputs of a message in the app's shared discussions (wiki discussions, folder chats, PR asks, PR
Development, Diff questions): an ordered list of UTF-8 documents and pictures sent with the message (`items`), the
wire shape of Agent Studio's Designer discussions, checked by `studio.mixed_inputs.parse_items`.

A message's items are kept with its discussion (annotations.attachments_dir): each one as a file
`i-<message>-<nn>.<png|jpg|webp|txt>` and their order in `i-<message>.json` ([{name, mediaType, kind, size, digest,
file}]). A turn gets the documents in full in its prompt and the pictures attached as files, both named in the
message's order; a retry sends the same items again (copied to the new message).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from .errors import ApiError, conflict

_FILE = re.compile(r"i-([0-9a-f-]{36})-(\d{2})\.(png|jpg|webp|txt)")
_MANIFEST = re.compile(r"i-([0-9a-f-]{36})\.json")
NO_TEXT = "(no text: see the inputs below)"


def parse(raw: Any, legacy_images: list[str] | None = None) -> list[dict[str, Any]]:
    """The checked items of a request, in order ([{name, mediaType, text}] / [{name, mediaType, data: bytes}]):
    nothing is written before they are all valid. A request sends its pictures either as `items` or as the legacy
    `images`, not both (their order with each other would be a guess)."""
    if raw is None:
        return []
    from .studio.mixed_inputs import parse_items

    items = parse_items(raw)
    if items and legacy_images:
        raise ApiError(400, "ITEMS_AND_IMAGES", "send the pictures of a message either in items or in images, not both",
                       {"field": "items"}, location="items")
    return items


def need_text(text: str, items: list[dict[str, Any]], field: str) -> None:
    """A message is its text, its items or both: one without either is refused (as a missing text was before)."""
    if not text and not items:
        raise ApiError(400, "VALIDATION_ERROR", f"malformed request: {field}: a message needs text or items",
                       {"field": field}, location=field)


def _dir(snapshots_dir: Path, thread_id: str) -> Path:
    from .annotations import attachments_dir

    return attachments_dir(snapshots_dir, thread_id)


def save(snapshots_dir: Path | None, thread_id: str, message_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Store a message's items with its discussion: their records, in order. Called before the message is committed
    (nothing is kept of a message whose inputs could not be written); a failure removes what it wrote."""
    if not items or snapshots_dir is None:
        return []
    from .studio.mixed_inputs import IMAGE_TYPES

    d = _dir(snapshots_dir, thread_id)
    try:
        d.mkdir(parents=True, exist_ok=True)
        out = []
        for n, it in enumerate(items):
            image = "data" in it
            data = bytes(it["data"]) if image else str(it["text"]).encode("utf-8")
            ext = IMAGE_TYPES[it["mediaType"]][1] if image else "txt"
            f = f"i-{message_id}-{n:02d}.{ext}"
            (d / f).write_bytes(data)
            name = re.sub(r"[\x00-\x1f\x7f]", " ", str(it["name"])).strip()  # (one line in the prompt and the view)
            out.append({"name": name, "mediaType": str(it["mediaType"]), "kind": "image" if image else "text",
                        "size": len(data), "digest": hashlib.sha256(data).hexdigest(), "file": f})
        tmp = d / f".i-{message_id}.json.tmp"
        tmp.write_text(json.dumps(out, ensure_ascii=False))
        os.replace(tmp, d / f"i-{message_id}.json")
    except OSError as exc:
        discard(snapshots_dir, thread_id, message_id)
        raise ApiError(507, "INPUT_NOT_STORED", f"the inputs of this message could not be stored: {exc.strerror or exc}") from exc
    return out


def discard(snapshots_dir: Path | None, thread_id: str, message_id: str) -> None:
    """Remove what was stored for a message that was not kept: its items, their order and its pasted pictures."""
    if snapshots_dir is None:
        return
    d = _dir(snapshots_dir, thread_id)
    try:
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        if n.startswith((f"i-{message_id}-", f"m-{message_id}-")) or n in (f"i-{message_id}.json", f".i-{message_id}.json.tmp"):
            try:
                (d / n).unlink()
            except OSError:
                pass


def _record_ok(r: Any, message_id: str, n: int) -> bool:
    """A manifest record as save() writes it, for the message's n-th item (0-based)."""
    if not isinstance(r, dict) or not all(isinstance(r.get(k), str) for k in ("name", "mediaType", "digest", "file")):
        return False
    m = _FILE.fullmatch(r["file"])
    if not (m is not None and m.group(1) == message_id and int(m.group(2)) == n and r.get("kind") in ("text", "image")
            and (m.group(3) == "txt") == (r["kind"] == "text") and isinstance(r.get("size"), int)):
        return False
    from .studio.mixed_inputs import IMAGE_TYPES, document_kind

    if r["kind"] == "image":  # (its type is the one its file was stored as)
        return r["mediaType"] in IMAGE_TYPES and IMAGE_TYPES[r["mediaType"]][1] == m.group(3)
    try:
        return document_kind(r["mediaType"]) is not None
    except Exception:
        return False


def _manifest(d: Path, message_id: str) -> list[dict[str, Any]] | None:
    """The records of a message's manifest, or None when it is not one save() wrote (unreadable, not a list, a
    record that is not one of its items in their place)."""
    try:
        got = json.loads((d / f"i-{message_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(got, list) or not got or not all(_record_ok(r, message_id, n) for n, r in enumerate(got)):
        return None
    return got


def records(snapshots_dir: Path | None, thread_id: str) -> dict[str, list[dict[str, Any]]]:
    """{message id: records of its items} of a discussion."""
    if snapshots_dir is None:
        return {}
    d = _dir(snapshots_dir, thread_id)
    try:
        names = os.listdir(d)
    except OSError:
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for n in names:
        m = _MANIFEST.fullmatch(n)
        got = _manifest(d, m.group(1)) if m else None
        if got is not None:  # (a damaged one shows nothing; a retry of its message refuses: load)
            out[m.group(1)] = got  # type: ignore[union-attr]
    return out


def expected_key(thread_id: str, message_id: str) -> str:
    """The kv_settings key of what a message was sent with (docs/SCHEMA.md), apart from its files."""
    return f"message_inputs:{thread_id}:{message_id}"


def keep(s: Any, thread_id: str, message_id: str, recs: list[dict[str, Any]], pasted: list[str]) -> None:
    """Record, in the transaction that keeps the message (`s`), what it was sent with: its items' records and its
    pasted pictures (file, digest). A retry checks the files against it, so losing them all (the discussion's
    folder gone) refuses the retry instead of sending the message without them."""
    if not recs and not pasted:
        return
    from .models import KvSetting

    value = {"items": recs, "pasted": [{"file": Path(p).name, "digest": hashlib.sha256(Path(p).read_bytes()).hexdigest()} for p in pasted]}
    s.add(KvSetting(key=expected_key(thread_id, message_id), value=json.dumps(value, ensure_ascii=False)))


def expected(ctx: Any, thread_id: str, message_id: str) -> dict[str, Any] | None:
    """What keep() recorded for a message: {items, pasted} (None: nothing recorded, e.g. a message without inputs or
    one sent before they were recorded; a record that is not one keep() writes is {"damaged": True})."""
    from .kv import kv_get

    got = kv_get(ctx, expected_key(thread_id, message_id), None)
    if got is None:
        return None
    if not (isinstance(got, dict) and isinstance(got.get("items"), list) and isinstance(got.get("pasted"), list)
            and all(_record_ok(r, message_id, n) for n, r in enumerate(got["items"]))
            and all(isinstance(x, dict) and isinstance(x.get("file"), str) and isinstance(x.get("digest"), str) for x in got["pasted"])):
        return {"damaged": True}
    return got


def forget(s: Any, thread_ids: list[str]) -> None:
    """Remove the records of keep() for discussions deleted (in the transaction `s` deleting them)."""
    from .models import KvSetting

    for tid in thread_ids:
        s.query(KvSetting).filter(KvSetting.key.like(f"message_inputs:{tid}:%")).delete(synchronize_session=False)


def _missing(n: int | None = None, name: str | None = None) -> ApiError:
    what = f"input {n} of this message ({name})" if n else "the inputs of this message"
    return conflict("INPUT_MISSING", f"{what} {'is' if n else 'are'} no longer stored as sent: send the message again", input=n)


def load(snapshots_dir: Path | None, thread_id: str, message_id: str, expect: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """A message's items with their content, in order, as `parse` gives them (for sending them again). One that is
    no longer stored, or no longer matches its digest, refuses: an input is never left out silently. `expect`: what
    keep() recorded for the message (expected()); without one (a message from before), what its folder holds."""
    if expect is not None and expect.get("damaged"):
        raise _missing()
    want = (expect or {}).get("items") or []
    if snapshots_dir is None:
        if want:
            raise _missing()
        return []
    d = _dir(snapshots_dir, thread_id)
    try:
        names = os.listdir(d)
    except OSError:
        names = []
    files = sorted(n for n in names if n.startswith(f"i-{message_id}-") and _FILE.fullmatch(n))
    has_manifest = f"i-{message_id}.json" in names
    if not has_manifest and not files:
        if want:  # (all of them gone, with the discussion's folder or not)
            raise _missing()
        return []  # (a message sent without items)
    recs = _manifest(d, message_id) if has_manifest else None
    if expect is not None and recs != want:
        raise _missing()
    if recs is None or sorted(r["file"] for r in recs) != files:  # damaged, missing or not the files that are there
        raise conflict("INPUT_MISSING", "the inputs of this message are no longer stored as they were sent: send the message again",
                       input=None)
    out = []
    for n, r in enumerate(recs, 1):
        try:
            data = (d / r["file"]).read_bytes()
        except OSError:
            data = None
        if data is None or hashlib.sha256(data).hexdigest() != r["digest"]:
            raise conflict("INPUT_MISSING", f"input {n} of this message ({r['name']}) is no longer stored: send the message again",
                           input=n)
        if r["kind"] == "image":
            out.append({"name": r["name"], "mediaType": r["mediaType"], "data": data})
            continue
        try:
            out.append({"name": r["name"], "mediaType": r["mediaType"], "text": data.decode("utf-8")})
        except UnicodeDecodeError:
            raise conflict("INPUT_MISSING", f"input {n} of this message ({r['name']}) is no longer stored: send the message again",
                           input=n) from None
    return out


def view(recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items of a message for the transcript: Designer's {name, mediaType}, with their kind ("text" | "image"),
    size in bytes and the file to show or open (GET /threads/<id>/attachments/<attachment>)."""
    return [{"name": str(r.get("name") or ""), "mediaType": str(r.get("mediaType") or ""), "kind": r.get("kind"),
             "size": r.get("size"), "attachment": r["file"]} for r in recs]


def history_note(recs: list[dict[str, Any]]) -> str:
    """What an earlier message came with, for the conversation so far of a later prompt (names and types only)."""
    if not recs:
        return ""
    return " [with inputs, sent with that message: " + ", ".join(f"{r.get('name')} ({r.get('mediaType')})" for r in recs) + "]"


def prompt_section(snapshots_dir: Path, thread_id: str, recs: list[dict[str, Any]], items: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """(the part of a turn's prompt naming the message's items in order, documents in full; the paths of its
    pictures, attached to the turn)."""
    if not recs:
        return "", []
    d = _dir(snapshots_dir, thread_id)
    parts = [f"The message comes with {len(recs)} input{'s' if len(recs) > 1 else ''}, in this order; they are part of what "
             "the user asks (a screenshot, a sketch, a document, notes …):"]
    files = []
    for n, (r, it) in enumerate(zip(recs, items), 1):
        if r["kind"] == "image":
            files.append(str(d / r["file"]))
            parts.append(f"Input {n}: {r['name']} ({r['mediaType']}): the image attached to this turn as the file {r['file']}.")
        else:
            tag = f"INPUT {n} {r['digest'][:8]}"  # (a marker the document's own text does not hold)
            parts += [f"Input {n}: {r['name']} ({r['mediaType']}): a document, in full between <<<{tag} and {tag}>>>:",
                      f"<<<{tag}", it["text"], f"{tag}>>>"]
    return "\n".join(parts), files


def with_section(prompt: str, section: str) -> str:
    return prompt + "\n\n" + section if section else prompt


def is_file(name: str) -> bool:
    return _FILE.fullmatch(name) is not None

def sent_pictures(paths: list[Any]) -> list[str]:
    """The attachments of a turn that are pictures kept with its discussion (annotations.attachments_dir: a message's
    items and pasted pictures, the page / area / image a discussion is about), not a picture of the wiki itself."""
    return [str(p) for p in paths if Path(p).parent.parent.name == "attachments" and Path(p).suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp")]


IMAGES_UNSUPPORTED = ("OpenCode in server mode does not take pictures with a message: remove the pictures, choose another "
                      "agent (or agents.opencode.mode = \"cli\")")


async def refuse_pictures(ctx: Any, provider: str | None, pictures: bool) -> None:
    """A message with pictures for an agent that cannot take them is refused before anything is kept (OpenCode's
    server mode sends text only; its pictures would be left out silently). The job checks again (agents.jobs)."""
    if not pictures or not provider or getattr(ctx, "providers", None) is None:
        return
    try:
        caps = await ctx.providers.capabilities(provider)
    except Exception:
        return
    if caps.provider == "opencode" and caps.mode == "server":
        raise ApiError(400, "IMAGES_UNSUPPORTED", IMAGES_UNSUPPORTED, {"field": "items"}, location="items")
