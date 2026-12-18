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
    """Store a message's items with its discussion: their records, in order."""
    if not items or snapshots_dir is None:
        return []
    from .studio.mixed_inputs import IMAGE_TYPES

    d = _dir(snapshots_dir, thread_id)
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
    return out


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
        if not m:
            continue
        try:
            got = json.loads((d / n).read_text())
        except (OSError, ValueError):
            continue
        if isinstance(got, list):
            out[m.group(1)] = [r for r in got if isinstance(r, dict) and isinstance(r.get("file"), str) and _FILE.fullmatch(r["file"])]
    return out


def load(snapshots_dir: Path | None, thread_id: str, message_id: str) -> list[dict[str, Any]]:
    """A message's items with their content, in order, as `parse` gives them (for sending them again). One that is
    no longer stored, or no longer matches its digest, refuses: an input is never left out silently."""
    recs = records(snapshots_dir, thread_id).get(message_id) or []
    out = []
    for n, r in enumerate(recs, 1):
        try:
            data = (_dir(snapshots_dir, thread_id) / r["file"]).read_bytes()  # type: ignore[arg-type]
        except OSError:
            data = None
        if data is None or hashlib.sha256(data).hexdigest() != r.get("digest"):
            raise conflict("INPUT_MISSING", f"input {n} of this message ({r.get('name')}) is no longer stored: send the message again",
                           input=n)
        out.append({"name": r["name"], "mediaType": r["mediaType"],
                    **({"data": data} if r.get("kind") == "image" else {"text": data.decode("utf-8")})})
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

