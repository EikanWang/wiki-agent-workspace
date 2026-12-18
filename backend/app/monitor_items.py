"""The mixed inputs of an Agents monitor message: an ordered list of UTF-8 documents and pictures sent with (or
instead of) the text of a message that continues a session (`POST /monitor/session/…/send`, `items`).

The items are checked exactly as Studio's (`studio.mixed_inputs.parse_items`: `{name, mediaType, text}` documents,
`{name, mediaType, data_url}` PNG / JPEG / WebP pictures, at most 32 items and 16 MiB together) before anything is
written. The session's CLI then gets one message that lists every input in its place:

- a picture is written to a file (on the session's machine for a remote session) and attached to the turn the way
  the provider takes pictures (OpenCode `--file`, Codex `--image`, Claude Code reads the path the message names);
- a document is given in full in the message between markers its text does not hold, when the whole message stays
  small enough to be one command-line argument (`INLINE_BYTES`; for a remote session, as it is after the two layers
  of shell quoting that carry it over ssh, `INLINE_BYTES_REMOTE`; Codex reads the message on stdin, so always). A
  larger message gives every document as a file instead (OpenCode `--file`, the others read the path it names).
  Whatever the inputs (pictures only too), a message still too long to be that argument (`SEND_BYTES`,
  `SEND_BYTES_REMOTE`, measured the same way) is refused before anything is written (`fits`).

The text of the message may be empty when it has inputs: it then says so.
"""

from __future__ import annotations

import hashlib
import re
import shlex
from typing import Any

# the message as one argv entry (Linux limits one to 128 KiB). A remote session's command is one argv entry of ssh
# and of the remote shell: the message quoted twice (development.targets.SshTarget.spawn_argv quotes the argv into a
# script, then the script), with room left for the rest of that command
INLINE_BYTES = 96 * 1024
INLINE_BYTES_REMOTE = 96 * 1024
# the most a message can take at all: one argv entry (MAX_ARG_STRLEN, with its NUL); remotely, with room for the
# rest of the ssh command (PATH, cd, env, the CLI's options and the files' paths)
SEND_BYTES = 128 * 1024 - 1
SEND_BYTES_REMOTE = 120 * 1024
# a generous path for a file not written yet
_PROBE_PATH = "/" + "x" * 200


def remote_size(message: str) -> int:
    """The bytes `message` takes in a remote session's command line (quoted as an argument, then within the script)."""
    return len(shlex.quote(shlex.quote(message)).encode("utf-8"))
NO_TEXT = "(no text: see the inputs below)"
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


def parse(raw: Any) -> list[dict[str, Any]]:
    """The checked items, in order (`[]` when none are given); a refusal is Studio's 400 naming `items[<i>]`."""
    if raw is None:
        return []
    from .studio.mixed_inputs import parse_items

    return parse_items(raw)


def file_name(n: int, item: dict[str, Any]) -> str:
    """The file an input is written to: its position, then its own name made safe (`03-notes.md`)."""
    name = str(item.get("name") or "")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if "data" in item:
        ext = EXT.get(item["mediaType"], "img")
    else:
        ext = re.sub(r"[^A-Za-z0-9]+", "", ext)[:8].lower() or "txt"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")[:60] or ("image" if "data" in item else "document")
    return f"{n:02d}-{stem}.{ext}"


def _tag(n: int, text: str) -> str:
    salt = 0
    while True:
        tag = f"INPUT {n} {hashlib.sha256(f'{salt}:{text}'.encode('utf-8')).hexdigest()[:8]}"
        if tag not in text:
            return tag
        salt += 1


def files_of(items: list[dict[str, Any]], inline: bool) -> list[tuple[str, bytes]]:
    """The (file name, bytes) to write for the items: every picture, and every document unless they go inline."""
    out = []
    for n, it in enumerate(items, 1):
        if "data" in it:
            out.append((file_name(n, it), bytes(it["data"])))
        elif not inline:
            out.append((file_name(n, it), str(it["text"]).encode("utf-8")))
    return out


def compose(text: str, items: list[dict[str, Any]], paths: dict[str, str] | None = None) -> str:
    """The message the CLI gets: the text (or that there is none), then each input in order; `paths` maps the
    written file names to where they are (a document written to a file is named by its path, else given inline)."""
    if not items:
        return text
    paths = paths or {}
    many = len(items) > 1
    parts = [text.strip() or NO_TEXT, "",
             f"This message comes with {len(items)} input{'s' if many else ''}, in this order; "
             f"{'they are' if many else 'it is'} part of the message:"]
    for n, it in enumerate(items, 1):
        head = f"Input {n}: {it['name']} ({it['mediaType']})"
        f = file_name(n, it)
        if "data" in it:
            parts.append(f"{head}: the picture attached to this message as the file {paths.get(f, f)}.")
        elif f in paths:
            parts.append(f"{head}: a document, in full in the file {paths[f]} (read all of it).")
        else:
            tag = _tag(n, it["text"])
            parts += [f"{head}: a document, in full between <<<{tag} and {tag}>>>:", f"<<<{tag}", it["text"], f"{tag}>>>"]
    return "\n".join(parts)


def size(message: str, remote: bool) -> int:
    """The bytes `message` takes in the command line of a local or remote session."""
    return remote_size(message) if remote else len(message.encode("utf-8"))


def _probe(text: str, items: list[dict[str, Any]], inline: bool, pictures: int, provider: str) -> str:
    """The message as it will be, the files' paths not known yet (each given a generous one)."""
    if items:
        return compose(text, items, {f: _PROBE_PATH for f, _ in files_of(items, inline)})
    if pictures and provider == "claude":  # the older pictures: Claude Code gets their paths appended (monitor._send_argv)
        return text + "\n\n" + "\n".join(f"[Attached image: {_PROBE_PATH}]" for _ in range(pictures))
    return text


def fits_inline(text: str, items: list[dict[str, Any]], provider: str, remote: bool) -> bool:
    """Whether the documents can be given in the message itself (Codex: always, it reads the message on stdin)."""
    if provider == "codex" or not any("data" not in it for it in items):
        return True
    return size(_probe(text, items, True, 0, provider), remote) <= (INLINE_BYTES_REMOTE if remote else INLINE_BYTES)


def fits(text: str, items: list[dict[str, Any]], provider: str, remote: bool, inline: bool = False, pictures: int = 0) -> bool:
    """Whether the message can be sent at all: with its inputs (documents inline or as files, per `inline`), or the
    older `pictures` (their count), it is small enough to be one command-line argument (Codex: always, stdin)."""
    if provider == "codex":
        return True
    return size(_probe(text, items, inline, pictures, provider), remote) <= (SEND_BYTES_REMOTE if remote else SEND_BYTES)
